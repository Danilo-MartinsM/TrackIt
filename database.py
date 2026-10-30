"""Configuração compartilhada do banco e da fábrica de sessões."""

import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

# Todos os modelos herdam de Base; create_all usa esses metadados para criar
# somente tabelas ausentes, enquanto as alterações de versões antigas ficam em preparar_banco.
Base = declarative_base()

# Em desenvolvimento, manter o SQLite facilita rodar o projeto sem serviços
# externos. Em produção, DATABASE_URL aponta para o banco persistente do provedor.
_database_url_configurada = os.getenv("DATABASE_URL", "").strip()
_ambiente = os.getenv("CUSTODIA_ENV", "development").strip().lower()
_esta_no_render = os.getenv("RENDER", "").strip().lower() == "true"
if (_ambiente == "production" or _esta_no_render) and not _database_url_configurada:
    raise RuntimeError(
        "Em produção, configure DATABASE_URL para um banco persistente; "
        "SQLite local pode perder dados ao reiniciar a hospedagem."
    )
DATABASE_URL = _database_url_configurada or "sqlite:///custodia.db"

# Provedores podem entregar URLs abreviadas. Fixamos os drivers para que a
# instalação não dependa de escolher um driver implícito do SQLAlchemy.
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("mysql://"):
    DATABASE_URL = DATABASE_URL.replace("mysql://", "mysql+pymysql://", 1)

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL está vazio; configure uma URL de banco válida.")

_opcoes_conexao = {"pool_pre_ping": True}
if DATABASE_URL.startswith("sqlite:"):
    # SQLite exige esta opção quando requisições FastAPI usam threads diferentes.
    _opcoes_conexao["connect_args"] = {"check_same_thread": False}

# O engine compartilhado administra conexões; cada operação recebe sua sessão
# independente por meio de SessionLocal.
engine = create_engine(DATABASE_URL, **_opcoes_conexao)

# SessionLocal cria sessões sem confirmar alterações automaticamente. As rotas
# chamam commit/rollback explicitamente; get_db fecha a sessão após cada requisição.
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    expire_on_commit=False,
)
