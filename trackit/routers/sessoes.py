"""Rotas relacionadas a sessoes."""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session, selectinload

import models
from trackit.database import get_db
from trackit.limite_tentativas import endereco_cliente, limitador_login_admin, mensagem_bloqueio
from trackit.security import (
    conta_admin_ativa,
    usuario_admin_ativo,
    usuario_ativo,
    verificar_senha_admin,
)
from trackit.templates import templates

router = APIRouter()


@router.post("/login-ti")
def validar_login_ti(
    request: Request,
    username: str = Form(...),
    senha: str = Form(...),
    proxima: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Autentica conta administrativa e envia usuários comuns à rota correta."""
    endereco = endereco_cliente(request)
    espera = limitador_login_admin.reservar(endereco)
    if espera is not None:
        return templates.TemplateResponse(
            request=request,
            name="login_ti.html",
            context={"erro": mensagem_bloqueio(espera), "proxima": proxima},
            status_code=429,
            headers={"Retry-After": str(espera)},
        )
    usuario_banco = (
        db.query(models.Usuario)
        .filter(
            models.Usuario.username == username,
            models.Usuario.ativo.is_(True),
        )
        .first()
    )

    senha_valida = verificar_senha_admin(usuario_banco, senha)

    if usuario_banco is None or senha_valida is False or usuario_banco.admin is False:
        return templates.TemplateResponse(
            request=request,
            name="login_ti.html",
            context={"erro": "Credenciais inválidas ou acesso negado!", "proxima": proxima},
        )

    limitador_login_admin.liberar(endereco)
    request.session.clear()
    request.session["usuario_id"] = usuario_banco.id
    request.session["usuario_nome"] = usuario_banco.nome
    request.session["admin"] = usuario_banco.admin
    request.session["admin_autenticado"] = True

    destino = (
        proxima
        if proxima
        and proxima.startswith("/")
        and not proxima.startswith("//")
        and "\\" not in proxima
        else "/dashboard"
    )
    return RedirectResponse(url=destino, status_code=303)


@router.get("/minha-area")
def tela_minha_area(request: Request, db: Session = Depends(get_db)):
    """Mostra custódia atual do usuário e pedidos recebidos aguardando decisão."""
    usuario_id = request.session.get("usuario_id")
    if not usuario_id or not usuario_ativo(request, db):
        request.session.clear()
        return RedirectResponse(url="/login", status_code=303)

    meus_equipamentos = (
        db.query(models.Equipamento)
        .options(
            selectinload(models.Equipamento.local),
        )
        .filter(
            models.Equipamento.ativo == True, models.Equipamento.responsavel_atual_id == usuario_id
        )
        .all()
    )
    transferencias_pendentes = (
        db.query(models.TransferenciaPendente)
        .options(
            selectinload(models.TransferenciaPendente.equipamento),
            selectinload(models.TransferenciaPendente.entregador),
            selectinload(models.TransferenciaPendente.local),
            selectinload(models.TransferenciaPendente.setor),
        )
        .filter(models.TransferenciaPendente.responsavel_id == usuario_id)
        .all()
    )

    return templates.TemplateResponse(
        request=request,
        name="minha_area.html",
        context={
            "equipamentos": meus_equipamentos,
            "transferencias_pendentes": transferencias_pendentes,
            "nome_usuario": request.session.get("usuario_nome"),
            "is_admin": usuario_admin_ativo(request, db),
            "conta_admin": conta_admin_ativa(request, db),
            "is_supervisor": bool(
                db.query(models.Usuario)
                .filter(
                    models.Usuario.id == usuario_id,
                    models.Usuario.supervisor.is_(True),
                    models.Usuario.ativo.is_(True),
                )
                .first()
            ),
        },
    )


@router.post("/logout")
def sair(request: Request):
    """Encerra a sessão atual e redireciona para o login."""
    request.session.clear()

    return RedirectResponse(url="/login", status_code=303)
