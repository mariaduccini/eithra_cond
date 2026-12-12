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
    imagem.save(destino, format="PNG")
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


# -- O desenho (COM5) -----------------------------------------------------------
#
# Fiel aos modelos aprovados pela síndica: faixas curvas só nos cantos, logo
# grande no topo, pílula de uma linha, ícone ilustrado do assunto, selo com a
# cor do estado, caixa creme do tamanho do texto e rodapé centralizado. Nenhum
# ornamento passa por cima de texto: o desenho reserva os cantos.

RAIO_DO_CANTO = 215  # o raio externo das faixas curvas dos cantos
ALTURA_DA_LOGO = 250
CONTEUDO_X0 = MARGEM
CONTEUDO_X1 = LARGURA - MARGEM

# Ícones que o Boxicons não tem (ou tem mal) e que o prédio desenha à mão.
GLIFOS_MELHORES = {
    "academia": "",  # bx-run: a pessoa correndo, como na esteira
    "piscina": "",  # bx-swim
    "vento": "",  # bx-wind
}
GLIFO_CHECK = ""  # bx-check


def desenhar_pagina(comunicacao, *, logo_bytes=None, foto_bytes=None, claro: bool = False):
    """Desenha a página inteira e devolve a imagem do Pillow, sem salvar nada."""
    paleta = cores_do_predio(condominio=comunicacao.condominio, claro=claro)
    imagem = Image.new("RGB", (LARGURA, ALTURA), _rgb(paleta["fundo"]))
    desenho = ImageDraw.Draw(imagem)

    _desenhar_cantos(imagem, paleta)

    y = 64
    y = _desenhar_logo(imagem, y, logo_bytes) + 34
    y = _desenhar_pilula_do_titulo(desenho, paleta, y) + 56
    y = _desenhar_assunto(imagem, desenho, paleta, comunicacao, y) + 56

    _desenhar_blocos(imagem, desenho, paleta, comunicacao, y, foto_bytes)
    _desenhar_fechamento(desenho, paleta, comunicacao)
    _desenhar_rodape(desenho, paleta, comunicacao)
    return imagem


# -- Peças do desenho -----------------------------------------------------------


def _desenhar_cantos(imagem, paleta) -> None:
    """As duas faixas curvas, presas aos cantos e longe do texto.

    Desenhadas em escala 4× e reduzidas, para a curva sair lisa.
    """
    escala = 4
    lado = RAIO_DO_CANTO + 40
    camada = Image.new("RGBA", (lado * escala, lado * escala), (0, 0, 0, 0))
    d = ImageDraw.Draw(camada)
    r = RAIO_DO_CANTO * escala
    d.ellipse((-r, -r, r, r), outline=_rgb(paleta["cheio"]) + (255,), width=34 * escala)
    r2 = (RAIO_DO_CANTO - 58) * escala
    d.ellipse((-r2, -r2, r2, r2), outline=_rgb(paleta["claro"]) + (255,), width=13 * escala)
    canto = camada.resize((lado, lado), Image.Resampling.LANCZOS)

    imagem.paste(canto, (0, 0), canto)
    oposto = canto.rotate(180)
    imagem.paste(oposto, (LARGURA - lado, ALTURA - lado), oposto)


def _desenhar_logo(imagem, y: int, logo_bytes) -> int:
    """Centraliza a logo do condomínio no topo, grande. Devolve a base do bloco."""
    altura = ALTURA_DA_LOGO
    if not logo_bytes:
        return y + altura
    try:
        with Image.open(io.BytesIO(logo_bytes)) as original:
            logo = original.convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError):
        return y + altura

    # Corta a margem transparente, para a logo ocupar a altura de verdade.
    caixa_util = logo.getbbox()
    if caixa_util:
        logo = logo.crop(caixa_util)

    largura_max = LARGURA - 2 * (RAIO_DO_CANTO + 40)
    destino_l, destino_a = _enquadrar(logo.width, logo.height, largura_max, altura)
    if not destino_l or not destino_a:
        return y + altura

    redimensionada = logo.resize((destino_l, destino_a), Image.Resampling.LANCZOS)
    x = (LARGURA - destino_l) // 2
    y_logo = y + (altura - destino_a) // 2
    imagem.paste(redimensionada, (x, y_logo), redimensionada)
    return y + altura


