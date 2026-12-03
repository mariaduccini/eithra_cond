"""Compressão de PDF grande antes de guardar.

Um balancete escaneado passa fácil de 20 MB: a digitalização de muitas páginas
em imagem gera arquivo que ninguém consegue abrir no celular e que ocupa o
bucket sem necessidade. Antes de guardar, o que passa do limite é reescrito
pelo Ghostscript em qualidade de leitura — ``/ebook`` —, que reduz muito o
tamanho sem apagar o que a leitura precisa ver.

Nada aqui é obrigatório para o fluxo: se o Ghostscript não estiver instalado ou
falhar, o PDF original segue intacto. Comprimir é uma conveniência, e uma
conveniência não pode impedir o recebimento de um documento legítimo.
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

# Acima disto o PDF é comprimido. Abaixo, reescrever o arquivo só gastaria tempo
# e poderia até piorar a qualidade sem ganho real de tamanho.
LIMITE_DE_COMPRESSAO = 20 * 1024 * 1024

# Como o Ghostscript costuma se chamar no PATH, do mais provável ao menos.
NOMES_DO_GHOSTSCRIPT = ("gswin64c", "gswin32c", "gs")

# Teto de tempo para a compressão. Um documento grande leva alguns segundos; se
# passar disso, algo saiu errado e o original é a resposta segura.
TEMPO_LIMITE_SEGUNDOS = 180


def _executavel() -> str | None:
    """Encontra o Ghostscript, no PATH ou na instalação padrão do Windows."""
    for nome in NOMES_DO_GHOSTSCRIPT:
        caminho = shutil.which(nome)
        if caminho:
            return caminho

    base = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "gs"
    if base.is_dir():
        candidatos = sorted(base.glob("gs*/bin/gswin64c.exe"), reverse=True)
        if candidatos:
            return str(candidatos[0])
    return None


def ghostscript_disponivel() -> bool:
    """Diz se há com que comprimir. Não é erro não haver."""
    return _executavel() is not None


def comprimir_pdf(
    conteudo: bytes, *, limite: int = LIMITE_DE_COMPRESSAO
) -> bytes:
    """Devolve o PDF comprimido quando vale a pena; senão, o próprio original.

    A compressão só devolve resultado quando ele é de fato menor: se o
    Ghostscript não existe, falha ou produz um arquivo maior, o original volta
    sem alteração. Nunca lança — o recebimento do documento não depende disto.
    """
    if len(conteudo) <= limite:
        return conteudo

    executavel = _executavel()
    if not executavel:
        return conteudo

    with tempfile.TemporaryDirectory(prefix="eithra-pdf-") as pasta:
        origem = Path(pasta) / "origem.pdf"
        destino = Path(pasta) / "comprimido.pdf"
        origem.write_bytes(conteudo)

        comando = [
            executavel,
            "-sDEVICE=pdfwrite",
            "-dCompatibilityLevel=1.4",
            "-dPDFSETTINGS=/ebook",
            "-dNOPAUSE",
            "-dQUIET",
            "-dBATCH",
            f"-sOutputFile={destino}",
            str(origem),
        ]
        try:
            resultado = subprocess.run(
                comando,
                capture_output=True,
                timeout=TEMPO_LIMITE_SEGUNDOS,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return conteudo

        if resultado.returncode != 0 or not destino.is_file():
            return conteudo

        comprimido = destino.read_bytes()

    if not comprimido or len(comprimido) >= len(conteudo):
        return conteudo
    return comprimido


# Resolução das imagens quando o PDF precisa encolher a ponto de virar imagem.
# 150 dpi é o bastante para ler um balancete na tela sem abrir mão da leitura.
DPI_DE_LEITURA = 150


def reduzir_pdf(conteudo: bytes, *, alvo: int) -> bytes:
    """Tenta reduzir um PDF grande sem depender de programa externo.

    Duas tentativas, do mais barato ao mais agressivo:

    1. o ``pypdf`` remove objetos repetidos e comprime os fluxos, preservando a
       camada textual — o caso de um PDF de texto que ficou grande por folga;
    2. se ainda passar do alvo, o ``pypdfium2`` reescreve cada página como
       imagem a 150 dpi — o caso do balancete escaneado, que perde a camada que
       ninguém lê e encolhe muito.

    Devolve o menor resultado entre o original e o que cada passo conseguiu.
    Nunca devolve algo maior que a entrada e nunca lança: reduzir é uma
    tentativa a mais antes de recusar, não uma obrigação do fluxo.
    """
    menor = conteudo
    if alvo and len(menor) <= alvo:
        return menor

    reduzido = _reduzir_objetos(conteudo)
    if reduzido is not None and len(reduzido) < len(menor):
        menor = reduzido
    if alvo and len(menor) <= alvo:
        return menor

    reescrito = _reescrever_como_imagem(menor)
    if reescrito is not None and len(reescrito) < len(menor):
        menor = reescrito
    return menor


def _reduzir_objetos(conteudo: bytes) -> bytes | None:
    """Remove duplicatas e comprime os fluxos com o pypdf."""
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        return None
    try:
        leitor = PdfReader(io.BytesIO(conteudo))
        escritor = PdfWriter(clone_from=leitor)
        for pagina in escritor.pages:
            try:
                pagina.compress_content_streams()
            except Exception:
                # Uma página sem fluxo de conteúdo não impede as outras.
                continue
        try:
            escritor.compress_identical_objects(
                remove_identicals=True, remove_orphans=True
            )
        except Exception:
            # Sem o dicionário /Info, o pypdf tropeça aqui. É só um ganho extra:
            # a compressão dos fluxos, que é o ganho real, já aconteceu.
            pass
        saida = io.BytesIO()
        escritor.write(saida)
    except Exception:
        return None
    return saida.getvalue() or None


def _reescrever_como_imagem(conteudo: bytes) -> bytes | None:
    """Reescreve as páginas como imagem a 150 dpi, com o pypdfium2."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return None

    documento = None
    try:
        documento = pdfium.PdfDocument(conteudo)
        escala = DPI_DE_LEITURA / 72
        imagens = [
            pagina.render(scale=escala).to_pil().convert("RGB") for pagina in documento
        ]
        if not imagens:
            return None
        saida = io.BytesIO()
        imagens[0].save(
            saida,
            "PDF",
            save_all=True,
            append_images=imagens[1:],
            resolution=float(DPI_DE_LEITURA),
        )
    except Exception:
        return None
    finally:
        if documento is not None:
            try:
                documento.close()
            except Exception:
                pass
    return saida.getvalue() or None
