"""Ligações automáticas e registro de troca de equipamento.

O que o sistema liga sozinho: o local e o equipamento que o relato sugere, a
prancha que cobre um equipamento, e o equipamento que uma prancha cobre. E a
troca da peça — o equipamento é a posição; a peça muda, o registro fica.

São sugestões determinísticas, sem IA: quem chama mostra, e a pessoa confirma.
Nenhum dado real entra aqui — locais, equipamentos, pranchas e valores são de
teste.
"""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from apps.cadastros.ligacoes import (
    equipamentos_para_prancha,
    pranchas_para_equipamento,
    sugerir_local_equipamento,
)
from apps.cadastros.models import Equipamento
from apps.cadastros.services import registrar_troca
from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_equipamento,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)
from apps.condominios.constants import Papel
from apps.demandas.interpretacao import interpretar
from apps.governanca.tests.apoio import criar_documento
from apps.manutencoes.constants import StatusManutencao
from apps.manutencoes.models import Manutencao


class LigacoesTests(TestCase):
    """As sugestões de local, equipamento e pranchas, e a troca da peça."""

    def setUp(self):
        self.condominio = criar_condominio("Ligações")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)

        self.sete = criar_local(self.condominio, "7º andar")
        self.quinze = criar_local(self.condominio, "15º andar")
        self.torre = criar_local(self.condominio, "Torre (todos os andares)")
        self.g4 = criar_local(self.condominio, "G4")
        self.casa_de_bombas = criar_local(
            self.condominio, "G4 · Casa de bombas de recalque"
        )
        self.cobertura = criar_local(self.condominio, "Cobertura")

        self.extintor7 = criar_equipamento(
            self.condominio, "Extintores", local=self.sete
        )
        self.extintor15 = criar_equipamento(
            self.condominio, "Extintores", local=self.quinze
        )
        self.acionadores = criar_equipamento(
            self.condominio, "Acionadores e sirenes de alarme", local=self.torre
        )
        self.bomba1 = criar_equipamento(
            self.condominio, "Bomba de recalque 1 (principal)", local=self.casa_de_bombas
        )
        self.bomba2 = criar_equipamento(
            self.condominio, "Bomba de recalque 2 (reserva)", local=self.casa_de_bombas
        )
        for numero in range(1, 6):
            criar_equipamento(
                self.condominio, f"Caixa de gordura {numero}", local=self.g4
            )
        self.pararaios = criar_equipamento(
            self.condominio, "Para-raios (SPDA) e aterramento", local=self.cobertura
        )

    # -- Local e equipamento sugeridos pelo texto ---------------------------

    def test_o_extintor_vai_para_o_andar_citado(self):
        sugestao = sugerir_local_equipamento(
            self.condominio, "Extintor com ferrugem no cilindro (7º andar)"
        )

        self.assertEqual(sugestao.equipamento, self.extintor7)
        self.assertEqual(sugestao.local, self.sete)

    def test_a_sirene_solta_resolve_o_equipamento_da_torre(self):
        sugestao = sugerir_local_equipamento(
            self.condominio, "Detector/sirene solto no teto do hall (2º ou 3º andar)"
        )

        self.assertEqual(sugestao.equipamento, self.acionadores)
        self.assertEqual(sugestao.local, self.torre)

    def test_as_cinco_caixas_de_gordura_resolvem_o_local(self):
        sugestao = sugerir_local_equipamento(
            self.condominio, "Localizar as 5 caixas de gordura"
        )

        self.assertEqual(sugestao.local, self.g4)
        self.assertIsNone(sugestao.equipamento)

    def test_texto_sem_nada_nao_sugere(self):
        sugestao = sugerir_local_equipamento(self.condominio, "texto sem nada")

        self.assertIsNone(sugestao.local)
        self.assertIsNone(sugestao.equipamento)
        self.assertEqual(sugestao.motivo, "")

    # -- Pranchas e equipamentos -------------------------------------------

    def test_a_prancha_de_incendio_pega_so_o_extintor_do_andar(self):
        prancha = criar_documento(
            self.condominio,
            self.gestao,
            titulo="Prancha de incêndio — 15º andar",
            disciplina="incendio",
        )
        prancha.locais.set([self.quinze])

        equipamentos = equipamentos_para_prancha(prancha)

        self.assertIn(self.extintor15, equipamentos)
        self.assertNotIn(self.extintor7, equipamentos)

    def test_a_prancha_de_incendio_da_cobertura_nao_pega_o_para_raios(self):
        prancha = criar_documento(
            self.condominio,
            self.gestao,
            titulo="Prancha de incêndio — Cobertura",
            disciplina="incendio",
        )
        prancha.locais.set([self.cobertura])

        equipamentos = equipamentos_para_prancha(prancha)

        self.assertNotIn(self.pararaios, equipamentos)

    def test_a_leitura_sem_ia_preenche_o_local_da_bomba(self):
        # Duas bombas na mesma casa de bombas: o módulo resolve o lugar, não
        # qual das duas — a escolha entre as duas é de quem confirma.
        with patch("apps.core.llm.disponivel", return_value=False):
            leitura = interpretar("bomba de recalque parou", condominio=self.condominio)

        self.assertEqual(leitura.local, self.casa_de_bombas)
        self.assertTrue(leitura.motivo_da_ligacao)

    # -- Troca da peça ------------------------------------------------------

    def test_registrar_troca_guarda_a_peca_anterior_e_atualiza_a_nova(self):
        equipamento = self.bomba1
        equipamento.fabricante = "Wilo"
        equipamento.modelo = "ANT-1"
        equipamento.numero_serie = "SERIE-ANTIGA"
        equipamento.data_instalacao = timezone.localdate() - timedelta(days=400)
        equipamento.save()

        total_antes = Equipamento.objects.count()

        manutencao = registrar_troca(
            equipamento=equipamento,
            usuario=self.gestao,
            data=timezone.localdate(),
            fabricante="KSB",
            modelo="MEGANORM",
            numero_serie="SERIE-NOVA",
            motivo="queimou",
        )
        equipamento.refresh_from_db()

        self.assertEqual(Equipamento.objects.count(), total_antes)
        self.assertEqual(
            Manutencao.objects.filter(
                equipamento=equipamento, titulo__startswith="Troca:"
            ).count(),
            1,
        )
        self.assertEqual(manutencao.status, StatusManutencao.CONCLUIDA)
        self.assertIn("PEÇA ANTERIOR", manutencao.descricao_servico)
        self.assertIn("Wilo", manutencao.descricao_servico)
        self.assertIn("queimou", manutencao.descricao_servico)
        self.assertEqual(equipamento.fabricante, "KSB")
        self.assertEqual(equipamento.modelo, "MEGANORM")
        self.assertEqual(equipamento.numero_serie, "SERIE-NOVA")
        self.assertEqual(equipamento.data_instalacao, timezone.localdate())

    def test_pranchas_para_equipamento_e_o_inverso_da_prancha(self):
        prancha = criar_documento(
            self.condominio,
            self.gestao,
            titulo="Prancha de incêndio — 7º andar",
            disciplina="incendio",
        )
        prancha.locais.set([self.sete])

        self.assertIn(prancha, pranchas_para_equipamento(self.extintor7))