def _desenhar_pilula_do_titulo(desenho, paleta, y: int) -> int:
    """A pílula "COMUNICADO AOS MORADORES" numa linha, centralizada."""
    fonte = _fonte_texto(40, PESO_TITULO)
    texto = "COMUNICADO AOS MORADORES"
    largura_texto = int(desenho.textlength(texto, font=fonte))
    altura = 100
    largura = 64 + 62 + 28 + 4 + 28 + largura_texto + 56
    x = (LARGURA - largura) // 2
    desenho.rounded_rectangle(
        (x, y, x + largura, y + altura), radius=altura // 2, outline=_rgb(paleta["cheio"]), width=5
    )
    x_icone = x + 52
    desenho.text(
        (x_icone, y + altura // 2),
        glifo_do_icone("megafone"),
        font=_fonte_icone(58),
        fill=_rgb(paleta["cheio"]),
        anchor="lm",
    )
    x_traco = x_icone + 62 + 24
    desenho.line([x_traco, y + 26, x_traco, y + altura - 26], fill=_rgb(paleta["cheio"]), width=4)
    desenho.text(
        (x_traco + 28, y + altura // 2), texto, font=fonte, fill=_rgb(paleta["texto"]), anchor="lm"
    )
    return y + altura


def _desenhar_assunto(imagem, desenho, paleta, comunicacao, y: int) -> int:
    """O assunto: ícone ilustrado, traço, título grande e o selo abaixo."""
    lado_icone = 200
    x_traco = MARGEM + lado_icone + 40
    x_texto = x_traco + 44
    largura_texto = LARGURA - MARGEM - x_texto

    titulo = (comunicacao.titulo or "").upper()
    fonte, linhas = _melhor_fonte(
        desenho, titulo, largura_texto, 3 * (92 + 16), PESO_TITULO, ideal=92, minimo=56
    )
    altura_linha = fonte.size + 10
    altura_titulo = altura_linha * len(linhas)

    selo = (getattr(comunicacao, "selo", "") or "").strip()
    altura_selo = 84 + 24 if selo else 0
    altura_bloco = max(lado_icone, altura_titulo + altura_selo)

    # O ícone fica centrado na altura do bloco, como nos modelos.
    _desenhar_icone(
        imagem,
        desenho,
        getattr(comunicacao, "icone_assunto", ""),
        (MARGEM, y + (altura_bloco - lado_icone) // 2, lado_icone, lado_icone),
        paleta["cheio"],
    )
    desenho.line([x_traco, y + 8, x_traco, y + altura_bloco - 8], fill=_rgb(paleta["cheio"]), width=6)

    topo = y + (altura_bloco - altura_titulo - altura_selo) // 2
    for i, linha in enumerate(linhas):
        desenho.text((x_texto, topo + i * altura_linha), linha, font=fonte, fill=_rgb(paleta["texto"]))
    if selo:
        _desenhar_selo(
            desenho, paleta, selo, getattr(comunicacao, "tom_do_selo", ""), x_texto, topo + altura_titulo + 24,
            largura_max=largura_texto,
        )
    return y + altura_bloco


def _cor_do_tom(paleta, tom: str) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """O fundo e a cor do texto de quem fala o estado (selo e ícone da caixa)."""
    if tom == TomDoSelo.RESOLVIDO:
        return _rgb(paleta["verde"]), (255, 255, 255)
    if tom == TomDoSelo.URGENTE:
        return _rgb(paleta["vermelho"]), (255, 255, 255)
    return _rgb(paleta["cheio"]), _rgb(paleta["tinta"])


def _desenhar_selo(desenho, paleta, selo: str, tom: str, x: int, y: int, *, largura_max: int = 760) -> int:
    """A pílula do estado, na cor do tom: verde, âmbar ou vermelho."""
    fundo, cor = _cor_do_tom(paleta, tom)
    texto = selo.upper()
    tamanho = 40
    fonte = _fonte_texto(tamanho, PESO_TITULO)
    prefixo = 56 if tom == TomDoSelo.RESOLVIDO else 0
    while tamanho > 28 and desenho.textlength(texto, font=fonte) + 72 + prefixo > largura_max:
        tamanho -= 2
        fonte = _fonte_texto(tamanho, PESO_TITULO)
    altura = 84
    largura = int(desenho.textlength(texto, font=fonte)) + 72 + prefixo
    desenho.rounded_rectangle([x, y, x + largura, y + altura], radius=altura // 2, fill=fundo)
    x_texto = x + 36
    if prefixo:
        desenho.text((x_texto, y + altura // 2), GLIFO_CHECK, font=_fonte_icone(52), fill=cor, anchor="lm")
        x_texto += prefixo
    desenho.text((x_texto, y + altura // 2), texto, font=fonte, fill=cor, anchor="lm")
    return y + altura


# -- Ícones ---------------------------------------------------------------------


def _desenhar_icone(imagem, desenho, nome: str, caixa, cor: str) -> None:
    """Desenha o ícone do catálogo na caixa (x, y, lado, lado).

    Alguns ícones são ilustrados à mão (elevador com pessoas, balde e vassoura),
    porque a fonte não tem nada parecido com os modelos. O resto sai da fonte.
    """
    nome = icone_do_catalogo(nome)
    x, y, lado, _ = caixa
    desenho_proprio = ICONES_DESENHADOS.get(nome)
    if desenho_proprio:
        escala = 4
        camada = Image.new("RGBA", (1000, 1000), (0, 0, 0, 0))
        desenho_proprio(ImageDraw.Draw(camada), _rgb(cor) + (255,))
        camada = camada.resize((lado, lado), Image.Resampling.LANCZOS)
        imagem.paste(camada, (x, y), camada)
        return
    glifo = GLIFOS_MELHORES.get(nome) or glifo_do_icone(nome)
    desenho.text(
        (x + lado // 2, y + lado // 2), glifo, font=_fonte_icone(int(lado * 0.92)), fill=_rgb(cor), anchor="mm"
    )


def _icone_elevador(d, cor) -> None:
    """Cabine com duas pessoas e as setas de subir e descer (1000 × 1000)."""
    d.polygon([(400, 120), (455, 30), (510, 120)], fill=cor)
    d.polygon([(560, 30), (670, 30), (615, 120)], fill=cor)
    d.rounded_rectangle((150, 170, 850, 975), radius=70, outline=cor, width=56)
    d.ellipse((290, 330, 430, 470), fill=cor)
    d.ellipse((570, 330, 710, 470), fill=cor)
    d.rounded_rectangle((265, 500, 455, 880), radius=90, fill=cor)
    d.rounded_rectangle((545, 500, 735, 880), radius=90, fill=cor)


def _icone_balde(d, cor) -> None:
    """Balde com alça e vassoura em pé, para limpeza (1000 × 1000)."""
    d.arc((210, 300, 650, 760), start=200, end=340, fill=cor, width=40)
    d.rounded_rectangle((150, 500, 710, 580), radius=36, fill=cor)
    d.polygon([(190, 580), (670, 580), (610, 960), (250, 960)], fill=cor)
    d.ellipse((330, 380, 420, 470), outline=cor, width=22)
    d.ellipse((440, 330, 510, 400), outline=cor, width=20)
    d.rounded_rectangle((810, 40, 860, 640), radius=25, fill=cor)
    d.polygon([(730, 620), (940, 620), (985, 965), (690, 965)], fill=cor)


ICONES_DESENHADOS = {
    "elevador": _icone_elevador,
    "balde": _icone_balde,
    "limpeza": _icone_balde,
}


# -- Blocos ---------------------------------------------------------------------


def _desenhar_blocos(imagem, desenho, paleta, comunicacao, y: int, foto_bytes) -> int:
    """A mensagem e, quando existem, apoio, lista e nota.

    Cada bloco tem a altura do próprio conteúdo — caixa meio vazia não existe.
    O espaço que sobra é repartido entre os blocos (até um respiro máximo) e o
    resto fica em volta do grupo, que assim fica centrado entre o assunto e o
    fechamento.
    """
    altura_fechamento = _altura_do_fechamento(desenho, comunicacao)
    limite = FIM_DO_CONTEUDO - altura_fechamento - ESPACO_ENTRE_BLOCOS
    disponivel = limite - y

    outros = []
    for nome, medir in (
        ("apoio", lambda: _altura_do_apoio(desenho, comunicacao)),
        ("lista", lambda: _altura_da_lista(comunicacao)),
        ("nota", lambda: _altura_da_nota(desenho, comunicacao)),
    ):
        altura = medir()
        if altura:
            outros.append((nome, altura))

    # A mensagem fica com o que sobra depois dos outros blocos: se não couber,
    # a fonte dela encolhe — nunca invade o fechamento.
    teto_da_mensagem = disponivel - sum(a for _, a in outros) - len(outros) * 24
    alturas = [("mensagem", _altura_da_mensagem(desenho, comunicacao, foto_bytes, teto_da_mensagem))] + outros

    ocupado = sum(a for _, a in alturas)
    vaos = len(alturas) - 1
    sobra = max(0, disponivel - ocupado)
    respiro = ESPACO_ENTRE_BLOCOS
    if vaos:
        respiro = min(72, ESPACO_ENTRE_BLOCOS + max(0, sobra - 2 * ESPACO_ENTRE_BLOCOS) // (vaos + 2))
    total = ocupado + vaos * respiro
    if total > disponivel and vaos:
        respiro = max(24, (disponivel - ocupado) // vaos)
        total = ocupado + vaos * respiro
    y += max(0, (disponivel - total) // 2)

    for nome, altura in alturas:
        if nome == "mensagem":
            _desenhar_mensagem(imagem, desenho, paleta, comunicacao, y, altura, foto_bytes)
        elif nome == "apoio":
            _desenhar_apoio(desenho, paleta, comunicacao, y)
        elif nome == "lista":
            _desenhar_lista(imagem, desenho, paleta, comunicacao, y)
        else:
            _desenhar_nota(desenho, paleta, comunicacao, y)
        y += altura + respiro
    return y


def _fonte_da_mensagem(desenho, comunicacao, tem_foto: bool, altura_max: int):
    texto = (comunicacao.mensagem or "").strip()
    largura = LARGURA - 2 * MARGEM - _recuo_da_mensagem(tem_foto) - 56
    return _melhor_fonte(
        desenho, texto, largura, min(520, altura_max - 110), PESO_TEXTO, ideal=56, minimo=TAMANHO_MINIMO
    )


def _recuo_da_mensagem(tem_foto: bool) -> int:
    return 330 if tem_foto else 236


def _altura_da_mensagem(desenho, comunicacao, foto_bytes, disponivel: int) -> int:
    tem_foto = bool(foto_bytes)
    fonte, linhas = _fonte_da_mensagem(desenho, comunicacao, tem_foto, disponivel)
    altura = (fonte.size + 16) * len(linhas) + 110
    return min(max(altura, 340 if tem_foto else 200), max(200, disponivel))


def _desenhar_mensagem(imagem, desenho, paleta, comunicacao, y: int, altura: int, foto_bytes) -> int:
    """A mensagem na caixa creme: selo redondo do estado (ou foto) e texto grande."""
    tem_foto = bool(foto_bytes)
    x = MARGEM
    largura = LARGURA - 2 * MARGEM
    recuo = _recuo_da_mensagem(tem_foto)
    fonte, linhas = _fonte_da_mensagem(desenho, comunicacao, tem_foto, altura + 110)

    caixa = (x, y, x + largura, y + altura)
    if paleta["caixa"] == paleta["fundo"]:
        desenho.rounded_rectangle(caixa, radius=48, fill=_rgb(paleta["caixa"]), outline=_rgb(paleta["contorno"]), width=3)
    else:
        desenho.rounded_rectangle(caixa, radius=48, fill=_rgb(paleta["caixa"]))

    centro = y + altura // 2
    if tem_foto:
        _colar_foto(imagem, foto_bytes, (x + 30, y + 30, x + recuo - 40, y + altura - 30))
    else:
        _desenhar_selo_redondo(desenho, paleta, comunicacao, x + 44 + 70, centro, 70)
        desenho.line([x + recuo - 34, y + 44, x + recuo - 34, y + altura - 44], fill=_rgb(paleta["claro"]), width=4)

    altura_linha = fonte.size + 16
    topo = centro - (altura_linha * len(linhas)) // 2 + 4
    for i, linha in enumerate(linhas):
        desenho.text((x + recuo, topo + i * altura_linha), linha, font=fonte, fill=_rgb(paleta["tinta"]))
    return y + altura


def _desenhar_selo_redondo(desenho, paleta, comunicacao, cx: int, cy: int, raio: int) -> None:
    """O círculo do estado na caixa creme: verde ✓, âmbar !, vermelho !, ou o ícone escolhido."""
    tom = getattr(comunicacao, "tom_do_selo", "")
    fundo, _ = _cor_do_tom(paleta, tom)
    nome = icone_do_catalogo(getattr(comunicacao, "icone_mensagem", ""))
    desenho.ellipse((cx - raio, cy - raio, cx + raio, cy + raio), fill=fundo)
    branco = (255, 255, 255)
    if nome == "check" or tom == TomDoSelo.RESOLVIDO:
        desenho.text((cx, cy + 2), GLIFO_CHECK, font=_fonte_icone(int(raio * 1.5)), fill=branco, anchor="mm")
    elif nome in ("alerta", "aviso", "megafone"):
        desenho.text((cx, cy + 4), "!", font=_fonte_texto(int(raio * 1.35), 900), fill=branco, anchor="mm")
    elif nome == "info":
        desenho.text((cx, cy + 4), "i", font=_fonte_texto(int(raio * 1.35), 900), fill=branco, anchor="mm")
    else:
        glifo = GLIFOS_MELHORES.get(nome) or glifo_do_icone(nome)
        desenho.text((cx, cy), glifo, font=_fonte_icone(int(raio * 1.15)), fill=branco, anchor="mm")


def _altura_do_apoio(desenho, comunicacao) -> int:
    """A altura que o bloco de apoio ocupa, sem desenhar nada."""
    texto = (getattr(comunicacao, "bloco_apoio", "") or "").strip()
    if not texto:
        return 0
    fonte, linhas = _melhor_fonte(
        desenho, texto, LARGURA - 2 * MARGEM - 260, 220, PESO_TEXTO, ideal=46, minimo=TAMANHO_MINIMO
    )
    return max(170, (fonte.size + 14) * len(linhas) + 84)


def _desenhar_apoio(desenho, paleta, comunicacao, y: int) -> int:
    """O bloco de apoio: contorno âmbar, ícone (a ferramenta, por padrão) e texto."""
    texto = (comunicacao.bloco_apoio or "").strip()
    x = MARGEM
    largura = LARGURA - 2 * MARGEM
    fonte, linhas = _melhor_fonte(
        desenho, texto, largura - 260, 220, PESO_TEXTO, ideal=46, minimo=TAMANHO_MINIMO
    )
    altura = _altura_do_apoio(desenho, comunicacao)
    desenho.rounded_rectangle((x, y, x + largura, y + altura), radius=40, outline=_rgb(paleta["cheio"]), width=5)

    nome = getattr(comunicacao, "icone_apoio", "") or "ferramenta"
    glifo = GLIFOS_MELHORES.get(nome) or glifo_do_icone(nome)
    desenho.text((x + 46 + 60, y + altura // 2), glifo, font=_fonte_icone(116), fill=_rgb(paleta["cheio"]), anchor="mm")
    x_traco = x + 206
    desenho.line([x_traco, y + 36, x_traco, y + altura - 36], fill=_rgb(paleta["cheio"]), width=4)

    altura_linha = fonte.size + 14
    topo = y + (altura - altura_linha * len(linhas)) // 2
    for i, linha in enumerate(linhas):
        desenho.text((x_traco + 40, topo + i * altura_linha), linha, font=fonte, fill=_rgb(paleta["texto"]))
    return y + altura


def _altura_da_lista(comunicacao) -> int:
    """A altura da lista "O que muda?": a pílula do título e as colunas."""
    if not _itens_da_lista(comunicacao):
        return 0
    altura = 260
    if (getattr(comunicacao, "lista_titulo", "") or "").strip():
        altura += 84 + 30
    return altura


def _desenhar_lista(imagem, desenho, paleta, comunicacao, y: int) -> int:
    """A lista em 2 ou 3 colunas dentro de uma moldura, com o título numa pílula."""
    itens = _itens_da_lista(comunicacao)
    if not itens:
        return y

    titulo = (getattr(comunicacao, "lista_titulo", "") or "").strip()
    if titulo:
        fonte = _fonte_texto(40, PESO_TITULO)
        largura = int(desenho.textlength(titulo.upper(), font=fonte)) + 80
        altura = 84
        x = (LARGURA - largura) // 2
        desenho.rounded_rectangle([x, y, x + largura, y + altura], radius=altura // 2, fill=_rgb(paleta["cheio"]))
        desenho.text((LARGURA // 2, y + altura // 2), titulo.upper(), font=fonte, fill=_rgb(paleta["tinta"]), anchor="mm")
        y += altura + 30

    altura_moldura = 260
    desenho.rounded_rectangle(
        (MARGEM, y, LARGURA - MARGEM, y + altura_moldura), radius=40, outline=_rgb(paleta["cheio"]), width=4
    )
    colunas = len(itens)
    largura_coluna = (LARGURA - 2 * MARGEM) // colunas
    x = MARGEM
    for indice, item in enumerate(itens):
        _desenhar_icone(
            imagem, desenho, item.get("icone", ""),
            (x + largura_coluna // 2 - 46, y + 30, 92, 92), paleta["cheio"],
        )
        fonte, linhas = _melhor_fonte(
            desenho, item.get("texto", ""), largura_coluna - 48, 92, PESO_TEXTO, ideal=36, minimo=26
        )
        for i, linha in enumerate(linhas):
            desenho.text(
                (x + largura_coluna // 2, y + 146 + i * (fonte.size + 8)),
                linha, font=fonte, fill=_rgb(paleta["texto"]), anchor="ma",
            )
        if indice < colunas - 1:
            x_divisor = x + largura_coluna
            desenho.line([x_divisor, y + 40, x_divisor, y + altura_moldura - 40], fill=_rgb(paleta["cheio"]), width=3)
        x += largura_coluna
    return y + altura_moldura


def _altura_da_nota(desenho, comunicacao) -> int:
    """A altura da nota, sem desenhar nada."""
    texto = (getattr(comunicacao, "nota", "") or "").strip()
    if not texto:
        return 0
    fonte, linhas = _melhor_fonte(
        desenho, texto, LARGURA - 2 * MARGEM, 160, PESO_TEXTO, ideal=40, minimo=TAMANHO_MINIMO
    )
    return len(linhas) * (fonte.size + 12)


def _desenhar_nota(desenho, paleta, comunicacao, y: int) -> int:
    """A nota: 1 ou 2 linhas em âmbar claro, centralizadas."""
    texto = (comunicacao.nota or "").strip()
    fonte, linhas = _melhor_fonte(
        desenho, texto, LARGURA - 2 * MARGEM, 160, PESO_TEXTO, ideal=40, minimo=TAMANHO_MINIMO
    )
    for i, linha in enumerate(linhas):
        desenho.text(
            (LARGURA // 2, y + i * (fonte.size + 12)), linha, font=fonte, fill=_rgb(paleta["claro"]), anchor="ma"
        )
    return y + len(linhas) * (fonte.size + 12)


def _altura_do_fechamento(desenho, comunicacao) -> int:
    """A altura do fechamento: a pílula ou as linhas da frase."""
    texto = (getattr(comunicacao, "fechamento", "") or "").strip()
    if not texto:
        return 0
    if getattr(comunicacao, "estilo_fechamento", "") == EstiloDeFechamento.FRASE:
        fonte, linhas = _melhor_fonte(
            desenho, texto, LARGURA - 2 * (RAIO_DO_CANTO + 20), 150, PESO_TITULO, ideal=50, minimo=TAMANHO_MINIMO
        )
        return len(linhas) * (fonte.size + 12)
    return 92


def _desenhar_fechamento(desenho, paleta, comunicacao) -> None:
    """A frase de agradecimento, acima do rodapé: pílula amarela ou frase."""
    altura = _altura_do_fechamento(desenho, comunicacao)
    if not altura:
        return
    base = FIM_DO_CONTEUDO - altura
    texto = (getattr(comunicacao, "fechamento", "") or "").strip()

    if getattr(comunicacao, "estilo_fechamento", "") == EstiloDeFechamento.FRASE:
        fonte, linhas = _melhor_fonte(
            desenho, texto, LARGURA - 2 * (RAIO_DO_CANTO + 20), 150, PESO_TITULO, ideal=50, minimo=TAMANHO_MINIMO
        )
        for i, linha in enumerate(linhas):
            desenho.text(
                (LARGURA // 2, base + i * (fonte.size + 12)), linha, font=fonte, fill=_rgb(paleta["texto"]), anchor="ma"
            )
        return

    tamanho = 42
    fonte = _fonte_texto(tamanho, PESO_TITULO)
    while tamanho > 30 and desenho.textlength(texto, font=fonte) + 110 > LARGURA - 2 * MARGEM:
        tamanho -= 2
        fonte = _fonte_texto(tamanho, PESO_TITULO)
    largura = int(desenho.textlength(texto, font=fonte)) + 110
    x = (LARGURA - largura) // 2
    desenho.rounded_rectangle([x, base, x + largura, base + altura], radius=altura // 2, fill=_rgb(paleta["claro"]))
    desenho.text((LARGURA // 2, base + altura // 2), texto, font=fonte, fill=_rgb(paleta["tinta"]), anchor="mm")


def _desenhar_rodape(desenho, paleta, comunicacao) -> None:
    """O pé: fio âmbar curto, "Administração | <prédio>" e a data, tudo ao centro.

    O texto fica entre as faixas dos cantos; nome longo encolhe e, no limite,
    é abreviado. Nada cruza a faixa curva.
    """
    meio = LARGURA // 2
    largura_livre = LARGURA - 2 * (RAIO_DO_CANTO + 10)
    desenho.line(
        [meio - largura_livre // 2, LINHA_DO_RODAPE, meio + largura_livre // 2, LINHA_DO_RODAPE],
        fill=_rgb(paleta["cheio"]),
        width=5,
    )

    nome = getattr(comunicacao.condominio, "nome", "") or ""
    texto = f"Administração | {nome}" if nome else "Administração"
    tamanho = 38
    fonte = _fonte_texto(tamanho, PESO_TITULO)
    while tamanho > 26 and desenho.textlength(texto, font=fonte) > largura_livre:
        tamanho -= 2
        fonte = _fonte_texto(tamanho, PESO_TITULO)
    if desenho.textlength(texto, font=fonte) > largura_livre:
        while texto and desenho.textlength(texto + "…", font=fonte) > largura_livre:
            texto = texto[:-1]
        texto = texto.rstrip() + "…"
    desenho.text((meio, BASE_DO_RODAPE - 14), texto, font=fonte, fill=_rgb(paleta["texto"]), anchor="mm")

    data = _texto_da_data(comunicacao)
    if data:
        desenho.text(
            (meio, BASE_DO_RODAPE + 36), data, font=_fonte_texto(28, PESO_TEXTO), fill=_rgb(paleta["claro"]), anchor="mm"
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
