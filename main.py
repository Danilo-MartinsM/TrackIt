from fastapi import FastAPI, Depends, HTTPException, Request, Form
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_
from sqlalchemy.orm import Session
from datetime import datetime
import uuid
import qrcode
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from fastapi.responses import RedirectResponse

import models
import schemas
from database import engine, SessionLocal

# LIGAR SERVIDOR
# uvicorn main:app --host 0.0.0.0 --port 8000 --reload

# =====================================================================
# CONFIGURAÇÕES INICIAIS
# =====================================================================

# Configura o motor de templates HTML (Jinja2) apontando para a pasta 'templates'
templates = Jinja2Templates(directory="templates")

# Comando que lê o models.py e cria o banco de dados 'custodia.db' caso não exista
models.Base.metadata.create_all(bind=engine)

app = FastAPI()

app.mount("/qrcodes", StaticFiles(directory="qrcodes"), name="qrcodes")
app.add_middleware(SessionMiddleware, secret_key="XFz5R4qdvzpldKJdWhhcjOKOIX19f8xa")

import bcrypt

def gerar_hash(senha_plana: str) -> str:
    # 1. O bcrypt precisa que o texto seja convertido para 'bytes' (encode)
    senha_bytes = senha_plana.encode('utf-8')
    # 2. Gera o "sal" aleatório
    salt = bcrypt.gensalt()
    # 3. Cria o hash criptografado
    hash_bytes = bcrypt.hashpw(senha_bytes, salt)
    # 4. Devolve como texto normal (decode) para salvar no banco
    return hash_bytes.decode('utf-8')

def verificar_senha(senha_plana: str, senha_criptografada: str) -> bool:
    # Converte tanto a tentativa quanto o hash do banco para bytes
    senha_bytes = senha_plana.encode('utf-8')
    hash_bytes = senha_criptografada.encode('utf-8')
    # O bcrypt compara e diz se é verdadeiro ou falso
    return bcrypt.checkpw(senha_bytes, hash_bytes)

# Dependência que abre e fecha a conexão com o banco de dados a cada requisição
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# =====================================================================
# ROTAS DE CADASTRO BASE (CADASTROS SIMPLES)
# =====================================================================

@app.post("/usuarios")
def criar_usuario(pacote: schemas.UsuarioCriar, db: Session = Depends(get_db)):
    # 1. Converte o pacote Pydantic em um dicionário Python
    dados_usuario = pacote.model_dump()
    
    # 2. Sobrescreve o PIN normal (1234) pelo PIN Criptografado ($2b$12...)
    dados_usuario["pin"] = gerar_hash(pacote.pin)
    
    # 3. Salva no banco desempacotando o dicionário corrigido
    novo_usuario = models.Usuario(**dados_usuario)
    
    db.add(novo_usuario)
    db.commit()
    db.refresh(novo_usuario)
    return novo_usuario

@app.post("/locais")
def criar_local(pacote: schemas.LocalCriar, db: Session = Depends(get_db)):
    novo_local = models.Local(**pacote.model_dump())
    db.add(novo_local)
    db.commit()
    db.refresh(novo_local)
    return novo_local

@app.post("/setores")
def criar_setor(pacote: schemas.SetorCriar, db: Session = Depends(get_db)):
    novo_setor = models.Setor(**pacote.model_dump())
    db.add(novo_setor)
    db.commit()
    db.refresh(novo_setor)
    return novo_setor

# =====================================================================
# ROTA DE EQUIPAMENTOS (COM GERAÇÃO DE QR CODE)
# =====================================================================

@app.post("/equipamentos")
def criar_equipamento(pacote: schemas.EquipamentoCriar, 
                      db: Session = Depends(get_db)
                    ):
    # 1. Gera um UUID único para o equipamento (segurança contra IDs sequenciais)
    novo_id = str(uuid.uuid4())

    # 2. Geração do QR Code físico
    # OBS: Em produção na clínica, alterar '192.168.100.16:8000 | 192.168.24.191:8080' pelo IP do servidor na rede local
    url_etiqueta = f"http://192.168.100.16:8000/bipar/{novo_id}"

    # 1. Configurando a "receita" do QR Code para ser leve
    qr = qrcode.QRCode(
        version=1, # 1 é o menor tamanho de matriz possível. Ele aumenta sozinho se a URL for muito grande.
        error_correction=qrcode.constants.ERROR_CORRECT_L, # "L" (Low) permite ler com até 7% de dano. Deixa a imagem mais limpa e leve.
        box_size=6, # AQUI ESTÁ A MÁGICA! O padrão é 10. Reduzindo para 4, a imagem fica muito menor em pixels.
        border=2, # O padrão é 4. Uma borda de 2 já é suficiente para a câmera ler bem.
    )

    # 2. Injetando a URL
    qr.add_data(url_etiqueta)
    qr.make(fit=True)

    # 3. Criando e salvando a imagem final otimizada
    imagem_qr = qr.make_image(fill_color="black", back_color="white")
    imagem_qr.save(f"qrcodes/{novo_id}.png")
    
    # 3. Salva o equipamento no banco de dados com seu ID gerado e o local inicial
    novo_equipamento = models.Equipamento(id=novo_id, **pacote.model_dump())
    db.add(novo_equipamento)
    db.commit()
    db.refresh(novo_equipamento)

    return novo_equipamento

