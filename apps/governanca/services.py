"""Operações do domínio de governança.

Contrato, garantia e documento são obrigações com prazo. Aqui ficam as decisões
que não podem depender da tela: o que pode ser registrado, o que precisa ser
dito junto e o que a gestão não pode deixar pela metade.

Três ideias governam o arquivo:

1. **A garantia diz o que cobre.** Uma garantia em uso não termina uma operação
   sem pelo menos um equipamento, uma manutenção ou um item de compra ligado a
   ela. Isto vive aqui, e não no banco, porque a regra olha para outra tabela —
   o tempo em que ela fica sem cobertura é o tempo da própria transação, nunca
   um estado em que a gestão encontre o registro depois.
2. **Nada muda pela metade.** A entidade e os seus vínculos são gravados numa
   transação só: ou o contrato fica com os equipamentos que ele cobre, ou nada
   é gravado.
3. **O condomínio é o mesmo em toda relação.** Tipo, fornecedor, equipamento,
   local, rotina e item de compra são conferidos contra o condomínio do
   registro. Divergência é recusa, nunca ajuste silencioso.

A situação de vigência não é guardada em lugar nenhum: ela é lida do prazo, na
hora. E o valor do contrato é informação operacional — diz quanto se paga, não
substitui a contabilidade.
"""
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.balancos.models import BalancoMensal
from apps.cadastros.models import Fornecedor
from apps.core import memoria
from apps.core.constants import (
    EntidadeImportacaoHistorica,
    ResultadoImportacaoHistorica,
)
from apps.core.models import ItemImportacaoHistorica, VinculoImportacaoHistorica
from apps.demandas.models import Demanda
from apps.estoque.models import ItemCompra

from . import arquivos, importacao, propostas
from .constants import (
    OrigemDoPrazo,
    SituacaoAta,
    SituacaoImportacaoAta,
    SituacaoItemAta,
    SituacaoProposta,
    StatusProjeto,
    TipoItemAta,
    TipoItemProjeto,
)
from .models import (
    Ata,
    ContratoEquipamento,
    ContratoFornecedor,
    ContratoLocal,
    ContratoRotina,
    DocumentoContrato,
    DocumentoEquipamento,
    DocumentoFornecedor,
    DocumentoGarantia,
    DocumentoOperacional,
    Garantia,
    GarantiaEquipamento,
    GarantiaItemCompra,
    GarantiaManutencao,
    HistoricoItemAta,
    ImportacaoAta,
    ItemAta,
    Projeto,
    ProjetoDemanda,
    ProjetoItem,
    PropostaFornecedor,
    TipoContrato,
    TipoDocumento,
    VinculoDocumentoTecnico,
)


class ErroDeGovernanca(Exception):
    """Uma decisão do domínio de governança que a gestão precisa saber."""


def _primeiro_recado(erro: ValidationError) -> str:
    """A primeira frase humana de um erro de validação do modelo."""
    if hasattr(erro, "message_dict"):
        for mensagens in erro.message_dict.values():
            if mensagens:
                return mensagens[0]
    if erro.messages:
        return erro.messages[0]
    return "Não foi possível guardar o registro."


def _validar(instancia) -> None:
    """Confere a coerência do registro e traduz a recusa para a gestão."""
    try:
        instancia.full_clean()
    except ValidationError as erro:
        raise ErroDeGovernanca(_primeiro_recado(erro)) from erro


def _aplicar(objeto, dados: dict):
    """Aplica ao registro o que o formulário já validou e grava uma vez só."""
    for campo, valor in dados.items():
        setattr(objeto, campo, valor)
    _validar(objeto)
    objeto.save()
    return objeto


def _exigir_condominio(condominio) -> None:
    """Sem condomínio resolvido não há operação: a fronteira é o condomínio."""
    if condominio is None or not getattr(condominio, "pk", None):
        raise ErroDeGovernanca("Não foi possível saber de qual condomínio é isto.")


def _exigir_autor(criado_por) -> None:
    """Sem autor identificado não há cadastro operacional.

    Quem registra um contrato dentro do Eithra é uma pessoa autenticada, e o
    registro guarda quem foi. O único caminho que dispensa autor é a
    incorporação de contrato que já existia antes do sistema.
    """
    if criado_por is None or not getattr(criado_por, "pk", None):
        raise ErroDeGovernanca("Não foi possível saber quem está cadastrando.")


def _condominio_id_do_alvo(alvo):
    """O condomínio a que o alvo pertence.

    O item de compra não tem condomínio próprio: ele pertence ao da compra que
    o trouxe. Perguntar por ele é perguntar pela compra.
    """
    if isinstance(alvo, ItemCompra):
        return alvo.compra.condominio_id
    return getattr(alvo, "condominio_id", None)


def _conferir_mesmo_condominio(alvos, condominio_id, recado: str) -> list:
    """Recusa quando algum alvo escolhido não é do condomínio do registro."""
    escolhidos = [alvo for alvo in alvos if alvo is not None]
    for alvo in escolhidos:
        if _condominio_id_do_alvo(alvo) != condominio_id:
            raise ErroDeGovernanca(recado)
    return escolhidos


def _sincronizar(*, modelo, campo_pai, pai, campo_alvo, alvos) -> None:
    """Ajusta os vínculos do pai para exatamente os alvos escolhidos.

    Acrescenta o que passou a existir e retira o que deixou de existir. O que
    sai é a linha do vínculo, nunca o objeto apontado: o equipamento continua
    no condomínio depois que o contrato deixa de cobri-lo.
    """
    atuais = {
        getattr(vinculo, f"{campo_alvo}_id"): vinculo
        for vinculo in modelo.objects.filter(**{campo_pai: pai})
    }
    desejados = {alvo.pk: alvo for alvo in alvos}

    for chave in atuais.keys() - desejados.keys():
        atuais[chave].delete()
    for chave in desejados.keys() - atuais.keys():
        modelo.objects.create(**{campo_pai: pai, campo_alvo: desejados[chave]})


# -- Tipos de contrato e de documento -------------------------------------------


@transaction.atomic
def criar_tipo_contrato(*, condominio, criado_por, dados: dict) -> TipoContrato:
    """Registra um tipo de contrato novo no condomínio."""
    tipo = TipoContrato(condominio=condominio, criado_por=criado_por, **dados)
    _validar(tipo)
    tipo.save()
    return tipo


@transaction.atomic
def editar_tipo_contrato(*, tipo: TipoContrato, dados: dict) -> TipoContrato:
    """Atualiza o nome e a descrição de um tipo de contrato."""
    return _aplicar(tipo, dados)


@transaction.atomic
def criar_tipo_documento(*, condominio, criado_por, dados: dict) -> TipoDocumento:
    """Registra um tipo de documento novo no condomínio."""
    tipo = TipoDocumento(condominio=condominio, criado_por=criado_por, **dados)
    _validar(tipo)
    tipo.save()
    return tipo


@transaction.atomic
def editar_tipo_documento(*, tipo: TipoDocumento, dados: dict) -> TipoDocumento:
    """Atualiza o tipo de documento, inclusive a sua regra de validade."""
    return _aplicar(tipo, dados)


@transaction.atomic
def definir_ativo_tipo(*, tipo, ativo: bool):
    """Tira um tipo de circulação, ou o devolve, sem apagar o que já o usa."""
    tipo.ativo = bool(ativo)
    tipo.save(update_fields=["ativo", "atualizado_em"])
    return tipo


# -- Contratos ------------------------------------------------------------------


def _gravar_contrato(
    *,
    condominio,
    criado_por,
    dados: dict,
    equipamentos=(),
    locais=(),
    rotinas=(),
) -> ContratoFornecedor:
    """Grava o contrato com o que ele cobre, numa transação só.

    O trabalho é o mesmo venha o contrato do cadastro comum ou do histórico do
    condomínio. Quem decide se o autor é obrigatório é quem chama: o cadastro
    comum exige, a incorporação histórica não tem autor para exigir.
    """
    _exigir_condominio(condominio)
    equipamentos = _conferir_mesmo_condominio(
        equipamentos,
        condominio.pk,
        "Um dos equipamentos escolhidos não é deste condomínio.",
    )
    locais = _conferir_mesmo_condominio(
        locais, condominio.pk, "Um dos locais escolhidos não é deste condomínio."
    )
    rotinas = _conferir_mesmo_condominio(
        rotinas, condominio.pk, "Uma das rotinas escolhidas não é deste condomínio."
    )

    contrato = ContratoFornecedor(
        condominio=condominio, criado_por=criado_por, **dados
    )
    _validar(contrato)
    contrato.save()

    _sincronizar(
        modelo=ContratoEquipamento,
        campo_pai="contrato",
        pai=contrato,
        campo_alvo="equipamento",
        alvos=equipamentos,
    )
    _sincronizar(
        modelo=ContratoLocal,
        campo_pai="contrato",
        pai=contrato,
        campo_alvo="local",
        alvos=locais,
    )
    _sincronizar(
        modelo=ContratoRotina,
        campo_pai="contrato",
        pai=contrato,
        campo_alvo="rotina",
        alvos=rotinas,
    )
    return contrato


