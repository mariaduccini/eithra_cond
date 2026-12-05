"""O resumo da manhã: o que pede ação hoje, lido por regra e enviado por e-mail.

É a leitura que a síndica e a supervisão recebem às 7h sem abrir o sistema. Não
há IA aqui: cada bloco sai de uma pergunta que um domínio já sabe responder —
os achados urgentes do Inspetor, as demandas vencidas, as manutenções previstas
para hoje, os vencimentos dos próximos dias, as encomendas paradas na portaria,
as câmeras críticas sem imagem e o que os moradores disseram não estar
resolvido. Bloco sem item não aparece; sem nenhum bloco, a resposta é uma frase.

Nenhuma regra mora neste módulo: ele só reúne as respostas e monta o texto. O
que é dado pessoal de morador fica de fora — onde é inevitável, aparece o
destino ("apto"), nunca o nome.
"""
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from apps.condominios.constants import Papel
from apps.condominios.models import AcessoUsuarioCondominio, Condominio
from apps.demandas.constants import AvaliacaoMorador
from apps.demandas.models import AcompanhamentoMorador, Demanda
from apps.governanca.vencimentos import vencimentos_proximos
from apps.inspecao.models import AchadoInspecao, Gravidade, SituacaoAchado
from apps.manutencoes.atencao import TipoAtencao, obter_atencoes_de_manutencoes
from apps.portaria.constants import TIPOS_DE_ENTREGA
from apps.portaria.models import AcessoPortaria
from apps.vision.constants import EstadoCamera
from apps.vision.models import ConfiguracaoCamera

# A frase quando nada pede ação — e a única coisa que o e-mail diz nesse caso.
FRASE_SEM_URGENCIA = "Nada urgente hoje."

# Quem recebe: quem responde pelo condomínio — a síndica e a supervisão.
PAPEIS_QUE_RECEBEM = frozenset({Papel.SINDICA, Papel.SUPERVISORA})

# Os limites de leitura de cada bloco. Valem para o resumo, não para as telas
# de origem: aqui cabe o essencial, e a tela mostra o resto.
LIMITE_URGENTES = 3
LIMITE_ATRASADAS = 3
DIAS_DE_ENCOMENDA_PARADA = 3
DIAS_DE_VENCIMENTO = 7


@dataclass(frozen=True)
class BlocoDoResumo:
    """Um bloco do resumo, já apresentável: o título, o ícone e as linhas."""

    chave: str
    titulo: str
    icone: str
    itens: tuple[str, ...]


@dataclass(frozen=True)
class ResumoDaManha:
    """O resumo de um condomínio, pronto para virar e-mail ou tela."""

    condominio: Condominio
    blocos: tuple[BlocoDoResumo, ...]
    urgentes: int
    atrasadas: int

    @property
    def vazio(self) -> bool:
        return not self.blocos

    @property
    def assunto(self) -> str:
        """"Rio Vermelho · hoje: 2 urgentes, 5 atrasadas"."""
        partes = []
        if self.urgentes:
            partes.append(
                f"{self.urgentes} urgente" + ("s" if self.urgentes != 1 else "")
            )
        if self.atrasadas:
            partes.append(
                f"{self.atrasadas} atrasada" + ("s" if self.atrasadas != 1 else "")
            )
        base = f"{self.condominio.nome} · hoje"
        return f"{base}: {', '.join(partes)}" if partes else base

    @property
    def endereco_do_sistema(self) -> str:
        """O endereço do sistema pelo túnel, quando configurado."""
        base = (getattr(settings, "EITHRA_URL_PUBLICA", "") or "").rstrip("/")
        return f"{base}{reverse('core:home')}"


def montar_resumo(condominio, hoje=None) -> ResumoDaManha:
    """Reúne, por regra, o que pede ação hoje neste condomínio."""
    referencia = hoje or timezone.localdate()

    blocos = []
    if bloco := _bloco_urgentes_do_inspetor(condominio):
        blocos.append(bloco)
    atrasadas = _demandas_atrasadas(condominio, referencia)
    if atrasadas is not None:
        blocos.append(atrasadas[0])
    if bloco := _bloco_manutencoes_de_hoje(condominio, referencia):
        blocos.append(bloco)
    if bloco := _bloco_vencimentos(condominio, referencia):
        blocos.append(bloco)
    if bloco := _bloco_encomendas_paradas(condominio, referencia):
        blocos.append(bloco)
    if bloco := _bloco_cameras_criticas(condominio):
        blocos.append(bloco)
    if bloco := _bloco_avaliacoes_de_ontem(condominio, referencia):
        blocos.append(bloco)

    return ResumoDaManha(
        condominio=condominio,
        blocos=tuple(blocos),
        urgentes=_contar_urgentes(condominio),
        atrasadas=atrasadas[1] if atrasadas else 0,
    )


