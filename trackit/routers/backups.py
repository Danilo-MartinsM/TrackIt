"""Rotas relacionadas a backups."""

import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session

import models
from database import SessionLocal, engine
from trackit.templates import templates
from trackit.database import get_db, preparar_banco
from trackit.security import exigir_admin
from trackit.services import registrar_auditoria


router = APIRouter()


def caminho_banco_dados() -> Path:
    """Resolve o arquivo SQLite efetivamente usado pelo engine atual."""
    banco = engine.url.database
    if not banco or banco == ":memory:":
        raise HTTPException(status_code=500, detail="Backup disponível apenas para banco SQLite em arquivo.")
    return Path(banco).resolve()


def criar_backup_sqlite(destino: Path) -> None:
    """Usa a API de backup do SQLite para copiar transações confirmadas."""
    origem = caminho_banco_dados()
    destino.parent.mkdir(parents=True, exist_ok=True)
    # A API nativa de backup também trata o journal do SQLite; copiar o arquivo
    # com shutil durante gravações poderia produzir um snapshot inconsistente.
    with closing(sqlite3.connect(origem)) as conexao_origem, closing(sqlite3.connect(destino)) as conexao_destino:
        conexao_origem.backup(conexao_destino)


@router.get("/admin/backup")
def tela_backup(request: Request, db: Session = Depends(get_db)):
    """Mostra as ações de backup e restauração somente para admins autenticados."""
    exigir_admin(request, db)
    sqlite_ativo = engine.dialect.name == "sqlite"
    pasta = caminho_banco_dados().parent / ".trackit_backups" if sqlite_ativo else None
    arquivos = sorted(pasta.glob("trackit_*.db"), key=lambda item: item.stat().st_mtime, reverse=True) if pasta and pasta.exists() else []
    return templates.TemplateResponse(
        request=request,
        name="admin_backup.html",
        context={"backups": arquivos, "mensagem": request.query_params.get("mensagem"), "sqlite_ativo": sqlite_ativo, "dialeto_banco": engine.dialect.name},
    )


@router.post("/admin/backup/criar")
def baixar_backup(request: Request, db: Session = Depends(get_db)):
    """Cria e envia um snapshot baixável do banco para o administrador."""
    exigir_admin(request, db)
    if engine.dialect.name != "sqlite":
        raise HTTPException(status_code=501, detail="O backup desta tela é exclusivo do SQLite. Use a ferramenta de backup do provedor do banco conectado.")
    nome = f"trackit_backup_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.db"
    destino = caminho_banco_dados().parent / ".trackit_backups" / nome
    criar_backup_sqlite(destino)
    registrar_auditoria(db, request, "Backup", "Banco de dados", nome, "Backup do banco baixado.")
    db.commit()
    return FileResponse(destino, media_type="application/vnd.sqlite3", filename=nome)


@router.get("/admin/backup/baixar/{nome}")
def baixar_backup_salvo(nome: str, request: Request, db: Session = Depends(get_db)):
    """Entrega apenas backups salvos na pasta privada do TrackIT."""
    exigir_admin(request, db)
    if engine.dialect.name != "sqlite":
        raise HTTPException(status_code=501, detail="Os arquivos desta tela são backups SQLite locais.")
    if Path(nome).name != nome or not nome.startswith("trackit_") or not nome.endswith(".db"):
        raise HTTPException(status_code=404, detail="Backup não encontrado.")
    arquivo = caminho_banco_dados().parent / ".trackit_backups" / nome
    if not arquivo.is_file():
        raise HTTPException(status_code=404, detail="Backup não encontrado.")
    return FileResponse(arquivo, media_type="application/vnd.sqlite3", filename=nome)