@transaction.atomic
def criar_contrato(
    *,
    condominio,
    criado_por,
    dados: dict,
    equipamentos=(),
    locais=(),
    rotinas=(),
) -> ContratoFornecedor:
    """Registra um contrato novo com o que ele cobre, numa transação só.

    Quem cadastra é quem responde pelo registro: sem autor identificado o
    cadastro é recusado. Contrato que já existia antes do Eithra não entra por
    aqui — para esse caso existe a incorporação histórica, que registra a fonte.
    """
    _exigir_autor(criado_por)
    return _gravar_contrato(
        condominio=condominio,
        criado_por=criado_por,
        dados=dados,
        equipamentos=equipamentos,
        locais=locais,
        rotinas=rotinas,
    )


@transaction.atomic
def criar_contrato_historico_importado(
    *,
    condominio,
    item: ItemImportacaoHistorica,
    dados: dict,
    equipamentos=(),
    locais=(),
    rotinas=(),
) -> ContratoFornecedor:
    """Incorpora um contrato que já existia antes de o condomínio usar o Eithra.

    É o único caminho que grava um contrato sem autor, e ele existe porque a
    situação é real: o contrato é anterior ao sistema, e não houve pessoa
    autenticada que o tivesse cadastrado aqui. Inventar um autor seria mentir
    sobre quem fez o quê.

    O que sustenta o registro no lugar do autor é a fonte: o item da carga diz
    de onde o contrato veio, e o vínculo gravado na mesma transação liga os
    dois. Sem item não há incorporação — um contrato sem autor e sem fonte
    ficaria sem explicação nenhuma.

    Nada mais é relaxado: condomínio, fornecedor, prazo e cobertura continuam
    sendo conferidos como no cadastro comum.
    """
    _exigir_condominio(condominio)
    if item is None or not getattr(item, "pk", None):
        raise ErroDeGovernanca("Diga de qual registro do histórico o contrato veio.")
    _conferir_mesmo_condominio(
        [item], condominio.pk, "O registro do histórico não é deste condomínio."
    )

    contrato = _gravar_contrato(
        condominio=condominio,
        criado_por=None,
        dados=dados,
        equipamentos=equipamentos,
        locais=locais,
        rotinas=rotinas,
    )
    VinculoImportacaoHistorica.objects.registrar_vinculo(
        item=item,
        entidade_destino=EntidadeImportacaoHistorica.CONTRATO_FORNECEDOR,
        destino_id=contrato.pk,
        resultado=ResultadoImportacaoHistorica.CRIADO,
    )
    return contrato


@transaction.atomic
def editar_contrato(
    *,
    contrato: ContratoFornecedor,
    dados: dict,
    equipamentos=None,
    locais=None,
    rotinas=None,
) -> ContratoFornecedor:
    """Atualiza o contrato e os objetos que ele cobre.

    Só os conjuntos informados são ajustados: quem edita apenas o cabeçalho não
    mexe, por acidente, nos vínculos que já existiam.
    """
    contrato = _aplicar(contrato, dados)

    if equipamentos is not None:
        _sincronizar(
            modelo=ContratoEquipamento,
            campo_pai="contrato",
            pai=contrato,
            campo_alvo="equipamento",
            alvos=_conferir_mesmo_condominio(
                equipamentos,
                contrato.condominio_id,
                "Um dos equipamentos escolhidos não é deste condomínio.",
            ),
        )
    if locais is not None:
        _sincronizar(
            modelo=ContratoLocal,
            campo_pai="contrato",
            pai=contrato,
            campo_alvo="local",
            alvos=_conferir_mesmo_condominio(
                locais,
                contrato.condominio_id,
                "Um dos locais escolhidos não é deste condomínio.",
            ),
        )
    if rotinas is not None:
        _sincronizar(
            modelo=ContratoRotina,
            campo_pai="contrato",
            pai=contrato,
            campo_alvo="rotina",
            alvos=_conferir_mesmo_condominio(
                rotinas,
                contrato.condominio_id,
                "Uma das rotinas escolhidas não é deste condomínio.",
            ),
        )
    return contrato


@transaction.atomic
def definir_ativo_contrato(*, contrato: ContratoFornecedor, ativo: bool):
    """Encerra a vigência de um contrato, ou a devolve, sem apagar o histórico."""
    contrato.ativo = bool(ativo)
    contrato.save(update_fields=["ativo", "atualizado_em"])
    return contrato


# -- Garantias ------------------------------------------------------------------


def cobertura_da_garantia(garantia: Garantia) -> int:
    """Quantos objetos esta garantia cobre, somando os três tipos de vínculo."""
    if garantia is None or not getattr(garantia, "pk", None):
        return 0
    return (
        GarantiaEquipamento.objects.filter(garantia=garantia).count()
        + GarantiaManutencao.objects.filter(garantia=garantia).count()
        + GarantiaItemCompra.objects.filter(garantia=garantia).count()
    )


def _exigir_cobertura(*, garantia: Garantia) -> None:
    """Recusa uma garantia em uso que não diga o que cobre.

    A garantia pode ficar sem cobertura enquanto a operação está acontecendo —
    ela é criada e os vínculos chegam logo depois, na mesma transação. O que não
    pode é a operação terminar assim: uma garantia ativa que não cobre nada não
    responde à única pergunta que se faz a uma garantia.
    """
    if not garantia.ativo:
        return
    if cobertura_da_garantia(garantia) == 0:
        raise ErroDeGovernanca(
            "Uma garantia em uso precisa cobrir pelo menos um equipamento, uma "
            "manutenção ou um item de compra. Escolha o que ela cobre, ou "
            "deixe a garantia inativa."
        )


@transaction.atomic
def criar_garantia(
    *,
    condominio,
    criado_por,
    dados: dict,
    equipamentos=(),
    manutencoes=(),
    itens_de_compra=(),
) -> Garantia:
    """Registra uma garantia com o que ela cobre, numa transação só."""
    _exigir_condominio(condominio)
    equipamentos = _conferir_mesmo_condominio(
        equipamentos,
        condominio.pk,
        "Um dos equipamentos escolhidos não é deste condomínio.",
    )
    manutencoes = _conferir_mesmo_condominio(
        manutencoes,
        condominio.pk,
        "Uma das manutenções escolhidas não é deste condomínio.",
    )
    itens_de_compra = _conferir_mesmo_condominio(
        itens_de_compra,
        condominio.pk,
        "Um dos itens de compra escolhidos não é deste condomínio.",
    )

    garantia = Garantia(condominio=condominio, criado_por=criado_por, **dados)
    _validar(garantia)
    garantia.save()

    _sincronizar(
        modelo=GarantiaEquipamento,
        campo_pai="garantia",
        pai=garantia,
        campo_alvo="equipamento",
        alvos=equipamentos,
    )
    _sincronizar(
        modelo=GarantiaManutencao,
        campo_pai="garantia",
        pai=garantia,
        campo_alvo="manutencao",
        alvos=manutencoes,
    )
    _sincronizar(
        modelo=GarantiaItemCompra,
        campo_pai="garantia",
        pai=garantia,
        campo_alvo="item_compra",
        alvos=itens_de_compra,
    )

    _exigir_cobertura(garantia=garantia)
    return garantia


@transaction.atomic
def editar_garantia(
    *,
    garantia: Garantia,
    dados: dict,
    equipamentos=None,
    manutencoes=None,
    itens_de_compra=None,
) -> Garantia:
    """Atualiza a garantia e os objetos que ela cobre.

    Só os conjuntos informados são ajustados. Ao final, a garantia continua
    tendo de dizer o que cobre enquanto estiver em uso.
    """
    garantia = _aplicar(garantia, dados)

    if equipamentos is not None:
        _sincronizar(
            modelo=GarantiaEquipamento,
            campo_pai="garantia",
            pai=garantia,
            campo_alvo="equipamento",
            alvos=_conferir_mesmo_condominio(
                equipamentos,
                garantia.condominio_id,
                "Um dos equipamentos escolhidos não é deste condomínio.",
            ),
        )
    if manutencoes is not None:
        _sincronizar(
            modelo=GarantiaManutencao,
            campo_pai="garantia",
            pai=garantia,
            campo_alvo="manutencao",
            alvos=_conferir_mesmo_condominio(
                manutencoes,
                garantia.condominio_id,
                "Uma das manutenções escolhidas não é deste condomínio.",
            ),
        )
    if itens_de_compra is not None:
        _sincronizar(
            modelo=GarantiaItemCompra,
            campo_pai="garantia",
            pai=garantia,
            campo_alvo="item_compra",
            alvos=_conferir_mesmo_condominio(
                itens_de_compra,
                garantia.condominio_id,
                "Um dos itens de compra escolhidos não é deste condomínio.",
            ),
        )

    _exigir_cobertura(garantia=garantia)
    return garantia


@transaction.atomic
def definir_ativo_garantia(*, garantia: Garantia, ativo: bool):
    """Devolve a garantia ao uso somente se ela ainda disser o que cobre."""
    garantia.ativo = bool(ativo)
    garantia.save(update_fields=["ativo", "atualizado_em"])
    _exigir_cobertura(garantia=garantia)
    return garantia


# -- Documentos -----------------------------------------------------------------


