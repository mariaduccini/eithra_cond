"""O prédio agora, para a portaria: quem está dentro, quem se espera e o que
está parado.

Uma leitura só, montada a partir do que a portaria já registra — as entradas
sem saída, as autorizações de hoje, as liberações permanentes que valem agora e
as encomendas que esperam retirada — mais o que a gestão marcou como fora de
uso. Nada de nome de morador e nada de documento: o desenho mostra o que está
acontecendo, não quem mora onde.
"""
from datetime import timedelta
from urllib.parse import urlencode

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.niveis import (
    BAIXOS,
    DUPLEX,
    PREDIO,
    PRIMEIRO_ANDAR_DO_DUPLEX,
    PRIMEIRO_ANDAR_DOS_BAIXOS,
    ULTIMO_ANDAR_DO_DUPLEX,
    ULTIMO_ANDAR_DOS_BAIXOS,
    andar_do_nome,
    nivel_do_local,
)
from apps.core.predio import fora_de_uso

from .constants import TipoAcessoPortaria
from .models import AcessoPortaria, AutorizacaoPortaria, LiberacaoPermanente

# A obra não tem modelo próprio: é a autorização cujo motivo diz que é obra.
# Procurar o rastro já escrito é mais fiel do que inventar um campo agora.
MOTIVOS_DE_OBRA = ("obra", "mudan")

ROTULO_DE_TIPO = dict(TipoAcessoPortaria.choices)


def leitura_do_predio(condominio, agora=None) -> dict:
    """Tudo o que o desenho precisa, pronto para virar JSON."""
    agora = agora or timezone.localtime()
    niveis = {}
    quem_esta_dentro = []
    total_dentro = 0
    total_esperados = 0
    total_encomendas = 0

    def bloco(chave):
        if chave not in niveis:
            niveis[chave] = {
                "dentro": 0,
                "esperados": [],
                "encomendas": 0,
                "obra": None,
                "detalhe": [],
                "unidades": [],
            }
        return niveis[chave]

    # 1) Quem está dentro: as entradas sem saída. A encomenda não é gente —
    #    ela conta à parte, mesmo estando no mesmo livro de entradas.
    acessos = (
        AcessoPortaria.objects.do_condominio(condominio)
        .abertas()
        .select_related("unidade", "local", "pessoa")
    )
    for acesso in acessos:
        chave = _chave_do_acesso(acesso)
        if acesso.unidade_id:
            _juntar_unidade(bloco(chave), acesso.unidade, condominio)
        if acesso.e_encomenda:
            bloco(chave)["encomendas"] += 1
            total_encomendas += 1
            continue
        rotulo = ROTULO_DE_TIPO.get(acesso.tipo_acesso, "Acesso")
        destino = acesso.destino_para_exibir
        hora = _hora_curta(acesso.entrada_em)
        bloco(chave)["dentro"] += 1
        total_dentro += 1
        bloco(chave)["detalhe"].append(f"{rotulo} em {destino} desde {hora}")
        quem_esta_dentro.append(
            {
                "andar": destino,
                "rotulo": rotulo,
                "nome": acesso.nome_para_exibir,
                "desde": hora,
            }
        )

    # 2) Quem se espera hoje: as autorizações que cruzam o dia e ainda não
    #    viraram entrada. Visita nova é autorização nova.
    inicio = agora.replace(hour=0, minute=0, second=0, microsecond=0)
    fim = inicio + timedelta(days=1)
    autorizacoes = (
        AutorizacaoPortaria.objects.do_condominio(condominio)
        .autorizadas()
        .filter(inicio_previsto__lt=fim, fim_previsto__gte=inicio)
        .exclude(acessos__id__isnull=False)
        .select_related("unidade", "local", "pessoa")
    )
    for autorizacao in autorizacoes:
        chave = _chave_da_autorizacao(autorizacao)
        if autorizacao.unidade_id:
            _juntar_unidade(bloco(chave), autorizacao.unidade, condominio)
        bloco(chave)["esperados"].append(
            {
                "hora": _hora_curta(autorizacao.inicio_previsto),
                "rotulo": autorizacao.nome_para_exibir,
            }
        )
        total_esperados += 1

    # 3) A liberação permanente que vale agora: o caseiro, a diarista, quem
    #    pode subir sem interfonar. Vale hoje e dentro do dia/horário dela.
    liberacoes = LiberacaoPermanente.objects.filter(
        condominio=condominio
    ).select_related("unidade")
    for liberacao in liberacoes:
        if liberacao.vale_agora(agora) != "verde":
            continue
        chave = _chave_da_unidade(liberacao.unidade)
        destino = _destino_da_unidade(liberacao.unidade)
        _juntar_unidade(bloco(chave), liberacao.unidade, condominio)
        bloco(chave)["esperados"].append({"hora": "", "rotulo": liberacao.nome})
        bloco(chave)["detalhe"].append(
            f"{liberacao.nome} liberado em {destino} — pode subir sem interfonar"
        )
        total_esperados += 1

    # 4) A obra autorizada para hoje: o que trava o andar e até quando.
    obras = (
        AutorizacaoPortaria.objects.do_condominio(condominio)
        .filter(Q(motivo__icontains=MOTIVOS_DE_OBRA[0]) | Q(motivo__icontains=MOTIVOS_DE_OBRA[1]))
        .filter(inicio_previsto__lt=fim, fim_previsto__gte=inicio)
        .select_related("unidade", "local")
    )
    for obra in obras:
        chave = _chave_da_autorizacao(obra)
        if obra.unidade_id:
            _juntar_unidade(bloco(chave), obra.unidade, condominio)
        ate = _hora_curta(obra.fim_previsto)
        bloco(chave)["obra"] = {"ate": ate}
        bloco(chave)["detalhe"].append(f"Obra autorizada até {ate}")

    return {
        "resumo": {
            "dentro": total_dentro,
            "esperados": total_esperados,
            "encomendas": total_encomendas,
            "fora_de_uso": fora_de_uso(condominio),
        },
        "niveis": niveis,
        "quem_esta_dentro": quem_esta_dentro,
        "atualizado": agora.strftime("%H:%M"),
    }


