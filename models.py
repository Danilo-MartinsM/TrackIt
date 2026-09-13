from sqlalchemy import Column, Integer, String, ForeignKey
from database import Base

# =====================================================================
# TABELAS DE SUPORTE (DOMÍNIOS)
# =====================================================================

class Local(Base):
    __tablename__ = "locais"
    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String, nullable=False)

class Setor(Base):
    __tablename__ = "setores"
    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String, index=True)

class Usuario(Base):
    __tablename__ = "usuarios"
    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String, nullable=False)
    senha = Column(String, nullable=False)
    local_id = Column(Integer, ForeignKey("locais.id"), nullable=False)
    setor_id = Column(Integer, ForeignKey("setores.id"), nullable=True)

# =====================================================================
# TABELAS PRINCIPAIS (CORE DO SISTEMA)
# =====================================================================

class Equipamento(Base):
    __tablename__ = "equipamentos"
    
    # ID em String para armazenar o UUID do QR Code
    id = Column(String, primary_key=True, index=True)
    nome = Column(String, nullable=False)
    patrimonio = Column(String, nullable=True)
    numero_serie = Column(String, nullable=True)
    observacao = Column(String, nullable=True)
    
    # Status atual de localização e responsabilidade
    local_atual_id = Column(Integer, ForeignKey("locais.id"), nullable=False)
    responsavel_atual_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    setor_atual_id = Column(Integer, ForeignKey("setores.id"), nullable=True)
    recebedor_externo = Column(String, nullable=True)

class HistoricoMovimentacao(Base):
    __tablename__ = "historico"
    
    id = Column(Integer, primary_key=True, index=True)
    equipamento_id = Column(String, ForeignKey("equipamentos.id"), nullable=False)

    # Dados exatos no momento da transferência
    entregador_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    responsavel_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    local_id = Column(Integer, ForeignKey("locais.id"), nullable=False)
    setor_id = Column(Integer, ForeignKey("setores.id"), nullable=True)
    recebedor_externo = Column(String, nullable=True)
    data_hora = Column(String, nullable=False)