@transaction.atomic
def criar_documento(
    *,
    condominio,
    criado_por,
    dados: dict,
    fornecedores=(),
    contratos=(),
    equipamentos=(),
    garantias=(),
) -> DocumentoOperacional:
    """Registra um documento e os contextos em que ele vale, numa transação só."""
    _exigir_condominio(condominio)
    fornecedores = _conferir_mesmo_condominio(
        fornecedores,
        condominio.pk,
        "Um dos fornecedores escolhidos não é deste condomínio.",
    )
    contratos = _conferir_mesmo_condominio(
        contratos, condominio.pk, "Um dos contratos escolhidos não é deste condomínio."
    )
    equipamentos = _conferir_mesmo_condominio(
        equipamentos,
        condominio.pk,
        "Um dos equipamentos escolhidos não é deste condomínio.",
    )
    garantias = _conferir_mesmo_condominio(
        garantias, condominio.pk, "Uma das garantias escolhidas não é deste condomínio."
    )

    documento = DocumentoOperacional(
        condominio=condominio, criado_por=criado_por, **dados
    )
    _validar(documento)
    documento.save()

    _sincronizar(
        modelo=DocumentoFornecedor,
        campo_pai="documento",
        pai=documento,
        campo_alvo="fornecedor",
        alvos=fornecedores,
    )
    _sincronizar(
        modelo=DocumentoContrato,
        campo_pai="documento",
        pai=documento,
        campo_alvo="contrato",
        alvos=contratos,
    )
    _sincronizar(
        modelo=DocumentoEquipamento,
        campo_pai="documento",
        pai=documento,
        campo_alvo="equipamento",
        alvos=equipamentos,
    )
    _sincronizar(
        modelo=DocumentoGarantia,
        campo_pai="documento",
        pai=documento,
        campo_alvo="garantia",
        alvos=garantias,
    )
    return documento


@transaction.atomic
def editar_documento(
    *,
    documento: DocumentoOperacional,
    dados: dict,
    fornecedores=None,
    contratos=None,
    equipamentos=None,
    garantias=None,
) -> DocumentoOperacional:
    """Atualiza o documento e os contextos em que ele vale."""
    documento = _aplicar(documento, dados)

    if fornecedores is not None:
        _sincronizar(
            modelo=DocumentoFornecedor,
            campo_pai="documento",
            pai=documento,
            campo_alvo="fornecedor",
            alvos=_conferir_mesmo_condominio(
                fornecedores,
                documento.condominio_id,
                "Um dos fornecedores escolhidos não é deste condomínio.",
            ),
        )
    if contratos is not None:
        _sincronizar(
            modelo=DocumentoContrato,
            campo_pai="documento",
            pai=documento,
            campo_alvo="contrato",
            alvos=_conferir_mesmo_condominio(
                contratos,
                documento.condominio_id,
                "Um dos contratos escolhidos não é deste condomínio.",
            ),
        )
    if equipamentos is not None:
        _sincronizar(
            modelo=DocumentoEquipamento,
            campo_pai="documento",
            pai=documento,
            campo_alvo="equipamento",
            alvos=_conferir_mesmo_condominio(
                equipamentos,
                documento.condominio_id,
                "Um dos equipamentos escolhidos não é deste condomínio.",
            ),
        )
    if garantias is not None:
        _sincronizar(
            modelo=DocumentoGarantia,
            campo_pai="documento",
            pai=documento,
            campo_alvo="garantia",
            alvos=_conferir_mesmo_condominio(
                garantias,
                documento.condominio_id,
                "Uma das garantias escolhidas não é deste condomínio.",
            ),
        )
    return documento


@transaction.atomic
def definir_ativo_documento(*, documento: DocumentoOperacional, ativo: bool):
    """Tira um documento de circulação, ou o devolve, sem apagar o registro."""
    documento.ativo = bool(ativo)
    documento.save(update_fields=["ativo", "atualizado_em"])
    return documento


# -- Acervo técnico -------------------------------------------------------------
#
# A prancha é um documento como qualquer outro; o que a distingue é a disciplina
# e o que ela cobre. Registrar uma prancha é dizer a que locais e equipamentos
# ela se aplica e, quando for o caso, qual revisão ela substitui — a antiga não
# é apagada, continua acessível pelo seu link.

# Um acervo tem um tipo só: a prancha não escolhe tipo, o domínio dá o dela.
NOME_DO_TIPO_DO_ACERVO = "Prancha técnica"


def _tipo_do_acervo(condominio, criado_por) -> TipoDocumento:
    """O tipo de documento das pranchas deste condomínio, criado na primeira vez.

    Ter um tipo só para as pranchas mantém o acervo coeso e tira da tela uma
    escolha que não é da gestão: quem registra uma planta não decide o tipo, o
    acervo decide. Uma prancha não vence por si, então o tipo não exige validade.
    """
    tipo = TipoDocumento.objects.do_condominio(condominio).filter(
        nome=NOME_DO_TIPO_DO_ACERVO
    ).first()
    if tipo is not None:
        return tipo
    tipo = TipoDocumento(
        condominio=condominio,
        nome=NOME_DO_TIPO_DO_ACERVO,
        exige_validade=False,
        criado_por=criado_por,
    )
    _validar(tipo)
    tipo.save()
    return tipo


@transaction.atomic
def criar_prancha(
    *,
    condominio,
    criado_por,
    dados: dict,
    locais=(),
    equipamentos=(),
    substitui=None,
) -> DocumentoOperacional:
    """Registra uma prancha do acervo e as ligações que a situam."""
    _exigir_condominio(condominio)
    _exigir_autor(criado_por)
    locais = _conferir_mesmo_condominio(
        locais, condominio.pk, "Um dos locais escolhidos não é deste condomínio."
    )
    equipamentos = _conferir_mesmo_condominio(
        equipamentos, condominio.pk, "Um dos equipamentos escolhidos não é deste condomínio."
    )

    documento = DocumentoOperacional(
        condominio=condominio,
        criado_por=criado_por,
        tipo_documento=_tipo_do_acervo(condominio, criado_por),
        **dados,
    )
    _validar(documento)
    documento.save()

    if locais:
        documento.locais.set(locais)
    if equipamentos:
        documento.equipamentos.set(equipamentos)

    _apontar_substituicao(
        documento=documento, substitui=substitui, condominio=condominio
    )
    memoria.invalidar(condominio)
    return documento


@transaction.atomic
def editar_prancha(
    *,
    documento: DocumentoOperacional,
    dados: dict,
    locais=None,
    equipamentos=None,
    substitui=None,
) -> DocumentoOperacional:
    """Corrige a prancha e as ligações dela."""
    documento = _aplicar(documento, dados)

    if locais is not None:
        documento.locais.set(
            _conferir_mesmo_condominio(
                locais,
                documento.condominio_id,
                "Um dos locais escolhidos não é deste condomínio.",
            )
        )
    if equipamentos is not None:
        documento.equipamentos.set(
            _conferir_mesmo_condominio(
                equipamentos,
                documento.condominio_id,
                "Um dos equipamentos escolhidos não é deste condomínio.",
            )
        )

    _apontar_substituicao(
        documento=documento, substitui=substitui, condominio=documento.condominio
    )
    memoria.invalidar(documento.condominio)
    return documento


def _apontar_substituicao(*, documento, substitui, condominio) -> None:
    """Faz a revisão antiga apontar para a nova, sem apagá-la.

    A revisão substituída continua existindo e continua acessível pelo próprio
    link — ela apenas sai da lista principal, atrás de "ver revisões antigas".
    """
    if substitui is None:
        return
    if substitui.pk == documento.pk:
        raise ErroDeGovernanca("Uma prancha não substitui a si mesma.")
    if substitui.condominio_id != condominio.pk:
        raise ErroDeGovernanca("A prancha substituída não é deste condomínio.")
    if substitui.disciplina != documento.disciplina:
        raise ErroDeGovernanca("A prancha substituída é de outra disciplina.")
    substitui.substituido_por = documento
    substitui.save(update_fields=["substituido_por", "atualizado_em"])


@transaction.atomic
def ligar_documento_tecnico(
    *, documento: DocumentoOperacional, criado_por, demanda=None, manutencao=None, projeto=None
) -> VinculoDocumentoTecnico:
    """Liga um documento técnico a uma demanda, manutenção ou projeto.

    O vínculo diz a que fato este documento responde — é o que faz a prancha do
    hidrante aparecer na demanda do hidrante. Vale exatamente um alvo.
    """
    _exigir_autor(criado_por)
    vinculo = VinculoDocumentoTecnico(
        documento=documento,
        demanda=demanda,
        manutencao=manutencao,
        projeto=projeto,
        criado_por=criado_por,
    )
    _validar(vinculo)
    vinculo.save()
    return vinculo


@transaction.atomic
def remover_documento_tecnico(
    *, documento: DocumentoOperacional, demanda=None, manutencao=None, projeto=None
) -> int:
    """Remove a ligação de um documento com um fato — nunca o documento nem o fato."""
    removidos, _ = VinculoDocumentoTecnico.objects.filter(
        documento=documento,
        demanda=demanda,
        manutencao=manutencao,
        projeto=projeto,
    ).delete()
    return removidos


# -- Projetos -------------------------------------------------------------------
#
# O projeto é a obra tocada aos poucos: etapas que se abrem em entregas, cada
# uma com o seu valor e o seu fornecedor. O andamento de uma entrega é um toque
# que a faz andar — aguardando, em estudo, em andamento, concluída —, e o
# progresso do projeto é a leitura disso, nunca um campo guardado. Cancelar não
# é um passo do ciclo: é uma saída, e por isso vive à parte.

# A ordem em que um toque faz a entrega andar. Do último passo, o toque volta ao
# primeiro — é o que permite desfazer um engano sem abrir mão da leitura simples.
ORDEM_DO_ANDAMENTO = (
    StatusProjeto.AGUARDANDO,
    StatusProjeto.EM_ESTUDO,
    StatusProjeto.EM_ANDAMENTO,
    StatusProjeto.CONCLUIDO,
)


