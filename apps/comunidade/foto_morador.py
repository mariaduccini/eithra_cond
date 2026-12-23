"""A foto do morador para a portaria.

A foto existe para a guarita reconhecer quem mora ali — pequena, ao lado do
nome, na busca da portaria. Ela é um retrato de identificação, não acervo, e
por isso vive uma só por pessoa.

Dois compromissos, e nenhum deles é opcional:

* **só com a autorização do morador.** A portaria só vê a foto quando o próprio
  morador autorizou o uso dela na guarita (``Pessoa.foto_autorizada_portaria``).
  Sem a marca, a foto não aparece nem para a portaria — a gestão continua vendo
  no cadastro, mas a guarita não.
* **preparada antes de guardar.** A imagem é redimensionada para 600 px no lado
  maior e regravada sem metadados (EXIF): a foto de celular do morador não leva
  para o armazenamento a localização nem a data de origem.

Aqui fica apenas a referência do objeto; o arquivo vai para o mesmo
armazenamento privado das demais imagens de pessoa, e o acesso é temporário,
gerado na hora — nunca uma URL pública guardada.
"""
from __future__ import annotations

import io
import uuid

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction

from apps.core.arquivos import ler_conteudo
from apps.core.imagem import validar_imagem
from apps.core.storage import ErroDeStorage, obter_provider

# A foto de identificação usa o mesmo espaço privado das demais fotos de pessoa.
NOME_DO_BUCKET = "EITHRA_AVATAR_BUCKET"

# O lado maior, em pixels, da foto guardada. É retrato para reconhecer de perto,
# não para ampliar: 600 px bastam e mantêm o arquivo pequeno.
LADO_MAXIMO_DA_FOTO = 600
QUALIDADE_DO_JPG = 85


class ErroDeFotoDoMorador(Exception):
    """A foto do morador não pode ser guardada. A mensagem é para a gestão."""


# -- O arquivo ------------------------------------------------------------------


def limite_da_foto() -> int:
    """Tamanho máximo aceito para a foto, em bytes."""
    return int(getattr(settings, "EITHRA_AVATAR_MAX_BYTES", 0) or 0)


def tem_foto(pessoa) -> bool:
    """Diz se há uma foto guardada para esta pessoa."""
    return bool((getattr(pessoa, "foto_storage_key", "") or "").strip())


def validar_foto(arquivo) -> tuple[bytes, str, str]:
    """Confere a imagem e devolve o conteúdo preparado, o tipo e a extensão.

    A régua de aceitação é a mesma de toda imagem do sistema
    (``apps/core/imagem.py``). O que é próprio desta foto é o preparo: ela sai
    daqui redimensionada e sem metadados, sempre em JPG — o que for guardado já
    é o arquivo final.
    """
    conteudo, _mime, _extensao = validar_imagem(
        arquivo,
        limite_em_bytes=limite_da_foto(),
        erro=ErroDeFotoDoMorador,
        sem_arquivo="Escolha a foto deste morador.",
        assunto="foto",
    )
    return _preparar(conteudo), "image/jpeg", "jpg"


def _preparar(conteudo: bytes) -> bytes:
    """Reduz para 600 px no lado maior e regrava sem metadados.

    ``exif_transpose`` é aplicado antes de salvar para a foto não aparecer
    deitada. A regravação não repassa o EXIF: o JPEG sai limpo, sem a
    localização nem a data da foto original.
    """
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(conteudo)) as imagem:
            imagem = ImageOps.exif_transpose(imagem)
            if imagem.mode not in ("RGB", "L"):
                imagem = imagem.convert("RGB")
            imagem.thumbnail((LADO_MAXIMO_DA_FOTO, LADO_MAXIMO_DA_FOTO))
            saida = io.BytesIO()
            imagem.save(saida, format="JPEG", quality=QUALIDADE_DO_JPG)
    except Exception as exc:
        raise ErroDeFotoDoMorador(
            "Não consegui preparar esta foto. Envie uma foto JPG, PNG ou WEBP."
        ) from exc
    return saida.getvalue()


# -- Onde o arquivo fica --------------------------------------------------------


