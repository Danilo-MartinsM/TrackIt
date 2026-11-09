"""Limite de tentativas de login por endereço de origem."""

import math
import threading
import time
from collections import deque

from fastapi import Request

# O limite é por IP, e pessoas na mesma rede costumam compartilhar um único IP.
# Aumente o limite se erros legítimos de uma equipe bloquearem o escritório.
LIMITE_TENTATIVAS = 10
JANELA_SEGUNDOS = 15 * 60
MAXIMO_ENDERECOS = 10_000


class LimitadorTentativas:
    """Conta tentativas em janela deslizante, na memória de um único processo.

    A tentativa é reservada antes da verificação da credencial: assim, requisições
    simultâneas não escapam do limite, e um endereço bloqueado não consome bcrypt.
    Um login correto devolve a própria reserva com liberar().
    """

    def __init__(
        self,
        limite=LIMITE_TENTATIVAS,
        janela_segundos=JANELA_SEGUNDOS,
        relogio=time.monotonic,
        maximo_enderecos=MAXIMO_ENDERECOS,
    ):
        self._limite = limite
        self._janela = janela_segundos
        self._relogio = relogio
        self._maximo_enderecos = maximo_enderecos
        self._tentativas: dict[str, deque[float]] = {}
        self._trava = threading.Lock()

    def reservar(self, chave: str) -> int | None:
        """Registra uma tentativa ou devolve os segundos até a próxima ser aceita."""
        agora = self._relogio()
        with self._trava:
            tentativas = self._tentativas.get(chave)
            if tentativas is None:
                self._abrir_espaco(agora)
                tentativas = self._tentativas[chave] = deque()
            while tentativas and tentativas[0] <= agora - self._janela:
                tentativas.popleft()
            if len(tentativas) >= self._limite:
                return max(1, math.ceil(tentativas[0] + self._janela - agora))
            tentativas.append(agora)
            return None

    def liberar(self, chave: str) -> None:
        """Devolve a reserva mais recente depois de uma autenticação válida."""
        with self._trava:
            tentativas = self._tentativas.get(chave)
            if tentativas:
                tentativas.pop()

    def limpar(self) -> None:
        """Esquece todas as tentativas registradas."""
        with self._trava:
            self._tentativas.clear()

    def _abrir_espaco(self, agora: float) -> None:
        """Mantém a memória limitada mesmo sob tentativas vindas de muitos endereços."""
        if len(self._tentativas) < self._maximo_enderecos:
            return
        expiradas = [
            chave
            for chave, tentativas in self._tentativas.items()
            if not tentativas or tentativas[-1] <= agora - self._janela
        ]
        for chave in expiradas:
            del self._tentativas[chave]
        if len(self._tentativas) >= self._maximo_enderecos:
            del self._tentativas[next(iter(self._tentativas))]


# PIN e senha administrativa têm contagens separadas: errar o PIN não deve
# impedir o administrador de entrar pelo painel, nem o contrário.
limitador_login_pin = LimitadorTentativas()
limitador_login_admin = LimitadorTentativas()


def endereco_cliente(request: Request) -> str:
    """Devolve o IP de origem, já resolvido pelo uvicorn a partir do proxy."""
    return request.client.host if request.client else "desconhecido"


def mensagem_bloqueio(segundos: int) -> str:
    """Formata o aviso exibido na tela de login durante o bloqueio."""
    minutos = math.ceil(segundos / 60)
    unidade = "minuto" if minutos == 1 else "minutos"
    return f"Muitas tentativas incorretas. Tente novamente em {minutos} {unidade}."
