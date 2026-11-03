"""Rotas relacionadas a paginas."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, or_
from sqlalchemy.orm import selectinload
from sqlalchemy.orm import Session
from urllib.parse import urlencode

import models
from trackit.templates import templates
from trackit.database import get_db
from trackit.security import (conta_admin_ativa, url_login_admin, usuario_admin_ativo,
                              usuario_ativo, supervisor_ativo)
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
                "is_supervisor": supervisor_ativo(request, db),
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
    consulta: str | None = None,
    pagina: int = 1,
    tamanho_pagina: int = 25,
    db: Session = Depends(get_db)
):
    """Exibe inventário administrativo ou a visão de unidade do supervisor."""
    usuario_id = request.session.get("usuario_id")
    if not usuario_id or not usuario_ativo(request, db):
        return RedirectResponse(url="/login", status_code=303)
        
    usuario = db.query(models.Usuario).filter(models.Usuario.id == usuario_id).first()
    is_admin = usuario_admin_ativo(request, db)
    is_supervisor = supervisor_ativo(request, db)
    if not is_admin and not is_supervisor:
        if conta_admin_ativa(request, db) or bool(usuario and usuario.admin):
            return RedirectResponse(url=url_login_admin(request.url.path), status_code=303)
        return RedirectResponse(url="/minha-area", status_code=303)

    tamanho_pagina = tamanho_pagina if tamanho_pagina in {25, 50, 100} else 25
    pagina = max(1, pagina)
    consulta_realizada = bool(
        consulta == "1"
        or any(nome in request.query_params for nome in (
            "busca", "filtro_local", "filtro_usuario", "filtro_setor", "status_equipamento"
        ))
    )
    locais = db.query(models.Local).order_by(models.Local.nome).all() if is_admin else []
    usuarios = db.query(models.Usuario).filter(models.Usuario.ativo.is_(True)).order_by(models.Usuario.nome).all() if is_admin else []
    setores = db.query(models.Setor).order_by(models.Setor.nome).all() if is_admin else []
    equipamentos = []
    total = 0
    total_paginas = 0
    ultima_movimentacao = {}

    if consulta_realizada:
        if is_supervisor and not is_admin:
            status_equipamento = "ativos"
            consulta_equipamentos = consultar_equipamentos(db, busca, None, None, None, "ativos")
            consulta_equipamentos = consulta_equipamentos.filter(or_(
                models.Equipamento.responsavel_atual_id == usuario.id,
                models.Equipamento.local_atual_id == usuario.local_id,
                models.Equipamento.transferencia_pendente.has(
                    or_(
                        models.TransferenciaPendente.responsavel_id == usuario.id,
                        models.TransferenciaPendente.local_id == usuario.local_id,
                    )
                ),
            ))
            filtro_local = filtro_usuario = filtro_setor = None
        else:
            consulta_equipamentos = consultar_equipamentos(
                db, busca, filtro_local, filtro_usuario, filtro_setor, status_equipamento
            )
        consulta_equipamentos = consulta_equipamentos.options(
            selectinload(models.Equipamento.local),
            selectinload(models.Equipamento.responsavel),
            selectinload(models.Equipamento.setor),
            selectinload(models.Equipamento.transferencia_pendente).selectinload(models.TransferenciaPendente.entregador),
            selectinload(models.Equipamento.transferencia_pendente).selectinload(models.TransferenciaPendente.recebedor),
        )
        total = consulta_equipamentos.order_by(None).count()
        total_paginas = max(1, (total + tamanho_pagina - 1) // tamanho_pagina)
        pagina = min(pagina, total_paginas)
        equipamentos = consulta_equipamentos.order_by(models.Equipamento.nome).offset(
            (pagina - 1) * tamanho_pagina
        ).limit(tamanho_pagina).all()

        ids = [equipamento.id for equipamento in equipamentos]
        if ids:
            mais_recentes = db.query(
                models.HistoricoMovimentacao.equipamento_id.label("equipamento_id"),
                func.max(models.HistoricoMovimentacao.id).label("movimentacao_id"),
            ).filter(models.HistoricoMovimentacao.equipamento_id.in_(ids)).group_by(
                models.HistoricoMovimentacao.equipamento_id
            ).subquery()
            ultima_movimentacao = {
                equipamento_id: data_hora
                for equipamento_id, data_hora in db.query(
                    models.HistoricoMovimentacao.equipamento_id,
                    models.HistoricoMovimentacao.data_hora,
                ).join(mais_recentes, models.HistoricoMovimentacao.id == mais_recentes.c.movimentacao_id).all()
            }

    filtros_query = urlencode([
        ("consulta", "1"), ("busca", busca or ""), ("status_equipamento", status_equipamento),
        ("tamanho_pagina", tamanho_pagina),
        *(([("filtro_local", filtro_local)] if filtro_local else [])),
        *(([("filtro_usuario", filtro_usuario)] if filtro_usuario else [])),
        *(([("filtro_setor", filtro_setor)] if filtro_setor else [])),
    ])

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
            "is_admin": is_admin,
            "is_supervisor": is_supervisor,
            "unidade_supervisor": usuario.local.nome if is_supervisor and usuario.local else None,
            "consulta_realizada": consulta_realizada,
            "total": total,
            "pagina": pagina,
            "tamanho_pagina": tamanho_pagina,
            "total_paginas": total_paginas,
            "filtros_query": filtros_query,
            "ultima_movimentacao": ultima_movimentacao,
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


