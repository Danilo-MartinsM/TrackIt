"""Teste leve de carga somente leitura para o painel TrackIT em produção."""

import math
import ssl
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from getpass import getpass
from http.client import HTTPSConnection
from http.cookiejar import CookieJar
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

BASE_URL = "https://trackit-app.duckdns.org"
CAMINHO_TESTADO = "/dashboard"
PEDIDOS_POR_CONEXAO = 10
ETAPAS_CONCORRENCIA = (1, 2, 4)
LIMITE_P95_MS = 3000
TIMEOUT_SEGUNDOS = 10


@dataclass
class Resultado:
    status: int | None
    duracao_ms: float
    erro: str | None = None


def autenticar() -> str:
    """Autentica uma vez e retorna o cookie da sessão sem exibi-lo."""
    usuario = input("Usuário administrador de teste: ").strip()
    senha = getpass("Senha (não será exibida): ")
    if not usuario or not senha:
        raise SystemExit("Usuário e senha são obrigatórios.")

    cookies = CookieJar()
    cliente = build_opener(HTTPCookieProcessor(cookies))
    corpo = urlencode({"username": usuario, "senha": senha}).encode("utf-8")
    pedido = Request(
        f"{BASE_URL}/login-ti",
        data=corpo,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": BASE_URL,
            "Referer": f"{BASE_URL}/login-ti",
            "User-Agent": "TrackIT-load-check/1.0",
        },
    )
    senha = None

    try:
        with cliente.open(pedido, timeout=TIMEOUT_SEGUNDOS) as resposta:
            caminho_final = urlsplit(resposta.geturl()).path
            if resposta.status != 200 or caminho_final != "/dashboard":
                raise SystemExit(
                    "Login não confirmado; o teste de carga foi cancelado sem enviar leituras."
                )
    except (HTTPError, URLError, TimeoutError) as erro:
        raise SystemExit(f"Não foi possível autenticar: {erro}") from erro

    cookie = "; ".join(f"{item.name}={item.value}" for item in cookies)
    if not cookie:
        raise SystemExit("O site não retornou cookie de sessão; teste cancelado.")
    return cookie


def executar_conexao(cookie: str) -> list[Resultado]:
    """Faz leituras sequenciais usando uma conexão HTTPS persistente."""
    partes_url = urlsplit(BASE_URL)
    conexao = HTTPSConnection(
        partes_url.hostname,
        port=partes_url.port or 443,
        timeout=TIMEOUT_SEGUNDOS,
        context=ssl.create_default_context(),
    )
    resultados = []
    try:
        for _ in range(PEDIDOS_POR_CONEXAO):
            inicio = time.perf_counter()
            try:
                conexao.request(
                    "GET",
                    CAMINHO_TESTADO,
                    headers={
                        "Cookie": cookie,
                        "User-Agent": "TrackIT-load-check/1.0",
                        "Accept": "text/html",
                    },
                )
                resposta = conexao.getresponse()
                resposta.read()  # Descarta o HTML; conteúdo e dados não são exibidos.
                duracao = (time.perf_counter() - inicio) * 1000
                if resposta.status != 200:
                    resultados.append(Resultado(resposta.status, duracao, "HTTP inesperado"))
                else:
                    resultados.append(Resultado(resposta.status, duracao))
            except (OSError, HTTPError, URLError, TimeoutError) as erro:
                duracao = (time.perf_counter() - inicio) * 1000
                resultados.append(Resultado(None, duracao, type(erro).__name__))
                break
    finally:
        conexao.close()
    return resultados


def resumir(etapa: int, resultados: list[Resultado]) -> tuple[float, int, int]:
    """Mostra contagens e latências sem imprimir respostas ou cookies."""
    duracoes = sorted(item.duracao_ms for item in resultados)
    posicao_p95 = max(0, math.ceil(len(duracoes) * 0.95) - 1)
    p95 = duracoes[posicao_p95] if duracoes else 0.0
    media = statistics.fmean(duracoes) if duracoes else 0.0
    maximo = max(duracoes, default=0.0)
    erros = sum(item.erro is not None or item.status != 200 for item in resultados)
    print(
        f"{etapa:>4} | {len(resultados):>8} | {erros:>5} | "
        f"{media:>8.0f} | {p95:>7.0f} | {maximo:>7.0f}"
    )
    return p95, erros, sum(item.status is not None and item.status >= 500 for item in resultados)


def main() -> int:
    print(
        "Teste somente leitura do painel autenticado.\n"
        f"Destino: {BASE_URL}{CAMINHO_TESTADO}\n"
        f"Etapas: {', '.join(map(str, ETAPAS_CONCORRENCIA))} conexões; "
        f"{PEDIDOS_POR_CONEXAO} leituras por conexão.\n"
        "A senha é solicitada sem eco e não é salva nem impressa.\n"
    )
    cookie = autenticar()
    print("Login confirmado. Não haverá escritas no banco durante as etapas.\n")
    print("Conc. | Requisições | Erros | Média ms | P95 ms | Máx ms")
    print("------+-------------+-------+----------+--------+-------")

    for etapa in ETAPAS_CONCORRENCIA:
        with ThreadPoolExecutor(max_workers=etapa) as executor:
            trabalhos = [executor.submit(executar_conexao, cookie) for _ in range(etapa)]
            resultados = [resultado for trabalho in trabalhos for resultado in trabalho.result()]

        p95, erros, erros_servidor = resumir(etapa, resultados)
        if erros or p95 > LIMITE_P95_MS:
            motivo = "respostas HTTP/erros de rede" if erros else f"P95 acima de {LIMITE_P95_MS} ms"
            print(f"Teste interrompido após a etapa {etapa}: {motivo}.")
            return 1
        if erros_servidor:
            print("Teste interrompido: o servidor retornou erro 5xx.")
            return 1
        time.sleep(3)  # Pequena pausa para a VM estabilizar antes da próxima etapa.

    print("Todas as etapas passaram pelos limites configurados.")
    print("Isto é uma medição curta, não um limite máximo garantido de usuários.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nTeste cancelado pelo usuário.", file=sys.stderr)
        raise SystemExit(130) from None
