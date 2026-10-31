"""Configuração compartilhada e carregamento dos templates."""

import os
import secrets
from pathlib import Path

# O caminho raiz preserva a localização do segredo usado antes desta divisão.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
APP_SECRET_KEY = os.environ.get("CUSTODIA_SECRET_KEY")
AMBIENTE_PRODUCAO = os.environ.get("CUSTODIA_ENV", "development").lower() == "production"
if APP_SECRET_KEY and len(APP_SECRET_KEY) < 32:
    raise RuntimeError("CUSTODIA_SECRET_KEY precisa ter pelo menos 32 caracteres aleatórios.")
if not APP_SECRET_KEY and AMBIENTE_PRODUCAO:
    raise RuntimeError("Configure CUSTODIA_SECRET_KEY com pelo menos 32 caracteres aleatórios em produção.")
if not APP_SECRET_KEY:
    arquivo_chave_local = PROJECT_ROOT / ".custodia_dev_secret"
    try:
        with arquivo_chave_local.open("x", encoding="utf-8") as arquivo:
            arquivo.write(secrets.token_urlsafe(48))
    except FileExistsError:
        pass
    APP_SECRET_KEY = arquivo_chave_local.read_text(encoding="utf-8").strip()
    if len(APP_SECRET_KEY) < 32:
        raise RuntimeError("O arquivo .custodia_dev_secret está inválido; remova-o para gerar uma nova chave local.")

PUBLIC_BASE_URL = os.environ.get("CUSTODIA_PUBLIC_BASE_URL", "").rstrip("/")
if not PUBLIC_BASE_URL and not AMBIENTE_PRODUCAO:
    PUBLIC_BASE_URL = "https://trackit-app.duckdns.org/"
if AMBIENTE_PRODUCAO and not PUBLIC_BASE_URL.startswith("https://trackit-app.duckdns.org/"):
    raise RuntimeError("Configure CUSTODIA_PUBLIC_BASE_URL com uma URL HTTPS acessível aos celulares em produção.")
