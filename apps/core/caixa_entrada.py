"""Os anexos que chegam por e-mail: guardar, classificar por regras.

Esta é a camada que faz o arquivo da mensagem virar algo que a gestão consegue
ver. Ela responde a uma pergunta só:

    Que arquivo é este, e onde ele fica guardado com segurança?

O que ela **não** faz, de propósito: não decide o destino do arquivo, não cria
compra, não anexa em manutenção nem em documento, não chama nenhuma IA. Nesta
fase, tudo o que chega aparece para a gestão confirmar — nada vai para o lugar
sozinho.

Três compromissos:

* **nada vaza**: o anexo é gravado no armazenamento privado, sob uma chave
  montada só com identificadores — nunca com o nome que o remetente deu, que
  pode carregar dado pessoal;
* **o arquivo bancário (CNAB) só é guardado**: ele é reconhecido pelo nome e
  recebe o rótulo certo, mas não é aberto, não é lido por OCR e não é enviado a
  nenhuma IA. É a mesma regra de privacidade que vale para o resto do sistema;
* **o mesmo binário entra uma vez só**: o SHA-256 reconhece o arquivo repetido e
  o segundo registro reaproveita o que já existe, em vez de duplicar.

A classificação é determinística — extensão, tipo declarado e palavras do nome.
Ela sugere o destino e nunca decide nada; quem confirma é a gestão.
"""
from __future__ import annotations

import logging

from django.conf import settings

from apps.core import gmail
from apps.core.arquivos import calcular_hash
from apps.core.constants import TipoDeAnexo
from apps.core.models import AnexoRecebido
from apps.core.storage import obter_provider
from apps.core.texto import normalizar

logger = logging.getLogger(__name__)


# Extensão de arquivo que o domínio conhece. A extensão é indício, não verdade:
# serve para reconhecer o tipo provável e nunca para decidir o conteúdo.
_EXTENSOES_DE_IMAGEM = {"jpg", "jpeg", "png", "webp", "heic", "heif", "gif", "tif", "tiff", "bmp"}
_EXTENSOES_DE_PLANILHA = {"xls", "xlsx", "csv", "ods", "xlsm"}

# O arquivo bancário: extensões usadas pelos bancos para o CNAB. Ele é
# reconhecido só para ser guardado — nunca aberto, lido nem enviado à IA.
_EXTENSOES_BANCARIAS = {"rem", "ret", "cnab", "cnb", "pag", "crt", "febraban"}

# Palavras do nome que sugerem o tipo. A ordem decide o empate: o mais específico
# vem antes, e o arquivo bancário vem primeiro de todos para nunca ser confundido
# com comprovante ou relatório.
_PALAVRAS_POR_TIPO: tuple[tuple[str, tuple[str, ...]], ...] = (
    (TipoDeAnexo.ARQUIVO_BANCARIO, ("cnab", "febraban", "arquivo remessa", "arquivo retorno")),
    (TipoDeAnexo.NOTA_FISCAL, ("nota fiscal", "nota_fiscal", "nf-e", "nfe", "nfse", "danfe", "fiscal")),
    (TipoDeAnexo.BOLETO, ("boleto", "fatura", "cobranca", "duplicata")),
    (
        TipoDeAnexo.COMPROVANTE,
        ("comprovante", "comprov", "recibo", "pagamento", "pix", "transferencia", "deposito"),
    ),
    (TipoDeAnexo.CONTRATO, ("contrato", "aditivo", "apolice", "garantia")),
    (TipoDeAnexo.LAUDO, ("laudo", "art ", "avcb", "certificado", "inspecao", "vistoria")),
    (TipoDeAnexo.RELATORIO, ("relatorio", "relat", "report", "medicao", "planilha de medicao")),
)

# A extensão resolve o empate quando o nome não diz nada.
_TIPO_POR_EXTENSAO = {
    "pdf": TipoDeAnexo.OUTRO,
    "xml": TipoDeAnexo.NOTA_FISCAL,
}


class ErroDeAnexo(Exception):
    """Falha controlada ao guardar um anexo. A mensagem é para a gestão."""


# ---------------------------------------------------------------------------
# Classificação por regras
# ---------------------------------------------------------------------------


