"""Economia de IA paga: memória da resposta e contador do que foi cobrado.

Duas coisas mantêm a conta da IA sob controle sem guardar conteúdo de ninguém:

* **o cache da leitura.** O mesmo pedido — mesmo texto enviado e mesmo modelo —
  não é cobrado duas vezes. A primeira resposta é guardada e reaproveitada por
  30 dias. Só a leitura semântica de texto entra aqui: áudio nunca é guardado,
  nem no formato original nem na transcrição.
* **o contador de uso.** Cada chamada paga vira uma linha com o tipo (áudio ou
  texto), o módulo, o condomínio, a medida da chamada — segundos de áudio ou
  caracteres de texto — e a data. Nunca o que foi dito, nunca o áudio.

Este módulo é apoio comum: quem fala com o provedor é ``apps/core/llm.py`` e
``apps/core/audio.py``, que usam as funções daqui para não repetir a mesma
regra. A limpeza periódica do cache é feita pelo comando ``limpar_cache_ia``.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import timedelta

from django.db.models import Count, Sum
from django.utils import timezone

from apps.condominios.models import Condominio

from .models import CacheDeLeitura, UsoDeIA

logger = logging.getLogger(__name__)

# A leitura paga vale por 30 dias: cobre o "mesmo pedido" de um mês de operação
# sem guardar resposta velha para sempre.
DIAS_DE_CACHE = 30


def chave_do_pedido(pedido: str, modelo: str) -> str:
    """O identificador estável de um pedido: o texto enviado e o modelo.

    Dois pedidos idênticos — o mesmo relato lido pelo mesmo modelo — produzem a
    mesma chave e, portanto, uma cobrança só.
    """
    base = f"{modelo}\n{pedido}".encode("utf-8")
    return hashlib.sha256(base).hexdigest()


def ler_do_cache(chave: str) -> dict | None:
    """A resposta já paga para este pedido, se ainda existe no cache."""
    guardada = CacheDeLeitura.objects.filter(chave=chave).first()
    if guardada is None:
        return None
    return guardada.resposta if isinstance(guardada.resposta, dict) else None


def guardar_no_cache(chave: str, modelo: str, resposta: dict) -> None:
    """Guarda a resposta paga, para o mesmo pedido não ser cobrado de novo."""
    CacheDeLeitura.objects.update_or_create(
        chave=chave,
        defaults={"modelo": modelo, "resposta": resposta},
    )


def registrar_uso(
    *,
    tipo: str,
    modulo: str = "",
    condominio=None,
    segundos: float | None = None,
    caracteres: int | None = None,
) -> None:
    """Anota uma chamada paga — sem guardar áudio, transcrição nem texto."""
    # Só um condomínio de verdade é vinculado: um objeto qualquer que traga um
    # ``pk`` não vira relação no banco.
    vinculo = condominio if isinstance(condominio, Condominio) else None
    UsoDeIA.objects.create(
        tipo=tipo,
        modulo=(modulo or "")[:40],
        condominio=vinculo,
        segundos=segundos,
        caracteres=caracteres,
    )


def limpar_cache_antigo(dias: int = DIAS_DE_CACHE) -> int:
    """Apaga as leituras em cache mais velhas que ``dias``; devolve o total."""
    limite = timezone.now() - timedelta(days=dias)
    apagadas, _ = CacheDeLeitura.objects.filter(criado_em__lt=limite).delete()
    return apagadas


def resumo_do_mes(condominios) -> dict:
    """O uso pago no mês corrente, para os condomínios informados.

    Devolve os totais por tipo (áudio e texto, com a medida de cada um) e por
    módulo, prontos para a tela. A consulta é única e agregada: nunca se lê o
    conteúdo de nada, porque o conteúdo não existe aqui.
    """
    agora = timezone.localtime()
    inicio = agora.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    base = UsoDeIA.objects.filter(criado_em__gte=inicio, condominio__in=condominios)

    por_tipo = [
        {
            "tipo": linha["tipo"],
            "rotulo": dict(UsoDeIA.Tipo.choices).get(linha["tipo"], linha["tipo"]),
            "total": linha["total"],
            "segundos": linha["segundos"] or 0,
            "caracteres": linha["caracteres"] or 0,
        }
        for linha in base.values("tipo").annotate(
            total=Count("id"), segundos=Sum("segundos"), caracteres=Sum("caracteres")
        )
    ]
    por_modulo = [
        {
            "modulo": linha["modulo"] or "geral",
            "total": linha["total"],
        }
        for linha in base.values("modulo").annotate(total=Count("id")).order_by("-total")
    ]
    return {
        "mes": agora.strftime("%m/%Y"),
        "total": base.count(),
        "por_tipo": por_tipo,
        "por_modulo": por_modulo,
    }
