"""Acionar quem atende o condomínio, no mesmo gesto do registro.

Registrar a demanda é contar o que aconteceu; acionar o fornecedor é o que
transforma o relato em chamado. Aqui ficam as duas leituras puras que sustentam
esse gesto — quem responde por este lugar ou equipamento, e que mensagem sai
para ele — e o serviço que grava o acionamento no histórico.

Nada aqui dispara sozinho: o sistema prepara os links e registra quando alguém
toca. A mensagem é de modelo fixo, sem IA, e não leva nome nem unidade de
morador: o texto que sai para o fornecedor é do condomínio, não de quem pediu.
"""
import re
from datetime import timedelta
from urllib.parse import quote

from django.utils import timezone

# O que muda a natureza do chamado. A primeira leitura que casa manda, e é ela
# que decide se a cobrança é para hoje e se o 193 precisa aparecer.
EMERGENCIAS = [
    (
        r"\bpres[oa]s?\b.*\belevador|\belevador\b.*\bpres[oa]s?\b",
        "URGENTE: passageiro preso",
        True,
    ),
    (r"\bfogo\b|\bfuma[cç]a\b|\binc[eê]ndio\b", "URGENTE: fogo ou fumaça", True),
    (r"cheiro de g[aá]s|vazamento de g[aá]s", "URGENTE: cheiro de gás", True),
    (r"vazamento grande|alagando|inundando|alagad", "URGENTE: vazamento grande", False),
    (r"sem energia|apag[aã]o|falta de energia", "URGENTE: sem energia", False),
    (r"port[aã]o travad", "URGENTE: portão travado", False),
]

# A unidade do morador sai da mensagem: o fornecedor precisa do prédio, não de
# quem reclamou.
_UNIDADE = re.compile(r"\b(apto?\.?|apartamento|unidade|ap)\s*\d{1,4}\b", re.I)
_NOMES = re.compile(
    r"\b(d[oa]s?|de)\s+[A-ZÁÉÍÓÚÂÊÔÃÕ][a-záéíóúâêôãõç]+"
    r"(\s+[A-ZÁÉÍÓÚÂÊÔÃÕ][a-záéíóúâêôãõç]+)*"
)


def emergencia(texto):
    """(rótulo, pede_193) se o relato é emergência; senão None."""
    t = (texto or "").lower()
    for padrao, rotulo, pede_193 in EMERGENCIAS:
        if re.search(padrao, t):
            return rotulo, pede_193
    return None


def _limpar(texto):
    """Tira da mensagem o que é do morador: a unidade e os nomes próprios."""
    texto = _UNIDADE.sub("unidade", texto or "")
    texto = _NOMES.sub("", texto)
    return re.sub(r"\s{2,}", " ", texto).strip(" ,.;")


def _vigentes(condominio, hoje):
    """Os contratos do condomínio que valem agora."""
    from apps.governanca.models import ContratoFornecedor

    return ContratoFornecedor.objects.do_condominio(condominio).vigentes(hoje)


def fornecedor_responsavel(demanda):
    """Quem responde por este equipamento ou lugar, na ordem que importa.

    O contrato vigente vale mais que a memória: primeiro o contrato que cobre o
    equipamento, depois o que cobre o lugar, e só então o fornecedor que atendeu
    o mesmo equipamento da última vez. Sem nada disso, não há a quem acionar.
    """
    from apps.governanca.models import ContratoEquipamento, ContratoLocal
    from apps.manutencoes.models import Manutencao

    hoje = timezone.localdate()
    if demanda.equipamento_id:
        vinculo = (
            ContratoEquipamento.objects.filter(
                equipamento_id=demanda.equipamento_id,
                contrato__in=_vigentes(demanda.condominio, hoje),
            )
            .select_related("contrato__fornecedor")
            .first()
        )
        if vinculo:
            return vinculo.contrato.fornecedor
    if demanda.local_id:
        vinculo = (
            ContratoLocal.objects.filter(
                local_id=demanda.local_id,
                contrato__in=_vigentes(demanda.condominio, hoje),
            )
            .select_related("contrato__fornecedor")
            .first()
        )
        if vinculo:
            return vinculo.contrato.fornecedor
    if demanda.equipamento_id:
        manutencao = (
            Manutencao.objects.filter(
                equipamento_id=demanda.equipamento_id, fornecedor__isnull=False
            )
            .exclude(data_conclusao__isnull=True)
            .order_by("-data_conclusao")
            .select_related("fornecedor")
            .first()
        )
        if manutencao:
            return manutencao.fornecedor
    return None


