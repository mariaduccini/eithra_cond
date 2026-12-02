"""O padrão de detalhe: situação colorida, fatos em quadrinhos, o que falta numa
linha e a faixa de atenção quando o item parou."""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.core.detalhe import faltam_dos_dados, frase_de_parada, lista_por_extenso
from apps.demandas.models import Demanda

from .test_detalhe_layout import DetalheDaDemandaTests as _Base


class AjudantesTests(TestCase):
    def test_lista_por_extenso(self):
        self.assertEqual(lista_por_extenso([]), "")
        self.assertEqual(lista_por_extenso(["Equipamento"]), "equipamento")
        self.assertEqual(
            lista_por_extenso(["Equipamento", "Fornecedor", "Previsão"]),
            "equipamento, fornecedor e previsão",
        )

    def test_faltam_so_os_vazios(self):
        dados = [
            {"rotulo": "Responsável", "valor": "Ana", "vazio": False},
            {"rotulo": "Equipamento", "valor": "", "vazio": True},
        ]
        self.assertEqual(faltam_dos_dados(dados), "equipamento")

    def test_parada_so_a_partir_de_tres_dias(self):
        self.assertEqual(frase_de_parada(2), "")
        self.assertIn("Parada há 7 dias", frase_de_parada(7))
        self.assertEqual(frase_de_parada(None), "")


class DetalheDaDemandaParadaTests(TestCase):
    setUp = _Base.setUp
    _abrir = _Base._abrir

    def test_demanda_parada_ganha_faixa(self):
        antigo = timezone.now() - timedelta(days=7)
        Demanda.objects.filter(pk=self.demanda.pk).update(criado_em=antigo)
        self.demanda.historico.update(data_hora=antigo)
        conteudo = self._abrir().content.decode()
        self.assertIn("eithra-doc-frase--alerta", conteudo)
        self.assertIn("Parada há 7 dias", conteudo)

    def test_demanda_recente_sem_faixa(self):
        conteudo = self._abrir().content.decode()
        self.assertNotIn("eithra-doc-frase--alerta", conteudo)
