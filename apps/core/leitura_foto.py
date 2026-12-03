"""A foto lida pela IA local — o que ela mostra, a etapa e a comparação.

Anexar uma foto já basta para guardar a prova. Este módulo existe para o passo
seguinte: dizer, em linguagem simples, o que a foto mostra e sugerir a legenda e
a etapa (antes, durante, depois), para a pessoa só confirmar. Quando a manutenção
tem equipamento com foto de referência, ele compara o estado atual com o de
referência.

Três compromissos:

* **IA só local.** A foto tem o condomínio dentro dela: é proibido mandar a
  imagem para um serviço externo. A leitura só roda quando o endereço do Inspetor
  é a própria máquina ou a rede local (``ia_ligada``), pelo Ollama configurado em
  ``EITHRA_INSPETOR_*``.
* **nada de pessoa.** A IA é instruída a não descrever pessoas nem placas; se
  ainda assim vier, o texto é descartado aqui, antes de ser guardado.
* **falha não quebra nada.** Serviço desligado, fora do ar, demora acima do
  limite ou resposta ilegível: a evidência continua salva e a leitura fica
  pendente para o comando ``ler_fotos_pendentes``. Nada é levantado.
"""
from __future__ import annotations

import logging

from django.conf import settings

from apps.core import llm

logger = logging.getLogger(__name__)

# O tempo que a leitura pode demorar na própria requisição. Estourando, a
# evidência já está salva e a leitura fica pendente para o comando do Agendador.
TEMPO_LIMITE = 20.0

# As etapas que a IA pode sugerir. Fora destas, vale "indefinida".
ETAPAS = ("antes", "durante", "depois", "indefinida")
ETAPA_INDEFINIDA = "indefinida"
ETAPA_DEPOIS = "depois"

# Como a comparação com a referência é respondida. Sem referência, é
# "sem_referencia" — a IA não afirma parecença que não pôde observar.
COMPARACOES = ("sim", "nao", "sem_referencia")
SEM_REFERENCIA = "sem_referencia"

# O que nunca pode aparecer na descrição guardada: pessoa, rosto ou placa.
PALAVRAS_SENSIVEIS = ("pessoa", "placa", "rosto", "morador")

SISTEMA = (
    "Você lê a foto de uma manutenção ou ocorrência de condomínio e devolve o "
    "que ela mostra, em JSON. Responda apenas com um objeto JSON no formato "
    '{"descricao": "até 120 caracteres", '
    '"etapa": "antes|durante|depois|indefinida", '
    '"problemas_visiveis": ["até 3 itens curtos"], '
    '"parece_com_referencia": "sim|nao|sem_referencia", '
    '"observacao_referencia": "até 120 caracteres"}. '
    "Descreva só o que aparece na imagem — o equipamento, o local, o estado e o "
    "que está errado. NUNCA descreva pessoas, rostos, nomes nem placas de "
    "veículo. Se uma imagem de referência for enviada, compare e diga se o "
    "estado atual parece com ela; sem referência, use \"sem_referencia\"."
)


def _pedido(*, com_referencia: bool) -> str:
    """O texto que acompanha a imagem no pedido.

    A segunda imagem, quando existe, é a referência de como o equipamento deve
    estar. O pedido diz isso em uma linha — o resto do contrato está no sistema.
    """
    texto = "Leia a foto e devolva somente o JSON pedido."
    if com_referencia:
        texto += (
            " A segunda imagem é a referência de como o equipamento deve estar; "
            "compare e preencha \"parece_com_referencia\"."
        )
    return texto


def _sem_acento(texto: str) -> str:
    trocas = str.maketrans(
        "áàãâäéèêëíìîïóòõôöúùûüçÁÀÃÂÄÉÈÊËÍÌÎÏÓÒÕÔÖÚÙÛÜÇ",
        "aaaaaeeeeiiiiooooouuuucAAAAAEEEEIIIIOOOOOUUUUC",
    )
    return texto.translate(trocas).lower()


def _texto(valor, limite: int) -> str:
    """Uma linha limpa, com o limite em caracteres."""
    return " ".join(str(valor or "").split())[:limite]


def _descricao_segura(texto: str) -> str:
    """A descrição sem dado sensível: com pessoa ou placa, ela é descartada.

    A IA é instruída a não descrever pessoas nem placas; quando ainda assim o
    faz, o texto inteiro é jogado fora — melhor uma descrição a menos do que uma
    descrição com quem não deveria aparecer.
    """
    baixo = _sem_acento(texto)
    if any(palavra in baixo for palavra in PALAVRAS_SENSIVEIS):
        return ""
    return texto


def organizar(resposta) -> dict | None:
    """Confere e limpa o que a IA devolveu, no formato que a evidência guarda.

    Cada campo é validado contra o contrato: a etapa fora da lista vira
    ``indefinida``; a comparação fora da lista vira ``sem_referencia``; a
    descrição com pessoa ou placa é descartada. Nada é inventado aqui — só se
    aceita o que a resposta trouxe, já no formato certo.
    """
    if not isinstance(resposta, dict):
        return None

    etapa = str(resposta.get("etapa") or "").strip().lower()
    comparacao = str(resposta.get("parece_com_referencia") or "").strip().lower()

    problemas = resposta.get("problemas_visiveis")
    if not isinstance(problemas, list):
        problemas = []
    problemas_limpos = [texto for texto in (_texto(p, 120) for p in problemas) if texto][:3]

    return {
        "descricao": _descricao_segura(_texto(resposta.get("descricao"), 120)),
        "etapa": etapa if etapa in ETAPAS else ETAPA_INDEFINIDA,
        "problemas_visiveis": problemas_limpos,
        "parece_com_referencia": comparacao if comparacao in COMPARACOES else SEM_REFERENCIA,
        "observacao_referencia": _texto(resposta.get("observacao_referencia"), 120),
    }


