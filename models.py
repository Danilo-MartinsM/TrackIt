from sqlalchemy import Column, Integer, String, ForeignKey, Boolean
from sqlalchemy.orm import relationship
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
    pin = Column(String, nullable=False)
    local_id = Column(Integer, ForeignKey("locais.id"), nullable=False)
    setor_id = Column(Integer, ForeignKey("setores.id"), nullable=True)
    admin = Column(Boolean, default=False)
    username = Column(String, unique=True, index=True)

    # Pontes virtuais do SQLAlchemy
    local = relationship("Local")
    setor = relationship("Setor")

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
    ativo = Column(Boolean, default=True)
    
    # Status atual de localização e responsabilidade
    local_atual_id = Column(Integer, ForeignKey("locais.id"), nullable=False)
    responsavel_atual_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    setor_atual_id = Column(Integer, ForeignKey("setores.id"), nullable=True)
    recebedor_externo = Column(String, nullable=True)

    # Pontes virtuais do SQLAlchemy
    local = relationship("Local")
    responsavel = relationship("Usuario")
    setor = relationship("Setor")

    # 1. A ponte que traz o histórico ordenado (o maior ID vem primeiro, logo, é o mais recente)
    movimentacoes = relationship("HistoricoMovimentacao", order_by="HistoricoMovimentacao.id.desc()")

    # 2. O atalho inteligente para o Jinja2
    @property
    def data_ultima_movimentacao(self):
        # Se a máquina tiver alguma movimentação registrada...
        if self.movimentacoes:
            # Pega o primeiro item da lista (índice 0) e devolve a data_hora dele
            return self.movimentacoes[0].data_hora
        # Se a lista estiver vazia:
        return "Sem registro"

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
    observacao = Column(String, nullable=True)
    data_hora = Column(String, nullable=False)

    # Pontes virtuais do SQLAlchemy
    local = relationship("Local")
    entregador = relationship("Usuario", foreign_keys=[entregador_id])
    recebedor = relationship("Usuario", foreign_keys=[responsavel_id])
    setor = relationship("Setor")
