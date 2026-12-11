"""O comunicado no modelo do prédio.

Este é o desenho que a síndica já usava fora do sistema: uma página A4 de fundo
marrom-escuro, com duas faixas curvas âmbar nos cantos, a logo do condomínio, a
pílula "COMUNICADO AOS MORADORES", o assunto com selo, a mensagem numa caixa
creme, os blocos de apoio e a lista, e o fechamento. Ele é montado pelo texto —
nada aqui é escolhido na hora: o sistema gera sempre o mesmo padrão.

Convive com o desenho antigo (``cartao.py``): os comunicados que já existiam
continuam saindo por lá, e os novos nascem aqui. Os dois desenham com o Pillow,
sem navegador e sem serviço externo.

A mesma página vira duas saídas: o PNG de fundo escuro, para o WhatsApp, e o PDF
de fundo creme, para imprimir e afixar no elevador. É a mesma arte; o que muda é
a paleta, decidida num só lugar. Os ícones são os glifos da fonte Boxicons que já
está no repositório, e o texto é Montserrat.
"""
from __future__ import annotations

import io

from datetime import date
from pathlib import Path

from django.conf import settings as django_settings
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError

from apps.condominios import cores as cores_do_condominio

from .constants import (
    EstiloDeFechamento,
    MAXIMO_DE_ITENS_NA_LISTA,
    TomDoSelo,
    glifo_do_icone,
    icone_do_catalogo,
)

# A página A4 retrato, na proporção exata do desenho aprovado.
LARGURA = 1240
ALTURA = 1754

# A margem lateral única. Todo bloco respira dentro dela.
MARGEM = 92

# O tamanho mínimo da letra do texto corrido: abaixo disto o texto deixa de ser
# legível a distância, e o formulário recusa antes de chegar ao desenho.
TAMANHO_MINIMO = 38

# A faixa de baixo da página: o fio âmbar, o texto do rodapé e o limite que o
# conteúdo não pode ultrapassar. O fechamento é ancorado por baixo nesse limite,
# e os blocos são medidos antes de desenhar para nunca invadirem uns aos outros.
BASE_DO_RODAPE = ALTURA - 96  # a linha de base do texto do rodapé
LINHA_DO_RODAPE = BASE_DO_RODAPE - 46  # o fio âmbar, acima do texto
FIM_DO_CONTEUDO = LINHA_DO_RODAPE - 40  # nada do conteúdo desce além daqui

# O respiro entre um bloco e o seguinte.
ESPACO_ENTRE_BLOCOS = 44

# O PNG usa o fundo marrom do prédio; o PDF inverte para o creme de imprimir.
PALETA_ESCURA = {
    "fundo": "#2A120A",
    "cheio": "#F5A400",
    "claro": "#F9C46B",
    "texto": "#FFFFFF",
    "caixa": "#F6EEE3",
    "tinta": "#2A120A",
    "contorno": "#F5A400",
    "verde": "#1E8E3E",
    "vermelho": "#C62828",
}
PALETA_CLARA = {
    "fundo": "#F6EEE3",
    "cheio": "#F5A400",
    "claro": "#F9C46B",
    "texto": "#2A120A",
    "caixa": "#FFFFFF",
    "tinta": "#2A120A",
    "contorno": "#F5A400",
    "verde": "#1E8E3E",
    "vermelho": "#C62828",
}

# Os arquivos das fontes. Sem a Montserrat, o desenho cai na fonte padrão do
# Pillow — não quebra por causa de um arquivo ausente.
_PASTA_DAS_FONTES = Path(__file__).resolve().parent / "fontes"
FONTE_DO_TEXTO = _PASTA_DAS_FONTES / "Montserrat.ttf"
FONTE_DOS_ICONES = (
    Path(getattr(django_settings, "BASE_DIR", "."))
    / "static"
    / "vendor"
    / "boxicons"
    / "fonts"
    / "boxicons.ttf"
)

# Os pesos usados no desenho: o título é extra-negrito e o texto corrido é
# negrito. A Montserrat é variável, e o peso é escolhido por eixo.
PESO_TITULO = 800
PESO_TEXTO = 700


