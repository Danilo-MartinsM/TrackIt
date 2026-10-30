"""Autenticação, credenciais e verificações de acesso."""

import hmac

import bcrypt
from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

import models
from trackit.config import APP_SECRET_KEY


def gerar_hash(senha_plana: str) -> str:
    """Gera hash bcrypt com salt aleatório; nunca persista a senha original."""
    senha_bytes = senha_plana.encode('utf-8')
    salt = bcrypt.gensalt()
    hash_bytes = bcrypt.hashpw(senha_bytes, salt)
    return hash_bytes.decode('utf-8')

def verificar_senha(senha_plana: str, senha_criptografada: str) -> bool:
    """Compara credencial digitada com hash salvo usando a verificação bcrypt."""
    senha_bytes = senha_plana.encode('utf-8')
    hash_bytes = senha_criptografada.encode('utf-8')
    return bcrypt.checkpw(senha_bytes, hash_bytes)


def gerar_impressao_pin(pin: str) -> str:
    """Produz HMAC estável para detectar PIN repetido sem indexar PIN em claro."""
    return hmac.new(APP_SECRET_KEY.encode("utf-8"), pin.encode("utf-8"), "sha256").hexdigest()


def validar_pin_disponivel(pin: str, db: Session, usuario_id: int | None = None) -> None:
    """Rejeita PIN duplicado, incluindo contas legadas sem impressão HMAC.

    Ao editar, usuario_id exclui o próprio registro da busca; a verificação por
    bcrypt cobre dados antigos e a impressão acelera cadastros já migrados.
    """
    candidatos = db.query(models.Usuario).filter(models.Usuario.id != usuario_id).all()
    impressao = gerar_impressao_pin(pin)
    for usuario in candidatos:
        if usuario.pin_fingerprint == impressao:
            raise HTTPException(status_code=409, detail="Este PIN já está em uso. Escolha outro PIN.")
        if verificar_senha(pin, usuario.pin):
            raise HTTPException(status_code=409, detail="Este PIN já está em uso. Escolha outro PIN.")


def conta_admin_ativa(request: Request, db: Session) -> bool:
    """Revalida no banco o perfil e a ativação, sem confiar só no cookie."""
    usuario_id = request.session.get("usuario_id")
    return bool(usuario_id and db.query(models.Usuario).filter(
        models.Usuario.id == usuario_id,
        models.Usuario.admin.is_(True),
        models.Usuario.ativo.is_(True),
    ).first())


def usuario_admin_ativo(request: Request, db: Session) -> bool:
    """Exige PIN autenticado, segunda autenticação admin e conta admin ativa."""
    return bool(request.session.get("admin_autenticado") is True and conta_admin_ativa(request, db))


def url_login_admin(destino: str) -> str:
    """Monta retorno local após login e troca destino externo por dashboard."""
    from urllib.parse import urlencode
    caminho_seguro = destino if destino.startswith("/") and not destino.startswith("//") and "\\" not in destino else "/dashboard"
    return f"/login-ti?{urlencode({'proxima': caminho_seguro})}"


def usuario_ativo(request: Request, db: Session) -> bool:
    """Consulta se a conta da sessão ainda existe e não foi desativada."""
    usuario_id = request.session.get("usuario_id")
    return bool(usuario_id and db.query(models.Usuario).filter(
        models.Usuario.id == usuario_id,
        models.Usuario.ativo.is_(True),
    ).first())


def exigir_admin(request: Request, db: Session) -> None:
    """Centraliza a barreira de acesso às ações exclusivas do painel admin."""
    if not usuario_admin_ativo(request, db):
        raise HTTPException(status_code=403, detail="Acesso permitido somente para administradores.")
