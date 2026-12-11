"""Os comunicados prontos e o preenchimento das lacunas.

O texto do modelo é escrito uma vez, com as lacunas entre chaves — ``{data}``,
``{hora_inicio}``, ``{local}``. Preencher é trocar cada uma pelo valor que a
gestão informou e recusar o que ficou em branco: um ``{`` que sobra não comunica
nada. A sugestão lê o que a origem já descreve (elevador, piscina, portão) e
aponta o modelo do condomínio que combina, quando existe.
"""
import re

from datetime import datetime

from .models import ModeloDeComunicado

# A lacuna: um nome entre chaves, só com letras, números e sublinhado.
LACUNA = re.compile(r"\{(\w+)\}")

# A pista que leva ao modelo, na ordem em que se decide: a mais específica
# primeiro — "elevador social" antes de "elevador".
PISTAS_PARA_SUGESTAO = (
    ("Elevador social parado", ("elevador", "social")),
    ("Elevador de serviço parado", ("elevador",)),
    ("Piscina interditada para manutenção", ("piscina",)),
    ("Portão de veículos em manutenção", ("port",)),
    ("Falta de água programada", ("agua",)),
    ("Falta de água programada", ("caixa",)),
    ("Dedetização das áreas comuns", ("praga",)),
    ("Dedetização das áreas comuns", ("dedetiz",)),
)


def preencher(modelo, valores: dict) -> dict:
    """Os campos do comunicado com cada lacuna trocada pelo valor informado.

    Recusa, com o rótulo da lacuna, o que ficou em branco: preencher pela metade
    produziria um card com ``{`` na arte. Datas saem em ``dd/mm`` e horas em
    ``HH:MM`` — é como o morador lê.
    """
    rotulos = {
        lacuna.get("chave"): lacuna.get("rotulo") or lacuna.get("chave")
        for lacuna in (modelo.lacunas or [])
    }

    campos = {
        "titulo": _trocar(modelo.titulo, valores, rotulos),
        "selo": _trocar(modelo.selo, valores, rotulos),
        "tom_do_selo": modelo.tom_do_selo,
        "mensagem": _trocar(modelo.mensagem, valores, rotulos),
        "bloco_apoio": _trocar(modelo.bloco_apoio, valores, rotulos),
        "itens_lista": [
            {
                "icone": item.get("icone", ""),
                "texto": _trocar(item.get("texto", ""), valores, rotulos),
            }
            for item in (modelo.itens_lista or [])
            if isinstance(item, dict)
        ],
        "nota": _trocar(modelo.nota, valores, rotulos),
        "fechamento": _trocar(modelo.fechamento, valores, rotulos),
        "icone_assunto": modelo.icone_assunto,
    }
    _sem_chaves(campos)
    return campos


def sugerir_para_origem(condominio, origem):
    """O modelo pronto que combina com o que a origem descreve, ou nada.

    A pista é o que a demanda ou a manutenção dizem — título, descrição,
    equipamento e local. É conveniência: quem escreve confirma ou escolhe outro
    na grade.
    """
    if condominio is None or origem is None:
        return None

    texto = _texto_da_origem(origem)
    if not texto:
        return None

    for nome, pistas in PISTAS_PARA_SUGESTAO:
        if all(pista in texto for pista in pistas):
            modelo = ModeloDeComunicado.objects.filter(
                condominio=condominio, nome=nome, ativo=True
            ).first()
            if modelo is not None:
                return modelo
    return None


def _trocar(texto, valores: dict, rotulos: dict) -> str:
    """Cada lacuna do texto pelo valor informado, ou a recusa pelo rótulo."""

    def troca(match):
        chave = match.group(1)
        valor = _formatar(chave, valores.get(chave))
        if not valor:
            raise ValueError(f"Preencha: {rotulos.get(chave) or chave}")
        return valor

    return LACUNA.sub(troca, texto or "")


def _formatar(chave: str, valor) -> str:
    """O valor da lacuna como ele aparece no texto: data em dd/mm, hora HH:MM."""
    texto = str(valor or "").strip()
    if not texto:
        return ""
    if chave.startswith("data"):
        return _data_curta(texto)
    if chave.startswith("hora"):
        return _hora_curta(texto)
    return texto


def _data_curta(valor: str) -> str:
    """A data no formato do card: dia e mês, sem o ano."""
    for formato in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(valor, formato).strftime("%d/%m")
        except ValueError:
            continue
    return valor


def _hora_curta(valor: str) -> str:
    """A hora no formato do card: HH:MM, sem os segundos."""
    return valor[:5]


def _sem_chaves(campos: dict) -> None:
    """Garante que nenhuma chave sobrou — um ``{`` na arte não comunica nada."""
    for valor in campos.values():
        textos = [_item["texto"] for _item in valor] if isinstance(valor, list) else [valor]
        for texto in textos:
            if isinstance(texto, str) and ("{" in texto or "}" in texto):
                raise ValueError("Preencha todas as lacunas do modelo.")


def _texto_da_origem(origem) -> str:
    """O que a origem descreve, em minúsculas, para casar com as pistas."""
    referencia = origem
    if isinstance(origem, dict):
        referencia = origem.get("origem_manutencao") or origem.get("origem_demanda")
    if referencia is None:
        return ""

    local = getattr(referencia, "local", None)
    equipamento = getattr(referencia, "equipamento", None)
    partes = [
        getattr(referencia, "titulo", "") or "",
        getattr(referencia, "descricao", "") or "",
    ]
    if equipamento is not None:
        partes.append(getattr(equipamento, "nome", "") or "")
    if local is not None:
        partes.append(getattr(local, "nome", "") or "")
    return " ".join(parte for parte in partes if parte).lower()
