"""Copia um backup SQLite para um banco PostgreSQL ou MySQL vazio.

Use um backup baixado da instalação que contém os dados atuais. A variável
DATABASE_URL aponta para o banco de destino; este script recusa destinos com
registros para não sobrescrever silenciosamente uma base existente.
"""

import argparse
from pathlib import Path

from sqlalchemy import Integer, MetaData, create_engine, func, inspect, select, text
from sqlalchemy.engine import URL

import models  # Registra os modelos em Base antes da criação do esquema destino.
from database import Base, DATABASE_URL, engine as engine_destino
from trackit.database import preparar_banco


def argumentos() -> argparse.Namespace:
    """Lê o caminho do backup local recebido da tela administrativa."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup_sqlite", type=Path, help="Arquivo .db/.sqlite/.sqlite3 baixado do TrackIT")
    return parser.parse_args()


def copiar_dados(caminho_backup: Path) -> None:
    """Valida a origem, cria o esquema e insere linhas sem limpar o destino."""
    if not caminho_backup.is_file():
        raise SystemExit(f"Arquivo não encontrado: {caminho_backup}")
    if caminho_backup.resolve() == Path("custodia.db").resolve():
        raise SystemExit("Use um backup baixado e separado; não leia o banco ativo do projeto.")
    if engine_destino.dialect.name not in {"postgresql", "mysql"}:
        raise SystemExit("DATABASE_URL precisa apontar para PostgreSQL ou MySQL.")

    url_origem = URL.create("sqlite", database=str(caminho_backup.resolve()))
    engine_origem = create_engine(url_origem)
    tabelas_destino = Base.metadata.sorted_tables
    try:
        tabelas_existentes = set(inspect(engine_destino).get_table_names())
        # Não inserir por cima de contas ou ativos que já estejam no destino.
        with engine_destino.connect() as conexao:
            for tabela in tabelas_destino:
                if tabela.name in tabelas_existentes:
                    quantidade = conexao.execute(select(func.count()).select_from(tabela)).scalar_one()
                    if quantidade:
                        raise SystemExit(
                            f'O destino já contém {quantidade} registro(s) em "{tabela.name}". '
                            "Escolha uma base vazia para evitar mistura de cadastros."
                        )

        preparar_banco()
        tabelas_origem = set(inspect(engine_origem).get_table_names())
        obrigatorias = {"usuarios", "equipamentos", "locais", "setores"}
        if not obrigatorias.issubset(tabelas_origem):
            raise SystemExit("O backup não contém as tabelas essenciais do TrackIT.")

        reflexao_origem = MetaData()
        reflexao_origem.reflect(bind=engine_origem, only=[t.name for t in tabelas_destino if t.name in tabelas_origem])
        totais = {}
        with engine_origem.connect() as conexao_origem, engine_destino.begin() as conexao_destino:
            for tabela_destino in tabelas_destino:
                tabela_origem = reflexao_origem.tables.get(tabela_destino.name)
                if tabela_origem is None:
                    continue
                nomes_compartilhados = [
                    coluna.name for coluna in tabela_destino.columns
                    if coluna.name in tabela_origem.c
                ]
                insercao = tabela_destino.insert()
                total = 0
                resultado = conexao_origem.execute(select(tabela_origem))
                while linhas := resultado.fetchmany(500):
                    dados = [
                        {nome: linha._mapping[nome] for nome in nomes_compartilhados}
                        for linha in linhas
                    ]
                    conexao_destino.execute(insercao, dados)
                    total += len(dados)
                totais[tabela_destino.name] = total

            # Inserções com IDs preservados precisam avançar sequências PostgreSQL.
            if engine_destino.dialect.name == "postgresql":
                for tabela_destino in tabelas_destino:
                    chave = next((
                        coluna for coluna in tabela_destino.primary_key.columns
                        if isinstance(coluna.type, Integer) and coluna.autoincrement is not False
                    ), None)
                    if chave is None:
                        continue
                    ultimo_id = conexao_destino.execute(select(func.max(chave))).scalar_one()
                    if ultimo_id is not None:
                        conexao_destino.execute(
                            text("SELECT setval(pg_get_serial_sequence(:tabela, :coluna), :ultimo, true)"),
                            {"tabela": f"{tabela_destino.name}.{chave.name}", "coluna": chave.name, "ultimo": ultimo_id},
                        )

        for tabela, quantidade in totais.items():
            print(f"{tabela}: {quantidade} registro(s) copiado(s)")
        print("Migração concluída. Confira os totais antes de trocar DATABASE_URL na hospedagem.")
    finally:
        engine_origem.dispose()


if __name__ == "__main__":
    if not DATABASE_URL:
        raise SystemExit("Defina DATABASE_URL com a conexão do banco de destino.")
    copiar_dados(argumentos().backup_sqlite)
