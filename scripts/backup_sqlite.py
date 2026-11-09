"""Cria uma cópia consistente do SQLite ativo dentro do volume persistente."""

import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

BANCO = Path(os.getenv("CUSTODIA_DB_PATH", "/data/custodia.db")).resolve()
PASTA_BACKUPS = BANCO.parent / "backups"


def main() -> None:
    """Usa a API de backup do SQLite para incluir transações já confirmadas."""
    if not BANCO.is_file():
        raise SystemExit(f"Banco não encontrado: {BANCO}")

    PASTA_BACKUPS.mkdir(parents=True, exist_ok=True)
    instante = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    destino = PASTA_BACKUPS / f"trackit_backup_{instante}.db"
    temporario = destino.with_suffix(".tmp")
    try:
        with (
            closing(sqlite3.connect(BANCO)) as origem,
            closing(sqlite3.connect(temporario)) as copia,
        ):
            origem.backup(copia)
        with closing(
            sqlite3.connect(f"file:{temporario.as_posix()}?mode=ro", uri=True)
        ) as validacao:
            if validacao.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("A verificação de integridade do backup falhou.")
        os.replace(temporario, destino)
    except Exception:
        temporario.unlink(missing_ok=True)
        raise
    print(f"Backup criado: {destino}")


if __name__ == "__main__":
    main()
