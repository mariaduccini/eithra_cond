"""O acervo técnico do prédio: as pranchas e os projetos, ligados ao que mostram.

A planta da G2, o PPCI, o projeto do SPDA e o laudo do elevador são documentos
como qualquer outro — o que os torna peça do acervo é a disciplina. Este módulo
responde às perguntas que a tela faz sobre eles, sempre por ligação explícita e
nunca por adivinhação:

- **Onde este documento entra na lista?** Pela ordem do prédio — as garagens, o
  playground, os andares, a cobertura; o que não tem local vem por último.
- **O que este texto sugere?** A disciplina que as palavras do relato apontam
  (hidrante leva a incêndio, vazamento a hidrossanitária). É sugestão de leitura,
  não de gravação: quem liga é a gestão.
- **O que este PDF diz?** O texto que se consegue ler das páginas — a camada
  textual pelo ``pypdf``; vazio aquilo, o OCR local do estoque, sem nuvem e sem
  IA. Nada aqui inventa: o que não se lê fica em branco.
"""
from __future__ import annotations

import io
import unicodedata

from django.db.models import Q

from .constants import (
    DISCIPLINAS_TECNICAS,
    ICONE_DA_DISCIPLINA,
    PALAVRAS_POR_DISCIPLINA,
    DisciplinaTecnica,
)
from .models import DocumentoOperacional, VinculoDocumentoTecnico

# Quantas páginas se leem de um PDF, seja a camada textual, seja o OCR.
LIMITE_DE_PAGINAS = 40
# Quantos documentos o bloco "Sugeridos" mostra.
LIMITE_DE_SUGERIDOS = 3

# A posição de um documento sem local: depois de todos os locais do prédio.
SEM_LOCAL = (99, 0, "")


def sem_acento(texto) -> str:
    """A mesma palavra sem acento: é o que deixa a comparação de texto previsível."""
    decomposto = unicodedata.normalize("NFKD", texto or "")
    return decomposto.encode("ascii", "ignore").decode("ascii")


def _normalizado(texto) -> str:
    return sem_acento(texto or "").lower()


# -- Leitura de vocabulário -----------------------------------------------------


def do_acervo():
    """Os documentos que são peça do acervo: os que têm disciplina.

    Documento sem disciplina é documento comum — ata, apólice, laudo de
    validade —, e continua aparecendo na lista comum, nunca neste acervo.
    """
    return DocumentoOperacional.objects.exclude(disciplina="")


def rotulo_da_disciplina(valor: str) -> str:
    """O nome humano da disciplina, ou vazio quando não é uma do acervo."""
    if valor in DISCIPLINAS_TECNICAS:
        return DisciplinaTecnica(valor).label
    return ""


def icone_da_disciplina(valor: str) -> str:
    """O ícone da disciplina, com um documento em branco como resposta neutra."""
    return ICONE_DA_DISCIPLINA.get(valor, "bx-file-blank")


def disciplinas_na_ordem(valores) -> list:
    """As disciplinas presentes, na ordem fixa do vocabulário.

    A ordem é a da declaração — arquitetura, estrutura, elétrica, hidrossanitária,
    incêndio... —, e não a da chegada dos documentos, para a lista do acervo ter
    sempre a mesma cara.
    """
    presentes = set(valores)
    return [valor for valor in DISCIPLINAS_TECNICAS if valor in presentes]


def disciplina_do_texto(texto) -> str:
    """A disciplina que as palavras do texto sugerem.

    A leitura é por palavra e para na primeira disciplina que aparece — a ordem
    das palavras foi escrita do caso mais específico ao mais genérico. Sem
    palavra conhecida, a resposta é vazio: não se adivinha disciplina.
    """
    alvo = _normalizado(texto)
    if not alvo:
        return ""
    for disciplina, palavras in PALAVRAS_POR_DISCIPLINA:
        for palavra in palavras:
            if _normalizado(palavra) in alvo:
                return disciplina
    return ""


# -- Ordem do prédio ------------------------------------------------------------


def ordem_do_local(local) -> tuple:
    """A posição do local na ordem em que se olha o prédio.

    Garagens G1 a G4, o playground, os andares do 1º ao 16º e a cobertura; o que
    não pertence a um nível (torre, fachada, depósito) vem depois de tudo.
    """
    from apps.cadastros.niveis import (
        BAIXOS,
        COBERTURA,
        DUPLEX,
        PLAYGROUND,
        andar_do_nome,
        nivel_do_local,
    )

    nivel = nivel_do_local(local.nome)
    if nivel.startswith("g"):
        return (0, int(nivel[1]), local.nome)
    if nivel == PLAYGROUND:
        return (1, 0, local.nome)
    if nivel in (BAIXOS, DUPLEX):
        return (2, andar_do_nome(local.nome) or 0, local.nome)
    if nivel == COBERTURA:
        return (3, 0, local.nome)
    return (4, 0, local.nome)


