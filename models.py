"""Tabelas e relações persistentes usadas pelo inventário e pela auditoria."""

from sqlalchemy import Boolean, Column, ForeignKey, Index, Integer, String
from sqlalchemy.orm import relationship

from database import Base


class Local(Base):
    """Unidade física usada como localização atual ou destino de movimentação."""

    __tablename__ = "locais"
    __table_args__ = (Index("ix_locais_ativo_nome", "ativo", "nome"),)
    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String, nullable=False)
    ativo = Column(Boolean, nullable=False, default=True)


class Setor(Base):
    """Área organizacional opcional vinculada a pessoas e equipamentos."""

    __tablename__ = "setores"
    __table_args__ = (Index("ix_setores_ativo_nome", "ativo", "nome"),)
    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String, index=True)
    ativo = Column(Boolean, nullable=False, default=True)


class Usuario(Base):
    """Conta pessoal com PIN e, para administradores, credencial separada do painel."""

    __tablename__ = "usuarios"
    __table_args__ = (
        Index("ix_usuarios_ativo_nome", "ativo", "nome"),
        Index("ix_usuarios_local_id", "local_id"),
        Index("ix_usuarios_setor_id", "setor_id"),
    )
    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String, nullable=False)
    username = Column(String, unique=True, index=True)
    # O PIN e a senha administrativa são guardados como hashes bcrypt; a
    # impressão HMAC permite detectar PIN repetido sem guardar o PIN em claro.
    pin = Column(String, nullable=False)
    pin_fingerprint = Column(String, nullable=True, unique=True, index=True)
    # PIN definido por outra pessoa, ou anterior aos 6 dígitos, até o dono trocá-lo.
    pin_provisorio = Column(Boolean, nullable=False, default=True)
    senha_admin = Column(String, nullable=True)
    ativo = Column(Boolean, nullable=False, default=True)
    supervisor = Column(Boolean, nullable=False, default=False)
    local_id = Column(Integer, ForeignKey("locais.id"), nullable=False)
    setor_id = Column(Integer, ForeignKey("setores.id"), nullable=True)
    admin = Column(Boolean, default=False)

    # Os relacionamentos resolvem os nomes exibidos nas telas a partir dos IDs
    # estrangeiros persistidos no usuário.
    local = relationship("Local", foreign_keys=[local_id])
    setor = relationship("Setor", foreign_keys=[setor_id])


class Equipamento(Base):
    """Cadastro, situação e custódia efetiva de um ativo rastreável."""

    __tablename__ = "equipamentos"
    __table_args__ = (
        Index("ix_equipamentos_ativo_nome", "ativo", "nome"),
        Index("ix_equipamentos_local_atual_id", "local_atual_id"),
        Index("ix_equipamentos_responsavel_atual_id", "responsavel_atual_id"),
        Index("ix_equipamentos_setor_atual_id", "setor_atual_id"),
    )

    # O UUID não muda durante a vida do ativo e compõe a URL da etiqueta QR.
    id = Column(String, primary_key=True, index=True)
    nome = Column(String, nullable=False)
    patrimonio = Column(String, nullable=True)
    numero_serie = Column(String, nullable=True)
    observacao = Column(String, nullable=True)
    ativo = Column(Boolean, default=True)

    # Estes campos descrevem a custódia já aceita. Um pedido interno só os altera
    # depois que o destinatário confirma a transferência.
    local_atual_id = Column(Integer, ForeignKey("locais.id"), nullable=False)
    responsavel_atual_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    setor_atual_id = Column(Integer, ForeignKey("setores.id"), nullable=True)
    recebedor_externo = Column(String, nullable=True)
    status_transferencia = Column(String, nullable=False, default="concluida")

    # Relacionamentos usados pelos templates para mostrar nomes sem montar uma
    # consulta manual para cada unidade, pessoa e setor.
    local = relationship("Local")
    responsavel = relationship("Usuario")
    setor = relationship("Setor")

    # A relação singular representa o único pedido aberto permitido por ativo;
    # a ordenação do histórico coloca o evento mais novo no início da lista.
    movimentacoes = relationship(
        "HistoricoMovimentacao", order_by="HistoricoMovimentacao.id.desc()"
    )
    transferencia_pendente = relationship(
        "TransferenciaPendente",
        back_populates="equipamento",
        uselist=False,
        cascade="all, delete-orphan",
    )

    @property
    def data_ultima_movimentacao(self):
        """Retorna a data do evento mais recente ou rótulo para ativo sem histórico."""
        if self.movimentacoes:
            return self.movimentacoes[0].data_hora
        return "Sem registro"


