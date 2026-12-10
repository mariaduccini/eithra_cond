"""Apoio aos testes de entrada do balanço.

Reúne apenas o que os testes repetem: pessoas, vínculos, um PDF com camada
textual e o que mais o detector de layout precisa. Nenhum teste unitário fala
com o Supabase real, e nenhum arquivo de balanço de verdade entra aqui.

O PDF genérico, a foto sintética e o storage em memória são material neutro e
vivem na camada compartilhada; são reexportados por aqui para que os testes
continuem importando do lugar de sempre, sem uma segunda cópia do mesmo arquivo.
"""
from datetime import date
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.balancos.models import BalancoMensal
from apps.condominios.constants import Papel
from apps.condominios.models import AcessoUsuarioCondominio
from apps.core.tests.apoio import (  # noqa: F401  (reexportado aos testes)
    CONTEUDO_JPG,
    CONTEUDO_PDF,
    CONTEUDO_PNG,
    CONTEUDO_WEBP,
    HASH_PDF,
    NOME_ARQUIVO,
    NOME_FOTO,
    StorageDeMentira,
    foto,
    gerar_png,
    gerar_webp,
    jpg,
    pdf,
    png,
    webp,
)


def criar_pessoa(email, nome="Pessoa de Teste"):
    """Cria uma pessoa de teste. Nunca usa dados reais."""
    return get_user_model().objects.create_user(
        email=email, password="senha-forte-123", full_name=nome
    )


def criar_vinculo(usuario, condominio, papel=Papel.SINDICA, ativo=True):
    """Liga uma pessoa a um condomínio, com o papel exercido lá."""
    return AcessoUsuarioCondominio.objects.create(
        usuario=usuario, condominio=condominio, papel=papel, ativo=ativo
    )


class PaginaDeImagem:
    """Marca uma página sem camada textual, com uma imagem no lugar.

    Representa anexos e comprovantes digitalizados: entram no PDF, mas não
    podem influenciar a detecção do layout.
    """


def pdf_textual(*paginas, nome=NOME_ARQUIVO):
    """Monta um PDF sintético com camada textual legível.

    O objetivo é exercitar o detector de layout com marcadores controlados,
    sem depender de arquivo financeiro real nem de biblioteca gráfica externa.
    """
    return SimpleUploadedFile(nome, gerar_pdf_textual(*paginas), content_type="application/pdf")


