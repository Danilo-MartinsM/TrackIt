"""Carregamento centralizado dos templates HTML."""

import hashlib
from functools import lru_cache
from pathlib import Path

from fastapi.templating import Jinja2Templates

templates = Jinja2Templates(directory="templates")


@lru_cache(maxsize=None)
def estatico(nome: str) -> str:
    """Monta a URL com o hash do conteúdo: arquivo novo invalida o cache sozinho."""
    versao = hashlib.sha256(Path("static", nome).read_bytes()).hexdigest()[:12]
    return f"/static/{nome}?v={versao}"


templates.env.globals["estatico"] = estatico