def mensagem_ao_fornecedor(demanda):
    """O texto do chamado: prédio, o que aconteceu, a urgência e o registro."""
    condominio = demanda.condominio
    partes = [f"Chamado — Condomínio {condominio.nome}, {condominio.endereco_resumido}."]
    onde = " — ".join(
        p
        for p in (
            getattr(demanda.equipamento, "nome", ""),
            getattr(demanda.local, "nome", ""),
        )
        if p
    )
    resumo = _limpar(demanda.titulo)
    partes.append(f"{onde}: {resumo}." if onde else f"{resumo}.")
    urgente = emergencia(f"{demanda.titulo} {demanda.descricao}")
    if urgente:
        partes.append(urgente[0] + ".")
    if condominio.telefone_administrativo:
        partes.append(f"Contato no local: {condominio.telefone_formatado}.")
    partes.append(f"Registro {str(demanda.pk)[:8]}.")
    return " ".join(partes)


def acoes(demanda, fornecedor):
    """Os links prontos do acionamento. Nada dispara sozinho."""
    texto = mensagem_ao_fornecedor(demanda)
    urgente = emergencia(f"{demanda.titulo} {demanda.descricao}")
    nome = ""
    if fornecedor:
        nome = fornecedor.nome_fantasia or fornecedor.nome_razao_social
    lista = []
    if fornecedor and fornecedor.telefone_24h:
        lista.append(
            {
                "meio": "ligacao",
                "rotulo": f"Ligar para {nome} (24h)",
                "href": f"tel:{fornecedor.telefone_24h}",
                "icone": "bx-phone-call",
            }
        )
    if urgente and urgente[1]:
        lista.append(
            {"meio": "193", "rotulo": "Ligar 193", "href": "tel:193", "icone": "bx-first-aid"}
        )
    if fornecedor and fornecedor.whatsapp_chamado:
        lista.append(
            {
                "meio": "whatsapp",
                "rotulo": "WhatsApp",
                "href": f"https://wa.me/{fornecedor.whatsapp_chamado}?text={quote(texto)}",
                "icone": "bxl-whatsapp",
            }
        )
    if fornecedor and fornecedor.email:
        assunto = quote(
            f"Chamado — {demanda.condominio.nome} — "
            f"{getattr(demanda.equipamento, 'nome', '') or demanda.titulo}"
        )
        lista.append(
            {
                "meio": "email",
                "rotulo": "E-mail",
                "href": f"mailto:{fornecedor.email}?subject={assunto}&body={quote(texto)}",
                "icone": "bx-envelope",
            }
        )
    return lista


def registrar_acionamento(*, demanda, usuario, fornecedor, meio, pela_portaria=False):
    """Grava o acionamento: o histórico, a espera e o prazo da cobrança.

    O prazo é por data — emergência é hoje, o resto é amanhã —, e a demanda
    passa a esperar pelo fornecedor. Quem acionou fica no histórico: é a
    procedência do ato, nunca uma promessa de que ele funcionou.
    """
    from apps.demandas import services as sv
    from apps.demandas.constants import AguardandoTipo, TipoEventoDemanda

    hora = timezone.localtime().strftime("%H:%M")
    if fornecedor:
        nome = fornecedor.nome_fantasia or fornecedor.nome_razao_social
    else:
        nome = "fornecedor"
    rotulos = {
        "ligacao": "por telefone",
        "whatsapp": "por WhatsApp",
        "email": "por e-mail",
        "193": "(193 acionado)",
    }
    prefixo = "Portaria acionou" if pela_portaria else "Acionado"
    texto = f"{prefixo} {nome} {rotulos.get(meio, '')} às {hora}"

    demanda.aguardando_tipo = AguardandoTipo.FORNECEDOR
    urgente = emergencia(f"{demanda.titulo} {demanda.descricao}")
    demanda.prazo_proxima_acao = timezone.localdate() + (
        timedelta() if urgente else timedelta(days=1)
    )
    demanda.save(update_fields=["aguardando_tipo", "prazo_proxima_acao", "atualizado_em"])
    return sv._registrar(demanda, usuario, TipoEventoDemanda.OBSERVACAO, texto)
