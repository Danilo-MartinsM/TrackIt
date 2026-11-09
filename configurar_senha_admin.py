"""Define a senha administrativa de uma conta usando acesso local ao banco."""

from getpass import getpass

import bcrypt

import models
from database import SessionLocal


def main() -> None:
    """Define a credencial inicial quando um administrador ainda não tem senha.

    Execute por uma conta com acesso local ao banco. O comando não substitui
    senhas existentes e não mostra nem registra a senha digitada.
    """
    username = input("Usuário administrador: ").strip()
    senha = getpass("Nova senha administrativa (mínimo 8 caracteres): ")
    confirmacao = getpass("Repita a senha: ")
    # Aplique a mesma política mínima das rotas antes de consultar ou alterar o banco.
    if len(senha) < 8:
        raise SystemExit("A senha precisa ter pelo menos 8 caracteres.")
    if senha != confirmacao:
        raise SystemExit("As senhas não coincidem.")

    db = SessionLocal()
    try:
        # Exija conta ativa e administrativa para não habilitar usuários comuns
        # nem contas desativadas deliberadamente.
        usuario = (
            db.query(models.Usuario)
            .filter(
                models.Usuario.username == username,
                models.Usuario.admin.is_(True),
                models.Usuario.ativo.is_(True),
            )
            .first()
        )
        if usuario is None:
            raise SystemExit("Não encontrei uma conta administradora ativa com esse usuário.")
        if usuario.senha_admin:
            raise SystemExit(
                "Essa conta já tem senha administrativa definida; nenhuma alteração foi feita."
            )

        # Persista somente o hash bcrypt; a senha em texto não vai para o banco.
        usuario.senha_admin = bcrypt.hashpw(senha.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
        db.commit()
        print("Senha administrativa configurada.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
