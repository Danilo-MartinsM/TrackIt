from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

# Base declarativa compartilhada por todos os modelos SQLAlchemy.
Base = declarative_base()

# SQLite cria o arquivo custodia.db no diretório de execução do servidor.
DATABASE_URL = "sqlite:///custodia.db"

# Engine mantém a configuração de conexão usada pelo SQLAlchemy. A opção do
# SQLite permite que conexões sejam usadas em requisições executadas por threads.
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False}
)

# Cada chamada a SessionLocal abre uma sessão; get_db encerra a sessão ao fim
# da requisição para devolver a conexão ao conjunto de conexões disponíveis.
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    expire_on_commit=False,
)
