"""Log do Vision: o que aconteceu, sem deixar a credencial escapar.

Um log é fácil de esquecer em algum canto e vazar o que não devia. Aqui toda
linha passa por :func:`apps.vision.seguranca.sem_credencial` antes de sair — se
um endereço com usuário e senha entrar por engano, sai como ``***@``. O log
guarda o fato, nunca a imagem e nunca o segredo.
"""
import logging

from .seguranca import sem_credencial

_logger = logging.getLogger("eithra.vision")


def registrar(evento: str, *, nivel: int = logging.INFO, **campos) -> None:
    """Escreve uma linha de log com campos nomeados, já sem credencial.

    Os campos saem ordenados por nome — o log fica estável e fácil de ler.
    """
    partes = [
        f"{chave}={sem_credencial(str(valor))}" for chave, valor in sorted(campos.items())
    ]
    _logger.log(nivel, "%s %s", evento, " ".join(partes))


__all__ = ["registrar"]
