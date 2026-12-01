"""Higiene de segredo: nada com "usuario:senha" pode sair da memória.

A credencial da câmera só existe dentro da URL RTSP, montada em memória na hora
da leitura. Mas uma URL pode acabar num log, numa mensagem de erro ou numa
exceção de biblioteca — e aí a senha vaza. Por isso todo texto que atravessa a
fronteira do Vision (tela, log, exceção) passa por :func:`sem_credencial`, que
troca o trecho ``usuario:senha@`` por ``***@`` antes de qualquer registro.
"""
import re

# "usuario:senha@" logo depois das barras do endereço. Cobre rtsp:// e http://.
_SEGREDO_NA_URL = re.compile(r"(?<=//)[^/@\s]+:[^/@\s]*@")


def sem_credencial(texto: str) -> str:
    """Devolve o texto sem usuário e senha embutidos numa URL.

    É seguro chamar com qualquer texto, inclusive vazio: o que não parece uma
    URL com credencial volta exatamente como veio.
    """
    return _SEGREDO_NA_URL.sub("***@", texto or "")
