"""A sugestão da IA local para o que ficou em aberto — e o rascunho do mês.

Roda de madrugada, depois do inspetor, e **só propõe**. Usa o mesmo Ollama
local do Inspetor (configuração ``EITHRA_INSPETOR_*``) para duas coisas:

* sugerir uma categoria às linhas que as regras não alcançaram — as que
  continuam em "A classificar" ou "Outros";
* escrever um resumo curto do mês a partir dos totais **já calculados**.

Três compromissos, os mesmos do inspetor:

* **a IA nunca decide.** A categoria sugerida é gravada como sugestão e vale só
  com o toque da gestão; nada de valor, nem de total, é tocado.
* **nada de pessoa.** O que sai para o serviço é só descrição, valor e grupo —
  nunca uma linha de Pessoal com nome de gente, nem unidade ou apartamento.
* **falha não quebra nada.** Sem o modelo configurado, o comando sai sem erro.

O resumo é recusado inteiro se trouxer um número que não esteja nos totais: um
número inventado não vai para a tela da síndica.
"""
from __future__ import annotations

import json
import re

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.balancos import classificacao, correcoes
from apps.balancos.categorias import CategoriaEithra
from apps.balancos.constants import StatusBalanco
from apps.balancos.models import BalancoMensal
from apps.core.automacoes import registrar_execucao

SISTEMA_CLASSIFICAR = (
    "Você classifica despesas de condomínio em uma lista fechada de categorias. "
    "Use SOMENTE os códigos que o pedido lista e responda apenas com um JSON no "
    'formato {"sugestoes": [{"id": "...", "categoria": "codigo", '
    '"motivo": "..."}]}. Não invente categorias nem identificadores.'
)

SISTEMA_RESUMO = (
    "Você escreve, em linguagem simples, um rascunho de resumo mensal do "
    "condomínio para a síndica. Use SOMENTE os números que o pedido traz. "
    "Escreva no máximo cinco frases e responda apenas com um JSON no formato "
    '{"resumo": "..."}.'
)

# Linha de pessoa ou de unidade nunca vai para a IA: nem nome de gente, nem
# apartamento, bloco ou torre.
_PESSOA_OU_UNIDADE = re.compile(
    r"\b(apartamento|apto|apt|unidade|bloco|torre|casa)\b", re.IGNORECASE
)
# Um número em qualquer formato: "12272.00", "R$ 12.272,00", "0,65%".
_NUMERO = re.compile(r"\d[\d.,]*\d|\d")


def _numero_canonico(bruto: str) -> str:
    """Reduz um número a dígitos, para comparar "12.272,00" com "12272.00"."""
    digitos = re.sub(r"[.,]", "", bruto).lstrip("0")
    return digitos or "0"


def linhas_para_ia(leitura: dict) -> list[dict]:
    """As linhas em aberto que podem ser enviadas à IA local.

    Só o que continuou em "A classificar" ou "Outros" depois das regras, e só o
    essencial: identificador, descrição, valor e grupo. Linha de Pessoal ou que
    cite apartamento/bloco/torre fica de fora — a IA não precisa disso para
    sugerir uma categoria, e o que não é enviado não vaza.
    """
    linhas = []
    for item in correcoes.despesas_efetivas(leitura):
        if item["categoria_eithra"] not in classificacao.CATEGORIAS_EM_ABERTO:
            continue
        if _pessoa_ou_unidade(item["categoria_eithra"], item["descricao"]):
            continue
        linhas.append(
            {
                "id": item["id"],
                "descricao": item["descricao"],
                "valor": item["valor"],
                "grupo": item["grupo"] or "",
            }
        )
    return linhas


def _pessoa_ou_unidade(categoria, descricao: str) -> bool:
    """Diz se a linha fala de pessoa ou de unidade — e não deve ser enviada."""
    if categoria == CategoriaEithra.PESSOAL:
        return True
    return bool(_PESSOA_OU_UNIDADE.search(descricao or ""))


def sugestoes_da_resposta(resposta, ids_permitidos) -> dict:
    """As sugestões válidas da resposta da IA, por identificador.

    Categoria fora do catálogo é descartada; identificador que não estava no
    pedido também. O que sobra é ``{id: {"categoria", "motivo"}}``.
    """
    if not isinstance(resposta, dict):
        return {}
    brutas = resposta.get("sugestoes")
    if brutas is None and resposta.get("categoria"):
        brutas = [resposta]
    if not isinstance(brutas, list):
        return {}

    validas = set(classificacao.categorias_sugeriveis())
    permitidos = set(ids_permitidos)
    sugestoes = {}
    for bruta in brutas:
        if not isinstance(bruta, dict):
            continue
        identificador = str(bruta.get("id", "") or "").strip()
        categoria = str(bruta.get("categoria", "") or "").strip()
        if identificador not in permitidos or categoria not in validas:
            continue
        sugestoes[identificador] = {
            "categoria": categoria,
            "motivo": str(bruta.get("motivo", "") or "").strip(),
        }
    return sugestoes


def totais_do_mes(leitura: dict) -> list[dict]:
    """Os totais já calculados do mês, por categoria, em texto.

    É dos totais que o resumo nasce — e é contra eles que ele é conferido. Nada
    aqui é recalculado: são os mesmos números que a tela mostra.
    """
    totais = []
    for item in leitura.get("categorias") or []:
        total = item.get("total")
        if not total:
            continue
        totais.append({"categoria": item.get("categoria") or "", "valor": total})
    return totais


