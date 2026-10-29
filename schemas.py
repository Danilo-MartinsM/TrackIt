from pydantic import BaseModel

class EquipamentoCriar(BaseModel):
    """Campos aceitos ao cadastrar equipamento; nome e local inicial são obrigatórios."""
    nome : str
    patrimonio : str | None = None
    numero_serie : str | None = None
    observacao : str | None = None
    responsavel_atual_id: int
    local_atual_id : int
    setor_atual_id : int | None = None

class UsuarioCriar(BaseModel):
    """Dados de conta: PIN para uso pessoal e senha_admin exclusiva para contas admin."""
    nome : str
    username : str
    pin : str
    senha_admin : str | None = None
    local_id : int
    setor_id : int | None = None
    admin : bool = False

class LocalCriar(BaseModel):
    """Dados necessários para cadastrar uma unidade/local."""
    nome : str

class SetorCriar(BaseModel):
    """Dados necessários para cadastrar um setor."""
    nome : str

class MovimentacaoCriar(BaseModel):
    """Dados enviados para solicitar transferência interna ou registrar saída externa.

    A API exige um equipamento e um local de destino. A regra de que deve existir
    um recebedor interno ou externo é validada pela rota de movimentações.
    """
    equipamento_id : str
    local_id : int
    setor_id : int | None = None
    responsavel_id : int | None = None
    recebedor_externo : str | None = None
    observacao: str | None = None


class EquipamentoEditar(BaseModel):
    """Campos editáveis sem dados de custódia, que mudam apenas por transferência."""
    nome: str
    patrimonio: str | None = None
    numero_serie: str | None = None
    observacao: str | None = None


class UsuarioAdminEditar(BaseModel):
    """Campos que um administrador pode editar sem receber hashes salvos."""
    nome: str
    username: str
    local_id: int
    setor_id: int | None = None
    admin: bool = False
    pin: str | None = None
    senha_admin: str | None = None


class NomeCadastroEditar(BaseModel):
    """Nome atualizado de uma unidade ou setor."""
    nome: str


class AtivoAtualizar(BaseModel):
    """Novo estado de ativação usado para desativar ou reativar um cadastro."""
    ativo: bool
