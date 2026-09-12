from pydantic import BaseModel

class EquipamentoCriar(BaseModel):
    nome : str
    patrimonio : str | None = None
    numero_serie : str | None = None
    observacao : str | None = None

class UsuarioCriar(BaseModel):
    nome : str
    senha : str
    unidade : str
    setor_padrao : str | None = None

class LocalCriar(BaseModel):
    nome : str

class MovimentacaoCriar(BaseModel):
    equipamento_id : str
    responsavel_id : int | None = None
    local_id : int | None = None
    recebedor_externo : str | None = None
