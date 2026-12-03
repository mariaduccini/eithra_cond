"""O registro da última verificação de backup.

Um backup que nunca foi aberto não é garantia, é esperança. Este módulo guarda,
num arquivo pequeno fora do git (``logs/``), o resultado da última vez em que o
comando ``verificar_backup`` restaurou um pacote num banco descartável e contou
o que voltou. É esse registro que o Inspetor lê para avisar quando faz tempo
demais que ninguém confere — nunca o conteúdo do backup: só o dia, o resultado
e as contagens.

Nada aqui decide o que é um bom backup: a verificação devolve o que viu, e quem
grava o resultado é quem chamou.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

# O arquivo do registro vive na pasta de logs, que não é versionada.
ARQUIVO = "backup_verificado.json"

# Depois de tantos dias sem verificar, o Inspetor avisa.
DIAS_SEM_VERIFICAR = 8

# As cinco tabelas que a verificação confere depois de restaurar: se elas
# voltaram com registros, o pacote serve para reconstruir o sistema.
TABELAS_PRINCIPAIS = (
    ("condominios_condominio", "Condomínios"),
    ("demandas_demanda", "Demandas"),
    ("manutencoes_manutencao", "Manutenções"),
    ("cadastros_equipamento", "Equipamentos"),
    ("balancos_balancomensal", "Balanços"),
)

# Onde os pacotes de backup ficam, quando o caminho não é declarado.
PASTA_DE_BACKUPS_PADRAO = r"D:\backups_eithra"

# Nome do banco descartável que a verificação cria, usa e apaga.
BANCO_TEMPORARIO = "eithra_verificacao"


# ---------------------------------------------------------------------------
# Onde ficam o registro e os pacotes
# ---------------------------------------------------------------------------


def pasta_de_logs() -> Path:
    """A pasta de registros do servidor, criada se ainda não existir."""
    caminho = Path(
        getattr(settings, "EITHRA_LOGS_DIR", None) or (settings.BASE_DIR / "logs")
    )
    caminho.mkdir(parents=True, exist_ok=True)
    return caminho


def caminho_do_registro(caminho: Path | None = None) -> Path:
    return Path(caminho) if caminho else pasta_de_logs() / ARQUIVO


def pasta_de_backups() -> Path:
    """Onde procurar os pacotes de backup, sem adivinhar."""
    return Path(
        getattr(settings, "EITHRA_BACKUP_DESTINO", None) or PASTA_DE_BACKUPS_PADRAO
    )


def ultimo_backup(pasta: Path | None = None) -> Path | None:
    """O pacote de backup mais recente da pasta, ou nada quando não houver."""
    pasta = Path(pasta) if pasta else pasta_de_backups()
    if not pasta.is_dir():
        return None
    pacotes = sorted(pasta.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    return pacotes[0] if pacotes else None


# ---------------------------------------------------------------------------
# O registro
# ---------------------------------------------------------------------------


def registrar(
    *,
    ok: bool,
    contagens: dict | None = None,
    quando=None,
    detalhe: str = "",
    caminho: Path | None = None,
) -> dict:
    """Grava o resultado da verificação e devolve o que ficou registrado.

    O arquivo é escrito inteiro e de uma vez: ou fica o registro novo, ou o
    antigo — um arquivo pela metade não diria nada de útil ao Inspetor.
    """
    momento = quando or timezone.now()
    registro = {
        "quando": momento.isoformat(),
        "ok": bool(ok),
        "contagens": dict(contagens or {}),
        "detalhe": str(detalhe or ""),
    }
    destino = caminho_do_registro(caminho)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(
        json.dumps(registro, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return registro


def ultima(*, caminho: Path | None = None) -> dict | None:
    """O último registro da verificação, ou nada quando nunca houve uma."""
    arquivo = caminho_do_registro(caminho)
    if not arquivo.is_file():
        return None
    try:
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return dados if isinstance(dados, dict) else None


def precisa_avisar(
    *,
    agora=None,
    caminho: Path | None = None,
    dias: int = DIAS_SEM_VERIFICAR,
) -> bool:
    """Diz se o Inspetor deve avisar que o backup anda sem verificação.

    Avisa quando nunca houve verificação, quando a última falhou ou quando a
    última que deu certo já passou do prazo. Só a verificação bem-sucedida e
    recente silencia o aviso.
    """
    registro = ultima(caminho=caminho)
    if not registro or not registro.get("ok"):
        return True
    quando = parse_datetime(str(registro.get("quando") or ""))
    if quando is None:
        return True
    if timezone.is_naive(quando):
        quando = timezone.make_aware(quando)
    return (agora or timezone.now()) - quando > timedelta(days=dias)


def contar_tabelas(conexao=None) -> dict:
    """Conta os registros das tabelas principais, na conexão informada.

    Serve ao banco de teste e a qualquer conexão já aberta; a verificação de
    verdade conta no banco descartável, e por isso usa o caminho do ``psql``.
    """
    from django.db import connections

    conexao = conexao or connections["default"]
    contagens: dict[str, int] = {}
    with conexao.cursor() as cursor:
        for tabela, _rotulo in TABELAS_PRINCIPAIS:
            cursor.execute(f"SELECT COUNT(*) FROM {tabela}")
            contagens[tabela] = cursor.fetchone()[0]
    return contagens


# ---------------------------------------------------------------------------
# A verificação de verdade: restaura num banco descartável e conta
# ---------------------------------------------------------------------------


def _executavel(nome: str) -> str:
    """Acha um programa do PostgreSQL no PATH ou na instalação padrão."""
    achado = shutil.which(nome)
    if achado:
        return achado
    raiz = Path(r"C:\Program Files\PostgreSQL")
    if raiz.is_dir():
        candidatos = sorted(raiz.glob(f"*/bin/{nome}.exe"), reverse=True)
        if candidatos:
            return str(candidatos[0])
    raise FileNotFoundError(
        f"Não encontrei {nome}. Ajuste o PATH ou instale o cliente do PostgreSQL."
    )


def _achar_sete_zip() -> str:
    achado = shutil.which("7z")
    if achado:
        return achado
    candidatos = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip" / "7z.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "7-Zip"
        / "7z.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "7-Zip" / "7z.exe",
    ]
    for candidato in candidatos:
        if candidato.is_file():
            return str(candidato)
    raise FileNotFoundError("Não encontrei o 7-Zip (7z.exe), necessário para abrir o backup.")


def _dados_do_banco() -> dict:
    """Host, porta, usuário e senha do banco atual, para a conexão temporária."""
    from django.db import connections

    dados = connections["default"].settings_dict
    return {
        "host": dados.get("HOST") or "localhost",
        "porta": str(dados.get("PORT") or 5432),
        "usuario": dados.get("USER") or "",
        "senha": dados.get("PASSWORD") or "",
    }


def _senha_do_backup() -> str:
    """A senha que abre o pacote criptografado, lida do ambiente."""
    return (os.environ.get("EITHRA_BACKUP_SENHA") or "").strip()


def _rodar(comando: list[str], *, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(comando, capture_output=True, text=True, env=env, timeout=900)


def _contar_no_banco(*, psql: str, banco: str, dados: dict) -> dict:
    """Conta as tabelas principais no banco descartável, via psql."""
    contagens: dict[str, int] = {}
    ambiente = dict(os.environ, PGPASSWORD=dados["senha"])
    for tabela, _rotulo in TABELAS_PRINCIPAIS:
        resultado = _rodar(
            [
                psql,
                f"--host={dados['host']}",
                f"--port={dados['porta']}",
                f"--username={dados['usuario']}",
                f"--dbname={banco}",
                "--tuples-only",
                "--no-align",
                f"--command=SELECT count(*) FROM {tabela}",
            ],
            env=ambiente,
        )
        if resultado.returncode != 0:
            raise RuntimeError(f"psql falhou ao contar {tabela}: {resultado.stderr.strip()}")
        contagens[tabela] = int(resultado.stdout.strip() or 0)
    return contagens


def verificar(zip_path: Path, *, pasta_trabalho: Path | None = None) -> dict:
    """Restaura o pacote num banco descartável e conta as tabelas principais.

    O banco descartável é criado, usado e apagado nesta chamada — o banco do
    sistema nunca é tocado. Devolve o que a verificação viu; a senha do banco
    não passa por aqui (vem do próprio Django) e a do backup vem do ambiente.
    """
    zip_path = Path(zip_path)
    if not zip_path.is_file():
        raise FileNotFoundError(f"Pacote de backup não encontrado: {zip_path}")

    senha = _senha_do_backup()
    if not senha:
        raise RuntimeError(
            "EITHRA_BACKUP_SENHA não está definida; sem ela o pacote não abre."
        )

    sete_zip = _achar_sete_zip()
    pg_restore = _executavel("pg_restore")
    psql = _executavel("psql")
    createdb = _executavel("createdb")
    dropdb = _executavel("dropdb")
    dados = _dados_do_banco()
    ambiente = dict(os.environ, PGPASSWORD=dados["senha"])

    pasta = Path(pasta_trabalho) if pasta_trabalho else Path(os.environ["TEMP"]) / BANCO_TEMPORARIO
    pasta.mkdir(parents=True, exist_ok=True)

    try:
        extracao = _rodar(
            [sete_zip, "x", "-y", f"-p{senha}", f"-o{pasta}", str(zip_path)],
            env=ambiente,
        )
        if extracao.returncode != 0:
            raise RuntimeError("Não consegui abrir o pacote (senha correta?).")

        dumps = list(pasta.rglob("*.dump"))
        if not dumps:
            raise RuntimeError("Não encontrei o arquivo .dump dentro do pacote.")

        # O banco descartável começa do zero: se sobrou de uma rodada anterior,
        # ele é removido antes de ser criado de novo.
        _rodar(
            [
                dropdb,
                f"--host={dados['host']}",
                f"--port={dados['porta']}",
                f"--username={dados['usuario']}",
                "--if-exists",
                BANCO_TEMPORARIO,
            ],
            env=ambiente,
        )
        criacao = _rodar(
            [
                createdb,
                f"--host={dados['host']}",
                f"--port={dados['porta']}",
                f"--username={dados['usuario']}",
                BANCO_TEMPORARIO,
            ],
            env=ambiente,
        )
        if criacao.returncode != 0:
            raise RuntimeError("Não consegui criar o banco de verificação.")

        restauracao = _rodar(
            [
                pg_restore,
                f"--host={dados['host']}",
                f"--port={dados['porta']}",
                f"--username={dados['usuario']}",
                f"--dbname={BANCO_TEMPORARIO}",
                "--no-owner",
                "--no-privileges",
                str(dumps[0]),
            ],
            env=ambiente,
        )
        if restauracao.returncode != 0:
            raise RuntimeError(f"pg_restore falhou: {restauracao.stderr.strip()}")

        contagens = _contar_no_banco(psql=psql, banco=BANCO_TEMPORARIO, dados=dados)
        return {"ok": True, "contagens": contagens, "detalhe": "Backup restaurado e conferido."}
    finally:
        # O banco descartável nunca sobrevive à verificação.
        _rodar(
            [
                dropdb,
                f"--host={dados['host']}",
                f"--port={dados['porta']}",
                f"--username={dados['usuario']}",
                "--if-exists",
                BANCO_TEMPORARIO,
            ],
            env=ambiente,
        )
        shutil.rmtree(pasta, ignore_errors=True)


__all__ = [
    "BANCO_TEMPORARIO",
    "DIAS_SEM_VERIFICAR",
    "TABELAS_PRINCIPAIS",
    "contar_tabelas",
    "pasta_de_backups",
    "precisa_avisar",
    "registrar",
    "ultima",
    "ultimo_backup",
    "verificar",
]
