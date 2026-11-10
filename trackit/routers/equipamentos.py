"""Rotas relacionadas a equipamentos."""

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

import models
import schemas
from trackit.database import get_db
from trackit.security import exigir_admin, url_login_admin, usuario_admin_ativo
from trackit.services import (
    filtro_visao_supervisor,
    registrar_auditoria,
    remover_qrcode_equipamento,
)
from trackit.templates import templates

router = APIRouter()


def _pode_consultar(usuario: models.Usuario, equipamento: models.Equipamento, db: Session) -> bool:
    """Libera a leitura do que o usuário já vê na Minha área ou no painel da unidade."""
    if not equipamento.ativo:
        return False
    if equipamento.responsavel_atual_id == usuario.id:
        return True
    return bool(
        usuario.supervisor
        and db.query(models.Equipamento.id)
        .filter(
            models.Equipamento.id == equipamento.id,
            filtro_visao_supervisor(usuario),
        )
        .first()
    )


def _motivo_bloqueio_exclusao(equipamento: models.Equipamento, db: Session) -> str | None:
    """Explica o que impede a exclusão ou devolve None quando ela é permitida."""
    if equipamento.ativo:
        return "Inative o equipamento antes de excluir."
    if (
        db.query(models.HistoricoMovimentacao.id)
        .filter(models.HistoricoMovimentacao.equipamento_id == equipamento.id)
        .first()
    ):
        return "Equipamentos com movimentações não podem ser excluídos."
    if (
        db.query(models.TransferenciaPendente.id)
        .filter(models.TransferenciaPendente.equipamento_id == equipamento.id)
        .first()
    ):
        return "Resolva a transferência pendente antes de excluir este equipamento."
    return None


@router.get("/equipamento/{equipamento_id}")
def tela_detalhes(request: Request, equipamento_id: str, db: Session = Depends(get_db)):
    """Renderiza detalhes e histórico; só a sessão administrativa recebe a edição."""
    usuario = (
        db.query(models.Usuario)
        .filter(
            models.Usuario.id == request.session.get("usuario_id"),
            models.Usuario.ativo.is_(True),
        )
        .first()
    )
    if usuario is None:
        return RedirectResponse(url=f"/login?proxima={request.url.path}", status_code=303)
    equipamento = (
        db.query(models.Equipamento).filter(models.Equipamento.id == equipamento_id).first()
    )
    if equipamento is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado.")

    pode_editar = usuario_admin_ativo(request, db)
    if not pode_editar and not _pode_consultar(usuario, equipamento, db):
        if usuario.admin:
            return RedirectResponse(url=url_login_admin(request.url.path), status_code=303)
        raise HTTPException(status_code=403, detail="Você não tem acesso a este equipamento.")

    locais_por_id = {local.id: local.nome for local in db.query(models.Local).all()}
    setores_por_id = {setor.id: setor.nome for setor in db.query(models.Setor).all()}
    usuarios_por_id = {usuario.id: usuario.nome for usuario in db.query(models.Usuario).all()}
    origem_inicial = None
    registro_criacao = (
        db.query(models.RegistroAuditoria)
        .filter(
            models.RegistroAuditoria.entidade == "Equipamento",
            models.RegistroAuditoria.entidade_id == equipamento.id,
            models.RegistroAuditoria.acao == "Cadastro",
        )
        .order_by(models.RegistroAuditoria.id.asc())
        .first()
    )
    if registro_criacao:
        try:
            campos = json.loads(registro_criacao.detalhes).get("alteracoes", {})
            origem_inicial = (
                campos.get("unidade_id"),
                campos.get("setor_id"),
                campos.get("responsavel_id"),
            )
        except (TypeError, json.JSONDecodeError):
            pass

    movimentacoes = (
        db.query(models.HistoricoMovimentacao)
        .filter(models.HistoricoMovimentacao.equipamento_id == equipamento.id)
        .order_by(models.HistoricoMovimentacao.id.asc())
        .all()
    )
    historico_detalhado = []
    ultima_origem = origem_inicial
    for movimento in movimentacoes:
        if movimento.local_origem_id is not None:
            ids_origem = (
                movimento.local_origem_id,
                movimento.setor_origem_id,
                movimento.responsavel_anterior_id,
            )
        else:
            ids_origem = ultima_origem
        if ids_origem:
            local_origem, setor_origem, responsavel_origem = ids_origem
            origem = " · ".join(
                filter(
                    None,
                    (
                        locais_por_id.get(local_origem, "Unidade anterior"),
                        setores_por_id.get(setor_origem),
                        usuarios_por_id.get(responsavel_origem, "Sem responsável")
                        if responsavel_origem
                        else "Sem responsável",
                    ),
                )
            )
        else:
            origem = "Origem não registrada"

        recebedor = (
            movimento.recebedor.nome
            if movimento.recebedor
            else movimento.recebedor_externo or "Sem responsável"
        )
        destino = " · ".join(
            filter(
                None,
                (
                    movimento.local.nome if movimento.local else "Unidade não informada",
                    movimento.setor.nome if movimento.setor else None,
                    recebedor,
                ),
            )
        )
        historico_detalhado.append(
            {
                "data_hora": movimento.data_hora,
                "origem": origem,
                "destino": destino,
                "entregador": movimento.entregador.nome
                if movimento.entregador
                else "Conta indisponível",
                "observacao": movimento.observacao,
            }
        )
        ultima_origem = (movimento.local_id, movimento.setor_id, movimento.responsavel_id)
    historico_detalhado.reverse()
    motivo_bloqueio = _motivo_bloqueio_exclusao(equipamento, db) if pode_editar else None

    return templates.TemplateResponse(
        request=request,
        name="detalhes.html",
        context={
            "equipamento": equipamento,
            "historico": historico_detalhado,
            "pode_editar": pode_editar,
            "pode_excluir": pode_editar and motivo_bloqueio is None,
            "motivo_bloqueio": None if equipamento.ativo else motivo_bloqueio,
            "is_admin": pode_editar,
            "is_supervisor": usuario.supervisor,
            "conta_admin": usuario.admin,
        },
    )


