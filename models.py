from sqlalchemy import Column, Integer, String, ForeignKey
from database import Base

class Usuario(Base):
    __tablename__ = "usuarios"

    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String, nullable=False)
    senha = Column(String, nullable=False) # Vamos usar um PIN numérico como senha
    unidade = Column(String, nullable=False)
    setor_padrao = Column(String, nullable=True)

class Local(Base):
    __tablename__ = "locais"

    id = Column(Integer, primary_key=True, index=True)
    nome = Column (String, nullable=False)

class Equipamento(Base):
    __tablename__ = "equipamentos"

    id = Column(String, primary_key=True, index=True)
    nome = Column(String, nullable=False)
    patrimonio = Column(String, nullable=True)
    numero_serie = Column(String, nullable=True)
    observacao = Column(String, nullable=True)
    local_atual_id = Column(Integer, ForeignKey("locais.id"), nullable=True)
    responsavel_atual_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    recebedor_externo = Column(String, nullable=True)

class HistoricoMovimentacao(Base):
    __tablename__ = "historico"

    id = Column(Integer, primary_key=True, index=True)
    equipamento_id = Column(Integer, ForeignKey("equipamentos.id"), nullable=True)
    responsavel_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    local_id = Column(Integer, ForeignKey("locais.id"), nullable=True)
    recebedor_externo = Column(String, nullable=True)
    data_hora = Column(String, nullable=False)