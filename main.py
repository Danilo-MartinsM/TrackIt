"""Rotas, autenticação e serviços HTTP do TrackIT."""

from fastapi import FastAPI, Depends, HTTPException, Request, Form, UploadFile, File, Query
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_, inspect, text
from sqlalchemy.orm import Session
from datetime import datetime
import csv
import hmac
import io
import json
import os
import sqlite3
import shutil
import tempfile
import secrets
from contextlib import closing
import uuid
import qrcode
from pathlib import Path
from urllib.parse import urlencode
from sqlalchemy.exc import IntegrityError
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from fastapi.responses import RedirectResponse, JSONResponse, Response, FileResponse

import models
import schemas
from database import engine, SessionLocal

# Inicialização da aplicação: carregar templates, preparar o esquema compatível
# do banco, configurar segredos/sessões e publicar arquivos estáticos.
templates = Jinja2Templates(directory="templates")

def preparar_banco() -> None:
    """Cria tabelas ausentes e completa colunas de versões anteriores.

    A introspecção torna as alterações idempotentes: iniciar o servidor de novo
    não tenta adicionar uma coluna que já existe. Cada grupo de migrações e o
    índice de PIN único são aplicados numa única transação.
    """
    # create_all não altera tabelas já existentes; as colunas novas ficam no
    # mapa explícito de migrações abaixo para preservar dados legados.
    models.Base.metadata.create_all(bind=engine)
    colunas = {
        tabela: {coluna["name"] for coluna in inspect(engine).get_columns(tabela)}
        for tabela in ("equipamentos", "usuarios", "locais", "setores", "historico")
    }
    # Cada valor é SQL fixo do projeto (nomes de tabela/coluna não vêm da entrada
    # do usuário). A lista também serve como inventário do formato evolutivo.
    migracoes = {
        "equipamentos": {
            "status_transferencia": "ALTER TABLE equipamentos ADD COLUMN status_transferencia VARCHAR NOT NULL DEFAULT 'concluida'",
        },
        "usuarios": {
            # Uma instalação antiga pode não ter esta coluna; deixá-la nula
            # obriga a configurar uma senha administrativa realmente exclusiva.
            "senha_admin": "ALTER TABLE usuarios ADD COLUMN senha_admin VARCHAR",
            "pin_fingerprint": "ALTER TABLE usuarios ADD COLUMN pin_fingerprint VARCHAR",
            "ativo": "ALTER TABLE usuarios ADD COLUMN ativo BOOLEAN NOT NULL DEFAULT 1",
        },
        "locais": {"ativo": "ALTER TABLE locais ADD COLUMN ativo BOOLEAN NOT NULL DEFAULT 1"},
        "setores": {"ativo": "ALTER TABLE setores ADD COLUMN ativo BOOLEAN NOT NULL DEFAULT 1"},
        "historico": {
            "responsavel_anterior_id": "ALTER TABLE historico ADD COLUMN responsavel_anterior_id INTEGER",
            "local_origem_id": "ALTER TABLE historico ADD COLUMN local_origem_id INTEGER",
            "setor_origem_id": "ALTER TABLE historico ADD COLUMN setor_origem_id INTEGER",
        },
    }
    with engine.begin() as conexao:
        for tabela, colunas_novas in migracoes.items():
            for coluna, sql in colunas_novas.items():
                if coluna not in colunas[tabela]:
                    conexao.execute(text(sql))
        # Versões antigas chegaram a copiar exatamente o hash do PIN para a
        # coluna administrativa; limpar apenas hashes idênticos corrige esse
        # legado sem apagar senhas administrativas exclusivas.
        conexao.execute(text(
            "UPDATE usuarios SET senha_admin = NULL "
            "WHERE admin = 1 AND senha_admin = pin"
        ))
        conexao.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_usuarios_pin_fingerprint "
            "ON usuarios (pin_fingerprint)"
        ))


# A aplicação precisa do esquema atual antes de registrar as rotas e abrir sessões.
preparar_banco()

app = FastAPI()

# Os templates usam estes caminhos públicos para folhas de estilo, scripts e QR.
app.mount("/qrcodes", StaticFiles(directory="qrcodes"), name="qrcodes")
app.mount("/static", StaticFiles(directory="static"), name="static")

@app.get("/")
def raiz():
    return RedirectResponse(url="/login", status_code=303)
# Em produção a chave vem do ambiente; no desenvolvimento, um arquivo local
# ignorado pelo Git mantém as sessões válidas entre reinicializações.
APP_SECRET_KEY = os.environ.get("CUSTODIA_SECRET_KEY")
AMBIENTE_PRODUCAO = os.environ.get("CUSTODIA_ENV", "development").lower() == "production"
if APP_SECRET_KEY and len(APP_SECRET_KEY) < 32:
    raise RuntimeError("CUSTODIA_SECRET_KEY precisa ter pelo menos 32 caracteres aleatórios.")
if not APP_SECRET_KEY and AMBIENTE_PRODUCAO:
    raise RuntimeError("Configure CUSTODIA_SECRET_KEY com pelo menos 32 caracteres aleatórios em produção.")
if not APP_SECRET_KEY:
    # Criar a chave com modo exclusivo evita sobrescrever uma chave existente;
    # assim, reiniciar o servidor não invalida os cookies de sessão de teste.
    arquivo_chave_local = Path(__file__).with_name(".custodia_dev_secret")
    try:
        with arquivo_chave_local.open("x", encoding="utf-8") as arquivo:
            arquivo.write(secrets.token_urlsafe(48))
    except FileExistsError:
        pass
    APP_SECRET_KEY = arquivo_chave_local.read_text(encoding="utf-8").strip()
    if len(APP_SECRET_KEY) < 32:
        raise RuntimeError("O arquivo .custodia_dev_secret está inválido; remova-o para gerar uma nova chave local.")

PUBLIC_BASE_URL = os.environ.get("CUSTODIA_PUBLIC_BASE_URL", "").rstrip("/")
if not PUBLIC_BASE_URL and not AMBIENTE_PRODUCAO:
    # Valor legado de desenvolvimento para que etiquetas já impressas continuem
    # apontando para esta instalação; produção exige URL pública HTTPS configurada.
    PUBLIC_BASE_URL = "https://custodia-de-equipamentos.onrender.com"
if AMBIENTE_PRODUCAO and not PUBLIC_BASE_URL.startswith("https://"):
    raise RuntimeError("Configure CUSTODIA_PUBLIC_BASE_URL com uma URL HTTPS acessível aos celulares em produção.")