@router.delete("/equipamento/{equipamento_id}")
def deletar_equipamento(request: Request, equipamento_id: str, db: Session = Depends(get_db)):
    """Inativa o equipamento sem apagar seu cadastro ou histórico."""
    exigir_admin(request, db)
    equipamento_banco = (
        db.query(models.Equipamento).filter(models.Equipamento.id == equipamento_id).first()
    )

    if equipamento_banco is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado!")

    if (
        db.query(models.TransferenciaPendente)
        .filter(models.TransferenciaPendente.equipamento_id == equipamento_id)
        .first()
    ):
        raise HTTPException(
            status_code=409,
            detail="Resolva a transferência pendente antes de inativar este equipamento.",
        )

    if equipamento_banco.ativo:
        equipamento_banco.ativo = False
        registrar_auditoria(
            db,
            request,
            "Inativação",
            "Equipamento",
            equipamento_banco.id,
            f"Inativou o equipamento {equipamento_banco.nome}.",
        )
    db.commit()

    return {"mensagem": "Equipamento inativado."}


@router.post("/equipamento/{equipamento_id}/excluir")
def excluir_equipamento(request: Request, equipamento_id: str, db: Session = Depends(get_db)):
    """Apaga de vez um cadastro inativo que nunca foi movimentado."""
    exigir_admin(request, db)
    equipamento = (
        db.query(models.Equipamento).filter(models.Equipamento.id == equipamento_id).first()
    )
    if equipamento is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado.")
    motivo_bloqueio = _motivo_bloqueio_exclusao(equipamento, db)
    if motivo_bloqueio:
        raise HTTPException(status_code=409, detail=motivo_bloqueio)

    registrar_auditoria(
        db,
        request,
        "Exclusão",
        "Equipamento",
        equipamento.id,
        f"Excluiu o equipamento {equipamento.nome}.",
        {"patrimonio": equipamento.patrimonio, "numero_serie": equipamento.numero_serie},
    )
    db.delete(equipamento)
    db.commit()
    remover_qrcode_equipamento(equipamento_id)
    return {"mensagem": "Equipamento excluído."}


@router.patch("/equipamento/{equipamento_id}/status")
def alterar_status_equipamento(
    request: Request,
    equipamento_id: str,
    pacote: schemas.AtivoAtualizar,
    db: Session = Depends(get_db),
):
    """Ativa ou inativa um equipamento preservando todos os registros."""
    exigir_admin(request, db)
    equipamento = (
        db.query(models.Equipamento).filter(models.Equipamento.id == equipamento_id).first()
    )
    if equipamento is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado.")
    if (
        not pacote.ativo
        and db.query(models.TransferenciaPendente)
        .filter(models.TransferenciaPendente.equipamento_id == equipamento_id)
        .first()
    ):
        raise HTTPException(
            status_code=409,
            detail="Resolva a transferência pendente antes de inativar este equipamento.",
        )

    situacao_anterior = equipamento.ativo
    equipamento.ativo = pacote.ativo
    if situacao_anterior != pacote.ativo:
        registrar_auditoria(
            db,
            request,
            "Ativação" if pacote.ativo else "Inativação",
            "Equipamento",
            equipamento.id,
            f"{'Reativou' if pacote.ativo else 'Inativou'} o equipamento {equipamento.nome}.",
        )
    db.commit()
    return {"mensagem": "Equipamento reativado." if pacote.ativo else "Equipamento inativado."}


@router.put("/equipamento/{equipamento_id}")
def atualizar_equipamento(
    request: Request,
    equipamento_id: str,
    pacote: schemas.EquipamentoEditar,
    db: Session = Depends(get_db),
):
    """Atualiza apenas os dados cadastrais, sem alterar local ou responsável."""
    exigir_admin(request, db)
    equipamento_banco = (
        db.query(models.Equipamento).filter(models.Equipamento.id == equipamento_id).first()
    )

    if equipamento_banco is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado!")

    alteracoes = {}
    for campo, novo_valor in (
        ("nome", pacote.nome),
        ("patrimonio", pacote.patrimonio),
        ("numero_serie", pacote.numero_serie),
        ("observacao", pacote.observacao),
    ):
        valor_antigo = getattr(equipamento_banco, campo)
        if valor_antigo != novo_valor:
            alteracoes[campo] = {"de": valor_antigo, "para": novo_valor}

    equipamento_banco.nome = pacote.nome
    equipamento_banco.patrimonio = pacote.patrimonio
    equipamento_banco.numero_serie = pacote.numero_serie
    equipamento_banco.observacao = pacote.observacao

    if alteracoes:
        registrar_auditoria(
            db,
            request,
            "Edição",
            "Equipamento",
            equipamento_banco.id,
            f"Atualizou os dados de {equipamento_banco.nome}.",
            alteracoes,
        )
    db.commit()

    return {"mensagem": "Equipamento atualizado"}