# =====================================================================
# ROTA PRINCIPAL: REGISTRO DE MOVIMENTAÇÃO (TRANSFERÊNCIA)
# =====================================================================

@app.post("/movimentacoes")
def registrar_movimentacao(pacote: schemas.MovimentacaoCriar, 
                           request: Request,
                           db: Session = Depends(get_db)
                        ):
    # Se os dois estiverem vazios, bloqueia a requisição!
    if pacote.responsavel_id is None and (pacote.recebedor_externo is None or pacote.recebedor_externo.strip() == ""):
        raise HTTPException(status_code=400, detail="É obrigatório informar o Responsável Interno OU o Recebedor Externo.")
    
    # 1. Captura o timestamp do momento exato da transferência
    agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    usuario_logado = request.session.get("usuario_id")

    # 2. Cria o registro estático no Histórico (Log imutável)
    novo_historico = models.HistoricoMovimentacao(**pacote.model_dump(), data_hora=agora, entregador_id = usuario_logado)
    db.add(novo_historico)

    # 3. Busca o equipamento para atualizar a "foto de momento" dele
    equipamento_banco = db.query(models.Equipamento).filter(models.Equipamento.id == pacote.equipamento_id).first()

    if equipamento_banco is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado!")

    # 4. Atualiza os dados de rastreio atuais do equipamento
    equipamento_banco.local_atual_id = pacote.local_id
    equipamento_banco.setor_atual_id = pacote.setor_id # <-- (CORRIGIDO AQUI DE 'setor' PARA 'setor_atual_id')
    equipamento_banco.responsavel_atual_id = pacote.responsavel_id
    equipamento_banco.recebedor_externo = pacote.recebedor_externo

    # 5. Commit único: salva tanto o histórico quanto a atualização do equipamento
    db.commit()

    return {"mensagem": "Movimentação registrada com sucesso!", "data": agora}

# =====================================================================
# ROTA FRONTEND: INTERFACE DO CELULAR (BIPAR)
# =====================================================================

@app.get("/bipar/{equipamento_id}")
def tela_bipar(
    equipamento_id: str, 
    request: Request, 
    db: Session = Depends(get_db)
):

    usuario_id = request.session.get("usuario_id")
    if not usuario_id:
        caminho_tentado = request.url.path
        return RedirectResponse(url=f"/login?proxima={caminho_tentado}", status_code=303)
        
    # 1. Busca os dados do equipamento para exibir o nome na tela
    equipamento_banco = db.query(models.Equipamento).filter(models.Equipamento.id == equipamento_id).first()
    
    if equipamento_banco is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado!")

    # 2. Busca todas as opções do sistema para preencher os menus suspensos (selects)
    usuarios_banco = db.query(models.Usuario).all()
    locais_banco = db.query(models.Local).all()
    setores_banco = db.query(models.Setor).all()
    
    # 3. Renderiza e envia o HTML preenchido com os dados do banco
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

# =====================================================================
# ROTA ADMINISTRATIVA: DASHBOARD WEB
# =====================================================================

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
    # 1. Verifica se a pessoa tem a pulseira de login
    usuario_id = request.session.get("usuario_id")
    if not usuario_id:
        # Se não tem, manda para a tela de login da clínica
        return RedirectResponse(url="/login", status_code=303)
        
    # 2. Verifica se a pulseira dela é da cor de TI (Admin)
    is_admin = request.session.get("admin")
    if not is_admin:
        # Se ela fez login mas não é admin, manda pra área dela
        return RedirectResponse(url="/minha-area", status_code=303)
    
    # 1. Montamos a base da busca (sem o .all() ainda)
    query_equipamentos = db.query(models.Equipamento).filter(models.Equipamento.ativo == bool(True))

    # 2. Se a variável 'busca' tiver algum texto, adicionamos o filtro de nome
    if busca:
        query_equipamentos = query_equipamentos.filter(or_(
            models.Equipamento.nome.contains(busca),
            models.Equipamento.patrimonio.contains(busca),
            models.Equipamento.numero_serie.contains(busca)
            )
        )

    if filtro_local:
        query_equipamentos = query_equipamentos.filter(models.Equipamento.local_atual_id == int(filtro_local))
    if filtro_usuario:
        query_equipamentos = query_equipamentos.filter(models.Equipamento.responsavel_atual_id == int(filtro_usuario))
    if filtro_setor:
        query_equipamentos = query_equipamentos.filter(models.Equipamento.setor_atual_id == int(filtro_setor))

    equipamentos = query_equipamentos.all()
    locais = db.query(models.Local).all()
    usuarios = db.query(models.Usuario).all()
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