def _unidade_para_json(unidade, condominio) -> dict:
    """A unidade do andar, com o endereço da ficha dela (do 60)."""
    return {
        "rotulo": unidade.rotulo,
        "url": "%s?%s"
        % (
            reverse("portaria:ficha_unidade", args=[unidade.pk]),
            urlencode({"condominio": condominio.pk}),
        ),
    }


def _juntar_unidade(bloco, unidade, condominio) -> None:
    """Guarda a unidade no nível, uma vez só — é o botão que abre a ficha."""
    if unidade is None:
        return
    dados = _unidade_para_json(unidade, condominio)
    if dados not in bloco["unidades"]:
        bloco["unidades"].append(dados)


def _chave(nivel, andar=None) -> str:
    if not nivel or nivel == PREDIO:
        return PREDIO
    return f"{nivel}:{andar}" if andar else nivel


def _andar_da_unidade(unidade):
    """O andar da unidade, do cadastro ou do próprio número dela.

    O cadastro manda; quando ele não diz, o número dá o andar — 1202 é o 12º,
    401 é o 4º, 802 é o 8º. Sem um nem outro, a unidade não tem lugar no
    desenho e vai para o prédio inteiro.
    """
    if unidade is None:
        return None
    texto = (getattr(unidade, "andar", "") or "").strip()
    if texto.isdigit():
        return int(texto)
    numero = andar_do_nome(texto)
    if numero:
        return numero
    digitos = "".join(caractere for caractere in (unidade.identificador or "") if caractere.isdigit())
    if len(digitos) == 4:
        return int(digitos[:2])
    if len(digitos) == 3:
        return int(digitos[0])
    return None


def _nivel_do_andar(andar):
    if andar is None:
        return None
    if PRIMEIRO_ANDAR_DOS_BAIXOS <= andar <= ULTIMO_ANDAR_DOS_BAIXOS:
        return BAIXOS
    if PRIMEIRO_ANDAR_DO_DUPLEX <= andar <= ULTIMO_ANDAR_DO_DUPLEX:
        return DUPLEX
    return None


def _chave_da_unidade(unidade) -> str:
    andar = _andar_da_unidade(unidade)
    return _chave(_nivel_do_andar(andar), andar)


def _destino_da_unidade(unidade) -> str:
    if unidade is None:
        return "Destino não informado"
    return unidade.rotulo


def _chave_do_acesso(acesso) -> str:
    if acesso.unidade_id:
        return _chave_da_unidade(acesso.unidade)
    if acesso.local_id:
        return _chave(nivel_do_local(acesso.local.nome))
    return PREDIO


def _chave_da_autorizacao(autorizacao) -> str:
    if autorizacao.unidade_id:
        return _chave_da_unidade(autorizacao.unidade)
    if autorizacao.local_id:
        return _chave(nivel_do_local(autorizacao.local.nome))
    return PREDIO


def _hora_curta(momento) -> str:
    if momento is None:
        return ""
    hora = timezone.localtime(momento)
    return f"{hora.hour}h{hora.minute:02d}"
