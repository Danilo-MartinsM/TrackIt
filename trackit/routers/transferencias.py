"""Rotas relacionadas a transferencias."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

import models
import schemas
from trackit.database import get_db
from trackit.security import usuario_ativo
from trackit.services import registrar_auditoria

router = APIRouter()


# Movimentações: transferência interna cria um pedido aguardando confirmação;
# entrega externa grava histórico e altera a custódia na mesma requisição.
@router.post("/movimentacoes")
def registrar_movimentacao(
    pacote: schemas.MovimentacaoCriar, request: Request, db: Session = Depends(get_db)
):
    """Abre pedido interno pendente ou conclui imediatamente uma entrega externa."""
    if pacote.responsavel_id is None and (
        pacote.recebedor_externo is None or pacote.recebedor_externo.strip() == ""
    ):
        raise HTTPException(
            status_code=400,
            detail="É obrigatório informar o Responsável Interno OU o Recebedor Externo.",
        )

    agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    usuario_logado = request.session.get("usuario_id")
    if not usuario_logado or not usuario_ativo(request, db):
        raise HTTPException(status_code=401, detail="Faça login para transferir um equipamento.")
    if (
        pacote.responsavel_id is not None
        and pacote.recebedor_externo
        and pacote.recebedor_externo.strip()
    ):
        raise HTTPException(
            status_code=400, detail="Escolha um destinatário interno ou externo, não os dois."
        )

    if (
        not db.query(models.Local)
        .filter(models.Local.id == pacote.local_id, models.Local.ativo.is_(True))
        .first()
    ):
        raise HTTPException(status_code=400, detail="Selecione uma unidade ativa para o destino.")
    if (
        pacote.setor_id
        and not db.query(models.Setor)
        .filter(models.Setor.id == pacote.setor_id, models.Setor.ativo.is_(True))
        .first()
    ):
        raise HTTPException(status_code=400, detail="Selecione um setor ativo.")
    if (
        pacote.responsavel_id
        and not db.query(models.Usuario)
        .filter(models.Usuario.id == pacote.responsavel_id, models.Usuario.ativo.is_(True))
        .first()
    ):
        raise HTTPException(status_code=400, detail="Selecione um responsável ativo.")

    equipamento_banco = (
        db.query(models.Equipamento).filter(models.Equipamento.id == pacote.equipamento_id).first()
    )

    if equipamento_banco is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado!")
    if not equipamento_banco.ativo:
        raise HTTPException(status_code=400, detail="Este equipamento está inativo.")

    if equipamento_banco.status_transferencia == "pendente":
        raise HTTPException(
            status_code=400, detail="Este equipamento já tem uma transferência aguardando aceite."
        )
    if pacote.responsavel_id == usuario_logado:
        raise HTTPException(
            status_code=400, detail="Você já é o responsável atual deste equipamento."
        )

    if pacote.responsavel_id is not None:
        # Guardar somente o pedido nesta etapa impede que o inventário mostre o
        # destinatário como responsável antes de ele aceitar a entrega.
        pedido = models.TransferenciaPendente(
            equipamento_id=pacote.equipamento_id,
            entregador_id=usuario_logado,
            responsavel_id=pacote.responsavel_id,
            local_id=pacote.local_id,
            setor_id=pacote.setor_id,
            observacao=pacote.observacao,
            data_hora=agora,
        )
        db.add(pedido)
        equipamento_banco.status_transferencia = "pendente"
        destinatario = (
            db.query(models.Usuario).filter(models.Usuario.id == pacote.responsavel_id).first()
        )
        registrar_auditoria(
            db,
            request,
            "Transferência solicitada",
            "Equipamento",
            equipamento_banco.id,
            f"Solicitou transferir {equipamento_banco.nome} para {destinatario.nome if destinatario else 'usuário'}; aguarda aceite.",
            {
                "unidade_origem_id": equipamento_banco.local_atual_id,
                "setor_origem_id": equipamento_banco.setor_atual_id,
                "responsavel_origem_id": equipamento_banco.responsavel_atual_id,
                "unidade_destino_id": pacote.local_id,
                "setor_destino_id": pacote.setor_id,
                "responsavel_destino_id": pacote.responsavel_id,
            },
        )
    else:
        # Como o recebedor externo não tem conta para confirmar, registrar a
        # saída e atualizar a custódia imediatamente, preservando-a no histórico.
        novo_historico = models.HistoricoMovimentacao(
            **pacote.model_dump(),
            data_hora=agora,
            entregador_id=usuario_logado,
            responsavel_anterior_id=equipamento_banco.responsavel_atual_id,
            local_origem_id=equipamento_banco.local_atual_id,
            setor_origem_id=equipamento_banco.setor_atual_id,
        )
        db.add(novo_historico)
        registrar_auditoria(
            db,
            request,
            "Transferência concluída",
            "Equipamento",
            equipamento_banco.id,
            f"Registrou a entrega de {equipamento_banco.nome} ao recebedor externo {pacote.recebedor_externo.strip()}.",
            {
                "unidade_origem_id": equipamento_banco.local_atual_id,
                "setor_origem_id": equipamento_banco.setor_atual_id,
                "responsavel_origem_id": equipamento_banco.responsavel_atual_id,
                "unidade_destino_id": pacote.local_id,
                "setor_destino_id": pacote.setor_id,
                "recebedor_externo": pacote.recebedor_externo.strip(),
            },
        )
        equipamento_banco.local_atual_id = pacote.local_id
        equipamento_banco.setor_atual_id = pacote.setor_id
        equipamento_banco.responsavel_atual_id = None
        equipamento_banco.recebedor_externo = pacote.recebedor_externo

    db.commit()

    return {
        "mensagem": "Transferência enviada para aceite."
        if pacote.responsavel_id
        else "Movimentação registrada com sucesso!",
        "data": agora,
    }


# Resposta ao pedido pendente: ambas as rotas conferem sessão ativa e destinatário;
# aceitar atualiza custódia e cria histórico, enquanto recusar mantém a custódia.
@router.post("/transferencias/{transferencia_id}/aceitar")
def aceitar_transferencia(transferencia_id: int, request: Request, db: Session = Depends(get_db)):
    """Confirma pedido apenas para o destinatário e então atualiza custódia e histórico."""
    usuario_id = request.session.get("usuario_id")
    if not usuario_id or not usuario_ativo(request, db):
        raise HTTPException(status_code=401, detail="Faça login para aceitar a transferência.")
    pedido = (
        db.query(models.TransferenciaPendente)
        .filter(models.TransferenciaPendente.id == transferencia_id)
        .first()
    )
    if pedido is None:
        raise HTTPException(status_code=404, detail="Transferência não encontrada.")
    if pedido.responsavel_id != usuario_id:
        raise HTTPException(
            status_code=403, detail="Somente o destinatário pode aceitar esta transferência."
        )

    equipamento = pedido.equipamento
    origem = {
        "local_origem_id": equipamento.local_atual_id,
        "setor_origem_id": equipamento.setor_atual_id,
        "responsavel_anterior_id": equipamento.responsavel_atual_id,
    }
    equipamento.local_atual_id = pedido.local_id
    equipamento.setor_atual_id = pedido.setor_id
    equipamento.responsavel_atual_id = pedido.responsavel_id
    equipamento.recebedor_externo = None
    equipamento.status_transferencia = "concluida"
    db.add(
        models.HistoricoMovimentacao(
            equipamento_id=pedido.equipamento_id,
            entregador_id=pedido.entregador_id,
            **origem,
            responsavel_id=pedido.responsavel_id,
            local_id=pedido.local_id,
            setor_id=pedido.setor_id,
            observacao=pedido.observacao,
            data_hora=datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        )
    )
    registrar_auditoria(
        db,
        request,
        "Transferência aceita",
        "Equipamento",
        equipamento.id,
        f"{equipamento.nome}: transferência aceita por {pedido.recebedor.nome}.",
        {
            "unidade_origem_id": origem["local_origem_id"],
            "setor_origem_id": origem["setor_origem_id"],
            "responsavel_origem_id": origem["responsavel_anterior_id"],
            "unidade_destino_id": pedido.local_id,
            "setor_destino_id": pedido.setor_id,
            "responsavel_destino_id": pedido.responsavel_id,
        },
    )
    db.delete(pedido)
    db.commit()
    return {"mensagem": "Transferência aceita."}


@router.post("/transferencias/{transferencia_id}/recusar")
def recusar_transferencia(transferencia_id: int, request: Request, db: Session = Depends(get_db)):
    """Cancela pedido apenas para o destinatário, preservando a custódia atual."""
    usuario_id = request.session.get("usuario_id")
    if not usuario_id or not usuario_ativo(request, db):
        raise HTTPException(status_code=401, detail="Faça login para recusar a transferência.")
    pedido = (
        db.query(models.TransferenciaPendente)
        .filter(models.TransferenciaPendente.id == transferencia_id)
        .first()
    )
    if pedido is None:
        raise HTTPException(status_code=404, detail="Transferência não encontrada.")
    if pedido.responsavel_id != usuario_id:
        raise HTTPException(
            status_code=403, detail="Somente o destinatário pode recusar esta transferência."
        )
    registrar_auditoria(
        db,
        request,
        "Transferência recusada",
        "Equipamento",
        pedido.equipamento_id,
        f"{pedido.equipamento.nome}: transferência recusada por {pedido.recebedor.nome}.",
        {"entregador_id": pedido.entregador_id, "destinatario_id": pedido.responsavel_id},
    )
    pedido.equipamento.status_transferencia = "concluida"
    db.delete(pedido)
    db.commit()
    return {"mensagem": "Transferência recusada."}
