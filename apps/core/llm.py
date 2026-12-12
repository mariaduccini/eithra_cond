"""Leitura semântica do relato, quando houver com quem contar.

O Eithra lê o que está escrito com regras próprias — e isso já basta para
registrar uma demanda. Este módulo existe para o que as palavras exatas não
alcançam: a cena descrita sem o nome técnico, o equipamento chamado pelo jeito
de falar e não pelo nome do cadastro.

Três compromissos, nesta ordem:

* **nada é obrigatório.** Sem credencial configurada, ``disponivel()`` responde
  que não, e o sistema segue determinístico: nenhuma tela quebra e nenhum
  registro fica pela metade por causa disso.
* **nada é afirmado aqui.** O serviço devolve uma proposta; conferir se ela
  cabe no vocabulário do domínio e no cadastro do condomínio é de quem chama,
  não deste módulo.
* **nada vaza.** A credencial vive no ambiente e nunca entra em log; o que se
  registra é o tipo de falha, jamais o conteúdo enviado ou recebido.

Este módulo é transporte e nada mais: monta a chamada, devolve o objeto JSON e
desaparece. Quem lê o relato é ``apps/demandas/interpretacao.py``.
"""
from __future__ import annotations

import base64
import json
import logging
import urllib.error
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)

# Uma segunda tentativa, e só ela: o tempo esgotado é a falha mais provável de
# uma leitura que já respondeu, e insistir uma vez custa pouco. Insistir mais do
# que isso seguraria quem espera — e não é assim que as outras falhas se
# resolvem.
TENTATIVAS = 2


class RecusaDaLeitura(Exception):
    """O serviço recusou o pedido, com o motivo curto que ele mesmo informou.

    Carrega apenas o código HTTP e a frase de erro do serviço — como o nome do
    modelo que não existe. Nunca o conteúdo enviado nem a credencial. Existe
    para quem quer mostrar o motivo: por padrão o transporte segue devolvendo
    ``None`` e a recusa não sobe.
    """

    def __init__(self, status: int, mensagem: str = ""):
        self.status = status
        self.mensagem = mensagem.strip()
        super().__init__(
            f"HTTP {status}: {self.mensagem}" if self.mensagem else f"HTTP {status}"
        )


def disponivel() -> bool:
    """Se há um serviço de leitura configurado para consultar.

    Sem chave ou sem modelo não há leitura semântica — e não há erro nisso: é
    o estado normal de um ambiente que ainda não contratou o serviço.
    """
    return bool(
        getattr(settings, "EITHRA_LLM_API_KEY", "").strip()
        and getattr(settings, "EITHRA_LLM_MODEL", "").strip()
    )


def _endereco(base: str | None = None) -> str:
    """O endereço da chamada de conversa, a partir da base informada.

    O endereço é o mesmo formato usado pela API de chat da OpenAI, o que
    mantém a escolha de provedor fora do código: trocar de serviço é trocar
    a variável de ambiente. Sem base informada, vale a da leitura semântica
    configurada; quem precisa de outro serviço — o Ollama local do Inspetor,
    por exemplo — passa o endereço dele.
    """
    if base is None:
        base = getattr(settings, "EITHRA_LLM_BASE_URL", "")
    base = (base or "").strip()
    return f"{base.rstrip('/')}/chat/completions"


def pedir_json(
    *, sistema: str, pedido: str, modulo: str = "", condominio=None
) -> dict | None:
    """Pede uma leitura ao serviço e devolve o objeto JSON, ou ``None``.

    Qualquer coisa que dê errado — falta de configuração, serviço fora do ar,
    demora acima do limite, resposta ilegível — termina em ``None`` e uma linha
    de log com o tipo da falha. Nada é levantado: quem chama já sabe o que
    fazer sem esta resposta, e uma sugestão a menos nunca pode impedir o
    registro de uma demanda.

    A demora acima do limite é a única falha que vale repetir: o serviço
    respondeu da outra vez, então insistir uma vez costuma resolver. As demais
    — recusa HTTP, credencial, resposta ilegível — não melhoram por
    repetição, e repetir só seguraria quem está esperando.

    Antes de falar com o serviço, procura o mesmo pedido no cache: a resposta
    já paga não é cobrada de novo. Quando é preciso chamar, a resposta fica
    guardada e a chamada entra no contador — com o módulo e o condomínio
    informados, e sem guardar o texto. Só a leitura de texto usa este caminho;
    áudio nunca entra no cache.
    """
    if not disponivel():
        return None

    from apps.core import economia

    modelo = settings.EITHRA_LLM_MODEL
    chave = economia.chave_do_pedido(pedido, modelo)
    guardada = economia.ler_do_cache(chave)
    if guardada is not None:
        return guardada

    resposta = _pedir(
        sistema=sistema,
        pedido=pedido,
        base_url=getattr(settings, "EITHRA_LLM_BASE_URL", ""),
        modelo=modelo,
        api_key=settings.EITHRA_LLM_API_KEY,
        timeout=getattr(settings, "EITHRA_LLM_TIMEOUT", 6.0),
    )
    if resposta is not None:
        economia.guardar_no_cache(chave, modelo, resposta)
        economia.registrar_uso(
            tipo="texto",
            modulo=modulo,
            condominio=condominio,
            caracteres=len(pedido or ""),
        )
    return resposta