def proximo_status(status: str) -> str:
    """O próximo passo do andamento, na ordem; do último, volta ao primeiro."""
    if status not in ORDEM_DO_ANDAMENTO:
        return ORDEM_DO_ANDAMENTO[0]
    indice = ORDEM_DO_ANDAMENTO.index(status)
    return ORDEM_DO_ANDAMENTO[(indice + 1) % len(ORDEM_DO_ANDAMENTO)]


@transaction.atomic
def avancar_status_item(*, item: ProjetoItem) -> ProjetoItem:
    """Faz a entrega andar um passo na ordem do ciclo do andamento."""
    item.status = proximo_status(item.status)
    item.save(update_fields=["status", "atualizado_em"])
    return item


@transaction.atomic
def cancelar_item(*, item: ProjetoItem) -> ProjetoItem:
    """Tira a entrega do ciclo sem apagá-la: cancelado é uma saída, não um passo."""
    item.status = StatusProjeto.CANCELADO
    item.save(update_fields=["status", "atualizado_em"])
    return item


@transaction.atomic
def definir_valores_item(
    *,
    item: ProjetoItem,
    valor_previsto,
    valor_contratado,
    fornecedor=None,
) -> ProjetoItem:
    """Grava o previsto, o contratado e o fornecedor direto na linha da entrega.

    Vazio é vazio: um campo sem resposta fica nulo, e não vira zero — a soma do
    projeto só enxerga o que existe.
    """
    _conferir_mesmo_condominio(
        [fornecedor],
        item.projeto.condominio_id,
        "O fornecedor escolhido não é deste condomínio.",
    )
    item.valor_previsto = valor_previsto
    item.valor_contratado = valor_contratado
    item.fornecedor = fornecedor
    item.save(
        update_fields=[
            "valor_previsto",
            "valor_contratado",
            "fornecedor",
            "atualizado_em",
        ]
    )
    return item


@transaction.atomic
def abrir_demanda_na_etapa(
    *,
    projeto: Projeto,
    etapa: ProjetoItem,
    criado_por,
    titulo: str = "",
) -> Demanda:
    """Abre uma demanda já ligada ao projeto, com o título prefixado pela etapa.

    A etapa é o contexto do trabalho: a demanda nasce sabendo a que parte da
    obra ela serve. O vínculo é explícito, em ``ProjetoDemanda`` — a demanda
    continua sendo a mesma coisa de sempre, só passa a alimentar o projeto.
    """
    from apps.demandas.services import criar_demanda

    _exigir_condominio(projeto.condominio)
    _exigir_autor(criado_por)
    assunto = (titulo or "").strip()
    titulo_final = f"{etapa.nome}: {assunto}" if assunto else etapa.nome
    demanda = criar_demanda(
        condominio=projeto.condominio,
        criado_por=criado_por,
        titulo=titulo_final,
        descricao=f"Aberta a partir do projeto {projeto.nome}, na etapa {etapa.nome}.",
    )
    ProjetoDemanda.objects.create(projeto=projeto, demanda=demanda)
    return demanda


# -- O projeto pela própria tela ------------------------------------------------
#
# Criar o projeto, abrir etapas e entregas e juntar dois projetos são decisões do
# domínio, e não da tela. Aqui ficam as regras que não podem depender do
# navegador: a identificação que se gera sozinha, o que é etapa e o que é
# entrega, e o que acontece com os itens e as demandas quando um projeto é
# absorvido por outro.

# A identificação do projeto nasce do próximo número livre do condomínio:
# PRJ-001, PRJ-002… Ela nunca vem do navegador e nunca se repete.
PREFIXO_DE_PROJETO = "PRJ-"
FORMATO_DE_IDENTIFICACAO = "{prefixo}{numero:03d}"
_NUMERO_DE_IDENTIFICACAO = re.compile(r"^PRJ-(\d+)$", re.IGNORECASE)


def proxima_identificacao(condominio) -> str:
    """O próximo número livre de identificação de projeto neste condomínio."""
    numeros = []
    for identificacao in Projeto.objects.filter(condominio=condominio).values_list(
        "identificacao", flat=True
    ):
        casado = _NUMERO_DE_IDENTIFICACAO.match((identificacao or "").strip())
        if casado:
            numeros.append(int(casado.group(1)))
    return FORMATO_DE_IDENTIFICACAO.format(
        prefixo=PREFIXO_DE_PROJETO, numero=max(numeros, default=0) + 1
    )


@transaction.atomic
def criar_projeto(
    *,
    condominio,
    criado_por,
    nome: str,
    descricao: str = "",
    data_inicio=None,
    data_prevista_fim=None,
    classe: str | None = None,
    fonte_do_valor: str | None = None,
) -> Projeto:
    """Abre um projeto novo, já com identificação e em estudo.

    A classe e a fonte do valor entram como o formulário as leu; quem não
    escolheu nada fica com o padrão do domínio — melhoria e estimativa.
    """
    _exigir_condominio(condominio)
    _exigir_autor(criado_por)
    projeto = Projeto(
        condominio=condominio,
        criado_por=criado_por,
        nome=nome,
        descricao=descricao,
        data_inicio=data_inicio,
        data_prevista_fim=data_prevista_fim,
        identificacao=proxima_identificacao(condominio),
        status=StatusProjeto.EM_ESTUDO,
    )
    if classe:
        projeto.classe = classe
    if fonte_do_valor:
        projeto.fonte_do_valor = fonte_do_valor
    _validar(projeto)
    projeto.save()
    return projeto


@transaction.atomic
def editar_projeto(*, projeto: Projeto, dados: dict) -> Projeto:
    """Corrige os detalhes do projeto — nome, descrição e prazos."""
    return _aplicar(projeto, dados)


@transaction.atomic
def definir_status_projeto(*, projeto: Projeto, status: str) -> Projeto:
    """Declara o ponto do andamento do projeto.

    Quando a obra entra em andamento, as demandas que estavam no plano voltam
    para a lista ativa: a obra aprovada é a resposta que elas esperavam. Nada é
    apagado — cada demanda registra no próprio histórico que voltou.
    """
    projeto.status = status
    projeto.save(update_fields=["status", "atualizado_em"])
    if status == StatusProjeto.EM_ANDAMENTO:
        _devolver_demandas_do_plano(projeto)
    return projeto


def _devolver_demandas_do_plano(projeto: Projeto) -> None:
    """Tira do plano as demandas da obra que entrou em andamento.

    A demanda ligada a um projeto vai para o plano quando é sugerida; aprovada a
    obra, ela volta a ser conduzida pela operação. Cada uma ganha o próprio
    evento no histórico — o gatilho move muitas, mas a memória é de cada uma.
    """
    from apps.demandas.models import Demanda
    from apps.demandas.services import voltar_do_plano

    momento = timezone.localtime(timezone.now()).strftime("%d/%m")
    demandas = Demanda.objects.filter(
        projetos_vinculados__projeto=projeto, sugestao_para_plano=True
    ).distinct()
    for demanda in demandas:
        voltar_do_plano(
            demanda,
            descricao=f"Voltou: obra aprovada/em andamento em {momento}",
        )


def _proxima_ordem(projeto: Projeto, parent=None) -> int:
    """A ordem que põe a linha nova no fim do seu nível."""
    irmaos = ProjetoItem.objects.filter(projeto=projeto, parent=parent)
    ultima = irmaos.order_by("-ordem").values_list("ordem", flat=True).first()
    return (ultima or 0) + 1


@transaction.atomic
def criar_etapa(*, projeto: Projeto, nome: str) -> ProjetoItem:
    """Abre uma etapa no fim do projeto."""
    etapa = ProjetoItem(
        projeto=projeto,
        tipo=TipoItemProjeto.ETAPA,
        nome=nome,
        ordem=_proxima_ordem(projeto),
    )
    _validar(etapa)
    etapa.save()
    return etapa


@transaction.atomic
def criar_entrega(
    *, projeto: Projeto, etapa: ProjetoItem, nome: str, valor_previsto=None
) -> ProjetoItem:
    """Abre uma entrega no fim de uma etapa existente."""
    entrega = ProjetoItem(
        projeto=projeto,
        parent=etapa,
        tipo=TipoItemProjeto.ENTREGA,
        nome=nome,
        valor_previsto=valor_previsto,
        ordem=_proxima_ordem(projeto, parent=etapa),
    )
    _validar(entrega)
    entrega.save()
    return entrega


@transaction.atomic
def renomear_item(*, item: ProjetoItem, nome: str) -> ProjetoItem:
    """Muda o nome de uma etapa ou entrega, sem tocar no resto da linha."""
    item.nome = nome
    _validar(item)
    item.save(update_fields=["nome", "atualizado_em"])
    return item


