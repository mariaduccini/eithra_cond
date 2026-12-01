"""O rascunho da atualização: o arquivo escolhido antes de confirmar.

A atualização tem duas etapas e o arquivo entra logo na primeira. Só que a prova
só existe presa a uma movimentação, e a movimentação só nasce no Confirmar.
Entre uma coisa e outra, o que a pessoa escolheu fica aqui: guardado no bucket
privado, preso à demanda e a quem escolheu, sem virar prova de nada.

Este módulo é o único lugar que conhece essa passagem — guardar o que foi
escolhido na primeira etapa, deixar tirar o que não serve mais e, no fim,
converter tudo em evidências de verdade, ou não converter nada. Nada aqui move a
situação da demanda: quem decide o destino dela continua sendo o serviço oficial
do domínio.
"""
from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.balancos.services import calcular_hash

from .constants import EtapaDoRascunho
from .evidencias import (
    ErroDeEvidencia,
    _descartar_do_bucket,
    _nome_guardado,
    limite_de_evidencias,
    provedor_das_evidencias,
    validar_evidencia,
)
from .models import EvidenciaDemanda, RascunhoDeEvidencia

# Quanto tempo um rascunho abandonado ainda vive. Passado isso, ele não é mais
# trabalho em andamento — é arquivo sem dono.
PRAZO_DO_RASCUNHO = timedelta(hours=24)


def chave_do_rascunho(*, condominio, demanda, rascunho, extensao: str) -> str:
    """Caminho do objeto do rascunho dentro do bucket privado.

    Como na evidência, só identificadores entram aqui: o nome que a pessoa deu
    ao arquivo não define onde ele fica.
    """
    return f"demandas/{condominio.pk}/{demanda.pk}/rascunhos/{rascunho.pk}.{extensao}"


def rascunhos_de(*, demanda, usuario):
    """Os rascunhos desta demanda que são desta pessoa — e só os dela."""
    return RascunhoDeEvidencia.objects.filter(demanda=demanda, criado_por=usuario)


@transaction.atomic
def guardar_rascunhos(*, demanda, arquivos, usuario, etapa=EtapaDoRascunho.CONCLUSAO):
    """Guarda o que foi escolhido na primeira etapa, sem virar evidência ainda.

    Vale a mesma régua da evidência: o formato é conferido pelo conteúdo real e
    a foto de celular vira JPG. O que não passa é recusado na própria etapa em
    que foi escolhido, e nada fica salvo — nem registro, nem arquivo no bucket.
    """
    lista = [arquivo for arquivo in (arquivos or []) if arquivo]
    if not lista:
        return []

    ja_guardados = rascunhos_de(demanda=demanda, usuario=usuario).count()
    limite = limite_de_evidencias()
    if limite and ja_guardados + len(lista) > limite:
        raise ErroDeEvidencia(
            f"Uma atualização aceita até {limite} arquivos. "
            "Envie os demais em outra atualização."
        )

    guardados: list[RascunhoDeEvidencia] = []
    try:
        for arquivo in lista:
            guardados.append(
                _guardar_um(
                    demanda=demanda, arquivo=arquivo, usuario=usuario, etapa=etapa
                )
            )
    except Exception:
        _descartar_do_bucket([item.storage_key for item in guardados])
        raise

    return guardados


def _guardar_um(*, demanda, arquivo, usuario, etapa) -> RascunhoDeEvidencia:
    """Valida um arquivo e o guarda como rascunho, já no bucket privado."""
    conteudo, mime, extensao, tipo_midia = validar_evidencia(arquivo)

    rascunho = RascunhoDeEvidencia(
        demanda=demanda,
        criado_por=usuario,
        etapa=etapa,
        tipo_midia=tipo_midia,
        nome_original=_nome_guardado(arquivo),
        mime_type=mime,
        tamanho_bytes=len(conteudo),
        sha256=calcular_hash(conteudo),
        storage_key="",  # provisório: a chave depende do identificador
    )
    rascunho.storage_key = chave_do_rascunho(
        condominio=demanda.condominio,
        demanda=demanda,
        rascunho=rascunho,
        extensao=extensao,
    )

    # A conferência vem antes do envio: o que não passa no modelo não chega a
    # virar objeto no bucket.
    rascunho.full_clean()
    provider = provedor_das_evidencias()
    provider.enviar(key=rascunho.storage_key, conteudo=conteudo, content_type=mime)
    rascunho.storage_provider = provider.nome
    rascunho.storage_bucket = provider.bucket
    rascunho.save()

    return rascunho


