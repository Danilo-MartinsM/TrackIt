from sqlalchemy import Column, Integer, String, create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

Base = declarative_base()

DATABASE_URL = "sqlite:///custodia.db"

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False}
)

SessionLocal = sessionmaker(
    bind=engine,          # Vincula as sessões ao engine criado
    autoflush=False,      # Evita que alterações pendentes sejam enviadas antes de consultas (opcional)
    expire_on_commit=False # Mantém os dados dos objetos legíveis após o commit
)