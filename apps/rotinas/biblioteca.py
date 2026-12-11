"""Sugestões e decisões humanas sobre modelos de atividades programadas."""
import re
import unicodedata

from django.db import transaction

from apps.core.recorrencia import Periodicidade
from apps.manutencoes.constants import FrequenciaUnidade
from apps.manutencoes.models import PlanoPreventivo
from apps.manutencoes.services import ErroDeManutencao, criar_plano_preventivo

from .constants import TipoRotina
from .models import (
    DecisaoModeloAtividade,
    EstadoModeloAtividade,
    ModeloAtividadeProgramada,
    RotinaRecorrente,
)
from .services import (
    ErroDeRotina,
    criar_checklist,
    criar_item_do_checklist,
    criar_rotina,
)


class ErroDeBiblioteca(Exception):
    """Uma decisão sobre um modelo precisa ser revista pela pessoa."""


def _normalizar(texto):
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(caractere for caractere in texto if not unicodedata.combining(caractere))
    return " ".join(re.sub(r"[^\w]+", " ", texto.casefold()).split())


def _contem_termo(texto, termos):
    normalizado = _normalizar(texto)
    return any(
        re.search(rf"(?<!\w){re.escape(_normalizar(termo))}(?!\w)", normalizado)
        for termo in termos
        if _normalizar(termo)
    )


def _equipamentos_compativeis(modelo, equipamentos):
    encontrados = []
    for equipamento in equipamentos:
        tipo = equipamento.tipo_equipamento.nome if equipamento.tipo_equipamento_id else ""
        textos = (tipo, equipamento.tipo_texto, equipamento.nome)
        if any(_contem_termo(texto, modelo.gatilhos_equipamento) for texto in textos):
            encontrados.append(equipamento)
    return encontrados


def _locais_compativeis(modelo, locais):
    encontrados = []
    for local in locais:
        tipo = local.tipo_local.nome if local.tipo_local_id else ""
        tipo_legado = local.get_tipo_display()
        if any(
            _contem_termo(texto, modelo.gatilhos_local)
            for texto in (local.nome, tipo, tipo_legado)
        ):
            encontrados.append(local)
    return encontrados


def _evidencias(modelo, equipamentos, locais):
    """Só sugere por correspondência explícita em cadastros deste condomínio."""
    por_equipamento = _equipamentos_compativeis(modelo, equipamentos)
    por_local = _locais_compativeis(modelo, locais)

    if modelo.gatilhos_equipamento and not por_equipamento:
        return []
    if modelo.gatilhos_local and not por_local:
        return []
    if modelo.gatilhos_equipamento or modelo.gatilhos_local:
        partes = []
        if por_equipamento:
            partes.append(
                "Equipamento cadastrado: "
                + ", ".join(item.nome for item in por_equipamento[:3])
            )
        if por_local:
            partes.append(
                "Local cadastrado: " + ", ".join(item.nome for item in por_local[:3])
            )
        return partes
    if modelo.sugerir_sempre:
        return ["Sugestão geral para revisar o plano do condomínio."]
    return []


def _motivo_curto(modelo, equipamentos, locais):
    """A razão da sugestão em linguagem simples, a partir do cadastro.

    É a mesma correspondência de `_evidencias`, dita como quem fala com a
    síndica: quantos itens do condomínio batem com o modelo e quais são. Sem
    correspondência, sobra a condição a confirmar ou o convite de revisão.
    """
    encontrados = _equipamentos_compativeis(modelo, equipamentos) + _locais_compativeis(
        modelo, locais
    )
    nomes = [item.nome for item in encontrados]
    if nomes:
        return f"Você tem {len(nomes)} {modelo.categoria.lower()} ({', '.join(nomes)})"
    if modelo.condicional and modelo.condicao_necessaria:
        return modelo.condicao_necessaria
    if modelo.sugerir_sempre:
        return "Vale revisar o plano do condomínio."
    return ""


def _modelo_de_equipamento(modelo) -> bool:
    """Um modelo que descreve manutenção de equipamento, e não rotina da equipe.

    A presença de gatilho de equipamento é a única pista que o catálogo dá para
    dizer que a atividade nasce presa a um equipamento — e é por isso que ela
    vira plano preventivo, não rotina.
    """
    return bool(modelo.gatilhos_equipamento)


def _atividade_existente(modelo, rotinas, planos):
    """Detecção conservadora por título exato; vale para rotina e para plano."""
    equivalentes = {_normalizar(modelo.titulo)}
    equivalentes.update(
        _normalizar(titulo) for titulo in modelo.titulos_equivalentes
    )
    for atividade in (*rotinas, *planos):
        if _normalizar(atividade.titulo) in equivalentes:
            return atividade
    return None


