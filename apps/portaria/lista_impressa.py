"""A lista da portaria em PDF, para imprimir e deixar na guarita.

A tela do celular funciona sozinha, mas a guarita também precisa de papel para
quando a energia ou a internet faltam. Esta lista é o mesmo conteúdo da cópia
offline — unidades em ordem, moradores, autorizados e placas — numa folha A4
que a gestão imprime e troca a cada atualização.

O desenho é feito com o Pillow, sem navegador e sem serviço externo, como o
resto dos documentos do sistema. Nada de CPF, telefone, e-mail ou observação
entra no papel: ele circula pela portaria e é destruído depois.
"""
from __future__ import annotations

import io

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# A folha A4 retrato a 150 dpi — a mesma proporção dos demais documentos.
LARGURA = 1240
ALTURA = 1754
MARGEM = 92

FONTE_DO_TEXTO = (
    Path(__file__).resolve().parent.parent / "comunicacao" / "fontes" / "Montserrat.ttf"
)

# O fio de separação entre as unidades e o tom do texto secundário.
COR_TINTA = "#1F2933"
COR_FRACA = "#5B6B7B"
COR_LINHA = "#D8DEE6"

FRASE_CONFIDENCIAL = (
    "Documento confidencial — substituir a cada atualização e destruir a versão "
    "anterior"
)


def _fonte(tamanho: int, peso: int = 500):
    """A Montserrat no peso pedido; sem o arquivo, cai na fonte padrão do Pillow."""
    try:
        fonte = ImageFont.truetype(str(FONTE_DO_TEXTO), tamanho)
    except (OSError, ValueError):
        try:
            return ImageFont.load_default(size=tamanho)
        except (TypeError, OSError, ImportError, ValueError):
            return ImageFont.load_default()
    try:
        fonte.set_variation_by_axes([peso])
    except (OSError, ValueError, AttributeError):
        pass
    return fonte


def _quebrar(desenho, texto: str, fonte, largura: int) -> list[str]:
    """Quebra um texto em linhas que cabem na largura dada."""
    palavras = (texto or "").split()
    if not palavras:
        return [""]
    linhas = []
    atual = palavras[0]
    for palavra in palavras[1:]:
        tentativa = f"{atual} {palavra}"
        if desenho.textlength(tentativa, font=fonte) <= largura:
            atual = tentativa
        else:
            linhas.append(atual)
            atual = palavra
    linhas.append(atual)
    return linhas


def desenhar_pdf(*, condominio, unidades, agora) -> bytes:
    """Desenha a lista da portaria e devolve os bytes de um PDF A4.

    Cada unidade vira um bloco com o rótulo, os moradores com o vínculo, os
    autorizados permanentes e as placas. A paginação é feita na hora: o que não
    cabe numa folha segue na próxima, sempre com a data e a frase confidencial
    no rodapé.
    """
    fonte_titulo = _fonte(46, peso=700)
    fonte_sub = _fonte(26, peso=500)
    fonte_unidade = _fonte(34, peso=700)
    fonte_linha = _fonte(28, peso=500)
    fonte_rodape = _fonte(22, peso=500)

    nome_condominio = getattr(condominio, "nome", "") or "Condomínio"
    data_legivel = agora.strftime("%d/%m/%Y %H:%M")
    largura_util = LARGURA - 2 * MARGEM

    paginas: list[Image.Image] = []
    imagem = None
    desenho = None
    y = 0
    limite = ALTURA - 140  # o conteúdo não desce além do rodapé

    def nova_pagina():
        nonlocal imagem, desenho, y
        imagem = Image.new("RGB", (LARGURA, ALTURA), "white")
        desenho = ImageDraw.Draw(imagem)
        desenho.text((MARGEM, MARGEM), "Lista da portaria", font=fonte_titulo, fill=COR_TINTA)
        desenho.text(
            (MARGEM, MARGEM + 64),
            nome_condominio,
            font=fonte_sub,
            fill=COR_FRACA,
        )
        y = MARGEM + 130

    def fechar_pagina():
        if imagem is None:
            return
        desenho.line(
            [(MARGEM, ALTURA - 120), (LARGURA - MARGEM, ALTURA - 120)],
            fill=COR_LINHA,
            width=2,
        )
        desenho.text(
            (MARGEM, ALTURA - 100),
            FRASE_CONFIDENCIAL,
            font=fonte_rodape,
            fill=COR_FRACA,
        )
        rodape = f"Emitido em {data_legivel}"
        largura_rodape = desenho.textlength(rodape, font=fonte_rodape)
        desenho.text(
            (LARGURA - MARGEM - largura_rodape, ALTURA - 100),
            rodape,
            font=fonte_rodape,
            fill=COR_FRACA,
        )
        paginas.append(imagem)

    nova_pagina()
    if not unidades:
        desenho.text(
            (MARGEM, y),
            "Nenhuma unidade cadastrada neste condomínio.",
            font=fonte_linha,
            fill=COR_FRACA,
        )

    for unidade in unidades:
        linhas = [
            ("morador", f"{morador['nome']} · {morador['vinculo']}")
            for morador in unidade["moradores"]
        ]
        linhas += [
            ("autorizado", f"{item['nome']} (autorizado · {item['relacao']})")
            for item in unidade["autorizados"]
        ]
        linhas += [
            ("veiculo", f"{veiculo['placa']} · {veiculo['modelo']} {veiculo['cor']}".strip())
            for veiculo in unidade["veiculos"]
        ]
        if not linhas:
            linhas = [("vazio", "Sem moradores, autorizados ou veículos cadastrados.")]

        # A unidade e todas as suas linhas precisam caber juntas na página: mede
        # antes de desenhar e, se não couber, começa uma folha nova.
        altura_bloco = 52
        for _tipo, texto in linhas:
            altura_bloco += 40 * len(_quebrar(desenho, texto, fonte_linha, largura_util - 24))
        if y + altura_bloco > limite:
            fechar_pagina()
            nova_pagina()

        desenho.text(
            (MARGEM, y), unidade["rotulo"], font=fonte_unidade, fill=COR_TINTA
        )
        y += 52
        for tipo, texto in linhas:
            cor = COR_FRACA if tipo in ("autorizado", "veiculo", "vazio") else COR_TINTA
            for linha in _quebrar(desenho, texto, fonte_linha, largura_util - 24):
                desenho.text((MARGEM + 24, y), linha, font=fonte_linha, fill=cor)
                y += 40
        desenho.line([(MARGEM, y + 8), (LARGURA - MARGEM, y + 8)], fill=COR_LINHA, width=1)
        y += 24

    fechar_pagina()

    destino = io.BytesIO()
    primeira, *resto = paginas
    primeira.save(
        destino,
        format="PDF",
        resolution=150.0,
        save_all=True,
        append_images=resto,
    )
    return destino.getvalue()
