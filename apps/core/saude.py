"""O endereço de saúde do Eithra: o essencial para saber que está de pé.

``/saude/`` responde sem exigir entrada e sem revelar nada do sistema — nada de
nome de condomínio, caminho de arquivo ou configuração. Serve a quem abre o
Eithra de fora (o túnel, um monitor, a própria Maria) para responder a uma
pergunta só: o servidor está no ar e o banco responde?
"""
from __future__ import annotations

import os
import subprocess

from django.conf import settings
from django.db import connections
from django.db.utils import DatabaseError
from django.http import HttpRequest, JsonResponse


def versao_do_codigo() -> str:
    """Um pedaço curto da versão do código, para reconhecer o que está no ar.

    Prefere ``EITHRA_VERSAO`` (quem publica pode declará-la); sem ela, tenta o
    atalho do git. Nunca inventa: sem as duas, devolve vazio.
    """
    declarada = str(
        getattr(settings, "EITHRA_VERSAO", "") or os.environ.get("EITHRA_VERSAO", "")
    ).strip()
    if declarada:
        return declarada[:12]
    try:
        saida = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=settings.BASE_DIR,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if saida.returncode != 0:
        return ""
    return saida.stdout.strip()[:12]


def banco_responde() -> bool:
    """Diz se o banco de dados responde a uma consulta trivial."""
    try:
        with connections["default"].cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except DatabaseError:
        return False
    return True


def saude(request: HttpRequest) -> JsonResponse:
    """O estado do sistema, em três chaves e nada mais.

    ``ok`` e ``banco`` andam juntos: o Eithra só está realmente no ar quando o
    banco responde. Com o banco fora, a resposta sai como 503 — quem monitora
    percebe sem precisar ler o corpo.
    """
    no_ar = banco_responde()
    return JsonResponse(
        {"ok": no_ar, "banco": no_ar, "versao": versao_do_codigo()},
        status=200 if no_ar else 503,
    )
