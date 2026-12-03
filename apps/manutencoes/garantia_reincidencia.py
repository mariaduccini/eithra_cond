"""Garantia, contrato e reincidência na hora de abrir ou concluir um serviço.

Três perguntas que a gestão faz ao lidar com uma manutenção, respondidas na
hora e nunca guardadas:

- o equipamento (ou o local) desta manutenção está em garantia vigente?
- ele é coberto por um contrato de manutenção vigente?
- o mesmo problema já voltou a ele nos últimos seis meses?

A cobertura vem da leitura da Governança — a mesma que a tela do ativo usa, e
que já respeita a permissão de quem pergunta. A repetição é a mesma conta da
memória do ativo: mesmo tema, mesma procedência, dentro da janela. Nada é
inventado e nada é gravado: sem vínculo e sem repetição, não há aviso.

O casamento é estrutural — equipamento, local e classificação de problema que
já existem no cadastro. Não há IA aqui.
"""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from apps.cadastros.memoria import JANELA_DA_REINCIDENCIA_DIAS, _rotulo_do_problema
from apps.demandas.models import Demanda
from apps.governanca.consultas import vigencia_dos_vinculos

# Quantas ocorrências do mesmo tema já contam como repetição na tela.
OCORRENCIAS_PARA_REINCIDENCIA = 2

# Quantas contam como achado de atenção no Inspetor: o que já passou de duas.
OCORRENCIAS_PARA_ACHADO = 3

# Quantos links de ocorrências cada aviso carrega. O resto é histórico.
LIMITE_DE_LINKS = 5


def cobertura_do_servico(manutencao, usuario) -> dict:
    """A garantia e o contrato vigentes que cobrem este equipamento ou local.

    A resposta respeita a permissão de Governança de quem pergunta: sem
    permissão, não há cobertura a mostrar — saber de um contrato não é
    informação de quem não responde por ele.
    """
    vinculos = vigencia_dos_vinculos(
        usuario=usuario,
        condominio=manutencao.condominio,
        equipamento_id=manutencao.equipamento_id or None,
        local_id=manutencao.local_id or None,
    )
    if not vinculos["pode_consultar"]:
        return {"garantia": None, "contrato": None}
    return {
        "garantia": _com_contato(_vigente(vinculos["garantias"])),
        "contrato": _com_contato(_vigente(vinculos["contratos"])),
    }


def _vigente(itens):
    """O primeiro item que ainda está em vigor, ou nada.

    A ordem já é a de atenção da Governança, mas o vencido não é cobertura:
    acionar quem já não responde não faz sentido, então ele não gera aviso.
    """
    hoje = timezone.localdate()
    for item in itens:
        fim = item.get("fim")
        if fim is None or fim >= hoje:
            return item
    return None


def _com_contato(item):
    """Acrescenta o endereço de chamada do fornecedor, quando há número.

    O melhor esforço é o WhatsApp: o número público quando existe, senão o
    telefone. Sem número, não há botão — o aviso continua, o atalho não.
    """
    if not item:
        return None
    numero = _somente_digitos(item.get("whatsapp") or item.get("telefone") or "")
    if numero and not numero.startswith("55"):
        numero = "55" + numero
    item["chamar_url"] = f"https://wa.me/{numero}" if numero else ""
    return item


def _somente_digitos(valor) -> str:
    """Só os dígitos de um telefone, para montar o endereço de chamada."""
    return "".join(caractere for caractere in str(valor) if caractere.isdigit())


def reincidencia_da_manutencao(manutencao, *, referencia=None) -> list[dict]:
    """Os temas que já voltaram a este equipamento ou local, com a última vez.

    A procedência é o equipamento, quando existe; sem ele, o local. O tema é a
    classificação do problema da ocorrência — o mesmo critério da memória do
    ativo. Sem classificação não é tema, e um tema só não é reincidência.
    """
    ocorrencias = _ocorrencias_da_procedencia(manutencao, referencia=referencia)
    return _agrupar(ocorrencias)


def _ocorrencias_da_procedencia(manutencao, *, referencia=None):
    """As ocorrências, na janela, na procedência desta manutenção."""
    momento = referencia or timezone.now()
    inicio = momento - timedelta(days=JANELA_DA_REINCIDENCIA_DIAS)
    recorte = {"ativo": True, "criado_em__gte": inicio}
    if manutencao.equipamento_id:
        recorte["equipamento_id"] = manutencao.equipamento_id
    elif manutencao.local_id:
        recorte["local_id"] = manutencao.local_id
    else:
        return []
    return list(
        Demanda.objects.filter(**recorte)
        .exclude(tipo_problema="")
        .order_by("criado_em")
        .only("pk", "titulo", "tipo_problema", "criado_em")
    )


def _agrupar(ocorrencias) -> list[dict]:
    """Agrupa as ocorrências por tema e devolve só o que se repetiu."""
    grupos: dict[str, list] = {}
    for ocorrencia in ocorrencias:
        grupos.setdefault(ocorrencia.tipo_problema, []).append(ocorrencia)

    repetidos = []
    for tema, itens in grupos.items():
        if len(itens) < OCORRENCIAS_PARA_REINCIDENCIA:
            continue
        repetidos.append(
            {
                "tema": _rotulo_do_problema(tema),
                "quantidade": len(itens),
                "ultima": itens[-1].criado_em,
                "links": [
                    {
                        "titulo": item.titulo,
                        "url": reverse("demandas:detalhe", args=[item.pk]),
                    }
                    for item in reversed(itens[-LIMITE_DE_LINKS:])
                ],
            }
        )
    return sorted(repetidos, key=lambda item: item["quantidade"], reverse=True)


def pks_reincidentes(manutencoes, *, referencia=None) -> set:
    """Quais destas manutenções têm procedência com problema repetido.

    Uma consulta por dimensão para a página inteira — a lista não pergunta
    linha a linha. O critério é o mesmo do aviso: algum tema com duas ou mais
    ocorrências na janela, no equipamento ou no local da linha.
    """
    lista = list(manutencoes)
    if not lista:
        return set()

    equipamentos = _procedencias_repetidas(
        "equipamento",
        {item.equipamento_id for item in lista if item.equipamento_id},
        referencia=referencia,
    )
    locais = _procedencias_repetidas(
        "local",
        {item.local_id for item in lista if item.local_id},
        referencia=referencia,
    )
    return {
        item.pk
        for item in lista
        if (item.equipamento_id and item.equipamento_id in equipamentos)
        or (item.local_id and item.local_id in locais)
    }


def _procedencias_repetidas(campo, ids, *, referencia=None) -> set:
    """Os identificadores de equipamento ou local com algum tema repetido."""
    if not ids:
        return set()
    momento = referencia or timezone.now()
    inicio = momento - timedelta(days=JANELA_DA_REINCIDENCIA_DIAS)
    contagens: dict[tuple, int] = {}
    for procedencia_id, tema in (
        Demanda.objects.filter(
            ativo=True, criado_em__gte=inicio, **{f"{campo}_id__in": ids}
        )
        .exclude(tipo_problema="")
        .values_list(f"{campo}_id", "tipo_problema")
    ):
        chave = (procedencia_id, tema)
        contagens[chave] = contagens.get(chave, 0) + 1
    return {
        procedencia_id
        for (procedencia_id, _tema), quantidade in contagens.items()
        if quantidade >= OCORRENCIAS_PARA_REINCIDENCIA
    }
