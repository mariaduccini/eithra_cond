"""Higiene de segredo: nada com "usuario:senha" pode sair da memória.

A credencial da câmera só existe dentro da URL RTSP, montada em memória na hora
da leitura. Mas uma URL pode acabar num log, numa mensagem de erro ou numa
exceção de biblioteca — e aí a senha vaza. Por isso todo texto que atravessa a
fronteira do Vision (tela, log, exceção) passa por :func:`sem_credencial`, que
troca o trecho ``usuario:senha@`` por ``***@`` antes de qualquer registro.
"""
import re

# "usuario:senha@" logo depois das barras do endereço. A senha pode conter "@",
# então o trecho é tomado até o ÚLTIMO "@" do endereço (o host vem logo depois
# dele), sem atravessar a barra do caminho. Cobre rtsp:// e http://.
_SEGREDO_NA_URL = re.compile(r"(?<=//)([^/\s]*)(@[^/\s]*)")


def sem_credencial(texto: str) -> str:
    """Devolve o texto sem usuário e senha embutidos numa URL.

    É seguro chamar com qualquer texto, inclusive vazio: o que não parece uma
    URL com credencial volta exatamente como veio.

    A máscara alcança o **último** "@" do endereço, então uma senha que contenha
    "@" (ou só usuário, sem senha) também sai como ``***@`` — o que vem depois do
    último "@" é o host, e permanece.
    """
    return _SEGREDO_NA_URL.sub(r"***\2", texto or "")
