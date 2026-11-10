"""Ponto de composição da aplicação TrackIT e compatibilidade de imports."""

from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

import models
import schemas
from database import SessionLocal, engine
from trackit.cabecalhos import aplicar_cabecalhos
from trackit.database import get_db, preparar_banco
from trackit.erros import registrar_tratadores_erro
from trackit.templates import templates

# O esquema era atualizado antes de carregar configurações de segredo ou rotas.
preparar_banco()

# Estes nomes continuam disponíveis em main para os scripts e testes existentes.
from trackit.config import APP_SECRET_KEY, AMBIENTE_PRODUCAO, PUBLIC_BASE_URL
from trackit.security import (
    conta_admin_ativa,
    exigir_admin,
    exigir_troca_pin,
    gerar_hash,
    gerar_impressao_pin,
    url_login_admin,
    usuario_admin_ativo,
    usuario_ativo,
    validar_pin_disponivel,
    verificar_senha,
)
from trackit.services import (
    consultar_equipamentos,
    gerar_qrcode_equipamento,
    normalizar_ids_filtro,
    registrar_auditoria,
)


def criar_aplicacao() -> FastAPI:
    """Monta middlewares, arquivos estáticos e módulos de rotas do sistema."""
    # Sem documentação automática: ela expõe todas as rotas a quem não fez login.
    aplicacao = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    aplicacao.mount("/qrcodes", StaticFiles(directory="qrcodes"), name="qrcodes")
    aplicacao.mount("/static", StaticFiles(directory="static"), name="static")
    aplicacao.mount("/favicon_io", StaticFiles(directory="favicon_io"), name="favicon")
    # Middlewares adicionados primeiro ficam mais internos: este precisa ler a sessão.
    aplicacao.middleware("http")(exigir_troca_pin)
    aplicacao.add_middleware(
        SessionMiddleware,
        secret_key=APP_SECRET_KEY,
        max_age=10 * 60 * 60,
        same_site="lax",
        https_only=AMBIENTE_PRODUCAO,
    )
    registrar_tratadores_erro(aplicacao)

    @aplicacao.get("/")
    def raiz():
        return RedirectResponse(url="/login", status_code=303)

    @aplicacao.middleware("http")
    async def proteger_csrf(request: Request, call_next):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origem = request.headers.get("origin")
            referer = request.headers.get("referer")
            fonte = origem or referer
            if (
                not fonte
                or urlsplit(fonte).netloc.casefold()
                != (request.headers.get("host") or "").casefold()
            ):
                return JSONResponse(
                    status_code=403, content={"detail": "Origem da solicitação não permitida."}
                )
        return await call_next(request)

    aplicacao.middleware("http")(aplicar_cabecalhos)

    # Atualiza as etiquetas salvas para usar a URL pública configurada.
    db_etiquetas = SessionLocal()
    try:
        ids_equipamentos = [linha[0] for linha in db_etiquetas.query(models.Equipamento.id).all()]
    finally:
        db_etiquetas.close()
    for id_equipamento in ids_equipamentos:
        gerar_qrcode_equipamento(id_equipamento)

    # Cada conjunto de endpoints fica isolado por responsabilidade e pode ser
    # localizado sem percorrer um único arquivo extenso.
    from trackit.routers.autenticacao import router as autenticacao_router
    from trackit.routers.backups import router as backups_router
    from trackit.routers.catalogos import router as catalogos_router
    from trackit.routers.equipamentos import router as equipamentos_router
    from trackit.routers.paginas import router as paginas_router
    from trackit.routers.relatorios import router as relatorios_router
    from trackit.routers.sessoes import router as sessoes_router
    from trackit.routers.transferencias import router as transferencias_router

    for roteador in (
        catalogos_router,
        transferencias_router,
        paginas_router,
        relatorios_router,
        equipamentos_router,
        autenticacao_router,
        backups_router,
        sessoes_router,
    ):
        aplicacao.include_router(roteador)

    return aplicacao


app = criar_aplicacao()
