"""Contratos e validações dos corpos recebidos pelas rotas da API."""

from pydantic import BaseModel, Field, field_validator

class EquipamentoCriar(BaseModel):
    """Contrato de criação: exige nome, localização e responsável iniciais válidos."""
    nome : str = Field(min_length=1, max_length=200)
    patrimonio : str | None = None
    numero_serie : str | None = None
    observacao : str | None = None
    responsavel_atual_id: int
    local_atual_id : int
    setor_atual_id : int | None = None

class UsuarioCriar(BaseModel):
    """Contrato da conta: PIN pessoal e senha administrativa separada se admin."""
    nome : str = Field(min_length=1, max_length=200)
    username : str
    pin : str = Field(pattern=r"^[0-9]{4}$")
    senha_admin : str | None = None
    local_id : int
    setor_id : int | None = None
    admin : bool = False
    supervisor: bool = False

class LocalCriar(BaseModel):
    """Contrato mínimo para incluir unidade que poderá receber equipamentos."""
    nome : str = Field(min_length=1, max_length=200)

class SetorCriar(BaseModel):
    """Contrato mínimo para incluir setor organizacional opcional."""
    nome : str = Field(min_length=1, max_length=200)

class MovimentacaoCriar(BaseModel):
    """Contrato comum às transferências internas e às entregas externas.

    IDs e tamanhos limitam a entrada antes das consultas ao banco. A rota ainda
    valida que o destino existe e que foi informado exatamente um recebedor.
    """
    equipamento_id : str = Field(min_length=36, max_length=36)
    local_id : int = Field(gt=0)
    setor_id : int | None = None
    responsavel_id : int | None = None
    recebedor_externo : str | None = None
    observacao: str | None = Field(default=None, max_length=2000)


class EquipamentoEditar(BaseModel):
    """Campos cadastrais; localização e responsável mudam apenas via transferência."""
    nome: str = Field(min_length=1, max_length=200)
    patrimonio: str | None = None
    numero_serie: str | None = None
    observacao: str | None = None

    @field_validator("nome", mode="before")
    @classmethod
    def remover_espacos_do_nome(cls, valor: str) -> str:
        """Impede salvar nome vazio ou composto somente por espaços."""
        return valor.strip()


class UsuarioAdminEditar(BaseModel):
    """Campos editáveis; o corpo nunca aceita PIN ou hashes de credenciais salvos."""
    nome: str
    username: str
    local_id: int
    setor_id: int | None = None
    admin: bool = False
    supervisor: bool = False
    pin: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    senha_admin: str | None = None


class NomeCadastroEditar(BaseModel):
    """Corpo comum às rotas administrativas de renomear unidade e setor."""
    nome: str


class AtivoAtualizar(BaseModel):
    """Estado explícito que ativa ou inativa um registro sem apagar seu histórico."""
    ativo: bool