class HistoricoMovimentacao(Base):
    """Evento imutável de transferência concluída, com origem e destino preservados."""

    __tablename__ = "historico"
    __table_args__ = (
        Index("ix_historico_equipamento_id_id", "equipamento_id", "id"),
        Index("ix_historico_entregador_id", "entregador_id"),
        Index("ix_historico_responsavel_id", "responsavel_id"),
        Index("ix_historico_responsavel_anterior_id", "responsavel_anterior_id"),
        Index("ix_historico_local_origem_id", "local_origem_id"),
        Index("ix_historico_local_id", "local_id"),
        Index("ix_historico_setor_origem_id", "setor_origem_id"),
        Index("ix_historico_setor_id", "setor_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    equipamento_id = Column(String, ForeignKey("equipamentos.id"), nullable=False)

    # O entregador iniciou a ação. Os campos de origem e destino permitem
    # reconstruir a custódia mesmo depois de renomear os cadastros relacionados.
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

    # Estes relacionamentos fornecem os nomes associados aos IDs para a tela de
    # histórico, sem duplicar esses nomes na tabela de eventos.
    local = relationship("Local", foreign_keys=[local_id])
    local_origem = relationship("Local", foreign_keys=[local_origem_id])
    setor_origem = relationship("Setor", foreign_keys=[setor_origem_id])
    entregador = relationship("Usuario", foreign_keys=[entregador_id])
    responsavel_anterior = relationship("Usuario", foreign_keys=[responsavel_anterior_id])
    recebedor = relationship("Usuario", foreign_keys=[responsavel_id])
    setor = relationship("Setor", foreign_keys=[setor_id])


class TransferenciaPendente(Base):
    """Pedido interno ainda sujeito à decisão do destinatário, sem mudar custódia."""

    __tablename__ = "transferencias_pendentes"
    __table_args__ = (
        Index("ix_transferencias_pendentes_responsavel_id", "responsavel_id"),
        Index("ix_transferencias_pendentes_entregador_id", "entregador_id"),
        Index("ix_transferencias_pendentes_local_id", "local_id"),
        Index("ix_transferencias_pendentes_setor_id", "setor_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    equipamento_id = Column(String, ForeignKey("equipamentos.id"), nullable=False, unique=True)
    entregador_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    responsavel_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    local_id = Column(Integer, ForeignKey("locais.id"), nullable=False)
    setor_id = Column(Integer, ForeignKey("setores.id"), nullable=True)
    observacao = Column(String, nullable=True)
    data_hora = Column(String, nullable=False)

    # UNIQUE também protege contra requisições simultâneas para o mesmo ativo;
    # aceitar ou recusar remove o pedido desta tabela.
    equipamento = relationship("Equipamento", back_populates="transferencia_pendente")
    entregador = relationship("Usuario", foreign_keys=[entregador_id])
    recebedor = relationship("Usuario", foreign_keys=[responsavel_id])
    local = relationship("Local")
    setor = relationship("Setor")


class RegistroAuditoria(Base):
    """Ação administrativa resumida, sem credenciais ou hashes de credenciais."""

    __tablename__ = "auditoria"
    __table_args__ = (
        Index("ix_auditoria_usuario_id", "usuario_id"),
        Index("ix_auditoria_data_hora", "data_hora"),
        Index("ix_auditoria_entidade_entidade_id", "entidade", "entidade_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    acao = Column(String, nullable=False)
    entidade = Column(String, nullable=False)
    entidade_id = Column(String, nullable=False)
    detalhes = Column(String, nullable=False)
    data_hora = Column(String, nullable=False)

    usuario = relationship("Usuario")
