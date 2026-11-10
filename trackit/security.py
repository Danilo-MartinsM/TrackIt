"""Autenticação, credenciais e verificações de acesso."""

import hmac
from urllib.parse import urlencode

import bcrypt
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

import models
from trackit.config import APP_SECRET_KEY

# PIN inválido ainda executa um bcrypt para reduzir diferenças de tempo entre
# uma impressão encontrada e uma impressão inexistente.
_HASH_PIN_AUSENTE = bcrypt.hashpw(b"pin-trackit-inexistente", bcrypt.gensalt()).decode("utf-8")
_LIVRES_DA_TROCA_DE_PIN = ("/trocar-pin", "/logout", "/login", "/static/", "/favicon_io/")


def gerar_hash(senha_plana: str) -> str:
    """Gera hash bcrypt com salt aleatório; nunca persista a senha original."""
    senha_bytes = senha_plana.encode("utf-8")
    salt = bcrypt.gensalt()
    hash_bytes = bcrypt.hashpw(senha_bytes, salt)
    return hash_bytes.decode("utf-8")


def verificar_senha(senha_plana: str, senha_criptografada: str) -> bool:
    """Compara credencial digitada com hash salvo usando a verificação bcrypt.

    O bcrypt lança ValueError para senha acima do limite ou hash ausente; nos dois
    casos a credencial simplesmente não confere.
    """
    senha_bytes = senha_plana.encode("utf-8")
    hash_bytes = senha_criptografada.encode("utf-8")
    try:
        return bcrypt.checkpw(senha_bytes, hash_bytes)
    except ValueError:
        return False


def verificar_senha_admin(usuario: models.Usuario | None, senha: str) -> bool:
    """Confere a senha administrativa com custo igual para conta existente ou não."""
    if usuario is None or not usuario.senha_admin:
        verificar_senha(senha, _HASH_PIN_AUSENTE)
        return False
    return verificar_senha(senha, usuario.senha_admin)


def validar_senha_admin(senha: str) -> None:
    """Aplica os limites da senha administrativa: mínimo próprio e máximo do bcrypt."""
    if len(senha) < 8:
        raise HTTPException(
            status_code=400, detail="A senha administrativa deve ter pelo menos 8 caracteres."
        )
    if len(senha.encode("utf-8")) > 72:
        raise HTTPException(
            status_code=400, detail="A senha administrativa deve ter no máximo 72 caracteres."
        )


def gerar_impressao_pin(pin: str) -> str:
    """Produz HMAC estável para detectar PIN repetido sem indexar PIN em claro."""
    return hmac.new(APP_SECRET_KEY.encode("utf-8"), pin.encode("utf-8"), "sha256").hexdigest()


def autenticar_pin(pin: str, db: Session):
    """Localiza pelo HMAC indexado e confirma com um bcrypt.

    Contas antigas sem impressão usam uma busca legada temporária. Quando
    possível, a impressão é atualizada para acelerar os próximos logins. Um
    bcrypt fictício mantém custo semelhante para PIN inválido.
    """
    impressao = gerar_impressao_pin(pin)
    usuario = (
        db.query(models.Usuario)
        .filter(
            models.Usuario.ativo.is_(True),
            models.Usuario.pin_fingerprint == impressao,
        )
        .first()
    )
    if usuario:
        return usuario if verificar_senha(pin, usuario.pin) else None

    usuarios = (
        db.query(models.Usuario)
        .filter(
            models.Usuario.ativo.is_(True),
            models.Usuario.pin_fingerprint.is_(None),
        )
        .all()
    )
    usuario = next((item for item in usuarios if verificar_senha(pin, item.pin)), None)
    if usuario is None:
        verificar_senha(pin, _HASH_PIN_AUSENTE)
        return None

    duplicidade = (
        db.query(models.Usuario.id)
        .filter(
            models.Usuario.pin_fingerprint == impressao,
            models.Usuario.id != usuario.id,
        )
        .first()
    )
    if duplicidade is None:
        usuario.pin_fingerprint = impressao
        db.commit()
    return usuario


def pin_e_simples(pin: str) -> bool:
    """Reconhece dígitos repetidos ou em sequência, os primeiros a serem tentados."""
    passos = {int(depois) - int(antes) for antes, depois in zip(pin, pin[1:], strict=False)}
    return len(passos) == 1 and passos <= {-1, 0, 1}


