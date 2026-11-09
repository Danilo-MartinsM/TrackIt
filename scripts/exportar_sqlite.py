"""Gera uma cópia consistente do banco local para enviar à VM Oracle."""

import argparse
import sqlite3
from pathlib import Path


def main() -> None:
    """Usa a API nativa do SQLite para incluir transações confirmadas/WAL."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origem", nargs="?", type=Path, default=Path("custodia.db"))
    parser.add_argument("destino", nargs="?", type=Path, default=Path("trackit_oracle.db"))
    args = parser.parse_args()

    if not args.origem.is_file():
        raise SystemExit(f"Banco de origem não encontrado: {args.origem}")
    if args.origem.resolve() == args.destino.resolve():
        raise SystemExit("Origem e destino precisam ser arquivos diferentes.")
    if args.destino.exists():
        raise SystemExit(
            f"O destino já existe; escolha outro nome para não sobrescrever: {args.destino}"
        )

    args.destino.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(args.origem) as origem, sqlite3.connect(args.destino) as copia:
        origem.backup(copia)
        estado = copia.execute("PRAGMA integrity_check").fetchone()[0]
    if estado != "ok":
        args.destino.unlink(missing_ok=True)
        raise SystemExit(f"O arquivo exportado não passou pela verificação SQLite: {estado}")
    print(f"Cópia pronta para envio: {args.destino.resolve()}")


if __name__ == "__main__":
    main()