def gerar_pdf_textual(*paginas) -> bytes:
    """Gera um PDF mínimo com texto pesquisável.

    Cada argumento é uma página. Uma string vira uma página com camada textual;
    uma ``PaginaDeImagem`` vira uma página sem texto, só com uma imagem — é assim
    que os testes representam anexos e comprovantes digitalizados, que não podem
    determinar o layout.
    """
    if not paginas:
        paginas = ("Documento sintético.",)

    # 1 = catálogo, 2 = árvore de páginas; o resto é atribuído na ordem.
    proximo_numero = 3
    objetos: dict[int, bytes] = {}

    def reservar() -> int:
        nonlocal proximo_numero
        numero = proximo_numero
        proximo_numero += 1
        return numero

    numero_fonte = reservar()
    objetos[numero_fonte] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"

    referencias_paginas: list[str] = []
    for pagina in paginas:
        numero_pagina = reservar()
        numero_conteudo = reservar()
        recursos = f"/Font << /F1 {numero_fonte} 0 R >>"

        if isinstance(pagina, PaginaDeImagem):
            numero_imagem = reservar()
            objetos[numero_imagem] = _objeto_de_imagem()
            recursos += f" /XObject << /Imagem {numero_imagem} 0 R >>"
            stream = b"q Q"
        else:
            stream = _stream_de_texto(pagina)

        objetos[numero_pagina] = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << {recursos} >> "
            f"/Contents {numero_conteudo} 0 R >>"
        ).encode("latin-1")
        objetos[numero_conteudo] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("latin-1")
            + stream
            + b"\nendstream"
        )
        referencias_paginas.append(f"{numero_pagina} 0 R")

    objetos[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objetos[2] = (
        "<< /Type /Pages /Kids ["
        + " ".join(referencias_paginas)
        + f"] /Count {len(paginas)} >>"
    ).encode("latin-1")

    numeros = sorted(objetos)
    pdf_bytes = BytesIO()
    pdf_bytes.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    deslocamentos: dict[int, int] = {}

    for numero in numeros:
        deslocamentos[numero] = pdf_bytes.tell()
        pdf_bytes.write(f"{numero} 0 obj\n".encode("latin-1"))
        pdf_bytes.write(objetos[numero])
        pdf_bytes.write(b"\nendobj\n")

    inicio_xref = pdf_bytes.tell()
    pdf_bytes.write(f"xref\n0 {len(numeros) + 1}\n".encode("latin-1"))
    pdf_bytes.write(b"0000000000 65535 f \n")
    for numero in numeros:
        pdf_bytes.write(f"{deslocamentos[numero]:010d} 00000 n \n".encode("latin-1"))
    pdf_bytes.write(
        (
            f"trailer\n<< /Size {len(numeros) + 1} /Root 1 0 R >>\n"
            f"startxref\n{inicio_xref}\n%%EOF"
        ).encode("latin-1")
    )
    return pdf_bytes.getvalue()


def _objeto_de_imagem() -> bytes:
    """Imagem mínima de 1x1, só para o detector contar um XObject de imagem."""
    dados = bytes([0x00, 0x00, 0x00])
    return (
        "<< /Type /XObject /Subtype /Image /Width 1 /Height 1 "
        "/ColorSpace /DeviceRGB /BitsPerComponent 8 "
        f"/Length {len(dados)} >>\nstream\n".encode("latin-1")
        + dados
        + b"\nendstream"
    )


def _stream_de_texto(texto: str) -> bytes:
    linhas = [linha.strip() for linha in (texto or "").splitlines() if linha.strip()]
    if not linhas:
        linhas = ["Documento sintético."]

    partes = [b"BT\n/F1 12 Tf\n50 742 Td\n"]
    primeira = True
    for linha in linhas:
        if not primeira:
            partes.append(b"0 -16 Td\n")
        primeira = False
        escapada = (
            linha.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        )
        partes.append(f"({escapada}) Tj\n".encode("latin-1", errors="replace"))
    partes.append(b"ET")
    return b"".join(partes)


# -- Balanço confirmado e suas linhas de despesa --------------------------------
# Um balanço confirmado com uma leitura mínima, fiel ao contrato, e as linhas de
# despesa no formato cru que a leitura entrega. É o material que os testes de
# vínculo usam para dizer "esta linha do mês pagou aquele serviço" sem passar
# pela importação de um PDF de verdade.

COMPETENCIA_PADRAO = date(2026, 10, 1)


def linha_de_despesa(
    descricao, valor, *, natureza="", fornecedor="", interna=False,
    documento=None, parcela=None, grupo="Manutenção",
):
    """Uma linha de despesa lida, no formato cru da leitura."""
    return {
        "descricao_original": descricao,
        "descricao_normalizada": descricao.lower(),
        "valor": valor,
        "categoria_original": grupo,
        "natureza": natureza,
        "fornecedor_candidato": fornecedor,
        "interna": interna,
        "documento": documento,
        "parcela": parcela,
        "procedencia": {"pagina": 1},
    }


def _dados_validados(*despesas, competencia):
    """Um ``dados_validados`` mínimo, fiel ao contrato, com as despesas dadas."""
    leitura = {
        "schema_versao": 1,
        "competencia": competencia.isoformat(),
        "receitas_total": "1000.00",
        "despesas_total": "600.00",
        "soma_despesas_extraida": "600.00",
        "saldos": [],
        "categorias": [],
        "grupos": [],
        "receitas": [],
        "despesas": list(despesas),
        "provenance": {},
        "resumo": {},
    }
    return {
        "schema_versao": 1,
        "origem_schema_versao": 1,
        "competencia": competencia.isoformat(),
        "receitas_total": "1000.00",
        "despesas_total": "600.00",
        "total_declarado_despesas": "600.00",
        "total_detalhado_identificado": "600.00",
        "valor_nao_associado": "0.00",
        "percentual_detalhamento": "100.00",
        "confirmado_com_ressalvas": False,
        "confirmado_em": None,
        "leitura": leitura,
    }


def criar_balanco_confirmado(
    condominio, usuario, *despesas, competencia=COMPETENCIA_PADRAO, **extra
):
    """Grava um balanço confirmado com a leitura dada, sem acionar a validação."""
    dados = {
        "condominio": condominio,
        "criado_por": usuario,
        "competencia": competencia,
        "validado_por": usuario,
        "validado_em": timezone.now(),
        "dados_validados": _dados_validados(*despesas, competencia=competencia),
    }
    dados.update(extra)
    return BalancoMensal.objects.create(**dados)


def id_da_linha(balanco, descricao):
    """O identificador estável da linha pela sua descrição, como a tela vê."""
    from apps.balancos.contratos import de_dicionario_validado
    from apps.balancos.correcoes import despesas_efetivas

    leitura = de_dicionario_validado(balanco.dados_validados).leitura or {}
    for despesa in despesas_efetivas(leitura):
        if despesa["descricao"] == descricao:
            return despesa["id"]
    raise AssertionError(f"linha não encontrada: {descricao}")
