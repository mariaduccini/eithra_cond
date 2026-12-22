#!/usr/bin/env python
"""Carga única da limpeza (``limpeza_rve.json`` v2).

Lê o arquivo combinado com a síndica e cria, no condomínio indicado, as
atividades programadas da limpeza — com os executantes, os checklists e as
rotinas de cada dia. Não cria locais: os itens apontam para o cadastro pelo
nome exato, e, se faltar algum, nada é gravado.

Por padrão, apenas simula e mostra o que seria feito. Use ``--gravar`` para
efetivar. Rodar de novo não duplica: atividades de mesmo título são puladas.

Uso:
    python scripts/carga_limpeza.py CAMINHO.json --condominio <nome-ou-id>
    python scripts/carga_limpeza.py CAMINHO.json --condominio <nome-ou-id> --gravar
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")

import django  # noqa: E402

django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.db import transaction  # noqa: E402

from apps.condominios.models import Condominio  # noqa: E402
from apps.rotinas.carga_limpeza import (  # noqa: E402
    ErroDeCarga,
    executar_carga,
    ler_arquivo,
)


def _resolver_condominio(valor):
    """Acha o condomínio pelo id ou, na falta dele, pelo nome exato."""
    condominio = Condominio.objects.filter(pk=valor).first() if _e_uuid(valor) else None
    if condominio is None:
        condominio = Condominio.objects.filter(nome__iexact=valor).first()
    if condominio is None:
        raise ErroDeCarga(f"Condomínio não encontrado: {valor!r}.")
    return condominio


def _e_uuid(valor: str) -> bool:
    """Diz se o texto tem cara de id (UUID), sem depender do banco."""
    partes = valor.split("-")
    return len(partes) == 5 and len(valor) == 36


def _resolver_usuario(valor: str):
    """Quem assina a carga: o informado ou o primeiro superusuário."""
    Usuario = get_user_model()
    if valor:
        usuario = (
            Usuario.objects.filter(username=valor).first()
            or Usuario.objects.filter(email__iexact=valor).first()
        )
        if usuario is None:
            raise ErroDeCarga(f"Usuário não encontrado: {valor!r}.")
        return usuario
    usuario = Usuario.objects.filter(is_superuser=True).order_by("date_joined").first()
    if usuario is None:
        usuario = Usuario.objects.order_by("date_joined").first()
    if usuario is None:
        raise ErroDeCarga(
            "Não há usuário para assinar a carga. Informe com --usuario."
        )
    return usuario


def _imprimir(relatorio: dict) -> None:
    """Mostra o relatório da carga em texto simples."""
    modo = "GRAVANDO" if relatorio["gravar"] else "SIMULAÇÃO (use --gravar para efetivar)"
    print(f"Carga da limpeza — {relatorio['condominio']} — {modo}")
    print(f"Atividades: {len(relatorio['atividades'])} · itens: {relatorio['total_itens']}")
    if relatorio["executantes_novos"]:
        print("Executantes que serão criados: " + ", ".join(relatorio["executantes_novos"]))
    if relatorio["ja_existiam"]:
        print("Já existiam (puladas):")
        for titulo in relatorio["ja_existiam"]:
            print(f"  · {titulo}")
    if relatorio["atividades"]:
        print("Atividades:")
        for atividade in relatorio["atividades"]:
            marca = "criada" if atividade["criada"] else "seria criada"
            print(
                f"  · {atividade['titulo']} — {atividade['itens']} itens "
                f"({marca}; executante: {atividade['executante'] or '—'})"
            )


def main(argv=None) -> int:
    """Ponto de entrada da linha de comando."""
    parser = argparse.ArgumentParser(description="Carga única da limpeza.")
    parser.add_argument("arquivo", help="Caminho do limpeza_rve.json (v2).")
    parser.add_argument(
        "--condominio", required=True, help="Nome ou id do condomínio."
    )
    parser.add_argument(
        "--usuario", default="", help="Usuário que assina a carga (opcional)."
    )
    parser.add_argument(
        "--gravar",
        action="store_true",
        help="Efetiva a carga. Sem esta opção, apenas simula.",
    )
    args = parser.parse_args(argv)

    try:
        dados = ler_arquivo(args.arquivo)
        condominio = _resolver_condominio(args.condominio)
        usuario = _resolver_usuario(args.usuario)
        if args.gravar:
            with transaction.atomic():
                relatorio = executar_carga(
                    dados=dados, condominio=condominio, usuario=usuario, gravar=True
                )
        else:
            relatorio = executar_carga(
                dados=dados, condominio=condominio, usuario=usuario, gravar=False
            )
    except ErroDeCarga as erro:
        print(f"Carga impedida: {erro}", file=sys.stderr)
        return 1

    _imprimir(relatorio)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