def montar_chave(*, pessoa, extensao: str) -> str:
    """Caminho do objeto dentro do bucket privado.

    Um sufixo único por gravação: trocar a foto não sobrescreve a anterior, e
    nenhum nome que a pessoa deu ao arquivo entra aqui.
    """
    return (
        f"moradores/{pessoa.condominio_id}/{pessoa.pk}/"
        f"foto-{uuid.uuid4().hex}.{extensao}"
    )


def _provedor():
    """O provedor do bucket privado, ou a recusa citando a variável certa."""
    return obter_provider(
        bucket=(getattr(settings, NOME_DO_BUCKET, "") or ""),
        nome_do_bucket=NOME_DO_BUCKET,
    )


def acesso_temporario(pessoa, *, validade_segundos: int | None = None) -> str | None:
    """Devolve um acesso curto à foto, gerado na hora — nunca guardado.

    Sem foto, ou com o armazenamento fora do ar, a resposta é nada: a tela
    continua legível e a portaria não trava por causa de uma imagem.
    """
    chave = (getattr(pessoa, "foto_storage_key", "") or "").strip()
    if not chave:
        return None

    segundos = int(
        validade_segundos
        or getattr(settings, "BALANCOS_URL_ACESSO_SEGUNDOS", 60)
        or 60
    )
    try:
        return _provedor().url_assinada(key=chave, validade_segundos=segundos)
    except (ErroDeStorage, ImproperlyConfigured):
        return None


def endereco_da_gestao(pessoa) -> str:
    """O endereço temporário da foto para o cadastro da gestão — ou nada."""
    if pessoa is None or not tem_foto(pessoa):
        return ""
    return acesso_temporario(pessoa) or ""


def endereco_da_portaria(pessoa) -> str:
    """O endereço temporário da foto para a portaria — só se autorizada.

    É a única porta pela qual a portaria alcança a foto: sem a autorização do
    morador, a resposta é nada, e nada é o que a guarita recebe.
    """
    if pessoa is None or not getattr(pessoa, "foto_autorizada_portaria", False):
        return ""
    if not tem_foto(pessoa):
        return ""
    return acesso_temporario(pessoa) or ""


# -- Guardar, trocar, tirar -----------------------------------------------------


def definir_foto(*, pessoa, arquivo) -> None:
    """Guarda a foto do morador, substituindo a que houver.

    O arquivo vai para o armazenamento antes de a referência existir no banco:
    uma falha de armazenamento não deixa a pessoa apontando para uma foto que
    não subiu. A foto anterior não é removida — a troca apenas passa a apontar
    para a nova —, e o objeto antigo pode ser recolhido depois.
    """
    conteudo, mime, extensao = validar_foto(arquivo)
    chave = montar_chave(pessoa=pessoa, extensao=extensao)

    destino = _provedor()
    destino.enviar(key=chave, conteudo=conteudo, content_type=mime)

    with transaction.atomic():
        pessoa.foto_storage_provider = destino.nome
        pessoa.foto_storage_bucket = destino.bucket
        pessoa.foto_storage_key = chave
        pessoa.save(
            update_fields=[
                "foto_storage_provider",
                "foto_storage_bucket",
                "foto_storage_key",
                "atualizado_em",
            ]
        )


def remover_foto(*, pessoa) -> None:
    """Tira a foto do morador.

    A referência é limpa mesmo quando o armazenamento recusa a remoção: a
    gestão não fica presa a uma foto que decidiu tirar.
    """
    chave = (getattr(pessoa, "foto_storage_key", "") or "").strip()
    if chave:
        try:
            _provedor().remover(key=chave)
        except (Exception, ImproperlyConfigured):
            pass

    with transaction.atomic():
        pessoa.foto_storage_provider = ""
        pessoa.foto_storage_bucket = ""
        pessoa.foto_storage_key = ""
        pessoa.save(
            update_fields=[
                "foto_storage_provider",
                "foto_storage_bucket",
                "foto_storage_key",
                "atualizado_em",
            ]
        )


__all__ = [
    "ErroDeFotoDoMorador",
    "acesso_temporario",
    "definir_foto",
    "endereco_da_gestao",
    "endereco_da_portaria",
    "montar_chave",
    "remover_foto",
    "tem_foto",
    "validar_foto",
]