app.add_middleware(
    SessionMiddleware,
    secret_key=APP_SECRET_KEY,
    max_age=10 * 60 * 60,
    same_site="lax",
    https_only=AMBIENTE_PRODUCAO,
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
    etiqueta.make_image(fill_color="black", back_color="white").save(f"qrcodes/{equipamento_id}.png")

# Regenerar os QR existentes permite trocar o endereço público sem recriar os
# equipamentos. Etiquetas físicas impressas com a URL anterior ainda precisam
# ser reimpressas pelo administrador.
db_etiquetas = SessionLocal()
try:
    ids_equipamentos = [linha[0] for linha in db_etiquetas.query(models.Equipamento.id).all()]
finally:
    db_etiquetas.close()
for id_equipamento in ids_equipamentos:
    gerar_qrcode_equipamento(id_equipamento)

# Todas as rotas que mudam dados exigem origem igual ao Host. GET continua livre
# desse cabeçalho porque deve apenas consultar/renderizar páginas.
@app.middleware("http")
async def proteger_csrf(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origem = request.headers.get("origin")
        referer = request.headers.get("referer")
        fonte = origem or referer
        from urllib.parse import urlsplit
        if (not fonte
                or urlsplit(fonte).netloc.casefold() != (request.headers.get("host") or "").casefold()):
            return JSONResponse(status_code=403, content={"detail": "Origem da solicitação não permitida."})
    return await call_next(request)

import bcrypt

def gerar_hash(senha_plana: str) -> str:
    """Gera hash bcrypt com salt aleatório; nunca persista a senha original."""
    senha_bytes = senha_plana.encode('utf-8')
    salt = bcrypt.gensalt()
    hash_bytes = bcrypt.hashpw(senha_bytes, salt)
    return hash_bytes.decode('utf-8')

def verificar_senha(senha_plana: str, senha_criptografada: str) -> bool:
    """Compara credencial digitada com hash salvo usando a verificação bcrypt."""
    senha_bytes = senha_plana.encode('utf-8')
    hash_bytes = senha_criptografada.encode('utf-8')
    return bcrypt.checkpw(senha_bytes, hash_bytes)


def gerar_impressao_pin(pin: str) -> str:
    """Produz HMAC estável para detectar PIN repetido sem indexar PIN em claro."""
    return hmac.new(APP_SECRET_KEY.encode("utf-8"), pin.encode("utf-8"), "sha256").hexdigest()


def validar_pin_disponivel(pin: str, db: Session, usuario_id: int | None = None) -> None:
    """Rejeita PIN duplicado, incluindo contas legadas sem impressão HMAC.

    Ao editar, usuario_id exclui o próprio registro da busca; a verificação por
    bcrypt cobre dados antigos e a impressão acelera cadastros já migrados.
    """
    candidatos = db.query(models.Usuario).filter(models.Usuario.id != usuario_id).all()
    impressao = gerar_impressao_pin(pin)
    for usuario in candidatos:
        if usuario.pin_fingerprint == impressao:
            raise HTTPException(status_code=409, detail="Este PIN já está em uso. Escolha outro PIN.")
        if verificar_senha(pin, usuario.pin):
            raise HTTPException(status_code=409, detail="Este PIN já está em uso. Escolha outro PIN.")

def get_db():
    """Entrega uma sessão por requisição e garante seu fechamento no final."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def conta_admin_ativa(request: Request, db: Session) -> bool:
    """Revalida no banco o perfil e a ativação, sem confiar só no cookie."""
    usuario_id = request.session.get("usuario_id")
    return bool(usuario_id and db.query(models.Usuario).filter(
        models.Usuario.id == usuario_id,
        models.Usuario.admin.is_(True),
        models.Usuario.ativo.is_(True),
    ).first())


def usuario_admin_ativo(request: Request, db: Session) -> bool:
    """Exige PIN autenticado, segunda autenticação admin e conta admin ativa."""
    return bool(request.session.get("admin_autenticado") is True and conta_admin_ativa(request, db))


def url_login_admin(destino: str) -> str:
    """Monta retorno local após login e troca destino externo por dashboard."""
    from urllib.parse import urlencode
    caminho_seguro = destino if destino.startswith("/") and not destino.startswith("//") and "\\" not in destino else "/dashboard"
    return f"/login-ti?{urlencode({'proxima': caminho_seguro})}"


def usuario_ativo(request: Request, db: Session) -> bool:
    """Consulta se a conta da sessão ainda existe e não foi desativada."""
    usuario_id = request.session.get("usuario_id")
    return bool(usuario_id and db.query(models.Usuario).filter(
        models.Usuario.id == usuario_id,
        models.Usuario.ativo.is_(True),
    ).first())


def exigir_admin(request: Request, db: Session) -> None:
    """Centraliza a barreira de acesso às ações exclusivas do painel admin."""
    if not usuario_admin_ativo(request, db):
        raise HTTPException(status_code=403, detail="Acesso permitido somente para administradores.")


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
    db.add(models.RegistroAuditoria(
        usuario_id=request.session.get("usuario_id"),
        acao=acao,
        entidade=entidade,
        entidade_id=str(entidade_id),
        detalhes=json.dumps(dados, ensure_ascii=False),
        data_hora=datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
    ))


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
        consulta = consulta.filter(or_(
            models.Equipamento.nome.contains(busca),
            models.Equipamento.patrimonio.contains(busca),
            models.Equipamento.numero_serie.contains(busca),
            models.Equipamento.local.has(models.Local.nome.contains(busca)),
            models.Equipamento.setor.has(models.Setor.nome.contains(busca)),
            models.Equipamento.responsavel.has(models.Usuario.nome.contains(busca)),
            models.Equipamento.recebedor_externo.contains(busca),
            models.Equipamento.transferencia_pendente.has(or_(
                models.TransferenciaPendente.entregador.has(models.Usuario.nome.contains(busca)),
                models.TransferenciaPendente.recebedor.has(models.Usuario.nome.contains(busca)),
            )),
        ))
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

# Cadastros-base: cada rota valida referências ativas antes de persistir IDs que
# serão usados depois por equipamentos, pessoas e movimentações.
@app.post("/usuarios")
def criar_usuario(pacote: schemas.UsuarioCriar, request: Request, db: Session = Depends(get_db)):
    """Cria usuário e armazena credenciais como hashes separados."""
    exigir_admin(request, db)
    if pacote.admin and not pacote.senha_admin:
        raise HTTPException(status_code=400, detail="Informe uma senha administrativa para a conta admin.")
    if pacote.senha_admin and len(pacote.senha_admin) < 8:
        raise HTTPException(status_code=400, detail="A senha administrativa deve ter pelo menos 8 caracteres.")
    validar_pin_disponivel(pacote.pin, db)
    if not db.query(models.Local).filter(models.Local.id == pacote.local_id, models.Local.ativo.is_(True)).first():
        raise HTTPException(status_code=400, detail="Selecione uma unidade ativa.")
    if pacote.setor_id and not db.query(models.Setor).filter(models.Setor.id == pacote.setor_id, models.Setor.ativo.is_(True)).first():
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
            db, request, "Cadastro", "Usuário", novo_usuario.id,
            f"Cadastrou {novo_usuario.nome} ({novo_usuario.username}).",
            {"administrador": novo_usuario.admin, "unidade_id": novo_usuario.local_id, "setor_id": novo_usuario.setor_id},
        )
        db.commit()
    except IntegrityError as erro:
        db.rollback()
        raise HTTPException(status_code=409, detail="O PIN ou nome de usuário já está em uso.") from erro
    db.refresh(novo_usuario)
    return {
        "id": novo_usuario.id,
        "nome": novo_usuario.nome,
        "username": novo_usuario.username,
        "admin": novo_usuario.admin,
    }

@app.post("/locais")
def criar_local(pacote: schemas.LocalCriar, request: Request, db: Session = Depends(get_db)):
    """Cadastra uma unidade que pode ser usada como destino de equipamento."""
    exigir_admin(request, db)
    novo_local = models.Local(**pacote.model_dump())
    db.add(novo_local)
    try:
        db.flush()
        registrar_auditoria(db, request, "Cadastro", "Unidade", novo_local.id, f"Cadastrou a unidade {novo_local.nome}.")
        db.commit()
    except IntegrityError as erro:
        db.rollback()
        raise HTTPException(status_code=409, detail="Não foi possível cadastrar esta unidade.") from erro
    db.refresh(novo_local)
    return novo_local

@app.post("/setores")
def criar_setor(pacote: schemas.SetorCriar, request: Request, db: Session = Depends(get_db)):
    """Cadastra um setor disponível nas telas de cadastro e transferência."""
    exigir_admin(request, db)
    novo_setor = models.Setor(**pacote.model_dump())
    db.add(novo_setor)
    try:
        db.flush()
        registrar_auditoria(db, request, "Cadastro", "Setor", novo_setor.id, f"Cadastrou o setor {novo_setor.nome}.")
        db.commit()
    except IntegrityError as erro:
        db.rollback()
        raise HTTPException(status_code=409, detail="Não foi possível cadastrar este setor.") from erro
    db.refresh(novo_setor)
    return novo_setor

# Cadastro de ativos: validar vínculos, criar identificador imutável e gerar a
# etiqueta QR que abre a tela de transferência para esse identificador.
@app.post("/equipamentos")
def criar_equipamento(pacote: schemas.EquipamentoCriar, 
                      request: Request,
                      db: Session = Depends(get_db)
                    ):
    """Cria o equipamento e sua etiqueta QR com link direto para a transferência."""
    exigir_admin(request, db)
    if not db.query(models.Local).filter(models.Local.id == pacote.local_atual_id, models.Local.ativo.is_(True)).first():
        raise HTTPException(status_code=400, detail="Selecione uma unidade ativa.")
    if not db.query(models.Usuario).filter(models.Usuario.id == pacote.responsavel_atual_id, models.Usuario.ativo.is_(True)).first():
        raise HTTPException(status_code=400, detail="Selecione um usuário ativo como responsável.")
    if pacote.setor_atual_id and not db.query(models.Setor).filter(models.Setor.id == pacote.setor_atual_id, models.Setor.ativo.is_(True)).first():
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
        db, request, "Cadastro", "Equipamento", novo_id,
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


@app.get("/admin/cadastros")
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
            "locais": db.query(models.Local).filter(models.Local.ativo.is_(True)).order_by(models.Local.nome).all(),
            "setores": db.query(models.Setor).filter(models.Setor.ativo.is_(True)).order_by(models.Setor.nome).all(),
            "usuarios": db.query(models.Usuario).filter(models.Usuario.ativo.is_(True)).order_by(models.Usuario.nome).all(),
        },
    )


@app.get("/admin/administracao")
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


@app.put("/admin/usuarios/{usuario_id}")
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

    duplicado = db.query(models.Usuario).filter(
        models.Usuario.username == pacote.username,
        models.Usuario.id != usuario_id,
    ).first()
    if duplicado:
        raise HTTPException(status_code=409, detail="Este nome de usuário já está em uso.")
    if pacote.admin and not usuario.admin and not pacote.senha_admin:
        raise HTTPException(status_code=400, detail="Informe uma senha administrativa para promover este usuário.")
    if usuario_id == request.session.get("usuario_id") and usuario.admin and not pacote.admin:
        raise HTTPException(status_code=400, detail="Peça para outro administrador alterar sua permissão.")
    if pacote.senha_admin and len(pacote.senha_admin) < 8:
        raise HTTPException(status_code=400, detail="A senha administrativa deve ter pelo menos 8 caracteres.")
    if pacote.local_id and not db.query(models.Local).filter(models.Local.id == pacote.local_id).first():
        raise HTTPException(status_code=400, detail="Unidade não encontrada.")
    if pacote.setor_id and not db.query(models.Setor).filter(models.Setor.id == pacote.setor_id).first():
        raise HTTPException(status_code=400, detail="Setor não encontrado.")

    if usuario.admin and not pacote.admin:
        outros_admins = db.query(models.Usuario).filter(
            models.Usuario.admin.is_(True),
            models.Usuario.ativo.is_(True),
            models.Usuario.id != usuario_id,
        ).count()
        if usuario.ativo and outros_admins == 0:
            raise HTTPException(status_code=400, detail="Não é possível remover o último administrador ativo.")

    alteracoes = {}
    for campo, novo_valor in (
        ("nome", pacote.nome),
        ("username", pacote.username),
        ("unidade_id", pacote.local_id),
        ("setor_id", pacote.setor_id),
        ("administrador", pacote.admin),
    ):
        campo_modelo = "local_id" if campo == "unidade_id" else "setor_id" if campo == "setor_id" else "admin" if campo == "administrador" else campo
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
    if pacote.pin:
        validar_pin_disponivel(pacote.pin, db, usuario_id=usuario_id)
        usuario.pin = gerar_hash(pacote.pin)
        usuario.pin_fingerprint = gerar_impressao_pin(pacote.pin)
    if pacote.admin:
        if pacote.senha_admin:
            usuario.senha_admin = gerar_hash(pacote.senha_admin)
        if not usuario.senha_admin:
            raise HTTPException(status_code=400, detail="Defina uma senha administrativa para este usuário.")
    else:
        usuario.senha_admin = None

    try:
        if alteracoes:
            registrar_auditoria(
                db, request, "Edição", "Usuário", usuario.id,
                f"Atualizou os dados de {usuario.nome}.", alteracoes,
            )
        db.commit()
    except IntegrityError as erro:
        db.rollback()
        raise HTTPException(status_code=409, detail="O PIN ou nome de usuário já está em uso.") from erro
    return {"mensagem": "Usuário atualizado."}


@app.patch("/admin/usuarios/{usuario_id}/status")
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
        outros_admins = db.query(models.Usuario).filter(
            models.Usuario.admin.is_(True),
            models.Usuario.ativo.is_(True),
            models.Usuario.id != usuario_id,
        ).count()
        if outros_admins == 0:
            raise HTTPException(status_code=400, detail="Não é possível desativar o último administrador ativo.")
    situacao_anterior = usuario.ativo
    pedidos_cancelados = 0
    if not pacote.ativo:
        pedidos_recebidos = db.query(models.TransferenciaPendente).filter(
            models.TransferenciaPendente.responsavel_id == usuario_id
        ).all()
        pedidos_cancelados = len(pedidos_recebidos)
        for pedido in pedidos_recebidos:
            pedido.equipamento.status_transferencia = "concluida"
            db.delete(pedido)
    usuario.ativo = pacote.ativo
    if situacao_anterior != pacote.ativo:
        registrar_auditoria(
            db, request, "Ativação" if pacote.ativo else "Inativação", "Usuário", usuario.id,
            f"{'Reativou' if pacote.ativo else 'Inativou'} o usuário {usuario.nome}.",
            {"transferencias_pendentes_canceladas": pedidos_cancelados} if pedidos_cancelados else None,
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
            db, request, "Ativação" if ativo else "Inativação", entidade, cadastro.id,
            f"{'Reativou' if ativo else 'Inativou'} {entidade.lower()} {cadastro.nome}.",
        )
    db.commit()
    return {"mensagem": "Cadastro atualizado."}


def _atualizar_nome_cadastro(modelo, cadastro_id: int, nome: str, request: Request, db: Session, tipo: str):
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
            db, request, "Edição", entidade, cadastro.id,
            f"Alterou o nome de {entidade.lower()}.", {"nome": {"de": nome_anterior, "para": nome}},
        )
    db.commit()
    return {"mensagem": f"{tipo} atualizado."}


@app.put("/admin/setores/{setor_id}")
def atualizar_setor_admin(setor_id: int, pacote: schemas.NomeCadastroEditar, request: Request, db: Session = Depends(get_db)):
    """Altera o nome de um setor existente."""
    return _atualizar_nome_cadastro(models.Setor, setor_id, pacote.nome, request, db, "Setor")


@app.patch("/admin/setores/{setor_id}/status")
def alterar_status_setor(setor_id: int, pacote: schemas.AtivoAtualizar, request: Request, db: Session = Depends(get_db)):
    """Desativa ou reativa um setor sem remover suas referências históricas."""
    return _alterar_status_cadastro(models.Setor, setor_id, pacote.ativo, request, db)


@app.put("/admin/unidades/{unidade_id}")
def atualizar_unidade_admin(unidade_id: int, pacote: schemas.NomeCadastroEditar, request: Request, db: Session = Depends(get_db)):
    """Altera o nome de uma unidade existente."""
    return _atualizar_nome_cadastro(models.Local, unidade_id, pacote.nome, request, db, "Unidade")


@app.patch("/admin/unidades/{unidade_id}/status")
def alterar_status_unidade(unidade_id: int, pacote: schemas.AtivoAtualizar, request: Request, db: Session = Depends(get_db)):
    """Desativa ou reativa uma unidade sem remover suas referências históricas."""
    return _alterar_status_cadastro(models.Local, unidade_id, pacote.ativo, request, db)

# Movimentações: transferência interna cria um pedido aguardando confirmação;
# entrega externa grava histórico e altera a custódia na mesma requisição.
@app.post("/movimentacoes")
def registrar_movimentacao(pacote: schemas.MovimentacaoCriar, 
                           request: Request,
                           db: Session = Depends(get_db)
                        ):
    """Abre pedido interno pendente ou conclui imediatamente uma entrega externa."""
    if pacote.responsavel_id is None and (pacote.recebedor_externo is None or pacote.recebedor_externo.strip() == ""):
        raise HTTPException(status_code=400, detail="É obrigatório informar o Responsável Interno OU o Recebedor Externo.")
    
    agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    usuario_logado = request.session.get("usuario_id")
    if not usuario_logado or not usuario_ativo(request, db):
        raise HTTPException(status_code=401, detail="Faça login para transferir um equipamento.")
    if pacote.responsavel_id is not None and pacote.recebedor_externo and pacote.recebedor_externo.strip():
        raise HTTPException(status_code=400, detail="Escolha um destinatário interno ou externo, não os dois.")

    if not db.query(models.Local).filter(models.Local.id == pacote.local_id, models.Local.ativo.is_(True)).first():
        raise HTTPException(status_code=400, detail="Selecione uma unidade ativa para o destino.")
    if pacote.setor_id and not db.query(models.Setor).filter(models.Setor.id == pacote.setor_id, models.Setor.ativo.is_(True)).first():
        raise HTTPException(status_code=400, detail="Selecione um setor ativo.")
    if pacote.responsavel_id and not db.query(models.Usuario).filter(models.Usuario.id == pacote.responsavel_id, models.Usuario.ativo.is_(True)).first():
        raise HTTPException(status_code=400, detail="Selecione um responsável ativo.")

    equipamento_banco = db.query(models.Equipamento).filter(models.Equipamento.id == pacote.equipamento_id).first()

    if equipamento_banco is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado!")
    if not equipamento_banco.ativo:
        raise HTTPException(status_code=400, detail="Este equipamento está inativo.")

    if equipamento_banco.status_transferencia == "pendente":
        raise HTTPException(status_code=400, detail="Este equipamento já tem uma transferência aguardando aceite.")
    if pacote.responsavel_id == usuario_logado:
        raise HTTPException(status_code=400, detail="Você já é o responsável atual deste equipamento.")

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
        destinatario = db.query(models.Usuario).filter(models.Usuario.id == pacote.responsavel_id).first()
        registrar_auditoria(
            db, request, "Transferência solicitada", "Equipamento", equipamento_banco.id,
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
            db, request, "Transferência concluída", "Equipamento", equipamento_banco.id,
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

    return {"mensagem": "Transferência enviada para aceite." if pacote.responsavel_id else "Movimentação registrada com sucesso!", "data": agora}

# Resposta ao pedido pendente: ambas as rotas conferem sessão ativa e destinatário;
# aceitar atualiza custódia e cria histórico, enquanto recusar mantém a custódia.
@app.post("/transferencias/{transferencia_id}/aceitar")
def aceitar_transferencia(transferencia_id: int, request: Request, db: Session = Depends(get_db)):
    """Confirma pedido apenas para o destinatário e então atualiza custódia e histórico."""
    usuario_id = request.session.get("usuario_id")
    if not usuario_id or not usuario_ativo(request, db):
        raise HTTPException(status_code=401, detail="Faça login para aceitar a transferência.")
    pedido = db.query(models.TransferenciaPendente).filter(models.TransferenciaPendente.id == transferencia_id).first()
    if pedido is None:
        raise HTTPException(status_code=404, detail="Transferência não encontrada.")
    if pedido.responsavel_id != usuario_id:
        raise HTTPException(status_code=403, detail="Somente o destinatário pode aceitar esta transferência.")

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
    db.add(models.HistoricoMovimentacao(
        equipamento_id=pedido.equipamento_id,
        entregador_id=pedido.entregador_id,
        **origem,
        responsavel_id=pedido.responsavel_id,
        local_id=pedido.local_id,
        setor_id=pedido.setor_id,
        observacao=pedido.observacao,
        data_hora=datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
    ))
    registrar_auditoria(
        db, request, "Transferência aceita", "Equipamento", equipamento.id,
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


@app.post("/transferencias/{transferencia_id}/recusar")
def recusar_transferencia(transferencia_id: int, request: Request, db: Session = Depends(get_db)):
    """Cancela pedido apenas para o destinatário, preservando a custódia atual."""
    usuario_id = request.session.get("usuario_id")
    if not usuario_id or not usuario_ativo(request, db):
        raise HTTPException(status_code=401, detail="Faça login para recusar a transferência.")
    pedido = db.query(models.TransferenciaPendente).filter(models.TransferenciaPendente.id == transferencia_id).first()
    if pedido is None:
        raise HTTPException(status_code=404, detail="Transferência não encontrada.")
    if pedido.responsavel_id != usuario_id:
        raise HTTPException(status_code=403, detail="Somente o destinatário pode recusar esta transferência.")
    registrar_auditoria(
        db, request, "Transferência recusada", "Equipamento", pedido.equipamento_id,
        f"{pedido.equipamento.nome}: transferência recusada por {pedido.recebedor.nome}.",
        {"entregador_id": pedido.entregador_id, "destinatario_id": pedido.responsavel_id},
    )
    pedido.equipamento.status_transferencia = "concluida"
    db.delete(pedido)
    db.commit()
    return {"mensagem": "Transferência recusada."}

# Páginas da aplicação: área pessoal para funcionários autenticados e inventário,
# histórico e administração para contas com a segunda autenticação concluída.
@app.get("/bipar/{equipamento_id}")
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

@app.get("/dashboard")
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


@app.get("/minha-area/notificacoes")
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


@app.get("/admin/relatorios")
def tela_relatorios_admin(
    request: Request,
    busca: str | None = None,
    filtro_local: list[str] | None = Query(default=None),
    filtro_usuario: list[str] | None = Query(default=None),
    filtro_setor: list[str] | None = Query(default=None),
    status_equipamento: str = "ativos",
    tamanho_pagina: int = 0,
    pagina: int = 1,
    db: Session = Depends(get_db),
):
    """Exibe o inventário filtrável e oferece paginação opcional para leitura."""
    exigir_admin(request, db)
    locais_selecionados = normalizar_ids_filtro(filtro_local)
    usuarios_selecionados = normalizar_ids_filtro(filtro_usuario)
    setores_selecionados = normalizar_ids_filtro(filtro_setor)
    consulta = consultar_equipamentos(
        db, busca, locais_selecionados, usuarios_selecionados, setores_selecionados, status_equipamento
    ).order_by(models.Equipamento.nome)
    total = consulta.count()
    tamanho_pagina = tamanho_pagina if tamanho_pagina in {0, 25, 50, 100} else 0
    total_paginas = max(1, (total + tamanho_pagina - 1) // tamanho_pagina) if tamanho_pagina else 1
    pagina = max(1, min(pagina, total_paginas))
    linhas = consulta.offset((pagina - 1) * tamanho_pagina).limit(tamanho_pagina).all() if tamanho_pagina else consulta.all()
    return templates.TemplateResponse(
        request=request,
        name="admin_relatorios.html",
        context={
            "equipamentos": linhas,
            "total": total,
            "locais": db.query(models.Local).order_by(models.Local.nome).all(),
            "usuarios": db.query(models.Usuario).filter(models.Usuario.ativo.is_(True)).order_by(models.Usuario.nome).all(),
            "setores": db.query(models.Setor).order_by(models.Setor.nome).all(),
            "busca": busca or "",
            "filtro_local": locais_selecionados,
            "filtro_usuario": usuarios_selecionados,
            "filtro_setor": setores_selecionados,
            "status_equipamento": status_equipamento,
            "tamanho_pagina": tamanho_pagina,
            "pagina": pagina,
            "total_paginas": total_paginas,
            "inicio": (pagina - 1) * tamanho_pagina + 1 if total else 0,
            "fim": min(pagina * tamanho_pagina, total) if tamanho_pagina else total,
            "filtros_query": urlencode(
                [("busca", busca or ""), ("status_equipamento", status_equipamento),
                 ("tamanho_pagina", tamanho_pagina),
                 *[("filtro_local", item) for item in locais_selecionados],
                 *[("filtro_usuario", item) for item in usuarios_selecionados],
                 *[("filtro_setor", item) for item in setores_selecionados]]
            ),
        },
    )


@app.get("/admin/qrcodes")
def tela_qrcodes_admin(request: Request, busca: str | None = None, status_equipamento: str = "ativos", db: Session = Depends(get_db)):
    """Lista etiquetas disponíveis para montar uma seleção de impressão persistente."""
    exigir_admin(request, db)
    consulta = db.query(models.Equipamento)
    if status_equipamento == "ativos":
        consulta = consulta.filter(models.Equipamento.ativo.is_(True))
    elif status_equipamento == "inativos":
        consulta = consulta.filter(models.Equipamento.ativo.is_(False))
    if busca and busca.strip():
        termo = busca.strip()
        consulta = consulta.filter(or_(
            models.Equipamento.nome.contains(termo),
            models.Equipamento.patrimonio.contains(termo),
            models.Equipamento.numero_serie.contains(termo),
            models.Equipamento.id.contains(termo),
        ))
    return templates.TemplateResponse(
        request=request,
        name="admin_qrcodes.html",
        context={
            "equipamentos": consulta.order_by(models.Equipamento.nome).all(),
            "busca": busca or "",
            "status_equipamento": status_equipamento,
        },
    )


@app.get("/admin/relatorios/equipamentos.csv")
def exportar_relatorio_equipamentos(
    request: Request,
    busca: str | None = None,
    filtro_local: list[str] | None = Query(default=None),
    filtro_usuario: list[str] | None = Query(default=None),
    filtro_setor: list[str] | None = Query(default=None),
    status_equipamento: str = "ativos",
    busca_lista: str | None = None,
    db: Session = Depends(get_db),
):
    """Exporta o inventário filtrado como CSV compatível com planilhas.

    Os filtros de inventário reduzem o conjunto; busca_lista reproduz a busca
    local da tabela. Cada célula é protegida contra execução como fórmula.
    """
    exigir_admin(request, db)
    equipamentos = consultar_equipamentos(
        db, busca, filtro_local, filtro_usuario, filtro_setor, status_equipamento
    )
    if busca_lista and busca_lista.strip():
        termo_lista = busca_lista.strip()
        equipamentos = equipamentos.filter(or_(
            models.Equipamento.nome.contains(termo_lista),
            models.Equipamento.patrimonio.contains(termo_lista),
            models.Equipamento.numero_serie.contains(termo_lista),
            models.Equipamento.local.has(models.Local.nome.contains(termo_lista)),
            models.Equipamento.responsavel.has(models.Usuario.nome.contains(termo_lista)),
            models.Equipamento.setor.has(models.Setor.nome.contains(termo_lista)),
            models.Equipamento.recebedor_externo.contains(termo_lista),
            models.Equipamento.transferencia_pendente.has(or_(
                models.TransferenciaPendente.entregador.has(models.Usuario.nome.contains(termo_lista)),
                models.TransferenciaPendente.recebedor.has(models.Usuario.nome.contains(termo_lista)),
            )),
        ))
    equipamentos = equipamentos.order_by(models.Equipamento.nome).all()

    def proteger_formula_planilha(valor) -> str:
        """Prefixa com apóstrofo texto que planilhas poderiam avaliar como fórmula."""
        texto = "" if valor is None else str(valor)
        if texto.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + texto
        return texto

    # newline vazio evita linhas extras no Windows; o BOM UTF-8 ajuda planilhas
    # comuns a reconhecer os acentos dos dados em português.
    arquivo = io.StringIO(newline="")
    escritor = csv.writer(arquivo)
    escritor.writerow([
        "Nome", "Patrimônio", "Número de série", "Situação", "Unidade",
        "Setor", "Responsável", "Recebedor externo", "Transferência",
        "Última movimentação", "Observações", "Identificador",
    ])
    for equipamento in equipamentos:
        pedido = equipamento.transferencia_pendente
        estado_transferencia = (
            f"Pendente: {pedido.entregador.nome} → {pedido.recebedor.nome}" if pedido else "Sem pendência"
        )
        escritor.writerow(proteger_formula_planilha(valor) for valor in (
            equipamento.nome,
            equipamento.patrimonio,
            equipamento.numero_serie,
            "Ativo" if equipamento.ativo else "Inativo",
            equipamento.local.nome if equipamento.local else None,
            equipamento.setor.nome if equipamento.setor else None,
            equipamento.responsavel.nome if equipamento.responsavel else None,
            equipamento.recebedor_externo,
            estado_transferencia,
            equipamento.data_ultima_movimentacao,
            equipamento.observacao,
            equipamento.id,
        ))

    nome_arquivo = f"trackit_equipamentos_{datetime.now():%Y%m%d}.csv"
    return Response(
        content="\ufeff" + arquivo.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{nome_arquivo}"'},
    )


@app.get("/admin/relatorios/equipamentos.xlsx")
def exportar_excel_equipamentos(
    request: Request,
    busca: str | None = None,
    filtro_local: list[str] | None = Query(default=None),
    filtro_usuario: list[str] | None = Query(default=None),
    filtro_setor: list[str] | None = Query(default=None),
    status_equipamento: str = "ativos",
    busca_lista: str | None = None,
    db: Session = Depends(get_db),
):
    """Gera planilha formatada com filtros, totais e dados do inventário."""
    exigir_admin(request, db)
    consulta = consultar_equipamentos(
        db, busca, filtro_local, filtro_usuario, filtro_setor, status_equipamento
    )
    if busca_lista and busca_lista.strip():
        termo_lista = busca_lista.strip()
        consulta = consulta.filter(or_(
            models.Equipamento.nome.contains(termo_lista),
            models.Equipamento.patrimonio.contains(termo_lista),
            models.Equipamento.numero_serie.contains(termo_lista),
            models.Equipamento.local.has(models.Local.nome.contains(termo_lista)),
            models.Equipamento.responsavel.has(models.Usuario.nome.contains(termo_lista)),
            models.Equipamento.setor.has(models.Setor.nome.contains(termo_lista)),
            models.Equipamento.recebedor_externo.contains(termo_lista),
            models.Equipamento.transferencia_pendente.has(or_(
                models.TransferenciaPendente.entregador.has(models.Usuario.nome.contains(termo_lista)),
                models.TransferenciaPendente.recebedor.has(models.Usuario.nome.contains(termo_lista)),
            )),
        ))
    equipamentos = consulta.order_by(models.Equipamento.nome).all()

    import xlsxwriter

    # Gerar o Workbook em memória evita deixar arquivos temporários no servidor.
    planilha = io.BytesIO()
    pasta = xlsxwriter.Workbook(planilha, {"in_memory": True})
    folha = pasta.add_worksheet("Inventário")
    folha.set_tab_color("#376DA8")
    folha.hide_gridlines(2)
    folha.set_zoom(85)
    folha.freeze_panes(5, 0)

    # Formatos de célula compartilhados garantem aparência consistente; as
    # variantes pares/ímpares facilitam acompanhar cada linha da tabela.
    azul = "#376DA8"
    titulo = pasta.add_format({"bold": True, "font_size": 18, "font_color": "#FFFFFF", "bg_color": "#26384A", "valign": "vcenter"})
    subtitulo = pasta.add_format({"font_size": 10, "font_color": "#596579", "bg_color": "#F5F7FA", "valign": "vcenter"})
    resumo = pasta.add_format({"bold": True, "font_size": 10, "font_color": "#26384A", "bg_color": "#EAF1F9", "valign": "vcenter"})
    cabecalho = pasta.add_format({"bold": True, "font_color": "#FFFFFF", "bg_color": azul, "bottom": 1, "bottom_color": "#2D5C91", "valign": "vcenter", "text_wrap": True})
    celula_par = pasta.add_format({"font_color": "#26384A", "bg_color": "#FFFFFF", "bottom": 1, "bottom_color": "#E1E6ED", "valign": "top"})
    celula_impar = pasta.add_format({"font_color": "#26384A", "bg_color": "#F5F7FA", "bottom": 1, "bottom_color": "#E1E6ED", "valign": "top"})
    celula_par_quebra = pasta.add_format({"font_color": "#26384A", "bg_color": "#FFFFFF", "bottom": 1, "bottom_color": "#E1E6ED", "valign": "top", "text_wrap": True})
    celula_impar_quebra = pasta.add_format({"font_color": "#26384A", "bg_color": "#F5F7FA", "bottom": 1, "bottom_color": "#E1E6ED", "valign": "top", "text_wrap": True})
    status_ativo = pasta.add_format({"font_color": "#245A79", "bg_color": "#EAF1F9", "bold": True, "valign": "top"})
    status_inativo = pasta.add_format({"font_color": "#596579", "bg_color": "#EEF1F5", "bold": True, "valign": "top"})

    # Títulos, larguras e valores abaixo usam a mesma ordem de colunas; mantenha
    # essas listas alinhadas ao adicionar ou remover um campo do relatório.
    colunas = [
        "Equipamento", "Patrimônio", "Número de série", "Situação", "Unidade",
        "Setor", "Responsável", "Recebedor externo", "Transferência",
        "Última movimentação", "Observações", "Identificador",
    ]
    larguras = [30, 18, 21, 14, 25, 22, 27, 25, 39, 23, 42, 38]
    # As primeiras linhas resumem filtros e totais; os cabeçalhos começam na
    # linha 5, que também permanece visível com freeze_panes durante a rolagem.
    folha.merge_range(0, 0, 0, len(colunas) - 1, "TrackIT  |  Inventário de equipamentos", titulo)
    folha.set_row(0, 36)
    situacoes = {"ativos": "Ativos", "inativos": "Inativos", "todos": "Todos"}
    filtros = [f"Situação: {situacoes[status_equipamento]}"]
    ids_locais = normalizar_ids_filtro(filtro_local)
    ids_setores = normalizar_ids_filtro(filtro_setor)
    ids_usuarios = normalizar_ids_filtro(filtro_usuario)
    if ids_locais:
        nomes = db.query(models.Local.nome).filter(models.Local.id.in_([int(item) for item in ids_locais])).order_by(models.Local.nome).all()
        filtros.append("Unidades: " + ", ".join(nome for (nome,) in nomes))
    if ids_setores:
        nomes = db.query(models.Setor.nome).filter(models.Setor.id.in_([int(item) for item in ids_setores])).order_by(models.Setor.nome).all()
        filtros.append("Setores: " + ", ".join(nome for (nome,) in nomes))
    if ids_usuarios:
        nomes = db.query(models.Usuario.nome).filter(models.Usuario.id.in_([int(item) for item in ids_usuarios])).order_by(models.Usuario.nome).all()
        filtros.append("Responsáveis: " + ", ".join(nome for (nome,) in nomes))
    filtros.extend(f"Busca: {termo.strip()}" for termo in (busca, busca_lista) if termo and termo.strip())
    folha.merge_range(1, 0, 1, len(colunas) - 1, f"Gerado em {datetime.now():%d/%m/%Y às %H:%M}  ·  " + "  |  ".join(filtros), subtitulo)
    ativos = sum(1 for equipamento in equipamentos if equipamento.ativo)
    inativos = len(equipamentos) - ativos
    folha.merge_range(2, 0, 2, len(colunas) - 1, f"{len(equipamentos)} equipamento(s)  ·  {ativos} ativo(s)  ·  {inativos} inativo(s)", resumo)
    folha.set_row(1, 24)
    folha.set_row(2, 25)

    linha_cabecalho = 4
    folha.write_row(linha_cabecalho, 0, colunas, cabecalho)
    folha.set_row(linha_cabecalho, 32)
    for indice, largura in enumerate(larguras):
        folha.set_column(indice, indice, largura)

    # Escreva todas as células como texto para que dados cadastrados nunca sejam
    # interpretados como fórmulas ao abrir a planilha.
    for deslocamento, equipamento in enumerate(equipamentos, start=1):
        linha = linha_cabecalho + deslocamento
        par = deslocamento % 2 == 1
        padrao = celula_par if par else celula_impar
        quebra = celula_par_quebra if par else celula_impar_quebra
        pedido = equipamento.transferencia_pendente
        valores = (
            equipamento.nome,
            equipamento.patrimonio or "",
            equipamento.numero_serie or "",
            "Ativo" if equipamento.ativo else "Inativo",
            equipamento.local.nome if equipamento.local else "",
            equipamento.setor.nome if equipamento.setor else "",
            equipamento.responsavel.nome if equipamento.responsavel else "",
            equipamento.recebedor_externo or "",
            f"Pendente: {pedido.entregador.nome} → {pedido.recebedor.nome}" if pedido else "Sem pendência",
            equipamento.data_ultima_movimentacao,
            equipamento.observacao or "",
            equipamento.id,
        )
        for coluna, valor in enumerate(valores):
            formato = status_ativo if coluna == 3 and equipamento.ativo else status_inativo if coluna == 3 else quebra if coluna in {8, 10} else padrao
            folha.write_string(linha, coluna, str(valor), formato)
        folha.set_row(linha, 32)

    ultima_linha = linha_cabecalho + max(1, len(equipamentos))
    folha.autofilter(linha_cabecalho, 0, ultima_linha, len(colunas) - 1)
    folha.set_landscape()
    folha.fit_to_pages(1, 0)
    folha.set_margins(0.25, 0.25, 0.5, 0.5)
    folha.set_header("&LTrackIT&RInventário de equipamentos")
    folha.set_footer("&LPágina &P de &N&RGerado pelo TrackIT")
    # O Workbook precisa ser fechado para finalizar o conteúdo do buffer antes
    # de enviar a resposta ao navegador.
    pasta.close()

    nome_arquivo = f"trackit_inventario_{datetime.now():%Y%m%d}.xlsx"
    return Response(
        content=planilha.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nome_arquivo}"'},
    )


@app.get("/admin/auditoria")
def tela_auditoria_admin(
    request: Request,
    busca: str | None = None,
    pagina: int = 1,
    db: Session = Depends(get_db),
):
    """Mostra eventos administrativos e movimentações recentes com busca e páginas."""
    if not request.session.get("usuario_id"):
        return RedirectResponse(url=url_login_admin(request.url.path), status_code=303)
    if not usuario_admin_ativo(request, db):
        if conta_admin_ativa(request, db):
            return RedirectResponse(url=url_login_admin(request.url.path), status_code=303)
        return RedirectResponse(url="/minha-area", status_code=303)
    if pagina < 1:
        pagina = 1

    consulta = db.query(models.RegistroAuditoria)
    if busca and busca.strip():
        termo = busca.strip()
        consulta = consulta.filter(or_(
            models.RegistroAuditoria.acao.contains(termo),
            models.RegistroAuditoria.entidade.contains(termo),
            models.RegistroAuditoria.entidade_id.contains(termo),
            models.RegistroAuditoria.detalhes.contains(termo),
            models.RegistroAuditoria.usuario.has(models.Usuario.nome.contains(termo)),
        ))
    total = consulta.count()
    por_pagina = 25
    total_paginas = max(1, (total + por_pagina - 1) // por_pagina)
    pagina = min(pagina, total_paginas)
    registros = consulta.order_by(models.RegistroAuditoria.id.desc()).offset((pagina - 1) * por_pagina).limit(por_pagina).all()
    eventos = []
    for registro in registros:
        try:
            resumo = json.loads(registro.detalhes).get("resumo", registro.detalhes)
        except (TypeError, json.JSONDecodeError):
            resumo = registro.detalhes
        eventos.append({
            "data_hora": registro.data_hora,
            "usuario": registro.usuario.nome if registro.usuario else "Conta indisponível",
            "acao": registro.acao,
            "entidade": registro.entidade,
            "entidade_id": registro.entidade_id,
            "resumo": resumo,
        })

    return templates.TemplateResponse(
        request=request,
        name="admin_auditoria.html",
        context={
            "eventos": eventos,
            "busca": busca or "",
            "pagina": pagina,
            "total_paginas": total_paginas,
            "total_registros": total,
            "nome_usuario": request.session.get("usuario_nome"),
        },
    )


@app.get("/equipamento/{equipamento_id}")
def tela_detalhes(
    request: Request,
    equipamento_id: str,
    db: Session = Depends(get_db)
):
    """Renderiza os detalhes, o formulário de edição e o histórico do equipamento."""
    exigir_admin(request, db)
    equipamento = db.query(models.Equipamento).filter(models.Equipamento.id == equipamento_id).first()
    if equipamento is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado.")

    locais_por_id = {local.id: local.nome for local in db.query(models.Local).all()}
    setores_por_id = {setor.id: setor.nome for setor in db.query(models.Setor).all()}
    usuarios_por_id = {usuario.id: usuario.nome for usuario in db.query(models.Usuario).all()}
    origem_inicial = None
    registro_criacao = db.query(models.RegistroAuditoria).filter(
        models.RegistroAuditoria.entidade == "Equipamento",
        models.RegistroAuditoria.entidade_id == equipamento.id,
        models.RegistroAuditoria.acao == "Cadastro",
    ).order_by(models.RegistroAuditoria.id.asc()).first()
    if registro_criacao:
        try:
            campos = json.loads(registro_criacao.detalhes).get("alteracoes", {})
            origem_inicial = (
                campos.get("unidade_id"), campos.get("setor_id"), campos.get("responsavel_id")
            )
        except (TypeError, json.JSONDecodeError):
            pass

    movimentacoes = db.query(models.HistoricoMovimentacao).filter(
        models.HistoricoMovimentacao.equipamento_id == equipamento.id
    ).order_by(models.HistoricoMovimentacao.id.asc()).all()
    historico_detalhado = []
    ultima_origem = origem_inicial
    for movimento in movimentacoes:
        if movimento.local_origem_id is not None:
            ids_origem = (movimento.local_origem_id, movimento.setor_origem_id, movimento.responsavel_anterior_id)
        else:
            ids_origem = ultima_origem
        if ids_origem:
            local_origem, setor_origem, responsavel_origem = ids_origem
            origem = " · ".join(filter(None, (
                locais_por_id.get(local_origem, "Unidade anterior"),
                setores_por_id.get(setor_origem),
                usuarios_por_id.get(responsavel_origem, "Sem responsável") if responsavel_origem else "Sem responsável",
            )))
        else:
            origem = "Origem não registrada"

        recebedor = movimento.recebedor.nome if movimento.recebedor else movimento.recebedor_externo or "Sem responsável"
        destino = " · ".join(filter(None, (
            movimento.local.nome if movimento.local else "Unidade não informada",
            movimento.setor.nome if movimento.setor else None,
            recebedor,
        )))
        historico_detalhado.append({
            "data_hora": movimento.data_hora,
            "origem": origem,
            "destino": destino,
            "entregador": movimento.entregador.nome if movimento.entregador else "Conta indisponível",
            "observacao": movimento.observacao,
        })
        ultima_origem = (movimento.local_id, movimento.setor_id, movimento.responsavel_id)
    historico_detalhado.reverse()

    return templates.TemplateResponse(
        request= request,
        name="detalhes.html",
        context={
            "equipamento": equipamento,
            "historico": historico_detalhado,
        }
    )

@app.delete("/equipamento/{equipamento_id}")
def deletar_equipamento(
    request: Request,
    equipamento_id: str,
    db: Session = Depends(get_db)
):
    """Inativa o equipamento sem apagar seu cadastro ou histórico."""
    exigir_admin(request, db)
    equipamento_banco = db.query(models.Equipamento).filter(models.Equipamento.id == equipamento_id).first()
        
    if equipamento_banco is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado!")

    if db.query(models.TransferenciaPendente).filter(
        models.TransferenciaPendente.equipamento_id == equipamento_id
    ).first():
        raise HTTPException(status_code=409, detail="Resolva a transferência pendente antes de inativar este equipamento.")

    if equipamento_banco.ativo:
        equipamento_banco.ativo = False
        registrar_auditoria(
            db, request, "Inativação", "Equipamento", equipamento_banco.id,
            f"Inativou o equipamento {equipamento_banco.nome}.",
        )
    db.commit()

    return {"mensagem": "Equipamento inativado."}

@app.patch("/equipamento/{equipamento_id}/status")
def alterar_status_equipamento(
    request: Request,
    equipamento_id: str,
    pacote: schemas.AtivoAtualizar,
    db: Session = Depends(get_db)
):
    """Ativa ou inativa um equipamento preservando todos os registros."""
    exigir_admin(request, db)
    equipamento = db.query(models.Equipamento).filter(models.Equipamento.id == equipamento_id).first()
    if equipamento is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado.")
    if not pacote.ativo and db.query(models.TransferenciaPendente).filter(
        models.TransferenciaPendente.equipamento_id == equipamento_id
    ).first():
        raise HTTPException(status_code=409, detail="Resolva a transferência pendente antes de inativar este equipamento.")

    situacao_anterior = equipamento.ativo
    equipamento.ativo = pacote.ativo
    if situacao_anterior != pacote.ativo:
        registrar_auditoria(
            db, request, "Ativação" if pacote.ativo else "Inativação", "Equipamento", equipamento.id,
            f"{'Reativou' if pacote.ativo else 'Inativou'} o equipamento {equipamento.nome}.",
        )
    db.commit()
    return {"mensagem": "Equipamento reativado." if pacote.ativo else "Equipamento inativado."}

@app.put("/equipamento/{equipamento_id}")
def atualizar_equipamento(
    request: Request,
    equipamento_id: str,
    pacote: schemas.EquipamentoEditar,
    db: Session = Depends(get_db)
):
    """Atualiza apenas os dados cadastrais, sem alterar local ou responsável."""
    exigir_admin(request, db)
    equipamento_banco = db.query(models.Equipamento).filter(models.Equipamento.id == equipamento_id).first()
            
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
            db, request, "Edição", "Equipamento", equipamento_banco.id,
            f"Atualizou os dados de {equipamento_banco.nome}.", alteracoes,
        )
    db.commit()

    return {"mensagem": "Equipamento atualizado"}

@app.get("/login")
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

@app.post("/login")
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


@app.get("/login-ti")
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


def caminho_banco_dados() -> Path:
    """Resolve o arquivo SQLite efetivamente usado pelo engine atual."""
    banco = engine.url.database
    if not banco or banco == ":memory:":
        raise HTTPException(status_code=500, detail="Backup disponível apenas para banco SQLite em arquivo.")
    return Path(banco).resolve()


def criar_backup_sqlite(destino: Path) -> None:
    """Usa a API de backup do SQLite para copiar transações confirmadas."""
    origem = caminho_banco_dados()
    destino.parent.mkdir(parents=True, exist_ok=True)
    # A API nativa de backup também trata o journal do SQLite; copiar o arquivo
    # com shutil durante gravações poderia produzir um snapshot inconsistente.
    with closing(sqlite3.connect(origem)) as conexao_origem, closing(sqlite3.connect(destino)) as conexao_destino:
        conexao_origem.backup(conexao_destino)


@app.get("/admin/backup")
def tela_backup(request: Request, db: Session = Depends(get_db)):
    """Mostra as ações de backup e restauração somente para admins autenticados."""
    exigir_admin(request, db)
    pasta = caminho_banco_dados().parent / ".trackit_backups"
    arquivos = sorted(pasta.glob("trackit_*.db"), key=lambda item: item.stat().st_mtime, reverse=True) if pasta.exists() else []
    return templates.TemplateResponse(
        request=request,
        name="admin_backup.html",
        context={"backups": arquivos, "mensagem": request.query_params.get("mensagem")},
    )


@app.post("/admin/backup/criar")
def baixar_backup(request: Request, db: Session = Depends(get_db)):
    """Cria e envia um snapshot baixável do banco para o administrador."""
    exigir_admin(request, db)
    nome = f"trackit_backup_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.db"
    destino = caminho_banco_dados().parent / ".trackit_backups" / nome
    criar_backup_sqlite(destino)
    registrar_auditoria(db, request, "Backup", "Banco de dados", nome, "Backup do banco baixado.")
    db.commit()
    return FileResponse(destino, media_type="application/vnd.sqlite3", filename=nome)


@app.get("/admin/backup/baixar/{nome}")
def baixar_backup_salvo(nome: str, request: Request, db: Session = Depends(get_db)):
    """Entrega apenas backups salvos na pasta privada do TrackIT."""
    exigir_admin(request, db)
    if Path(nome).name != nome or not nome.startswith("trackit_") or not nome.endswith(".db"):
        raise HTTPException(status_code=404, detail="Backup não encontrado.")
    arquivo = caminho_banco_dados().parent / ".trackit_backups" / nome
    if not arquivo.is_file():
        raise HTTPException(status_code=404, detail="Backup não encontrado.")
    return FileResponse(arquivo, media_type="application/vnd.sqlite3", filename=nome)


@app.post("/admin/backup/restaurar")
def restaurar_backup(
    request: Request,
    arquivo: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """Valida, salva o estado atual e troca o banco com rollback em caso de erro.

    O upload é limitado em tamanho, validado como SQLite íntegro e inspecionado
    quanto às tabelas e colunas necessárias antes de substituir qualquer dado.
    """
    exigir_admin(request, db)
    nome_original = Path(arquivo.filename or "").name
    if Path(nome_original).suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
        raise HTTPException(status_code=400, detail="Selecione um arquivo .db, .sqlite ou .sqlite3.")

    banco = caminho_banco_dados()
    pasta_backups = banco.parent / ".trackit_backups"
    pasta_backups.mkdir(parents=True, exist_ok=True)
    # O temporário fica no mesmo diretório para permitir troca atômica no volume
    # local. O bloco finally remove uploads que não chegaram a ser instalados.
    temporario = None
    try:
        with tempfile.NamedTemporaryFile(prefix="trackit_upload_", suffix=".db", dir=banco.parent, delete=False) as saida:
            temporario = Path(saida.name)
            total = 0
            while trecho := arquivo.file.read(1024 * 1024):
                total += len(trecho)
                if total > 100 * 1024 * 1024:
                    raise HTTPException(status_code=413, detail="O arquivo de backup excede o limite de 100 MB.")
                saida.write(trecho)

        # Verificar a assinatura evita tentar abrir como banco um arquivo apenas
        # renomeado para .db, antes da inspeção detalhada da estrutura SQLite.
        with temporario.open("rb") as entrada:
            if entrada.read(16) != b"SQLite format 3\x00":
                raise HTTPException(status_code=400, detail="O arquivo enviado não é um banco SQLite válido.")
        try:
            with closing(sqlite3.connect(f"file:{temporario.as_posix()}?mode=ro", uri=True)) as validacao:
                if validacao.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise HTTPException(status_code=400, detail="O banco enviado está corrompido.")
                tabelas = {linha[0] for linha in validacao.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not {"usuarios", "equipamentos", "locais", "setores"}.issubset(tabelas):
                    raise HTTPException(status_code=400, detail="O arquivo não contém as tabelas necessárias do TrackIT.")
                colunas_necessarias = {
                    "usuarios": {"id", "nome", "username", "pin", "local_id", "admin"},
                    "equipamentos": {"id", "nome", "local_atual_id", "responsavel_atual_id", "setor_atual_id", "ativo"},
                    "locais": {"id", "nome"},
                    "setores": {"id", "nome"},
                }
                for tabela, necessarias in colunas_necessarias.items():
                    presentes = {coluna[1] for coluna in validacao.execute(f"PRAGMA table_info({tabela})")}
                    if not necessarias.issubset(presentes):
                        raise HTTPException(status_code=400, detail="O banco enviado não tem uma estrutura compatível com o TrackIT.")
        except sqlite3.DatabaseError as erro:
            raise HTTPException(status_code=400, detail="Não foi possível ler o banco enviado.") from erro

        # Criar snapshot anterior à troca fornece o arquivo de rollback se o
        # banco recebido não puder ser migrado para o esquema atual.
        nome_previo = f"trackit_pre-restauracao_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.db"
        backup_previo = pasta_backups / nome_previo
        db.flush()
        criar_backup_sqlite(backup_previo)
        db.close()
        engine.dispose()
        for sufixo in ("-wal", "-shm"):
            Path(f"{banco}{sufixo}").unlink(missing_ok=True)
        os.replace(temporario, banco)
        temporario = None
        try:
            preparar_banco()
        except Exception as erro:
            engine.dispose()
            restauracao_segura = banco.with_name(f"{banco.name}.rollback")
            shutil.copy2(backup_previo, restauracao_segura)
            os.replace(restauracao_segura, banco)
            preparar_banco()
            raise HTTPException(status_code=400, detail="A restauração falhou; os dados anteriores foram recuperados.") from erro

        auditoria = SessionLocal()
        try:
            usuario_id = request.session.get("usuario_id")
            if usuario_id and auditoria.query(models.Usuario.id).filter(models.Usuario.id == usuario_id).first():
                registrar_auditoria(auditoria, request, "Restauração", "Banco de dados", nome_previo,
                                    "Restauração concluída; cópia anterior salva automaticamente.")
                auditoria.commit()
        finally:
            auditoria.close()
        # A cópia restaurada pode ter outras contas e credenciais; exigir login
        # novamente impede que a sessão anterior continue apontando para ela.
        request.session.clear()
        return RedirectResponse(url="/login-ti?restaurado=1", status_code=303)
    finally:
        if temporario:
            temporario.unlink(missing_ok=True)
        arquivo.file.close()

@app.post("/login-ti")
def validar_login_ti(
    request: Request,
    username: str = Form(...),
    senha: str = Form(...),
    proxima: str | None = Form(None),
    db: Session = Depends(get_db)
):
    """Autentica conta administrativa e envia usuários comuns à rota correta."""
    usuario_banco = db.query(models.Usuario).filter(
        models.Usuario.username == username,
        models.Usuario.ativo.is_(True),
    ).first()

    senha_valida = False
    if usuario_banco:
        senha_valida = bool(usuario_banco.senha_admin) and verificar_senha(senha, usuario_banco.senha_admin)

    if usuario_banco is None or senha_valida is False or usuario_banco.admin is False:
        return templates.TemplateResponse(
            request=request,
            name="login_ti.html",
            context={"erro": "Credenciais inválidas ou acesso negado!", "proxima": proxima}
        )

    request.session.clear()
    request.session["usuario_id"] = usuario_banco.id
    request.session["usuario_nome"] = usuario_banco.nome
    request.session["admin"] = usuario_banco.admin
    request.session["admin_autenticado"] = True

    destino = proxima if proxima and proxima.startswith("/") and not proxima.startswith("//") and "\\" not in proxima else "/dashboard"
    return RedirectResponse(url=destino, status_code=303)


@app.get("/minha-area")
def tela_minha_area(request: Request, db: Session = Depends(get_db)):
    """Mostra custódia atual do usuário e pedidos recebidos aguardando decisão."""
    usuario_id = request.session.get("usuario_id")
    if not usuario_id or not usuario_ativo(request, db):
        request.session.clear()
        return RedirectResponse(url="/login", status_code=303)
        
    meus_equipamentos = db.query(models.Equipamento).filter(
        models.Equipamento.ativo == True,
        models.Equipamento.responsavel_atual_id == usuario_id
    ).all()
    transferencias_pendentes = db.query(models.TransferenciaPendente).filter(
        models.TransferenciaPendente.responsavel_id == usuario_id
    ).all()
    
    return templates.TemplateResponse(
        request=request,
        name="minha_area.html",
        context={
            "equipamentos": meus_equipamentos,
            "transferencias_pendentes": transferencias_pendentes,
            "nome_usuario": request.session.get("usuario_nome"),
            "is_admin": usuario_admin_ativo(request, db),
            "conta_admin": conta_admin_ativa(request, db),
        }
    )

@app.post("/logout")
def sair(request: Request):
    """Encerra a sessão atual e redireciona para o login."""
    request.session.clear()
    
    return RedirectResponse(url="/login", status_code=303)
