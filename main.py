from fastapi import FastAPI, Depends, HTTPException, Request, Form
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_, inspect, text
from sqlalchemy.orm import Session
from datetime import datetime
import hmac
import os
import secrets
import uuid
import qrcode
from pathlib import Path
from sqlalchemy.exc import IntegrityError
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from fastapi.responses import RedirectResponse, JSONResponse

import models
import schemas
from database import engine, SessionLocal

# Execute com `uvicorn main:app --host 0.0.0.0 --port 8000 --reload` durante o desenvolvimento.
templates = Jinja2Templates(directory="templates")

# Cria tabelas ausentes. create_all não altera tabelas que já existem, então a
# verificação seguinte adiciona manualmente a coluna nova em bancos antigos.
models.Base.metadata.create_all(bind=engine)
if "status_transferencia" not in {coluna["name"] for coluna in inspect(engine).get_columns("equipamentos")}:
    with engine.begin() as conexao:
        conexao.execute(text("ALTER TABLE equipamentos ADD COLUMN status_transferencia VARCHAR NOT NULL DEFAULT 'concluida'"))
if "senha_admin" not in {coluna["name"] for coluna in inspect(engine).get_columns("usuarios")}:
    with engine.begin() as conexao:
        conexao.execute(text("ALTER TABLE usuarios ADD COLUMN senha_admin VARCHAR"))
        # Contas admin antigas usavam o PIN também no login administrativo.
        # Copiar o hash mantém esse acesso enquanto o administrador define uma senha exclusiva.
        conexao.execute(text("UPDATE usuarios SET senha_admin = pin WHERE admin = 1"))
for tabela in ("usuarios", "locais", "setores"):
    if "ativo" not in {coluna["name"] for coluna in inspect(engine).get_columns(tabela)}:
        with engine.begin() as conexao:
            conexao.execute(text(f"ALTER TABLE {tabela} ADD COLUMN ativo BOOLEAN NOT NULL DEFAULT 1"))
if "pin_fingerprint" not in {coluna["name"] for coluna in inspect(engine).get_columns("usuarios")}:
    with engine.begin() as conexao:
        conexao.execute(text("ALTER TABLE usuarios ADD COLUMN pin_fingerprint VARCHAR"))
with engine.begin() as conexao:
    conexao.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_usuarios_pin_fingerprint ON usuarios (pin_fingerprint)"))

app = FastAPI()

app.mount("/qrcodes", StaticFiles(directory="qrcodes"), name="qrcodes")
app.mount("/static", StaticFiles(directory="static"), name="static")
APP_SECRET_KEY = os.environ.get("CUSTODIA_SECRET_KEY")
AMBIENTE_PRODUCAO = os.environ.get("CUSTODIA_ENV", "development").lower() == "production"
if APP_SECRET_KEY and len(APP_SECRET_KEY) < 32:
    raise RuntimeError("CUSTODIA_SECRET_KEY precisa ter pelo menos 32 caracteres aleatórios.")
if not APP_SECRET_KEY and AMBIENTE_PRODUCAO:
    raise RuntimeError("Configure CUSTODIA_SECRET_KEY com pelo menos 32 caracteres aleatórios em produção.")
if not APP_SECRET_KEY:
    # Em desenvolvimento, manter uma chave local estável entre reinicializações.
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
    # Mantém o endereço de rede usado pelas etiquetas existentes neste ambiente.
    PUBLIC_BASE_URL = "http://192.168.100.16:8000"
if AMBIENTE_PRODUCAO and not PUBLIC_BASE_URL.startswith("https://"):
    raise RuntimeError("Configure CUSTODIA_PUBLIC_BASE_URL com uma URL HTTPS acessível aos celulares em produção.")
app.add_middleware(SessionMiddleware, secret_key=APP_SECRET_KEY, https_only=AMBIENTE_PRODUCAO)

def gerar_qrcode_equipamento(equipamento_id: str) -> None:
    """Gera ou atualiza a etiqueta com o endereço acessível na rede configurada."""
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

# Atualiza etiquetas existentes também, para corrigir URLs geradas por uma
# configuração de rede anterior quando o servidor for reiniciado.
db_etiquetas = SessionLocal()
try:
    ids_equipamentos = [linha[0] for linha in db_etiquetas.query(models.Equipamento.id).all()]
