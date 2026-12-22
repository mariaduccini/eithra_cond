"""Carga única da limpeza a partir do arquivo ``limpeza_rve.json``.

O arquivo traz o combinado da limpeza do prédio — as tarefas de referência, as
atividades de cada dia e os itens de cada folha —, e esta carga o transforma em
atividades programadas do condomínio. Ela reaproveita o que já existe
(``criar_checklist``, ``criar_item_do_checklist``, ``criar_rotina``), sem motor
próprio: o que a limpeza cria é uma rotina como qualquer outra.

Três regras dão o tom. A carga **não cria locais**: cada item aponta para os
locais do cadastro pelo nome, e, se faltar algum, nada é gravado — a carga para
e lista os nomes que faltam. Os nomes são comparados sem acento e sem
diferença de maiúsculas. E ela é idempotente: uma atividade cujo título já
existe no condomínio é pulada, para que rodar de novo não duplique nada.

O arquivo é v3: as tarefas formam um catálogo (``tarefas``) que a documentação
usa, e cada atividade (``atividades``) tem os itens que viram o checklist. Cada
item aponta uma **lista** de ``locais`` (nomes do cadastro) e uma **lista** de
``equipamentos``. O campo ``local`` do item é só texto de apoio — "16º ao 9º" —
e vai para o detalhe da tarefa, sem busca no cadastro. Cada atividade se repete
a cada duas semanas, no dia da semana indicado, a partir da ``primeira_data`` —
é o que separa a semana A da semana B. A versão 2, que usava um único ``local``
por item, é recusada com uma mensagem que explica a troca.
"""
import json
import unicodedata
from datetime import datetime

from apps.cadastros.models import Equipamento, LocalOperacional
from apps.comunidade.models import Pessoa

from .constants import CategoriaRotina, Periodicidade, TipoRotina
from .models import RotinaRecorrente
from .services import criar_checklist, criar_item_do_checklist, criar_rotina

VERSAO_ESPERADA = 3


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
    versao = dados.get("versao")
    if versao == 2:
        raise ErroDeCarga(
            "Este arquivo é a versão 2, que usava um único 'local' por item. "
            "Esta carga agora espera a versão 3, com 'locais' e 'equipamentos' "
            "em listas. Use o limpeza_rve.json versão 3."
        )
    if versao != VERSAO_ESPERADA:
        raise ErroDeCarga(
            f"Versão do arquivo não suportada: {versao!r}. "
            f"Esta carga espera a versão {VERSAO_ESPERADA}."
        )
    for chave in ("tarefas", "atividades"):
        if not isinstance(dados.get(chave), list) or not dados[chave]:
            raise ErroDeCarga(f"O arquivo precisa trazer a lista '{chave}'.")


def _chave(texto: str) -> str:
    """Compara nomes sem acento e sem diferença de maiúsculas."""
    normalizado = unicodedata.normalize("NFKD", (texto or "").strip())
    return "".join(
        letra for letra in normalizado if not unicodedata.combining(letra)
    ).casefold()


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
    """O detalhe da tarefa, mais o local de apoio do arquivo e o que olhar.

    O campo ``local`` do arquivo é só referência de leitura ("16º ao 9º"): não
    aponta para o cadastro, apenas acompanha o detalhe do item.
    """
    apoio = (item.get("local") or "").strip()
    linha_de_apoio = f"Local (referência): {apoio}" if apoio else ""
    return _juntar(item.get("detalhe"), linha_de_apoio, item.get("olhe_tambem"))


def _locais_do_condominio(condominio) -> dict:
    """Os locais do condomínio indexados pelo nome comparável."""
    return {
        _chave(local.nome): local
        for local in LocalOperacional.objects.filter(condominio=condominio)
    }


def _equipamentos_do_condominio(condominio) -> dict:
    """Os equipamentos do condomínio indexados pelo nome comparável."""
    return {
        _chave(equipamento.nome): equipamento
        for equipamento in Equipamento.objects.filter(condominio=condominio)
    }


def _elevadores_do_condominio(condominio) -> list:
    """Os equipamentos do tipo elevador, na ordem do cadastro (por nome)."""
    elevadores = []
    for equipamento in Equipamento.objects.filter(condominio=condominio).select_related(
        "tipo_equipamento"
    ):
        tipo = _chave(equipamento.tipo_texto)
        if equipamento.tipo_equipamento_id:
            tipo = f"{tipo} {_chave(equipamento.tipo_equipamento.nome)}"
        if "elevador" in tipo:
            elevadores.append(equipamento)
    return elevadores


def _nomes_unidos(*listas):
    """Os nomes citados, sem repetir, na ordem em que aparecem."""
    vistos = []
    chaves = set()
    for nomes in listas:
        for nome in nomes or []:
            nome = (nome or "").strip()
            chave = _chave(nome)
            if nome and chave not in chaves:
                chaves.add(chave)
                vistos.append(nome)
    return vistos


