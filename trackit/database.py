"""Migrações idempotentes e sessões do banco de dados."""

from sqlalchemy import event, inspect, text

import models
from database import SessionLocal, engine


@event.listens_for(engine, "connect")
def _ativar_wal(conexao_dbapi, _registro) -> None:
    """Permite leituras durante gravações, sem bloquear as telas em uso.

    Roda a cada conexão porque restaurar um backup pode trazer outro modo. O
    synchronous padrão é mantido: cada commit de custódia segue gravado em disco.
    """
    conexao_dbapi.execute("PRAGMA journal_mode=WAL")


def preparar_banco() -> None:
    """Cria tabelas ausentes e completa colunas de versões anteriores.

    A introspecção torna as alterações idempotentes: iniciar o servidor de novo
    não tenta adicionar uma coluna que já existe. Cada grupo de migrações e o
    índice de PIN único são aplicados numa única transação.
    """
    # create_all não altera tabelas já existentes; as colunas novas ficam no
    # mapa explícito de migrações abaixo para preservar dados legados.
    models.Base.metadata.create_all(bind=engine)
    colunas = {
        tabela: {coluna["name"] for coluna in inspect(engine).get_columns(tabela)}
        for tabela in ("equipamentos", "usuarios", "locais", "setores", "historico")
    }
    # Cada valor é SQL fixo do projeto (nomes de tabela/coluna não vêm da entrada
    # do usuário). A lista também serve como inventário do formato evolutivo.
    migracoes = {
        "equipamentos": {
            "status_transferencia": "ALTER TABLE equipamentos ADD COLUMN status_transferencia VARCHAR NOT NULL DEFAULT 'concluida'",
        },
        "usuarios": {
            # Uma instalação antiga pode não ter esta coluna; deixá-la nula
            # obriga a configurar uma senha administrativa realmente exclusiva.
            "senha_admin": "ALTER TABLE usuarios ADD COLUMN senha_admin VARCHAR",
            "pin_fingerprint": "ALTER TABLE usuarios ADD COLUMN pin_fingerprint VARCHAR",
            # Contas existentes têm PIN de 4 dígitos e passam pela troca obrigatória.
            "pin_provisorio": "ALTER TABLE usuarios ADD COLUMN pin_provisorio BOOLEAN NOT NULL DEFAULT 1",
            "ativo": "ALTER TABLE usuarios ADD COLUMN ativo BOOLEAN NOT NULL DEFAULT 1",
            "supervisor": "ALTER TABLE usuarios ADD COLUMN supervisor BOOLEAN NOT NULL DEFAULT 0",
        },
        "locais": {"ativo": "ALTER TABLE locais ADD COLUMN ativo BOOLEAN NOT NULL DEFAULT 1"},
        "setores": {"ativo": "ALTER TABLE setores ADD COLUMN ativo BOOLEAN NOT NULL DEFAULT 1"},
        "historico": {
            "responsavel_anterior_id": "ALTER TABLE historico ADD COLUMN responsavel_anterior_id INTEGER",
            "local_origem_id": "ALTER TABLE historico ADD COLUMN local_origem_id INTEGER",
            "setor_origem_id": "ALTER TABLE historico ADD COLUMN setor_origem_id INTEGER",
        },
    }
    with engine.begin() as conexao:
        for tabela, colunas_novas in migracoes.items():
            for coluna, sql in colunas_novas.items():
                if coluna not in colunas[tabela]:
                    conexao.execute(text(sql))
        # Versões antigas chegaram a copiar exatamente o hash do PIN para a
        # coluna administrativa; limpar apenas hashes idênticos corrige esse
        # legado sem apagar senhas administrativas exclusivas.
        conexao.execute(
            text("UPDATE usuarios SET senha_admin = NULL WHERE admin = 1 AND senha_admin = pin")
        )
        conexao.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_usuarios_pin_fingerprint "
                "ON usuarios (pin_fingerprint)"
            )
        )
        # Índices focam filtros frequentes de listagem, relações por chave
        # estrangeira, ordenação do histórico e o fluxo de autenticação por PIN.
        # A migração é idempotente para atualizar bancos existentes sem recriá-los.
        indices = (
            "CREATE INDEX IF NOT EXISTS ix_locais_ativo_nome ON locais (ativo, nome)",
            "CREATE INDEX IF NOT EXISTS ix_setores_ativo_nome ON setores (ativo, nome)",
            "CREATE INDEX IF NOT EXISTS ix_usuarios_ativo_nome ON usuarios (ativo, nome)",
            "CREATE INDEX IF NOT EXISTS ix_usuarios_local_id ON usuarios (local_id)",
            "CREATE INDEX IF NOT EXISTS ix_usuarios_setor_id ON usuarios (setor_id)",
            "CREATE INDEX IF NOT EXISTS ix_equipamentos_ativo_nome ON equipamentos (ativo, nome)",
            "CREATE INDEX IF NOT EXISTS ix_equipamentos_local_atual_id ON equipamentos (local_atual_id)",
            "CREATE INDEX IF NOT EXISTS ix_equipamentos_responsavel_atual_id ON equipamentos (responsavel_atual_id)",
            "CREATE INDEX IF NOT EXISTS ix_equipamentos_setor_atual_id ON equipamentos (setor_atual_id)",
            "CREATE INDEX IF NOT EXISTS ix_historico_equipamento_id_id ON historico (equipamento_id, id)",
            "CREATE INDEX IF NOT EXISTS ix_historico_entregador_id ON historico (entregador_id)",
            "CREATE INDEX IF NOT EXISTS ix_historico_responsavel_id ON historico (responsavel_id)",
            "CREATE INDEX IF NOT EXISTS ix_historico_responsavel_anterior_id ON historico (responsavel_anterior_id)",
            "CREATE INDEX IF NOT EXISTS ix_historico_local_origem_id ON historico (local_origem_id)",
            "CREATE INDEX IF NOT EXISTS ix_historico_local_id ON historico (local_id)",
            "CREATE INDEX IF NOT EXISTS ix_historico_setor_origem_id ON historico (setor_origem_id)",
            "CREATE INDEX IF NOT EXISTS ix_historico_setor_id ON historico (setor_id)",
            "CREATE INDEX IF NOT EXISTS ix_transferencias_pendentes_responsavel_id ON transferencias_pendentes (responsavel_id)",
            "CREATE INDEX IF NOT EXISTS ix_transferencias_pendentes_entregador_id ON transferencias_pendentes (entregador_id)",
            "CREATE INDEX IF NOT EXISTS ix_transferencias_pendentes_local_id ON transferencias_pendentes (local_id)",
            "CREATE INDEX IF NOT EXISTS ix_transferencias_pendentes_setor_id ON transferencias_pendentes (setor_id)",
            "CREATE INDEX IF NOT EXISTS ix_auditoria_usuario_id ON auditoria (usuario_id)",
            "CREATE INDEX IF NOT EXISTS ix_auditoria_data_hora ON auditoria (data_hora)",
            "CREATE INDEX IF NOT EXISTS ix_auditoria_entidade_entidade_id ON auditoria (entidade, entidade_id)",
        )
        for sql in indices:
            conexao.execute(text(sql))


def get_db():
    """Entrega uma sessão por requisição e garante seu fechamento no final."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