@router.post("/admin/backup/restaurar")
def restaurar_backup(
    request: Request,
    arquivo: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """Valida, salva o estado atual e troca o banco com rollback em caso de erro.

    O upload é limitado em tamanho, validado como SQLite íntegro e inspecionado
    quanto às tabelas e colunas necessárias antes de substituir qualquer dado.
    """
    exigir_admin(request, db)
    if engine.dialect.name != "sqlite":
        raise HTTPException(status_code=501, detail="A restauração desta tela aceita apenas SQLite. Use a ferramenta de migração documentada para o banco conectado.")
    nome_original = Path(arquivo.filename or "").name
    if Path(nome_original).suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
        raise HTTPException(status_code=400, detail="Selecione um arquivo .db, .sqlite ou .sqlite3.")

    banco = caminho_banco_dados()
    pasta_backups = banco.parent / ".trackit_backups"
    pasta_backups.mkdir(parents=True, exist_ok=True)
    # O temporário fica no mesmo diretório para permitir troca atômica no volume
    # local. O bloco finally remove uploads que não chegaram a ser instalados.
    temporario = None
    try:
        with tempfile.NamedTemporaryFile(prefix="trackit_upload_", suffix=".db", dir=banco.parent, delete=False) as saida:
            temporario = Path(saida.name)
            total = 0
            while trecho := arquivo.file.read(1024 * 1024):
                total += len(trecho)
                if total > 100 * 1024 * 1024:
                    raise HTTPException(status_code=413, detail="O arquivo de backup excede o limite de 100 MB.")
                saida.write(trecho)

        # Verificar a assinatura evita tentar abrir como banco um arquivo apenas
        # renomeado para .db, antes da inspeção detalhada da estrutura SQLite.
        with temporario.open("rb") as entrada:
            if entrada.read(16) != b"SQLite format 3\x00":
                raise HTTPException(status_code=400, detail="O arquivo enviado não é um banco SQLite válido.")
        try:
            with closing(sqlite3.connect(f"file:{temporario.as_posix()}?mode=ro", uri=True)) as validacao:
                if validacao.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise HTTPException(status_code=400, detail="O banco enviado está corrompido.")
                tabelas = {linha[0] for linha in validacao.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not {"usuarios", "equipamentos", "locais", "setores"}.issubset(tabelas):
                    raise HTTPException(status_code=400, detail="O arquivo não contém as tabelas necessárias do TrackIT.")
                colunas_necessarias = {
                    "usuarios": {"id", "nome", "username", "pin", "local_id", "admin"},
                    "equipamentos": {"id", "nome", "local_atual_id", "responsavel_atual_id", "setor_atual_id", "ativo"},
                    "locais": {"id", "nome"},
                    "setores": {"id", "nome"},
                }
                for tabela, necessarias in colunas_necessarias.items():
                    presentes = {coluna[1] for coluna in validacao.execute(f"PRAGMA table_info({tabela})")}
                    if not necessarias.issubset(presentes):
                        raise HTTPException(status_code=400, detail="O banco enviado não tem uma estrutura compatível com o TrackIT.")
        except sqlite3.DatabaseError as erro:
            raise HTTPException(status_code=400, detail="Não foi possível ler o banco enviado.") from erro

        # Criar snapshot anterior à troca fornece o arquivo de rollback se o
        # banco recebido não puder ser migrado para o esquema atual.
        nome_previo = f"trackit_pre-restauracao_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.db"
        backup_previo = pasta_backups / nome_previo
        db.flush()
        criar_backup_sqlite(backup_previo)
        db.close()
        engine.dispose()
        for sufixo in ("-wal", "-shm"):
            Path(f"{banco}{sufixo}").unlink(missing_ok=True)
        os.replace(temporario, banco)
        temporario = None
        try:
            preparar_banco()
        except Exception as erro:
            engine.dispose()
            restauracao_segura = banco.with_name(f"{banco.name}.rollback")
            shutil.copy2(backup_previo, restauracao_segura)
            os.replace(restauracao_segura, banco)
            preparar_banco()
            raise HTTPException(status_code=400, detail="A restauração falhou; os dados anteriores foram recuperados.") from erro

        auditoria = SessionLocal()
        try:
            usuario_id = request.session.get("usuario_id")
            if usuario_id and auditoria.query(models.Usuario.id).filter(models.Usuario.id == usuario_id).first():
                registrar_auditoria(auditoria, request, "Restauração", "Banco de dados", nome_previo,
                                    "Restauração concluída; cópia anterior salva automaticamente.")
                auditoria.commit()
        finally:
            auditoria.close()
        # A cópia restaurada pode ter outras contas e credenciais; exigir login
        # novamente impede que a sessão anterior continue apontando para ela.
        request.session.clear()
        return RedirectResponse(url="/login-ti?restaurado=1", status_code=303)
    finally:
        if temporario:
            temporario.unlink(missing_ok=True)
        arquivo.file.close()