def modelos_para_condominio(condominio):
    """Devolve sugestões sustentadas e os demais modelos para revisão manual."""
    equipamentos = list(
        condominio.equipamentos.ativos()
        .select_related("tipo_equipamento", "local")
        .order_by("nome")
    )
    locais = list(
        condominio.locais.ativos().select_related("tipo_local").order_by("nome")
    )
    rotinas = list(
        RotinaRecorrente.objects.filter(condominio=condominio)
    )
    planos = list(
        PlanoPreventivo.objects.filter(condominio=condominio)
    )
    decisoes = {
        decisao.modelo_id: decisao
        for decisao in DecisaoModeloAtividade.objects.filter(condominio=condominio)
        .select_related("rotina", "plano")
    }
    sugestoes = []
    demais = []

    for modelo in ModeloAtividadeProgramada.objects.ativos():
        decisao = decisoes.get(modelo.pk)
        evidencias = _evidencias(modelo, equipamentos, locais)
        existente = (
            _atividade_existente(modelo, rotinas, planos)
            if decisao is None or decisao.estado == EstadoModeloAtividade.DISPONIVEL
            else None
        )
        item = {
            "modelo": modelo,
            "estado": (
                decisao.estado if decisao else EstadoModeloAtividade.DISPONIVEL
            ),
            "decisao": decisao,
            "evidencias": evidencias,
            "motivo": _motivo_curto(modelo, equipamentos, locais),
            "rotina_existente": existente,
            "sugerido": bool(evidencias),
        }
        (sugestoes if item["sugerido"] else demais).append(item)
    return sugestoes, demais


@transaction.atomic
def ativar_modelo(*, modelo, condominio, usuario, dados):
    """Copia o modelo para checklist local e cria rotina pelo serviço canônico."""
    if not modelo.ativo:
        raise ErroDeBiblioteca("Este modelo não está disponível para ativação.")

    decisao, _ = DecisaoModeloAtividade.objects.get_or_create(
        condominio=condominio,
        modelo=modelo,
        defaults={"estado": EstadoModeloAtividade.DISPONIVEL},
    )
    decisao = DecisaoModeloAtividade.objects.select_for_update().get(pk=decisao.pk)
    if decisao.estado == EstadoModeloAtividade.ATIVADA:
        raise ErroDeBiblioteca("Este modelo já foi ativado neste condomínio.")
    if decisao.estado == EstadoModeloAtividade.NAO_APLICA:
        raise ErroDeBiblioteca(
            "Este modelo foi marcado como não aplicável. Reabra-o antes de ativar."
        )

    if not dados.get("confirmar_frequencia"):
        raise ErroDeBiblioteca(
            "Confirme a frequência ou a ocorrência única antes de ativar."
        )
    if modelo.condicional and not dados.get("confirmar_condicao"):
        raise ErroDeBiblioteca(
            "Confirme que a estrutura indicada existe neste condomínio."
        )
    if (
        modelo.exige_fornecedor_especializado
        and not dados.get("confirmar_fornecedor")
    ):
        raise ErroDeBiblioteca(
            "Confirme a contratação de fornecedor especializado antes de ativar."
        )
    if (
        modelo.exige_validacao_tecnica
        and not dados.get("confirmar_validacao_tecnica")
    ):
        raise ErroDeBiblioteca(
            "Confirme a frequência com profissional ou documentação técnica."
        )

    existente = _atividade_existente(
        modelo,
        RotinaRecorrente.objects.filter(condominio=condominio),
        PlanoPreventivo.objects.filter(condominio=condominio),
    )
    if existente is not None:
        raise ErroDeBiblioteca(
            "Já existe uma atividade com este título. Confira a lista antes "
            "de criar outra."
        )

    if _modelo_de_equipamento(modelo):
        atividade = _criar_plano_do_modelo(
            condominio=condominio, usuario=usuario, dados=dados
        )
        decisao.plano = atividade
        decisao.rotina = None
    else:
        atividade = _criar_rotina_do_modelo(
            modelo=modelo, condominio=condominio, usuario=usuario, dados=dados
        )
        decisao.rotina = atividade
        decisao.plano = None

    decisao.estado = EstadoModeloAtividade.ATIVADA
    decisao.decidido_por = usuario
    decisao.observacao = ""
    decisao.save()
    decisao.full_clean()
    return atividade