def _contar_urgentes(condominio) -> int:
    return AchadoInspecao.objects.filter(
        condominio=condominio,
        gravidade=Gravidade.URGENTE,
        situacao=SituacaoAchado.ABERTO,
    ).count()


def _bloco_urgentes_do_inspetor(condominio):
    achados = AchadoInspecao.objects.filter(
        condominio=condominio,
        gravidade=Gravidade.URGENTE,
        situacao=SituacaoAchado.ABERTO,
    ).order_by("primeira_vez_em")[:LIMITE_URGENTES]
    itens = tuple(achado.titulo for achado in achados)
    if not itens:
        return None
    return BlocoDoResumo(
        chave="urgentes",
        titulo="Urgentes do Inspetor",
        icone="bx-error-circle",
        itens=itens,
    )


def _demandas_atrasadas(condominio, hoje):
    """Devolve ``(bloco, total)`` ou ``None`` quando não há atraso."""
    atrasadas = (
        Demanda.objects.filter(condominio=condominio)
        .vencidas(hoje)
        .order_by("prazo")
    )
    total = atrasadas.count()
    if not total:
        return None
    itens = tuple(demanda.titulo for demanda in atrasadas[:LIMITE_ATRASADAS])
    bloco = BlocoDoResumo(
        chave="atrasadas",
        titulo="Demandas atrasadas",
        icone="bx-task",
        itens=itens,
    )
    return bloco, total


def _bloco_manutencoes_de_hoje(condominio, hoje):
    atencoes = obter_atencoes_de_manutencoes(
        condominios=[condominio], hoje=hoje
    )
    itens = tuple(
        atencao.titulo for atencao in atencoes if atencao.tipo == TipoAtencao.HOJE
    )
    if not itens:
        return None
    return BlocoDoResumo(
        chave="manutencoes",
        titulo="Manutenções previstas para hoje",
        icone="bx-calendar-check",
        itens=itens,
    )


def _bloco_vencimentos(condominio, hoje):
    itens = tuple(
        f"{item['titulo']} — {item['quando']}"
        for item in vencimentos_proximos(condominio, hoje)
        if item["dias"] <= DIAS_DE_VENCIMENTO
    )
    if not itens:
        return None
    return BlocoDoResumo(
        chave="vencimentos",
        titulo=f"Vencimentos em até {DIAS_DE_VENCIMENTO} dias",
        icone="bx-calendar-x",
        itens=itens,
    )


def _bloco_encomendas_paradas(condominio, hoje):
    limite = hoje - timedelta(days=DIAS_DE_ENCOMENDA_PARADA)
    encomendas = (
        AcessoPortaria.objects.do_condominio(condominio)
        .abertas()
        .filter(tipo_acesso__in=TIPOS_DE_ENTREGA, entrada_em__date__lt=limite)
        .order_by("entrada_em")
    )
    # Sem nome de morador: só o tipo da entrega e o destino (o apto).
    itens = tuple(
        f"{acesso.get_tipo_acesso_display()} · {acesso.destino_para_exibir}"
        for acesso in encomendas
    )
    if not itens:
        return None
    return BlocoDoResumo(
        chave="encomendas",
        titulo="Encomendas paradas há mais de 3 dias",
        icone="bx-package",
        itens=itens,
    )


def _bloco_cameras_criticas(condominio):
    cameras = ConfiguracaoCamera.objects.filter(
        equipamento__condominio=condominio,
        critica=True,
        estado__in=(EstadoCamera.SEM_IMAGEM, EstadoCamera.SEM_CONEXAO),
    ).select_related("equipamento")
    itens = tuple(
        f"{camera.equipamento.nome} — {camera.get_estado_display()}"
        for camera in cameras
    )
    if not itens:
        return None
    return BlocoDoResumo(
        chave="cameras",
        titulo="Câmeras críticas sem imagem",
        icone="bx-video-off",
        itens=itens,
    )