# =====================================================================
# ROTA ADMINISTRATIVA: GERENCIAR EQUIPAMENTO
# =====================================================================

@app.get("/equipamento/{equipamento_id}")
def tela_detalhes(
    request: Request,
    equipamento_id: str,
    db: Session = Depends(get_db)
):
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
    equipamento_id: str,
    db: Session = Depends(get_db)
):
    equipamento_banco = db.query(models.Equipamento).filter(models.Equipamento.id == equipamento_id).first()
        
    if equipamento_banco is None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado!")
    
    equipamento_banco.ativo = False
    db.commit()

    return {"mensagem": "Equipamento excluído"}

@app.put("/equipamento/{equipamento_id}")
def atualizar_equipamento(
    equipamento_id: str,
    pacote: schemas.EquipamentoEditar,
    db: Session = Depends(get_db)
):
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
    pin: str = Form(...),
    proxima: str | None = Form(None),
    db: Session = Depends(get_db)
):
    usuarios = db.query(models.Usuario).all()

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
        "erro": "Usuário ou senha incorretos!"
    }
    )
    # 1. Entregando a Pulseira VIP (Gravando no Cookie)
    request.session["usuario_id"] = usuario_autenticado.id
    # DESAFIO A: Guarde também o "usuario_nome" e a flag "admin" usando a mesma lógica acima.
    request.session["usuario_nome"] = usuario_autenticado.nome
    request.session["admin"] = usuario_autenticado.admin
    # 2. A Porta Certa
    if proxima:
        return RedirectResponse(url=proxima, status_code=303)
    # DESAFIO B: Crie um if/else checando o "usuario_banco.is_admin".
    if usuario_autenticado.admin == True:
         return RedirectResponse(url="/dashboard", status_code=303)
    else:
        return RedirectResponse(url="/minha-area", status_code=303)
    # Se for verdadeiro (TI), retorne: RedirectResponse(url="/dashboard", status_code=303)
    # Se for falso (Funcionário), retorne: RedirectResponse(url="/minha-area", status_code=303)


@app.get("/login-ti")
def tela_login_ti(request: Request):
    return templates.TemplateResponse(request=request, name="login_ti.html")

@app.post("/login-ti")
def validar_login_ti(
    request: Request,
    username: str = Form(...),
    senha: str = Form(...),
    db: Session = Depends(get_db)
):
    # 1. Busca o usuário pelo username direto no banco
    usuario_banco = db.query(models.Usuario).filter(models.Usuario.username == username).first()

    # 2. Verifica se a senha forte bate com o "pin" salvo no banco (já criptografado)
    senha_valida = False
    if usuario_banco:
        senha_valida = verificar_senha(senha, usuario_banco.pin)

    # DESAFIO: Escreva a lógica do IF abaixo.
    # Nós queremos dar ERRO se: o usuario_banco não existir, OU a senha_valida for falsa, OU o usuario_banco.admin for falso.
    if usuario_banco is None or senha_valida is False or usuario_banco.admin is False:
        return templates.TemplateResponse(
            request=request,
            name="login_ti.html",
            context={"erro": "Credenciais inválidas ou acesso negado!"}
        )

    # 3. Entregando a Pulseira VIP do TI
    request.session["usuario_id"] = usuario_banco.id
    request.session["usuario_nome"] = usuario_banco.nome
    request.session["admin"] = usuario_banco.admin

    return RedirectResponse(url="/dashboard", status_code=303)


@app.get("/minha-area")
def tela_minha_area(request: Request, db: Session = Depends(get_db)):
    
    # 1. Verifica se a pessoa tem a pulseira de login (qualquer um logado pode entrar aqui)
    usuario_id = request.session.get("usuario_id")
    if not usuario_id:
        return RedirectResponse(url="/login", status_code=303)
        
    # DESAFIO: Escreva a query que busca os equipamentos.
    # Regras: O equipamento precisa estar ATIVO (True) E o responsavel_atual_id precisa ser igual ao usuario_id da sessão.
    meus_equipamentos = db.query(models.Equipamento).filter(
        models.Equipamento.ativo == True,
        models.Equipamento.responsavel_atual_id == usuario_id
    ).all()
    
    return templates.TemplateResponse(
        request=request,
        name="minha_area.html",
        context={
            "equipamentos": meus_equipamentos,
            # Passamos o nome para a tela para dar um "Olá, Fulano!"
            "nome_usuario": request.session.get("usuario_nome") 
        }
    )

@app.get("/logout")
def sair(request: Request):
    # Limpa todos os dados da sessão
    request.session.clear()
    
    # Manda o usuário de volta para a tela do PIN
    return RedirectResponse(url="/login", status_code=303)