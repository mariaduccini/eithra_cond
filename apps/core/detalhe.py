"""Pedaços que as telas de detalhe dividem: o que falta e há quanto tempo parou."""
from django.utils import timezone

# A partir de quantos dias sem novidade um item aberto vira faixa de atenção.
DIAS_PARA_PARADA = 3


def lista_por_extenso(nomes) -> str:
    """'a', 'a e b', 'a, b e c' — em minúsculas, como se diz."""
    nomes = [nome.lower() for nome in nomes if nome]
    if not nomes:
        return ""
    if len(nomes) == 1:
        return nomes[0]
    return ", ".join(nomes[:-1]) + " e " + nomes[-1]


def faltam_dos_dados(dados) -> str:
    """Os rótulos vazios de uma lista de dados, por extenso."""
    return lista_por_extenso(item["rotulo"] for item in dados if item.get("vazio"))


def dias_parado(ultimo_momento, agora=None):
    """Quantos dias inteiros desde o último fato; None sem fato."""
    if ultimo_momento is None:
        return None
    agora = agora or timezone.now()
    return max((agora - ultimo_momento).days, 0)


def frase_de_parada(dias) -> str:
    """A frase da faixa de atenção, ou vazio quando ainda não parou."""
    if dias is None or dias < DIAS_PARA_PARADA:
        return ""
    return f"Parada há {dias} dias: ninguém registrou novidade."


def destaque_da_linha(*tons, encerrada=False) -> str:
    """O tom mais forte entre os sinais de uma linha de lista.

    A lista pinta a borda da linha com um único tom: vermelho quando algum
    sinal está em perigo (atrasado, urgente), âmbar quando algum pede atenção
    (vence hoje, prioridade alta, parado). Linha encerrada não chama o olho.
    """
    if encerrada:
        return ""
    if "danger" in tons:
        return "danger"
    if "warning" in tons:
        return "warning"
    return ""
