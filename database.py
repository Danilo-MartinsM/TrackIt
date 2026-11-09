"""Configuração compartilhada do banco e da fábrica de sessões."""

import os

from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import declarative_base, sessionmaker

# Todos os modelos herdam de Base; create_all usa esses metadados para criar
# somente tabelas ausentes, enquanto as alterações de versões antigas ficam em preparar_banco.
Base = declarative_base()

# O caminho pode apontar para o disco persistente do Render. Sem a variável, o
# desenvolvimento local continua usando custodia.db na pasta do projeto.
DATABASE_PATH = os.getenv("CUSTODIA_DB_PATH", "custodia.db").strip() or "custodia.db"
DATABASE_URL = URL.create("sqlite", database=DATABASE_PATH)

# SQLite exige esta opção quando requisições FastAPI usam threads diferentes.
_opcoes_conexao = {
    "connect_args": {"check_same_thread": False},
    "pool_pre_ping": True,
}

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
