"""Respostas de erro: página para quem navega, JSON para chamadas da interface."""

from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from trackit.templates import templates

MENSAGEM_ERRO_INTERNO = "Ocorreu um erro inesperado. Tente novamente em alguns instantes."
TEXTOS_POR_STATUS = {
    403: ("Acesso negado", "Você não tem permissão para acessar esta página."),
    404: ("Página não encontrada", "O endereço acessado não existe ou foi removido."),
    500: ("Algo deu errado", MENSAGEM_ERRO_INTERNO),
}
TEXTO_PADRAO = ("Não foi possível concluir", "Volte ao início e tente novamente.")


def _navegacao_html(request: Request) -> bool:
    """Navegadores pedem HTML ao abrir páginas; o fetch das telas não pede."""
    return "text/html" in request.headers.get("accept", "")


def _pagina_erro(request: Request, status_code: int, mensagem: str | None = None, headers=None):
    """Renderiza a página sem consultar o banco, que pode ser a origem da falha."""
    titulo, texto_padrao = TEXTOS_POR_STATUS.get(status_code, TEXTO_PADRAO)
    return templates.TemplateResponse(
        request=request,
        name="erro.html",
        context={
            "status_code": status_code,
            "titulo": titulo,
            "mensagem": mensagem or texto_padrao,
        },
        status_code=status_code,
        headers=headers,
    )


async def _tratar_http(request: Request, erro: HTTPException):
    if not _navegacao_html(request):
        return await http_exception_handler(request, erro)
    # A frase padrão do HTTP vem em inglês; só os detalhes escritos pelo sistema aparecem.
    detalhe_proprio = erro.detail if erro.detail != HTTPStatus(erro.status_code).phrase else None
    return _pagina_erro(request, erro.status_code, detalhe_proprio, erro.headers)


async def _tratar_erro_interno(request: Request, erro: Exception):
    # O Starlette relança a exceção depois desta resposta, então o erro continua no log.
    if not _navegacao_html(request):
        return JSONResponse(status_code=500, content={"detail": MENSAGEM_ERRO_INTERNO})
    return _pagina_erro(request, 500)


def registrar_tratadores_erro(aplicacao: FastAPI) -> None:
    """Conecta os tratadores de erro à aplicação."""
    aplicacao.add_exception_handler(HTTPException, _tratar_http)
    aplicacao.add_exception_handler(Exception, _tratar_erro_interno)
