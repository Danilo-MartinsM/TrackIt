from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

# =====================================================================
# CONFIGURAÇÃO DO BANCO DE DADOS
# =====================================================================

# A classe "mãe" que os nossos modelos (lá no models.py) vão herdar 
# para o SQLAlchemy entender que eles devem virar tabelas no banco.
Base = declarative_base()

# Caminho do nosso banco de dados local. 
# Como é um MVP, estamos usando o SQLite que cria esse arquivo na mesma pasta.
DATABASE_URL = "sqlite:///custodia.db"

# O "motor" que traduz o código Python para comandos de banco de dados.
# O 'check_same_thread=False' é obrigatório no SQLite com FastAPI para evitar 
# que o sistema trave se dois técnicos biparem equipamentos ao mesmo tempo.
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False}
)

# A nossa "Fábrica de Conexões". 
# A função get_db() lá no main.py usa isso aqui para abrir uma nova conversa 
# com o banco a cada requisição, e fechar assim que terminar.
SessionLocal = sessionmaker(
    bind=engine,           # Conecta as sessões ao motor que criamos acima
    autoflush=False,       # Evita envios acidentais de dados antes do momento certo
    expire_on_commit=False # Permite continuar lendo os dados (ex: o ID gerado) mesmo após o db.commit()
)