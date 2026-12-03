"""A foto de referência de um equipamento.

A foto de referência é como o equipamento é quando está bom: a placa, a
etiqueta, o estado que serve de comparação quando algo falha. Ela não é acervo
nem prova de um fato — é o retrato de referência do ativo, e por isso vive uma
só por equipamento.

O arquivo segue o mesmo caminho das evidências de manutenção: mesma conferência,
mesmo limite, mesmo armazenamento privado. O que fica guardado é apenas a
referência do objeto no bucket — nunca o arquivo em disco local nem um endereço
público. O acesso é gerado sob demanda, na hora em que a tela pede.

A foto de celular (HEIC/HEIF) é reconhecida pelo conteúdo e convertida para JPG
antes de ser guardada: o formato de origem nunca fica no armazenamento. O que
não passa da régua compartilhada não vira arquivo nem referência.
"""
from __future__ import annotations

import io
import uuid

from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone

from apps.core.arquivos import ler_conteudo
from apps.manutencoes import evidencias as evidencias_de_manutencao

# A foto de referência vive no mesmo espaço privado das evidências de manutenção.
# O nome da variável de ambiente é citado na recusa do provedor para que a falta
# dela não seja reportada com o nome do bucket de outro domínio.
NOME_DO_BUCKET = "MANUTENCOES_STORAGE_BUCKET"

