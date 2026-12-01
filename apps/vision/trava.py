"""A trava que impede duas checagens ao mesmo tempo.

A checagem roda a cada dez minutos pelo Agendador do Windows, mas nada garante
que a rodada anterior já terminou — um gravador lento pode segurar a vez. Duas
rodadas simultâneas dobrariam conexões ao DVR e contariam falhas em duplicidade.

A trava é um arquivo exclusivo: quem chega primeiro cria; quem chega depois
desiste. Se o processo morrer sem apagar o arquivo, a trava fica presa até
alguém removê-lo — o que é aceitável nesta fase e está dito no agendador.
"""
import os
import tempfile
from pathlib import Path

NOME_PADRAO = "eithra-vision-checagem.lock"


class TravaOcupada(Exception):
    """Já existe uma checagem do Vision em andamento."""


class Trava:
    """Trava por arquivo, usada como gerenciador de contexto."""

    def __init__(self, nome: str = NOME_PADRAO):
        self.caminho = Path(tempfile.gettempdir()) / nome

    def __enter__(self):
        try:
            descritor = os.open(
                self.caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY
            )
        except FileExistsError:
            raise TravaOcupada(
                "Já existe uma checagem do Eithra Vision em andamento."
            )
        os.write(descritor, str(os.getpid()).encode("ascii"))
        os.close(descritor)
        return self

    def __exit__(self, *excecao):
        try:
            self.caminho.unlink()
        except FileNotFoundError:
            pass
        return False
