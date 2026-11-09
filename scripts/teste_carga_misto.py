"""Carga controlada de login, painel e cadastro no TrackIT publicado.

Cria até 31 equipamentos marcados como teste. Após a execução, inativa os
equipamentos que conseguir identificar. Isso ainda deixa auditoria e QR Codes.
Crie e baixe um backup antes de rodar este script.
"""

import json
import math
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from getpass import getpass
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

BASE_URL = "https://trackit-app.duckdns.org"
ETAPAS = (1, 2, 4, 8, 16)
LIMITE_P95_MS = 5000
TIMEOUT_SEGUNDOS = 20
PREFIXO_TESTE = "CARGA-TRACKIT-"


@dataclass
class Medicao:
    acao: str
    status: int | None
    duracao_ms: float
    erro: str | None = None


class OpcoesFormulario(HTMLParser):
    """Extrai IDs válidos dos campos de unidade e responsável no formulário."""

    def __init__(self):
        super().__init__()
        self.select_atual = None
        self.opcoes = {"local_atual_id": [], "responsavel_atual_id": []}

    def handle_starttag(self, tag, attrs):
        atributos = dict(attrs)
        if tag == "select" and atributos.get("name") in self.opcoes:
            self.select_atual = atributos["name"]
        elif tag == "option" and self.select_atual:
            valor = atributos.get("value", "").strip()
            if valor.isdecimal():
                self.opcoes[self.select_atual].append(int(valor))

    def handle_endtag(self, tag):
        if tag == "select":
            self.select_atual = None


def requisitar(cliente, metodo, caminho, dados=None, tipo=None):
    corpo = None
    cabecalhos = {"User-Agent": "TrackIT-controlled-load-check/1.0"}
    if dados is not None:
        corpo = json.dumps(dados).encode("utf-8")
        cabecalhos["Content-Type"] = tipo or "application/json"
        cabecalhos["Origin"] = BASE_URL
        cabecalhos["Referer"] = BASE_URL + "/dashboard"
    pedido = Request(urljoin(BASE_URL, caminho), data=corpo, headers=cabecalhos, method=metodo)
    with cliente.open(pedido, timeout=TIMEOUT_SEGUNDOS) as resposta:
        conteudo = resposta.read()
        return resposta.status, resposta.geturl(), conteudo


def novo_cliente():
    return build_opener(HTTPCookieProcessor(CookieJar()))


def login(cliente, usuario, senha):
    corpo = urlencode({"username": usuario, "senha": senha}).encode("utf-8")
    pedido = Request(
        urljoin(BASE_URL, "/login-ti"),
        data=corpo,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": BASE_URL,
            "Referer": urljoin(BASE_URL, "/login-ti"),
            "User-Agent": "TrackIT-controlled-load-check/1.0",
        },
    )
    with cliente.open(pedido, timeout=TIMEOUT_SEGUNDOS) as resposta:
        caminho = urlsplit(resposta.geturl()).path
        if resposta.status != 200 or caminho != "/dashboard":
            raise RuntimeError("login não confirmado")


def medir(acao, funcao):
    inicio = time.perf_counter()
    try:
        status = funcao()
        return Medicao(
            acao,
            status,
            (time.perf_counter() - inicio) * 1000,
            None if status == 200 else "HTTP inesperado",
        )
    except (OSError, HTTPError, URLError, TimeoutError, RuntimeError, ValueError) as erro:
        return Medicao(acao, None, (time.perf_counter() - inicio) * 1000, type(erro).__name__)


def trabalhador(usuario, senha, vinculos, nome):
    cliente = novo_cliente()
    medidas = []
    medidas.append(medir("login", lambda: login(cliente, usuario, senha) or 200))
    if medidas[-1].erro is not None:
        return medidas, None

    def carregar_painel():
        status, url_final, _ = requisitar(cliente, "GET", "/dashboard")
        if urlsplit(url_final).path != "/dashboard":
            raise RuntimeError("sessão não chegou ao painel")
        return status

    medidas.append(medir("painel", carregar_painel))
    if medidas[-1].erro is not None:
        return medidas, None
    payload = {
        "nome": nome,
        "patrimonio": None,
        "numero_serie": None,
        "observacao": "Registro temporário do teste de carga; inativar após o teste.",
        "local_atual_id": vinculos["local_atual_id"],
        "responsavel_atual_id": vinculos["responsavel_atual_id"],
        "setor_atual_id": None,
    }
    inicio = time.perf_counter()
    try:
        status, _, conteudo = requisitar(cliente, "POST", "/equipamentos", payload)
        duracao = (time.perf_counter() - inicio) * 1000
        if status != 200:
            medidas.append(Medicao("cadastro", status, duracao, "HTTP inesperado"))
            return medidas, None
        resposta = json.loads(conteudo)
        equipamento_id = resposta.get("id")
        if not equipamento_id:
            medidas.append(Medicao("cadastro", status, duracao, "resposta sem identificador"))
            return medidas, None
        medidas.append(Medicao("cadastro", status, duracao))
        return medidas, equipamento_id
    except (OSError, HTTPError, URLError, TimeoutError, ValueError) as erro:
        medidas.append(
            Medicao("cadastro", None, (time.perf_counter() - inicio) * 1000, type(erro).__name__)
        )
        return medidas, None


