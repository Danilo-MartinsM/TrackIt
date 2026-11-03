"""Testes de integração HTTP em banco SQLite temporário e isolado."""

import os
import base64
import atexit
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bcrypt
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner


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


def limpar_ambiente_temporario():
    """Fecha conexões SQLite e remove arquivos criados por esta execução."""
    main.engine.dispose()
    shutil.rmtree(TEST_ROOT, ignore_errors=True)


atexit.register(limpar_ambiente_temporario)


HEADERS = {"Origin": "http://testserver"}


class FluxosDaAplicacaoTests(unittest.TestCase):
    """Verifica regras entre rotas, cookies, banco e templates renderizados."""

    @classmethod
    def setUpClass(cls):
        """Cria um cliente reutilizável; cada teste ainda recebe dados limpos."""
        cls.client = TestClient(main.app, follow_redirects=False)

    def setUp(self):
        """Reconstrói fixtures com dois funcionários, admin e um ativo de teste."""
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
                nome="Admin", username="admin", pin=main.gerar_hash("1234"),
                pin_fingerprint=main.gerar_impressao_pin("1234"),
                senha_admin=main.gerar_hash("senha-segura-123"),
                local_id=self.local.id, admin=True, ativo=True,
            )
            self.origem = models.Usuario(
                nome="Origem", username="origem", pin=main.gerar_hash("2345"),
                pin_fingerprint=main.gerar_impressao_pin("2345"),
                local_id=self.local.id, admin=False, ativo=True,
            )
            self.destino = models.Usuario(
                nome="Destino", username="destino", pin=main.gerar_hash("3456"),
                pin_fingerprint=main.gerar_impressao_pin("3456"),
                local_id=self.local.id, admin=False, ativo=True,
            )
            db.add_all([self.admin, self.origem, self.destino])
            db.flush()
            self.equipamento = models.Equipamento(
                id="12345678-1234-1234-1234-123456789abc", nome="Notebook",
                local_atual_id=self.local.id, responsavel_atual_id=self.origem.id,
                ativo=True, status_transferencia="concluida",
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

    def test_cadastro_com_contas_migradas_nao_compara_bcrypt(self):
        """Contas com impressão resolvem a unicidade pelo índice, sem bcrypt por conta."""
        admin = self.cliente_admin()
        with mock.patch("bcrypt.checkpw", wraps=bcrypt.checkpw) as comparacoes:
            resposta = admin.post("/usuarios", json=self.dados_novo_usuario("7777"), headers=HEADERS)
        self.assertEqual(resposta.status_code, 200, resposta.text)
        self.assertEqual(comparacoes.call_count, 0)

    def test_redefinir_pin_com_contas_migradas_nao_compara_bcrypt(self):
        """Redefinir PIN de usuário comum também dispensa bcrypt nas contas migradas."""
        admin = self.cliente_admin()
        corpo = {"nome": "Origem", "username": "origem", "local_id": self.local_id, "pin": "7777"}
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
        for pin in ("2345", "3456"):
            resposta = admin.post("/usuarios", json=self.dados_novo_usuario(pin), headers=HEADERS)
            self.assertEqual(resposta.status_code, 409, resposta.text)

    def test_pin_de_conta_legada_continua_rejeitado(self):
        """Conta sem impressão só pode ser comparada por bcrypt, uma vez por conta."""
        admin = self.cliente_admin()
        with main.SessionLocal() as db:
            db.get(models.Usuario, self.destino_id).pin_fingerprint = None
            db.commit()
        with mock.patch("bcrypt.checkpw", wraps=bcrypt.checkpw) as comparacoes:
            repetido = admin.post("/usuarios", json=self.dados_novo_usuario("3456"), headers=HEADERS)
            self.assertEqual(repetido.status_code, 409, repetido.text)
            self.assertEqual(comparacoes.call_count, 1)
            livre = admin.post("/usuarios", json=self.dados_novo_usuario("7777"), headers=HEADERS)
        self.assertEqual(livre.status_code, 200, livre.text)
        self.assertEqual(comparacoes.call_count, 2)

    def test_editar_mantendo_o_proprio_pin_e_permitido(self):
        """A busca de duplicidade ignora o próprio usuário em edição."""
        admin = self.cliente_admin()
        corpo = {"nome": "Origem", "username": "origem", "local_id": self.local_id, "pin": "2345"}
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
        for trecho in ("Nº de Série", 'data-label="Nº de série"', 'data-label="Setor"', ">SERIE-OCULTA<"):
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
            "/login-ti", data={"username": "admin", "senha": "senha-segura-123", "proxima": "/dashboard"},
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
        self.assertNotIn("Dashboard admin", resposta_funcionario.text)

        admin = self.cliente_com_pin("1234")
        resposta_pin_admin = admin.get(f"/bipar/{self.equipamento_id}")
        self.assertIn("Entrar no painel admin", resposta_pin_admin.text)
        self.assertNotIn(">Dashboard admin</a>", resposta_pin_admin.text)
        admin.post("/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS)
        resposta_admin = admin.get(f"/bipar/{self.equipamento_id}")
        self.assertIn("Dashboard admin", resposta_admin.text)

    def test_login_limpa_dados_de_sessao_anteriores(self):
        """Dados do cookie pré-login não sobrevivem quando a autenticação ocorre."""
        signer = TimestampSigner(main.APP_SECRET_KEY)
        sessao_antiga = base64.b64encode(json.dumps({"dado_pre_autenticacao": "nao-preservar"}).encode())
        self.client.cookies.set("session", signer.sign(sessao_antiga).decode(), domain="testserver", path="/")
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
        login = admin.post("/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS)
        self.assertEqual(login.status_code, 303)

        inativar = admin.patch(
            f"/equipamento/{self.equipamento_id}/status",
            json={"ativo": False}, headers=HEADERS,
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
            json={"ativo": True}, headers=HEADERS,
        )
        self.assertEqual(reativar.status_code, 200, reativar.text)
        self.assertIn("Notebook", admin.get("/dashboard").text)

    def test_nao_inativa_equipamento_com_transferencia_pendente(self):
        """Não permitir inativação enquanto o estado depende de aceite pendente."""
        remetente = self.cliente_com_pin("2345")
        self.assertEqual(remetente.post("/movimentacoes", json={
            "equipamento_id": self.equipamento_id,
            "local_id": self.local_id,
            "responsavel_id": self.destino_id,
        }, headers=HEADERS).status_code, 200)

        admin = TestClient(main.app, follow_redirects=False)
        admin.post("/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS)
        resposta = admin.patch(
            f"/equipamento/{self.equipamento_id}/status",
            json={"ativo": False}, headers=HEADERS,
        )
        self.assertEqual(resposta.status_code, 409)
        with main.SessionLocal() as db:
            equipamento = db.query(models.Equipamento).filter_by(id=self.equipamento_id).one()
            self.assertTrue(equipamento.ativo)

    def test_notificacoes_de_transferencia_sao_apenas_do_destinatario(self):
        """A notificação do pedido não revela detalhes ao remetente ou a terceiros."""
        remetente = self.cliente_com_pin("2345")
        criada = remetente.post("/movimentacoes", json={
            "equipamento_id": self.equipamento_id,
            "local_id": self.local_id,
            "responsavel_id": self.destino_id,
        }, headers=HEADERS)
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
        admin.post("/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS)
        pagina = admin.get("/admin/backup")
        self.assertEqual(pagina.status_code, 200)
        self.assertIn("Restaurar uma cópia", pagina.text)
        arquivo = admin.post("/admin/backup/criar", headers=HEADERS)
        self.assertEqual(arquivo.status_code, 200)
        self.assertEqual(arquivo.content[:16], b"SQLite format 3\x00")

    def test_restauracao_retorna_os_dados_salvos_no_backup(self):
        """Arquivo inválido não troca dados; backup íntegro restaura o snapshot."""
        admin = TestClient(main.app, follow_redirects=False)
        admin.post("/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS)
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
        admin.post("/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS)

        csv = admin.get("/admin/relatorios/equipamentos.csv?status_equipamento=ativos")
        self.assertEqual(csv.status_code, 200)
        self.assertIn("text/csv", csv.headers["content-type"])
        self.assertIn("Notebook", csv.text)

        excel = admin.get("/admin/relatorios/equipamentos.xlsx?status_equipamento=ativos")
        self.assertEqual(excel.status_code, 200)
        self.assertIn("spreadsheetml.sheet", excel.headers["content-type"])
        self.assertEqual(excel.content[:2], b"PK")

        atualizado = admin.put(f"/equipamento/{self.equipamento_id}", json={
            "nome": "Notebook atualizado",
            "patrimonio": "PAT-77",
            "numero_serie": None,
            "observacao": None,
        }, headers=HEADERS)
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
                id="22345678-1234-1234-1234-123456789abc", nome="Notebook alternativo",
                local_atual_id=outra_local.id, responsavel_atual_id=self.destino_id,
                setor_atual_id=setor_b.id, ativo=True, status_transferencia="concluida",
            )
            db.add(segundo)
            db.commit()
            outro_local_id = outra_local.id
            setor_a_id, setor_b_id = setor_a.id, setor_b.id

        admin = TestClient(main.app, follow_redirects=False)
        admin.post("/login-ti", data={"username": "admin", "senha": "senha-segura-123"}, headers=HEADERS)
        params = [
            ("filtro_local", str(self.local_id)), ("filtro_local", str(outro_local_id)),
            ("filtro_usuario", str(self.origem_id)), ("filtro_usuario", str(self.destino_id)),
            ("filtro_setor", str(setor_a_id)), ("filtro_setor", str(setor_b_id)),
        ]

        relatorio = admin.get("/admin/relatorios", params=params)
        self.assertEqual(relatorio.status_code, 200, relatorio.text)
        self.assertIn("Notebook alternativo", relatorio.text)
        self.assertIn('data-busca-multipla', relatorio.text)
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
            pedido = db.query(models.TransferenciaPendente).filter_by(equipamento_id=self.equipamento_id).one()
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
            self.assertEqual(db.query(models.HistoricoMovimentacao).filter_by(equipamento_id=self.equipamento_id).count(), 1)
            historico = db.query(models.HistoricoMovimentacao).filter_by(equipamento_id=self.equipamento_id).one()
            self.assertEqual(historico.responsavel_anterior_id, self.origem_id)
            self.assertEqual(historico.responsavel_id, self.destino_id)
            self.assertEqual(historico.local_origem_id, self.local_id)

    def test_destino_externo_conclui_movimentacao_imediatamente(self):
        """Entrega externa atualiza responsável e histórico sem aguardar aceite."""
        remetente = self.cliente_com_pin("2345")
        resposta = remetente.post("/movimentacoes", json={
            "equipamento_id": self.equipamento_id,
            "local_id": self.local_id,
            "recebedor_externo": "Transportadora",
        }, headers=HEADERS)
        self.assertEqual(resposta.status_code, 200, resposta.text)
        with main.SessionLocal() as db:
            equipamento = db.query(models.Equipamento).filter_by(id=self.equipamento_id).one()
            self.assertIsNone(equipamento.responsavel_atual_id)
            self.assertEqual(equipamento.recebedor_externo, "Transportadora")
            self.assertEqual(db.query(models.HistoricoMovimentacao).filter_by(equipamento_id=self.equipamento_id).count(), 1)


if __name__ == "__main__":
    unittest.main()