def destino_interno(destino: str | None) -> bool:
    """Aceita apenas caminhos deste site como retorno depois de uma etapa de acesso."""
    return bool(
        destino and destino.startswith("/") and not destino.startswith("//") and "\\" not in destino
    )


async def exigir_troca_pin(request: Request, call_next):
    """Barra qualquer ação de quem entrou com PIN provisório até ele ser trocado."""
    if request.session.get("pin_provisorio") and not request.url.path.startswith(
        _LIVRES_DA_TROCA_DE_PIN
    ):
        if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
            consulta = f"?{request.url.query}" if request.url.query else ""
            destino = urlencode({"proxima": f"{request.url.path}{consulta}"})
            return RedirectResponse(url=f"/trocar-pin?{destino}", status_code=303)
        return JSONResponse(
            status_code=403, content={"detail": "Troque seu PIN provisório para continuar."}
        )
    return await call_next(request)


def validar_pin_disponivel(pin: str, db: Session, usuario_id: int | None = None) -> None:
    """Rejeita PIN duplicado, incluindo contas legadas sem impressão HMAC.

    Ao editar, usuario_id exclui o próprio registro da busca. Contas migradas são
    resolvidas pelo índice da impressão; bcrypt, deliberadamente lento, fica só
    para contas legadas, cuja impressão ainda não existe para comparar.
    """
    if pin_e_simples(pin):
        raise HTTPException(
            status_code=400,
            detail="Este PIN é muito simples. Evite números repetidos ou em sequência.",
        )
    outros_usuarios = db.query(models.Usuario).filter(models.Usuario.id != usuario_id)
    impressao = gerar_impressao_pin(pin)
    pin_em_uso = (
        outros_usuarios.filter(models.Usuario.pin_fingerprint == impressao).first() is not None
    )
    if not pin_em_uso:
        contas_legadas = outros_usuarios.filter(models.Usuario.pin_fingerprint.is_(None)).all()
        pin_em_uso = any(verificar_senha(pin, usuario.pin) for usuario in contas_legadas)
    if pin_em_uso:
        raise HTTPException(status_code=409, detail="Este PIN já está em uso. Escolha outro PIN.")


def conta_admin_ativa(request: Request, db: Session) -> bool:
    """Revalida no banco o perfil e a ativação, sem confiar só no cookie."""
    usuario_id = request.session.get("usuario_id")
    return bool(
        usuario_id
        and db.query(models.Usuario)
        .filter(
            models.Usuario.id == usuario_id,
            models.Usuario.admin.is_(True),
            models.Usuario.ativo.is_(True),
        )
        .first()
    )


def usuario_admin_ativo(request: Request, db: Session) -> bool:
    """Exige PIN autenticado, segunda autenticação admin e conta admin ativa."""
    return bool(request.session.get("admin_autenticado") is True and conta_admin_ativa(request, db))


def supervisor_ativo(request: Request, db: Session) -> bool:
    """Confirma no banco que a conta ativa possui perfil de supervisor."""
    usuario_id = request.session.get("usuario_id")
    return bool(
        usuario_id
        and db.query(models.Usuario)
        .filter(
            models.Usuario.id == usuario_id,
            models.Usuario.supervisor.is_(True),
            models.Usuario.ativo.is_(True),
        )
        .first()
    )


def url_login_admin(destino: str) -> str:
    """Monta retorno local após login e troca destino externo por dashboard."""
    caminho_seguro = destino if destino_interno(destino) else "/dashboard"
    return f"/login-ti?{urlencode({'proxima': caminho_seguro})}"


def usuario_ativo(request: Request, db: Session) -> bool:
    """Consulta se a conta da sessão ainda existe e não foi desativada."""
    usuario_id = request.session.get("usuario_id")
    return bool(
        usuario_id
        and db.query(models.Usuario)
        .filter(
            models.Usuario.id == usuario_id,
            models.Usuario.ativo.is_(True),
        )
        .first()
    )


def exigir_admin(request: Request, db: Session) -> None:
    """Centraliza a barreira de acesso às ações exclusivas do painel admin."""
    if not usuario_admin_ativo(request, db):
        raise HTTPException(
            status_code=403, detail="Acesso permitido somente para administradores."
        )
