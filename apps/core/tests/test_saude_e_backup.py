"""Testes do endereço de saúde e da verificação de backup.

Duas garantias que protegem a operação. A primeira: ``/saude/`` responde sem
exigir entrada e sem revelar nada do sistema — só diz se o servidor está de pé e
se o banco responde. A segunda: o backup só vale depois de aberto uma vez, e é
essa verificação, registrada fora do git, que o Inspetor lê para avisar quando
faz tempo demais que ninguém confere.
"""
import os
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.db import connections
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.condominios.models import Condominio
from apps.core import backup_verificacao
from apps.inspecao import regras


class SaudeTests(TestCase):
    """O endereço de saúde responde o essencial e nada mais."""

    def test_saude_responde_com_tres_chaves_e_sem_dados(self):
        resposta = self.client.get(reverse("core:saude"))

        self.assertEqual(resposta.status_code, 200)
        dados = resposta.json()
        # Exatamente três chaves: nada de nome de condomínio, caminho ou config.
        self.assertEqual(set(dados.keys()), {"ok", "banco", "versao"})
        self.assertTrue(dados["ok"])
        self.assertTrue(dados["banco"])


def _ferramentas_do_backup_disponiveis() -> bool:
    """Diz se há 7-Zip e o cliente do PostgreSQL para a restauração de verdade."""
    try:
        backup_verificacao._achar_sete_zip()
        for nome in ("pg_dump", "pg_restore", "psql", "createdb", "dropdb"):
            backup_verificacao._executavel(nome)
    except FileNotFoundError:
        return False
    return True


class VerificacaoDeBackupTests(TestCase):
    """A verificação restaura num banco descartável, conta e registra."""

    def test_contar_tabelas_traz_as_cinco_principais(self):
        contagens = backup_verificacao.contar_tabelas()

        esperadas = {tabela for tabela, _rotulo in backup_verificacao.TABELAS_PRINCIPAIS}
        self.assertEqual(set(contagens), esperadas)
        for valor in contagens.values():
            self.assertIsInstance(valor, int)

    def test_registro_e_aviso_respeitam_o_prazo_de_oito_dias(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(
            EITHRA_LOGS_DIR=Path(tmp)
        ):
            agora = timezone.now()

            # Nunca verificado: avisa.
            self.assertTrue(backup_verificacao.precisa_avisar(caminho=Path(tmp) / backup_verificacao.ARQUIVO))

            # Verificado agora e com sucesso: silencia.
            backup_verificacao.registrar(ok=True, contagens={"x": 1})
            self.assertFalse(
                backup_verificacao.precisa_avisar(
                    agora=agora, caminho=Path(tmp) / backup_verificacao.ARQUIVO
                )
            )

            # Verificação antiga: volta a avisar.
            backup_verificacao.registrar(
                ok=True, quando=agora - timedelta(days=10)
            )
            self.assertTrue(
                backup_verificacao.precisa_avisar(
                    agora=agora, caminho=Path(tmp) / backup_verificacao.ARQUIVO
                )
            )

    @unittest.skipUnless(
        _ferramentas_do_backup_disponiveis(),
        "faltam o 7-Zip e/ou o cliente do PostgreSQL para restaurar de verdade",
    )
    def test_verificar_restaura_o_pacote_e_conta(self):
        senha = "senha-de-teste-do-backup"
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp)
            dados = backup_verificacao._dados_do_banco()
            ambiente = dict(os.environ, PGPASSWORD=dados["senha"])
            banco_do_teste = connections["default"].settings_dict["NAME"]

            # Um pacote de verdade: dump do próprio banco de teste, cifrado com
            # a senha que o verificador espera ler do ambiente.
            dump = pasta / "eithra_dev_teste.dump"
            gerado = subprocess.run(
                [
                    backup_verificacao._executavel("pg_dump"),
                    "--format=custom",
                    "--no-owner",
                    "--no-privileges",
                    f"--host={dados['host']}",
                    f"--port={dados['porta']}",
                    f"--username={dados['usuario']}",
                    f"--file={dump}",
                    banco_do_teste,
                ],
                capture_output=True,
                text=True,
                env=ambiente,
                timeout=600,
            )
            self.assertEqual(gerado.returncode, 0, gerado.stderr)

            pacote = pasta / "pacote.zip"
            empacotado = subprocess.run(
                [
                    backup_verificacao._achar_sete_zip(),
                    "a",
                    "-tzip",
                    "-mem=AES256",
                    f"-p{senha}",
                    str(pacote),
                    str(dump),
                ],
                capture_output=True,
                text=True,
                env=ambiente,
                timeout=600,
            )
            self.assertEqual(empacotado.returncode, 0, empacotado.stderr)

            with patch.dict(os.environ, {"EITHRA_BACKUP_SENHA": senha}):
                saida = backup_verificacao.verificar(
                    pacote, pasta_trabalho=pasta / "extraido"
                )

        self.assertTrue(saida["ok"])
        esperadas = {tabela for tabela, _rotulo in backup_verificacao.TABELAS_PRINCIPAIS}
        self.assertEqual(set(saida["contagens"]), esperadas)


class AvisoDoInspetorTests(TestCase):
    """O Inspetor avisa quando o backup anda sem conferência."""

    def setUp(self):
        self.condominio = Condominio.objects.create(nome="Condomínio de Teste")

    def _tem_aviso_de_backup(self) -> bool:
        achados = regras.conferir(self.condominio)
        return any(achado["regra"] == "backup_desatualizado" for achado in achados)

    def test_achado_aparece_com_verificacao_antiga(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(
            EITHRA_LOGS_DIR=Path(tmp)
        ):
            backup_verificacao.registrar(
                ok=True, quando=timezone.now() - timedelta(days=10)
            )
            self.assertTrue(self._tem_aviso_de_backup())

    def test_achado_some_com_verificacao_recente(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(
            EITHRA_LOGS_DIR=Path(tmp)
        ):
            backup_verificacao.registrar(ok=True)
            self.assertFalse(self._tem_aviso_de_backup())