@transaction.atomic
def juntar_projetos(*, origem: Projeto, destino: Projeto) -> Projeto:
    """Move tudo do projeto de origem para o destino e cancela a origem.

    Nada é apagado: as etapas e as entregas passam a pertencer ao destino — a
    hierarquia continua de pé, porque o item superior continua o mesmo — e as
    demandas ligadas vêm junto. O projeto de origem não some: fica cancelado, com
    a observação dizendo onde o trabalho foi parar.
    """
    if origem.pk == destino.pk:
        raise ErroDeGovernanca("Escolha um projeto diferente para receber.")
    if origem.condominio_id != destino.condominio_id:
        raise ErroDeGovernanca("Os dois projetos são de condomínios diferentes.")

    ProjetoItem.objects.filter(projeto=origem).update(projeto=destino)

    ja_no_destino = set(
        ProjetoDemanda.objects.filter(projeto=destino).values_list(
            "demanda_id", flat=True
        )
    )
    for vinculo in ProjetoDemanda.objects.filter(projeto=origem):
        if vinculo.demanda_id in ja_no_destino:
            vinculo.delete()
        else:
            vinculo.projeto = destino
            vinculo.save(update_fields=["projeto"])

    origem.status = StatusProjeto.CANCELADO
    origem.observacao = _observacao_da_juncao(origem.observacao, destino)
    origem.save(update_fields=["status", "observacao", "atualizado_em"])
    return destino


def _observacao_da_juncao(observacao: str, destino: Projeto) -> str:
    """A linha que registra a junção, sem apagar o que já estava escrito."""
    hoje = timezone.localdate().strftime("%d/%m")
    marca = f"Juntado em {destino.nome} em {hoje}."
    anterior = (observacao or "").strip()
    return f"{anterior}\n{marca}" if anterior else marca


# -- Atas -----------------------------------------------------------------------
#
# A ata e os seus itens são registrados à mão, olhando o PDF. O domínio garante
# o que não pode depender da tela: cada item recebe a sua ordem na ata, cada
# mudança deixa uma linha no histórico (que nunca é reescrita) e a decisão
# substituída sai de circulação sem ser apagada.

# Os campos de dinheiro só existem numa aprovação financeira. Ao registrar
# qualquer outro tipo, eles são limpos — o que não se aplica não fica pela
# metade dizendo o que não é.
CAMPOS_DA_APROVACAO = (
    "valor_aprovado",
    "fonte",
    "parcelas",
    "primeira_competencia",
    "rateio",
    "chave_receita",
)


@transaction.atomic
def criar_ata(*, condominio, criado_por, dados: dict) -> Ata:
    """Registra uma ata nova, ainda em conferência."""
    _exigir_condominio(condominio)
    _exigir_autor(criado_por)
    ata = Ata(condominio=condominio, criado_por=criado_por, **dados)
    _validar(ata)
    ata.save()
    return ata


@transaction.atomic
def editar_ata(*, ata: Ata, dados: dict) -> Ata:
    """Corrige os dados da ata — tipo, data, assunto, pauta e o resto."""
    return _aplicar(ata, dados)


@transaction.atomic
def marcar_ata_conferida(*, ata: Ata) -> Ata:
    """Marca a ata como relida: alguém abriu o PDF e registrou os itens."""
    ata.situacao = SituacaoAta.CONFERIDA
    ata.save(update_fields=["situacao", "atualizado_em"])
    return ata


def _registrar_historico(item: ItemAta, usuario, texto: str, arquivo=None):
    """Grava uma linha na memória do item. Uma linha por mudança, nunca reescrita."""
    return HistoricoItemAta.objects.create(
        item=item, usuario=usuario, texto=texto, arquivo=arquivo
    )


def _proximo_numero(ata: Ata) -> int:
    """A ordem que põe o item novo no fim da ata."""
    ultimo = (
        ItemAta.objects.filter(ata=ata).order_by("-numero").values_list("numero", flat=True).first()
    )
    return (ultimo or 0) + 1


def _limpar_campos_que_nao_se_aplicam(item: ItemAta) -> None:
    """Zera os campos que só valem para uma aprovação financeira."""
    if item.tipo != TipoItemAta.FINANCEIRA:
        for campo in CAMPOS_DA_APROVACAO:
            setattr(item, campo, None if campo in ("valor_aprovado", "parcelas", "primeira_competencia") else "")


@transaction.atomic
def adicionar_item(*, ata: Ata, dados: dict, usuario) -> ItemAta:
    """Acrescenta um item à ata, com a ordem calculada e o histórico inicial.

    A ordem nunca vem do navegador: o item entra no fim da ata. O histórico
    nasce junto, contando que o item foi registrado por quem o registrou.
    """
    item = ItemAta(ata=ata, numero=_proximo_numero(ata), **dados)
    _limpar_campos_que_nao_se_aplicam(item)
    _validar(item)
    item.save()
    _registrar_historico(item, usuario, "Item registrado na conferência da ata.")
    memoria.invalidar(ata.condominio)
    return item


@transaction.atomic
def editar_item(*, item: ItemAta, dados: dict, usuario) -> ItemAta:
    """Corrige um item e registra no histórico o que mudou.

    O que muda vira uma frase: situação, prazo e vínculo são acompanhamento, e
    quem olha o item depois precisa saber o que houve e quando.
    """
    antes = {
        "situacao": item.situacao,
        "prazo": item.prazo,
        "projeto_id": item.projeto_id,
        "demanda_id": item.demanda_id,
        "responsavel_id": item.responsavel_id,
        "tipo": item.tipo,
    }
    for campo, valor in dados.items():
        setattr(item, campo, valor)
    _limpar_campos_que_nao_se_aplicam(item)
    item.situacao = antes["situacao"]  # a situação muda pelas ações próprias
    _validar(item)
    item.save()

    if item.tipo != antes["tipo"]:
        _registrar_historico(item, usuario, "Tipo do item alterado.")
    if item.prazo != antes["prazo"]:
        _registrar_historico(item, usuario, _frase_do_prazo(item))
    if item.projeto_id != antes["projeto_id"]:
        _registrar_historico(item, usuario, "Item ligado a um projeto." if item.projeto_id else "Item desligado do projeto.")
    if item.responsavel_id != antes["responsavel_id"]:
        _registrar_historico(item, usuario, "Responsável alterado.")
    memoria.invalidar(item.ata.condominio)
    return item


def _frase_do_prazo(item: ItemAta) -> str:
    """Como a mudança de prazo é contada no histórico."""
    if item.prazo is None:
        return "Prazo retirado."
    selo = "da ata" if item.prazo_origem == OrigemDoPrazo.ATA else "definido pela gestão"
    return f"Prazo de {item.prazo:%d/%m/%Y} ({selo})."


@transaction.atomic
def mudar_situacao_item(*, item: ItemAta, situacao: str, usuario, texto: str = "") -> ItemAta:
    """Move o item para uma nova situação e conta isso no histórico."""
    if situacao not in SituacaoItemAta.values:
        raise ErroDeGovernanca("Situação desconhecida para o item.")
    item.situacao = situacao
    item.save(update_fields=["situacao"])
    _registrar_historico(
        item, usuario, texto or f"Situação: {item.get_situacao_display()}."
    )
    return item


@transaction.atomic
def contar_novidade(*, item: ItemAta, usuario, texto: str, arquivo=None) -> HistoricoItemAta:
    """Acrescenta ao histórico o que a gestão ficou sabendo sobre o item."""
    if not (texto or "").strip() and arquivo is None:
        raise ErroDeGovernanca("Escreva a novidade ou anexe um arquivo.")
    return _registrar_historico(item, usuario, texto, arquivo)


@transaction.atomic
def ligar_item_a_projeto(*, item: ItemAta, projeto: Projeto, usuario) -> ItemAta:
    """Liga o item a um projeto do mesmo condomínio."""
    if projeto is not None and projeto.condominio_id != item.ata.condominio_id:
        raise ErroDeGovernanca("O projeto escolhido não é deste condomínio.")
    item.projeto = projeto
    item.save(update_fields=["projeto"])
    _registrar_historico(item, usuario, f"Ligado ao projeto {projeto.nome}.")
    return item


@transaction.atomic
def criar_demanda_do_item(*, item: ItemAta, criado_por) -> Demanda:
    """Cria uma demanda administrativa a partir do item e liga os dois.

    O item é o que a ata decidiu; a demanda é o que passa a acontecer na
    operação. A demanda nasce administrativa — é assunto de gestão, não do
    morador — e o item guarda o vínculo, para que o acompanhamento encontre as
    duas pontas.
    """
    from apps.demandas.constants import AreaDemanda
    from apps.demandas.services import criar_demanda

    _exigir_autor(criado_por)
    demanda = criar_demanda(
        condominio=item.ata.condominio,
        criado_por=criado_por,
        titulo=item.resumo,
        descricao=(
            f"Aberta a partir da {item.ata.get_tipo_display()} de "
            f"{item.ata.data:%d/%m/%Y}."
        ),
        area=AreaDemanda.ADMINISTRATIVA,
    )
    item.demanda = demanda
    item.save(update_fields=["demanda"])
    _registrar_historico(item, criado_por, "Demanda criada a partir deste item.")
    return demanda


