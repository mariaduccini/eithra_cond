"""Comprovantes anexos ao balancete: o que cada linha pagou, com a nota junto.

O balancete do modelo atual vem com os comprovantes anexos depois do
demonstrativo: cada comprovante abre com uma página cujo cabeçalho de texto diz
"Comprovante de Despesa NNNN" e "pp/tt", e o conteúdo é imagem escaneada — nota,
boleto, recibo. Nada aqui usa IA externa: o número de documento vem do texto, o
resto sai da leitura local que a compra já usa.

Quatro compromissos governam este módulo:

* **o número casa, a semelhança não.** Quando a linha traz o número do
  comprovante, é ele que liga linha e comprovante. Só quando o número não existe
  é que a leitura procura o número da nota ou o CNPJ com o valor do mesmo mês;
* **o que é comprovado vira compra.** A linha de material cujo comprovante traz
  a nota passa a ter a compra confirmada, com os itens e a nota anexada, e o
  vínculo apontando para ela. A linha de serviço continua ligada ao que já era —
  recebe só o anexo;
* **duplicidade se mostra, não se apaga.** O que a própria administradora marca
  como "Pg em duplicidade" vira uma cobrança a fazer; a mesma nota na mesma
  parcela em dois meses vira uma pergunta. Parcelas diferentes da mesma nota não
  são duplicidade. Nada é apagado nem somado sozinho;
* **CPF não fica escrito.** O comprovante de pessoa física tem CPF; o texto
  guardado sai mascarado, e o arquivo continua acessível só para a gestão.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from apps.balancos.correcoes import despesas_efetivas
from apps.balancos.contratos import de_dicionario_validado
from apps.balancos.detector import _baixar_pdf_privado
from apps.balancos.models import OrigemVinculo
from apps.balancos.normalizadores import (
    chave_de_comparacao,
    texto_para_decimal,
)
from apps.balancos.vinculos import criar_vinculo, linha_ja_ligada
from apps.estoque import services as estoque
from apps.estoque.constants import (
    DestinoDoItem,
    OrigemCompra,
    StatusCompra,
    TipoDocumentoCompra,
    UnidadeMedida,
)
from apps.estoque.leitura_compra import MIME_PDF, sugerir_dados
from apps.governanca import arquivos as arquivos_governanca
from apps.governanca.models import TipoDocumento
from apps.governanca.services import criar_documento

ZERO = Decimal("0.00")
# Diferença aceita ao casar o valor do comprovante com o da linha.
TOLERANCIA_DE_VALOR = Decimal("0.05")

NOME_DO_TIPO = "Comprovante de pagamento"

# O cabeçalho que abre cada comprovante, na camada de texto da página.
_RE_CABECALHO = re.compile(r"comprovante de despesa\s+(\d{1,6})", re.IGNORECASE)
# A folha "pp/tt" sai sozinha na linha: é o que diz quantas páginas o
# comprovante tem. Exigir a linha inteira evita casar uma data ("01/09").
_RE_FOLHA = re.compile(r"^\s*(\d{1,3})\s*/\s*(\d{1,3})\s*$", re.MULTILINE)
_RE_CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
_RE_CNPJ = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b")
# Número de nota escrito na descrição da linha: "NF.: 3455", "NF: 113".
_RE_NF = re.compile(r"nf\D{0,12}(\d{3,})", re.IGNORECASE)

# Palavras que dizem que a linha comprou algo, e não que contratou um serviço.
# Olha a descrição inteira porque ela começa pela data do lançamento
# ("25/09/2026 DEB. C/C Material p/ Elevador - ..."); o grupo é genérico
# ("MANUTENÇÃO GERAL") e não separa a peça do serviço.
_TERMOS_DE_COMPRA = (
    "material",
    "materiais",
    "peca",
    "pecas",
    "equipamento",
    "ferramenta",
    "insumo",
    "suprimento",
    "reembolso",
)
# Grupos que, quando nomeiam a despesa, também dizem compra.
_GRUPOS_DE_COMPRA = (
    "material",
    "materiais",
    "peca",
    "equipamento",
    "piscina",
    "construcao",
    "eletrico",
    "hidraulico",
    "reembolso",
)


# -- O comprovante extraído -----------------------------------------------------


@dataclass(frozen=True)
class ComprovanteExtraido:
    """Um comprovante: o número, a página de origem e o PDF só com as suas páginas."""

    numero: str
    pagina: int
    paginas: tuple[int, ...]
    conteudo: bytes


@dataclass
class Casamento:
    """O resultado de procurar a linha do balanço que o comprovante paga."""

    estado: str  # "casado", "ambiguo" ou "sem_linha"
    linha: dict | None = None
    candidatas: list = field(default_factory=list)
    motivo: str = ""


@dataclass
class Resumo:
    """O que a releitura fez — ou faria, quando não grava."""

    comprovantes: int = 0
    casados: int = 0
    ambiguos: int = 0
    sem_linha: int = 0
    compras: int = 0
    anexados: int = 0
    duplicidades: int = 0
    linhas_com_comprovante: int = 0
    total_de_linhas: int = 0

    def somar(self, outra: "Resumo") -> None:
        for campo in self.__dataclass_fields__:
            setattr(self, campo, getattr(self, campo) + getattr(outra, campo))


# -- Extração -------------------------------------------------------------------


def extrair_comprovantes(balanco, *, provider=None) -> list[ComprovanteExtraido]:
    """Separa os comprovantes anexos do PDF do balanço.

    Baixa o PDF guardado e percorre as páginas: cada página que abre com
    "Comprovante de Despesa NNNN" começa um comprovante, e o "pp/tt" diz
    quantas páginas ele tem. O resultado é o PDF de cada comprovante, pronto
    para ser lido e guardado.
    """
    documento = _documento_do_balanco(balanco)
    if documento is None:
        return []
    conteudo, _ = _baixar_pdf_privado(documento, provider=provider)
    return comprovantes_do_pdf(conteudo)


def comprovantes_do_pdf(conteudo: bytes) -> list[ComprovanteExtraido]:
    """Agrupa as páginas de um PDF pelos cabeçalhos de comprovante.

    Cada página de um comprovante repete o cabeçalho "Comprovante de Despesa
    NNNN" com a sua própria folha "pp/tt". Então a página continua o comprovante
    quando o número é o mesmo; o número diferente abre um comprovante novo. A
    folha sem cabeçalho só entra enquanto o comprovante não atingiu o total que
    ele mesmo declarou.
    """
    try:
        leitor = PdfReader(io.BytesIO(conteudo))
    except (PdfReadError, ValueError):
        return []

    textos: list[str] = []
    for pagina in leitor.pages:
        try:
            textos.append(pagina.extract_text() or "")
        except Exception:  # pragma: no cover - depende do PDF real
            textos.append("")

    grupos: list[dict] = []
    atual: dict | None = None
    for indice, texto in enumerate(textos):
        cabecalho = _cabecalho(texto)
        if cabecalho is not None:
            numero, _folha, total = cabecalho
            if atual is None or atual["numero"] != numero:
                atual = {
                    "numero": numero,
                    "total": total,
                    "inicio": indice,
                    "paginas": [indice],
                }
                grupos.append(atual)
            else:
                atual["paginas"].append(indice)
                atual["total"] = max(atual["total"], total)
        elif atual is not None and len(atual["paginas"]) < atual["total"]:
            atual["paginas"].append(indice)

    resultado = []
    for grupo in grupos:
        escritor = _escritor(leitor, grupo["paginas"])
        resultado.append(
            ComprovanteExtraido(
                numero=grupo["numero"],
                pagina=grupo["inicio"] + 1,
                paginas=tuple(indice + 1 for indice in grupo["paginas"]),
                conteudo=escritor,
            )
        )
    return resultado


def _escritor(leitor: PdfReader, indices: list[int]) -> bytes:
    """Monta um PDF só com as páginas pedidas."""
    from pypdf import PdfWriter

    escritor = PdfWriter()
    for indice in indices:
        escritor.add_page(leitor.pages[indice])
    destino = io.BytesIO()
    escritor.write(destino)
    return destino.getvalue()


def _cabecalho(texto: str) -> tuple[str, int, int] | None:
    """O número, a folha e o total de páginas do comprovante que abre a página."""
    achado = _RE_CABECALHO.search(texto or "")
    if not achado:
        return None
    folha = _RE_FOLHA.search(texto or "")
    if folha:
        atual, total = int(folha.group(1)), int(folha.group(2))
    else:
        atual, total = 1, 1
    return achado.group(1).zfill(4), atual, max(1, total)


def _documento_do_balanco(balanco):
    """O PDF ativo do balanço, ou o mais recente se nenhum estiver ativo."""
    return (
        balanco.documentos.filter(ativo=True).order_by("-enviado_em").first()
        or balanco.documentos.order_by("-enviado_em").first()
    )


# -- Leitura e privacidade ------------------------------------------------------


def ler_comprovante(conteudo: bytes) -> dict:
    """Lê um comprovante com a leitura local da compra: CNPJ, NF, data, itens.

    Reaproveita o mesmo motor do cadastro de compra. Nada de IA externa: o que
    não tem evidência continua ausente, e os números vêm só do documento.
    """
    _, dados, _ = sugerir_dados(conteudo=conteudo, mime_type=MIME_PDF)
    return dados


def mascarar_cpf(texto: str) -> str:
    """Troca todo CPF pelo mesmo lugar-comum. CNPJ não é mascarado."""
    return _RE_CPF.sub("***.***.***-**", texto or "")


def _digitos(texto) -> str:
    return re.sub(r"\D", "", str(texto or ""))


# -- Casamento ------------------------------------------------------------------


def casar(
    *,
    numero: str,
    dados: dict,
    linhas: list[dict],
    competencia: date,
    fornecedor=None,
) -> Casamento:
    """Encontra a linha do balanço que o comprovante paga.

    Na ordem: o número do documento (exato), o número da nota e, por fim, o
    fornecedor do CNPJ com o valor do mês. Mais de uma linha que serve vira
    "ambíguo" — a gestão escolhe. Nenhuma vira "sem linha".
    """
    por_numero = [linha for linha in linhas if (linha.get("documento") or "") == numero]
    if len(por_numero) == 1:
        return Casamento("casado", linha=por_numero[0], motivo="número do documento")
    if len(por_numero) > 1:
        return Casamento(
            "ambiguo",
            candidatas=por_numero,
            motivo="mais de uma linha com o mesmo número de documento",
        )

    nota = _digitos(dados.get("numero_documento"))
    if nota:
        por_nota = [linha for linha in linhas if _nota_da_linha(linha) == nota]
        if len(por_nota) == 1:
            return Casamento("casado", linha=por_nota[0], motivo="número da nota")
        if len(por_nota) > 1:
            return Casamento(
                "ambiguo",
                candidatas=por_nota,
                motivo="mais de uma linha com a mesma nota",
            )

    valor = texto_para_decimal(dados.get("valor_total"))
    if valor is None:
        return Casamento("sem_linha", motivo="o comprovante não trouxe valor legível")

    candidatas = [
        linha
        for linha in linhas
        if _valor_da_linha(linha) is not None
        and abs(_valor_da_linha(linha) - valor) <= TOLERANCIA_DE_VALOR
    ]
    if fornecedor is not None:
        com_fornecedor = [
            linha for linha in candidatas if _mesmo_fornecedor(fornecedor, linha)
        ]
        if com_fornecedor:
            candidatas = com_fornecedor

    if len(candidatas) == 1:
        return Casamento(
            "casado",
            linha=candidatas[0],
            motivo="fornecedor e valor do mesmo mês",
        )
    if len(candidatas) > 1:
        return Casamento(
            "ambiguo",
            candidatas=candidatas,
            motivo="mais de uma linha com o valor do comprovante",
        )
    return Casamento("sem_linha", motivo="nenhuma linha do mês corresponde ao comprovante")


def _nota_da_linha(linha: dict) -> str:
    """O número de nota escrito na descrição da linha, quando há."""
    achado = _RE_NF.search(linha.get("descricao") or "")
    return achado.group(1) if achado else ""


def _valor_da_linha(linha: dict) -> Decimal | None:
    return texto_para_decimal(linha.get("valor"))


def _mesmo_fornecedor(fornecedor, linha: dict) -> bool:
    """Diz se o fornecedor do CNPJ aparece no nome do fornecedor da linha."""
    nome = (fornecedor.nome_razao_social or fornecedor.nome_fantasia or "").strip()
    if not nome:
        return True
    alvo = chave_de_comparacao(nome)
    da_linha = chave_de_comparacao(linha.get("fornecedor") or linha.get("descricao") or "")
    palavras = [palavra for palavra in alvo.split() if len(palavra) >= 4]
    return any(palavra in da_linha for palavra in palavras)


# -- Compra ou serviço ----------------------------------------------------------


def linha_e_compra(linha: dict) -> bool:
    """Diz se a linha comprou algo — material, peça, equipamento, reembolso.

    Olha a descrição inteira e o grupo declarado. O grupo é genérico no
    balancete real; a descrição é o que separa "Material p/ Elevador" de
    "Manutenção de Elevador".
    """
    descricao = chave_de_comparacao(linha.get("descricao") or "")
    if any(termo in descricao for termo in _TERMOS_DE_COMPRA):
        return True
    grupo = chave_de_comparacao(linha.get("grupo") or "")
    return any(termo in grupo for termo in _GRUPOS_DE_COMPRA)


def _fornecedor_do_comprovante(balanco, dados: dict):
    """O fornecedor cadastrado com o CNPJ do comprovante, quando existir."""
    from apps.cadastros.models import Fornecedor

    cnpj = _digitos(dados.get("cnpj"))
    if len(cnpj) != 14:
        return None
    return (
        Fornecedor.objects.filter(condominio=balanco.condominio, documento=cnpj).first()
    )


def _data_do_comprovante(dados: dict, balanco) -> date:
    valor = dados.get("data_compra")
    if valor:
        try:
            return date.fromisoformat(str(valor)[:10])
        except ValueError:
            pass
    return balanco.competencia


def _comprar_ou_completar(*, balanco, linha, dados, usuario, fornecedor, comprovante):
    """Confirma uma compra com os itens da nota, a nota anexada e a linha ligada.

    Quando a linha já aponta para uma compra ainda em rascunho — a "resumida" da
    linha —, ela é completada em vez de nascer outra. O destino do item é sempre
    uso imediato: o comprovante prova o que foi pago, e não repõe o estoque
    contado. Quando a nota não traz itens legíveis, a compra fica com uma linha
    só, com a descrição da despesa e o valor pago.
    """
    vinculo = linha_ja_ligada(balanco, linha.get("id"))
    compra = (
        vinculo.compra
        if vinculo is not None
        and vinculo.compra_id
        and vinculo.compra.status == StatusCompra.RASCUNHO
        else None
    )
    if compra is None:
        compra = estoque.criar_compra(
            condominio=balanco.condominio,
            criado_por=usuario,
            data_compra=_data_do_comprovante(dados, balanco),
            fornecedor=fornecedor,
            numero_documento=(str(dados.get("numero_documento") or ""))[:60],
            observacao=mascarar_cpf(
                f"Comprovante {linha.get('documento')} do balancete "
                f"{balanco.competencia:%m/%Y}"
            ),
            origem=OrigemCompra.BALANCETE,
            competencia_balancete=balanco.competencia,
        )
    else:
        # O rascunho já era desta linha: ele passa a declarar que veio do
        # balancete, sem perder o que já tinha.
        estoque.marcar_origem_do_balancete(
            compra=compra, competencia=balanco.competencia
        )

    itens = dados.get("itens") or []
    somados = ZERO
    for item in itens:
        quantidade = item.get("quantidade") or 1
        unitario = texto_para_decimal(item.get("valor_unitario"))
        total = texto_para_decimal(item.get("valor_total"))
        if unitario in (None, ZERO) and total is not None:
            try:
                unitario = (total / Decimal(str(quantidade))).quantize(ZERO)
            except Exception:  # pragma: no cover - quantidade degenerada
                unitario = None
        estoque.adicionar_item_compra(
            compra=compra,
            descricao=(item.get("descricao") or "")[:200] or "Item da nota",
            quantidade=quantidade,
            valor_unitario=unitario,
            unidade=item.get("unidade") or UnidadeMedida.UNIDADE,
            destino=DestinoDoItem.USO_IMEDIATO,
        )
        if total is not None:
            somados += total

    valor_da_linha = _valor_da_linha(linha) or ZERO
    # Sem itens legíveis — ou com itens que não somam nada — a compra resumida:
    # uma linha só, com a descrição da despesa e o valor pago.
    if not itens or somados <= ZERO:
        estoque.adicionar_item_compra(
            compra=compra,
            descricao=(linha.get("descricao") or "")[:200] or "Despesa do balancete",
            quantidade=1,
            valor_unitario=valor_da_linha,
            unidade=UnidadeMedida.UNIDADE,
            destino=DestinoDoItem.USO_IMEDIATO,
        )

    _anexar_nota(compra=compra, comprovante=comprovante, dados=dados, usuario=usuario)
    estoque.confirmar_compra(compra=compra, usuario=usuario)
    return compra


def _anexar_nota(*, compra, comprovante, dados, usuario) -> None:
    """Anexa o PDF do comprovante à compra como sua nota fiscal."""
    tipo = (
        TipoDocumentoCompra.NOTA_FISCAL
        if _digitos(dados.get("numero_documento"))
        else TipoDocumentoCompra.OUTRO
    )
    estoque.adicionar_documento_compra(
        compra=compra,
        arquivo=SimpleUploadedFile(
            f"comprovante-{comprovante.numero}.pdf",
            comprovante.conteudo,
            content_type=MIME_PDF,
        ),
        usuario=usuario,
        tipo_documento=tipo,
    )


# -- Duplicidade ----------------------------------------------------------------


def _linhas_do_balanco(balanco) -> list[dict]:
    """As linhas efetivas do balanço, com o número do documento já resolvido."""
    validado = de_dicionario_validado(balanco.dados_validados)
    return despesas_efetivas(validado.leitura or {})


def pagos_em_dobro(balanco) -> list[dict]:
    """As linhas que a própria administradora marcou como pagas em duplicidade."""
    resultado = []
    for linha in _linhas_do_balanco(balanco):
        descricao = linha.get("descricao") or ""
        if "duplicidade" in chave_de_comparacao(descricao):
            resultado.append(
                {
                    "linha_id": linha.get("id"),
                    "descricao": descricao,
                    "valor": _valor_da_linha(linha) or ZERO,
                    "aviso": "Pago em dobro: cobrar devolução",
                }
            )
    return resultado


def possiveis_lancamentos_em_dobro(condominio, *, excluir_balanco_id=None) -> list[dict]:
    """A mesma nota, na mesma parcela, paga em dois meses.

    Parcelas diferentes da mesma nota são parcelas, não duplicidade: só entra o
    que repete nota e parcela (ou nenhuma). Nada é apagado nem somado — o que
    sai daqui é uma pergunta, com os dois meses lado a lado.
    """
    from apps.balancos.constants import StatusBalanco
    from apps.balancos.models import BalancoMensal

    por_chave: dict[tuple[str, str], list[dict]] = {}
    consulta = (
        BalancoMensal.objects.filter(condominio=condominio)
        .exclude(status=StatusBalanco.SUBSTITUIDO)
        .order_by("competencia")
    )
    for balanco in consulta:
        if excluir_balanco_id and balanco.pk == excluir_balanco_id:
            continue
        for linha in _linhas_do_balanco(balanco):
            nota = _nota_da_linha(linha)
            if not nota:
                continue
            parcela = (linha.get("parcela") or "").strip()
            chave = (nota, parcela)
            por_chave.setdefault(chave, []).append(
                {
                    "competencia": balanco.competencia,
                    "mes": f"{balanco.competencia:%m/%Y}",
                    "descricao": linha.get("descricao") or "",
                    "valor": _valor_da_linha(linha) or ZERO,
                    "linha_id": linha.get("id"),
                    "balanco_id": str(balanco.pk),
                }
            )

    resultado = []
    for (nota, parcela), ocorrencias in por_chave.items():
        meses = {item["competencia"] for item in ocorrencias}
        if len(meses) < 2:
            continue
        resultado.append(
            {
                "nota": nota,
                "parcela": parcela,
                "ocorrencias": sorted(ocorrencias, key=lambda item: item["competencia"]),
                "aviso": "Possível lançamento em dobro — mesma nota e mesma parcela",
            }
        )
    return resultado


# -- Releitura ------------------------------------------------------------------


@transaction.atomic
def reler_comprovantes(
    balanco, *, usuario=None, gravar: bool = False, provider=None
) -> Resumo:
    """Percorre os comprovantes do balanço: lê, casa e (se pedido) grava.

    Sem ``gravar`` nada é escrito: o resumo diz o que a releitura faria. Com
    ``gravar``, cada comprovante vira um documento do condomínio, a linha de
    material ganha a compra confirmada com a nota anexada, e a linha de serviço
    só recebe o anexo.
    """
    resumo = Resumo()
    linhas = _linhas_do_balanco(balanco)
    resumo.total_de_linhas = len(linhas)
    com_comprovante: set[str] = set()

    comprovantes = extrair_comprovantes(balanco, provider=provider)
    resumo.comprovantes = len(comprovantes)

    for comprovante in comprovantes:
        dados = ler_comprovante(comprovante.conteudo)
        fornecedor = _fornecedor_do_comprovante(balanco, dados)
        casamento = casar(
            numero=comprovante.numero,
            dados=dados,
            linhas=linhas,
            competencia=balanco.competencia,
            fornecedor=fornecedor,
        )

        if casamento.estado == "casado":
            resumo.casados += 1
            com_comprovante.add(casamento.linha.get("id"))
        elif casamento.estado == "ambiguo":
            resumo.ambiguos += 1
            continue
        else:
            resumo.sem_linha += 1
            continue

        if not gravar or usuario is None:
            continue

        documento = _registrar_comprovante(
            balanco=balanco,
            comprovante=comprovante,
            dados=dados,
            usuario=usuario,
        )
        resumo.anexados += 1

        linha = casamento.linha
        if linha_e_compra(linha):
            compra = _comprar_ou_completar(
                balanco=balanco,
                linha=linha,
                dados=dados,
                usuario=usuario,
                fornecedor=fornecedor,
                comprovante=comprovante,
            )
            resumo.compras += 1
            _ligar_linha(balanco, linha, compra, usuario, documento)
        else:
            _ligar_linha(balanco, linha, None, usuario, documento)

    resumo.linhas_com_comprovante = len(com_comprovante)
    resumo.duplicidades = len(pagos_em_dobro(balanco))
    if gravar:
        resumo.duplicidades += len(
            possiveis_lancamentos_em_dobro(balanco.condominio, excluir_balanco_id=balanco.pk)
        )
    return resumo


def _registrar_comprovante(*, balanco, comprovante, dados, usuario):
    """Guarda o comprovante como documento do condomínio, com o arquivo junto."""
    tipo, _ = TipoDocumento.objects.get_or_create(
        condominio=balanco.condominio,
        nome=NOME_DO_TIPO,
        defaults={"criado_por": usuario},
    )
    documento = criar_documento(
        condominio=balanco.condominio,
        criado_por=usuario,
        dados={
            "tipo_documento": tipo,
            "titulo": f"Comprovante de despesa {comprovante.numero}"[:180],
            "numero_referencia": f"{balanco.competencia:%Y-%m}/{comprovante.numero}",
            "emissor": mascarar_cpf(str(dados.get("fornecedor") or ""))[:180],
            "observacao": mascarar_cpf(_resumo_do_comprovante(comprovante, dados)),
            "balanco": balanco,
            "pagina_origem": comprovante.pagina,
        },
    )
    arquivos_governanca.anexar_arquivo(
        documento=documento,
        arquivo=SimpleUploadedFile(
            f"comprovante-{comprovante.numero}.pdf",
            comprovante.conteudo,
            content_type=MIME_PDF,
        ),
        usuario=usuario,
    )
    return documento


def _resumo_do_comprovante(comprovante, dados) -> str:
    """Uma linha legível do que o comprovante traz, sem dado pessoal."""
    partes = [f"Comprovante {comprovante.numero}"]
    if dados.get("fornecedor"):
        partes.append(f"Emitente: {dados['fornecedor']}")
    if dados.get("numero_documento"):
        partes.append(f"Nota: {dados['numero_documento']}")
    if dados.get("data_compra"):
        partes.append(f"Data: {dados['data_compra']}")
    if dados.get("valor_total"):
        partes.append(f"Total: R$ {dados['valor_total']}")
    return " · ".join(partes)


def _ligar_linha(balanco, linha, compra, usuario, documento):
    """Liga a linha ao seu destino — a compra nova ou o que já estava ligado."""
    if compra is not None:
        existente = linha_ja_ligada(balanco, linha.get("id"))
        # A linha que já aponta para esta compra (a resumida completada) já
        # está ligada; criar o vínculo de novo esbarraria na unicidade.
        if existente is not None and existente.compra_id == compra.pk:
            return
        criar_vinculo(
            balanco=balanco,
            linha_id=linha.get("id"),
            descricao=linha.get("descricao") or "",
            valor=_valor_da_linha(linha) or ZERO,
            competencia=balanco.competencia,
            compra=compra,
            usuario=usuario,
            origem=OrigemVinculo.SUGESTAO_ACEITA,
        )
        return

    # Linha de serviço ou conta: o comprovante só fica anexado. Se a linha já
    # tem destino, ele continua; se não tem, a linha segue para a conferência
    # com o anexo guardado, sem que se invente um alvo.
    return


# -- O que a tela mostra --------------------------------------------------------


def comprovantes_do_balanco(balanco) -> dict:
    """O retrato dos comprovantes do mês para a aba "Comprovantes".

    Conta quantas linhas têm comprovante, lista as que ficaram sem nota, os
    comprovantes que não acharam linha, os ambíguos para escolher e as
    duplicidades. Nada aqui altera o balanço.
    """
    linhas = _linhas_do_balanco(balanco)
    numeros = {comprovante.numero for comprovante in extrair_comprovantes(balanco)}
    com_comprovante = [linha for linha in linhas if (linha.get("documento") or "") in numeros]
    sem_comprovante = [
        linha for linha in linhas if (linha.get("documento") or "") not in numeros
    ]
    return {
        "total_de_linhas": len(linhas),
        "linhas_com_comprovante": len(com_comprovante),
        "linhas_sem_comprovante": sem_comprovante,
        "comprovantes_sem_linha": _sem_linha(balanco, linhas, numeros),
        "duplicidades": pagos_em_dobro(balanco),
        "lancamentos_em_dobro": possiveis_lancamentos_em_dobro(
            balanco.condominio, excluir_balanco_id=balanco.pk
        ),
    }


def _sem_linha(balanco, linhas, numeros) -> list[str]:
    """Os comprovantes cujo número não corresponde a nenhuma linha do mês."""
    do_balanco = {linha.get("documento") for linha in linhas}
    return sorted(numero for numero in numeros if numero not in do_balanco)