def _configuracao() -> dict:
    """A configuração do Inspetor local, como o resto do sistema a lê."""
    return {
        "base_url": getattr(settings, "EITHRA_INSPETOR_BASE_URL", ""),
        "modelo": str(getattr(settings, "EITHRA_INSPETOR_MODEL", "") or "").strip(),
        "api_key": getattr(settings, "EITHRA_INSPETOR_API_KEY", ""),
        "timeout": TEMPO_LIMITE,
    }


def ler_foto(
    conteudo: bytes,
    mime: str,
    *,
    base_url: str,
    modelo: str,
    api_key: str = "",
    timeout: float | None = None,
    referencia: bytes | None = None,
    referencia_mime: str = "image/jpeg",
) -> dict | None:
    """Pede à IA local a leitura da foto. Sem IA local, devolve ``None``.

    O endereço só é aceito se for local: a imagem não sai da máquina. A chamada
    em si é do transporte comum, ``llm.pedir_json_para``; aqui só se decide se
    ela pode acontecer e se o que voltou cabe no contrato.
    """
    from apps.governanca.importacao import ia_ligada

    if not ia_ligada(base_url, modelo):
        return None

    imagens = [(conteudo, mime)]
    if referencia:
        imagens.append((referencia, referencia_mime))

    resposta = llm.pedir_json_para(
        sistema=SISTEMA,
        pedido=_pedido(com_referencia=bool(referencia)),
        base_url=base_url,
        modelo=modelo,
        api_key=api_key,
        timeout=timeout,
        imagens=imagens,
    )
    return organizar(resposta)


def ler_e_guardar(
    evidencia,
    *,
    provider,
    referencia: bytes | None = None,
    referencia_mime: str = "image/jpeg",
) -> bool:
    """Lê a foto de uma evidência e guarda o que a IA devolveu.

    Só age sobre foto ainda não lida: a leitura é proposta, e refazê-la apagaria
    a legenda que a pessoa já confirmou. Qualquer falha — arquivo fora do bucket,
    IA desligada, demora — termina em ``False``, sem tocar no registro: a
    evidência segue salva e a leitura fica pendente.
    """
    if not str(getattr(evidencia, "mime_type", "") or "").startswith("image/"):
        return False
    if evidencia.leitura_ia is not None:
        return False
    chave = getattr(evidencia, "storage_key", "")
    if not chave:
        return False

    try:
        conteudo = provider.baixar(key=chave)
    except Exception:
        logger.warning("Não foi possível ler a foto de uma evidência para a IA local.")
        return False

    resposta = ler_foto(
        conteudo,
        evidencia.mime_type,
        referencia=referencia,
        referencia_mime=referencia_mime,
        **_configuracao(),
    )
    if resposta is None:
        return False

    evidencia.leitura_ia = resposta
    evidencia.save(update_fields=["leitura_ia"])
    return True


# A ordem em que a etapa muda quando a pessoa toca o chip na tela: sem etapa →
# antes → durante → depois → sem etapa. Uma passada inteira cabe num toque só.
ORDEM_DAS_ETAPAS = (ETAPA_INDEFINIDA, "antes", "durante", ETAPA_DEPOIS)


def limpar_legenda(texto) -> str:
    """A legenda confirmada pela pessoa, numa linha e no limite do contrato."""
    return _texto(texto, 120)


def proxima_etapa(atual) -> str:
    """A etapa seguinte na ordem da tela, para o chip que a pessoa toca.

    Fora da lista, a etapa de partida é ``indefinida`` — que, tocada, vai para
    ``antes``. O ciclo nunca trava: sempre devolve uma etapa válida.
    """
    etapa = str(atual or "").strip().lower()
    if etapa not in ORDEM_DAS_ETAPAS:
        etapa = ETAPA_INDEFINIDA
    posicao = ORDEM_DAS_ETAPAS.index(etapa)
    return ORDEM_DAS_ETAPAS[(posicao + 1) % len(ORDEM_DAS_ETAPAS)]


def tem_etapa_depois(evidencias) -> bool:
    """Diz se alguma das evidências é uma foto com etapa "depois".

    Serve ao aviso do modal de conclusão: sem nenhuma foto do depois, a tela
    lembra que ela costuma fazer falta — sem bloquear quem conclui sem ela.
    """
    for evidencia in evidencias:
        leitura = getattr(evidencia, "leitura_ia", None) or {}
        if isinstance(leitura, dict) and leitura.get("etapa") == ETAPA_DEPOIS:
            return True
    return False


__all__ = [
    "ETAPA_DEPOIS",
    "ETAPA_INDEFINIDA",
    "ETAPAS",
    "TEMPO_LIMITE",
    "ler_e_guardar",
    "ler_foto",
    "limpar_legenda",
    "organizar",
    "proxima_etapa",
    "tem_etapa_depois",
]
