"""As regras do Inspetor do prédio, todas em um lugar.

Cada regra olha um domínio — documentos, equipamentos, planos, contratos,
demandas — e responde à mesma pergunta: *isto está em ordem?* A resposta é uma
lista de **achados**, cada um com gravidade, título, motivo e uma chave estável
que não muda entre rodadas. Nada aqui chama IA: o que decide o que está vencido,
sem documento, sem preventiva ou parado são estas regras.

Acrescentar uma conferência é acrescentar um item às listas de dados abaixo —
``DOCUMENTOS_OBRIGATORIOS`` e ``EQUIPAMENTOS_QUE_EXIGEM_PREVENTIVA`` —, sem
tocar no serviço que grava nem na tela que mostra.

A IA local, quando existe, só escreve o resumo em linguagem simples e as
perguntas para a síndica. Ela nunca escolhe o que é achado.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import timedelta

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.cadastros.models import Equipamento, TipoEquipamento
from apps.core import backup_verificacao
from apps.demandas.constants import AreaDemanda, RiscoDemanda, TipoProblema
from apps.demandas.models import Demanda
from apps.governanca.models import (
    ContratoFornecedor,
    DocumentoOperacional,
    TipoDocumento,
)
from apps.manutencoes.models import PlanoPreventivo

from .models import Ficha, Gravidade

# Quantos dias antes do vencimento o achado passa a avisar.
DIAS_DE_AVISO = 30

# Quanto tempo uma demanda crítica pode ficar parada antes de virar achado.
DIAS_DE_DEMANDA_PARADA = 7

# Quantos dias sem verificar o backup antes de o Inspetor avisar.
DIAS_SEM_VERIFICAR_BACKUP = 8

# ---------------------------------------------------------------------------
# Apoio de texto
# ---------------------------------------------------------------------------


def _normalizado(texto) -> str:
    """Texto sem acento, minúsculo, com hífen e apóstrofo virados espaço.

    É a forma usada para casar nomes: "Laudo de Inspeção Predial" e "laudo de
    inspecao predial" são a mesma coisa. O hífen vira espaço para que
    "para-raios" e "porta corta-fogo" possam ser procurados como palavras.
    """
    forma = unicodedata.normalize("NFKD", str(texto or ""))
    sem_marcas = "".join(c for c in forma if not unicodedata.combining(c))
    return re.sub(r"[-'’]", " ", sem_marcas).lower()


def _contem(texto, palavras) -> bool:
    """Diz se alguma das palavras aparece inteira no texto."""
    alvo = _normalizado(texto)
    return any(
        re.search(rf"\b{re.escape(_normalizado(palavra))}s?\b", alvo)
        for palavra in palavras
    )


# ---------------------------------------------------------------------------
# a) Documentos obrigatórios
# ---------------------------------------------------------------------------
#
# Sem documento ativo do tipo, o achado é "Sem documento". A urgência de faltar
# vem da lista; a de vencer não: documento vencido é sempre urgente, e vencendo
# em até 30 dias é sempre atenção. O Manual do Proprietário e o Habite-se não
# vencem — são entregues uma vez e ficam.
DOCUMENTOS_OBRIGATORIOS = (
    {
        "nome": "Laudo de inspeção predial",
        "ficha": Ficha.PREDIAL,
        "gravidade_sem": Gravidade.URGENTE,
    },
    {"nome": "AVCB", "ficha": Ficha.INCENDIO, "gravidade_sem": Gravidade.URGENTE},
    {
        "nome": "Relatório de manutenção de extintores",
        "ficha": Ficha.INCENDIO,
        "gravidade_sem": Gravidade.URGENTE,
    },
    {
        "nome": "Relatório de inspeção/ensaio de mangueiras",
        "ficha": Ficha.INCENDIO,
        "gravidade_sem": Gravidade.ATENCAO,
    },
    {
        "nome": "Relatório de manutenção do alarme",
        "ficha": Ficha.INCENDIO,
        "gravidade_sem": Gravidade.ATENCAO,
    },
    {"nome": "Laudo de SPDA", "ficha": Ficha.SPDA, "gravidade_sem": Gravidade.ATENCAO},
    {
        "nome": "Laudo de estanqueidade de gás",
        "ficha": Ficha.GAS,
        "gravidade_sem": Gravidade.ATENCAO,
    },
    {
        "nome": "Laudo de fachada",
        "ficha": Ficha.FACHADA,
        "gravidade_sem": Gravidade.ATENCAO,
    },
    {
        "nome": "Manual do Proprietário",
        "ficha": Ficha.GERAL,
        "gravidade_sem": Gravidade.ATENCAO,
    },
    {"nome": "Habite-se", "ficha": Ficha.GERAL, "gravidade_sem": Gravidade.ATENCAO},
    {
        "nome": "Apólice de seguro",
        "ficha": Ficha.GERAL,
        "gravidade_sem": Gravidade.URGENTE,
    },
)


def _achado(*, ficha, regra, gravidade, titulo, motivo, objeto_tipo, objeto_id):
    """Monta um achado com a chave estável e o resto que a tela mostra."""
    return {
        "chave": f"{ficha}:{regra}:{objeto_tipo}:{objeto_id}",
        "ficha": ficha,
        "regra": regra,
        "gravidade": gravidade,
        "titulo": titulo,
        "motivo": motivo,
        "objeto_tipo": objeto_tipo,
        "objeto_id": str(objeto_id),
    }


def _documentos(condominio, hoje):
    achados = []
    tipos = list(TipoDocumento.objects.filter(condominio=condominio, ativo=True))
    por_nome = {_normalizado(tipo.nome): tipo for tipo in tipos}

    for exigencia in DOCUMENTOS_OBRIGATORIOS:
        tipo = por_nome.get(_normalizado(exigencia["nome"]))
        if tipo is None:
            # Sem o tipo cadastrado não há como cobrar o documento sem inventar
            # cadastro. O tipo obrigatório é criado pela migração de dados.
            continue

        documentos = list(
            DocumentoOperacional.objects.filter(
                condominio=condominio, tipo_documento=tipo, ativo=True
            )
        )
        ficha = exigencia["ficha"]
        if not documentos:
            achados.append(
                _achado(
                    ficha=ficha,
                    regra="sem_documento",
                    gravidade=exigencia["gravidade_sem"],
                    titulo=tipo.nome,
                    motivo="Sem documento",
                    objeto_tipo="tipo_documento",
                    objeto_id=tipo.pk,
                )
            )
            continue

        if not tipo.exige_validade:
            continue

        com_validade = [d for d in documentos if d.data_validade]
        if not com_validade:
            continue

        # Vale o documento que vence mais tarde: enquanto um estiver em ordem,
        # o requisito está atendido.
        melhor = max(com_validade, key=lambda item: item.data_validade)
        dias = (melhor.data_validade - hoje).days
        if dias < 0:
            achados.append(
                _achado(
                    ficha=ficha,
                    regra="documento_vencido",
                    gravidade=Gravidade.URGENTE,
                    titulo=tipo.nome,
                    motivo=f"Vencido em {melhor.data_validade:%d/%m/%Y}",
                    objeto_tipo="tipo_documento",
                    objeto_id=tipo.pk,
                )
            )
        elif dias <= DIAS_DE_AVISO:
            achados.append(
                _achado(
                    ficha=ficha,
                    regra="documento_vencendo",
                    gravidade=Gravidade.ATENCAO,
                    titulo=tipo.nome,
                    motivo=f"Vence em {melhor.data_validade:%d/%m/%Y}",
                    objeto_tipo="tipo_documento",
                    objeto_id=tipo.pk,
                )
            )

    return achados


# ---------------------------------------------------------------------------
# b) Equipamentos que exigem preventiva
# ---------------------------------------------------------------------------
#
# O que a palavra representa, em qual ficha, e se é item de segurança contra
# incêndio — os de incêndio faltarem é urgente; os demais pedem atenção. Os
# iguais viram um achado só: "Extintores do 1º ao 16º andar", nunca 60 linhas.
EQUIPAMENTOS_QUE_EXIGEM_PREVENTIVA = (
    ("extintor", "Extintores", Ficha.INCENDIO, True),
    ("mangueira", "Mangueiras", Ficha.INCENDIO, True),
    ("hidrante", "Hidrantes", Ficha.INCENDIO, True),
    ("alarme", "Alarmes", Ficha.INCENDIO, True),
    ("iluminacao de emergencia", "Iluminação de emergência", Ficha.INCENDIO, True),
    ("porta corta fogo", "Portas corta-fogo", Ficha.INCENDIO, True),
    ("spda", "SPDA", Ficha.SPDA, True),
    ("para raios", "Para-raios", Ficha.SPDA, True),
    ("bomba", "Bombas", Ficha.GERAL, False),
    ("gerador", "Geradores", Ficha.GERAL, False),
    ("caixa d agua", "Caixas d'água", Ficha.GERAL, False),
    ("reservatorio", "Reservatórios", Ficha.GERAL, False),
    ("elevador", "Elevadores", Ficha.GERAL, False),
)


def _texto_do_equipamento(equipamento) -> str:
    tipo = getattr(equipamento.tipo_equipamento, "nome", "") if equipamento.tipo_equipamento else ""
    return f"{equipamento.nome or ''} {equipamento.tipo_texto or ''} {tipo}"


def _faixa_de_locais(nomes):
    """Resume os locais de um grupo: "1º ao 16º andar" quando formam uma fila."""
    unicos = sorted({nome.strip() for nome in nomes if nome and nome.strip()})
    padrao = re.compile(r"^(\d+)\s*(?:º|°|ª|o|a)?\s*(.*)$")
    numeros, sufixos = [], set()
    for nome in unicos:
        casado = padrao.match(_normalizado(nome))
        if not casado:
            return _lista_de_locais(unicos)
        numeros.append(int(casado.group(1)))
        sufixos.add(casado.group(2).strip())
    if len(sufixos) == 1 and numeros == list(range(min(numeros), max(numeros) + 1)):
        sufixo = next(iter(sufixos))
        return f"{min(numeros)}º ao {max(numeros)}º" + (f" {sufixo}" if sufixo else "")
    return _lista_de_locais(unicos)


def _lista_de_locais(nomes):
    if len(nomes) > 4:
        return ", ".join(nomes[:4]) + f" e mais {len(nomes) - 4}"
    return ", ".join(nomes)


def _equipamentos(condominio, hoje):
    equipamentos = list(
        Equipamento.objects.filter(condominio=condominio, ativo=True).select_related(
            "local", "tipo_equipamento"
        )
    )
    planos = list(
        PlanoPreventivo.objects.filter(condominio=condominio, ativo=True)
    )

    grupos = {}
    for equipamento in equipamentos:
        texto = _texto_do_equipamento(equipamento)
        for termo, rotulo, ficha, de_incendio in EQUIPAMENTOS_QUE_EXIGEM_PREVENTIVA:
            if not _contem(texto, [termo]):
                continue
            do_equipamento = [
                plano
                for plano in planos
                if plano.equipamento_id == equipamento.pk
                or (
                    equipamento.local_id
                    and plano.local_id == equipamento.local_id
                )
            ]
            estado = "ok"
            mais_atrasado = None
            if not do_equipamento:
                estado = "sem"
            else:
                com_data = [p for p in do_equipamento if p.proxima_data_prevista]
                mais_atrasado = min(com_data, key=lambda p: p.proxima_data_prevista, default=None)
                if mais_atrasado is not None and mais_atrasado.proxima_data_prevista < hoje:
                    estado = "vencida"
            if estado != "ok":
                chave = (termo, ficha, rotulo, de_incendio, estado)
                grupo = grupos.setdefault(
                    chave, {"itens": [], "plano": mais_atrasado}
                )
                grupo["itens"].append(equipamento)
                if estado == "vencida" and mais_atrasado is not None:
                    anterior = grupo["plano"]
                    if anterior is None or mais_atrasado.proxima_data_prevista < anterior.proxima_data_prevista:
                        grupo["plano"] = mais_atrasado
            break

    achados = []
    for (termo, ficha, rotulo, de_incendio, estado), grupo in grupos.items():
        locais = [
            getattr(item.local, "nome", "")
            for item in grupo["itens"]
            if item.local_id
        ]
        faixa = _faixa_de_locais(locais) if locais else ""
        gravidade = Gravidade.URGENTE if de_incendio else Gravidade.ATENCAO
        if estado == "sem":
            titulo = f"{rotulo}{' — ' + faixa if faixa else ''}: sem manutenção preventiva"
            motivo = "Sem plano preventivo ativo"
        else:
            dia = grupo["plano"].proxima_data_prevista if grupo["plano"] else hoje
            titulo = f"{rotulo}{' — ' + faixa if faixa else ''}: preventiva vencida"
            motivo = f"Preventiva vencida desde {dia:%d/%m/%Y}"
        achados.append(
            _achado(
                ficha=ficha,
                regra="sem_preventiva" if estado == "sem" else "preventiva_vencida",
                gravidade=gravidade,
                titulo=titulo,
                motivo=motivo,
                objeto_tipo="equipamento",
                objeto_id=termo,
            )
        )
    return achados


# ---------------------------------------------------------------------------
# c) Foto de referência vencida
# ---------------------------------------------------------------------------


def _fotos(condominio, hoje):
    """Confere a foto de referência, quando o cadastro souber dessa regra.

    O ``TipoEquipamento`` ainda não guarda de quanto em quanto tempo a foto de
    referência deve ser trocada. Enquanto o campo não existir, a regra não
    dispara e nada quebra — é a própria falta de campo que responde "não se
    aplica".
    """
    if not hasattr(TipoEquipamento, "foto_a_cada_meses"):
        return []
    if not hasattr(Equipamento, "foto_em"):
        return []

    achados = []
    tipos = TipoEquipamento.objects.filter(condominio=condominio, ativo=True)
    for tipo in tipos:
        meses = getattr(tipo, "foto_a_cada_meses", None)
        if not meses:
            continue
        limite = hoje - timedelta(days=30 * int(meses))
        equipamentos = Equipamento.objects.filter(
            condominio=condominio, ativo=True, tipo_equipamento=tipo
        )
        vencidos = [e for e in equipamentos if getattr(e, "foto_em", None) and e.foto_em < limite]
        if vencidos:
            achados.append(
                _achado(
                    ficha=Ficha.GERAL,
                    regra="foto_vencida",
                    gravidade=Gravidade.INFO,
                    titulo=f"Foto de referência de {tipo.nome}",
                    motivo="Foto de referência vencida",
                    objeto_tipo="tipo_equipamento",
                    objeto_id=tipo.pk,
                )
            )
    return achados


# ---------------------------------------------------------------------------
# d) Contratos
# ---------------------------------------------------------------------------


def _contratos(condominio, hoje):
    achados = []
    vencidos = ContratoFornecedor.objects.filter(
        condominio=condominio, ativo=True, data_fim__lt=hoje
    ).select_related("fornecedor")
    for contrato in vencidos:
        objeto = (contrato.objeto or "contrato").strip()
        achados.append(
            _achado(
                ficha=Ficha.GERAL,
                regra="contrato_vencido",
                gravidade=Gravidade.ATENCAO,
                titulo=f"Contrato vencido: {objeto}",
                motivo=f"Venceu em {contrato.data_fim:%d/%m/%Y}",
                objeto_tipo="contrato",
                objeto_id=contrato.pk,
            )
        )
    return achados


# ---------------------------------------------------------------------------
# e) Demandas críticas paradas
# ---------------------------------------------------------------------------

# Palavras no título que fazem uma demanda parada merecer atenção imediata.
# "gás" também aparece como risco/tipo próprio; aqui cobre o relato solto.
PALAVRAS_CRITICAS_NO_TITULO = (
    "gas",
    "queda",
    "desprendimento",
    "fachada",
    "elevador preso",
    "curto",
)

RISCOS_CRITICOS = (RiscoDemanda.INCENDIO, RiscoDemanda.ESTRUTURAL, RiscoDemanda.ELETRICO)


def _ficha_da_demanda(demanda) -> str:
    """Em qual ficha uma demanda crítica parada aparece."""
    if demanda.tipo_problema == TipoProblema.INCENDIO or demanda.risco == RiscoDemanda.INCENDIO:
        return Ficha.INCENDIO
    if _contem(demanda.titulo, ["gas"]):
        return Ficha.INCENDIO
    if demanda.risco == RiscoDemanda.ESTRUTURAL or _contem(
        demanda.titulo, ["queda", "desprendimento", "fachada"]
    ):
        return Ficha.PREDIAL
    return Ficha.GERAL


def _demandas(condominio, hoje):
    limite = hoje - timedelta(days=DIAS_DE_DEMANDA_PARADA)
    abertas = (
        Demanda.objects.filter(condominio=condominio, ativo=True)
        .abertas()
        .exclude(area=AreaDemanda.ADMINISTRATIVA)
        .filter(atualizado_em__date__lt=limite)
    )
    achados = []
    for demanda in abertas:
        critica = (
            demanda.tipo_problema == TipoProblema.INCENDIO
            or demanda.risco in RISCOS_CRITICOS
            or _contem(demanda.titulo, PALAVRAS_CRITICAS_NO_TITULO)
        )
        if not critica:
            continue
        ficha = _ficha_da_demanda(demanda)
        achados.append(
            _achado(
                ficha=ficha,
                regra="demanda_parada",
                gravidade=Gravidade.URGENTE,
                titulo=demanda.titulo,
                motivo=f"Demanda parada desde {timezone.localtime(demanda.atualizado_em):%d/%m/%Y}",
                objeto_tipo="demanda",
                objeto_id=demanda.pk,
            )
        )
    return achados


# ---------------------------------------------------------------------------
# f) Reincidência do mesmo problema no mesmo equipamento
# ---------------------------------------------------------------------------
#
# O mesmo problema voltando ao mesmo equipamento em poucos meses é sinal de que
# a causa não foi tratada. Passando de três ocorrências na janela da memória, o
# Inspetor avisa. Reaproveita a janela e o rótulo da memória do ativo: nada é
# inventado, só conta o que já está cadastrado.


def _reincidencia(condominio, hoje):
    from apps.cadastros.memoria import JANELA_DA_REINCIDENCIA_DIAS, _rotulo_do_problema
    from apps.manutencoes.garantia_reincidencia import OCORRENCIAS_PARA_ACHADO

    limite = timezone.now() - timedelta(days=JANELA_DA_REINCIDENCIA_DIAS)
    ocorrencias = (
        Demanda.objects.filter(
            condominio=condominio,
            ativo=True,
            criado_em__gte=limite,
            equipamento__isnull=False,
        )
        .exclude(tipo_problema="")
        .select_related("equipamento")
    )
    contagens = {}
    equipamentos = {}
    for demanda in ocorrencias:
        chave = (demanda.equipamento_id, demanda.tipo_problema)
        contagens[chave] = contagens.get(chave, 0) + 1
        equipamentos[demanda.equipamento_id] = demanda.equipamento

    achados = []
    for (equipamento_id, tema), quantidade in contagens.items():
        if quantidade < OCORRENCIAS_PARA_ACHADO:
            continue
        equipamento = equipamentos.get(equipamento_id)
        nome = getattr(equipamento, "nome", "") or "equipamento"
        achados.append(
            _achado(
                ficha=Ficha.GERAL,
                regra="reincidencia_do_equipamento",
                gravidade=Gravidade.ATENCAO,
                titulo=f"Reincidência: {nome}",
                motivo=f"{quantidade}ª vez com {_rotulo_do_problema(tema)} em 6 meses",
                objeto_tipo="equipamento",
                objeto_id=equipamento_id,
            )
        )
    return achados


# ---------------------------------------------------------------------------
# A conferência inteira
# ---------------------------------------------------------------------------


def _backups(condominio, hoje):
    """Avisa quando o backup faz tempo que não é aberto e conferido.

    Não é um achado de um condomínio, é do sistema todo — mas aparece na ficha
    Geral porque é ali que a gestão olha o que precisa de atenção. O que decide
    é o registro da última verificação: nunca verificada, falhada ou vencida
    avisam; só a verificação recente e bem-sucedida cala o achado.
    """
    if not backup_verificacao.precisa_avisar(dias=DIAS_SEM_VERIFICAR_BACKUP):
        return []

    registro = backup_verificacao.ultima()
    if not registro:
        motivo = "Nenhum backup foi verificado ainda."
    elif not registro.get("ok"):
        motivo = "A última verificação de backup falhou."
    else:
        quando = parse_datetime(str(registro.get("quando") or ""))
        if quando is None:
            motivo = "A última verificação de backup não tem data legível."
        else:
            if timezone.is_naive(quando):
                quando = timezone.make_aware(quando)
            motivo = f"Última verificação em {timezone.localtime(quando):%d/%m/%Y}."

    return [
        _achado(
            ficha=Ficha.GERAL,
            regra="backup_desatualizado",
            gravidade=Gravidade.ATENCAO,
            titulo="Backup não verificado há mais de 8 dias",
            motivo=motivo,
            objeto_tipo="backup",
            objeto_id="eithra",
        )
    ]


def conferir(condominio, hoje=None):
    """Roda todas as regras e devolve a lista de achados, sem gravar nada.

    A leitura é pura: recebe o condomínio, o dia de referência e devolve os
    achados que as regras encontraram. Quem grava é ``servicos.inspecionar``.
    """
    if hoje is None:
        from django.utils import timezone

        hoje = timezone.localdate()

    achados = []
    achados += _documentos(condominio, hoje)
    achados += _equipamentos(condominio, hoje)
    achados += _fotos(condominio, hoje)
    achados += _contratos(condominio, hoje)
    achados += _demandas(condominio, hoje)
    achados += _reincidencia(condominio, hoje)
    achados += _backups(condominio, hoje)
    return achados


# A ordem em que as fichas aparecem na tela: o que é de incêndio e de segurança
# estrutural vem antes; o "geral" fecha a lista.
ORDEM_DAS_FICHAS = (
    Ficha.INCENDIO,
    Ficha.PREDIAL,
    Ficha.SPDA,
    Ficha.GAS,
    Ficha.FACHADA,
    Ficha.GERAL,
)

PESO_DA_GRAVIDADE = {
    Gravidade.URGENTE: 0,
    Gravidade.ATENCAO: 1,
    Gravidade.INFO: 2,
}