def classificar(nome: str, mime_type: str = "") -> str:
    """O tipo provável do anexo, pelo nome, extensão e tipo declarado.

    É uma sugestão para a tela — nunca uma decisão. O nome é lido em minúsculas
    e sem acento, para que "Relatório" e "relatorio" caiam na mesma regra.
    """
    lido = normalizar(nome or "")
    extensao = _extensao(nome)

    for tipo, palavras in _PALAVRAS_POR_TIPO:
        if tipo == TipoDeAnexo.ARQUIVO_BANCARIO and extensao in _EXTENSOES_BANCARIAS:
            return TipoDeAnexo.ARQUIVO_BANCARIO
        if any(palavra in lido for palavra in palavras):
            return tipo

    if extensao in _EXTENSOES_BANCARIAS:
        return TipoDeAnexo.ARQUIVO_BANCARIO
    if extensao in _EXTENSOES_DE_PLANILHA:
        return TipoDeAnexo.PLANILHA
    if extensao in _EXTENSOES_DE_IMAGEM:
        return TipoDeAnexo.IMAGEM
    if extensao in _TIPO_POR_EXTENSAO:
        return _TIPO_POR_EXTENSAO[extensao]
    if (mime_type or "").lower().startswith("image/"):
        return TipoDeAnexo.IMAGEM
    return TipoDeAnexo.OUTRO


def e_arquivo_bancario(tipo: str) -> bool:
    """Se o tipo é o arquivo bancário — o que só se guarda, nunca se lê."""
    return tipo == TipoDeAnexo.ARQUIVO_BANCARIO


# Para onde cada tipo de anexo costuma ir. É sugestão para a tela, nunca decisão:
# quem confirma o destino é a gestão. O arquivo bancário não vai para lugar
# nenhum — só é guardado.
DESTINO_SUGERIDO_POR_TIPO = {
    TipoDeAnexo.NOTA_FISCAL: "Compra",
    TipoDeAnexo.BOLETO: "Compra",
    TipoDeAnexo.COMPROVANTE: "Manutenção ou demanda",
    TipoDeAnexo.RELATORIO: "Manutenção ou demanda",
    TipoDeAnexo.CONTRATO: "Documentos",
    TipoDeAnexo.LAUDO: "Documentos",
    TipoDeAnexo.ARQUIVO_BANCARIO: "Somente guardado",
}


def destino_sugerido(tipo: str) -> str:
    """O destino provável de um anexo pelo tipo — vazio quando não há palpite."""
    return DESTINO_SUGERIDO_POR_TIPO.get(tipo, "")


# ---------------------------------------------------------------------------
# Guardar
# ---------------------------------------------------------------------------


def limite_do_anexo() -> int:
    """Tamanho máximo aceito para um anexo, em bytes. Zero desliga a checagem."""
    return int(getattr(settings, "CAIXA_ENTRADA_MAX_ANEXO_BYTES", 0) or 0)


def provedor_dos_anexos():
    """O provedor no bucket privado das anexos recebidos.

    No desenvolvimento, o mesmo contrato é atendido pelo disco da aplicação; em
    produção, o bucket remoto. O domínio não sabe qual dos dois está ativo.
    """
    return obter_provider(
        bucket=getattr(settings, "CAIXA_ENTRADA_STORAGE_BUCKET", ""),
        nome_do_bucket="CAIXA_ENTRADA_STORAGE_BUCKET",
    )


def guardar_anexos(*, item, mensagem, provedor, storage=None) -> list[AnexoRecebido]:
    """Guarda, em ordem, os anexos de uma mensagem lida do e-mail.

    A falha de um anexo não derruba os demais: um arquivo que não pôde ser
    guardado fica de fora e o resto segue. O item da fila existe sem ele — a
    leitura da mensagem não depende do anexo.
    """
    anexos = tuple(getattr(mensagem, "anexos", ()) or ())
    if not anexos:
        return []

    guardados: list[AnexoRecebido] = []
    for anexo in anexos:
        guardado = _guardar_um(
            item=item, mensagem=mensagem, anexo=anexo, provedor=provedor, storage=storage
        )
        if guardado is not None:
            guardados.append(guardado)
    return guardados


