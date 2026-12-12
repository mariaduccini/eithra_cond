"""O print do WhatsApp ou o e-mail do morador: a leitura vira proposta.

O morador manda um print da conversa ou um e-mail pedindo uma visita, uma
entrega, uma liberação ou um código. A portaria não digita isso de novo: a
leitura propõe os campos e quem está no balcão confere e confirma.

Só a IA local participa. Print e e-mail de morador trazem nome de gente, e
mandá-los para fora é proibido; a mesma trava que a portaria já usa para a fala
vale aqui. Sem IA local configurada, ``ler`` devolve ``None`` e a tela mostra o
print com o formulário vazio, para preencher à mão.

Nada é gravado neste módulo: a leitura é proposta, e a confirmação é de quem
opera. Quem faz a chamada é sempre ``llm.pedir_json_para`` — apontada para o
endereço local —, e nunca ``llm.pedir_json``, que usaria a IA externa.
"""
from __future__ import annotations

from datetime import datetime

from django.utils.dateparse import parse_date

# O contrato da leitura, como o modelo local deve responder. Campos sem
# informação ficam vazios: o modelo não inventa o que o print não disse.
SISTEMA = (
    "Você lê um print de conversa de WhatsApp ou um e-mail de um morador para a portaria "
    "de um condomínio e devolve SÓ um JSON: {\"tipo\": \"visita|entrega|liberacao|codigo\", "
    "\"unidade\": \"\", \"nome\": \"\", \"empresa\": \"\", \"data\": \"AAAA-MM-DD\", "
    "\"hora_inicio\": \"HH:MM\", \"hora_fim\": \"HH:MM\", \"dias_semana\": [0-6], "
    "\"instrucao\": \"sobe|interfonar|whatsapp\", \"codigo\": \"\", \"quem_autorizou\": \"\"}. "
    "Campos sem informação ficam vazios. Não invente."
)

# O que a tela aceita como tipo e como instrução. O resto é descartado.
TIPOS = frozenset({"visita", "entrega", "liberacao", "codigo"})
INSTRUCOES = frozenset({"sobe", "interfonar", "whatsapp"})


def ler(conteudo: bytes | None, mime: str = "", texto: str = "") -> dict | None:
    """Pede à IA local a leitura do print ou do e-mail. Sem IA local, ``None``.

    ``conteudo`` é o print, quando veio imagem; ``texto`` é o e-mail colado.
    Os dois podem vir juntos, e o texto vira o pedido que acompanha a imagem.
    """
    from django.conf import settings

    from apps.core import llm
    from apps.governanca.importacao import ia_ligada

    base = getattr(settings, "EITHRA_INSPETOR_BASE_URL", "")
    modelo = getattr(settings, "EITHRA_INSPETOR_MODEL", "")
    if not ia_ligada(base, modelo):
        return None

    resposta = llm.pedir_json_para(
        sistema=SISTEMA,
        pedido=texto or "Leia a imagem.",
        base_url=base,
        modelo=modelo,
        api_key=getattr(settings, "EITHRA_INSPETOR_API_KEY", ""),
        timeout=getattr(settings, "EITHRA_INSPETOR_TIMEOUT_DOCUMENTO", None) or 60,
        imagens=[(conteudo, mime)] if conteudo else None,
    )
    return resposta if isinstance(resposta, dict) else None


def normalizar(dados, condominio) -> dict:
    """Organiza o que a IA devolveu no que o formulário da portaria usa.

    A unidade vem como texto ("302") e vira a unidade do condomínio quando
    existe. Data e hora inválidas viram vazio, os dias ficam só entre 0 e 6, e
    a instrução fora do combinado volta a "interfonar" — o padrão seguro, que
    faz a portaria interfonar em vez de deixar subir sozinho.
    """
    dados = dados or {}
    unidade = _unidade_do_texto(dados.get("unidade"), condominio)
    return {
        "tipo": _do_conjunto(dados.get("tipo"), TIPOS),
        "unidade": unidade.identificador if unidade else _texto(dados.get("unidade")),
        "unidade_pk": unidade.pk if unidade else "",
        "nome": _texto(dados.get("nome"))[:180],
        "empresa": _texto(dados.get("empresa"))[:180],
        "data": _data(dados.get("data")),
        "hora_inicio": _hora(dados.get("hora_inicio")),
        "hora_fim": _hora(dados.get("hora_fim")),
        "dias_semana": _dias(dados.get("dias_semana")),
        "instrucao": _do_conjunto(dados.get("instrucao"), INSTRUCOES) or "interfonar",
        "codigo": _texto(dados.get("codigo"))[:10],
        "quem_autorizou": _texto(dados.get("quem_autorizou"))[:180],
    }


def _texto(valor) -> str:
    return " ".join(str(valor or "").split())


def _do_conjunto(valor, conjunto: frozenset[str]) -> str:
    texto = _texto(valor).lower()
    return texto if texto in conjunto else ""


def _unidade_do_texto(valor, condominio):
    """A unidade do condomínio que o texto nomeia, ou nada."""
    from apps.comunidade.models import Unidade

    texto = _texto(valor)
    if not texto or condominio is None:
        return None
    unidades = Unidade.objects.do_condominio(condominio).ativas()
    return (
        unidades.filter(identificador__iexact=texto).first()
        or unidades.buscar(texto).first()
    )


def _data(valor) -> str:
    texto = _texto(valor)
    if not texto:
        return ""
    data = parse_date(texto)
    return data.isoformat() if data else ""


def _hora(valor) -> str:
    texto = _texto(valor)
    if not texto:
        return ""
    for formato in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(texto, formato).strftime("%H:%M")
        except ValueError:
            continue
    return ""


def _dias(valor) -> list[int]:
    if not isinstance(valor, list):
        return []
    dias = set()
    for item in valor:
        try:
            dia = int(item)
        except (TypeError, ValueError):
            continue
        if 0 <= dia <= 6:
            dias.add(dia)
    return sorted(dias)