def pedir_json_para(
    *,
    sistema: str,
    pedido: str,
    base_url: str,
    modelo: str,
    api_key: str = "",
    timeout: float | None = None,
    imagens: list[tuple[bytes, str]] | None = None,
    detalhar_recusa: bool = False,
) -> dict | None:
    """Pede JSON a um serviço informado, sem depender da leitura semântica.

    É o mesmo transporte de ``pedir_json`` — a mesma montagem, o mesmo cuidado
    de não vazar segredo em log, a mesma tolerância a falha —, mas apontando
    para um endereço e um modelo escolhidos por quem chama. Existe para o que
    roda à parte, como o resumo do Inspetor no Ollama local.

    ``imagens`` são pares (bytes, mime) que vão junto do pedido para um modelo
    de visão — a foto que se quer ler, e às vezes a referência para comparar.
    Nada mais muda: quem só tem texto continua chamando sem elas.

    Sem modelo não há o que pedir, e a resposta é ``None`` — como na leitura
    semântica, isso não é erro, é o estado de um recurso ainda não ligado.

    ``detalhar_recusa`` é para quem precisa mostrar o motivo ao usuário: com
    ele ligado, uma recusa do serviço sobe como ``RecusaDaLeitura`` em vez de
    virar ``None``. Desligado — o padrão —, tudo continua igual.
    """
    if not str(modelo or "").strip():
        return None

    return _pedir(
        sistema=sistema,
        pedido=pedido,
        base_url=base_url,
        modelo=modelo,
        api_key=api_key,
        timeout=timeout,
        imagens=imagens,
        detalhar_recusa=detalhar_recusa,
    )


def _pedir(
    *,
    sistema: str,
    pedido: str,
    base_url: str,
    modelo: str,
    api_key: str,
    timeout: float | None,
    imagens: list[tuple[bytes, str]] | None = None,
    detalhar_recusa: bool = False,
) -> dict | None:
    """Uma leitura, com uma segunda tentativa só quando o tempo esgotou."""
    for tentativa in range(1, TENTATIVAS + 1):
        try:
            return _uma_leitura(
                sistema=sistema,
                pedido=pedido,
                base_url=base_url,
                modelo=modelo,
                api_key=api_key,
                timeout=timeout,
                imagens=imagens,
            )
        except TimeoutError as falha:
            logger.warning(
                "Leitura semântica demorou demais (tentativa %s de %s, %s).",
                tentativa,
                TENTATIVAS,
                type(falha).__name__,
            )
        except RecusaDaLeitura as recusa:
            logger.warning("Leitura semântica recusada (HTTP %s).", recusa.status)
            if detalhar_recusa:
                raise
            return None

    return None


