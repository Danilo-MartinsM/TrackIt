"""Mede logins administrativos e leitura da dashboard sem alterar dados.

Cada sessão faz um POST de autenticação e um GET da dashboard usando cookie
próprio. A senha é solicitada sem eco e nunca aparece nos resultados.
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
MARCADOR_VERSAO_ATUAL = "Pesquise para carregar os equipamentos"


@dataclass
class Medicao:
    acao: str
    status: int | None
    duracao_ms: float
    erro: str | None = None
    dashboard_atual: bool | None = None


def abrir_conexao() -> HTTPSConnection:
    """Cria uma conexão HTTPS validando o certificado público do domínio."""
    partes = urlsplit(BASE_URL)
    return HTTPSConnection(partes.hostname, partes.port or 443, timeout=TIMEOUT_SEGUNDOS)


def executar_sessao(username: str, senha: str) -> list[Medicao]:
    """Autentica uma sessão independente e carrega a dashboard uma vez."""
    medidas = []
    conexao = abrir_conexao()
    try:
        corpo = urlencode({"username": username, "senha": senha})
        inicio = time.perf_counter()
        conexao.request(
            "POST",
            "/login-ti",
            body=corpo,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": BASE_URL,
                "Referer": f"{BASE_URL}/login-ti",
                "User-Agent": "TrackIT-readonly-load-check/1.0",
            },
        )
        resposta = conexao.getresponse()
        resposta.read()
        duracao = (time.perf_counter() - inicio) * 1000
        cookie_header = resposta.getheader("Set-Cookie") or ""
        cookie = cookie_header.split(";", 1)[0]
        local = resposta.getheader("Location") or ""
        if (
            resposta.status != 303
            or not local.startswith("/dashboard")
            or not cookie.startswith("session=")
        ):
            medidas.append(Medicao("login", resposta.status, duracao, "login não confirmado"))
            return medidas
        medidas.append(Medicao("login", resposta.status, duracao))

        inicio = time.perf_counter()
        conexao.request(
            "GET",
            "/dashboard",
            headers={
                "Cookie": cookie,
                "Accept": "text/html",
                "User-Agent": "TrackIT-readonly-load-check/1.0",
            },
        )
        resposta = conexao.getresponse()
        html = resposta.read()
        duracao = (time.perf_counter() - inicio) * 1000
        atual = MARCADOR_VERSAO_ATUAL.encode("utf-8") in html
        erro = None if resposta.status == 200 else "resposta HTTP inesperada"
        medidas.append(Medicao("dashboard", resposta.status, duracao, erro, atual))
        return medidas
    except (OSError, TimeoutError) as erro:
        medidas.append(Medicao("conexão", None, 0, type(erro).__name__))
        return medidas
    finally:
        conexao.close()


def resumir(acao: str, medidas: list[Medicao]) -> tuple[float, int]:
    """Imprime estatísticas agregadas sem conteúdo da resposta ou credenciais."""
    grupo = [medida for medida in medidas if medida.acao == acao]
    duracoes = sorted(medida.duracao_ms for medida in grupo)
    p95 = duracoes[max(0, math.ceil(len(duracoes) * 0.95) - 1)] if duracoes else 0
    media = statistics.fmean(duracoes) if duracoes else 0
    maximo = max(duracoes, default=0)
    erros = sum(
        medida.erro is not None or medida.status not in ({303} if acao == "login" else {200})
        for medida in grupo
    )
    print(
        f"{acao:<9} | {len(grupo):>11} | {erros:>5} | {media:>8.0f} | {p95:>6.0f} | {maximo:>5.0f}"
    )
    return p95, erros


def main() -> int:
    print(
        "Teste somente de leitura: autenticação administrativa e dashboard.\n"
        f"Destino: {BASE_URL}\n"
        f"Etapas: {', '.join(map(str, ETAPAS))} sessões independentes simultâneas.\n"
        "Não cria nem edita registros. Senha solicitada sem aparecer na tela.\n"
    )
    username = input("Usuário administrador: ").strip()
    senha = getpass("Senha administrativa: ")
    if not username or not senha:
        print("Usuário e senha são necessários para medir sessões autenticadas.")
        return 2

    print("\nConcorrência | Ação     | Requisições | Erros | Média ms | P95 ms | Máx ms")
    print("-------------+----------+-------------+-------+----------+--------+------")
    for etapa in ETAPAS:
        with ThreadPoolExecutor(max_workers=etapa) as executor:
            tarefas = [executor.submit(executar_sessao, username, senha) for _ in range(etapa)]
            resultados = [medida for tarefa in tarefas for medida in tarefa.result()]

        print(f"\nSessões simultâneas: {etapa}")
        _, erros_login = resumir("login", resultados)
        _, erros_dashboard = resumir("dashboard", resultados)
        erros_conexao = sum(medida.acao == "conexão" for medida in resultados)

        if etapa == 1 and not erros_login and not erros_dashboard:
            if not any(
                medida.dashboard_atual for medida in resultados if medida.acao == "dashboard"
            ):
                print("Teste cancelado: a VM não parece estar com a versão atual da dashboard.")
                return 1
            print("Pré-verificação confirmou que a VM serve a dashboard atualizada.")

        p95_login = sorted(m.duracao_ms for m in resultados if m.acao == "login")
        p95_pagina = sorted(m.duracao_ms for m in resultados if m.acao == "dashboard")
        p95_login = p95_login[max(0, math.ceil(len(p95_login) * 0.95) - 1)] if p95_login else 0
        p95_pagina = p95_pagina[max(0, math.ceil(len(p95_pagina) * 0.95) - 1)] if p95_pagina else 0
        if max(p95_login, p95_pagina) > LIMITE_ALERTA_P95_MS:
            print(
                f"Aviso: P95 acima de {LIMITE_ALERTA_P95_MS} ms; seguindo até 16 por ser carga somente de leitura."
            )
        if erros_login or erros_dashboard or erros_conexao:
            print("Carga interrompida após erro HTTP ou de conexão; nenhuma escrita foi enviada.")
            return 1
        if etapa != ETAPAS[-1]:
            time.sleep(3)

    senha = ""
    print("\nEtapa máxima concluída: 16 sessões simultâneas.")
    print("Medição curta de leitura; não representa um limite garantido de usuários simultâneos.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nTeste interrompido; nenhuma escrita foi enviada.", file=sys.stderr)
        raise SystemExit(130) from None