@transaction.atomic
def ligar_pagamentos(*, item: ItemAta, selecionados, usuario) -> list:
    """Liga ao item as linhas de despesa escolhidas, uma a uma.

    Cada linha de balanço paga um item só: a que já paga outro é recusada, e não
    existe ligar em silêncio. O que a tela mandou são identificadores; os dados
    da linha são relidos do balanço, nunca aceitos do navegador.
    """
    from . import atas

    from apps.balancos.models import VinculoDePagamento

    condominio = item.ata.condominio
    disponiveis = {
        f"{linha['balanco_id']}|{linha['linha_id']}": linha
        for linha in atas.despesas_para_ligar(condominio)
    }
    criados = []
    for chave in selecionados:
        linha = disponiveis.get(chave)
        if linha is None:
            continue
        if linha["ligada_a_pk"] and linha["ligada_a_pk"] != str(item.pk):
            raise ErroDeGovernanca(
                f"A linha \"{linha['descricao']}\" já paga {linha['ligada_a']}."
            )
        if linha["ligada_a_pk"] == str(item.pk):
            continue
        balanco = BalancoMensal.objects.filter(pk=linha["balanco_id"]).first()
        if balanco is None:
            continue
        criados.append(
            VinculoDePagamento.objects.create(
                item_ata=item,
                balanco=balanco,
                linha_id=linha["linha_id"],
                descricao=linha["descricao"][:255],
                valor=linha["valor"],
                competencia=linha["competencia"],
                criado_por=usuario,
            )
        )
    if criados:
        _registrar_historico(
            item, usuario, f"{len(criados)} pagamento(s) ligado(s) do balanço."
        )
    return criados


# -- Importação de ata ----------------------------------------------------------
#
# A síndica anexa o arquivo e recebe a ata montada para conferir. A importação é
# o rascunho dessa ata: guarda o texto lido e o que a leitura propôs, e não vira
# nada até a síndica gravar. Gravar usa as mesmas operações de sempre —
# ``criar_ata`` e ``adicionar_item`` —, para não haver duas regras para a mesma
# ata.


# Uma ata é antiga quando a reunião foi há mais de doze meses. A importação de
# ata antiga nasce como histórico: os itens já aconteceram, salvo o que a
# síndica marcar como "ainda vale".
DIAS_DE_ATA_ANTIGA = 365


def ata_e_antiga(data, *, referencia=None) -> bool:
    """Diz se a reunião foi há mais de doze meses."""
    if data is None:
        return False
    hoje = referencia or timezone.localdate()
    return data < hoje - timedelta(days=DIAS_DE_ATA_ANTIGA)


def ata_duplicada(*, condominio, tipo, data):
    """A ata já registrada com o mesmo condomínio, tipo e data, se houver."""
    if condominio is None or data is None:
        return None
    return Ata.objects.filter(condominio=condominio, tipo=tipo, data=data).first()


def _tipo_de_documento_da_ata(condominio, criado_por) -> TipoDocumento:
    """O tipo de documento "Ata" do condomínio, criado na primeira importação."""
    tipo, _ = TipoDocumento.objects.get_or_create(
        condominio=condominio,
        nome="Ata",
        defaults={"criado_por": criado_por},
    )
    return tipo


@transaction.atomic
def importar_ata_do_arquivo(*, condominio, criado_por, arquivo) -> ImportacaoAta:
    """Lê uma ata que chegou em arquivo e guarda o rascunho para conferência.

    O arquivo vira um documento do condomínio e o texto é lido dele: da camada
    textual do PDF, ou do OCR local quando não houver. As regras sempre rodam; a
    IA local só entra se o Inspetor estiver configurado em endereço local. Nada
    é gravado como ata — a síndica confere antes.
    """
    _exigir_condominio(condominio)
    _exigir_autor(criado_por)

    arquivo.seek(0)
    conteudo = arquivo.read()
    arquivo.seek(0)
    detectado = arquivos.tipo_do_arquivo(conteudo)
    mime = detectado[0] if detectado else ""

    documento = criar_documento(
        condominio=condominio,
        criado_por=criado_por,
        dados={
            "tipo_documento": _tipo_de_documento_da_ata(condominio, criado_por),
            "titulo": (getattr(arquivo, "name", "") or "Ata importada")[:180],
        },
    )
    anexo = arquivos.anexar_arquivo(
        documento=documento, arquivo=arquivo, usuario=criado_por
    )

    texto = importacao.texto_do_arquivo(conteudo, mime or anexo.mime_type)
    leitura = importacao.interpretar(
        texto,
        base_url=getattr(settings, "EITHRA_INSPETOR_BASE_URL", ""),
        modelo=getattr(settings, "EITHRA_INSPETOR_MODEL", ""),
        api_key=getattr(settings, "EITHRA_INSPETOR_API_KEY", ""),
        timeout=getattr(settings, "EITHRA_INSPETOR_TIMEOUT", None),
    )
    return ImportacaoAta.objects.create(
        condominio=condominio,
        criado_por=criado_por,
        documento=documento,
        nome_do_arquivo=(getattr(arquivo, "name", "") or "")[:255],
        texto_extraido=texto,
        leitura=leitura.como_dicionario(),
        situacao=SituacaoImportacaoAta.PARA_CONFERIR,
    )


@transaction.atomic
def registrar_importacao(
    *,
    condominio,
    criado_por,
    leitura: dict,
    documento=None,
    nome_do_arquivo: str = "",
    texto_extraido: str = "",
) -> ImportacaoAta:
    """Guarda o rascunho da ata, logo depois de ler o arquivo."""
    _exigir_condominio(condominio)
    _exigir_autor(criado_por)
    return ImportacaoAta.objects.create(
        condominio=condominio,
        criado_por=criado_por,
        documento=documento,
        nome_do_arquivo=nome_do_arquivo,
        texto_extraido=texto_extraido,
        leitura=leitura or {},
        situacao=SituacaoImportacaoAta.PARA_CONFERIR,
    )


@transaction.atomic
def gravar_importacao(*, importacao, usuario, dados: dict, itens) -> Ata:
    """Grava a ata a partir do que a síndica conferiu.

    Uma ata com o mesmo condomínio, tipo e data não é gravada de novo — quem
    registra é avisada. Os itens entram pelas operações de sempre; em ata
    antiga, nascem como histórico, salvo os marcados como "ainda vale".
    """
    if importacao.situacao == SituacaoImportacaoAta.GRAVADA:
        raise ErroDeGovernanca("Esta importação já foi gravada.")
    existente = ata_duplicada(
        condominio=importacao.condominio,
        tipo=dados.get("tipo"),
        data=dados.get("data"),
    )
    if existente is not None:
        raise ErroDeGovernanca("Esta ata já foi registrada.")

    if importacao.documento_id and not dados.get("documento"):
        # A ata gravada aponta para o arquivo que a originou.
        dados = {**dados, "documento": importacao.documento}
    ata = criar_ata(condominio=importacao.condominio, criado_por=usuario, dados=dados)
    antiga = ata_e_antiga(ata.data)
    for item in itens:
        campos = dict(item)
        ainda_vale = campos.pop("ainda_vale", False)
        if antiga and not ainda_vale:
            campos["situacao"] = SituacaoItemAta.CONCLUIDO
        adicionar_item(ata=ata, dados=campos, usuario=usuario)

    importacao.situacao = SituacaoImportacaoAta.GRAVADA
    importacao.save(update_fields=["situacao", "atualizado_em"])
    return ata


@transaction.atomic
def descartar_importacao(*, importacao) -> ImportacaoAta:
    """Descarta o rascunho: ele não vira ata."""
    importacao.situacao = SituacaoImportacaoAta.DESCARTADA
    importacao.save(update_fields=["situacao", "atualizado_em"])
    return importacao


# -- Propostas de fornecedor ----------------------------------------------------
#
# A proposta chega em arquivo para uma entrega de projeto ou uma demanda. Ela é
# lida por regras — sem IA —, conferida automaticamente e comparada com as
# demais. Nada aqui vira gasto: escolher uma escreve o valor contratado na
# entrega, e é o projeto que soma.


def _tipo_de_documento_da_proposta(condominio, criado_por) -> TipoDocumento:
    """O tipo de documento "Proposta" do condomínio, criado na primeira vez."""
    tipo, _ = TipoDocumento.objects.get_or_create(
        condominio=condominio,
        nome="Proposta",
        defaults={"criado_por": criado_por},
    )
    return tipo


def _destino_da_proposta(projeto_item, demanda, manutencao=None, *, sem_destino=False):
    """Recolhe o destino: exatamente um entre a entrega, a demanda e a ocorrência.

    P2 — Com ``sem_destino=True`` (a proposta que chegou por "Recebi uma
    proposta"), nenhum destino é aceito: ela espera a gestão decidir. Mais de
    um continua recusado.
    """
    destinos = (
        projeto_item is not None,
        demanda is not None,
        manutencao is not None,
    )
    if sem_destino and sum(destinos) == 0:
        return None, None, None
    if sum(destinos) != 1:
        raise ErroDeGovernanca(
            "Uma proposta responde a uma entrega de projeto, a uma demanda ou a "
            "uma ocorrência de manutenção — a um destino só, nunca a nenhum nem "
            "a mais de um."
        )
    return projeto_item, demanda, manutencao


def _fornecedor_por_cnpj(condominio, cnpj):
    """O fornecedor cadastrado com este CNPJ, se houver."""
    if not cnpj:
        return None
    return Fornecedor.objects.filter(condominio=condominio, documento=cnpj).first()


def _valor_em_texto(valor) -> str:
    """O valor escrito à brasileira, para a observação ficar legível."""
    if valor is None:
        return ""
    inteiro, _, centavos = f"{valor:.2f}".partition(".")
    casas = []
    while len(inteiro) > 3:
        casas.insert(0, inteiro[-3:])
        inteiro = inteiro[:-3]
    casas.insert(0, inteiro)
    return f"{'.'.join(casas)},{centavos}"


