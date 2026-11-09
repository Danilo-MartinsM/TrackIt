"""Mede autenticação por PIN e leitura da área pessoal sem alterar dados.

Cada sessão usa uma conexão HTTPS e um cookie independentes. O PIN é solicitado
sem eco, usado apenas em memória e nunca impresso ou gravado em arquivo.
"""

import math
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from getpass import getpass
from http.client import HTTPSConnection
from urllib.parse import urlencode, urlsplit

BASE_URL = "https://trackit-app.duckdns.org"
ETAPAS = (1, 2, 4, 8, 16)
TIMEOUT_SEGUNDOS = 20
LIMITE_ALERTA_P95_MS = 5000


@dataclass
class Medicao:
    acao: str
    status: int | None
    duracao_ms: float
    erro: str | None = None


def abrir_conexao() -> HTTPSConnection:
    """Abre HTTPS com validação normal do certificado do domínio."""
    partes = urlsplit(BASE_URL)
    return HTTPSConnection(partes.hostname, partes.port or 443, timeout=TIMEOUT_SEGUNDOS)


def executar_sessao(pin: str) -> list[Medicao]:
    """Faz login por PIN e carrega a área pessoal com uma sessão isolada."""
    medidas = []
    conexao = abrir_conexao()
    try:
        inicio = time.perf_counter()
        conexao.request(
            "POST",
            "/login",
            body=urlencode({"pin": pin}),
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": BASE_URL,
                "Referer": f"{BASE_URL}/login",
                "User-Agent": "TrackIT-readonly-pin-load-check/1.0",
            },
        )
        resposta = conexao.getresponse()
        resposta.read()
        duracao = (time.perf_counter() - inicio) * 1000
        cookie_header = resposta.getheader("Set-Cookie") or ""
        cookie = cookie_header.split(";", 1)[0]
        destino = resposta.getheader("Location") or ""
        if resposta.status != 303 or destino != "/minha-area" or not cookie.startswith("session="):
            medidas.append(Medicao("login-pin", resposta.status, duracao, "login não confirmado"))
            return medidas
        medidas.append(Medicao("login-pin", resposta.status, duracao))

        inicio = time.perf_counter()
        conexao.request(
            "GET",
            "/minha-area",
            headers={
                "Cookie": cookie,
                "Accept": "text/html",
                "User-Agent": "TrackIT-readonly-pin-load-check/1.0",
            },
        )
        resposta = conexao.getresponse()
        resposta.read()  # Descarta a página sem exibir nomes ou dados de custódia.
        duracao = (time.perf_counter() - inicio) * 1000
        erro = None if resposta.status == 200 else "resposta HTTP inesperada"
        medidas.append(Medicao("minha-area", resposta.status, duracao, erro))
        return medidas
    except (OSError, TimeoutError) as erro:
        medidas.append(Medicao("conexão", None, 0, type(erro).__name__))
        return medidas
    finally:
        conexao.close()


def resumir(acao: str, medidas: list[Medicao]) -> tuple[float, int]:
    """Mostra estatísticas agregadas sem imprimir credenciais ou respostas."""
    grupo = [medida for medida in medidas if medida.acao == acao]
    duracoes = sorted(medida.duracao_ms for medida in grupo)
    p95 = duracoes[max(0, math.ceil(len(duracoes) * 0.95) - 1)] if duracoes else 0
    media = statistics.fmean(duracoes) if duracoes else 0
    maximo = max(duracoes, default=0)
    esperados = {"login-pin": {303}, "minha-area": {200}}[acao]
    erros = sum(medida.erro is not None or medida.status not in esperados for medida in grupo)
    print(
        f"{acao:<12} | {len(grupo):>11} | {erros:>5} | {media:>8.0f} | {p95:>6.0f} | {maximo:>5.0f}"
    )
    return p95, erros


def main() -> int:
    print(
        "Teste somente de leitura: login comum por PIN e área pessoal.\n"
        f"Destino: {BASE_URL}\n"
        f"Etapas: {', '.join(map(str, ETAPAS))} sessões independentes simultâneas.\n"
        "Cada sessão faz um login e uma leitura de /minha-area.\n"
        "Não cria nem edita registros. Use o PIN de um usuário comum, não supervisor.\n"
        "O PIN é solicitado sem aparecer na tela e não é impresso.\n"
    )
    pin = getpass("PIN de 4 dígitos: ").strip()
    if len(pin) != 4 or not pin.isascii() or not pin.isdigit():
        print("O PIN deve conter exatamente 4 dígitos.")
        return 2

    print("\nConcorrência | Ação        | Requisições | Erros | Média ms | P95 ms | Máx ms")
    print("-------------+-------------+-------------+-------+----------+--------+------")
    for etapa in ETAPAS:
        with ThreadPoolExecutor(max_workers=etapa) as executor:
            tarefas = [executor.submit(executar_sessao, pin) for _ in range(etapa)]
            resultados = [medida for tarefa in tarefas for medida in tarefa.result()]

        print(f"\nSessões simultâneas: {etapa}")
        p95_login, erros_login = resumir("login-pin", resultados)
        p95_area, erros_area = resumir("minha-area", resultados)
        erros_conexao = sum(medida.acao == "conexão" for medida in resultados)
        if etapa == 1 and not erros_login and not erros_area:
            print("Pré-verificação confirmou login por PIN e acesso à área pessoal.")
        if max(p95_login, p95_area) > LIMITE_ALERTA_P95_MS:
            print(
                f"Aviso: P95 acima de {LIMITE_ALERTA_P95_MS} ms; seguindo até 16 por ser carga somente de leitura."
            )
        if erros_login or erros_area or erros_conexao:
            print("Carga interrompida após erro HTTP ou de conexão; nenhuma escrita foi enviada.")
            return 1
        if etapa != ETAPAS[-1]:
            time.sleep(3)

    pin = ""
    print("\nEtapa máxima concluída: 16 sessões simultâneas.")
    print("Medição curta de leitura; não representa um limite garantido de usuários simultâneos.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nTeste interrompido; nenhuma escrita foi enviada.", file=sys.stderr)
        raise SystemExit(130) from None