finally:
    db_etiquetas.close()
for id_equipamento in ids_equipamentos:
    gerar_qrcode_equipamento(id_equipamento)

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
    """Gera o hash bcrypt que deve ser armazenado no lugar da senha em texto."""
    senha_bytes = senha_plana.encode('utf-8')
    salt = bcrypt.gensalt()
    hash_bytes = bcrypt.hashpw(senha_bytes, salt)
    return hash_bytes.decode('utf-8')

def verificar_senha(senha_plana: str, senha_criptografada: str) -> bool:
    """Compara uma senha digitada com o hash bcrypt salvo para o usuário."""
    senha_bytes = senha_plana.encode('utf-8')
    hash_bytes = senha_criptografada.encode('utf-8')
    return bcrypt.checkpw(senha_bytes, hash_bytes)


def gerar_impressao_pin(pin: str) -> str:
    """Gera identificador secreto e estável do PIN para permitir unicidade no banco."""
    return hmac.new(APP_SECRET_KEY.encode("utf-8"), pin.encode("utf-8"), "sha256").hexdigest()


def validar_pin_disponivel(pin: str, db: Session, usuario_id: int | None = None) -> None:
    """Rejeita PIN em uso por fingerprint e comparação com hashes de todas as contas."""
    candidatos = db.query(models.Usuario).filter(models.Usuario.id != usuario_id).all()
    impressao = gerar_impressao_pin(pin)
    for usuario in candidatos:
        if usuario.pin_fingerprint == impressao:
            raise HTTPException(status_code=409, detail="Este PIN já está em uso. Escolha outro PIN.")
        if verificar_senha(pin, usuario.pin):
            raise HTTPException(status_code=409, detail="Este PIN já está em uso. Escolha outro PIN.")

