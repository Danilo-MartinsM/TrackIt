"""Testes do script que gera as cópias diárias do banco."""

import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import backup_sqlite


class BackupDiarioTests(unittest.TestCase):
    def setUp(self):
        temporario = tempfile.TemporaryDirectory()
        self.addCleanup(temporario.cleanup)
        self.raiz = Path(temporario.name)
        self.backups = self.raiz / "backups"
        self.backups.mkdir()

    def criar_arquivos(self, *nomes):
        for nome in nomes:
            (self.backups / nome).write_bytes(b"x")

    def nomes(self):
        return sorted(arquivo.name for arquivo in self.backups.iterdir())

    def test_retencao_mantem_os_diarios_mais_recentes(self):
        self.criar_arquivos(
            "trackit_diario_20260101_030000_000001.db",
            "trackit_diario_20260102_030000_000001.db",
            "trackit_diario_20260103_030000_000001.db",
            "trackit_diario_20260104_030000_000001.db",
        )
        removidos = backup_sqlite.aplicar_retencao(self.backups, manter=2)
        self.assertEqual(len(removidos), 2)
        self.assertEqual(
            self.nomes(),
            [
                "trackit_diario_20260103_030000_000001.db",
                "trackit_diario_20260104_030000_000001.db",
            ],
        )

    def test_retencao_nunca_apaga_copias_manuais_ou_de_restauracao(self):
        preservados = [
            "trackit_backup_20200101_000000_000001.db",
            "trackit_pre-restauracao_20200101_000000_000001.db",
        ]
        self.criar_arquivos(*preservados, "trackit_diario_20260101_030000_000001.db")
        backup_sqlite.aplicar_retencao(self.backups, manter=0)
        self.assertEqual(self.nomes(), preservados)

    def test_copia_diaria_valida_o_banco_e_usa_o_prefixo_proprio(self):
        banco = self.raiz / "custodia.db"
        with closing(sqlite3.connect(banco)) as conexao:
            conexao.execute("CREATE TABLE itens (nome TEXT)")
            conexao.execute("INSERT INTO itens VALUES ('notebook')")
            conexao.commit()

        destino = backup_sqlite.criar_backup(banco, self.backups, backup_sqlite.PREFIXO_DIARIO)

        self.assertTrue(destino.name.startswith("trackit_diario_"))
        self.assertEqual(destino.suffix, ".db")
        with closing(sqlite3.connect(destino)) as copia:
            self.assertEqual(copia.execute("SELECT nome FROM itens").fetchone()[0], "notebook")
        self.assertEqual([item.name for item in self.backups.glob("*.tmp")], [])


if __name__ == "__main__":
    unittest.main()