def _entregas_da_proposta(projeto_item) -> list[str]:
    """Os nomes das entregas da etapa, para orientar a leitura da IA.

    A proposta responde a uma etapa: o que ela deve cobrir são as entregas
    daquela etapa. Se o destino já é uma entrega, ou não é projeto nenhum
    (uma demanda), a lista fica com o próprio nome — ou vazia.
    """
    if projeto_item is None:
        return []
    filhos = [filho.nome for filho in projeto_item.filhos.all()]
    return filhos or [projeto_item.nome]


def _objeto_pedido(projeto_item, demanda, manutencao=None) -> str:
    """O que a instituição pediu neste destino, para confrontar com a proposta.

    É o contexto institucional da conferência: numa etapa ou entrega, o nome das
    entregas; numa demanda, o título; numa ocorrência de manutenção, o serviço
    dela. Sem destino, fica vazio — e a conferência não inventa um objeto que
    ninguém pediu.
    """
    if projeto_item is not None:
        return " ".join(_entregas_da_proposta(projeto_item))
    if demanda is not None:
        return (demanda.titulo or "").strip()
    if manutencao is not None:
        return (manutencao.titulo or "").strip()
    return ""


@transaction.atomic
def registrar_proposta(
    *,
    condominio,
    criado_por,
    texto: str,
    documento=None,
    projeto_item=None,
    demanda=None,
    manutencao=None,
    sem_destino: bool = False,
) -> PropostaFornecedor:
    """Lê o texto da proposta e guarda a leitura com a conferência.

    O fornecedor é casado pelo CNPJ no cadastro. Sem cadastro, fica o nome lido
    e a tela oferece o atalho para cadastrá-lo. A conferência por regras fica em
    ``conferencias``; quando há serviço de leitura configurado, o escopo lido
    pela IA fica em ``ia`` — e a ausência dela não muda mais nada.
    """
    _exigir_condominio(condominio)
    _exigir_autor(criado_por)
    projeto_item, demanda, manutencao = _destino_da_proposta(
        projeto_item, demanda, manutencao, sem_destino=sem_destino
    )
    leitura = propostas.ler_proposta(texto)
    fornecedor = _fornecedor_por_cnpj(condominio, leitura.cnpj)
    conferencias = propostas.verificar(
        leitura,
        texto,
        fornecedor=fornecedor,
        objeto=_objeto_pedido(projeto_item, demanda, manutencao),
    )
    escopo = propostas.escopo_com_ia(texto, _entregas_da_proposta(projeto_item))
    return PropostaFornecedor.objects.create(
        condominio=condominio,
        projeto_item=projeto_item,
        demanda=demanda,
        manutencao=manutencao,
        documento=documento,
        fornecedor=fornecedor,
        fornecedor_nome=leitura.fornecedor_nome,
        cnpj=leitura.cnpj,
        valor_total_declarado=leitura.valor_total_declarado,
        itens=propostas.servicos_completos(leitura, escopo),
        verificacao={"conferencias": conferencias, "ia": escopo, "condicoes": leitura.condicoes},
        situacao=SituacaoProposta.RECEBIDA,
        criado_por=criado_por,
    )


@transaction.atomic
def importar_proposta_do_arquivo(
    *, condominio, criado_por, arquivo, projeto_item=None, demanda=None, manutencao=None, sem_destino=False
) -> PropostaFornecedor:
    """Lê uma proposta que chegou em arquivo e guarda a leitura e a conferência.

    O arquivo vira um documento do condomínio e o texto é lido dele: da camada
    textual do PDF, ou do OCR local quando não houver. Nenhuma regra nova de
    arquivo entra aqui — é o mesmo caminho da ata.
    """
    _exigir_condominio(condominio)
    _exigir_autor(criado_por)
    projeto_item, demanda, manutencao = _destino_da_proposta(
        projeto_item, demanda, manutencao, sem_destino=sem_destino
    )

    arquivo.seek(0)
    conteudo = arquivo.read()
    arquivo.seek(0)
    detectado = arquivos.tipo_do_arquivo(conteudo)
    mime = detectado[0] if detectado else ""

    documento = criar_documento(
        condominio=condominio,
        criado_por=criado_por,
        dados={
            "tipo_documento": _tipo_de_documento_da_proposta(condominio, criado_por),
            "titulo": (getattr(arquivo, "name", "") or "Proposta")[:180],
        },
    )
    anexo = arquivos.anexar_arquivo(
        documento=documento, arquivo=arquivo, usuario=criado_por
    )

    texto = importacao.texto_do_arquivo(conteudo, mime or anexo.mime_type)
    return registrar_proposta(
        condominio=condominio,
        criado_por=criado_por,
        texto=texto,
        documento=documento,
        projeto_item=projeto_item,
        demanda=demanda,
        manutencao=manutencao,
        sem_destino=sem_destino,
    )


def _valor_lido(texto) -> Decimal | None:
    """O valor de uma linha lida, de volta a número. Vazio continua vazio."""
    if not texto:
        return None
    try:
        return Decimal(str(texto))
    except (InvalidOperation, ValueError):
        return None


def _levar_itens_para_as_entregas(*, proposta, projeto, etapa) -> list[ProjetoItem]:
    """Leva os itens lidos na proposta para as entregas da etapa do projeto.

    A proposta diz o que o serviço compreende; o projeto acompanha isso entrega
    a entrega. Só cria quando a etapa ainda está sem entregas: onde a gestão já
    detalhou o escopo, o que ela escreveu é que vale. O valor lido entra como
    previsão, nunca como contratado — o contratado é a decisão de escolher.
    """
    if etapa is None or etapa.tipo != TipoItemProjeto.ETAPA:
        return []
    if etapa.filhos.exists():
        return []
    criadas: list[ProjetoItem] = []
    ordem = _proxima_ordem(projeto, parent=etapa)
    for linha in proposta.itens or []:
        nome = (linha.get("descricao") or "").strip()
        if not nome:
            continue
        entrega = ProjetoItem(
            projeto=projeto,
            parent=etapa,
            tipo=TipoItemProjeto.ENTREGA,
            nome=nome[:200],
            valor_previsto=_valor_lido(linha.get("valor")),
            ordem=ordem,
        )
        entrega.save()
        criadas.append(entrega)
        ordem += 1
    return criadas


# O motivo registrado quando uma proposta cai porque outra foi escolhida para o
# mesmo destino. É o caso comum do descarte, e fica gravado para o histórico.
MOTIVO_ESCOLHA_DE_OUTRA = "Outra proposta foi escolhida para o mesmo destino."


@transaction.atomic
def escolher_proposta(
    *, proposta: PropostaFornecedor, usuario, usar_nas_proximas: bool = False
) -> PropostaFornecedor:
    """Adota a proposta para a entrega e descarta as demais do mesmo destino.

    É a decisão de um toque: a escolhida vira a do item, as outras caem, e a
    entrega recebe o valor contratado e o fornecedor. A observação registra
    quando, por quanto e quantas foram comparadas — o rastro da escolha. As
    demais ficam descartadas com a data e o motivo — a escolha de outra.

    Numa ocorrência de manutenção, escolher grava o fornecedor e o custo previsto
    nela. Com ``usar_nas_proximas``, o mesmo prestador passa a ficar no plano,
    para as próximas vezes — sem que isso vire contrato.
    """
    _exigir_autor(usuario)
    if proposta.situacao == SituacaoProposta.ESCOLHIDA:
        raise ErroDeGovernanca("Esta proposta já foi escolhida.")

    irmaos = PropostaFornecedor.objects.select_for_update().filter(
        condominio=proposta.condominio
    )
    if proposta.projeto_item_id:
        irmaos = irmaos.filter(projeto_item_id=proposta.projeto_item_id)
    elif proposta.manutencao_id:
        irmaos = irmaos.filter(manutencao_id=proposta.manutencao_id)
    else:
        irmaos = irmaos.filter(demanda_id=proposta.demanda_id)
    comparadas = irmaos.count()
    agora = timezone.now()
    irmaos.exclude(pk=proposta.pk).update(
        situacao=SituacaoProposta.DESCARTADA,
        escolhida_em=None,
        descartada_em=agora,
        motivo_descarte=MOTIVO_ESCOLHA_DE_OUTRA,
    )

    proposta.situacao = SituacaoProposta.ESCOLHIDA
    proposta.escolhida_em = agora
    proposta.save(update_fields=["situacao", "escolhida_em", "atualizado_em"])

    item = proposta.projeto_item
    if item is not None:
        if proposta.valor_total_declarado is not None:
            item.valor_contratado = proposta.valor_total_declarado
        if proposta.fornecedor_id:
            item.fornecedor = proposta.fornecedor
        linha = (
            f"Escolhida em {timezone.localdate():%d/%m}: "
            f"{proposta.fornecedor_nome or 'fornecedor'}, "
            f"R$ {_valor_em_texto(proposta.valor_total_declarado) or '—'} "
            f"({comparadas} propostas comparadas)"
        )
        item.observacao = f"{item.observacao}\n{linha}".strip() if item.observacao else linha
        item.save(
            update_fields=[
                "valor_contratado",
                "fornecedor",
                "observacao",
                "atualizado_em",
            ]
        )
        # A etapa ganha as entregas do que a proposta detalhou, para o projeto
        # acompanhar item a item. Onde já há entregas escritas pela gestão, nada
        # é tocado.
        if item.tipo == TipoItemProjeto.ETAPA:
            _levar_itens_para_as_entregas(
                proposta=proposta, projeto=item.projeto, etapa=item
            )

    manutencao = proposta.manutencao if proposta.manutencao_id else None
    if manutencao is not None:
        campos = []
        if proposta.fornecedor_id:
            manutencao.fornecedor = proposta.fornecedor
            campos.append("fornecedor")
        if proposta.valor_total_declarado is not None:
            manutencao.custo_previsto = proposta.valor_total_declarado
            campos.append("custo_previsto")
        if campos:
            manutencao.save(update_fields=campos + ["atualizado_em"])
        # "Usar nas próximas vezes" é uma escolha a mais: o prestador fica no
        # plano, e o plano passa a nascer com ele nas ocorrências seguintes.
        if usar_nas_proximas and manutencao.plano_preventivo_id and proposta.fornecedor_id:
            plano = manutencao.plano_preventivo
            plano.fornecedor = proposta.fornecedor
            plano.save(update_fields=["fornecedor", "atualizado_em"])
    return proposta


