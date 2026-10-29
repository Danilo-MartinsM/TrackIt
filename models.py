from sqlalchemy import Column, Integer, String, ForeignKey, Boolean
from sqlalchemy.orm import relationship
from database import Base

class Local(Base):
    """Unidade física onde um equipamento pode estar localizado."""
    __tablename__ = "locais"
    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String, nullable=False)
    ativo = Column(Boolean, nullable=False, default=True)

class Setor(Base):
    """Área ou departamento associado a usuários e equipamentos."""
    __tablename__ = "setores"
    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String, index=True)
    ativo = Column(Boolean, nullable=False, default=True)

class Usuario(Base):
    """Pessoa que acessa o sistema e pode responder por equipamentos."""
    __tablename__ = "usuarios"
    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String, nullable=False)
    username = Column(String, unique=True, index=True)
    pin = Column(String, nullable=False)
    pin_fingerprint = Column(String, nullable=True, unique=True, index=True)
    senha_admin = Column(String, nullable=True)
    ativo = Column(Boolean, nullable=False, default=True)
    local_id = Column(Integer, ForeignKey("locais.id"), nullable=False)
    setor_id = Column(Integer, ForeignKey("setores.id"), nullable=True)
    admin = Column(Boolean, default=False)

    # Relacionamentos permitem acessar local e setor sem escrever consultas manuais.
    local = relationship("Local", foreign_keys=[local_id])
    setor = relationship("Setor", foreign_keys=[setor_id])

class Equipamento(Base):
    """Cadastro e estado atual de custódia de um equipamento."""
    __tablename__ = "equipamentos"
    
    # UUID estável também é usado na URL impressa no QR Code do equipamento.
    id = Column(String, primary_key=True, index=True)
    nome = Column(String, nullable=False)
    patrimonio = Column(String, nullable=True)
    numero_serie = Column(String, nullable=True)
    observacao = Column(String, nullable=True)
    ativo = Column(Boolean, default=True)
    
    # Estes campos representam a custódia efetiva; pedidos pendentes não os alteram.
    local_atual_id = Column(Integer, ForeignKey("locais.id"), nullable=False)
    responsavel_atual_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    setor_atual_id = Column(Integer, ForeignKey("setores.id"), nullable=True)
    recebedor_externo = Column(String, nullable=True)
    status_transferencia = Column(String, nullable=False, default="concluida")

    # Relacionamentos usados pelas telas para mostrar os nomes vinculados aos IDs.
    local = relationship("Local")
    responsavel = relationship("Usuario")
    setor = relationship("Setor")

    # Histórico em ordem decrescente para que o registro mais recente venha primeiro.
    movimentacoes = relationship("HistoricoMovimentacao", order_by="HistoricoMovimentacao.id.desc()")
    transferencia_pendente = relationship("TransferenciaPendente", back_populates="equipamento", uselist=False, cascade="all, delete-orphan")

    @property
    def data_ultima_movimentacao(self):
        """Devolve a data da movimentação mais recente ou um rótulo inicial."""
        if self.movimentacoes:
            return self.movimentacoes[0].data_hora
        return "Sem registro"

class HistoricoMovimentacao(Base):
    """Registro concluído de uma movimentação, mantido para auditoria."""
    __tablename__ = "historico"
    
    id = Column(Integer, primary_key=True, index=True)
    equipamento_id = Column(String, ForeignKey("equipamentos.id"), nullable=False)

    # IDs de origem/destino e descrição preservam quem entregou e quem recebeu.
    entregador_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    responsavel_anterior_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    local_origem_id = Column(Integer, ForeignKey("locais.id"), nullable=True)
    setor_origem_id = Column(Integer, ForeignKey("setores.id"), nullable=True)
    responsavel_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    local_id = Column(Integer, ForeignKey("locais.id"), nullable=False)
    setor_id = Column(Integer, ForeignKey("setores.id"), nullable=True)
    recebedor_externo = Column(String, nullable=True)
    observacao = Column(String, nullable=True)
    data_hora = Column(String, nullable=False)

    # Relacionamentos disponibilizam nomes e descrições para a tela de histórico.
    local = relationship("Local", foreign_keys=[local_id])
    local_origem = relationship("Local", foreign_keys=[local_origem_id])
    setor_origem = relationship("Setor", foreign_keys=[setor_origem_id])
    entregador = relationship("Usuario", foreign_keys=[entregador_id])
    responsavel_anterior = relationship("Usuario", foreign_keys=[responsavel_anterior_id])
    recebedor = relationship("Usuario", foreign_keys=[responsavel_id])
    setor = relationship("Setor", foreign_keys=[setor_id])


class TransferenciaPendente(Base):
    """Pedido aguardando decisão do destinatário; não representa custódia concluída."""
    __tablename__ = "transferencias_pendentes"

    id = Column(Integer, primary_key=True, index=True)
    equipamento_id = Column(String, ForeignKey("equipamentos.id"), nullable=False, unique=True)
    entregador_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    responsavel_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    local_id = Column(Integer, ForeignKey("locais.id"), nullable=False)
    setor_id = Column(Integer, ForeignKey("setores.id"), nullable=True)
    observacao = Column(String, nullable=True)
    data_hora = Column(String, nullable=False)

    # Cada equipamento pode ter no máximo um pedido aberto, imposto pelo UNIQUE.
    equipamento = relationship("Equipamento", back_populates="transferencia_pendente")
    entregador = relationship("Usuario", foreign_keys=[entregador_id])
    recebedor = relationship("Usuario", foreign_keys=[responsavel_id])
    local = relationship("Local")
    setor = relationship("Setor")


class RegistroAuditoria(Base):
    """Ação de gestão ou movimentação registrada sem armazenar credenciais."""
    __tablename__ = "auditoria"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    acao = Column(String, nullable=False)
    entidade = Column(String, nullable=False)
    entidade_id = Column(String, nullable=False)
    detalhes = Column(String, nullable=False)
    data_hora = Column(String, nullable=False)

    usuario = relationship("Usuario")