def chave_do_documento(documento) -> tuple:
    """A posição do documento na ordem do prédio, pelo seu primeiro local."""
    locais = list(documento.locais.all())
    if not locais:
        return SEM_LOCAL
    return min(ordem_do_local(local) for local in locais)


def local_principal(documento):
    """O local que dá a este documento a sua posição: o primeiro na ordem do prédio."""
    locais = list(documento.locais.all())
    if not locais:
        return None
    return min(locais, key=ordem_do_local)


# -- Documentos ligados ---------------------------------------------------------


def documentos_do_local(local):
    """Os documentos técnicos ligados a este local."""
    return do_acervo().filter(locais=local)


def documentos_do_equipamento(equipamento):
    """Os documentos técnicos do equipamento e, também, os do local onde ele está.

    Quem abre a bomba de recalque quer ver a prancha da casa de bombas: o
    equipamento herda a leitura do seu local.
    """
    condicoes = Q(equipamentos=equipamento)
    if equipamento.local_id:
        condicoes |= Q(locais=equipamento.local_id)
    return do_acervo().filter(condicoes).distinct()


def documentos_da_demanda(demanda):
    """Os documentos técnicos ligados ao local e ao equipamento desta demanda."""
    return _documentos_do_fato(
        demanda.condominio_id,
        vinculo=Q(vinculos_tecnicos__demanda=demanda),
        local_id=demanda.local_id,
        equipamento=demanda.equipamento,
    )


def documentos_da_manutencao(manutencao):
    """Os documentos técnicos ligados ao local e ao equipamento desta manutenção."""
    return _documentos_do_fato(
        manutencao.condominio_id,
        vinculo=Q(vinculos_tecnicos__manutencao=manutencao),
        local_id=manutencao.local_id,
        equipamento=manutencao.equipamento,
    )


def documentos_do_projeto(projeto):
    """Os documentos técnicos ligados explicitamente a este projeto."""
    return (
        do_acervo()
        .filter(condominio_id=projeto.condominio_id, vinculos_tecnicos__projeto=projeto)
        .distinct()
    )


def _documentos_do_fato(condominio_id, *, vinculo, local_id, equipamento):
    """Junta, num conjunto só, o vínculo explícito e os locais/equipamentos do fato."""
    condicoes = vinculo
    if local_id:
        condicoes |= Q(locais=local_id)
    if equipamento is not None:
        condicoes |= Q(equipamentos=equipamento)
        if equipamento.local_id:
            condicoes |= Q(locais=equipamento.local_id)
    return do_acervo().filter(condominio_id=condominio_id).filter(condicoes).distinct()


def sugeridos_para(*, condominio, texto, excluir=(), limite=LIMITE_DE_SUGERIDOS):
    """Até ``limite`` documentos da disciplina que o texto sugere, sem os já ligados."""
    disciplina = disciplina_do_texto(texto)
    if not disciplina:
        return []
    ids = [item.pk for item in excluir] if excluir else []
    return list(
        do_acervo()
        .filter(condominio=condominio, disciplina=disciplina)
        .exclude(pk__in=ids)
        .order_by("prancha", "titulo")[:limite]
    )


def vinculos_do_fato(*, demanda=None, manutencao=None, projeto=None):
    """Os vínculos técnicos de um fato, para a tela saber o que já foi ligado."""
    return VinculoDocumentoTecnico.objects.filter(
        demanda=demanda, manutencao=manutencao, projeto=projeto
    )


def documento_ligado(*, documento, demanda=None, manutencao=None, projeto=None) -> bool:
    """Se este documento já está ligado a este fato."""
    return VinculoDocumentoTecnico.objects.filter(
        documento=documento,
        demanda=demanda,
        manutencao=manutencao,
        projeto=projeto,
    ).exists()


# -- O bloco nas telas ----------------------------------------------------------
#
# O mesmo bloco "Documentos técnicos" aparece no detalhe do equipamento, do
# local, no painel do prédio e nas telas de demanda, manutenção e projeto. O que
# muda entre elas é só o que já está ligado e se ali se pode ligar mais.


def linha_do_bloco(documento, *, ligado: bool = False) -> dict:
    """Uma linha do bloco: o que é, como abrir e se dá para desligar."""
    return {
        "pk": documento.pk,
        "titulo": documento.titulo,
        "prancha": documento.prancha,
        "revisao": documento.revisao,
        "tem_arquivo": bool(documento.arquivos.all()),
        "ligado": ligado,
    }


