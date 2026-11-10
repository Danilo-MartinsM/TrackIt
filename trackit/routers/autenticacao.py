"""Rotas relacionadas a autenticacao."""

import re

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import models
from trackit.database import get_db
from trackit.limite_tentativas import (
    endereco_cliente,
    limitador_login_pin,
    limitador_troca_pin,
    mensagem_bloqueio,
)
from trackit.security import (
    autenticar_pin,
    destino_interno,
    gerar_hash,
    gerar_impressao_pin,
    pin_e_simples,
    usuario_admin_ativo,
    validar_pin_disponivel,
    verificar_senha,
)
from trackit.services import registrar_auditoria
from trackit.templates import templates

router = APIRouter()

PIN_INDISPONIVEL = "Este PIN não está disponível. Escolha outro."


@router.get("/login")
def tela_login(request: Request, proxima: str | None = None):
    """Exibe o formulário de PIN e preserva o destino solicitado após o login."""
    return templates.TemplateResponse(
        request=request, name="login.html", context={"request": request, "proxima": proxima}
    )


@router.post("/login")
def validar_login(
    request: Request,
    # Quatro dígitos seguem aceitos só enquanto houver contas com o PIN anterior.
    pin: str = Form(..., min_length=4, max_length=6, pattern=r"^[0-9]{4}([0-9]{2})?$"),
    proxima: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Localiza o usuário cujo PIN corresponde e cria a sessão autenticada."""
    endereco = endereco_cliente(request)
    espera = limitador_login_pin.reservar(endereco)
    if espera is not None:
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={"erro": mensagem_bloqueio(espera), "proxima": proxima},
            status_code=429,
            headers={"Retry-After": str(espera)},
        )
    usuario_autenticado = autenticar_pin(pin, db)
    if usuario_autenticado is None:
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "erro": "Usuário ou senha incorretos!",
                "proxima": proxima,
            },
        )
    limitador_login_pin.liberar(endereco)
    request.session.clear()
    request.session["usuario_id"] = usuario_autenticado.id
    request.session["usuario_nome"] = usuario_autenticado.nome
    request.session["admin"] = usuario_autenticado.admin
    request.session["admin_autenticado"] = False
    if usuario_autenticado.pin_provisorio:
        request.session["pin_provisorio"] = True
    if usuario_autenticado.supervisor:
        return RedirectResponse(url="/dashboard", status_code=303)
    if destino_interno(proxima):
        return RedirectResponse(url=proxima, status_code=303)
    return RedirectResponse(url="/minha-area", status_code=303)


@router.get("/login-ti")
def tela_login_ti(request: Request):
    """Exibe o formulário de login administrativo por usuário e senha."""
    proxima = request.query_params.get("proxima")
    # A autenticação por PIN dá acesso apenas à área pessoal; só a sessão marcada
    # depois da senha admin pode pular esta etapa e abrir o painel.
    if request.session.get("usuario_id") and request.session.get("admin_autenticado") is True:
        return RedirectResponse(url="/dashboard", status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="login_ti.html",
        context={
            "proxima": proxima,
            "restaurado": request.query_params.get("restaurado") == "1",
        },
    )


def _usuario_da_sessao(request: Request, db: Session) -> models.Usuario | None:
    return (
        db.query(models.Usuario)
        .filter(
            models.Usuario.id == request.session.get("usuario_id"),
            models.Usuario.ativo.is_(True),
        )
        .first()
    )


def _destino_apos_troca(request: Request, usuario: models.Usuario, proxima: str | None) -> str:
    if destino_interno(proxima):
        return proxima
    if usuario.supervisor or request.session.get("admin_autenticado") is True:
        return "/dashboard"
    return "/minha-area"


def _tela_troca_pin(
    request: Request,
    db: Session,
    usuario: models.Usuario,
    proxima: str | None,
    erro: str | None = None,
    status_code: int = 200,
    headers: dict | None = None,
):
    return templates.TemplateResponse(
        request=request,
        name="trocar_pin.html",
        context={
            "erro": erro,
            "proxima": proxima,
            "obrigatorio": bool(request.session.get("pin_provisorio")),
            "is_admin": usuario_admin_ativo(request, db),
            "is_supervisor": usuario.supervisor,
            "conta_admin": usuario.admin,
        },
        status_code=status_code,
        headers=headers,
    )


@router.get("/trocar-pin")
def tela_trocar_pin(request: Request, proxima: str | None = None, db: Session = Depends(get_db)):
    """Mostra a troca do próprio PIN, obrigatória enquanto ele for provisório."""
    usuario = _usuario_da_sessao(request, db)
    if usuario is None:
        return RedirectResponse(url="/login", status_code=303)
    # Outra sessão da mesma pessoa pode já ter concluído a troca.
    if request.session.get("pin_provisorio") and not usuario.pin_provisorio:
        request.session.pop("pin_provisorio")
        return RedirectResponse(url=_destino_apos_troca(request, usuario, proxima), status_code=303)
    return _tela_troca_pin(request, db, usuario, proxima)


@router.post("/trocar-pin")
def trocar_pin(
    request: Request,
    pin_atual: str = Form(...),
    novo_pin: str = Form(...),
    confirmacao: str = Form(...),
    proxima: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Substitui o PIN depois de confirmar o atual; só o dono passa a conhecer o novo."""
    usuario = _usuario_da_sessao(request, db)
    if usuario is None:
        return RedirectResponse(url="/login", status_code=303)

    def recusar(mensagem: str):
        return _tela_troca_pin(request, db, usuario, proxima, mensagem, status_code=400)

    # Erros de digitação não dependem de nenhum PIN salvo e não consomem tentativas.
    if not re.fullmatch(r"[0-9]{6}", novo_pin):
        return recusar("O novo PIN deve ter exatamente 6 números.")
    if novo_pin != confirmacao:
        return recusar("A confirmação não confere com o novo PIN.")
    if pin_e_simples(novo_pin):
        return recusar("Este PIN é muito simples. Evite números repetidos ou em sequência.")

    chave = str(usuario.id)
    espera = limitador_troca_pin.reservar(chave)
    if espera is not None:
        return _tela_troca_pin(
            request,
            db,
            usuario,
            proxima,
            mensagem_bloqueio(espera),
            status_code=429,
            headers={"Retry-After": str(espera)},
        )
    if not verificar_senha(pin_atual, usuario.pin):
        return recusar("PIN atual incorreto.")
    if verificar_senha(novo_pin, usuario.pin):
        return recusar("O novo PIN deve ser diferente do atual.")
    if verificar_senha(novo_pin, usuario.senha_admin or ""):
        return recusar("O PIN deve ser diferente da senha administrativa.")
    try:
        validar_pin_disponivel(novo_pin, db, usuario_id=usuario.id)
    except HTTPException:
        return recusar(PIN_INDISPONIVEL)

    usuario.pin = gerar_hash(novo_pin)
    usuario.pin_fingerprint = gerar_impressao_pin(novo_pin)
    usuario.pin_provisorio = False
    registrar_auditoria(
        db, request, "Troca de PIN", "Usuário", usuario.id, f"{usuario.nome} trocou o próprio PIN."
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return recusar(PIN_INDISPONIVEL)

    limitador_troca_pin.liberar(chave)
    request.session.pop("pin_provisorio", None)
    return RedirectResponse(url=_destino_apos_troca(request, usuario, proxima), status_code=303)
