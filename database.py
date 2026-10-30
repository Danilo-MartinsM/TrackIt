"""Configuração compartilhada do engine e da fábrica de sessões SQLite."""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

# Todos os modelos herdam de Base; create_all usa esses metadados para criar
# somente tabelas ausentes, enquanto as alterações de versões antigas ficam em preparar_banco.
Base = declarative_base()

# A URL relativa faz o SQLite abrir custodia.db no diretório de execução. Execute
# o servidor e os comandos administrativos a partir da pasta raiz do projeto.
DATABASE_URL = "sqlite:///custodia.db"

# O engine é compartilhado pelas rotas e mantém o conjunto de conexões. A opção
# check_same_thread permite que o FastAPI use a conexão SQLite entre suas threads;
# cada requisição ainda recebe sua própria Session abaixo.
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False}
)

# SessionLocal cria sessões sem confirmar alterações automaticamente. As rotas
# chamam commit/rollback explicitamente; get_db fecha a sessão após cada requisição.
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    expire_on_commit=False,
)
