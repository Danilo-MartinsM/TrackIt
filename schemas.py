from pydantic import BaseModel

# -----------------------------------------------------------------------
# SCHEMAS (FILTROS DA API)
# Estas classes definem exatamente o que o FastAPI deve exigir e validar 
# quando o frontend enviar dados para o backend criar novos registros.
# -----------------------------------------------------------------------

class EquipamentoCriar(BaseModel):
    # Regra: Todo equipamento novo precisa de um nome e já deve nascer 
    # vinculado a um local físico na clínica (local_atual_id obrigatório).
    nome : str
    patrimonio : str | None = None
    numero_serie : str | None = None
    observacao : str | None = None
    responsavel_atual_id: int
    local_atual_id : int

class UsuarioCriar(BaseModel):
    # Cadastro de funcionários. O local é obrigatório, mas o setor é opcional 
    # (caso o funcionário atenda a clínica toda, por exemplo).
    nome : str
    username : str
    pin : str
    local_id : int
    setor_id : int | None = None
    admin : bool = False

class LocalCriar(BaseModel):
    # Cadastro simples para alimentar a tabela e padronizar as unidades.
    nome : str

class SetorCriar(BaseModel):
    # Cadastro simples para padronizar os setores em listas suspensas.
    nome : str

class MovimentacaoCriar(BaseModel):
    # O pacote principal que o meu JavaScript envia quando eu bipo o QR Code e clico em "Confirmar Transferência".
    # O equipamento e o destino (local_id) são obrigatórios para não perder a rastreabilidade.
    equipamento_id : str
    local_id : int
    setor_id : int | None = None
    responsavel_id : int | None = None
    recebedor_externo : str | None = None
    entregador_id : int
    observacao: str | None = None


class EquipamentoEditar(BaseModel):
    # Classe dedicada à edição manual da máquina.
    # Excluímos as chaves de local e responsável para forçar o usuário
    # a usar o botão de "Transferência" caso queira mover o ativo.
    nome: str
    patrimonio: str | None = None
    numero_serie: str | None = None
    observacao: str | None = None