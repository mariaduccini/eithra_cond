"""A marca "fora de uso": explícita, automática no registro e efêmera.

Fora de uso não é a situação "parado": é a marca que diz que o equipamento ou o
lugar não pode ser usado agora. Nasce da leitura do relato, some sozinha quando
a pendência encerra e alimenta a lista da portaria agrupada pelo equipamento.
"""
from django.test import TestCase

from apps.core.predio import fora_de_uso_agora
from apps.demandas.constants import StatusDemanda, TipoEventoDemanda
from apps.demandas.services import alterar_status, criar_demanda, definir_fora_de_uso
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_equipamento,
    criar_local,
    criar_pessoa,
)


class MarcaAutomaticaTests(TestCase):
    """A leitura do relato liga a marca; a compra nunca nasce fora de uso."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.gestao = criar_pessoa("gestao-fu@exemplo.test", "Gestão")

    def test_relato_de_equipamento_parado_marca_fora_de_uso(self):
        elevador = criar_equipamento(self.condominio, nome="Elevador 2")
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="O elevador 2 parou",
            equipamento=elevador,
        )

        self.assertTrue(demanda.fora_de_uso)
        self.assertIsNotNone(demanda.fora_de_uso_desde)

    def test_compra_parada_nao_nasce_fora_de_uso(self):
        local = criar_local(self.condominio, nome="Hall")
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Comprar tapete quebrado para o hall",
            local=local,
        )

        self.assertTrue(demanda.e_compra)
        self.assertFalse(demanda.fora_de_uso)

    def test_relato_sem_alvo_nao_marca(self):
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="O portão parou",
        )

        self.assertFalse(demanda.fora_de_uso)

    def test_compra_parada_nao_aparece_em_fora_de_uso(self):
        local = criar_local(self.condominio, nome="Hall de entrada")
        criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Comprar tapete quebrado para o hall",
            local=local,
        )

        self.assertEqual(fora_de_uso_agora(self.condominio), [])


class SaidaAutomaticaTests(TestCase):
    """Concluir tira da lista e deixa o rastro no histórico."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.gestao = criar_pessoa("gestao-saida@exemplo.test", "Gestão")

    def test_concluir_tira_da_lista_e_registra_historico(self):
        elevador = criar_equipamento(self.condominio, nome="Elevador 2")
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="O elevador 2 parou",
            equipamento=elevador,
        )
        self.assertEqual(len(fora_de_uso_agora(self.condominio)), 1)

        alterar_status(
            demanda=demanda,
            usuario=self.gestao,
            novo_status=StatusDemanda.CONCLUIDA,
        )

        demanda.refresh_from_db()
        self.assertFalse(demanda.fora_de_uso)
        self.assertIsNone(demanda.fora_de_uso_desde)
        self.assertEqual(fora_de_uso_agora(self.condominio), [])
        self.assertTrue(
            demanda.historico.filter(
                tipo_evento=TipoEventoDemanda.FORA_DE_USO,
                descricao="Voltou a funcionar",
            ).exists()
        )

    def test_duas_demandas_no_mesmo_equipamento_so_saem_com_as_duas(self):
        elevador = criar_equipamento(self.condominio, nome="Elevador 2")
        primeira = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="O elevador 2 parou de manhã",
            equipamento=elevador,
        )
        segunda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="O elevador 2 parou de novo",
            equipamento=elevador,
        )
        self.assertEqual(len(fora_de_uso_agora(self.condominio)), 1)

        alterar_status(
            demanda=primeira,
            usuario=self.gestao,
            novo_status=StatusDemanda.CONCLUIDA,
        )
        self.assertEqual(len(fora_de_uso_agora(self.condominio)), 1)

        alterar_status(
            demanda=segunda,
            usuario=self.gestao,
            novo_status=StatusDemanda.CONCLUIDA,
        )
        self.assertEqual(fora_de_uso_agora(self.condominio), [])


class MarcaManualTests(TestCase):
    """O mesmo item liga e desliga a marca, sempre com registro."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.gestao = criar_pessoa("gestao-manual@exemplo.test", "Gestão")

    def test_marcar_e_desmarcar_pelo_servico(self):
        local = criar_local(self.condominio, nome="Salão de festas")
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Pintura do salão",
            local=local,
        )
        self.assertFalse(demanda.fora_de_uso)

        definir_fora_de_uso(demanda=demanda, usuario=self.gestao, fora=True)
        demanda.refresh_from_db()
        self.assertTrue(demanda.fora_de_uso)
        self.assertEqual(len(fora_de_uso_agora(self.condominio)), 1)

        definir_fora_de_uso(demanda=demanda, usuario=self.gestao, fora=False)
        demanda.refresh_from_db()
        self.assertFalse(demanda.fora_de_uso)
        self.assertEqual(fora_de_uso_agora(self.condominio), [])
        self.assertEqual(
            demanda.historico.filter(
                tipo_evento=TipoEventoDemanda.FORA_DE_USO
            ).count(),
            2,
        )
