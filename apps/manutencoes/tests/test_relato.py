"""O relato da manutenção vira formulário — e só o que a fala sustenta.

A pessoa fala ou digita o problema em uma frase e o modal abre preenchido: tipo,
equipamento, fornecedor, data, custo e um título curto. Nada é gravado antes do
"Salvar", e o que a fala não disse fica vazio — o lugar é do campo do local, não
do título, e um número solto não é custo.

Estes testes prendem a leitura (o que ela preenche e o que deixa em aberto) e a
porta da tela (quem não pode registrar manutenção não recebe leitura nenhuma).
"""
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.manutencoes import interpretacao
from apps.manutencoes.constants import TipoManutencao
from apps.manutencoes.tests import apoio

# A frase da especificação, com tudo o que a manutenção precisa escutar.
FRASE_COMPLETA = "trocar a bomba 2 da casa de bombas, a PS Eletro vem quinta, deu 1.800"
# 01/12/2026 é uma terça-feira; a próxima quinta é 03/12.
HOJE = date(2026, 12, 1)


class LeituraDoRelatoTests(TestCase):
    """Um condomínio com a bomba, o lugar e o fornecedor que a fala cita."""

    def setUp(self):
        self.condominio = apoio.criar_condominio("Alpha")
        self.local = apoio.criar_local(self.condominio, nome="Casa de bombas")
        apoio.criar_equipamento(
            self.condominio, nome="Bomba de recalque 2", local=self.local
        )
        apoio.criar_fornecedor(self.condominio, nome="PS Eletro")

    def test_frase_completa_preenche_todos_os_campos(self):
        leitura = interpretacao.interpretar(FRASE_COMPLETA, self.condominio, hoje=HOJE)

        self.assertEqual(leitura.tipo, TipoManutencao.CORRETIVA)
        self.assertEqual(leitura.equipamento.nome, "Bomba de recalque 2")
        self.assertEqual(str(leitura.fornecedor), "PS Eletro")
        self.assertEqual(leitura.data_prevista, date(2026, 12, 3))
        self.assertEqual(leitura.custo_previsto, Decimal("1800"))
        self.assertEqual(leitura.titulo, "Trocar bomba 2")

    def test_revisao_e_preventiva_e_nao_tem_custo(self):
        apoio.criar_equipamento(self.condominio, nome="Gerador")

        leitura = interpretacao.interpretar(
            "revisão do gerador mês que vem", self.condominio, hoje=HOJE
        )

        self.assertEqual(leitura.tipo, TipoManutencao.PREVENTIVA)
        self.assertEqual(leitura.equipamento.nome, "Gerador")
        self.assertIsNone(leitura.custo_previsto)

    def test_numero_de_andar_nao_vira_custo(self):
        leitura = interpretacao.interpretar(
            "vazamento no 7º andar", self.condominio, hoje=HOJE
        )

        self.assertIsNone(leitura.custo_previsto)

    def test_dois_equipamentos_parecidos_viram_candidatos(self):
        apoio.criar_equipamento(
            self.condominio, nome="Bomba de recalque 1", local=self.local
        )

        leitura = interpretacao.interpretar(
            "trocar a bomba de recalque", self.condominio, hoje=HOJE
        )

        self.assertIsNone(leitura.equipamento)
        nomes = sorted(item.nome for item in leitura.equipamentos)
        self.assertEqual(nomes, ["Bomba de recalque 1", "Bomba de recalque 2"])


class PortaDaLeituraTests(TestCase):
    """A view que a tela chama: leitura para quem registra, silêncio para quem não."""

    def setUp(self):
        self.condominio = apoio.criar_condominio("Beta")

    def test_recusa_quem_nao_pode_registrar_manutencao(self):
        operador = apoio.criar_pessoa("operacao@teste.com", "Operação")
        apoio.criar_vinculo(operador, self.condominio, papel=Papel.OPERACIONAL)
        self.client.force_login(operador)

        resposta = self.client.post(
            reverse("manutencoes:interpretar"),
            {"condominio": str(self.condominio.pk), "relato": "trocar a bomba"},
        )

        self.assertEqual(resposta.status_code, 403)

    def test_devolve_a_leitura_para_quem_pode_registrar(self):
        sindica = apoio.criar_pessoa("sindica@teste.com", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(sindica)

        resposta = self.client.post(
            reverse("manutencoes:interpretar"),
            {"condominio": str(self.condominio.pk), "relato": "trocar a bomba 2"},
        )

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.json()["titulo"], "Trocar bomba 2")