def remover_rascunho(*, demanda, usuario, identificador) -> None:
    """Tira um rascunho — e o arquivo dele — sem tocar no resto.

    O recorte por demanda e por pessoa já garante que ninguém tira o arquivo de
    outra pessoa: o que não é deste usuário simplesmente não é encontrado.
    """
    rascunho = rascunhos_de(demanda=demanda, usuario=usuario).filter(
        pk=identificador
    ).first()
    if rascunho is None:
        return
    _descartar_do_bucket([rascunho.storage_key])
    rascunho.delete()


def converter_em_evidencias(*, demanda, usuario, evento) -> list[EvidenciaDemanda]:
    """Vira cada rascunho desta pessoa na evidência da movimentação.

    O objeto já está no bucket: converter é só registrar como prova e esquecer o
    rascunho. O que já estiver anexado à demanda pelo mesmo conteúdo é recusado —
    o conjunto é conferido antes de qualquer coisa gravar, para a movimentação
    não entrar pela metade.
    """
    rascunhos = list(rascunhos_de(demanda=demanda, usuario=usuario))
    if not rascunhos:
        return []

    vistos: set[str] = set()
    for rascunho in rascunhos:
        if rascunho.sha256 in vistos or EvidenciaDemanda.objects.filter(
            demanda=demanda, sha256=rascunho.sha256
        ).exists():
            raise ErroDeEvidencia("Este arquivo já está anexado a esta demanda.")
        vistos.add(rascunho.sha256)

    criadas: list[EvidenciaDemanda] = []
    for rascunho in rascunhos:
        evidencia = EvidenciaDemanda(
            demanda=demanda,
            evento=evento,
            tipo_midia=rascunho.tipo_midia,
            nome_original=rascunho.nome_original,
            mime_type=rascunho.mime_type,
            tamanho_bytes=rascunho.tamanho_bytes,
            sha256=rascunho.sha256,
            storage_key=rascunho.storage_key,
            storage_provider=rascunho.storage_provider,
            storage_bucket=rascunho.storage_bucket,
            criado_por=usuario,
        )
        evidencia.full_clean()
        evidencia.save()
        criadas.append(evidencia)

    RascunhoDeEvidencia.objects.filter(pk__in=[r.pk for r in rascunhos]).delete()
    return criadas


def limpar_rascunhos_vencidos(*, demanda=None, usuario=None) -> int:
    """Apaga os rascunhos parados há mais de um dia, arquivo incluído.

    Um rascunho é trabalho em andamento; depois de um dia parado, é arquivo sem
    dono. O objeto sai do bucket junto com o registro — nada fica guardado sem
    registro que o explique. O recorte por demanda e por pessoa existe para a
    chamada oportunista, que só olha o que é daquela tela.
    """
    limite = timezone.now() - PRAZO_DO_RASCUNHO
    vencidos = RascunhoDeEvidencia.objects.filter(criado_em__lt=limite)
    if demanda is not None:
        vencidos = vencidos.filter(demanda=demanda)
    if usuario is not None:
        vencidos = vencidos.filter(criado_por=usuario)

    lista = list(vencidos)
    if not lista:
        return 0

    _descartar_do_bucket([rascunho.storage_key for rascunho in lista])
    RascunhoDeEvidencia.objects.filter(pk__in=[r.pk for r in lista]).delete()
    return len(lista)
