"""Cria uma cópia consistente do SQLite ativo dentro do volume persistente."""

import sqlite3
from datetime import datetime
from pathlib import Path


BANCO = Path("/data/custodia.db")
PASTA_BACKUPS = Path("/data/backups")


def main() -> None:
    """Usa a API de backup do SQLite para incluir transações já confirmadas."""
    if not BANCO.is_file():
        raise SystemExit(f"Banco não encontrado: {BANCO}")

    PASTA_BACKUPS.mkdir(parents=True, exist_ok=True)
    destino = PASTA_BACKUPS / f"trackit_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
    with sqlite3.connect(BANCO) as origem, sqlite3.connect(destino) as copia:
        origem.backup(copia)
    print(f"Backup criado: {destino}")


if __name__ == "__main__":
    main()