# HEIC e HEIF usam o contêiner ISO do MP4 — ``ftyp`` no quinto byte — e se
# distinguem pela marca que vem depois. É o mesmo reconhecimento que as
# evidências de demanda já usam para a foto de celular.
MARCA_MP4 = b"ftyp"
POSICAO_MP4 = 4
MARCAS_HEIC = (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftyphevc")

# Como o HEIC vira JPG: no máximo 2000 px no lado maior e qualidade 85 — o
# suficiente para reconhecer o equipamento sem guardar a foto original do
# celular, que costuma ter vários megabytes.
LADO_MAXIMO_DA_FOTO = 2000
QUALIDADE_DO_JPG = 85


class ErroDeFotoReferencia(Exception):
    """A foto de referência não pode ser guardada. A mensagem é humana."""


# -- O arquivo ------------------------------------------------------------------


def tem_foto(equipamento) -> bool:
    """Diz se o equipamento tem uma foto de referência guardada."""
    return bool((getattr(equipamento, "foto_referencia_storage_key", "") or "").strip())


def validar_foto(arquivo) -> tuple[bytes, str, str]:
    """Confere a foto e devolve o conteúdo, o tipo real e a extensão.

    A régua é a das evidências de manutenção — mesma conferência de assinatura,
    mesmo limite. A foto de celular é convertida para JPG antes, porque é o JPG
    que vai para o bucket; o resto é recusado pela régua, com a frase dela.
    """
    if arquivo is None:
        raise ErroDeFotoReferencia("Escolha a foto de referência deste equipamento.")

    if _e_heic(ler_conteudo(arquivo)):
        arquivo = _empacotar_jpg(_converter_para_jpg(arquivo))

    try:
        return evidencias_de_manutencao.validar_foto(arquivo)
    except evidencias_de_manutencao.ErroDeEvidencia as erro:
        raise ErroDeFotoReferencia(str(erro)) from erro


def _e_heic(conteudo: bytes) -> bool:
    """Reconhece a foto de celular pela marca do contêiner, não pela extensão."""
    return conteudo[POSICAO_MP4 : POSICAO_MP4 + 8] in MARCAS_HEIC


def _converter_para_jpg(arquivo) -> bytes:
    """Abre a foto de celular, respeita a orientação e devolve o JPG.

    ``exif_transpose`` é aplicado antes de salvar, senão a foto aparece deitada
    depois da conversão. A falha na conversão vira recusa — não se guarda uma
    foto que não foi possível preparar.
    """
    try:
        import pillow_heif
        from PIL import Image, ImageOps

        pillow_heif.register_heif_opener()
        with Image.open(io.BytesIO(ler_conteudo(arquivo))) as imagem:
            imagem = ImageOps.exif_transpose(imagem)
            if imagem.mode not in ("RGB", "L"):
                imagem = imagem.convert("RGB")
            imagem.thumbnail((LADO_MAXIMO_DA_FOTO, LADO_MAXIMO_DA_FOTO))
            saida = io.BytesIO()
            imagem.save(saida, format="JPEG", quality=QUALIDADE_DO_JPG)
    except Exception as exc:
        raise ErroDeFotoReferencia(
            "Não consegui preparar esta foto. Envie uma foto em JPG, PNG ou WEBP."
        ) from exc
    return saida.getvalue()


def _empacotar_jpg(conteudo: bytes):
    """Devolve o JPG como um arquivo novo, do começo, para a régua conferir."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    return SimpleUploadedFile("foto-referencia.jpg", conteudo, content_type="image/jpeg")


# -- Onde o arquivo fica --------------------------------------------------------


def montar_chave(*, equipamento, extensao: str) -> str:
    """Caminho do objeto dentro do bucket privado.

    Um sufixo único por gravação: assim trocar a foto não sobrescreve a anterior
    — o objeto antigo continua no armazenamento —, e nenhum nome que a pessoa
    deu ao arquivo entra aqui.
    """
    return (
        f"cadastros/equipamentos/{equipamento.condominio_id}/{equipamento.pk}/"
        f"foto-referencia-{uuid.uuid4().hex}.{extensao}"
    )


def provedor():
    """O provedor no espaço privado das evidências de manutenção.

    O bucket é do domínio: sem a variável de ambiente definida, a operação é
    recusada — não existe queda silenciosa para disco local.
    """
    return evidencias_de_manutencao.provedor_das_evidencias()


def acesso_temporario(equipamento, *, validade_segundos: int | None = None) -> str | None:
    """Devolve um acesso curto ao arquivo, gerado na hora — nunca guardado.

    Sem foto, ou com o armazenamento fora do ar, a resposta é nada: a tela cai
    no ícone do tipo, e a ficha continua de pé.
    """
    chave = (getattr(equipamento, "foto_referencia_storage_key", "") or "").strip()
    if not chave:
        return None

    from django.conf import settings

    segundos = int(
        validade_segundos
        or getattr(settings, "MANUTENCOES_URL_ACESSO_SEGUNDOS", 60)
        or 60
    )
    try:
        return provedor().url_assinada(key=chave, validade_segundos=segundos)
    except (Exception, ImproperlyConfigured):
        return None


def endereco(equipamento) -> str:
    """O endereço temporário da foto, pronto para a tela — ou nada."""
    if equipamento is None or not tem_foto(equipamento):
        return ""
    return acesso_temporario(equipamento) or ""


# -- Guardar, trocar ------------------------------------------------------------


def definir_foto(*, equipamento, arquivo, usuario) -> None:
    """Guarda a foto de referência do equipamento, substituindo a que houver.

    O arquivo vai para o armazenamento antes de a referência existir no banco:
    uma falha de armazenamento não deixa o equipamento apontando para uma foto
    que não subiu. A foto anterior não é removida nem sobrescrita — a troca
    apenas passa a apontar para a nova, e a antiga continua guardada.
    """
    conteudo, mime, extensao = validar_foto(arquivo)
    chave = montar_chave(equipamento=equipamento, extensao=extensao)

    destino = provedor()
    destino.enviar(key=chave, conteudo=conteudo, content_type=mime)

    with transaction.atomic():
        equipamento.foto_referencia_storage_provider = destino.nome
        equipamento.foto_referencia_storage_bucket = destino.bucket
        equipamento.foto_referencia_storage_key = chave
        equipamento.foto_referencia_em = timezone.now()
        equipamento.foto_referencia_por = usuario
        equipamento.save(
            update_fields=[
                "foto_referencia_storage_provider",
                "foto_referencia_storage_bucket",
                "foto_referencia_storage_key",
                "foto_referencia_em",
                "foto_referencia_por",
                "atualizado_em",
            ]
        )


def remover_foto(*, equipamento) -> None:
    """Tira a foto de referência do equipamento.

    A referência é limpa mesmo quando o armazenamento recusa a remoção: a
    gestão não fica presa a uma foto que decidiu tirar, e o objeto pode ser
    recolhido depois.
    """
    chave = (getattr(equipamento, "foto_referencia_storage_key", "") or "").strip()
    if chave:
        try:
            provedor().remover(key=chave)
        except (Exception, ImproperlyConfigured):
            pass

    with transaction.atomic():
        equipamento.foto_referencia_storage_provider = ""
        equipamento.foto_referencia_storage_bucket = ""
        equipamento.foto_referencia_storage_key = ""
        equipamento.foto_referencia_em = None
        equipamento.foto_referencia_por = None
        equipamento.save(
            update_fields=[
                "foto_referencia_storage_provider",
                "foto_referencia_storage_bucket",
                "foto_referencia_storage_key",
                "foto_referencia_em",
                "foto_referencia_por",
                "atualizado_em",
            ]
        )


__all__ = [
    "ErroDeFotoReferencia",
    "acesso_temporario",
    "definir_foto",
    "endereco",
    "montar_chave",
    "provedor",
    "remover_foto",
    "tem_foto",
    "validar_foto",
]
