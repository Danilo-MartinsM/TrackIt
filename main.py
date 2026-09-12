from fastapi import FastAPI
import models
from database import engine

# LIGAR SERVIDOR
#python -m uvicorn main:app --reload

# Esta é a linha mágica que lê o models.py e cria o arquivo do banco de dados!
models.Base.metadata.create_all(bind=engine)

app = FastAPI()