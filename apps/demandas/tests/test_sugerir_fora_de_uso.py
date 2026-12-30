"""O comando que sugere a marca "fora de uso": relata por padrão, grava com --gravar."""
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from apps.demandas.models import Demanda
from apps.demandas.services import criar_demanda
from apps.demandas.tests.apoio import criar_condominio, criar_equipamento, criar_pessoa


class SugerirForaDeUsoTests(TestCase):
    """O --dry-run mostra o que marcaria, sem tocar em nada."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.gestao = criar_pessoa("gestao-cmd@exemplo.test", "Gestão")

    def setUp(self):
        self.elevador = criar_equipamento(self.condominio, nome="Elevador 3")
        self.demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="O elevador 3 parou",
            equipamento=self.elevador,
            fora_de_uso=False,
        )

    def test_dry_run_nao_grava(self):
        saida = StringIO()
        call_command("sugerir_fora_de_uso", "--dry-run", stdout=saida)

        self.demanda.refresh_from_db()
        self.assertFalse(self.demanda.fora_de_uso)
        self.assertIn("Elevador 3", saida.getvalue())

    def test_gravar_aplica_a_marca(self):
        call_command("sugerir_fora_de_uso", "--gravar", stdout=StringIO())

        self.demanda.refresh_from_db()
        self.assertTrue(self.demanda.fora_de_uso)