def _guardar_um(*, item, mensagem, anexo, provedor, storage):
    """Baixa e guarda um anexo, ou devolve ``None`` quando não há o que guardar.

    Devolve ``None`` — sem subir erro — quando o anexo está vazio, passa do
    limite, já existe pelo mesmo SHA-256 ou o armazenamento recusou. A fila deve
    sobreviver a qualquer um desses casos.
    """
    nome = (getattr(anexo, "nome", "") or "").strip()
    attachment_id = (getattr(anexo, "attachment_id", "") or "").strip()
    if not attachment_id:
        return None

    try:
        conteudo = provedor.baixar_anexo(mensagem.message_id, attachment_id)
    except gmail.ErroGmail:
        logger.warning("Item %s: um anexo não pôde ser baixado.", item.pk)
        return None

    if not conteudo:
        return None

    limite = limite_do_anexo()
    if limite and len(conteudo) > limite:
        logger.info("Item %s: um anexo passou do limite e ficou de fora.", item.pk)
        return None

    sha256 = calcular_hash(conteudo)
    if AnexoRecebido.objects.filter(
        condominio_id=item.condominio_id, sha256=sha256
    ).exists():
        # O mesmo binário já entrou por este condomínio: não se duplica.
        return None

    tipo = classificar(nome, getattr(anexo, "mime_type", ""))
    mime_type = (getattr(anexo, "mime_type", "") or "").strip()[:120]
    extensao = _extensao(nome) or _extensao_do_mime(mime_type) or "bin"

    anexo_guardado = AnexoRecebido(
        item=item,
        condominio_id=item.condominio_id,
        nome_original=nome,
        tipo=tipo,
        mime_type=mime_type,
        tamanho_bytes=len(conteudo),
        sha256=sha256,
        guardado_apenas=e_arquivo_bancario(tipo),
        storage_provider="",
        storage_bucket="",
        storage_key=_chave(item=item, sha256=sha256, extensao=extensao),
    )

    try:
        provider = storage if storage is not None else provedor_dos_anexos()
        provider.enviar(
            key=anexo_guardado.storage_key,
            conteudo=conteudo,
            content_type=mime_type or "application/octet-stream",
        )
    except Exception as erro:  # a fila segue mesmo sem este anexo
        logger.warning("Item %s: o anexo não foi guardado (%s).", item.pk, type(erro).__name__)
        return None

    anexo_guardado.storage_provider = provider.nome
    anexo_guardado.storage_bucket = getattr(provider, "bucket", "") or ""
    anexo_guardado.full_clean()
    anexo_guardado.save()
    return anexo_guardado


# ---------------------------------------------------------------------------
# Apoio
# ---------------------------------------------------------------------------


def _chave(*, item, sha256: str, extensao: str) -> str:
    """O caminho do objeto no bucket, montado só com identificadores.

    Não carrega o nome que o remetente deu — esse pode trazer dado pessoal — nem
    depende do navegador. O SHA-256 torna a chave estável para o mesmo arquivo.
    """
    return f"caixa-de-entrada/{item.condominio_id}/{sha256}.{extensao}"


def _extensao(nome: str) -> str:
    """A extensão do nome, em minúsculas e só com o que é seguro."""
    if "." not in (nome or ""):
        return ""
    bruta = nome.rsplit(".", 1)[-1].strip().lower()
    return "".join(caractere for caractere in bruta if caractere.isalnum())[:10]


def _extensao_do_mime(mime_type: str) -> str:
    """A extensão provável a partir do tipo declarado, quando o nome não tem."""
    tipo = (mime_type or "").split(";")[0].strip().lower()
    return {
        "application/pdf": "pdf",
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/webp": "webp",
        "image/heic": "heic",
        "application/xml": "xml",
        "text/xml": "xml",
        "text/csv": "csv",
    }.get(tipo, "")


__all__ = [
    "ErroDeAnexo",
    "classificar",
    "destino_sugerido",
    "e_arquivo_bancario",
    "guardar_anexos",
    "limite_do_anexo",
    "provedor_dos_anexos",
]
