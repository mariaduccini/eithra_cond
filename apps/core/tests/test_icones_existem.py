"""Guarda contra ícone que não existe na fonte.

O Boxicons vendorizado é um recorte: nem todo desenho da biblioteca está lá.
Quando um template, uma view ou um script pede uma classe que a fonte não tem,
o botão fica vazio — foi o que aconteceu com o megafone do menu, que pedia
``bx-megaphone`` e não desenhava nada. Aqui o teste lê o próprio
``boxicons.min.css``, extrai as classes que existem e varre o projeto à procura
de qualquer classe ``bx…`` que não esteja lá.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

_CAMINHO_DO_CSS = (
    Path(settings.BASE_DIR)
    / "static"
    / "vendor"
    / "boxicons"
    / "css"
    / "boxicons.min.css"
)

# Classes que a biblioteca usa como modificador do nome, não como desenho.
_MODIFICADORES_FIXOS = {
    "bx-xs",
    "bx-sm",
    "bx-md",
    "bx-lg",
    "bx-spin",
    "bx-tada",
    "bx-burst",
    "bx-flashing",
}
_PREFIXOS_IGNORADOS = (
    "bx-flip-",
    "bx-fade-",
    "bx-border",
    "bx-pull-",
    "bx-rotate-",
)

_REGRAS_DO_CSS = re.compile(r"\.(bx[ls]?-[a-z0-9-]+):before")
_QUALQUER_CLASSE = re.compile(r"\bbx[ls]?-[a-z0-9]+(?:-[a-z0-9]+)*")


def _classes_que_existem() -> set:
    return set(_REGRAS_DO_CSS.findall(_CAMINHO_DO_CSS.read_text(encoding="utf-8")))


def _e_modificador(classe: str) -> bool:
    return classe in _MODIFICADORES_FIXOS or classe.startswith(_PREFIXOS_IGNORADOS)


def _arquivos_para_varrer():
    """Templates, código dos apps (sem testes nem migrações) e scripts."""
    raiz = Path(settings.BASE_DIR)
    for caminho in sorted((raiz / "templates").rglob("*.html")):
        yield caminho
    for caminho in sorted((raiz / "apps").rglob("*.py")):
        pastas = set(caminho.parts)
        if "tests" in pastas or "migrations" in pastas:
            continue
        if caminho.name.startswith("test_"):
            continue
        yield caminho
    for caminho in sorted((raiz / "static" / "js").glob("*.js")):
        yield caminho


class IconesDoProjetoExistemTests(SimpleTestCase):
    """Toda classe de ícone usada precisa existir no Boxicons vendorizado."""

    def test_nenhum_icone_aponta_para_classe_inexistente(self):
        existem = _classes_que_existem()
        faltando: dict = {}
        for caminho in _arquivos_para_varrer():
            texto = caminho.read_text(encoding="utf-8")
            for classe in _QUALQUER_CLASSE.findall(texto):
                if classe in existem or _e_modificador(classe):
                    continue
                faltando.setdefault(classe, set()).add(
                    str(caminho.relative_to(settings.BASE_DIR))
                )
        if faltando:
            linhas = [
                "  {}  ->  {}".format(classe, ", ".join(sorted(onde)))
                for classe, onde in sorted(faltando.items())
            ]
            self.fail(
                "Ícones que não existem no boxicons vendorizado:\n"
                + "\n".join(linhas)
            )