def cores_do_predio(*, condominio=None, claro: bool = False) -> dict[str, str]:
    """A paleta do modelo do prédio, pronta para o desenho e para a prévia.

    Quando o condomínio tem uma cor principal cadastrada, ela toma o lugar do
    âmbar — a marca do prédio entra sem apagar o fundo marrom. Sem cor própria,
    vale o âmbar do padrão. Uma só paleta serve ao PNG e ao PDF.
    """
    paleta = dict(PALETA_CLARA if claro else PALETA_ESCURA)

    if condominio is not None:
        principal = getattr(condominio, "cor_principal", "")
        if cores_do_condominio.cor_valida(principal):
            paleta["cheio"] = principal
            paleta["claro"] = cores_do_condominio.tom_claro(principal)
            paleta["contorno"] = principal
    return paleta


# -- Saídas ---------------------------------------------------------------------


def desenhar_png(comunicacao, *, logo_bytes: bytes | None = None, foto_bytes: bytes | None = None) -> bytes:
    """Desenha o comunicado do prédio no fundo escuro e devolve o PNG."""
    imagem = desenhar_pagina(
        comunicacao, logo_bytes=logo_bytes, foto_bytes=foto_bytes, claro=False
    )
    destino = io.BytesIO()
    imagem.save(destino, format="PNG", optimize=True)
    return destino.getvalue()


def desenhar_pdf(comunicacao, *, logo_bytes: bytes | None = None, foto_bytes: bytes | None = None) -> bytes:
    """Desenha o comunicado do prédio no fundo creme e devolve um PDF de A4.

    A resolução é fixada para que 1240 × 1754 px correspondam a uma folha A4
    (210 × 297 mm), sem reescalonamento na impressão.
    """
    imagem = desenhar_pagina(
        comunicacao, logo_bytes=logo_bytes, foto_bytes=foto_bytes, claro=True
    )
    destino = io.BytesIO()
    imagem.save(destino, format="PDF", resolution=150.0)
    return destino.getvalue()


def desenhar_pagina(comunicacao, *, logo_bytes=None, foto_bytes=None, claro: bool = False):
    """Desenha a página inteira e devolve a imagem do Pillow, sem salvar nada."""
    paleta = cores_do_predio(condominio=comunicacao.condominio, claro=claro)
    imagem = Image.new("RGB", (LARGURA, ALTURA), _rgb(paleta["fundo"]))
    desenho = ImageDraw.Draw(imagem)

    _desenhar_arcos(desenho, paleta)

    y = MARGEM
    y = _desenhar_logo(imagem, y, logo_bytes) + 40
    y = _desenhar_pilula_do_titulo(desenho, paleta, y) + 54
    y = _desenhar_assunto(desenho, paleta, comunicacao, y) + 48

    y = _desenhar_blocos(imagem, desenho, paleta, comunicacao, y, foto_bytes)
    _desenhar_fechamento(desenho, paleta, comunicacao)
    _desenhar_rodape(desenho, paleta, comunicacao)
    return imagem


# -- Peças do desenho -----------------------------------------------------------


def _desenhar_arcos(desenho, paleta) -> None:
    """As duas faixas curvas dos cantos — o único ornamento do fundo."""
    raio = 560
    espessura_clara = 54
    espessura = 34

    # Canto superior esquerdo.
    canto = (-raio, -raio, raio, raio)
    desenho.arc(canto, start=0, end=90, fill=_rgb(paleta["claro"]), width=espessura_clara)
    desenho.arc(canto, start=0, end=90, fill=_rgb(paleta["cheio"]), width=espessura)

    # Canto inferior direito.
    canto = (LARGURA - raio, ALTURA - raio, LARGURA + raio, ALTURA + raio)
    desenho.arc(canto, start=180, end=270, fill=_rgb(paleta["claro"]), width=espessura_clara)
    desenho.arc(canto, start=180, end=270, fill=_rgb(paleta["cheio"]), width=espessura)


