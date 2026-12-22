"""Carga única da limpeza a partir do arquivo ``limpeza_rve.json``.

O arquivo traz o combinado da limpeza do prédio — as tarefas de referência, as
atividades de cada dia e os itens de cada folha —, e esta carga o transforma em
atividades programadas do condomínio. Ela reaproveita o que já existe
(``criar_checklist``, ``criar_item_do_checklist``, ``criar_rotina``), sem motor
próprio: o que a limpeza cria é uma rotina como qualquer outra.

Duas regras dão o tom. A carga **não cria locais**: cada item aponta para um
local do cadastro pelo nome exato, e, se faltar algum, nada é gravado — a carga
para e lista os nomes que faltam. E ela é idempotente: uma atividade cujo título
já existe no condomínio é pulada, para que rodar de novo não duplique nada.

O arquivo é v2: as tarefas formam um catálogo (``tarefas``) que a documentação
usa, e cada atividade (``atividades``) tem os itens que viram o checklist. Cada
atividade se repete a cada duas semanas, no dia da semana indicado, a partir da
``primeira_data`` — é o que separa a semana A da semana B.
"""
import json
from datetime import datetime

from apps.cadastros.models import LocalOperacional
from apps.comunidade.models import Pessoa

from .constants import CategoriaRotina, Periodicidade, TipoRotina
from .models import RotinaRecorrente
from .services import criar_checklist, criar_item_do_checklist, criar_rotina

VERSAO_ESPERADA = 2


class ErroDeCarga(Exception):
    """Impede a carga quando o arquivo ou o cadastro não permitem seguir."""


def ler_arquivo(caminho) -> dict:
    """Lê e confere o arquivo JSON, devolvendo o dicionário já validado."""
    with open(caminho, encoding="utf-8") as arquivo:
        dados = json.load(arquivo)
    conferir_arquivo(dados)
    return dados


def conferir_arquivo(dados) -> None:
    """Recusa um arquivo que não seja o combinado da carga."""
    if not isinstance(dados, dict):
        raise ErroDeCarga("O arquivo precisa ser um objeto JSON.")
    if dados.get("versao") != VERSAO_ESPERADA:
        raise ErroDeCarga(
            f"Versão do arquivo não suportada: {dados.get('versao')!r}. "
            f"Esta carga espera a versão {VERSAO_ESPERADA}."
        )
    for chave in ("tarefas", "atividades"):
        if not isinstance(dados.get(chave), list) or not dados[chave]:
            raise ErroDeCarga(f"O arquivo precisa trazer a lista '{chave}'.")


def _hora(texto):
    """Converte ``"07:10"`` em um horário; vazio vira nada."""
    texto = (texto or "").strip()
    if not texto:
        return None
    return datetime.strptime(texto, "%H:%M").time()


def _data(texto):
    """Converte ``"2026-12-28"`` em uma data."""
    return datetime.strptime((texto or "").strip(), "%Y-%m-%d").date()


def _juntar(*partes) -> str:
    """Junta os textos não vazios, um por linha."""
    return "\n".join(parte.strip() for parte in partes if parte and parte.strip())


def _olhe_do_item(item: dict) -> str:
    """O texto de apoio da tarefa: o detalhe do item e o que ele manda olhar."""
    return _juntar(item.get("detalhe"), item.get("olhe_tambem"))


def _locais_do_condominio(condominio) -> dict:
    """Os locais do condomínio indexados pelo nome em minúsculas."""
    return {
        local.nome.lower(): local
        for local in LocalOperacional.objects.filter(condominio=condominio)
    }


def _nomes_de_locais_exigidos(dados: dict):
    """Todos os nomes de local citados pelos itens, sem repetir."""
    nomes = []
    for atividade in dados["atividades"]:
        for item in atividade.get("itens", []):
            nomes.append((item.get("local") or "").strip())
    vistos = []
    for nome in nomes:
        if nome and nome.lower() not in [v.lower() for v in vistos]:
            vistos.append(nome)
    return vistos


