"""Testes de integração HTTP em banco SQLite temporário e isolado."""

import atexit
import base64
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import bcrypt
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from sqlalchemy import event, text

# A aplicação resolve templates, estáticos e SQLite relativamente ao diretório
# atual. Preparar cópias temporárias antes de importá-la impede tocar nos dados reais.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = Path(tempfile.mkdtemp(prefix="custodia-test-"))
for pasta in ("templates", "static", "qrcodes", "favicon_io"):
    shutil.copytree(PROJECT_ROOT / pasta, TEST_ROOT / pasta)
sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(TEST_ROOT)

import main
import models
from trackit.limite_tentativas import (
    LIMITE_TENTATIVAS,
    LimitadorJanelas,
    LimitadorTentativas,
    limitador_login_admin,
    limitador_login_pin,
    limitador_troca_pin,
)


def limpar_ambiente_temporario():
    """Fecha conexões SQLite e remove arquivos criados por esta execução."""
    main.engine.dispose()
    shutil.rmtree(TEST_ROOT, ignore_errors=True)


atexit.register(limpar_ambiente_temporario)


HEADERS = {"Origin": "http://testserver"}
NAVEGADOR = {"Accept": "text/html"}


class FluxosDaAplicacaoTests(unittest.TestCase):
    """Verifica regras entre rotas, cookies, banco e templates renderizados."""

    @classmethod
    def setUpClass(cls):
        """Cria um cliente reutilizável; cada teste ainda recebe dados limpos."""
        cls.client = TestClient(main.app, follow_redirects=False)

    def setUp(self):
        """Reconstrói fixtures com dois funcionários, admin e um ativo de teste."""
        limitador_login_pin.limpar()
        limitador_login_admin.limpar()
        limitador_troca_pin.limpar()
        with main.SessionLocal() as db:
            db.query(models.RegistroAuditoria).delete()
            db.query(models.HistoricoMovimentacao).delete()
            db.query(models.TransferenciaPendente).delete()
            db.query(models.Equipamento).delete()
            db.query(models.Usuario).delete()
            db.query(models.Local).delete()
            db.query(models.Setor).delete()
            self.local = models.Local(nome="Unidade de teste", ativo=True)
            db.add(self.local)
            db.flush()
            self.admin = models.Usuario(
                nome="Admin",
                username="admin",
                pin=main.gerar_hash("1234"),
                pin_fingerprint=main.gerar_impressao_pin("1234"),
                pin_provisorio=False,
                senha_admin=main.gerar_hash("senha-segura-123"),
                local_id=self.local.id,
                admin=True,
                ativo=True,
            )
            self.origem = models.Usuario(
                nome="Origem",
                username="origem",
                pin=main.gerar_hash("2345"),
                pin_fingerprint=main.gerar_impressao_pin("2345"),
                pin_provisorio=False,
                local_id=self.local.id,
                admin=False,
                ativo=True,
            )
            self.destino = models.Usuario(
                nome="Destino",
                username="destino",
                pin=main.gerar_hash("3456"),
                pin_fingerprint=main.gerar_impressao_pin("3456"),
                pin_provisorio=False,
                local_id=self.local.id,
                admin=False,
                ativo=True,
            )
            db.add_all([self.admin, self.origem, self.destino])
            db.flush()
            self.equipamento = models.Equipamento(
                id="12345678-1234-1234-1234-123456789abc",
                nome="Notebook",
                local_atual_id=self.local.id,
                responsavel_atual_id=self.origem.id,
                ativo=True,
                status_transferencia="concluida",
            )
            db.add(self.equipamento)
            db.commit()
            self.admin_id = self.admin.id
            self.origem_id = self.origem.id
            self.destino_id = self.destino.id
            self.local_id = self.local.id
            self.equipamento_id = self.equipamento.id
        self.client = TestClient(main.app, follow_redirects=False)

    def cliente_com_pin(self, pin):
        """Autentica uma sessão independente e falha com a resposta HTTP no erro."""
        cliente = TestClient(main.app, follow_redirects=False)
        resposta = cliente.post("/login", data={"pin": pin}, headers=HEADERS)
        self.assertEqual(resposta.status_code, 303, resposta.text)
        return cliente

    def cliente_admin(self):
        """Abre uma sessão administrativa independente."""
        cliente = TestClient(main.app, follow_redirects=False)
        resposta = cliente.post(
            "/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS
        )
        self.assertEqual(resposta.status_code, 303, resposta.text)
        return cliente

    def dados_novo_usuario(self, pin):
        """Monta o corpo mínimo do cadastro de usuário comum."""
        return {"nome": "Novo", "username": "novo", "pin": pin, "local_id": self.local_id}

    @contextmanager
    def contar_consultas(self):
        """Conta os comandos SQL enviados ao banco dentro do bloco."""
        contagem = {"total": 0}

        def registrar(*_):
            contagem["total"] += 1

        event.listen(main.engine, "before_cursor_execute", registrar)
        try:
            yield contagem
        finally:
            event.remove(main.engine, "before_cursor_execute", registrar)

    def criar_massa_equipamentos(self, quantidade=20):
        """Dá ao usuário de origem vários equipamentos em unidades e setores diferentes."""
        with main.SessionLocal() as db:
            locais = [models.Local(nome=f"Unidade {i}", ativo=True) for i in range(5)]
            setores = [models.Setor(nome=f"Setor {i}", ativo=True) for i in range(5)]
            db.add_all(locais + setores)
            db.flush()
            for i in range(quantidade):
                db.add(
                    models.Equipamento(
                        id=f"00000000-0000-0000-0000-{i:012d}",
                        nome=f"Item {i}",
                        local_atual_id=locais[i % 5].id,
                        setor_atual_id=setores[i % 5].id,
                        responsavel_atual_id=self.origem_id,
                        ativo=True,
                        status_transferencia="concluida",
                    )
                )
            db.commit()

    def test_listagens_nao_fazem_uma_consulta_por_equipamento(self):
        """Relatórios e exportações carregam as relações em lote."""
        self.criar_massa_equipamentos()
        admin = self.cliente_admin()
        for url in (
            "/admin/relatorios",
            "/admin/relatorios/equipamentos.csv",
            "/admin/relatorios/equipamentos.xlsx",
        ):
            with self.subTest(url=url), self.contar_consultas() as consultas:
                resposta = admin.get(url)
                self.assertEqual(resposta.status_code, 200)
                self.assertLess(consultas["total"], 15)

    def test_minha_area_nao_faz_uma_consulta_por_unidade(self):
        """A área pessoal busca as unidades dos equipamentos de uma só vez."""
        self.criar_massa_equipamentos()
        origem = self.cliente_com_pin("2345")
        with self.contar_consultas() as consultas:
            pagina = origem.get("/minha-area")
        self.assertEqual(pagina.status_code, 200)
        self.assertIn("Unidade 4", pagina.text)
        self.assertLess(consultas["total"], 9)

    def test_banco_usa_modo_wal(self):
        """Leituras não ficam bloqueadas por gravações em andamento."""
        with main.engine.connect() as conexao:
            self.assertEqual(conexao.execute(text("PRAGMA journal_mode")).scalar(), "wal")

    def test_login_pin_bloqueia_apos_muitos_erros(self):
        """O bloqueio vale até para o PIN certo e não gasta bcrypt."""
        for _ in range(LIMITE_TENTATIVAS):
            errado = self.client.post("/login", data={"pin": "0000"}, headers=HEADERS)
            self.assertEqual(errado.status_code, 200)
        with mock.patch("bcrypt.checkpw", wraps=bcrypt.checkpw) as comparacoes:
            bloqueado = self.client.post("/login", data={"pin": "2345"}, headers=HEADERS)
        self.assertEqual(bloqueado.status_code, 429)
        self.assertIn("Muitas tentativas", bloqueado.text)
        self.assertGreater(int(bloqueado.headers["retry-after"]), 0)
        self.assertEqual(comparacoes.call_count, 0)

        # A contagem do PIN é independente da usada pelo painel administrativo.
        self.assertEqual(self.cliente_admin().get("/dashboard").status_code, 200)

    def test_login_admin_bloqueia_apos_muitos_erros(self):
        """Senha administrativa errada também esgota as tentativas."""
        corpo = {"username": "admin", "senha": "senha-errada"}
        for _ in range(LIMITE_TENTATIVAS):
            self.assertEqual(
                self.client.post("/login-ti", data=corpo, headers=HEADERS).status_code, 200
            )
        corpo["senha"] = "senha-segura-123"
        bloqueado = self.client.post("/login-ti", data=corpo, headers=HEADERS)
        self.assertEqual(bloqueado.status_code, 429)
        self.assertIn("Muitas tentativas", bloqueado.text)

    def test_login_correto_nao_consome_tentativas(self):
        """Muitos acessos legítimos pelo mesmo IP não bloqueiam a rede."""
        for _ in range(LIMITE_TENTATIVAS + 1):
            self.cliente_com_pin("2345")

    def test_limitador_libera_apos_a_janela(self):
        """Cada tentativa expira sozinha ao fim da janela deslizante."""
        agora = [100.0]
        limitador = LimitadorTentativas(limite=2, janela_segundos=60, relogio=lambda: agora[0])
        self.assertIsNone(limitador.reservar("ip"))
        agora[0] = 130.0
        self.assertIsNone(limitador.reservar("ip"))
        self.assertEqual(limitador.reservar("ip"), 30)
        self.assertIsNone(limitador.reservar("outro-ip"))
        agora[0] = 160.0
        self.assertIsNone(limitador.reservar("ip"))
        self.assertEqual(limitador.reservar("ip"), 30)

    def test_limitador_nao_cresce_sem_limite(self):
        """Endereços novos não aumentam a memória além do máximo configurado."""
        limitador = LimitadorTentativas(
            limite=1, janela_segundos=60, maximo_enderecos=3, relogio=lambda: 0.0
        )
        for numero in range(10):
            limitador.reservar(f"ip-{numero}")
        self.assertLessEqual(len(limitador._tentativas), 3)

    def test_senha_longa_no_login_admin_nao_derruba_a_rota(self):
        """bcrypt recusa mais de 72 bytes; para o login é só uma senha incorreta."""
        resposta = self.client.post(
            "/login-ti", data={"username": "admin", "senha": "a" * 100}, headers=HEADERS
        )
        self.assertEqual(resposta.status_code, 200)
        self.assertIn("Credenciais inválidas", resposta.text)

    def test_cadastro_e_edicao_recusam_senha_admin_longa(self):
        """Senha acima do limite do bcrypt recebe mensagem, não erro interno."""
        admin = self.cliente_admin()
        corpo = {**self.dados_novo_usuario("736419"), "admin": True, "senha_admin": "a" * 100}
        cadastro = admin.post("/usuarios", json=corpo, headers=HEADERS)
        self.assertEqual(cadastro.status_code, 400, cadastro.text)
        edicao = admin.put(
            f"/admin/usuarios/{self.origem_id}",
            json={
                "nome": "Origem",
                "username": "origem",
                "local_id": self.local_id,
                "admin": True,
                "senha_admin": "a" * 100,
            },
            headers=HEADERS,
        )
        self.assertEqual(edicao.status_code, 400, edicao.text)

    def test_promover_a_admin_redefinindo_o_pin(self):
        """Conta sem senha administrativa anterior pode ser promovida junto com novo PIN."""
        admin = self.cliente_admin()
        resposta = admin.put(
            f"/admin/usuarios/{self.origem_id}",
            json={
                "nome": "Origem",
                "username": "origem",
                "local_id": self.local_id,
                "admin": True,
                "pin": "736419",
                "senha_admin": "senha-nova-segura",
            },
            headers=HEADERS,
        )
        self.assertEqual(resposta.status_code, 200, resposta.text)

    def test_login_admin_compara_bcrypt_mesmo_sem_usuario(self):
        """O tempo de resposta não revela se o nome de usuário existe."""
        for corpo in (
            {"username": "nao-existe", "senha": "x"},
            {"username": "origem", "senha": "x"},
        ):
            with mock.patch("bcrypt.checkpw", wraps=bcrypt.checkpw) as comparacoes:
                self.client.post("/login-ti", data=corpo, headers=HEADERS)
            self.assertEqual(comparacoes.call_count, 1, corpo)

    def test_respostas_trazem_csp_sem_origens_externas(self):
        """Todas as telas funcionam só com recursos do próprio sistema."""
        politica = self.client.get("/login").headers["content-security-policy"]
        self.assertIn("default-src 'self'", politica)
        self.assertIn("frame-ancestors 'none'", politica)
        self.assertNotIn("https:", politica)

    def test_paginas_nao_ficam_em_cache_e_estaticos_versionados_ficam(self):
        """Dados pessoais somem ao sair; CSS e JS versionados não são baixados de novo."""
        pagina = self.cliente_com_pin("2345").get("/minha-area")
        self.assertEqual(pagina.headers["cache-control"], "no-store")
        endereco = re.search(r'href="(/static/tailwind\.css\?v=[0-9a-f]+)"', pagina.text).group(1)
        estatico = self.client.get(endereco)
        self.assertEqual(estatico.status_code, 200)
        self.assertIn("immutable", estatico.headers["cache-control"])

    def test_documentacao_da_api_nao_fica_publica(self):
        """As telas interativas da API não ficam expostas a quem não fez login."""
        for rota in ("/docs", "/redoc", "/openapi.json"):
            self.assertEqual(self.client.get(rota).status_code, 404, rota)

    def test_templates_usam_cabecalho_e_recursos_locais(self):
        """Toda tela carrega o mesmo CSS, sem depender de CDNs."""
        for arquivo in sorted((PROJECT_ROOT / "templates").glob("*.html")):
            if arquivo.name.startswith("_"):
                continue
            with self.subTest(tela=arquivo.name):
                html = arquivo.read_text(encoding="utf-8")
                self.assertIn('{% include "_head.html" %}', html)
                self.assertNotRegex(html, r'(?:src|href)="https?://')
                self.assertNotIn("<style", html)

    def test_selects_seguem_o_padrao_visual(self):
        """Select nativo usa a classe de campo; lista longa usa o combobox pesquisável."""
        for arquivo in sorted((PROJECT_ROOT / "templates").glob("*.html")):
            for select in re.findall(r"<select\b[^>]*>", arquivo.read_text(encoding="utf-8")):
                with self.subTest(tela=arquivo.name, select=select[:70]):
                    self.assertRegex(select, r"data-busca|class=\"campo-pesquisa[\" ]")

    def test_todos_os_icones_usados_estao_no_css_local(self):
        """Ícone novo sem regenerar o CSS apareceria em branco."""
        css = (PROJECT_ROOT / "static" / "tailwind.css").read_text(encoding="utf-8")
        fontes = [
            *(PROJECT_ROOT / "templates").glob("*.html"),
            *(PROJECT_ROOT / "static").glob("*.js"),
        ]
        for arquivo in fontes:
            for estilo, nome in re.findall(
                r"fa-(solid|regular) fa-([a-z0-9-]+)", arquivo.read_text(encoding="utf-8")
            ):
                with self.subTest(icone=f"{estilo} {nome}"):
                    self.assertRegex(css, rf"\.fa-{estilo}\.fa-{nome}\b|\.fa-{nome}\.fa-{estilo}\b")

    def criar_supervisor(self, pin, username, local_id):
        """Cria um supervisor e devolve a sessão autenticada por PIN."""
        with main.SessionLocal() as db:
            db.add(
                models.Usuario(
                    nome=f"Supervisor {username}",
                    username=username,
                    pin=main.gerar_hash(pin),
                    pin_fingerprint=main.gerar_impressao_pin(pin),
                    pin_provisorio=False,
                    local_id=local_id,
                    admin=False,
                    supervisor=True,
                    ativo=True,
                )
            )
            db.commit()
        return self.cliente_com_pin(pin)

    def criar_unidade(self, nome="Outra unidade"):
        with main.SessionLocal() as db:
            local = models.Local(nome=nome, ativo=True)
            db.add(local)
            db.commit()
            return local.id

    def assertDetalhesSomenteLeitura(self, resposta):
        """A tela mostra os dados sem nenhum controle de alteração."""
        self.assertEqual(resposta.status_code, 200, resposta.text)
        self.assertIn("Notebook", resposta.text)
        self.assertIn("Histórico de Movimentações", resposta.text)
        for controle in (
            "formEditar",
            "alterarStatusEquipamento",
            "Salvar",
            "Inativar",
            "/bipar/",
            "<input",
            "<textarea",
        ):
            self.assertNotIn(controle, resposta.text)

    def test_responsavel_ve_detalhes_somente_leitura(self):
        """Quem está com o equipamento consulta os detalhes sem poder alterá-los."""
        resposta = self.cliente_com_pin("2345").get(f"/equipamento/{self.equipamento_id}")
        self.assertDetalhesSomenteLeitura(resposta)
        self.assertIn('href="/minha-area"', resposta.text)

    def test_outro_usuario_nao_ve_detalhes(self):
        """Usuário comum só acessa o que está sob sua guarda."""
        resposta = self.cliente_com_pin("3456").get(f"/equipamento/{self.equipamento_id}")
        self.assertEqual(resposta.status_code, 403)

    def test_responsavel_nao_ve_equipamento_inativo(self):
        """O acesso acompanha a Minha área, que lista apenas equipamentos ativos."""
        with main.SessionLocal() as db:
            db.get(models.Equipamento, self.equipamento_id).ativo = False
            db.commit()
        resposta = self.cliente_com_pin("2345").get(f"/equipamento/{self.equipamento_id}")
        self.assertEqual(resposta.status_code, 403)

    def test_supervisor_ve_detalhes_da_propria_unidade_somente_leitura(self):
        supervisor = self.criar_supervisor("5678", "sup", self.local_id)
        resposta = supervisor.get(f"/equipamento/{self.equipamento_id}")
        self.assertDetalhesSomenteLeitura(resposta)
        self.assertIn('href="/dashboard"', resposta.text)

    def test_supervisor_nao_ve_detalhes_de_outra_unidade(self):
        supervisor = self.criar_supervisor("5678", "sup", self.criar_unidade())
        self.assertEqual(supervisor.get(f"/equipamento/{self.equipamento_id}").status_code, 403)

    def assertMenuPadrao(self, resposta, item_ativo=None):
        """Toda página logada abre o mesmo menu e não oferece atalhos no cabeçalho."""
        self.assertEqual(resposta.status_code, 200, resposta.text)
        texto = resposta.text
        self.assertEqual(texto.count('id="botaoMenu"'), 1)
        self.assertEqual(texto.count('id="menuPrincipal"'), 1)
        self.assertIn("/logout", texto)
        self.assertNotIn("fa-arrow-left", texto)
        cabecalho = re.search(r"<header.*?</header>", texto, re.DOTALL).group(0)
        self.assertNotIn("<a ", cabecalho)
        self.assertNotIn("/logout", cabecalho)
        ativos = re.findall(r'<a href="([^"]+)"[^>]*aria-current="page"', texto)
        self.assertEqual(ativos, [item_ativo] if item_ativo else [])

    def test_admin_ve_menu_completo_em_todas_as_paginas(self):
        cliente = self.cliente_admin()
        links = (
            "/dashboard",
            "/minha-area",
            "/admin/cadastros",
            "/admin/administracao?aba=usuarios",
            "/admin/relatorios",
            "/admin/qrcodes",
            "/admin/auditoria",
            "/admin/backup",
        )
        paginas = (
            ("/dashboard", "/dashboard"),
            ("/minha-area", "/minha-area"),
            ("/admin/cadastros", "/admin/cadastros"),
            ("/admin/administracao", "/admin/administracao?aba=usuarios"),
            ("/admin/relatorios", "/admin/relatorios"),
            ("/admin/qrcodes", "/admin/qrcodes"),
            ("/admin/auditoria", "/admin/auditoria"),
            ("/admin/backup", "/admin/backup"),
            (f"/equipamento/{self.equipamento_id}", None),
            (f"/bipar/{self.equipamento_id}", None),
        )
        for caminho, item_ativo in paginas:
            with self.subTest(caminho=caminho):
                resposta = cliente.get(caminho)
                self.assertMenuPadrao(resposta, item_ativo)
                for link in links:
                    self.assertIn(f'href="{link}"', resposta.text)

    def test_funcionario_ve_somente_a_propria_area_no_menu(self):
        cliente = self.cliente_com_pin("2345")
        paginas = (
            ("/minha-area", "/minha-area"),
            (f"/equipamento/{self.equipamento_id}", None),
            (f"/bipar/{self.equipamento_id}", None),
        )
        for caminho, item_ativo in paginas:
            with self.subTest(caminho=caminho):
                resposta = cliente.get(caminho)
                self.assertMenuPadrao(resposta, item_ativo)
                self.assertIn('href="/minha-area"', resposta.text)
                self.assertNotIn('href="/dashboard"', resposta.text)
                self.assertNotIn('href="/admin/', resposta.text)
                self.assertNotIn('href="/login-ti', resposta.text)

    def test_supervisor_ve_painel_da_unidade_sem_links_de_admin(self):
        cliente = self.criar_supervisor("5678", "sup", self.local_id)
        paginas = (
            ("/dashboard", "/dashboard"),
            ("/minha-area", "/minha-area"),
            (f"/equipamento/{self.equipamento_id}", None),
            (f"/bipar/{self.equipamento_id}", None),
        )
        for caminho, item_ativo in paginas:
            with self.subTest(caminho=caminho):
                resposta = cliente.get(caminho)
                self.assertMenuPadrao(resposta, item_ativo)
                self.assertIn("Painel da unidade", resposta.text)
                self.assertIn('href="/dashboard"', resposta.text)
                self.assertNotIn('href="/admin/', resposta.text)

    def test_conta_admin_sem_senha_ve_apenas_entrada_do_painel(self):
        cliente = self.cliente_com_pin("1234")
        for caminho in ("/minha-area", f"/bipar/{self.equipamento_id}"):
            with self.subTest(caminho=caminho):
                resposta = cliente.get(caminho)
                self.assertMenuPadrao(resposta, "/minha-area" if caminho == "/minha-area" else None)
                self.assertIn('href="/login-ti?proxima=/dashboard"', resposta.text)
                self.assertNotIn('href="/admin/', resposta.text)
                self.assertNotIn('href="/dashboard"', resposta.text)

    def criar_conta(self, pin, username="nova", provisorio=True):
        """Cria uma conta comum, por padrão ainda com PIN provisório."""
        with main.SessionLocal() as db:
            usuario = models.Usuario(
                nome="Conta nova",
                username=username,
                pin=main.gerar_hash(pin),
                pin_fingerprint=main.gerar_impressao_pin(pin),
                pin_provisorio=provisorio,
                local_id=self.local_id,
                admin=False,
                ativo=True,
            )
            db.add(usuario)
            db.commit()
            return usuario.id

    def trocar_pin(self, cliente, atual, novo, confirmacao=None, proxima=None):
        dados = {"pin_atual": atual, "novo_pin": novo, "confirmacao": confirmacao or novo}
        if proxima:
            dados["proxima"] = proxima
        return cliente.post("/trocar-pin", data=dados, headers=HEADERS)

    def test_login_aceita_pin_de_seis_digitos_e_rejeita_outros_tamanhos(self):
        self.criar_conta("482915", provisorio=False)
        self.cliente_com_pin("482915")
        for pin in ("123", "12345", "1234567", "12a456"):
            with self.subTest(pin=pin):
                resposta = self.client.post("/login", data={"pin": pin}, headers=HEADERS)
                self.assertEqual(resposta.status_code, 422)

    def test_pin_provisorio_obriga_a_troca_antes_de_qualquer_acao(self):
        self.criar_conta("4821")
        cliente = self.cliente_com_pin("4821")

        pagina = cliente.get("/minha-area", headers=NAVEGADOR)
        self.assertEqual(pagina.status_code, 303)
        self.assertEqual(pagina.headers["location"], "/trocar-pin?proxima=%2Fminha-area")
        self.assertEqual(cliente.get("/minha-area/notificacoes").status_code, 403)
        transferencia = cliente.post(
            "/movimentacoes",
            json={
                "equipamento_id": self.equipamento_id,
                "local_id": self.local_id,
                "responsavel_id": self.destino_id,
            },
            headers=HEADERS,
        )
        self.assertEqual(transferencia.status_code, 403)

        tela = cliente.get("/trocar-pin", headers=NAVEGADOR)
        self.assertEqual(tela.status_code, 200)
        self.assertIn("Crie seu novo PIN", tela.text)
        self.assertEqual(cliente.post("/logout", headers=HEADERS).status_code, 303)

    def test_troca_de_pin_libera_acesso_e_substitui_a_credencial(self):
        usuario_id = self.criar_conta("4821")
        cliente = self.cliente_com_pin("4821")

        resposta = self.trocar_pin(
            cliente, "4821", "736419", proxima=f"/bipar/{self.equipamento_id}"
        )

        self.assertEqual(resposta.status_code, 303, resposta.text)
        self.assertEqual(resposta.headers["location"], f"/bipar/{self.equipamento_id}")
        self.assertEqual(cliente.get("/minha-area", headers=NAVEGADOR).status_code, 200)
        with main.SessionLocal() as db:
            usuario = db.get(models.Usuario, usuario_id)
            self.assertFalse(usuario.pin_provisorio)
            self.assertEqual(usuario.pin_fingerprint, main.gerar_impressao_pin("736419"))
            evento = (
                db.query(models.RegistroAuditoria)
                .filter_by(acao="Troca de PIN", entidade_id=str(usuario_id))
                .one()
            )
        self.assertNotIn("736419", evento.detalhes)
        self.assertNotIn("4821", evento.detalhes)
        antigo = TestClient(main.app, follow_redirects=False)
        self.assertEqual(
            antigo.post("/login", data={"pin": "4821"}, headers=HEADERS).status_code, 200
        )
        self.cliente_com_pin("736419")

    def test_troca_de_pin_ignora_destino_externo(self):
        self.criar_conta("4821")
        cliente = self.cliente_com_pin("4821")
        resposta = self.trocar_pin(cliente, "4821", "736419", proxima="//exemplo.com")
        self.assertEqual(resposta.headers["location"], "/minha-area")

    def test_troca_de_pin_recusa_entradas_invalidas(self):
        usuario_id = self.criar_conta("4821")
        self.criar_conta("593026", username="outra", provisorio=False)
        cliente = self.cliente_com_pin("4821")
        casos = (
            ("9999", "736419", None, "PIN atual"),
            ("4821", "111111", None, "simples"),
            ("4821", "123456", None, "simples"),
            ("4821", "654321", None, "simples"),
            ("4821", "73641", None, "6 números"),
            ("4821", "736419", "736410", "não confere"),
            ("4821", "593026", None, "não está disponível"),
        )
        for atual, novo, confirmacao, mensagem in casos:
            with self.subTest(novo=novo, mensagem=mensagem):
                limitador_troca_pin.limpar()
                resposta = self.trocar_pin(cliente, atual, novo, confirmacao)
                self.assertEqual(resposta.status_code, 400, resposta.text)
                self.assertIn(mensagem, resposta.text)
        with main.SessionLocal() as db:
            self.assertTrue(db.get(models.Usuario, usuario_id).pin_provisorio)

    def test_novo_pin_precisa_ser_diferente_do_atual(self):
        self.criar_conta("482915")
        cliente = self.cliente_com_pin("482915")
        resposta = self.trocar_pin(cliente, "482915", "482915")
        self.assertEqual(resposta.status_code, 400)
        self.assertIn("diferente", resposta.text)

    def test_troca_de_pin_limita_tentativas_por_conta(self):
        self.criar_conta("4821")
        cliente = self.cliente_com_pin("4821")
        for _ in range(5):
            self.assertEqual(self.trocar_pin(cliente, "9999", "736419").status_code, 400)
        bloqueado = self.trocar_pin(cliente, "4821", "736419")
        self.assertEqual(bloqueado.status_code, 429)
        self.assertIn("Retry-After", bloqueado.headers)

    def test_erros_de_digitacao_nao_consomem_tentativas_da_troca(self):
        self.criar_conta("4821")
        cliente = self.cliente_com_pin("4821")
        for _ in range(8):
            self.assertEqual(self.trocar_pin(cliente, "4821", "736419", "000000").status_code, 400)
        self.assertEqual(self.trocar_pin(cliente, "4821", "736419").status_code, 303)

    def test_tela_de_troca_exige_login_e_usa_o_menu_padrao(self):
        anonimo = self.client.get("/trocar-pin", headers=NAVEGADOR)
        self.assertEqual(anonimo.status_code, 303)
        self.assertEqual(anonimo.headers["location"], "/login")
        tela = self.cliente_com_pin("2345").get("/trocar-pin", headers=NAVEGADOR)
        self.assertMenuPadrao(tela, "/trocar-pin")
        self.assertNotIn("Crie seu novo PIN", tela.text)

    def test_outra_sessao_e_liberada_depois_da_troca(self):
        self.criar_conta("4821")
        primeira = self.cliente_com_pin("4821")
        segunda = self.cliente_com_pin("4821")
        self.trocar_pin(primeira, "4821", "736419")
        retorno = segunda.get("/trocar-pin?proxima=/minha-area", headers=NAVEGADOR)
        self.assertEqual(retorno.status_code, 303)
        self.assertEqual(retorno.headers["location"], "/minha-area")
        self.assertEqual(segunda.get("/minha-area", headers=NAVEGADOR).status_code, 200)

    def test_pin_definido_pelo_admin_fica_provisorio(self):
        admin = self.cliente_admin()
        criado = admin.post("/usuarios", json=self.dados_novo_usuario("736419"), headers=HEADERS)
        self.assertEqual(criado.status_code, 200, criado.text)
        redefinido = admin.put(
            f"/admin/usuarios/{self.origem_id}",
            json={
                "nome": "Origem",
                "username": "origem",
                "local_id": self.local_id,
                "pin": "482915",
            },
            headers=HEADERS,
        )
        self.assertEqual(redefinido.status_code, 200, redefinido.text)
        with main.SessionLocal() as db:
            self.assertTrue(db.get(models.Usuario, criado.json()["id"]).pin_provisorio)
            self.assertTrue(db.get(models.Usuario, self.origem_id).pin_provisorio)
        self.assertIn("PIN provisório", admin.get("/admin/administracao?aba=usuarios").text)

    def test_cadastro_recusa_pin_de_quatro_digitos_e_pin_simples(self):
        admin = self.cliente_admin()
        curto = admin.post("/usuarios", json=self.dados_novo_usuario("7364"), headers=HEADERS)
        self.assertEqual(curto.status_code, 422)
        simples = admin.post("/usuarios", json=self.dados_novo_usuario("222222"), headers=HEADERS)
        self.assertEqual(simples.status_code, 400)

    def test_login_administrativo_nao_exige_a_troca_do_pin(self):
        """Quem entra só pela senha pode não lembrar o PIN e não pode ficar trancado."""
        with main.SessionLocal() as db:
            db.get(models.Usuario, self.admin_id).pin_provisorio = True
            db.commit()
        painel = self.cliente_admin().get("/dashboard", headers=NAVEGADOR)
        self.assertEqual(painel.status_code, 200)

    def test_limite_em_duas_janelas(self):
        agora = [0.0]
        relogio = lambda: agora[0]  # noqa: E731
        limitador = LimitadorJanelas(
            LimitadorTentativas(limite=2, janela_segundos=10, relogio=relogio),
            LimitadorTentativas(limite=3, janela_segundos=100, relogio=relogio),
        )
        self.assertIsNone(limitador.reservar("ip"))
        self.assertIsNone(limitador.reservar("ip"))
        self.assertIsNotNone(limitador.reservar("ip"))  # janela curta cheia
        agora[0] = 11.0
        self.assertIsNone(limitador.reservar("ip"))  # curta liberou; longa com 3
        agora[0] = 22.0
        espera = limitador.reservar("ip")  # curta livre, mas a longa segue cheia
        self.assertEqual(espera, 78)
        agora[0] = 23.0
        limitador.liberar("ip")
        self.assertIsNone(limitador.reservar("ip"))

    def test_bloqueio_na_janela_longa_nao_consome_a_curta(self):
        agora = [0.0]
        relogio = lambda: agora[0]  # noqa: E731
        curta = LimitadorTentativas(limite=2, janela_segundos=10, relogio=relogio)
        longa = LimitadorTentativas(limite=1, janela_segundos=100, relogio=relogio)
        limitador = LimitadorJanelas(curta, longa)
        self.assertIsNone(limitador.reservar("ip"))
        self.assertIsNotNone(limitador.reservar("ip"))  # recusada pela longa
        self.assertIsNone(curta.reservar("ip"))  # a recusa devolveu a vaga da curta

    def test_visitante_sem_login_vai_para_o_login(self):
        resposta = self.client.get(f"/equipamento/{self.equipamento_id}")
        self.assertEqual(resposta.status_code, 303)
        self.assertEqual(
            resposta.headers["location"], f"/login?proxima=/equipamento/{self.equipamento_id}"
        )

    def test_admin_com_pin_precisa_da_senha_para_equipamento_de_terceiros(self):
        resposta = self.cliente_com_pin("1234").get(f"/equipamento/{self.equipamento_id}")
        self.assertEqual(resposta.status_code, 303)
        self.assertTrue(resposta.headers["location"].startswith("/login-ti"))

    def test_admin_continua_editando_nos_detalhes(self):
        resposta = self.cliente_admin().get(f"/equipamento/{self.equipamento_id}")
        self.assertEqual(resposta.status_code, 200)
        for controle in ("formEditar", "alterarStatusEquipamento", "Salvar", "/bipar/"):
            self.assertIn(controle, resposta.text)

    def test_responsavel_e_supervisor_nao_alteram_equipamento(self):
        """Mesmo chamando as rotas diretamente, nada muda sem a sessão administrativa."""
        rota = f"/equipamento/{self.equipamento_id}"
        edicao = {"nome": "Alterado", "patrimonio": None, "numero_serie": None, "observacao": None}
        sessoes = (
            self.cliente_com_pin("2345"),
            self.criar_supervisor("5678", "sup", self.local_id),
        )
        for sessao in sessoes:
            self.assertEqual(sessao.put(rota, json=edicao, headers=HEADERS).status_code, 403)
            self.assertEqual(
                sessao.patch(f"{rota}/status", json={"ativo": False}, headers=HEADERS).status_code,
                403,
            )
            self.assertEqual(sessao.delete(rota, headers=HEADERS).status_code, 403)
        with main.SessionLocal() as db:
            equipamento = db.get(models.Equipamento, self.equipamento_id)
            self.assertEqual(equipamento.nome, "Notebook")
            self.assertTrue(equipamento.ativo)

    def test_minha_area_tem_link_para_detalhes(self):
        pagina = self.cliente_com_pin("2345").get("/minha-area")
        self.assertIn(f'href="/equipamento/{self.equipamento_id}"', pagina.text)

    def test_painel_do_supervisor_tem_link_para_detalhes_sem_acoes_de_admin(self):
        supervisor = self.criar_supervisor("5678", "sup", self.local_id)
        pagina = supervisor.get("/dashboard", params={"consulta": "1"})
        self.assertIn(f'href="/equipamento/{self.equipamento_id}"', pagina.text)
        self.assertIn("Ver detalhes", pagina.text)
        self.assertNotIn("Editar equipamento", pagina.text)
        self.assertNotIn("Transferir equipamento", pagina.text)

    def test_navegador_recebe_pagina_de_erro_e_interface_recebe_json(self):
        """O fetch das telas continua lendo detail; quem navega vê uma página."""
        html = {"Accept": "text/html,application/xhtml+xml"}
        pagina = self.client.get("/nao-existe", headers=html)
        self.assertEqual(pagina.status_code, 404)
        self.assertIn("text/html", pagina.headers["content-type"])
        self.assertIn("Página não encontrada", pagina.text)

        origem = self.cliente_com_pin("2345")
        equipamento = origem.get("/bipar/nao-existe", headers=html)
        self.assertEqual(equipamento.status_code, 404)
        self.assertIn("Equipamento não encontrado!", equipamento.text)

        chamada = origem.get("/bipar/nao-existe")
        self.assertEqual(chamada.json(), {"detail": "Equipamento não encontrado!"})

    def test_erro_interno_nao_expoe_detalhes(self):
        """A falha inesperada vira página genérica, sem o texto da exceção."""
        cliente = TestClient(main.app, follow_redirects=False, raise_server_exceptions=False)
        self.assertEqual(
            cliente.post("/login", data={"pin": "2345"}, headers=HEADERS).status_code, 303
        )
        with mock.patch(
            "trackit.routers.sessoes.usuario_ativo", side_effect=RuntimeError("segredo-interno")
        ):
            pagina = cliente.get("/minha-area", headers={"Accept": "text/html"})
            chamada = cliente.get("/minha-area")
        self.assertEqual(pagina.status_code, 500)
        self.assertIn("Algo deu errado", pagina.text)
        self.assertNotIn("segredo-interno", pagina.text)
        self.assertEqual(chamada.status_code, 500)
        self.assertNotIn("segredo-interno", chamada.text)

    def test_cadastro_com_contas_migradas_nao_compara_bcrypt(self):
        """Contas com impressão resolvem a unicidade pelo índice, sem bcrypt por conta."""
        admin = self.cliente_admin()
        with mock.patch("bcrypt.checkpw", wraps=bcrypt.checkpw) as comparacoes:
            resposta = admin.post(
                "/usuarios", json=self.dados_novo_usuario("736419"), headers=HEADERS
            )
        self.assertEqual(resposta.status_code, 200, resposta.text)
        self.assertEqual(comparacoes.call_count, 0)

    def test_redefinir_pin_com_contas_migradas_nao_compara_bcrypt(self):
        """Redefinir PIN de usuário comum também dispensa bcrypt nas contas migradas."""
        admin = self.cliente_admin()
        corpo = {"nome": "Origem", "username": "origem", "local_id": self.local_id, "pin": "736419"}
        with mock.patch("bcrypt.checkpw", wraps=bcrypt.checkpw) as comparacoes:
            resposta = admin.put(f"/admin/usuarios/{self.origem_id}", json=corpo, headers=HEADERS)
        self.assertEqual(resposta.status_code, 200, resposta.text)
        self.assertEqual(comparacoes.call_count, 0)

    def test_pin_repetido_continua_rejeitado(self):
        """A otimização mantém a recusa de PIN em uso, inclusive em conta inativa."""
        admin = self.cliente_admin()
        with main.SessionLocal() as db:
            db.get(models.Usuario, self.destino_id).ativo = False
            db.commit()
        with main.SessionLocal() as db:
            for usuario_id, pin in ((self.origem_id, "593026"), (self.destino_id, "482915")):
                db.get(models.Usuario, usuario_id).pin_fingerprint = main.gerar_impressao_pin(pin)
            db.commit()
        for pin in ("593026", "482915"):
            resposta = admin.post("/usuarios", json=self.dados_novo_usuario(pin), headers=HEADERS)
            self.assertEqual(resposta.status_code, 409, resposta.text)

    def test_pin_de_conta_legada_continua_rejeitado(self):
        """Conta sem impressão só pode ser comparada por bcrypt, uma vez por conta."""
        admin = self.cliente_admin()
        with main.SessionLocal() as db:
            destino = db.get(models.Usuario, self.destino_id)
            destino.pin = main.gerar_hash("482915")
            destino.pin_fingerprint = None
            db.commit()
        with mock.patch("bcrypt.checkpw", wraps=bcrypt.checkpw) as comparacoes:
            repetido = admin.post(
                "/usuarios", json=self.dados_novo_usuario("482915"), headers=HEADERS
            )
            self.assertEqual(repetido.status_code, 409, repetido.text)
            self.assertEqual(comparacoes.call_count, 1)
            livre = admin.post("/usuarios", json=self.dados_novo_usuario("736419"), headers=HEADERS)
        self.assertEqual(livre.status_code, 200, livre.text)
        self.assertEqual(comparacoes.call_count, 2)

    def test_editar_mantendo_o_proprio_pin_e_permitido(self):
        """A busca de duplicidade ignora o próprio usuário em edição."""
        admin = self.cliente_admin()
        with main.SessionLocal() as db:
            origem = db.get(models.Usuario, self.origem_id)
            origem.pin_fingerprint = main.gerar_impressao_pin("593026")
            db.commit()
        corpo = {"nome": "Origem", "username": "origem", "local_id": self.local_id, "pin": "593026"}
        resposta = admin.put(f"/admin/usuarios/{self.origem_id}", json=corpo, headers=HEADERS)
        self.assertEqual(resposta.status_code, 200, resposta.text)

    def test_dashboard_nao_exibe_numero_de_serie_nem_setor(self):
        """A tabela omite as duas colunas, mas a busca por número de série segue valendo."""
        with main.SessionLocal() as db:
            setor = models.Setor(nome="Setor oculto", ativo=True)
            db.add(setor)
            db.flush()
            equipamento = db.get(models.Equipamento, self.equipamento_id)
            equipamento.numero_serie = "SERIE-OCULTA"
            equipamento.setor_atual_id = setor.id
            db.commit()
        admin = self.cliente_admin()
        pagina = admin.get("/dashboard", params={"consulta": "1"})
        self.assertEqual(pagina.status_code, 200)
        self.assertIn("Notebook", pagina.text)
        for trecho in (
            "Nº de Série",
            'data-label="Nº de série"',
            'data-label="Setor"',
            ">SERIE-OCULTA<",
        ):
            self.assertNotIn(trecho, pagina.text)
        busca = admin.get("/dashboard", params={"busca": "SERIE-OCULTA"})
        self.assertIn("Notebook", busca.text)

    def test_login_admin_rejeita_pin_e_aceita_senha_exclusiva(self):
        """PIN pessoal não abre o painel, mas a credencial administrativa abre."""
        resposta = self.client.post(
            "/login-ti", data={"username": "admin", "senha": "1234"}, headers=HEADERS
        )
        self.assertEqual(resposta.status_code, 200)
        self.assertIn("Credenciais inválidas", resposta.text)

        resposta = self.client.post(
            "/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS
        )
        self.assertEqual(resposta.status_code, 303)
        self.assertEqual(resposta.headers["location"], "/dashboard")
        self.assertIn("Max-Age=36000", resposta.headers.get("set-cookie", ""))

    def test_pin_admin_abre_apenas_area_pessoal_e_exige_senha_no_painel(self):
        """O PIN do admin concede a área pessoal e mantém a segunda barreira."""
        cliente = self.cliente_com_pin("1234")
        dashboard = cliente.get("/dashboard", follow_redirects=False)
        self.assertEqual(dashboard.status_code, 303)
        self.assertEqual(dashboard.headers["location"], "/login-ti?proxima=%2Fdashboard")

        login_admin = cliente.post(
            "/login-ti",
            data={"username": "admin", "senha": "senha-segura-123", "proxima": "/dashboard"},
            headers=HEADERS,
        )
        self.assertEqual(login_admin.status_code, 303)
        self.assertEqual(login_admin.headers["location"], "/dashboard")
        self.assertEqual(cliente.get("/dashboard").status_code, 200)

    def test_tela_bipar_oferece_retornos_corretos_por_perfil(self):
        """A tela de QR oferece acesso correto antes e depois da senha admin."""
        funcionario = self.cliente_com_pin("2345")
        resposta_funcionario = funcionario.get(f"/bipar/{self.equipamento_id}")
        self.assertIn("Minha área", resposta_funcionario.text)
        self.assertNotIn("Painel de ativos", resposta_funcionario.text)

        admin = self.cliente_com_pin("1234")
        resposta_pin_admin = admin.get(f"/bipar/{self.equipamento_id}")
        self.assertIn("Entrar no painel admin", resposta_pin_admin.text)
        self.assertNotIn("Painel de ativos", resposta_pin_admin.text)
        admin.post(
            "/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS
        )
        resposta_admin = admin.get(f"/bipar/{self.equipamento_id}")
        self.assertIn("Painel de ativos", resposta_admin.text)

    def test_login_limpa_dados_de_sessao_anteriores(self):
        """Dados do cookie pré-login não sobrevivem quando a autenticação ocorre."""
        signer = TimestampSigner(main.APP_SECRET_KEY)
        sessao_antiga = base64.b64encode(
            json.dumps({"dado_pre_autenticacao": "nao-preservar"}).encode()
        )
        self.client.cookies.set(
            "session", signer.sign(sessao_antiga).decode(), domain="testserver", path="/"
        )
        resposta = self.client.post("/login", data={"pin": "2345"}, headers=HEADERS)
        self.assertEqual(resposta.status_code, 303)
        cookie = resposta.headers["set-cookie"].split(";", 1)[0].split("=", 1)[1]
        sessao_nova = json.loads(base64.b64decode(signer.unsign(cookie)))
        self.assertNotIn("dado_pre_autenticacao", sessao_nova)
        self.assertEqual(sessao_nova["usuario_id"], self.origem_id)

    def test_migracao_remove_senha_admin_copiada_do_pin(self):
        """Migração idempotente apaga somente a credencial antiga idêntica ao PIN."""
        with main.SessionLocal() as db:
            admin = db.query(models.Usuario).filter_by(id=self.admin_id).one()
            admin.senha_admin = admin.pin
            db.commit()
        main.preparar_banco()
        with main.SessionLocal() as db:
            admin = db.query(models.Usuario).filter_by(id=self.admin_id).one()
            self.assertIsNone(admin.senha_admin)

    def test_logout_exige_post_e_origem_confiavel(self):
        """GET não encerra sessão; POST local encerra e origem externa é rejeitada."""
        cliente = self.cliente_com_pin("2345")
        self.assertEqual(cliente.get("/logout").status_code, 405)
        resposta = cliente.post("/logout", headers=HEADERS)
        self.assertEqual(resposta.status_code, 303)
        self.assertNotIn("session", cliente.cookies)
        resposta = cliente.post("/logout", headers={"Origin": "https://site-externo.example"})
        self.assertEqual(resposta.status_code, 403)

    def test_usuario_comum_nao_acessa_tela_admin(self):
        """Usuário autenticado sem perfil admin volta à área pessoal."""
        cliente = self.cliente_com_pin("2345")
        resposta = cliente.get("/admin/cadastros", follow_redirects=False)
        self.assertEqual(resposta.status_code, 303)
        self.assertEqual(resposta.headers["location"], "/minha-area")

    def test_equipamento_inativado_pode_ser_encontrado_e_reativado(self):
        """Inativar mantém cadastro e permite encontrá-lo e reativá-lo no filtro."""
        admin = TestClient(main.app, follow_redirects=False)
        login = admin.post(
            "/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS
        )
        self.assertEqual(login.status_code, 303)

        inativar = admin.patch(
            f"/equipamento/{self.equipamento_id}/status",
            json={"ativo": False},
            headers=HEADERS,
        )
        self.assertEqual(inativar.status_code, 200, inativar.text)
        with main.SessionLocal() as db:
            equipamento = db.query(models.Equipamento).filter_by(id=self.equipamento_id).one()
            self.assertFalse(equipamento.ativo)

        ativos = admin.get("/dashboard?status_equipamento=ativos")
        inativos = admin.get("/dashboard?status_equipamento=inativos")
        self.assertNotIn("Notebook", ativos.text)
        self.assertIn("Notebook", inativos.text)
        self.assertIn("Inativo", inativos.text)

        reativar = admin.patch(
            f"/equipamento/{self.equipamento_id}/status",
            json={"ativo": True},
            headers=HEADERS,
        )
        self.assertEqual(reativar.status_code, 200, reativar.text)
        self.assertIn("Notebook", admin.get("/dashboard?consulta=1").text)

    def inativar_equipamento_no_banco(self):
        """Deixa o equipamento apto à exclusão sem passar pela interface."""
        with main.SessionLocal() as db:
            db.get(models.Equipamento, self.equipamento_id).ativo = False
            db.commit()

    def registrar_movimentacao_no_banco(self):
        """Grava uma movimentação concluída para o equipamento de teste."""
        with main.SessionLocal() as db:
            db.add(
                models.HistoricoMovimentacao(
                    equipamento_id=self.equipamento_id,
                    entregador_id=self.origem_id,
                    responsavel_id=self.destino_id,
                    local_id=self.local_id,
                    data_hora="01/01/2026 10:00:00",
                )
            )
            db.commit()

    def excluir_equipamento(self, cliente):
        return cliente.post(f"/equipamento/{self.equipamento_id}/excluir", headers=HEADERS)

    def assertEquipamentoExiste(self):
        with main.SessionLocal() as db:
            self.assertIsNotNone(db.get(models.Equipamento, self.equipamento_id))

    def test_exclui_equipamento_inativo_sem_movimentacoes(self):
        """A exclusão remove cadastro e etiqueta e mantém o rastro na auditoria."""
        with main.SessionLocal() as db:
            equipamento = db.get(models.Equipamento, self.equipamento_id)
            equipamento.ativo = False
            equipamento.patrimonio = "PAT-77"
            equipamento.numero_serie = "SER-88"
            db.commit()
        etiqueta = Path("qrcodes", f"{self.equipamento_id}.png")
        etiqueta.write_bytes(b"png")

        resposta = self.excluir_equipamento(self.cliente_admin())

        self.assertEqual(resposta.status_code, 200, resposta.text)
        self.assertFalse(etiqueta.exists())
        with main.SessionLocal() as db:
            self.assertIsNone(db.get(models.Equipamento, self.equipamento_id))
            evento = (
                db.query(models.RegistroAuditoria)
                .filter_by(entidade="Equipamento", entidade_id=self.equipamento_id)
                .one()
            )
        self.assertEqual(evento.acao, "Exclusão")
        for dado in ("Notebook", "PAT-77", "SER-88"):
            self.assertIn(dado, evento.detalhes)

    def test_nao_exclui_equipamento_ativo(self):
        resposta = self.excluir_equipamento(self.cliente_admin())
        self.assertEqual(resposta.status_code, 409)
        self.assertIn("Inative", resposta.json()["detail"])
        self.assertEquipamentoExiste()

    def test_nao_exclui_equipamento_com_movimentacao(self):
        self.inativar_equipamento_no_banco()
        self.registrar_movimentacao_no_banco()
        resposta = self.excluir_equipamento(self.cliente_admin())
        self.assertEqual(resposta.status_code, 409)
        self.assertIn("movimentações", resposta.json()["detail"])
        self.assertEquipamentoExiste()

    def test_nao_exclui_equipamento_com_transferencia_pendente(self):
        with main.SessionLocal() as db:
            db.get(models.Equipamento, self.equipamento_id).ativo = False
            db.add(
                models.TransferenciaPendente(
                    equipamento_id=self.equipamento_id,
                    entregador_id=self.origem_id,
                    responsavel_id=self.destino_id,
                    local_id=self.local_id,
                    data_hora="01/01/2026 10:00:00",
                )
            )
            db.commit()
        resposta = self.excluir_equipamento(self.cliente_admin())
        self.assertEqual(resposta.status_code, 409)
        self.assertIn("pendente", resposta.json()["detail"])
        self.assertEquipamentoExiste()

    def test_exclusao_exige_sessao_administrativa(self):
        self.inativar_equipamento_no_banco()
        clientes = (
            TestClient(main.app, follow_redirects=False),
            self.cliente_com_pin("2345"),
            self.cliente_com_pin("1234"),
            self.criar_supervisor("5678", "sup", self.local_id),
        )
        for cliente in clientes:
            self.assertEqual(self.excluir_equipamento(cliente).status_code, 403)
        self.assertEquipamentoExiste()

    def test_exclusao_de_equipamento_inexistente(self):
        resposta = self.cliente_admin().post("/equipamento/nao-existe/excluir", headers=HEADERS)
        self.assertEqual(resposta.status_code, 404)

    def test_botao_excluir_aparece_somente_quando_permitido(self):
        admin = self.cliente_admin()
        rota = f"/equipamento/{self.equipamento_id}"
        self.assertNotIn("excluirEquipamento", admin.get(rota).text)

        self.inativar_equipamento_no_banco()
        apto = admin.get(rota).text
        self.assertIn("excluirEquipamento", apto)
        self.assertNotIn("não podem ser excluídos", apto)

        self.registrar_movimentacao_no_banco()
        bloqueado = admin.get(rota).text
        self.assertNotIn("excluirEquipamento", bloqueado)
        self.assertIn("não podem ser excluídos", bloqueado)

    def test_nao_inativa_equipamento_com_transferencia_pendente(self):
        """Não permitir inativação enquanto o estado depende de aceite pendente."""
        remetente = self.cliente_com_pin("2345")
        self.assertEqual(
            remetente.post(
                "/movimentacoes",
                json={
                    "equipamento_id": self.equipamento_id,
                    "local_id": self.local_id,
                    "responsavel_id": self.destino_id,
                },
                headers=HEADERS,
            ).status_code,
            200,
        )

        admin = TestClient(main.app, follow_redirects=False)
        admin.post(
            "/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS
        )
        resposta = admin.patch(
            f"/equipamento/{self.equipamento_id}/status",
            json={"ativo": False},
            headers=HEADERS,
        )
        self.assertEqual(resposta.status_code, 409)
        with main.SessionLocal() as db:
            equipamento = db.query(models.Equipamento).filter_by(id=self.equipamento_id).one()
            self.assertTrue(equipamento.ativo)

    def test_notificacoes_de_transferencia_sao_apenas_do_destinatario(self):
        """A notificação do pedido não revela detalhes ao remetente ou a terceiros."""
        remetente = self.cliente_com_pin("2345")
        criada = remetente.post(
            "/movimentacoes",
            json={
                "equipamento_id": self.equipamento_id,
                "local_id": self.local_id,
                "responsavel_id": self.destino_id,
            },
            headers=HEADERS,
        )
        self.assertEqual(criada.status_code, 200, criada.text)

        destinatario = self.cliente_com_pin("3456")
        avisos = destinatario.get("/minha-area/notificacoes")
        self.assertEqual(avisos.status_code, 200)
        self.assertEqual(avisos.json()["total"], 1)
        self.assertEqual(avisos.json()["transferencias"][0]["equipamento"], "Notebook")
        self.assertEqual(remetente.get("/minha-area/notificacoes").json()["total"], 0)

    def test_backup_exige_admin_e_download_e_valido(self):
        """Somente admin baixa backup e a resposta é um banco SQLite identificável."""
        funcionario = self.cliente_com_pin("2345")
        self.assertEqual(funcionario.get("/admin/backup").status_code, 403)

        admin = TestClient(main.app, follow_redirects=False)
        admin.post(
            "/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS
        )
        pagina = admin.get("/admin/backup")
        self.assertEqual(pagina.status_code, 200)
        self.assertIn("Restaurar uma cópia", pagina.text)
        arquivo = admin.post("/admin/backup/criar", headers=HEADERS)
        self.assertEqual(arquivo.status_code, 200)
        self.assertEqual(arquivo.content[:16], b"SQLite format 3\x00")

    def test_restauracao_com_falha_recupera_os_dados_anteriores(self):
        """Se a migração falhar, nada gravado no banco recebido sobrevive à reversão."""
        admin = self.cliente_admin()
        backup = admin.post("/admin/backup/criar", headers=HEADERS)
        with main.SessionLocal() as db:
            db.get(models.Equipamento, self.equipamento_id).nome = "Dado atual"
            db.commit()

        chamadas = []

        def migrar_com_falha():
            chamadas.append(1)
            main.preparar_banco()
            if len(chamadas) == 1:
                with main.SessionLocal() as db:
                    db.get(models.Equipamento, self.equipamento_id).nome = "Gravado antes da falha"
                    db.commit()
                raise RuntimeError("falha simulada na migração")

        with mock.patch("trackit.routers.backups.preparar_banco", side_effect=migrar_com_falha):
            resposta = admin.post(
                "/admin/backup/restaurar",
                files={"arquivo": ("trackit.db", backup.content, "application/octet-stream")},
                headers=HEADERS,
            )
        self.assertEqual(resposta.status_code, 400, resposta.text)
        self.assertEqual(len(chamadas), 2)
        with main.SessionLocal() as db:
            self.assertEqual(db.get(models.Equipamento, self.equipamento_id).nome, "Dado atual")

    def test_restauracao_retorna_os_dados_salvos_no_backup(self):
        """Arquivo inválido não troca dados; backup íntegro restaura o snapshot."""
        admin = TestClient(main.app, follow_redirects=False)
        admin.post(
            "/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS
        )
        backup = admin.post("/admin/backup/criar", headers=HEADERS)
        self.assertEqual(backup.status_code, 200, backup.text)

        with main.SessionLocal() as db:
            equipamento = db.query(models.Equipamento).filter_by(id=self.equipamento_id).one()
            equipamento.nome = "Nome alterado depois do backup"
            db.commit()

        arquivo_invalido = admin.post(
            "/admin/backup/restaurar",
            files={"arquivo": ("arquivo.db", b"nao e um banco sqlite", "application/octet-stream")},
            headers=HEADERS,
        )
        self.assertEqual(arquivo_invalido.status_code, 400)
        with main.SessionLocal() as db:
            equipamento = db.query(models.Equipamento).filter_by(id=self.equipamento_id).one()
            self.assertEqual(equipamento.nome, "Nome alterado depois do backup")

        restauracao = admin.post(
            "/admin/backup/restaurar",
            files={"arquivo": ("trackit.db", backup.content, "application/octet-stream")},
            headers=HEADERS,
        )
        self.assertEqual(restauracao.status_code, 303, restauracao.text)
        self.assertEqual(restauracao.headers["location"], "/login-ti?restaurado=1")
        with main.SessionLocal() as db:
            equipamento = db.query(models.Equipamento).filter_by(id=self.equipamento_id).one()
            self.assertEqual(equipamento.nome, "Notebook")

    def test_relatorio_csv_e_auditoria_administrativa(self):
        """Relatórios são baixáveis e uma edição gera evento de auditoria consultável."""
        admin = TestClient(main.app, follow_redirects=False)
        admin.post(
            "/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS
        )

        csv = admin.get("/admin/relatorios/equipamentos.csv?status_equipamento=ativos")
        self.assertEqual(csv.status_code, 200)
        self.assertIn("text/csv", csv.headers["content-type"])
        self.assertIn("Notebook", csv.text)

        excel = admin.get("/admin/relatorios/equipamentos.xlsx?status_equipamento=ativos")
        self.assertEqual(excel.status_code, 200)
        self.assertIn("spreadsheetml.sheet", excel.headers["content-type"])
        self.assertEqual(excel.content[:2], b"PK")

        atualizado = admin.put(
            f"/equipamento/{self.equipamento_id}",
            json={
                "nome": "Notebook atualizado",
                "patrimonio": "PAT-77",
                "numero_serie": None,
                "observacao": None,
            },
            headers=HEADERS,
        )
        self.assertEqual(atualizado.status_code, 200, atualizado.text)

        auditoria = admin.get("/admin/auditoria?busca=Notebook")
        self.assertEqual(auditoria.status_code, 200)
        self.assertIn("Admin", auditoria.text)
        self.assertIn("Notebook atualizado", auditoria.text)

    def test_relatorio_aceita_multiplas_unidades_usuarios_e_setores(self):
        """Filtros múltiplos são aplicados na prévia e preservados na exportação."""
        with main.SessionLocal() as db:
            outra_local = models.Local(nome="Unidade alternativa", ativo=True)
            setor_a = models.Setor(nome="Setor A", ativo=True)
            setor_b = models.Setor(nome="Setor B", ativo=True)
            db.add_all([outra_local, setor_a, setor_b])
            db.flush()
            primeiro = db.query(models.Equipamento).filter_by(id=self.equipamento_id).one()
            primeiro.setor_atual_id = setor_a.id
            segundo = models.Equipamento(
                id="22345678-1234-1234-1234-123456789abc",
                nome="Notebook alternativo",
                local_atual_id=outra_local.id,
                responsavel_atual_id=self.destino_id,
                setor_atual_id=setor_b.id,
                ativo=True,
                status_transferencia="concluida",
            )
            db.add(segundo)
            db.commit()
            outro_local_id = outra_local.id
            setor_a_id, setor_b_id = setor_a.id, setor_b.id

        admin = TestClient(main.app, follow_redirects=False)
        admin.post(
            "/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS
        )
        params = [
            ("filtro_local", str(self.local_id)),
            ("filtro_local", str(outro_local_id)),
            ("filtro_usuario", str(self.origem_id)),
            ("filtro_usuario", str(self.destino_id)),
            ("filtro_setor", str(setor_a_id)),
            ("filtro_setor", str(setor_b_id)),
        ]

        relatorio = admin.get("/admin/relatorios", params=params)
        self.assertEqual(relatorio.status_code, 200, relatorio.text)
        self.assertIn("Notebook alternativo", relatorio.text)
        self.assertIn("data-busca-multipla", relatorio.text)
        self.assertGreaterEqual(relatorio.text.count(" selected"), 6)

        csv = admin.get("/admin/relatorios/equipamentos.csv", params=params)
        self.assertEqual(csv.status_code, 200, csv.text)
        self.assertIn("Notebook alternativo", csv.text)
        self.assertIn("Notebook,", csv.text)

    def test_transferencia_interna_aguarda_destinatario_e_registra_historico(self):
        """A custódia muda somente após aceite e só o destinatário pode aceitá-la."""
        remetente = self.cliente_com_pin("2345")
        pacote = {
            "equipamento_id": self.equipamento_id,
            "local_id": self.local_id,
            "responsavel_id": self.destino_id,
        }
        resposta = remetente.post("/movimentacoes", json=pacote, headers=HEADERS)
        self.assertEqual(resposta.status_code, 200, resposta.text)
        self.assertIn("enviada para aceite", resposta.json()["mensagem"])

        with main.SessionLocal() as db:
            equipamento = db.query(models.Equipamento).filter_by(id=self.equipamento_id).one()
            pedido = (
                db.query(models.TransferenciaPendente)
                .filter_by(equipamento_id=self.equipamento_id)
                .one()
            )
            self.assertEqual(equipamento.responsavel_atual_id, self.origem_id)
            self.assertEqual(equipamento.status_transferencia, "pendente")
            pedido_id = pedido.id

        repetida = remetente.post("/movimentacoes", json=pacote, headers=HEADERS)
        self.assertEqual(repetida.status_code, 400)
        self.assertIn("já tem uma transferência", repetida.json()["detail"])

        terceiro = self.cliente_com_pin("2345")
        proibida = terceiro.post(f"/transferencias/{pedido_id}/aceitar", headers=HEADERS)
        self.assertEqual(proibida.status_code, 403)

        destinatario = self.cliente_com_pin("3456")
        aceita = destinatario.post(f"/transferencias/{pedido_id}/aceitar", headers=HEADERS)
        self.assertEqual(aceita.status_code, 200)
        with main.SessionLocal() as db:
            equipamento = db.query(models.Equipamento).filter_by(id=self.equipamento_id).one()
            self.assertEqual(equipamento.responsavel_atual_id, self.destino_id)
            self.assertEqual(equipamento.status_transferencia, "concluida")
            self.assertEqual(
                db.query(models.HistoricoMovimentacao)
                .filter_by(equipamento_id=self.equipamento_id)
                .count(),
                1,
            )
            historico = (
                db.query(models.HistoricoMovimentacao)
                .filter_by(equipamento_id=self.equipamento_id)
                .one()
            )
            self.assertEqual(historico.responsavel_anterior_id, self.origem_id)
            self.assertEqual(historico.responsavel_id, self.destino_id)
            self.assertEqual(historico.local_origem_id, self.local_id)

    def test_destino_externo_conclui_movimentacao_imediatamente(self):
        """Entrega externa atualiza responsável e histórico sem aguardar aceite."""
        remetente = self.cliente_com_pin("2345")
        resposta = remetente.post(
            "/movimentacoes",
            json={
                "equipamento_id": self.equipamento_id,
                "local_id": self.local_id,
                "recebedor_externo": "Transportadora",
            },
            headers=HEADERS,
        )
        self.assertEqual(resposta.status_code, 200, resposta.text)
        with main.SessionLocal() as db:
            equipamento = db.query(models.Equipamento).filter_by(id=self.equipamento_id).one()
            self.assertIsNone(equipamento.responsavel_atual_id)
            self.assertEqual(equipamento.recebedor_externo, "Transportadora")
            self.assertEqual(
                db.query(models.HistoricoMovimentacao)
                .filter_by(equipamento_id=self.equipamento_id)
                .count(),
                1,
            )


if __name__ == "__main__":
    unittest.main()
