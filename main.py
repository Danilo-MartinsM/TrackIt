from fastapi import FastAPI, Depends, HTTPException
import models
from database import engine, SessionLocal
import uuid
from sqlalchemy.orm import Session
import schemas
from datetime import datetime
import qrcode

# LIGAR SERVIDOR
#python -m uvicorn main:app --reload

# Esta é a linha mágica que lê o models.py e cria o arquivo do banco de dados!
models.Base.metadata.create_all(bind=engine)

app = FastAPI()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

@app.post("/equipamentos")
def criar_equipamento(pacote: schemas.EquipamentoCriar, db: Session = Depends(get_db)):
    # 1. Geramos o ID seguro (UUID) transformando-o em texto (str)
    novo_id = str(uuid.uuid4())

    # --- NOVO BLOCO DO QR CODE ---
    # 1. Montamos a URL que o celular vai ler. 
    # (Depois trocaremos 127.0.0.1 pelo IP local do servidor na clínica)
    url_etiqueta = f"http://127.0.0.1:8000/bipar/{novo_id}"
    
    # 2. Mandamos a biblioteca desenhar o QR Code
    imagem_qr = qrcode.make(url_etiqueta)
    
    # 3. Salvamos a imagem na pasta com o nome sendo o próprio ID
    imagem_qr.save(f"qrcodes/{novo_id}.png")
    # -----------------------------
    
    # 2. Montamos o objeto que vai para o banco de dados.
    # O **pacote.model_dump() pega tudo que o usuário enviou (nome, patrimonio...) e desempacota aqui.
    novo_equipamento = models.Equipamento(id=novo_id, **pacote.model_dump())
    
    # 3. Agora é com você! Salve no banco usando a sessão 'db'
    # SUA VEZ: Adicione o novo_equipamento na sessão
    db.add(novo_equipamento)
    
    # SUA VEZ: Faça o commit para gravar de verdade no arquivo custodia.db
    db.commit()
    # SUA VEZ: Faça o refresh no novo_equipamento para atualizar os dados
    db.refresh(novo_equipamento)

    # 4. Retorne o equipamento recém-criado
    return novo_equipamento

@app.post("/usuarios")
def criar_usuario(pacote: schemas.UsuarioCriar, db: Session = Depends(get_db)):
    novo_usuario = models.Usuario(**pacote.model_dump())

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

@app.post("/movimentacoes")
def registrar_movimentacao(pacote: schemas.MovimentacaoCriar, db: Session = Depends(get_db)):
    
    # 1. Pegamos a data e hora exata do servidor neste segundo
    agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    # 2. Criamos o registro de Histórico
    # Desempacotamos o pacote e injetamos a data_hora que acabamos de gerar
    novo_historico = models.HistoricoMovimentacao(**pacote.model_dump(), data_hora=agora)
    db.add(novo_historico)

    # 3. Precisamos achar o equipamento no banco para atualizar o status dele
    # Esta linha é nova! Ela faz um "SELECT * FROM equipamentos WHERE id = pacote.equipamento_id"
    equipamento_banco = db.query(models.Equipamento).filter(models.Equipamento.id == pacote.equipamento_id).first()

    # Se o equipamento não existir, paramos tudo e avisamos o usuário (tratamento de erro)
    if equipamento_banco == None:
        raise HTTPException(status_code=404, detail="Equipamento não encontrado!")

    # 4. Atualizamos o presente (Sua Vez!)
    # Altere as propriedades do equipamento_banco usando os dados que vieram no 'pacote'
    equipamento_banco.local_atual_id = pacote.local_id
    # SUA VEZ: Atualize o responsavel_atual_id do equipamento_banco com o responsavel_id do pacote
    equipamento_banco.responsavel_atual_id = pacote.responsavel_id
    # SUA VEZ: Atualize o recebedor_externo do equipamento_banco com o recebedor_externo do pacote
    equipamento_banco.recebedor_externo = pacote.recebedor_externo

    # 5. O Grande Final: Um único commit salva o histórico e a alteração do equipamento de uma vez!
    db.commit()

    return {"mensagem": "Movimentação registrada com sucesso!", "data": agora}