def executar_carga(*, dados: dict, condominio, usuario, gravar: bool) -> dict:
    """Monta as atividades da limpeza no condomínio.

    Sem ``gravar``, apenas relata o que seria feito. Com ``gravar``, cria os
    executantes que faltarem, um checklist por atividade e a rotina de cada uma
    — com a primeira ocorrência já preparada pelo próprio serviço. Se algum
    local citado pelos itens não existir no cadastro, nada é gravado: a carga
    levanta ``ErroDeCarga`` listando os nomes que faltam.
    """
    relatorio = {
        "condominio": condominio.nome,
        "gravar": bool(gravar),
        "atividades": [],
        "executantes_novos": [],
        "locais_faltando": [],
        "ja_existiam": [],
        "total_itens": 0,
    }

    locais = _locais_do_condominio(condominio)
    faltando = [
        nome
        for nome in _nomes_de_locais_exigidos(dados)
        if nome.lower() not in locais
    ]
    relatorio["locais_faltando"] = faltando
    if faltando:
        raise ErroDeCarga(
            "Faltam locais no cadastro do condomínio: "
            + ", ".join(faltando)
            + ". Cadastre-os e rode a carga de novo; nada foi gravado."
        )

    tarefas = {tarefa["codigo"]: tarefa for tarefa in dados["tarefas"]}

    pessoas = {
        pessoa.nome.lower(): pessoa
        for pessoa in Pessoa.objects.filter(condominio=condominio)
    }
    executantes = {}
    for nome in dados.get("executantes", []):
        pessoa = pessoas.get(nome.lower())
        if pessoa is None:
            relatorio["executantes_novos"].append(nome)
            if gravar:
                pessoa = Pessoa.objects.create(
                    condominio=condominio, nome=nome, criado_por=usuario
                )
                pessoas[nome.lower()] = pessoa
        executantes[nome.lower()] = pessoa

    for atividade in dados["atividades"]:
        titulo = atividade["titulo"]
        if RotinaRecorrente.objects.filter(
            condominio=condominio, titulo=titulo
        ).exists():
            relatorio["ja_existiam"].append(titulo)
            continue
        relatorio["total_itens"] += len(atividade.get("itens", []))
        resumo = {
            "titulo": titulo,
            "itens": len(atividade.get("itens", [])),
            "executante": atividade.get("executante", ""),
            "criada": bool(gravar),
        }
        if gravar:
            _criar_atividade(
                atividade,
                condominio=condominio,
                usuario=usuario,
                executantes=executantes,
                locais=locais,
                tarefas=tarefas,
            )
        relatorio["atividades"].append(resumo)

    return relatorio


def _criar_atividade(
    atividade: dict, *, condominio, usuario, executantes, locais, tarefas
) -> RotinaRecorrente:
    """Cria o checklist e a rotina de uma atividade do arquivo."""
    checklist = criar_checklist(
        condominio=condominio,
        criado_por=usuario,
        nome=atividade["titulo"],
        descricao="Checklist criado pela carga limpeza_rve.json.",
    )

    for ordem, item in enumerate(atividade.get("itens", []), start=1):
        criar_item_do_checklist(
            checklist=checklist,
            descricao=item["titulo"],
            ordem=ordem,
            obrigatorio=True,
            local=locais[(item.get("local") or "").strip().lower()],
            horario_sugerido=_hora(item.get("horario")),
            minutos=item.get("minutos"),
            olhe_tambem=_olhe_do_item(item),
        )

    posto = (atividade.get("posto") or "").strip()
    return criar_rotina(
        condominio=condominio,
        criado_por=usuario,
        titulo=atividade["titulo"],
        descricao=f"Posto: {posto}" if posto else "",
        tipo=TipoRotina.LIMPEZA,
        categoria=CategoriaRotina.LIMPEZA,
        periodicidade_tipo=Periodicidade.SEMANAL,
        intervalo=2,
        dia_semana=atividade["dia_semana"],
        data_inicio=_data(atividade["primeira_data"]),
        executante=executantes.get((atividade.get("executante") or "").lower()),
        checklist_modelo=checklist,
    )
