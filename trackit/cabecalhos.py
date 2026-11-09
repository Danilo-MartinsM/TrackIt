"""Cabeçalhos de segurança e de cache aplicados às respostas da aplicação."""

from fastapi import Request

# Os scripts ainda ficam embutidos nas telas, daí o 'unsafe-inline'. Mesmo assim,
# nada carrega de outra origem, e dados não saem por fetch nem por formulário.
POLITICA_CONTEUDO = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline'",
        "style-src 'self'",
        "img-src 'self' data:",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)
CACHE_IMUTAVEL = "public, max-age=31536000, immutable"
CACHE_SEMANAL = "public, max-age=604800"


def _politica_cache(request: Request) -> str | None:
    caminho = request.url.path
    if caminho.startswith("/static/fonts/") or (
        caminho.startswith("/static/") and "v" in request.query_params
    ):
        return CACHE_IMUTAVEL
    if caminho.startswith("/favicon_io/"):
        return CACHE_SEMANAL
    # Etiquetas QR e estáticos sem versão seguem revalidando pelo ETag.
    if caminho.startswith(("/static/", "/qrcodes/")):
        return None
    # Páginas e downloads têm dados pessoais: não voltam pelo botão Voltar após o logout.
    return "no-store"


async def aplicar_cabecalhos(request: Request, call_next):
    """Acrescenta a política de conteúdo e o cache adequado a cada resposta."""
    resposta = await call_next(request)
    resposta.headers["Content-Security-Policy"] = POLITICA_CONTEUDO
    cache = _politica_cache(request)
    if cache:
        resposta.headers["Cache-Control"] = cache
    return resposta