def _locais_exigidos(dados: dict):
    """Todos os nomes de local citados pelos itens, sem repetir."""
    return _nomes_unidos(
        *(item.get("locais") for atividade in dados["atividades"] for item in atividade.get("itens", []))
    )


def _equipamentos_exigidos(dados: dict):
    """Todos os nomes de equipamento citados pelos itens, sem repetir."""
    return _nomes_unidos(
        *(
            item.get("equipamentos")
            for atividade in dados["atividades"]
            for item in atividade.get("itens", [])
        )
    )


def executar_carga(*, dados: dict, condominio, usuario, gravar: bool) -> dict:
    """Monta as atividades da limpeza no condomínio.

    Sem ``gravar``, apenas relata o que seria feito. Com ``gravar``, cria os
    executantes que faltarem, um checklist por atividade e a rotina de cada uma
    — com a primeira ocorrência já preparada pelo próprio serviço.

    Nada é gravado se faltar local do cadastro: a carga levanta ``ErroDeCarga``
    listando os nomes que faltam. O mesmo vale para equipamento: o que não for
    achado pelo nome é buscado entre os elevadores, na ordem do cadastro; se
    ainda faltar, a carga lista os nomes e não grava nada.
    """
    relatorio = {
        "condominio": condominio.nome,
        "gravar": bool(gravar),
        "atividades": [],
        "executantes_novos": [],
        "locais_faltando": [],
        "equipamentos_faltando": [],
        "equipamentos_por_tipo": [],
        "ja_existiam": [],
        "total_itens": 0,
    }

    locais = _locais_do_condominio(condominio)
    faltando = [
        nome for nome in _locais_exigidos(dados) if _chave(nome) not in locais
    ]
    relatorio["locais_faltando"] = faltando
    if faltando:
        raise ErroDeCarga(
            "Faltam locais no cadastro do condomínio: "
            + ", ".join(faltando)
            + ". Cadastre-os e rode a carga de novo; nada foi gravado."
        )

    equipamentos, faltando_equipamentos, por_tipo = _resolver_equipamentos(
        dados, condominio
    )
    relatorio["equipamentos_faltando"] = faltando_equipamentos
    relatorio["equipamentos_por_tipo"] = por_tipo
    if faltando_equipamentos:
        raise ErroDeCarga(
            "Faltam equipamentos no cadastro do condomínio: "
            + ", ".join(faltando_equipamentos)
            + ". Não há elevadores suficientes para os itens citados. "
            "Cadastre-os e rode a carga de novo; nada foi gravado."
        )

    pessoas = {
        _chave(pessoa.nome): pessoa
        for pessoa in Pessoa.objects.filter(condominio=condominio)
    }
    executantes = {}
    for nome in dados.get("executantes", []):
        pessoa = pessoas.get(_chave(nome))
        if pessoa is None:
            relatorio["executantes_novos"].append(nome)
            if gravar:
                pessoa = Pessoa.objects.create(
                    condominio=condominio, nome=nome, criado_por=usuario
                )
                pessoas[_chave(nome)] = pessoa
        executantes[_chave(nome)] = pessoa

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
                equipamentos=equipamentos,
            )
        relatorio["atividades"].append(resumo)

    return relatorio


def _resolver_equipamentos(dados: dict, condominio):
    """Casa os equipamentos citados com o cadastro, completando pelos elevadores.

    O que não for achado pelo nome é procurado entre os elevadores, na ordem do
    cadastro. Devolve o índice por nome comparável, os nomes que faltaram e a
    lista dos nomes resolvidos por tipo (para o relatório).
    """
    cadastrados = _equipamentos_do_condominio(condominio)
    exigidos = _equipamentos_exigidos(dados)
    elevadores = _elevadores_do_condominio(condominio)

    indexados = {}
    faltando = []
    por_tipo = []
    pendentes = [nome for nome in exigidos if _chave(nome) not in cadastrados]
    for posicao, nome in enumerate(pendentes):
        if posicao < len(elevadores):
            indexados[_chave(nome)] = elevadores[posicao]
            por_tipo.append(f"{nome} → {elevadores[posicao].nome} (elevador)")
        else:
            faltando.append(nome)

    return {"cadastrados": cadastrados, "indexados": indexados}, faltando, por_tipo


def _equipamentos_do_item(item: dict, equipamentos: dict) -> list:
    """Os equipamentos de um item já resolvidos no cadastro."""
    cadastrados = equipamentos["cadastrados"]
    indexados = equipamentos["indexados"]
    resolvidos = []
    for nome in item.get("equipamentos") or []:
        chave = _chave(nome)
        achado = cadastrados.get(chave) or indexados.get(chave)
        if achado is not None:
            resolvidos.append(achado)
    return resolvidos


def _criar_atividade(
    atividade: dict, *, condominio, usuario, executantes, locais, equipamentos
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
            locais=[locais[_chave(nome)] for nome in item.get("locais") or []],
            equipamentos=_equipamentos_do_item(item, equipamentos),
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
        executante=executantes.get(_chave(atividade.get("executante") or "")),
        checklist_modelo=checklist,
    )
