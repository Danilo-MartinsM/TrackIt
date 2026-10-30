"""Migrações idempotentes e sessões do banco de dados."""

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

import models
from database import SessionLocal, engine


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
            "ativo": "ALTER TABLE usuarios ADD COLUMN ativo BOOLEAN NOT NULL DEFAULT TRUE",
        },
        "locais": {"ativo": "ALTER TABLE locais ADD COLUMN ativo BOOLEAN NOT NULL DEFAULT TRUE"},
        "setores": {"ativo": "ALTER TABLE setores ADD COLUMN ativo BOOLEAN NOT NULL DEFAULT TRUE"},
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
        conexao.execute(text(
            "UPDATE usuarios SET senha_admin = NULL "
            "WHERE admin = 1 AND senha_admin = pin"
        ))
        # Consultar os índices antes permite usar o mesmo passo em SQLite,
        # PostgreSQL e MySQL, cujas sintaxes de IF NOT EXISTS diferem.
        nomes_indices = {indice["name"] for indice in inspect(engine).get_indexes("usuarios")}
        if "ix_usuarios_pin_fingerprint" not in nomes_indices:
            conexao.execute(text(
                "CREATE UNIQUE INDEX ix_usuarios_pin_fingerprint "
                "ON usuarios (pin_fingerprint)"
            ))

def get_db():
    """Entrega uma sessão por requisição e garante seu fechamento no final."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
