"""Rotas relacionadas a catalogos."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import models
import schemas
from trackit.config import PUBLIC_BASE_URL
from trackit.database import get_db
from trackit.security import (
    conta_admin_ativa,
    exigir_admin,
    gerar_hash,
    gerar_impressao_pin,
    url_login_admin,
    usuario_admin_ativo,
    validar_pin_disponivel,
    validar_senha_admin,
    verificar_senha,
)
from trackit.services import gerar_qrcode_equipamento, registrar_auditoria
from trackit.templates import templates

router = APIRouter()


# Cadastros-base: cada rota valida referências ativas antes de persistir IDs que
# serão usados depois por equipamentos, pessoas e movimentações.
@router.post("/usuarios")
def criar_usuario(pacote: schemas.UsuarioCriar, request: Request, db: Session = Depends(get_db)):
    """Cria usuário e armazena credenciais como hashes separados."""
    exigir_admin(request, db)
    if pacote.admin and pacote.supervisor:
        raise HTTPException(
            status_code=400, detail="Escolha apenas um perfil: administrador ou supervisor."
        )
    if pacote.admin and not pacote.senha_admin:
        raise HTTPException(
            status_code=400, detail="Informe uma senha administrativa para a conta admin."
        )
    if pacote.senha_admin:
        validar_senha_admin(pacote.senha_admin)
    if pacote.senha_admin and pacote.senha_admin == pacote.pin:
        raise HTTPException(
            status_code=400, detail="A senha administrativa deve ser diferente do PIN pessoal."
        )
    validar_pin_disponivel(pacote.pin, db)
    if (
        not db.query(models.Local)
        .filter(models.Local.id == pacote.local_id, models.Local.ativo.is_(True))
        .first()
    ):
        raise HTTPException(status_code=400, detail="Selecione uma unidade ativa.")
    if (
        pacote.setor_id
        and not db.query(models.Setor)
        .filter(models.Setor.id == pacote.setor_id, models.Setor.ativo.is_(True))
        .first()
    ):
        raise HTTPException(status_code=400, detail="Selecione um setor ativo.")

    dados_usuario = pacote.model_dump()
    dados_usuario["pin"] = gerar_hash(pacote.pin)
    dados_usuario["pin_fingerprint"] = gerar_impressao_pin(pacote.pin)
    dados_usuario["senha_admin"] = gerar_hash(pacote.senha_admin) if pacote.senha_admin else None
    novo_usuario = models.Usuario(**dados_usuario)
    db.add(novo_usuario)
    try:
        db.flush()
        registrar_auditoria(
            db,
            request,
            "Cadastro",
            "Usuário",
            novo_usuario.id,
            f"Cadastrou {novo_usuario.nome} ({novo_usuario.username}).",
            {
                "administrador": novo_usuario.admin,
                "supervisor": novo_usuario.supervisor,
                "unidade_id": novo_usuario.local_id,
                "setor_id": novo_usuario.setor_id,
            },
        )
        db.commit()
    except IntegrityError as erro:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="O PIN ou nome de usuário já está em uso."
        ) from erro
    db.refresh(novo_usuario)
    return {
        "id": novo_usuario.id,
        "nome": novo_usuario.nome,
        "username": novo_usuario.username,
        "admin": novo_usuario.admin,
        "supervisor": novo_usuario.supervisor,
    }


@router.post("/locais")
def criar_local(pacote: schemas.LocalCriar, request: Request, db: Session = Depends(get_db)):
    """Cadastra uma unidade que pode ser usada como destino de equipamento."""
    exigir_admin(request, db)
    novo_local = models.Local(**pacote.model_dump())
    db.add(novo_local)
    try:
        db.flush()
        registrar_auditoria(
            db,
            request,
            "Cadastro",
            "Unidade",
            novo_local.id,
            f"Cadastrou a unidade {novo_local.nome}.",
        )
        db.commit()
    except IntegrityError as erro:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Não foi possível cadastrar esta unidade."
        ) from erro
    db.refresh(novo_local)
    return novo_local


@router.post("/setores")
def criar_setor(pacote: schemas.SetorCriar, request: Request, db: Session = Depends(get_db)):
    """Cadastra um setor disponível nas telas de cadastro e transferência."""
    exigir_admin(request, db)
    novo_setor = models.Setor(**pacote.model_dump())
    db.add(novo_setor)
    try:
        db.flush()
        registrar_auditoria(
            db, request, "Cadastro", "Setor", novo_setor.id, f"Cadastrou o setor {novo_setor.nome}."
        )
        db.commit()
    except IntegrityError as erro:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Não foi possível cadastrar este setor."
        ) from erro
    db.refresh(novo_setor)
    return novo_setor


# Cadastro de ativos: validar vínculos, criar identificador imutável e gerar a
# etiqueta QR que abre a tela de transferência para esse identificador.
@router.post("/equipamentos")
def criar_equipamento(
    pacote: schemas.EquipamentoCriar, request: Request, db: Session = Depends(get_db)
):
    """Cria o equipamento e sua etiqueta QR com link direto para a transferência."""
    exigir_admin(request, db)
    if (
        not db.query(models.Local)
        .filter(models.Local.id == pacote.local_atual_id, models.Local.ativo.is_(True))
        .first()
    ):
        raise HTTPException(status_code=400, detail="Selecione uma unidade ativa.")
    if (
        not db.query(models.Usuario)
        .filter(models.Usuario.id == pacote.responsavel_atual_id, models.Usuario.ativo.is_(True))
        .first()
    ):
        raise HTTPException(status_code=400, detail="Selecione um usuário ativo como responsável.")
    if (
        pacote.setor_atual_id
        and not db.query(models.Setor)
        .filter(models.Setor.id == pacote.setor_atual_id, models.Setor.ativo.is_(True))
        .first()
    ):
        raise HTTPException(status_code=400, detail="Selecione um setor ativo.")
    novo_id = str(uuid.uuid4())

    if not PUBLIC_BASE_URL:
        raise HTTPException(
            status_code=503,
            detail="Não foi possível descobrir o IP da rede local. Configure CUSTODIA_PUBLIC_BASE_URL com o endereço do computador acessível pelo celular.",
        )

    gerar_qrcode_equipamento(novo_id)

    novo_equipamento = models.Equipamento(id=novo_id, **pacote.model_dump())
    db.add(novo_equipamento)
    registrar_auditoria(
        db,
        request,
        "Cadastro",
        "Equipamento",
        novo_id,
        f"Cadastrou o equipamento {novo_equipamento.nome}.",
        {
            "patrimonio": novo_equipamento.patrimonio,
            "numero_serie": novo_equipamento.numero_serie,
            "unidade_id": novo_equipamento.local_atual_id,
            "setor_id": novo_equipamento.setor_atual_id,
            "responsavel_id": novo_equipamento.responsavel_atual_id,
        },
    )
    db.commit()
    db.refresh(novo_equipamento)

    return novo_equipamento


@router.get("/admin/cadastros")
def tela_cadastros_admin(request: Request, db: Session = Depends(get_db)):
    """Mostra formulários administrativos e dados necessários para seus menus."""
    if not request.session.get("usuario_id"):
        return RedirectResponse(url=url_login_admin(request.url.path), status_code=303)
    if not usuario_admin_ativo(request, db):
        if conta_admin_ativa(request, db):
            return RedirectResponse(url=url_login_admin(request.url.path), status_code=303)
        return RedirectResponse(url="/minha-area", status_code=303)

    return templates.TemplateResponse(
        request=request,
        name="admin_cadastros.html",
        context={
            "nome_usuario": request.session.get("usuario_nome"),
            "locais": db.query(models.Local)
            .filter(models.Local.ativo.is_(True))
            .order_by(models.Local.nome)
            .all(),
            "setores": db.query(models.Setor)
            .filter(models.Setor.ativo.is_(True))
            .order_by(models.Setor.nome)
            .all(),
            "usuarios": db.query(models.Usuario)
            .filter(models.Usuario.ativo.is_(True))
            .order_by(models.Usuario.nome)
            .all(),
        },
    )


@router.get("/admin/administracao")
def tela_administracao(request: Request, db: Session = Depends(get_db)):
    """Lista usuários, setores e unidades para edição e ativação administrativa."""
    if not request.session.get("usuario_id"):
        return RedirectResponse(url=url_login_admin(request.url.path), status_code=303)
    if not usuario_admin_ativo(request, db):
        if conta_admin_ativa(request, db):
            return RedirectResponse(url=url_login_admin(request.url.path), status_code=303)
        return RedirectResponse(url="/minha-area", status_code=303)

    return templates.TemplateResponse(
        request=request,
        name="admin_gerenciar.html",
        context={
            "nome_usuario": request.session.get("usuario_nome"),
            "usuarios": db.query(models.Usuario).order_by(models.Usuario.nome).all(),
            "locais": db.query(models.Local).order_by(models.Local.nome).all(),
            "setores": db.query(models.Setor).order_by(models.Setor.nome).all(),
        },
    )


@router.put("/admin/usuarios/{usuario_id}")
def atualizar_usuario_admin(
    usuario_id: int,
    pacote: schemas.UsuarioAdminEditar,
    request: Request,
    db: Session = Depends(get_db),
):
    """Atualiza dados do usuário e permite redefinir PIN ou senha administrativa."""
    exigir_admin(request, db)
    usuario = db.query(models.Usuario).filter(models.Usuario.id == usuario_id).first()
    if usuario is None:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")

    duplicado = (
        db.query(models.Usuario)
        .filter(
            models.Usuario.username == pacote.username,
            models.Usuario.id != usuario_id,
        )
        .first()
    )
    if duplicado:
        raise HTTPException(status_code=409, detail="Este nome de usuário já está em uso.")
    if pacote.admin and pacote.supervisor:
        raise HTTPException(
            status_code=400, detail="Escolha apenas um perfil: administrador ou supervisor."
        )
    if pacote.admin and not usuario.admin and not pacote.senha_admin:
        raise HTTPException(
            status_code=400, detail="Informe uma senha administrativa para promover este usuário."
        )
    if usuario_id == request.session.get("usuario_id") and usuario.admin and not pacote.admin:
        raise HTTPException(
            status_code=400, detail="Peça para outro administrador alterar sua permissão."
        )
    if pacote.senha_admin:
        validar_senha_admin(pacote.senha_admin)
    if pacote.senha_admin and pacote.pin and pacote.senha_admin == pacote.pin:
        raise HTTPException(
            status_code=400, detail="A senha administrativa deve ser diferente do PIN pessoal."
        )
    if (
        pacote.local_id
        and not db.query(models.Local).filter(models.Local.id == pacote.local_id).first()
    ):
        raise HTTPException(status_code=400, detail="Unidade não encontrada.")
    if (
        pacote.setor_id
        and not db.query(models.Setor).filter(models.Setor.id == pacote.setor_id).first()
    ):
        raise HTTPException(status_code=400, detail="Setor não encontrado.")

    if usuario.admin and not pacote.admin:
        outros_admins = (
            db.query(models.Usuario)
            .filter(
                models.Usuario.admin.is_(True),
                models.Usuario.ativo.is_(True),
                models.Usuario.id != usuario_id,
            )
            .count()
        )
        if usuario.ativo and outros_admins == 0:
            raise HTTPException(
                status_code=400, detail="Não é possível remover o último administrador ativo."
            )

    alteracoes = {}
    for campo, novo_valor in (
        ("nome", pacote.nome),
        ("username", pacote.username),
        ("unidade_id", pacote.local_id),
        ("setor_id", pacote.setor_id),
        ("administrador", pacote.admin),
        ("supervisor", pacote.supervisor),
    ):
        campo_modelo = (
            "local_id"
            if campo == "unidade_id"
            else "setor_id"
            if campo == "setor_id"
            else "admin"
            if campo == "administrador"
            else campo
        )
        valor_antigo = getattr(usuario, campo_modelo)
        if valor_antigo != novo_valor:
            alteracoes[campo] = {"de": valor_antigo, "para": novo_valor}
    if pacote.pin:
        alteracoes["pin"] = "Redefinido"
    if pacote.senha_admin:
        alteracoes["senha_administrativa"] = "Redefinida"

    usuario.nome = pacote.nome
    usuario.username = pacote.username
    usuario.local_id = pacote.local_id
    usuario.setor_id = pacote.setor_id
    usuario.admin = pacote.admin
    usuario.supervisor = pacote.supervisor
    if pacote.pin:
        validar_pin_disponivel(pacote.pin, db, usuario_id=usuario_id)
        if pacote.admin and verificar_senha(pacote.pin, usuario.senha_admin or ""):
            raise HTTPException(
                status_code=400, detail="A senha administrativa deve ser diferente do PIN pessoal."
            )
        usuario.pin = gerar_hash(pacote.pin)
        usuario.pin_fingerprint = gerar_impressao_pin(pacote.pin)
        usuario.pin_provisorio = True
    if pacote.admin:
        if pacote.senha_admin:
            usuario.senha_admin = gerar_hash(pacote.senha_admin)
        if not usuario.senha_admin:
            raise HTTPException(
                status_code=400, detail="Defina uma senha administrativa para este usuário."
            )
    else:
        usuario.senha_admin = None

    try:
        if alteracoes:
            registrar_auditoria(
                db,
                request,
                "Edição",
                "Usuário",
                usuario.id,
                f"Atualizou os dados de {usuario.nome}.",
                alteracoes,
            )
        db.commit()
    except IntegrityError as erro:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="O PIN ou nome de usuário já está em uso."
        ) from erro
    return {"mensagem": "Usuário atualizado."}


@router.patch("/admin/usuarios/{usuario_id}/status")
def alterar_status_usuario(
    usuario_id: int,
    pacote: schemas.AtivoAtualizar,
    request: Request,
    db: Session = Depends(get_db),
):
    """Desativa ou reativa uma conta sem apagar seus vínculos nem históricos."""
    exigir_admin(request, db)
    usuario = db.query(models.Usuario).filter(models.Usuario.id == usuario_id).first()
    if usuario is None:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")
    if usuario_id == request.session.get("usuario_id") and not pacote.ativo:
        raise HTTPException(status_code=400, detail="Você não pode desativar sua própria conta.")
    if usuario.admin and usuario.ativo and not pacote.ativo:
        outros_admins = (
            db.query(models.Usuario)
            .filter(
                models.Usuario.admin.is_(True),
                models.Usuario.ativo.is_(True),
                models.Usuario.id != usuario_id,
            )
            .count()
        )
        if outros_admins == 0:
            raise HTTPException(
                status_code=400, detail="Não é possível desativar o último administrador ativo."
            )
    situacao_anterior = usuario.ativo
    pedidos_cancelados = 0
    if not pacote.ativo:
        pedidos_recebidos = (
            db.query(models.TransferenciaPendente)
            .filter(models.TransferenciaPendente.responsavel_id == usuario_id)
            .all()
        )
        pedidos_cancelados = len(pedidos_recebidos)
        for pedido in pedidos_recebidos:
            pedido.equipamento.status_transferencia = "concluida"
            db.delete(pedido)
    usuario.ativo = pacote.ativo
    if situacao_anterior != pacote.ativo:
        registrar_auditoria(
            db,
            request,
            "Ativação" if pacote.ativo else "Inativação",
            "Usuário",
            usuario.id,
            f"{'Reativou' if pacote.ativo else 'Inativou'} o usuário {usuario.nome}.",
            {"transferencias_pendentes_canceladas": pedidos_cancelados}
            if pedidos_cancelados
            else None,
        )
    db.commit()
    return {"mensagem": "Usuário atualizado."}


def _alterar_status_cadastro(modelo, cadastro_id: int, ativo: bool, request: Request, db: Session):
    """Aplica ativação reversível a uma unidade ou setor após validar acesso admin."""
    exigir_admin(request, db)
    cadastro = db.query(modelo).filter(modelo.id == cadastro_id).first()
    if cadastro is None:
        raise HTTPException(status_code=404, detail="Cadastro não encontrado.")
    situacao_anterior = cadastro.ativo
    cadastro.ativo = ativo
    if situacao_anterior != ativo:
        entidade = "Unidade" if modelo is models.Local else "Setor"
        registrar_auditoria(
            db,
            request,
            "Ativação" if ativo else "Inativação",
            entidade,
            cadastro.id,
            f"{'Reativou' if ativo else 'Inativou'} {entidade.lower()} {cadastro.nome}.",
        )
    db.commit()
    return {"mensagem": "Cadastro atualizado."}


def _atualizar_nome_cadastro(
    modelo, cadastro_id: int, nome: str, request: Request, db: Session, tipo: str
):
    """Atualiza o nome de uma unidade ou setor após validar acesso admin."""
    exigir_admin(request, db)
    cadastro = db.query(modelo).filter(modelo.id == cadastro_id).first()
    if cadastro is None:
        raise HTTPException(status_code=404, detail=f"{tipo} não encontrado.")
    nome_anterior = cadastro.nome
    cadastro.nome = nome
    if nome_anterior != nome:
        entidade = "Unidade" if modelo is models.Local else "Setor"
        registrar_auditoria(
            db,
            request,
            "Edição",
            entidade,
            cadastro.id,
            f"Alterou o nome de {entidade.lower()}.",
            {"nome": {"de": nome_anterior, "para": nome}},
        )
    db.commit()
    return {"mensagem": f"{tipo} atualizado."}


@router.put("/admin/setores/{setor_id}")
def atualizar_setor_admin(
    setor_id: int,
    pacote: schemas.NomeCadastroEditar,
    request: Request,
    db: Session = Depends(get_db),
):
    """Altera o nome de um setor existente."""
    return _atualizar_nome_cadastro(models.Setor, setor_id, pacote.nome, request, db, "Setor")


@router.patch("/admin/setores/{setor_id}/status")
def alterar_status_setor(
    setor_id: int, pacote: schemas.AtivoAtualizar, request: Request, db: Session = Depends(get_db)
):
    """Desativa ou reativa um setor sem remover suas referências históricas."""
    return _alterar_status_cadastro(models.Setor, setor_id, pacote.ativo, request, db)


@router.put("/admin/unidades/{unidade_id}")
def atualizar_unidade_admin(
    unidade_id: int,
    pacote: schemas.NomeCadastroEditar,
    request: Request,
    db: Session = Depends(get_db),
):
    """Altera o nome de uma unidade existente."""
    return _atualizar_nome_cadastro(models.Local, unidade_id, pacote.nome, request, db, "Unidade")


@router.patch("/admin/unidades/{unidade_id}/status")
def alterar_status_unidade(
    unidade_id: int, pacote: schemas.AtivoAtualizar, request: Request, db: Session = Depends(get_db)
):
    """Desativa ou reativa uma unidade sem remover suas referências históricas."""
    return _alterar_status_cadastro(models.Local, unidade_id, pacote.ativo, request, db)
