"""A ficha da unidade, as liberações permanentes e o código de entrega.

O que estes testes travam: a cor da liberação conforme o dia e o horário de
agora; a busca da portaria achando quem é liberado com a instrução que o
morador pediu; o código de entrega oferecido quando chega e guardado no cadastro
da pessoa; a ficha não mostrando o documento inteiro nem a observação interna; a
gestão cadastrando a liberação, e não a portaria; e a liberação vencendo virando
uma linha no painel de quem responde.
"""
from datetime import date, datetime, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.comunidade.tests import apoio as comunidade_apoio
from apps.condominios.constants import Papel
from apps.core.painel import precisa_de_voce
from apps.portaria.constants import InstrucaoChegada, RelacaoLiberado
from apps.portaria.models import LiberacaoPermanente
from apps.portaria.tests import apoio


class FichaDaUnidadeTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        self.porteiro = apoio.criar_pessoa("porteiro.ficha@teste.com", "Porteiro")
        apoio.criar_vinculo(self.porteiro, self.condominio, papel=Papel.PORTEIRO)
        self.sindica = apoio.criar_pessoa("sindica.ficha@teste.com", "Síndica")
        apoio.criar_vinculo(self.sindica, self.condominio, papel=Papel.SINDICA)
        self.unidade = comunidade_apoio.criar_unidade(
            self.condominio, identificador="301"
        )

    def _liberacao(self, **campos):
        base = {
            "condominio": self.condominio,
            "unidade": self.unidade,
            "nome": "Maria Diarista",
            "relacao": RelacaoLiberado.DIARISTA,
            "valido_ate": timezone.localdate() + timedelta(days=30),
            "instrucao_chegada": InstrucaoChegada.INTERFONAR_ANTES,
            "criado_por": self.sindica,
        }
        base.update(campos)
        return LiberacaoPermanente.objects.create(**base)

    # -- A cor de agora -----------------------------------------------------

    def test_vale_agora_verde_dentro_do_horario(self):
        liberacao = self._liberacao()
        self.assertEqual(liberacao.vale_agora(), "verde")

    def test_vale_agora_amarelo_fora_do_horario(self):
        agora = timezone.localtime()
        liberacao = self._liberacao(
            hora_inicio=(agora - timedelta(hours=5)).time(),
            hora_fim=(agora - timedelta(hours=4)).time(),
        )
        self.assertEqual(liberacao.vale_agora(), "amarelo")

    def test_vale_agora_amarelo_fora_do_dia(self):
        # 16/06/2026 é uma terça-feira: os dias [0, 2, 4] — seg, qua, sex — não
        # incluem a terça, então a liberação não vale agora.
        terca = timezone.make_aware(datetime(2026, 6, 16, 10, 0))
        liberacao = self._liberacao(
            dias_semana=[0, 2, 4], valido_ate=date(2026, 6, 30)
        )
        self.assertEqual(liberacao.vale_agora(terca), "amarelo")

    def test_vale_agora_cinza_vencida(self):
        liberacao = self._liberacao(
            valido_ate=timezone.localdate() - timedelta(days=1)
        )
        self.assertEqual(liberacao.vale_agora(), "cinza")

    def test_vale_agora_cinza_inativa(self):
        liberacao = self._liberacao(ativa=False)
        self.assertEqual(liberacao.vale_agora(), "cinza")

    # -- A busca da portaria ------------------------------------------------

    def test_busca_acha_liberacao_com_cor_e_instrucao(self):
        self._liberacao(
            nome="Maria Diarista",
            instrucao_chegada=InstrucaoChegada.SOBE_SEM_INTERFONAR,
        )
        self.client.force_login(self.porteiro)
        resposta = self.client.get(
            reverse("portaria:buscar_portaria"),
            {"q": "Maria", "condominio": str(self.condominio.pk)},
        )
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Maria Diarista")
        self.assertContains(resposta, "Pode subir sem interfonar")
        self.assertContains(resposta, "eithra-liberacao-verde")

    # -- Código de entrega --------------------------------------------------

    def test_delivery_com_codigo_novo_oferece_guardar(self):
        morador = comunidade_apoio.criar_pessoa_da_comunidade(
            self.condominio, nome="Joana Moradora"
        )
        comunidade_apoio.criar_vinculo_pessoa_unidade(
            self.condominio, morador, self.unidade
        )
        self.client.force_login(self.porteiro)
        resposta = self.client.post(
            reverse("portaria:chegou_encomenda"),
            {
                "condominio": str(self.condominio.pk),
                "unidade": str(self.unidade.pk),
                "transportadora": "Correios",
                "codigo": "4567",
            },
        )
        self.assertEqual(resposta.status_code, 302)
        self.assertIn("guardar_codigo=4567", resposta.url)
        self.assertIn("codigo_pessoa=", resposta.url)

        self.client.post(
            reverse("portaria:guardar_codigo_entrega"),
            {
                "condominio": str(self.condominio.pk),
                "pessoa": str(morador.pk),
                "codigo": "4567",
            },
        )
        morador.refresh_from_db()
        self.assertEqual(morador.codigo_entrega, "4567")

        ficha = self.client.get(
            reverse("portaria:ficha_unidade", args=[self.unidade.pk]),
            {"condominio": str(self.condominio.pk)},
        )
        self.assertContains(ficha, "4567")

    # -- O que a ficha nunca mostra -----------------------------------------

    def test_ficha_nao_mostra_documento_inteiro_nem_observacao_interna(self):
        morador = comunidade_apoio.criar_pessoa_da_comunidade(
            self.condominio,
            nome="Carlos Morador",
            documento="12345678900",
            observacao_interna="Segredo interno da gestao",
        )
        comunidade_apoio.criar_vinculo_pessoa_unidade(
            self.condominio, morador, self.unidade
        )
        self._liberacao(nome="Pedro Prestador", documento_final="1234")
        self.client.force_login(self.porteiro)
        ficha = self.client.get(
            reverse("portaria:ficha_unidade", args=[self.unidade.pk]),
            {"condominio": str(self.condominio.pk)},
        )
        self.assertEqual(ficha.status_code, 200)
        self.assertNotContains(ficha, "12345678900")
        self.assertNotContains(ficha, "Segredo interno da gestao")

    # -- Quem cadastra a liberação ------------------------------------------

    def test_porteiro_nao_cria_liberacao(self):
        self.client.force_login(self.porteiro)
        resposta = self.client.post(
            reverse("comunidade:criar_liberacao", args=[self.unidade.pk]),
            {
                "condominio": str(self.condominio.pk),
                "nome": "Maria Diarista",
                "relacao": RelacaoLiberado.DIARISTA,
            },
        )
        # A portaria não mantém o cadastro de comunidade: quem não enxerga o
        # módulo recebe 404, e quem enxerga sem operar receberia 403.
        self.assertIn(resposta.status_code, (403, 404))
        self.assertFalse(
            LiberacaoPermanente.objects.filter(nome="Maria Diarista").exists()
        )

    def test_sindica_cria_liberacao(self):
        self.client.force_login(self.sindica)
        resposta = self.client.post(
            reverse("comunidade:criar_liberacao", args=[self.unidade.pk]),
            {
                "condominio": str(self.condominio.pk),
                "nome": "Maria Diarista",
                "relacao": RelacaoLiberado.DIARISTA,
                "instrucao_chegada": InstrucaoChegada.SOBE_SEM_INTERFONAR,
                "meio": "email",
            },
        )
        self.assertEqual(resposta.status_code, 302)
        liberacao = LiberacaoPermanente.objects.get(nome="Maria Diarista")
        self.assertEqual(liberacao.unidade, self.unidade)
        self.assertTrue(liberacao.ativa)

    # -- O vencimento no painel ---------------------------------------------

    def test_liberacao_vencendo_gera_linha_no_painel(self):
        hoje = timezone.localdate()
        self._liberacao(nome="Maria Diarista", valido_ate=hoje + timedelta(days=10))
        linhas = precisa_de_voce(self.sindica, self.condominio, hoje)
        self.assertTrue(
            any(
                linha["acao"] == "Renovar" and "liberação" in linha["titulo"].lower()
                for linha in linhas
            )
        )