def _bloco_avaliacoes_de_ontem(condominio, hoje):
    ontem = hoje - timedelta(days=1)
    avaliacoes = (
        AcompanhamentoMorador.objects.filter(
            demanda__condominio=condominio,
            avaliacao=AvaliacaoMorador.NAO_RESOLVIDO,
            avaliado_em__date=ontem,
        )
        .select_related("demanda")
        .order_by("avaliado_em")
    )
    # Só o assunto da demanda: quem respondeu é dado do morador e não entra.
    itens = tuple(
        avaliacao.demanda.titulo
        for avaliacao in avaliacoes
        if avaliacao.demanda_id
    )
    if not itens:
        return None
    return BlocoDoResumo(
        chave="avaliacoes",
        titulo="Moradores disseram que não resolveu ontem",
        icone="bx-message-square-x",
        itens=itens,
    )


def destinatarios_do_resumo(condominio) -> list:
    """Quem recebe o resumo: a síndica e a supervisão do condomínio.

    Só vínculos ativos de gente ativa e com e-mail. Uma pessoa com dois papéis
    no mesmo condomínio não entra duas vezes.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return []
    acessos = (
        AcessoUsuarioCondominio.objects.filter(
            condominio=condominio,
            ativo=True,
            papel__in=PAPEIS_QUE_RECEBEM,
            usuario__is_active=True,
        )
        .select_related("usuario")
        .order_by("usuario__full_name")
    )
    vistos = {}
    for acesso in acessos:
        usuario = acesso.usuario
        if usuario.email and usuario.pk not in vistos:
            vistos[usuario.pk] = usuario
    return list(vistos.values())


def pode_ver_resumo(usuario, condominio) -> bool:
    """Diz se a pessoa recebe o resumo deste condomínio."""
    if condominio is None or not getattr(usuario, "pk", None):
        return False
    return AcessoUsuarioCondominio.objects.filter(
        usuario=usuario,
        condominio=condominio,
        ativo=True,
        papel__in=PAPEIS_QUE_RECEBEM,
    ).exists()


def texto_do_resumo(resumo: ResumoDaManha) -> str:
    """O resumo em texto puro, para quem lê e-mail sem HTML."""
    if resumo.vazio:
        return f"{resumo.condominio.nome} — {FRASE_SEM_URGENCIA}\n\n{resumo.endereco_do_sistema}"
    linhas = [f"{resumo.condominio.nome} — o que pede ação hoje", ""]
    for bloco in resumo.blocos:
        linhas.append(bloco.titulo)
        linhas.extend(f"  - {item}" for item in bloco.itens)
        linhas.append("")
    linhas.append(f"Abra o sistema: {resumo.endereco_do_sistema}")
    return "\n".join(linhas)


def html_do_resumo(resumo: ResumoDaManha) -> str:
    """O resumo em HTML simples — títulos, listas e um link para o sistema."""
    endereco = resumo.endereco_do_sistema
    partes = [f"<h2>{_escapar(resumo.condominio.nome)}</h2>"]
    if resumo.vazio:
        partes.append(f"<p>{FRASE_SEM_URGENCIA}</p>")
    else:
        partes.append("<p>O que pede ação hoje:</p>")
        for bloco in resumo.blocos:
            partes.append(f"<h3>{_escapar(bloco.titulo)}</h3><ul>")
            partes.extend(f"<li>{_escapar(item)}</li>" for item in bloco.itens)
            partes.append("</ul>")
    partes.append(f'<p><a href="{_escapar(endereco)}">Abrir o Eithra</a></p>')
    return "".join(partes)


def enviar_resumo_da_manha(condominio, hoje=None) -> int:
    """Envia o resumo por e-mail e devolve quantos destinatários receberam.

    A entrega usa o e-mail configurado no ambiente (SMTP do ``.env.local``),
    sem guardar senha nenhuma no código. Sem destinatário, nada é enviado.
    """
    resumo = montar_resumo(condominio, hoje)
    destinatarios = destinatarios_do_resumo(condominio)
    if not destinatarios:
        return 0
    mensagem = EmailMultiAlternatives(
        subject=resumo.assunto,
        body=texto_do_resumo(resumo),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[usuario.email for usuario in destinatarios],
    )
    mensagem.attach_alternative(html_do_resumo(resumo), "text/html")
    return mensagem.send()


def condominios_por_referencia(valor=None):
    """Os condomínios a resumir: um só por id ou nome, ou todos os ativos."""
    if not valor:
        return Condominio.objects.filter(ativo=True).order_by("nome")
    try:
        identificador = UUID(str(valor))
    except (ValueError, TypeError, AttributeError):
        return Condominio.objects.filter(nome__iexact=str(valor)).order_by("nome")
    return Condominio.objects.filter(pk=identificador)


def _escapar(texto) -> str:
    return escape(str(texto))