def _criar_rotina_do_modelo(*, modelo, condominio, usuario, dados):
    """Cria a rotina da equipe a partir do modelo, copiando o checklist."""
    inicio = dados["data_inicio"]
    unica = dados.get("execucao_unica", False)
    periodicidade_tipo = dados.get("periodicidade_tipo")
    intervalo = dados.get("intervalo") or 1
    dia_semana = dados.get("dia_semana")
    dia_mes = dados.get("dia_mes")
    mes_ano = dados.get("mes_ano")
    data_fim = dados.get("data_fim")

    if unica:
        periodicidade_tipo = Periodicidade.MENSAL
        intervalo = 1
        dia_mes = inicio.day
        mes_ano = None
        dia_semana = None
        data_fim = inicio
    elif not periodicidade_tipo:
        raise ErroDeBiblioteca(
            "Escolha uma periodicidade ou marque que será uma única ocorrência."
        )

    checklist = None
    if modelo.checklist_sugerido:
        checklist = criar_checklist(
            condominio=condominio,
            criado_por=usuario,
            nome=f"Checklist: {dados['titulo']}",
            descricao=modelo.descricao,
        )
        for ordem, descricao in enumerate(modelo.checklist_sugerido):
            criar_item_do_checklist(
                checklist=checklist, descricao=descricao, ordem=ordem
            )

    try:
        return criar_rotina(
            condominio=condominio,
            criado_por=usuario,
            titulo=dados["titulo"],
            descricao=dados["descricao"] or modelo.observacoes,
            tipo=dados["tipo"] or modelo.tipo or TipoRotina.PREVENTIVA,
            periodicidade_tipo=periodicidade_tipo,
            intervalo=intervalo,
            dia_semana=dia_semana,
            dia_mes=dia_mes,
            mes_ano=mes_ano,
            data_inicio=inicio,
            data_fim=data_fim,
            responsavel=dados.get("responsavel"),
            local=dados.get("local"),
            equipamento=dados.get("equipamento"),
            fornecedor=dados.get("fornecedor"),
            checklist_modelo=checklist,
            prioridade=dados.get("prioridade") or modelo.prioridade,
            gera_manutencao=dados.get("gera_manutencao", False),
        )
    except ErroDeRotina as erro:
        raise ErroDeBiblioteca(str(erro)) from erro


def _criar_plano_do_modelo(*, condominio, usuario, dados):
    """Cria o plano preventivo do equipamento a partir do modelo.

    Não há checklist nem ocorrência imediata: o plano é a regra, e a manutenção
    nasce quando a data chega. A periodicidade informada na tela é traduzida
    para a frequência em dias, meses ou anos que o plano entende.
    """
    periodicidade_tipo = dados.get("periodicidade_tipo")
    if not periodicidade_tipo:
        raise ErroDeBiblioteca("Escolha uma periodicidade antes de ativar.")
    intervalo = dados.get("intervalo") or 1
    unidade, intervalo_do_plano = _frequencia_do_plano(periodicidade_tipo, intervalo)
    try:
        return criar_plano_preventivo(
            condominio=condominio,
            criado_por=usuario,
            titulo=dados["titulo"],
            local=dados.get("local"),
            equipamento=dados.get("equipamento"),
            fornecedor=dados.get("fornecedor"),
            frequencia_unidade=unidade,
            frequencia_intervalo=intervalo_do_plano,
            proxima_data_prevista=dados["data_inicio"],
        )
    except ErroDeManutencao as erro:
        raise ErroDeBiblioteca(str(erro)) from erro


def _frequencia_do_plano(periodicidade_tipo, intervalo):
    """Traduz a periodicidade da rotina para a frequência em dias/meses/anos."""
    if periodicidade_tipo in (Periodicidade.DIARIA, Periodicidade.INTERVALO_DIAS):
        return FrequenciaUnidade.DIAS, intervalo
    if periodicidade_tipo == Periodicidade.SEMANAL:
        return FrequenciaUnidade.DIAS, intervalo * 7
    if periodicidade_tipo == Periodicidade.ANUAL:
        return FrequenciaUnidade.ANOS, intervalo
    return FrequenciaUnidade.MESES, intervalo


@transaction.atomic
def marcar_nao_aplica(*, modelo, condominio, usuario, observacao):
    decisao, _ = DecisaoModeloAtividade.objects.get_or_create(
        condominio=condominio,
        modelo=modelo,
        defaults={"estado": EstadoModeloAtividade.DISPONIVEL},
    )
    decisao = DecisaoModeloAtividade.objects.select_for_update().get(pk=decisao.pk)
    if decisao.estado == EstadoModeloAtividade.ATIVADA:
        raise ErroDeBiblioteca("Um modelo ativado não pode ser dispensado.")
    decisao.estado = EstadoModeloAtividade.NAO_APLICA
    decisao.rotina = None
    decisao.plano = None
    decisao.decidido_por = usuario
    decisao.observacao = (observacao or "").strip()
    decisao.save()
    decisao.full_clean()
    return decisao


@transaction.atomic
def reabrir_modelo(*, modelo, condominio, usuario):
    decisao = DecisaoModeloAtividade.objects.select_for_update().filter(
        condominio=condominio, modelo=modelo
    ).first()
    if decisao is None or decisao.estado != EstadoModeloAtividade.NAO_APLICA:
        raise ErroDeBiblioteca("Este modelo não está marcado como não aplicável.")
    decisao.estado = EstadoModeloAtividade.DISPONIVEL
    decisao.decidido_por = usuario
    decisao.observacao = ""
    decisao.save()
    decisao.full_clean()
    return decisao
