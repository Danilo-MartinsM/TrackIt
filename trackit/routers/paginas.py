"""Rotas relacionadas a paginas."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

import models
from trackit.templates import templates
from trackit.database import get_db
from trackit.security import conta_admin_ativa, url_login_admin, usuario_admin_ativo, usuario_ativo
from trackit.services import consultar_equipamentos


router = APIRouter()


# Páginas da aplicação: área pessoal para funcionários autenticados e inventário,
# histórico e administração para contas com a segunda autenticação concluída.
@router.get("/bipar/{equipamento_id}")
def tela_bipar(
    equipamento_id: str, 
    request: Request, 
    db: Session = Depends(get_db)
):
    """Exibe formulário de transferência e exige sessão autenticada."""
    usuario_id = request.session.get("usuario_id")
    if not usuario_id or not usuario_ativo(request, db):
        caminho_tentado = request.url.path
        return RedirectResponse(url=f"/login?proxima={caminho_tentado}", status_code=303)
        
    equipamento_banco = db.query(models.Equipamento).filter(models.Equipamento.id == equipamento_id).first()
    
    if equipamento_banco is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado!")

    usuarios_banco = db.query(models.Usuario).filter(models.Usuario.ativo.is_(True)).all()
    locais_banco = db.query(models.Local).filter(models.Local.ativo.is_(True)).all()
    setores_banco = db.query(models.Setor).filter(models.Setor.ativo.is_(True)).all()
    
    return templates.TemplateResponse(
            request=request,
            name="bipar.html", 
            context={
                "equipamento": equipamento_banco,
                "usuarios": usuarios_banco,
                "locais": locais_banco,
                "setores": setores_banco,
                "is_admin": usuario_admin_ativo(request, db),
                "conta_admin": conta_admin_ativa(request, db),
            }
        )

@router.get("/dashboard")
def tela_dashboard(
    request: Request,
    busca: str | None = None,
    filtro_local: str | None = None,
    filtro_usuario: str | None = None,
    filtro_setor: str | None = None,
    status_equipamento: str = "ativos",
    db: Session = Depends(get_db)
):
    """Mostra ativos, inativos ou todos os equipamentos para administradores."""
    usuario_id = request.session.get("usuario_id")
    if not usuario_id or not usuario_ativo(request, db):
        return RedirectResponse(url="/login", status_code=303)
        
    is_admin = usuario_admin_ativo(request, db)
    if not is_admin:
        if conta_admin_ativa(request, db):
            return RedirectResponse(url=url_login_admin(request.url.path), status_code=303)
        return RedirectResponse(url="/minha-area", status_code=303)
    
    equipamentos = consultar_equipamentos(
        db, busca, filtro_local, filtro_usuario, filtro_setor, status_equipamento
    ).all()
    locais = db.query(models.Local).all()
    usuarios = db.query(models.Usuario).filter(models.Usuario.ativo.is_(True)).all()
    setores = db.query(models.Setor).all()

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "equipamentos": equipamentos,
            "locais": locais,
            "usuarios": usuarios,
            "setores": setores,
            "busca": busca,
            "filtro_local": filtro_local,
            "filtro_usuario": filtro_usuario,
            "filtro_setor": filtro_setor,
            "status_equipamento": status_equipamento,
        }
    )


@router.get("/minha-area/notificacoes")
def notificacoes_transferencias(request: Request, db: Session = Depends(get_db)):
    """Fornece somente ao usuário conectado os pedidos de transferência recebidos."""
    usuario_id = request.session.get("usuario_id")
    if not usuario_id or not usuario_ativo(request, db):
        raise HTTPException(status_code=401, detail="Entre novamente para consultar as notificações.")
    pedidos = db.query(models.TransferenciaPendente).filter(
        models.TransferenciaPendente.responsavel_id == usuario_id
    ).order_by(models.TransferenciaPendente.id.desc()).all()
    return {
        "total": len(pedidos),
        "transferencias": [
            {
                "id": pedido.id,
                "equipamento": pedido.equipamento.nome,
                "entregador": pedido.entregador.nome,
                "local": pedido.local.nome,
                "setor": pedido.setor.nome if pedido.setor else None,
            }
            for pedido in pedidos
        ],
    }