@transaction.atomic
def descartar_proposta(
    *, proposta: PropostaFornecedor, motivo: str = ""
) -> PropostaFornecedor:
    """Tira a proposta da comparação sem apagá-la, guardando quando e por quê.

    O motivo é o que a gestão disse; em branco, fica só a data. Uma proposta
    escolhida não se descarta — primeiro se desfaz a escolha.
    """
    if proposta.situacao == SituacaoProposta.ESCOLHIDA:
        raise ErroDeGovernanca("Uma proposta escolhida não é descartada.")
    proposta.situacao = SituacaoProposta.DESCARTADA
    proposta.descartada_em = timezone.now()
    proposta.motivo_descarte = motivo
    proposta.save(
        update_fields=[
            "situacao",
            "descartada_em",
            "motivo_descarte",
            "atualizado_em",
        ]
    )
    return proposta


@transaction.atomic
def destinar_proposta(*, proposta, usuario, demanda=None, projeto_item=None) -> PropostaFornecedor:
    """P2 — Leva a proposta que chegou sem destino para uma demanda ou uma etapa.

    Só a proposta ainda sem destino e ainda "recebida" muda de lugar. O destino
    precisa ser do mesmo condomínio. Depois disso ela segue o caminho de sempre:
    comparar, escolher, contratar.
    """
    _exigir_autor(usuario)
    proposta = PropostaFornecedor.objects.select_for_update().get(pk=proposta.pk)
    if proposta.projeto_item_id or proposta.demanda_id or proposta.manutencao_id:
        raise ErroDeGovernanca("Esta proposta já tem destino.")
    if proposta.situacao != SituacaoProposta.RECEBIDA:
        raise ErroDeGovernanca("Só a proposta recebida muda de destino.")
    if (demanda is None) == (projeto_item is None):
        raise ErroDeGovernanca("Escolha uma demanda ou uma etapa de obra — uma só.")
    if demanda is not None and demanda.condominio_id != proposta.condominio_id:
        raise ErroDeGovernanca("A demanda é de outro condomínio.")
    if projeto_item is not None and projeto_item.projeto.condominio_id != proposta.condominio_id:
        raise ErroDeGovernanca("A obra é de outro condomínio.")
    proposta.demanda = demanda
    proposta.projeto_item = projeto_item
    proposta.save(update_fields=["demanda", "projeto_item", "atualizado_em"])
    return proposta


@transaction.atomic
def contratar_proposta(
    *, proposta: PropostaFornecedor, usuario, necessario: bool
):
    """Transforma a proposta (da demanda) em serviço. Lembra a alçada, não bloqueia."""
    from apps.demandas import services as demandas_sv
    from apps.demandas.constants import StatusDemanda, TipoEventoDemanda
    from apps.manutencoes.services import criar_manutencao

    from .convencao import lembrete_de_alcada

    _exigir_autor(usuario)
    demanda = proposta.demanda
    if demanda is None:
        raise ErroDeGovernanca("Só proposta de demanda vira serviço por aqui.")
    if proposta.situacao == SituacaoProposta.DESCARTADA:
        raise ErroDeGovernanca("Proposta descartada não é contratada.")
    if proposta.situacao != SituacaoProposta.ESCOLHIDA:
        escolher_proposta(proposta=proposta, usuario=usuario)
        proposta.refresh_from_db()
    servico = criar_manutencao(
        condominio=demanda.condominio,
        criado_por=usuario,
        titulo=demanda.titulo,
        descricao_problema=demanda.descricao,
        local=demanda.local,
        equipamento=demanda.equipamento,
        fornecedor=proposta.fornecedor,
        custo_previsto=proposta.valor_total_declarado,
        demanda_origem=demanda,
    )
    if demanda.status in (StatusDemanda.ABERTA, StatusDemanda.AGUARDANDO):
        demandas_sv.alterar_status(
            demanda=demanda,
            usuario=usuario,
            novo_status=StatusDemanda.EM_ANDAMENTO,
        )
    lembrete = lembrete_de_alcada(
        demanda.condominio, proposta.valor_total_declarado, necessario=necessario
    )
    linha = (
        f"Contratado {proposta.fornecedor_nome or 'fornecedor'} "
        f"R$ {_valor_em_texto(proposta.valor_total_declarado) or '—'}"
    )
    if lembrete.nivel in ("conselho", "assembleia"):
        linha += f" (alçada: {lembrete.nivel} — aprovação não registrada)"
    demandas_sv._registrar(demanda, usuario, TipoEventoDemanda.EDICAO, linha)
    return servico


def registrar_aprovacao_da_demanda(
    *, demanda, usuario, quem: str, data, conselheiros: str = "", arquivo=None
):
    """Guarda no histórico quem aprovou o gasto; o print vai como evidência."""
    from apps.demandas import services as demandas_sv
    from apps.demandas.constants import TipoEventoDemanda
    from apps.demandas.evidencias import anexar_evidencias

    _exigir_autor(usuario)
    rotulos = {
        "conselho": "pelo conselho",
        "assembleia": "em assembleia",
        "sindica": "pela síndica",
    }
    texto = f"Aprovado {rotulos.get(quem, quem)} em {data:%d/%m/%Y}"
    if conselheiros.strip():
        texto += f" ({conselheiros.strip()[:120]})"
    if arquivo:
        texto += " — comprovante anexado"
    evento = demandas_sv._registrar(demanda, usuario, TipoEventoDemanda.OBSERVACAO, texto)
    if arquivo:
        anexar_evidencias(
            demanda=demanda, arquivos=[arquivo], usuario=usuario, evento=evento
        )
    return evento


def texto_pedido_ao_conselho(demanda, propostas) -> str:
    """Mensagem para o grupo do conselho: comparativo, sem nome de morador."""
    linhas = [f"Conselho, peço aprovação para: {demanda.titulo}."]
    for p in propostas:
        if p.situacao == SituacaoProposta.DESCARTADA:
            continue
        linhas.append(
            f"• {p.fornecedor_nome or 'Fornecedor'}: R$ {_valor_em_texto(p.valor_total_declarado) or '—'}"
        )
    linhas.append("Respondam 'aprovo' para registrar. Obrigada!")
    return "\n".join(linhas)


# O nome da primeira etapa de um projeto que nasce de uma proposta. É genérico de
# propósito: o que se sabe é que o serviço será executado — o resto a gestão
# renomeia e detalha como quiser.
ETAPA_DE_ABERTURA = "Execução"


@transaction.atomic
def abrir_projeto_da_proposta(*, proposta: PropostaFornecedor, usuario) -> Projeto:
    """Abre um projeto a partir da proposta já escolhida para uma demanda.

    A decisão já foi tomada — a proposta escolhida diz o que fazer e por quanto.
    Aqui o trabalho ganha onde ser acompanhado: nasce o projeto, ligado à demanda
    de origem, com uma etapa de abertura já recebendo o valor contratado e o
    fornecedor da proposta. Nada é recalculado: o que a proposta declarou é o que
    entra.

    Um projeto só nasce de uma proposta que responde a uma demanda: quando ela já
    responde a uma entrega, o projeto já existe. E a demanda que já tem projeto
    não abre outro — o toque repetido é recusado, em vez de duplicar a obra.
    """
    _exigir_autor(usuario)
    if proposta.situacao != SituacaoProposta.ESCOLHIDA:
        raise ErroDeGovernanca("Escolha a proposta antes de abrir o projeto.")
    if proposta.demanda_id is None:
        raise ErroDeGovernanca("Esta proposta já responde a uma entrega de projeto.")
    demanda = proposta.demanda
    _exigir_condominio(demanda.condominio)
    if ProjetoDemanda.objects.filter(demanda=demanda).exists():
        raise ErroDeGovernanca("Esta demanda já tem um projeto aberto.")

    projeto = criar_projeto(
        condominio=demanda.condominio,
        criado_por=usuario,
        nome=demanda.titulo,
        descricao=f"Aberto a partir da demanda {demanda.titulo}.",
    )
    etapa = criar_etapa(projeto=projeto, nome=ETAPA_DE_ABERTURA)
    if proposta.valor_total_declarado is not None:
        etapa.valor_contratado = proposta.valor_total_declarado
    if proposta.fornecedor_id:
        etapa.fornecedor = proposta.fornecedor
    etapa.save(update_fields=["valor_contratado", "fornecedor", "atualizado_em"])
    # O que a proposta detalhou passa a ser o escopo acompanhado: as entregas
    # da etapa de abertura nascem dos itens lidos.
    _levar_itens_para_as_entregas(proposta=proposta, projeto=projeto, etapa=etapa)
    ProjetoDemanda.objects.create(projeto=projeto, demanda=demanda)
    return projeto
