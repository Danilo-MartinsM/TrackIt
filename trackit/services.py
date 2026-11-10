"""Serviços de domínio compartilhados entre as rotas."""

import json
from datetime import datetime
from pathlib import Path

import qrcode
from fastapi import HTTPException, Request
from sqlalchemy import or_
from sqlalchemy.orm import Query, Session, selectinload

import models
from trackit.config import PUBLIC_BASE_URL


def filtro_visao_supervisor(usuario: models.Usuario):
    """Define os equipamentos que um supervisor acompanha: unidade e custódia própria."""
    return or_(
        models.Equipamento.responsavel_atual_id == usuario.id,
        models.Equipamento.local_atual_id == usuario.local_id,
        models.Equipamento.transferencia_pendente.has(
            or_(
                models.TransferenciaPendente.responsavel_id == usuario.id,
                models.TransferenciaPendente.local_id == usuario.local_id,
            )
        ),
    )


def carregar_relacoes_equipamento(consulta: Query) -> Query:
    """Traz em lote o que as listagens exibem, evitando uma consulta por equipamento."""
    pedido = selectinload(models.Equipamento.transferencia_pendente)
    return consulta.options(
        selectinload(models.Equipamento.local),
        selectinload(models.Equipamento.responsavel),
        selectinload(models.Equipamento.setor),
        pedido.selectinload(models.TransferenciaPendente.entregador),
        pedido.selectinload(models.TransferenciaPendente.recebedor),
    )


def gerar_qrcode_equipamento(equipamento_id: str) -> None:
    """Salva a etiqueta PNG que leva à página de transferência deste equipamento.

    A URL vem da configuração pública, nunca do cabeçalho Host enviado pelo
    navegador, para evitar gerar etiquetas com endereço controlado pela requisição.
    """
    if not PUBLIC_BASE_URL:
        return
    etiqueta = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=6,
        border=2,
    )
    etiqueta.add_data(f"{PUBLIC_BASE_URL}/bipar/{equipamento_id}")
    etiqueta.make(fit=True)
    etiqueta.make_image(fill_color="black", back_color="white").save(
        f"qrcodes/{equipamento_id}.png"
    )


def remover_qrcode_equipamento(equipamento_id: str) -> None:
    """Apaga a etiqueta PNG; uma falha no disco não desfaz a exclusão já confirmada."""
    try:
        Path("qrcodes", f"{equipamento_id}.png").unlink(missing_ok=True)
    except OSError:
        pass


def registrar_auditoria(
    db: Session,
    request: Request,
    acao: str,
    entidade: str,
    entidade_id: str | int,
    resumo: str,
    alteracoes: dict | None = None,
) -> None:
    """Anexa uma trilha à transação corrente sem guardar credenciais.

    A função não confirma o commit: evento e alteração auditada devem ser
    persistidos juntos, ou ambos descartados se a rota falhar.
    """
    dados = {"resumo": resumo}
    if alteracoes:
        dados["alteracoes"] = alteracoes
    db.add(
        models.RegistroAuditoria(
            usuario_id=request.session.get("usuario_id"),
            acao=acao,
            entidade=entidade,
            entidade_id=str(entidade_id),
            detalhes=json.dumps(dados, ensure_ascii=False),
            data_hora=datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        )
    )


def consultar_equipamentos(
    db: Session,
    busca: str | None,
    filtro_local: str | list[str] | None,
    filtro_usuario: str | list[str] | None,
    filtro_setor: str | list[str] | None,
    status_equipamento: str,
):
    """Monta consulta comum ao painel e aos relatórios CSV/Excel.

    Valida o estado e os IDs antes de usá-los; o termo geral pesquisa também
    relacionamentos e transferências pendentes, não só o nome do ativo.
    """
    if status_equipamento not in {"ativos", "inativos", "todos"}:
        raise HTTPException(status_code=400, detail="Filtro de status inválido.")

    consulta = db.query(models.Equipamento)
    if status_equipamento == "ativos":
        consulta = consulta.filter(models.Equipamento.ativo.is_(True))
    elif status_equipamento == "inativos":
        consulta = consulta.filter(models.Equipamento.ativo.is_(False))
    if busca:
        consulta = consulta.filter(
            or_(
                models.Equipamento.nome.contains(busca),
                models.Equipamento.patrimonio.contains(busca),
                models.Equipamento.numero_serie.contains(busca),
                models.Equipamento.local.has(models.Local.nome.contains(busca)),
                models.Equipamento.setor.has(models.Setor.nome.contains(busca)),
                models.Equipamento.responsavel.has(models.Usuario.nome.contains(busca)),
                models.Equipamento.recebedor_externo.contains(busca),
                models.Equipamento.transferencia_pendente.has(
                    or_(
                        models.TransferenciaPendente.entregador.has(
                            models.Usuario.nome.contains(busca)
                        ),
                        models.TransferenciaPendente.recebedor.has(
                            models.Usuario.nome.contains(busca)
                        ),
                    )
                ),
            )
        )
    for valor, campo, mensagem in (
        (filtro_local, models.Equipamento.local_atual_id, "Filtro de unidade inválido."),
        (filtro_usuario, models.Equipamento.responsavel_atual_id, "Filtro de usuário inválido."),
        (filtro_setor, models.Equipamento.setor_atual_id, "Filtro de setor inválido."),
    ):
        valores = normalizar_ids_filtro(valor)
        if valores:
            if any(not item.isdecimal() for item in valores):
                raise HTTPException(status_code=400, detail=mensagem)
            consulta = consulta.filter(campo.in_([int(item) for item in valores]))
    return consulta


def normalizar_ids_filtro(valor: str | list[str] | None) -> list[str]:
    """Aceita filtros únicos antigos e seleções múltiplas vindas do formulário."""
    if valor is None:
        return []
    valores = [valor] if isinstance(valor, str) else valor
    return list(dict.fromkeys(item.strip() for item in valores if item and item.strip()))