def bloco_tecnico(
    *,
    documentos=(),
    sugeridos=(),
    ligados_ids=(),
    pode_ligar=False,
    alvo_tipo="",
    alvo_id="",
    voltar="",
) -> dict:
    """O contexto do bloco "Documentos técnicos" de uma tela.

    Vazio quando não há documento nem sugestão: bloco vazio não aparece. O que
    se lê pelo local ou pelo equipamento só se abre; o que foi ligado à mão —
    ``ligados_ids`` — pode ser desligado por quem mantém o acervo.
    """
    documentos = list(documentos)
    sugeridos = list(sugeridos)
    if not documentos and not sugeridos:
        return {}
    ids = set(ligados_ids)
    return {
        "documentos_tecnicos": [
            linha_do_bloco(documento, ligado=documento.pk in ids)
            for documento in documentos
        ],
        "documentos_sugeridos": [
            linha_do_bloco(documento) for documento in sugeridos
        ],
        "pode_ligar_acervo": bool(pode_ligar),
        "acervo_alvo_tipo": alvo_tipo,
        "acervo_alvo_id": alvo_id,
        "acervo_voltar": voltar,
    }


def bloco_do_fato(
    *,
    condominio,
    documentos,
    ligados_ids=(),
    texto="",
    alvo_tipo="",
    alvo_id="",
    voltar="",
    pode_ligar=False,
) -> dict:
    """O bloco de uma demanda, manutenção ou projeto: os ligados e até 3 sugestões."""
    ligados = list(documentos)
    sugeridos = (
        sugeridos_para(condominio=condominio, texto=texto, excluir=ligados)
        if pode_ligar
        else []
    )
    return bloco_tecnico(
        documentos=ligados,
        sugeridos=sugeridos,
        ligados_ids=ligados_ids,
        pode_ligar=pode_ligar,
        alvo_tipo=alvo_tipo,
        alvo_id=alvo_id,
        voltar=voltar,
    )


# -- Leitura do PDF -------------------------------------------------------------

# Os PDFs de prancha quase não têm texto: o desenho é vetor, o que se lê é a
# legenda. Por isso a leitura tenta a camada textual e, quando ela vem vazia,
# cai no OCR local — o mesmo motor do estoque, sem nuvem e sem IA.
MIME_PDF = "application/pdf"


def texto_do_pdf(conteudo: bytes) -> str:
    """O texto legível de um PDF: a camada textual ou, vazia, o OCR local.

    Nada é enviado para fora e nada é inventado: o que não se lê fica em branco.
    PDF protegido, ilegível ou com mais páginas do que o limite devolve vazio em
    vez de arriscar uma leitura parcial que enganaria a consulta.
    """
    from pypdf import PdfReader

    try:
        leitor = PdfReader(io.BytesIO(conteudo), strict=False)
    except Exception:
        return ""
    if getattr(leitor, "is_encrypted", False):
        return ""
    if len(leitor.pages) > LIMITE_DE_PAGINAS:
        return ""

    nativo = _texto_nativo(leitor)
    if nativo:
        return nativo
    return _texto_por_ocr(conteudo)


def _texto_nativo(leitor) -> str:
    """A camada textual das páginas, quando o PDF foi gerado com texto."""
    partes = []
    for pagina in leitor.pages[:LIMITE_DE_PAGINAS]:
        try:
            partes.append(pagina.extract_text() or "")
        except Exception:
            continue
    return "\n".join(partes).strip()


def _texto_por_ocr(conteudo: bytes) -> str:
    """Reconhece página a página, com o mesmo motor OCR do estoque."""
    from apps.estoque.leitura_compra import _texto_de_imagem, ocr_disponivel

    if not ocr_disponivel():
        return ""
    try:
        import pypdfium2
    except ImportError:
        return ""

    documento = pypdfium2.PdfDocument(io.BytesIO(conteudo))
    try:
        paginas = []
        for indice in range(min(len(documento), LIMITE_DE_PAGINAS)):
            bitmap = documento[indice].render(scale=2)
            paginas.append(_texto_de_imagem(bitmap.to_pil()))
        return "\n".join(paginas).strip()
    finally:
        documento.close()


def texto_do_acervo(*, conteudo: bytes, mime_type: str) -> str:
    """O texto a guardar de um arquivo do acervo — só PDFs rendem texto."""
    if mime_type != MIME_PDF:
        return ""
    return texto_do_pdf(conteudo)
