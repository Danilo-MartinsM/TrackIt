"""Rotas relacionadas a autenticacao."""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

import models
from trackit.templates import templates
from trackit.database import get_db
from trackit.security import verificar_senha


router = APIRouter()


@router.get("/login")
def tela_login(
    request: Request,
    proxima: str | None = None
):
    """Exibe o formulário de PIN e preserva o destino solicitado após o login."""
    return templates.TemplateResponse(
        request= request,
        name="login.html",
        context={
            "request": request,
            "proxima": proxima
        }
    )

@router.post("/login")
def validar_login(
    request: Request,
    pin: str = Form(..., min_length=4, max_length=6, pattern=r"^[0-9]{4,6}$"),
    proxima: str | None = Form(None),
    db: Session = Depends(get_db)
):
    """Localiza o usuário cujo PIN corresponde e cria a sessão autenticada."""
    usuarios = db.query(models.Usuario).filter(models.Usuario.ativo.is_(True)).all()

    usuario_autenticado = None

    for usuario in usuarios:
        valido = verificar_senha(pin, usuario.pin)
        if valido == True:
            usuario_autenticado = usuario
            break    
    if usuario_autenticado is None:
        return templates.TemplateResponse(
        request=request,
        name="login.html",
            context={
        "request": request,
        "erro": "Usuário ou senha incorretos!",
        "proxima": proxima
    }
    )
    request.session.clear()
    request.session["usuario_id"] = usuario_autenticado.id
    request.session["usuario_nome"] = usuario_autenticado.nome
    request.session["admin"] = usuario_autenticado.admin
    request.session["admin_autenticado"] = False
    if proxima and proxima.startswith("/") and not proxima.startswith("//") and "\\" not in proxima:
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
    return templates.TemplateResponse(request=request, name="login_ti.html", context={
        "proxima": proxima,
        "restaurado": request.query_params.get("restaurado") == "1",
    })