def _desenhar_logo(imagem, y: int, logo_bytes) -> int:
    """Centraliza a logo do condomínio no topo. Devolve a base do bloco."""
    altura = 200
    if not logo_bytes:
        return y + altura
    try:
        with Image.open(io.BytesIO(logo_bytes)) as original:
            logo = original.convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError):
        return y + altura

    largura = LARGURA - 2 * MARGEM
    destino_l, destino_a = _enquadrar(logo.width, logo.height, largura, altura)
    if not destino_l or not destino_a:
        return y + altura

    redimensionada = logo.resize((destino_l, destino_a), Image.Resampling.LANCZOS)
    x = (LARGURA - destino_l) // 2
    y_logo = y + (altura - destino_a) // 2
    imagem.paste(redimensionada, (x, y_logo), redimensionada)
    return y + altura


def _desenhar_pilula_do_titulo(desenho, paleta, y: int) -> int:
    """A pílula "COMUNICADO AOS MORADORES": contorno âmbar, megafone e traço."""
    altura = 148
    caixa = (MARGEM, y, LARGURA - MARGEM, y + altura)
    desenho.rounded_rectangle(caixa, radius=altura // 2, outline=_rgb(paleta["cheio"]), width=6)

    icone = _fonte_icone(76)
    x_icone = MARGEM + 56
    desenho.text(
        (x_icone, y + altura // 2),
        glifo_do_icone("megafone"),
        font=icone,
        fill=_rgb(paleta["cheio"]),
        anchor="lm",
    )

    x_traco = x_icone + 70
    desenho.line(
        [x_traco, y + 36, x_traco, y + altura - 36], fill=_rgb(paleta["cheio"]), width=5
    )

    fonte = _fonte_texto(44, PESO_TITULO)
    x_texto = x_traco + 40
    desenho.text((x_texto, y + 46), "COMUNICADO", font=fonte, fill=_rgb(paleta["texto"]), anchor="lm")
    desenho.text(
        (x_texto, y + altura - 46), "AOS MORADORES", font=fonte, fill=_rgb(paleta["texto"]), anchor="lm"
    )
    return y + altura


def _desenhar_assunto(desenho, paleta, comunicacao, y: int) -> int:
    """O assunto: ícone, traço, título em branco e o selo abaixo."""
    altura_icone = 150
    x_icone = MARGEM
    desenho.text(
        (x_icone, y + altura_icone // 2),
        glifo_do_icone(getattr(comunicacao, "icone_assunto", "")),
        font=_fonte_icone(altura_icone),
        fill=_rgb(paleta["cheio"]),
        anchor="lm",
    )

    x_traco = MARGEM + altura_icone + 46
    desenho.line([x_traco, y + 6, x_traco, y + altura_icone - 6], fill=_rgb(paleta["cheio"]), width=6)

    x_texto = x_traco + 46
    largura_texto = LARGURA - MARGEM - x_texto

    fonte_titulo = _fonte_texto(62, PESO_TITULO)
    titulo = (comunicacao.titulo or "").upper()
    base = _desenhar_texto(desenho, titulo, fonte_titulo, x_texto, y, largura_texto, _rgb(paleta["texto"]))

    selo = (getattr(comunicacao, "selo", "") or "").strip()
    if selo:
        base += 26
        base = _desenhar_selo(desenho, paleta, selo, getattr(comunicacao, "tom_do_selo", ""), x_texto, base)
    return max(base, y + altura_icone)


def _desenhar_selo(desenho, paleta, selo: str, tom: str, x: int, y: int) -> int:
    """Uma pílula preenchida com o selo, na cor do tom escolhido."""
    if tom == TomDoSelo.RESOLVIDO:
        fundo, cor = _rgb(paleta["verde"]), (255, 255, 255)
        prefixo = glifo_do_icone("check") + "  "
    elif tom == TomDoSelo.URGENTE:
        fundo, cor = _rgb(paleta["vermelho"]), (255, 255, 255)
        prefixo = ""
    else:
        fundo, cor = _rgb(paleta["cheio"]), _rgb(paleta["tinta"])
        prefixo = ""

    texto = prefixo + selo.upper()
    fonte = _fonte_texto(38, PESO_TEXTO)
    altura = 76
    largura = int(desenho.textlength(texto, font=fonte)) + 64
    desenho.rounded_rectangle(
        [x, y, x + largura, y + altura], radius=altura // 2, fill=fundo
    )
    desenho.text(
        (x + 32, y + altura // 2), texto, font=fonte, fill=cor, anchor="lm"
    )
    return y + altura


def _desenhar_blocos(imagem, desenho, paleta, comunicacao, y: int, foto_bytes) -> int:
    """A mensagem principal e, quando existem, apoio, lista e nota.

    Os blocos vazios não são desenhados: o que sobra de espaço é da mensagem, e
    a fonte dela encolhe até o mínimo antes de a página se apertar.
    """
    # A altura real de cada bloco é medida antes de desenhar. Assim a mensagem
    # recebe exatamente o que sobra, e nenhum bloco empurra o fechamento para
    # cima do texto de baixo: cada um reserva o seu tamanho de verdade.
    altura_apoio = _altura_do_apoio(desenho, comunicacao)
    altura_lista = _altura_da_lista(comunicacao)
    altura_nota = _altura_da_nota(desenho, comunicacao)
    altura_fechamento = _altura_do_fechamento(desenho, comunicacao)

    reservado = ESPACO_ENTRE_BLOCOS  # respiro depois da mensagem
    if altura_apoio:
        reservado += altura_apoio + ESPACO_ENTRE_BLOCOS
    if altura_lista:
        reservado += altura_lista + ESPACO_ENTRE_BLOCOS
    if altura_nota:
        reservado += altura_nota
    reservado += ESPACO_ENTRE_BLOCOS  # respiro antes do fechamento

    base_do_fechamento = FIM_DO_CONTEUDO - altura_fechamento
    disponivel = base_do_fechamento - y - reservado
    altura_mensagem = max(190, disponivel)

    y = _desenhar_mensagem(imagem, desenho, paleta, comunicacao, y, altura_mensagem, foto_bytes) + ESPACO_ENTRE_BLOCOS

    if altura_apoio:
        y = _desenhar_apoio(desenho, paleta, comunicacao, y) + ESPACO_ENTRE_BLOCOS
    if altura_lista:
        y = _desenhar_lista(desenho, paleta, comunicacao, y) + ESPACO_ENTRE_BLOCOS
    if altura_nota:
        y = _desenhar_nota(desenho, paleta, comunicacao, y)
    return y


# -- Medidas --------------------------------------------------------------------


def _altura_do_apoio(desenho, comunicacao) -> int:
    """A altura que o bloco de apoio ocupa, sem desenhar nada."""
    texto = (getattr(comunicacao, "bloco_apoio", "") or "").strip()
    if not texto:
        return 0
    largura = LARGURA - 2 * MARGEM
    fonte, linhas = _melhor_fonte(
        desenho, texto, largura - 300, 200, PESO_TEXTO, ideal=46, minimo=TAMANHO_MINIMO
    )
    return max(160, (fonte.size + 14) * len(linhas) + 76)


def _altura_da_lista(comunicacao) -> int:
    """A altura da lista: a pílula do título, quando há, e as colunas."""
    if not _itens_da_lista(comunicacao):
        return 0
    altura = 250
    if (getattr(comunicacao, "lista_titulo", "") or "").strip():
        altura += 74 + 34
    return altura


def _altura_da_nota(desenho, comunicacao) -> int:
    """A altura da nota, sem desenhar nada."""
    texto = (getattr(comunicacao, "nota", "") or "").strip()
    if not texto:
        return 0
    fonte, linhas = _melhor_fonte(
        desenho, texto, LARGURA - 2 * MARGEM, 160, PESO_TEXTO, ideal=42, minimo=TAMANHO_MINIMO
    )
    return 20 + len(linhas) * (fonte.size + 12)


def _altura_do_fechamento(desenho, comunicacao) -> int:
    """A altura do fechamento: a pílula ou as linhas da frase."""
    texto = (getattr(comunicacao, "fechamento", "") or "").strip()
    if not texto:
        return 0
    if getattr(comunicacao, "estilo_fechamento", "") == EstiloDeFechamento.FRASE:
        fonte, linhas = _melhor_fonte(
            desenho, texto, LARGURA - 2 * MARGEM, 160, PESO_TITULO, ideal=52, minimo=TAMANHO_MINIMO
        )
        return len(linhas) * (fonte.size + 12)
    return 88


def _desenhar_mensagem(imagem, desenho, paleta, comunicacao, y: int, altura_max: int, foto_bytes) -> int:
    """A mensagem principal na caixa creme, com ícone ou foto à esquerda."""
    texto = (comunicacao.mensagem or "").strip()
    x = MARGEM
    largura = LARGURA - 2 * MARGEM

    tem_foto = bool(foto_bytes)
    recuo_esquerdo = 250 if tem_foto else 210

    # A fonte encolhe de 52 até o mínimo, até o texto caber na caixa.
    fonte, linhas = _melhor_fonte(
        desenho,
        texto,
        largura - recuo_esquerdo - 48,
        altura_max - 96,
        PESO_TEXTO,
        ideal=52,
        minimo=TAMANHO_MINIMO,
    )
    altura_linha = fonte.size + 16
    altura_conteudo = max(altura_linha * len(linhas) + 96, altura_max)
    if tem_foto:
        altura_conteudo = max(altura_conteudo, 380)

    caixa = (x, y, x + largura, y + altura_conteudo)
    if paleta["caixa"] == paleta["fundo"]:
        desenho.rounded_rectangle(
            caixa, radius=44, fill=_rgb(paleta["caixa"]), outline=_rgb(paleta["contorno"]), width=3
        )
    else:
        desenho.rounded_rectangle(caixa, radius=44, fill=_rgb(paleta["caixa"]))

    centro = y + altura_conteudo // 2
    if tem_foto:
        caixa_foto = (x + 28, y + 28, x + 236, y + altura_conteudo - 28)
        _colar_foto(imagem, foto_bytes, caixa_foto)
        x_texto = x + recuo_esquerdo
    else:
        desenho.text(
            (x + 40, centro),
            glifo_do_icone(getattr(comunicacao, "icone_mensagem", "")),
            font=_fonte_icone(130),
            fill=_rgb(paleta["cheio"]),
            anchor="lm",
        )
        x_texto = x + recuo_esquerdo

    desenho.line(
        [x + recuo_esquerdo - 36, y + 40, x + recuo_esquerdo - 36, y + altura_conteudo - 40],
        fill=_rgb(paleta["tinta"]),
        width=4,
    )

    for indice, linha in enumerate(linhas):
        desenho.text(
            (x_texto, y + 48 + indice * altura_linha),
            linha,
            font=fonte,
            fill=_rgb(paleta["tinta"]),
        )
    return y + altura_conteudo


def _desenhar_apoio(desenho, paleta, comunicacao, y: int) -> int:
    """O bloco de apoio: contorno âmbar, ícone, traço e texto branco."""
    texto = (comunicacao.bloco_apoio or "").strip()
    x = MARGEM
    largura = LARGURA - 2 * MARGEM
    fonte, linhas = _melhor_fonte(
        desenho, texto, largura - 300, 200, PESO_TEXTO, ideal=46, minimo=TAMANHO_MINIMO
    )
    altura = _altura_do_apoio(desenho, comunicacao)
    caixa = (x, y, x + largura, y + altura)
    desenho.rounded_rectangle(caixa, radius=36, outline=_rgb(paleta["cheio"]), width=5)

    desenho.text(
        (x + 40, y + altura // 2),
        glifo_do_icone(getattr(comunicacao, "icone_apoio", "")),
        font=_fonte_icone(110),
        fill=_rgb(paleta["cheio"]),
        anchor="lm",
    )
    x_traco = x + 40 + 120 + 30
    desenho.line([x_traco, y + 34, x_traco, y + altura - 34], fill=_rgb(paleta["cheio"]), width=4)

    altura_linha = fonte.size + 14
    topo = y + (altura - altura_linha * len(linhas)) // 2
    for indice, linha in enumerate(linhas):
        desenho.text(
            (x_traco + 40, topo + indice * altura_linha),
            linha,
            font=fonte,
            fill=_rgb(paleta["texto"]),
        )
    return y + altura


def _desenhar_lista(desenho, paleta, comunicacao, y: int) -> int:
    """A lista em 2 ou 3 colunas, com o título curto numa pílula âmbar."""
    itens = _itens_da_lista(comunicacao)
    if not itens:
        return y

    titulo = (getattr(comunicacao, "lista_titulo", "") or "").strip()
    if titulo:
        fonte = _fonte_texto(38, PESO_TEXTO)
        largura = int(desenho.textlength(titulo.upper(), font=fonte)) + 64
        altura = 74
        desenho.rounded_rectangle(
            [MARGEM, y, MARGEM + largura, y + altura], radius=altura // 2, fill=_rgb(paleta["cheio"])
        )
        desenho.text(
            (MARGEM + 32, y + altura // 2),
            titulo.upper(),
            font=fonte,
            fill=_rgb(paleta["tinta"]),
            anchor="lm",
        )
        y += altura + 34

    colunas = len(itens)
    largura = LARGURA - 2 * MARGEM
    largura_coluna = largura // colunas
    x = MARGEM
    for indice, item in enumerate(itens):
        desenho.text(
            (x + largura_coluna // 2, y),
            glifo_do_icone(item.get("icone", "")),
            font=_fonte_icone(80),
            fill=_rgb(paleta["cheio"]),
            anchor="ma",
        )
        fonte, linhas = _melhor_fonte(
            desenho, item.get("texto", ""), largura_coluna - 40, 200, PESO_TEXTO, ideal=38, minimo=28
        )
        base = y + 110
        for i, linha in enumerate(linhas):
            desenho.text(
                (x + largura_coluna // 2, base + i * (fonte.size + 10)),
                linha,
                font=fonte,
                fill=_rgb(paleta["texto"]),
                anchor="ma",
            )
        if indice < colunas - 1:
            x_divisor = x + largura_coluna
            desenho.line(
                [x_divisor, y - 10, x_divisor, y + 250], fill=_rgb(paleta["cheio"]), width=3
            )
        x += largura_coluna
    return y + 250


def _desenhar_nota(desenho, paleta, comunicacao, y: int) -> int:
    """A nota: 1 ou 2 linhas brancas, centralizadas."""
    texto = (comunicacao.nota or "").strip()
    fonte, linhas = _melhor_fonte(
        desenho, texto, LARGURA - 2 * MARGEM, 160, PESO_TEXTO, ideal=42, minimo=TAMANHO_MINIMO
    )
    base = y + 20
    for i, linha in enumerate(linhas):
        desenho.text(
            (LARGURA // 2, base + i * (fonte.size + 12)),
            linha,
            font=fonte,
            fill=_rgb(paleta["texto"]),
            anchor="ma",
        )
    return base + len(linhas) * (fonte.size + 12)


def _desenhar_fechamento(desenho, paleta, comunicacao) -> None:
    """A frase que fecha o comunicado, logo acima do rodapé.

    O fechamento é ancorado por baixo em ``FIM_DO_CONTEUDO``: pode ter uma ou
    duas linhas, e é a altura dele que diz onde o último bloco pode terminar.
    """
    altura = _altura_do_fechamento(desenho, comunicacao)
    if not altura:
        return
    base = FIM_DO_CONTEUDO - altura

    texto = (getattr(comunicacao, "fechamento", "") or "").strip()
    if getattr(comunicacao, "estilo_fechamento", "") == EstiloDeFechamento.FRASE:
        fonte, linhas = _melhor_fonte(
            desenho, texto, LARGURA - 2 * MARGEM, 160, PESO_TITULO, ideal=52, minimo=TAMANHO_MINIMO
        )
        for i, linha in enumerate(linhas):
            desenho.text(
                (LARGURA // 2, base + i * (fonte.size + 12)),
                linha,
                font=fonte,
                fill=_rgb(paleta["texto"]),
                anchor="ma",
            )
        return

    fonte = _fonte_texto(42, PESO_TEXTO)
    largura = int(desenho.textlength(texto, font=fonte)) + 96
    x = (LARGURA - largura) // 2
    desenho.rounded_rectangle(
        [x, base, x + largura, base + altura], radius=altura // 2, fill=_rgb(paleta["cheio"])
    )
    desenho.text(
        (x + largura // 2, base + altura // 2),
        texto,
        font=fonte,
        fill=_rgb(paleta["tinta"]),
        anchor="mm",
    )


def _desenhar_rodape(desenho, paleta, comunicacao) -> None:
    """O pé fixo: um fio âmbar, a administração e a data.

    O nome do condomínio fica à esquerda e a data, à direita. Como o nome pode
    ser longo, ele encolhe — e, no limite, é abreviado — para nunca invadir a
    data. Sobreposição de texto não é opção: o que não couber perde letra, não
    vira borrão.
    """
    base = BASE_DO_RODAPE
    desenho.line([MARGEM, LINHA_DO_RODAPE, LARGURA - MARGEM, LINHA_DO_RODAPE], fill=_rgb(paleta["cheio"]), width=5)

    nome = getattr(comunicacao.condominio, "nome", "") or ""
    texto = f"Administração | {nome}"
    data = _texto_da_data(comunicacao)

    fonte_data = _fonte_texto(36, PESO_TEXTO)
    largura_data = int(desenho.textlength(data, font=fonte_data)) if data else 0
    disponivel = LARGURA - 2 * MARGEM - largura_data - (48 if data else 0)

    tamanho = 36
    fonte = _fonte_texto(tamanho, PESO_TEXTO)
    while tamanho > 26 and desenho.textlength(texto, font=fonte) > disponivel:
        tamanho -= 2
        fonte = _fonte_texto(tamanho, PESO_TEXTO)
    if desenho.textlength(texto, font=fonte) > disponivel:
        while texto and desenho.textlength(texto + "…", font=fonte) > disponivel:
            texto = texto[:-1]
        texto = texto.rstrip() + "…"

    desenho.text(
        (MARGEM, base), texto, font=fonte, fill=_rgb(paleta["texto"]), anchor="lm"
    )
    if data:
        desenho.text(
            (LARGURA - MARGEM, base),
            data,
            font=fonte_data,
            fill=_rgb(paleta["texto"]),
            anchor="rm",
        )


# -- Texto ----------------------------------------------------------------------


def _desenhar_texto(desenho, texto, fonte, x, y, largura, cor) -> int:
    """Escreve o texto quebrado em linhas. Devolve a base da última linha."""
    linhas = _quebrar(desenho, texto, fonte, largura)
    altura = fonte.size + 12
    for indice, linha in enumerate(linhas):
        desenho.text((x, y + indice * altura), linha, font=fonte, fill=cor)
    return y + len(linhas) * altura


def _quebrar(desenho, texto, fonte, largura_max) -> list[str]:
    """Divide o texto em linhas que cabem na largura, sem cortar palavras."""
    linhas: list[str] = []
    for paragrafo in (texto or "").splitlines() or [""]:
        palavras = paragrafo.split()
        if not palavras:
            continue
        atual = palavras[0]
        for palavra in palavras[1:]:
            tentativa = f"{atual} {palavra}"
            if desenho.textlength(tentativa, font=fonte) <= largura_max:
                atual = tentativa
            else:
                linhas.append(atual)
                atual = palavra
        linhas.append(atual)
    return linhas or [""]


def _melhor_fonte(desenho, texto, largura, altura_max, peso, *, ideal, minimo):
    """A maior fonte em que o texto cabe na caixa, sem descer do mínimo.

    Devolve a fonte e as linhas já quebradas. Quando nem no mínimo o texto cabe,
    devolve o mínimo mesmo assim — o formulário já recusou antes de chegar aqui.
    """
    tamanho = ideal
    while tamanho > minimo:
        fonte = _fonte_texto(tamanho, peso)
        linhas = _quebrar(desenho, texto, fonte, largura)
        if len(linhas) * (fonte.size + 16) <= altura_max:
            return fonte, linhas
        tamanho -= 2
    fonte = _fonte_texto(minimo, peso)
    return fonte, _quebrar(desenho, texto, fonte, largura)


def _texto_da_data(comunicacao) -> str:
    """A data do rodapé: publicada e, quando houver, válida até."""
    criado = getattr(comunicacao, "criado_em", None)
    dia = timezone.localtime(criado).date() if criado else date.today()
    texto = f"Publicado em {dia:%d/%m/%Y}"

    valido = getattr(comunicacao, "valido_ate", None)
    if valido is None:
        fim = getattr(comunicacao, "evento_fim", None)
        if fim is not None:
            valido = timezone.localtime(fim).date()
    if valido is not None:
        texto += f" · Válido até {valido:%d/%m/%Y}"
    return texto


def _itens_da_lista(comunicacao) -> list[dict]:
    """Os itens válidos da lista, no máximo três, com o ícone do catálogo."""
    itens = list(getattr(comunicacao, "itens_lista", None) or [])[:MAXIMO_DE_ITENS_NA_LISTA]
    limpos: list[dict] = []
    for item in itens:
        if not isinstance(item, dict):
            continue
        texto = str(item.get("texto", "")).strip()
        if not texto:
            continue
        limpos.append({"icone": icone_do_catalogo(item.get("icone")), "texto": texto})
    return limpos


# -- Fontes e imagem ------------------------------------------------------------


def _fonte_texto(tamanho: int, peso: int = PESO_TEXTO):
    """A Montserrat no peso pedido; sem o arquivo, cai na fonte padrão."""
    try:
        fonte = ImageFont.truetype(str(FONTE_DO_TEXTO), tamanho)
    except (OSError, ValueError):
        return _fonte_padrao(tamanho)
    try:
        fonte.set_variation_by_axes([peso])
    except (OSError, ValueError, AttributeError):
        pass
    return fonte


def _fonte_icone(tamanho: int):
    """A fonte de ícones do Boxicons; sem o arquivo, cai na fonte padrão."""
    try:
        return ImageFont.truetype(str(FONTE_DOS_ICONES), tamanho)
    except (OSError, ValueError):
        return _fonte_padrao(tamanho)


def _fonte_padrao(tamanho: int):
    """A fonte escalável do próprio Pillow, como rede de segurança."""
    try:
        return ImageFont.load_default(size=tamanho)
    except (TypeError, OSError, ImportError, ValueError):
        return ImageFont.load_default()


def _colar_foto(imagem, foto_bytes, caixa) -> bool:
    """Cola a foto recortada em retângulo arredondado dentro da caixa."""
    if not foto_bytes:
        return False
    try:
        with Image.open(io.BytesIO(foto_bytes)) as original:
            foto = original.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError):
        return False

    largura = caixa[2] - caixa[0]
    altura = caixa[3] - caixa[1]
    destino_l, destino_a = _enquadrar_cheio(foto.width, foto.height, largura, altura)
    recortada = foto.resize((destino_l, destino_a), Image.Resampling.LANCZOS)

    # Centraliza o recorte no tamanho da caixa.
    if destino_l > largura:
        sobra = (destino_l - largura) // 2
        recortada = recortada.crop((sobra, 0, sobra + largura, destino_a))
    if destino_a > altura:
        sobra = (destino_a - altura) // 2
        recortada = recortada.crop((0, sobra, largura, sobra + altura))

    # Máscara de cantos arredondados.
    mascara = Image.new("L", (largura, altura), 0)
    ImageDraw.Draw(mascara).rounded_rectangle([0, 0, largura - 1, altura - 1], radius=40, fill=255)

    imagem.paste(recortada, (caixa[0], caixa[1]), mascara)
    return True


def _enquadrar(largura: int, altura: int, caixa_largura: int, caixa_altura: int):
    """A maior imagem da mesma proporção que cabe na caixa (``contain``)."""
    if largura <= 0 or altura <= 0 or caixa_largura <= 0 or caixa_altura <= 0:
        return 0, 0
    escala = min(caixa_largura / largura, caixa_altura / altura)
    return max(1, int(round(largura * escala))), max(1, int(round(altura * escala)))


def _enquadrar_cheio(largura: int, altura: int, caixa_largura: int, caixa_altura: int):
    """A menor imagem que cobre a caixa (``cover``), para o recorte da foto."""
    if largura <= 0 or altura <= 0 or caixa_largura <= 0 or caixa_altura <= 0:
        return max(1, caixa_largura), max(1, caixa_altura)
    escala = max(caixa_largura / largura, caixa_altura / altura)
    return max(1, int(round(largura * escala))), max(1, int(round(altura * escala)))


def _rgb(hexadecimal: str) -> tuple[int, int, int]:
    """Converte ``#RRGGBB`` na tripla que o Pillow usa."""
    valor = (hexadecimal or "").lstrip("#")
    return tuple(int(valor[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
