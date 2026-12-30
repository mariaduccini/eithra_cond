"""As tarefas agendadas do Eithra, em um registro e um helper só.

A pergunta que esta camada responde é simples e direta: *o sistema está
rodando?* O Agendador de Tarefas do Windows dispara os comandos na madrugada e
ao longo do dia; cada comando, ao rodar, grava uma :class:`~apps.core.models.
ExecucaoAgendada`. Aqui ficam três coisas, em um lugar só para o desenho não se
espalhar pelos comandos:

* o registro ``TAREFAS_AGENDADAS`` — a lista fechada das tarefas agendáveis,
  com o rótulo humano, a frequência esperada e a nota do comando;
* o ``registrar_execucao`` — o contexto que os comandos usam para gravar o
  começo, o fim e o resultado da própria rodada, sem repetir código;
* as leituras ``resumo_das_automacoes`` e ``automacoes_com_problema`` — o que a
  tela e o painel da síndica mostram.

Nada aqui decide regra de negócio: a tarefa sabe o que faz; este módulo só olha
de longe se ela rodou, quando e se deu certo.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta

from django.utils import timezone

from apps.core.models import ExecucaoAgendada

# Quantos dias de histórico de execuções ficam guardados. Passado esse prazo, a
# linha não serve mais para dizer se o sistema está rodando agora.
RETENCAO_DIAS = 90

# A partir de quanto da frequência esperada a tarefa conta como atrasada. Uma
# tolerância de 50% cobre o atraso normal de quem roda a cada poucos minutos sem
# acender alarme falso a cada oscilação.
FATOR_DE_ATRASO = 1.5

# O registro das tarefas agendáveis, na chave estável que os comandos usam. Cada
# linha diz o rótulo humano, de quanto em quanto tempo deveria rodar (em
# minutos), a nota do comando e se a tarefa está ligada. ``ativo=False`` marca a
# tarefa que ainda não foi instalada — a leitura da tela não acusa atraso dela.
TAREFAS_AGENDADAS = {
    "inspecionar_predio": {
        "rotulo": "Inspetor do prédio",
        "frequencia_minutos": 1440,
        "nota": "manage.py inspecionar_predio",
        "ativo": True,
    },
    "sugerir_balancos": {
        "rotulo": "Sugestão de balanços",
        "frequencia_minutos": 1440,
        "nota": "manage.py sugerir_balancos",
        "ativo": True,
    },
    "vision_checar": {
        "rotulo": "Visão: câmeras e gravadores",
        "frequencia_minutos": 10,
        "nota": "manage.py vision_checar",
        "ativo": True,
    },
    "enviar_resumo_da_manha": {
        "rotulo": "Resumo da manhã",
        "frequencia_minutos": 1440,
        "nota": "manage.py enviar_resumo_da_manha",
        "ativo": True,
    },
    "gerar_programadas": {
        "rotulo": "Atividades programadas",
        "frequencia_minutos": 1440,
        "nota": "manage.py gerar_programadas",
        "ativo": True,
    },
    "ler_fotos_pendentes": {
        "rotulo": "Leitura de fotos",
        "frequencia_minutos": 30,
        "nota": "manage.py ler_fotos_pendentes",
        "ativo": True,
    },
    "limpar_cache_ia": {
        "rotulo": "Limpeza do cache de IA",
        "frequencia_minutos": 10080,
        "nota": "manage.py limpar_cache_ia",
        "ativo": True,
    },
    "verificar_backup": {
        "rotulo": "Verificação de backup",
        "frequencia_minutos": 1440,
        "nota": "manage.py verificar_backup",
        "ativo": True,
    },
    "limpar_rascunhos_de_demanda": {
        "rotulo": "Rascunhos de demanda",
        "frequencia_minutos": 1440,
        "nota": "manage.py limpar_rascunhos_de_demanda",
        "ativo": True,
    },
    "limpar_rascunhos_vazios": {
        "rotulo": "Rascunhos de compra",
        "frequencia_minutos": 1440,
        "nota": "manage.py limpar_rascunhos_vazios",
        "ativo": True,
    },
    "sugerir_fora_de_uso": {
        "rotulo": "Sugestão de fora de uso",
        "frequencia_minutos": 1440,
        "nota": "manage.py sugerir_fora_de_uso",
        "ativo": True,
    },
    "sincronizar_gmail": {
        "rotulo": "Ler e-mail (Gmail)",
        "frequencia_minutos": 5,
        "nota": "manage.py sincronizar_gmail",
        "ativo": False,
    },
}


class _SituacaoDaExecucao:
    """O que o corpo do comando preenche enquanto roda.

    O número de itens só se sabe depois de processar; por isso o contexto
    devolve este objeto e o comando escreve ``situacao.itens`` quando termina.
    Sem isso, o item processado ficaria perdido para quem lê a tela.
    """

    def __init__(self, itens: int = 0):
        self.itens = itens


def _mensagem_curta(erro: BaseException) -> str:
    """A mensagem de erro que cabe no campo, sem estourar o limite."""
    texto = str(erro).strip() or erro.__class__.__name__
    return texto[:200]


def limpar_execucoes_antigas(*, agora=None) -> int:
    """Apaga as execuções com mais de 90 dias. Devolve quantas saíram."""
    agora = agora or timezone.now()
    limite = agora - timedelta(days=RETENCAO_DIAS)
    apagadas, _ = ExecucaoAgendada.objects.filter(inicio__lt=limite).delete()
    return apagadas


@contextmanager
def registrar_execucao(tarefa: str, *, itens: int = 0):
    """Grava o resultado da rodada de uma tarefa agendada.

    Uso::

        with registrar_execucao("limpar_cache_ia") as situacao:
            total = economia.limpar_cache_antigo()
            situacao.itens = total

    Ao sair com sucesso grava ``sucesso=True``; em exceção grava
    ``sucesso=False`` com a mensagem curta do erro e **relevanta** a exceção,
    para que o comando continue dono do seu próprio desfecho (exit code, stdout).
    Nos dois casos, apaga as execuções com mais de 90 dias.
    """
    inicio = timezone.now()
    situacao = _SituacaoDaExecucao(itens)
    try:
        yield situacao
    except Exception as erro:
        fim = timezone.now()
        ExecucaoAgendada.objects.create(
            tarefa=tarefa,
            inicio=inicio,
            fim=fim,
            sucesso=False,
            mensagem=_mensagem_curta(erro),
            itens_processados=max(0, int(situacao.itens or 0)),
        )
        limpar_execucoes_antigas(agora=fim)
        raise
    else:
        fim = timezone.now()
        ExecucaoAgendada.objects.create(
            tarefa=tarefa,
            inicio=inicio,
            fim=fim,
            sucesso=True,
            itens_processados=max(0, int(situacao.itens or 0)),
        )
        limpar_execucoes_antigas(agora=fim)


def _texto_da_frequencia(minutos: int) -> str:
    """A frequência em linguagem humana: "a cada 10 min", "diário"."""
    if minutos % 1440 == 0:
        dias = minutos // 1440
        return "diário" if dias == 1 else f"a cada {dias} dias"
    if minutos % 60 == 0:
        return f"a cada {minutos // 60} h"
    return f"a cada {minutos} min"


def _ha_quanto(inicio, agora) -> str:
    """Há quanto tempo foi a última execução, em linguagem humana."""
    if inicio is None:
        return "nunca"
    local = timezone.localtime(inicio)
    diferenca = agora - inicio
    segundos = diferenca.total_seconds()
    if segundos < 60:
        return "agora há pouco"
    if segundos < 3600:
        return f"há {int(segundos // 60)} min"

    hoje = timezone.localtime(agora).date()
    dia = local.date()
    if dia == hoje:
        return f"hoje às {local:%H:%M}"
    if (hoje - dia).days == 1:
        return f"ontem {local:%H:%M}"
    return f"há {(hoje - dia).days} dias"


def resumo_das_automacoes(*, agora=None) -> list[dict]:
    """Uma linha por tarefa agendada, com o estado da última execução.

    Devolve, para cada tarefa do registro, o rótulo, a frequência em linguagem
    humana, a última ``ExecucaoAgendada`` (ou ``None``), há quanto tempo foi,
    se está atrasada, se a última falhou, a mensagem e a contagem de itens.

    Regra de ``atrasada``: passou de ``FATOR_DE_ATRASO`` vezes a frequência
    esperada desde a última execução. Tarefa desligada (``ativo=False``) nunca
    está atrasada.
    """
    agora = agora or timezone.now()
    linhas = []
    for tarefa, dados in TAREFAS_AGENDADAS.items():
        ultima = (
            ExecucaoAgendada.objects.filter(tarefa=tarefa)
            .order_by("-inicio")
            .first()
        )
        atrasada = False
        if dados.get("ativo", True) and ultima is not None:
            decorrido = (agora - ultima.inicio).total_seconds() / 60
            atrasada = decorrido > dados["frequencia_minutos"] * FATOR_DE_ATRASO
        falhou = bool(ultima is not None and not ultima.sucesso)
        linhas.append(
            {
                "tarefa": tarefa,
                "rotulo": dados["rotulo"],
                "frequencia": _texto_da_frequencia(dados["frequencia_minutos"]),
                "nota": dados.get("nota", ""),
                "ativo": dados.get("ativo", True),
                "ultima": ultima,
                "ha_quanto": _ha_quanto(ultima.inicio, agora) if ultima else "nunca",
                "atrasada": atrasada,
                "falhou": falhou,
                "mensagem": ultima.mensagem if ultima else "",
                "itens_processados": ultima.itens_processados if ultima else 0,
            }
        )
    return linhas


def automacoes_com_problema(*, agora=None) -> list[dict]:
    """Só as tarefas atrasadas ou cuja última execução falhou (e ligadas).

    Cada item traz o rótulo e a ``mensagem`` já montada para o painel da
    síndica. Tarefa desligada não entra; tarefa que nunca rodou também não —
    nunca ter rodado não é atraso, e tratá-la como problema encheria o painel de
    tudo o que ainda não foi instalado.
    """
    problemas = []
    for linha in resumo_das_automacoes(agora=agora):
        if not linha["ativo"]:
            continue
        if linha["atrasada"]:
            ultima = linha["ultima"]
            quando = timezone.localtime(ultima.inicio).strftime("%d/%m")
            problemas.append(
                {
                    "tarefa": linha["tarefa"],
                    "rotulo": linha["rotulo"],
                    "mensagem": (
                        f"Automação parada: {linha['rotulo']} "
                        f"não roda desde {quando}."
                    ),
                }
            )
        elif linha["falhou"]:
            motivo = f" — {linha['mensagem']}" if linha["mensagem"] else ""
            problemas.append(
                {
                    "tarefa": linha["tarefa"],
                    "rotulo": linha["rotulo"],
                    "mensagem": (
                        f"Automação com falha: {linha['rotulo']} "
                        f"falhou {linha['ha_quanto']}{motivo}"
                    ),
                }
            )
    return problemas