def rascunho_aceito(resumo: str, totais) -> bool:
    """Diz se o resumo pode ser mostrado: todo número nele está nos totais.

    Um número que não aparece nos totais é invenção — e invenção não vai para a
    tela. Vale mais não mostrar resumo nenhum do que mostrar um número errado.
    """
    if not resumo or not resumo.strip():
        return False
    conhecidos = set()
    for total in totais:
        conhecidos.update(
            _numero_canonico(numero)
            for numero in _NUMERO.findall(str(total.get("valor", "")))
        )
    for numero in _NUMERO.findall(resumo):
        if _numero_canonico(numero) not in conhecidos:
            return False
    return True


class Command(BaseCommand):
    help = (
        "Sugere, com a IA local (Ollama do Inspetor), a categoria do que ficou "
        "em aberto e escreve um rascunho do resumo do mês. Só propõe: não grava "
        "decisão nenhuma. Sem --condominio, alcança todos."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--condominio",
            dest="condominio",
            default="",
            help="Limita a um condomínio, pelo identificador (UUID).",
        )

    def handle(self, *args, **opcoes):
        from apps.core import llm

        with registrar_execucao("sugerir_balancos") as situacao:
            alvo = opcoes.get("condominio")
            balancos = BalancoMensal.objects.select_related("condominio").filter(
                status=StatusBalanco.VALIDADO
            )
            if alvo:
                balancos = balancos.filter(condominio_id=alvo)
            balancos = balancos.order_by("condominio__nome", "competencia")

            if not self._modelo():
                self.stdout.write(
                    "A IA local não está configurada (EITHRA_INSPETOR_MODEL): "
                    "nada a sugerir."
                )
                return

            sugestoes_gravadas = 0
            resumos_gravados = 0
            for balanco in balancos:
                validado = balanco.dados_validados or {}
                leitura = validado.get("leitura") or {}

                sugestoes = self._sugerir(leitura, llm=llm)
                resumo = self._resumir(leitura, llm=llm)

                if not sugestoes and not resumo:
                    continue

                self.stdout.write(
                    f"{balanco.condominio.nome} — "
                    f"{balanco.competencia:%m/%Y}: "
                    f"{len(sugestoes)} sugestão(ões), "
                    f"resumo {'gravado' if resumo else 'não escrito'}."
                )

                with transaction.atomic():
                    if sugestoes:
                        leitura["sugestoes_ia"] = {
                            **(leitura.get("sugestoes_ia") or {}),
                            **sugestoes,
                        }
                        sugestoes_gravadas += len(sugestoes)
                    if resumo:
                        leitura["resumo_ia"] = resumo
                        resumos_gravados += 1
                    balanco.dados_validados["leitura"] = leitura
                    balanco.save(update_fields=["dados_validados", "atualizado_em"])

            situacao.itens = sugestoes_gravadas + resumos_gravados
            self.stdout.write(
                f"\n{sugestoes_gravadas} sugestão(ões) e {resumos_gravados} resumo(s) "
                "prontos para o toque da gestão."
            )

    def _sugerir(self, leitura: dict, *, llm) -> dict:
        linhas = linhas_para_ia(leitura)
        if not linhas:
            return {}
        resposta = llm.pedir_json_para(
            sistema=SISTEMA_CLASSIFICAR,
            pedido=(
                "Despesas a classificar, em JSON:\n"
                f"{json.dumps(linhas, ensure_ascii=False)}\n\n"
                "Categorias possíveis (use o código): "
                f"{', '.join(classificacao.categorias_sugeriveis())}."
            ),
            base_url=self._base(),
            modelo=self._modelo(),
            api_key=self._api_key(),
            timeout=self._timeout(),
        )
        return sugestoes_da_resposta(resposta, [linha["id"] for linha in linhas])

    def _resumir(self, leitura: dict, *, llm) -> str:
        totais = totais_do_mes(leitura)
        if not totais:
            return ""
        resposta = llm.pedir_json_para(
            sistema=SISTEMA_RESUMO,
            pedido=(
                "Totais do mês por categoria, em JSON:\n"
                f"{json.dumps(totais, ensure_ascii=False)}\n\n"
                "Escreva até cinco frases. Não invente número nenhum."
            ),
            base_url=self._base(),
            modelo=self._modelo(),
            api_key=self._api_key(),
            timeout=self._timeout(),
        )
        if not resposta:
            return ""
        resumo = str(resposta.get("resumo", "") or "").strip()
        return resumo if rascunho_aceito(resumo, totais) else ""

    # -- Configuração do Inspetor ------------------------------------------------

    def _base(self) -> str:
        from django.conf import settings

        return getattr(settings, "EITHRA_INSPETOR_BASE_URL", "")

    def _api_key(self) -> str:
        from django.conf import settings

        return getattr(settings, "EITHRA_INSPETOR_API_KEY", "")

    def _timeout(self) -> float:
        from django.conf import settings

        return getattr(settings, "EITHRA_INSPETOR_TIMEOUT", 600.0)

    def _modelo(self) -> str:
        from django.conf import settings

        return str(getattr(settings, "EITHRA_INSPETOR_MODEL", "") or "").strip()
