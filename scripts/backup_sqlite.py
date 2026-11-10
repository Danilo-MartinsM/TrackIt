"""Cria uma cópia consistente do SQLite ativo dentro do volume persistente."""

import argparse
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

BANCO = Path(os.getenv("CUSTODIA_DB_PATH", "/data/custodia.db")).resolve()
PASTA_BACKUPS = BANCO.parent / "backups"
PREFIXO_MANUAL = "trackit_backup_"
# Prefixo próprio: a retenção nunca alcança cópias feitas à mão ou pela restauração.
PREFIXO_DIARIO = "trackit_diario_"
RETENCAO_PADRAO = 7


def criar_backup(banco: Path, pasta: Path, prefixo: str) -> Path:
    """Usa a API de backup do SQLite para incluir transações já confirmadas."""
    pasta.mkdir(parents=True, exist_ok=True)
    instante = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    destino = pasta / f"{prefixo}{instante}.db"
    temporario = destino.with_suffix(".tmp")
    try:
        with (
            closing(sqlite3.connect(banco)) as origem,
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
    return destino


def aplicar_retencao(pasta: Path, manter: int, prefixo: str = PREFIXO_DIARIO) -> list[Path]:
    """Apaga as cópias diárias além das mais recentes; o nome carrega a data."""
    arquivos = sorted(pasta.glob(f"{prefixo}*.db"), key=lambda item: item.name, reverse=True)
    excedentes = arquivos[manter:]
    for arquivo in excedentes:
        arquivo.unlink()
    return excedentes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--diario", action="store_true", help="grava como cópia diária e aplica a retenção"
    )
    parser.add_argument(
        "--manter", type=int, default=RETENCAO_PADRAO, help="cópias diárias a manter"
    )
    argumentos = parser.parse_args()

    if not BANCO.is_file():
        raise SystemExit(f"Banco não encontrado: {BANCO}")
    prefixo = PREFIXO_DIARIO if argumentos.diario else PREFIXO_MANUAL
    destino = criar_backup(BANCO, PASTA_BACKUPS, prefixo)
    if argumentos.diario:
        aplicar_retencao(PASTA_BACKUPS, argumentos.manter)
    print(f"Backup criado: {destino}")


if __name__ == "__main__":
    main()