def _uma_leitura(
    *,
    sistema: str,
    pedido: str,
    base_url: str | None = None,
    modelo: str | None = None,
    api_key: str | None = None,
    timeout: float | None = None,
    imagens: list[tuple[bytes, str]] | None = None,
) -> dict | None:
    """Uma tentativa: monta o pedido, conversa com o serviço, devolve o objeto.

    Devolve ``None`` quando a falha não melhora por insistência. O tempo
    esgotado é a exceção: sobe intacto, porque repetir é decisão de quem
    chamou — e esta camada não decide duas vezes.
    """
    if modelo is None:
        modelo = settings.EITHRA_LLM_MODEL
    if api_key is None:
        api_key = settings.EITHRA_LLM_API_KEY
    if timeout is None:
        timeout = getattr(settings, "EITHRA_LLM_TIMEOUT", 6.0)

    corpo = {
        "model": modelo,
        # O ``temperature`` não vai no pedido de propósito: alguns modelos
        # recusam o parâmetro — e um valor fixo recusaria a leitura inteira por
        # causa de um detalhe que não é do domínio. Sem o campo, a resposta sai
        # no padrão de quem responde, e o determinismo que importa continua
        # vindo do próprio pedido.
        "messages": [
            {"role": "system", "content": sistema},
            {"role": "user", "content": _conteudo_do_pedido(pedido, imagens)},
        ],
    }
    requisicao = urllib.request.Request(
        _endereco(base_url),
        data=json.dumps(corpo).encode("utf-8"),
        headers={
            # A credencial sai daqui e não é registrada em nenhum lugar.
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(requisicao, timeout=timeout) as resposta:
            carga = json.loads(resposta.read().decode("utf-8"))
    except urllib.error.HTTPError as falha:
        # O corpo de erro costuma trazer só a explicação da recusa — como o
        # nome do modelo que não existe. Lê-se apenas essa frase; o resto, que
        # pode conter o que foi enviado, fica fora.
        raise RecusaDaLeitura(falha.code, _mensagem_da_recusa(falha))
    except TimeoutError:
        # Repetir é decisão de quem chamou; aqui a falha sobe intacta.
        raise
    except Exception as falha:  # rede fora, resposta ilegível
        logger.warning("Leitura semântica indisponível (%s).", type(falha).__name__)
        return None

    return _objeto_da_resposta(carga)


def _mensagem_da_recusa(falha: urllib.error.HTTPError) -> str:
    """A frase curta que o serviço deu sobre a recusa — e só ela.

    Segue o formato de erro da API de chat (``{"error": {"message": "..."}}``),
    que é o mesmo do Ollama local. O que não estiver nesse campo não entra: o
    corpo inteiro pode conter o texto enviado, e ele não é registrado.
    """
    try:
        corpo = json.loads(falha.read().decode("utf-8", "replace"))
    except Exception:
        return ""
    erro = corpo.get("error") if isinstance(corpo, dict) else None
    if isinstance(erro, dict):
        mensagem = erro.get("message")
    elif isinstance(erro, str):
        mensagem = erro
    else:
        mensagem = ""
    return " ".join(str(mensagem or "").split())[:200]


def _conteudo_do_pedido(
    pedido: str, imagens: list[tuple[bytes, str]] | None
):
    """O conteúdo do pedido: só texto, ou texto com as imagens anexadas.

    A API de chat aceita o texto como uma string simples; com imagens, o
    conteúdo vira a lista de partes que a visão espera — o texto e cada imagem
    como um dado embutido. Sem imagens nada muda, e o pedido continua sendo a
    string de sempre.
    """
    if not imagens:
        return pedido
    partes: list[dict] = [{"type": "text", "text": pedido}]
    for dados, mime in imagens:
        partes.append(
            {
                "type": "image_url",
                "image_url": {"url": _data_url(dados, mime)},
            }
        )
    return partes


def _data_url(dados: bytes, mime: str) -> str:
    """A imagem como dado embutido, no formato que a visão entende."""
    mime = (mime or "image/jpeg").strip() or "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(dados).decode('ascii')}"


def _objeto_da_resposta(carga) -> dict | None:
    """O objeto JSON que veio dentro da resposta, se veio algum.

    O conteúdo é procurado entre a primeira chave e a última: alguns serviços
    embrulham o JSON em texto ou em bloco de código, e recusar por causa disso
    seria perder uma leitura boa por um detalhe de formatação.
    """
    try:
        conteudo = carga["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        logger.warning("Leitura semântica devolveu resposta fora do formato esperado.")
        return None
    if not isinstance(conteudo, str):
        return None

    inicio, fim = conteudo.find("{"), conteudo.rfind("}")
    if inicio < 0 or fim <= inicio:
        logger.warning("Leitura semântica devolveu resposta sem JSON.")
        return None
    try:
        objeto = json.loads(conteudo[inicio : fim + 1])
    except json.JSONDecodeError:
        logger.warning("Leitura semântica devolveu JSON ilegível.")
        return None
    return objeto if isinstance(objeto, dict) else None