def get_db():
    """Fornece uma sessão do banco à rota e sempre a fecha ao terminar."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def usuario_admin_ativo(request: Request, db: Session) -> bool:
    """Confirma no banco que a sessão pertence a uma conta admin ativa."""
    usuario_id = request.session.get("usuario_id")
    return bool(usuario_id and db.query(models.Usuario).filter(
        models.Usuario.id == usuario_id,
        models.Usuario.admin.is_(True),
        models.Usuario.ativo.is_(True),
    ).first())


def usuario_ativo(request: Request, db: Session) -> bool:
    """Confirma que a conta guardada na sessão continua ativa no banco."""
    usuario_id = request.session.get("usuario_id")
    return bool(usuario_id and db.query(models.Usuario).filter(
        models.Usuario.id == usuario_id,
        models.Usuario.ativo.is_(True),
    ).first())


def exigir_admin(request: Request, db: Session) -> None:
    """Bloqueia operações administrativas sem uma conta admin ativa."""
    if not usuario_admin_ativo(request, db):
        raise HTTPException(status_code=403, detail="Acesso permitido somente para administradores.")

# Cadastros de entidades usadas pelas demais rotas.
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
        db.commit()
    except IntegrityError as erro:
        db.rollback()
        raise HTTPException(status_code=409, detail="Não foi possível cadastrar este setor.") from erro
    db.refresh(novo_setor)
    return novo_setor

# Cadastro do ativo e criação do QR Code impresso na etiqueta.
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
    db.commit()
    db.refresh(novo_equipamento)

    return novo_equipamento


@app.get("/admin/cadastros")
def tela_cadastros_admin(request: Request, db: Session = Depends(get_db)):
    """Mostra formulários administrativos e dados necessários para seus menus."""
    if not request.session.get("usuario_id"):
        return RedirectResponse(url="/login-ti", status_code=303)
    if not usuario_admin_ativo(request, db):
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
        return RedirectResponse(url="/login-ti", status_code=303)
    if not usuario_admin_ativo(request, db):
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
    if not pacote.ativo:
        pedidos_recebidos = db.query(models.TransferenciaPendente).filter(
            models.TransferenciaPendente.responsavel_id == usuario_id
        ).all()
        for pedido in pedidos_recebidos:
            pedido.equipamento.status_transferencia = "concluida"
            db.delete(pedido)
    usuario.ativo = pacote.ativo
    db.commit()
    return {"mensagem": "Usuário atualizado."}


def _alterar_status_cadastro(modelo, cadastro_id: int, ativo: bool, request: Request, db: Session):
    """Aplica ativação reversível a uma unidade ou setor após validar acesso admin."""
    exigir_admin(request, db)
    cadastro = db.query(modelo).filter(modelo.id == cadastro_id).first()
    if cadastro is None:
        raise HTTPException(status_code=404, detail="Cadastro não encontrado.")
    cadastro.ativo = ativo
    db.commit()
    return {"mensagem": "Cadastro atualizado."}


@app.put("/admin/setores/{setor_id}")
def atualizar_setor_admin(setor_id: int, pacote: schemas.NomeCadastroEditar, request: Request, db: Session = Depends(get_db)):
    """Altera o nome de um setor existente."""
    exigir_admin(request, db)
    setor = db.query(models.Setor).filter(models.Setor.id == setor_id).first()
    if setor is None:
        raise HTTPException(status_code=404, detail="Setor não encontrado.")
    setor.nome = pacote.nome
    db.commit()
    return {"mensagem": "Setor atualizado."}


@app.patch("/admin/setores/{setor_id}/status")
def alterar_status_setor(setor_id: int, pacote: schemas.AtivoAtualizar, request: Request, db: Session = Depends(get_db)):
    """Desativa ou reativa um setor sem remover suas referências históricas."""
    return _alterar_status_cadastro(models.Setor, setor_id, pacote.ativo, request, db)


@app.put("/admin/unidades/{unidade_id}")
def atualizar_unidade_admin(unidade_id: int, pacote: schemas.NomeCadastroEditar, request: Request, db: Session = Depends(get_db)):
    """Altera o nome de uma unidade existente."""
    exigir_admin(request, db)
    unidade = db.query(models.Local).filter(models.Local.id == unidade_id).first()
    if unidade is None:
        raise HTTPException(status_code=404, detail="Unidade não encontrada.")
    unidade.nome = pacote.nome
    db.commit()
    return {"mensagem": "Unidade atualizada."}


@app.patch("/admin/unidades/{unidade_id}/status")
def alterar_status_unidade(unidade_id: int, pacote: schemas.AtivoAtualizar, request: Request, db: Session = Depends(get_db)):
    """Desativa ou reativa uma unidade sem remover suas referências históricas."""
    return _alterar_status_cadastro(models.Local, unidade_id, pacote.ativo, request, db)

# Transferências internas aguardam o destinatário; saídas externas são imediatas.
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
        # Em transferências internas, o estado atual só muda depois do aceite.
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
    else:
        # Destinatários externos não têm conta para aceitar dentro do sistema.
        novo_historico = models.HistoricoMovimentacao(
            **pacote.model_dump(), data_hora=agora, entregador_id=usuario_logado
        )
        db.add(novo_historico)
        equipamento_banco.local_atual_id = pacote.local_id
        equipamento_banco.setor_atual_id = pacote.setor_id
        equipamento_banco.responsavel_atual_id = None
        equipamento_banco.recebedor_externo = pacote.recebedor_externo

    db.commit()

    return {"mensagem": "Transferência enviada para aceite." if pacote.responsavel_id else "Movimentação registrada com sucesso!", "data": agora}

# Somente o destinatário do pedido pode aceitar ou recusar a transferência.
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
    equipamento.local_atual_id = pedido.local_id
    equipamento.setor_atual_id = pedido.setor_id
    equipamento.responsavel_atual_id = pedido.responsavel_id
    equipamento.recebedor_externo = None
    equipamento.status_transferencia = "concluida"
    db.add(models.HistoricoMovimentacao(
        equipamento_id=pedido.equipamento_id,
        entregador_id=pedido.entregador_id,
        responsavel_id=pedido.responsavel_id,
        local_id=pedido.local_id,
        setor_id=pedido.setor_id,
        observacao=pedido.observacao,
        data_hora=datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
    ))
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
    pedido.equipamento.status_transferencia = "concluida"
    db.delete(pedido)
    db.commit()
    return {"mensagem": "Transferência recusada."}

# Páginas acessadas pelos funcionários e pela equipe administrativa.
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
                "setores": setores_banco
            }
        )

@app.get("/dashboard")
def tela_dashboard(
    request: Request,
    busca: str | None = None,
    filtro_local: str | None = None,
    filtro_usuario: str | None = None,
    filtro_setor: str | None = None,
    ativo: bool | None = None,
    db: Session = Depends(get_db)
):
    """Mostra equipamentos ativos, com filtros, apenas para usuários administradores."""
    usuario_id = request.session.get("usuario_id")
    if not usuario_id or not usuario_ativo(request, db):
        return RedirectResponse(url="/login", status_code=303)
        
    is_admin = usuario_admin_ativo(request, db)
    if not is_admin:
        return RedirectResponse(url="/minha-area", status_code=303)
    
    query_equipamentos = db.query(models.Equipamento).filter(models.Equipamento.ativo == bool(True))

    if busca:
        query_equipamentos = query_equipamentos.filter(or_(
            models.Equipamento.nome.contains(busca),
            models.Equipamento.patrimonio.contains(busca),
            models.Equipamento.numero_serie.contains(busca)
            )
        )

    if filtro_local:
        if not filtro_local.isdecimal():
            raise HTTPException(status_code=400, detail="Filtro de unidade inválido.")
        query_equipamentos = query_equipamentos.filter(models.Equipamento.local_atual_id == int(filtro_local))
    if filtro_usuario:
        if not filtro_usuario.isdecimal():
            raise HTTPException(status_code=400, detail="Filtro de usuário inválido.")
        query_equipamentos = query_equipamentos.filter(models.Equipamento.responsavel_atual_id == int(filtro_usuario))
    if filtro_setor:
        if not filtro_setor.isdecimal():
            raise HTTPException(status_code=400, detail="Filtro de setor inválido.")
        query_equipamentos = query_equipamentos.filter(models.Equipamento.setor_atual_id == int(filtro_setor))

    equipamentos = query_equipamentos.all()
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
            "filtro_setor": filtro_setor
        }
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

    return templates.TemplateResponse(
        request= request,
        name="detalhes.html",
        context={
            "equipamento": equipamento
        }
    )

@app.delete("/equipamento/{equipamento_id}")
def deletar_equipamento(
    request: Request,
    equipamento_id: str,
    db: Session = Depends(get_db)
):
    """Desativa logicamente o equipamento, preservando o histórico no banco."""
    exigir_admin(request, db)
    equipamento_banco = db.query(models.Equipamento).filter(models.Equipamento.id == equipamento_id).first()
        
    if equipamento_banco is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado!")
    
    equipamento_banco.ativo = False
    db.commit()

    return {"mensagem": "Equipamento excluído"}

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

    equipamento_banco.nome = pacote.nome
    equipamento_banco.patrimonio = pacote.patrimonio
    equipamento_banco.numero_serie = pacote.numero_serie
    equipamento_banco.observacao = pacote.observacao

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
    request.session["usuario_id"] = usuario_autenticado.id
    request.session["usuario_nome"] = usuario_autenticado.nome
    request.session["admin"] = usuario_autenticado.admin
    if proxima and proxima.startswith("/") and not proxima.startswith("//") and "\\" not in proxima:
        return RedirectResponse(url=proxima, status_code=303)
    return RedirectResponse(url="/minha-area", status_code=303)


@app.get("/login-ti")
def tela_login_ti(request: Request):
    """Exibe o formulário de login administrativo por usuário e senha."""
    return templates.TemplateResponse(request=request, name="login_ti.html")

@app.post("/login-ti")
def validar_login_ti(
    request: Request,
    username: str = Form(...),
    senha: str = Form(...),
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
            context={"erro": "Credenciais inválidas ou acesso negado!"}
        )

    request.session["usuario_id"] = usuario_banco.id
    request.session["usuario_nome"] = usuario_banco.nome
    request.session["admin"] = usuario_banco.admin

    return RedirectResponse(url="/dashboard", status_code=303)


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
        }
    )

@app.get("/logout")
def sair(request: Request):
    """Encerra a sessão atual e redireciona para o login."""
    request.session.clear()
    
    return RedirectResponse(url="/login", status_code=303)