def desativar(cliente, equipamento_id):
    try:
        status, _, _ = requisitar(
            cliente, "PATCH", f"/equipamento/{equipamento_id}/status", {"ativo": False}
        )
        return status == 200
    except (OSError, HTTPError, URLError, TimeoutError, RuntimeError):
        return False


def mostrar_medidas(etapa, medidas):
    print(f"\nEtapa com {etapa} sessão(ões) simultânea(s):")
    print("Ação     | Requisições | Erros | Média ms | P95 ms | Máx ms")
    print("---------+-------------+-------+----------+--------+-------")
    falha = False
    for acao in ("login", "painel", "cadastro"):
        grupo = [m for m in medidas if m.acao == acao]
        tempos = sorted(m.duracao_ms for m in grupo)
        posicao = max(0, math.ceil(len(tempos) * 0.95) - 1)
        erros = sum(m.erro is not None for m in grupo)
        p95 = tempos[posicao] if tempos else 0
        media = statistics.fmean(tempos) if tempos else 0
        maximo = max(tempos, default=0)
        print(
            f"{acao:<8} | {len(grupo):>11} | {erros:>5} | {media:>8.0f} | {p95:>6.0f} | {maximo:>5.0f}"
        )
        for item in grupo:
            if item.erro:
                print(f"  Falha em {acao}: HTTP {item.status or '-'} ({item.erro})")
        falha |= bool(erros) or p95 > LIMITE_P95_MS
    return falha


def main():
    print(
        "Carga mista controlada: login independente, leitura do painel e cadastro.\n"
        f"Destino: {BASE_URL}\nEtapas: {ETAPAS}; máximo de 31 cadastros.\n"
        "Antes de continuar, crie e baixe um backup na tela /admin/backup.\n"
        "Os cadastros serão inativados no final; auditoria e QR Codes ficam no servidor.\n"
    )
    confirmado = input("Digite BACKUP FEITO para continuar: ").strip()
    if confirmado != "BACKUP FEITO":
        print("Cancelado sem enviar requisições.")
        return 2
    usuario = input("Usuário administrador: ").strip()
    senha = getpass("Senha (não será exibida): ")
    if not usuario or not senha:
        print("Usuário e senha são obrigatórios.")
        return 2

    cliente = novo_cliente()
    try:
        login(cliente, usuario, senha)
        _, url_final, html = requisitar(cliente, "GET", "/admin/cadastros")
        if urlsplit(url_final).path != "/admin/cadastros":
            raise RuntimeError("sessão não chegou aos cadastros administrativos")
    except (OSError, HTTPError, URLError, TimeoutError, RuntimeError) as erro:
        print(f"Pré-verificação falhou; carga cancelada: {type(erro).__name__}.")
        return 1

    parser = OpcoesFormulario()
    parser.feed(html.decode("utf-8", errors="replace"))
    if not parser.opcoes["local_atual_id"] or not parser.opcoes["responsavel_atual_id"]:
        print("Cadastro cancelado: o sistema não tem unidade ou responsável ativo disponível.")
        return 1
    vinculos = {
        "local_atual_id": parser.opcoes["local_atual_id"][0],
        "responsavel_atual_id": parser.opcoes["responsavel_atual_id"][0],
    }
    marca = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    criados = []
    falhou = False
    try:
        for etapa in ETAPAS:
            print(f"\nIniciando etapa {etapa}; aguarde a conclusão antes de fechar esta janela.")
            with ThreadPoolExecutor(max_workers=etapa) as executor:
                tarefas = [
                    executor.submit(
                        trabalhador,
                        usuario,
                        senha,
                        vinculos,
                        f"{PREFIXO_TESTE}{marca}-{etapa}-{indice + 1}",
                    )
                    for indice in range(etapa)
                ]
                resultados = [tarefa.result() for tarefa in tarefas]
            medidas = [medida for grupo, _ in resultados for medida in grupo]
            criados.extend(item_id for _, item_id in resultados if item_id)
            falhou = mostrar_medidas(etapa, medidas)
            if falhou:
                print("Etapas seguintes interrompidas após erro ou P95 acima de 5 segundos.")
                break
            time.sleep(3)
    except KeyboardInterrupt:
        print("Interrompido; tentando inativar os cadastros confirmados.")
        falhou = True
    finally:
        print(f"\nInativando {len(criados)} equipamento(s) confirmado(s)...")
        pendentes = []
        for item_id in criados:
            if not desativar(cliente, item_id):
                pendentes.append(item_id)
        if pendentes:
            print("ATENÇÃO: inativação automática falhou para estes IDs:")
            for item_id in pendentes:
                print(f"  {item_id}")
        else:
            print("Todos os equipamentos identificados foram inativados.")
        if criados:
            print(f"Prefixo dos registros: {PREFIXO_TESTE}{marca}")

    if falhou or pendentes:
        print("Resultado: houve falha ou limite de latência excedido.")
        return 1
    print("Todas as etapas concluíram dentro do limite configurado.")
    print("Isto mede até 16 sessões simultâneas; não garante um máximo geral.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nCancelado pelo usuário.", file=sys.stderr)
        raise SystemExit(130) from None
