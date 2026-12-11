"""Testes do "Pergunte ao prédio" respondendo pelos documentos do acervo.

Os trechos vêm das pranchas e dos laudos (ficha + texto lido), dos itens de ata
(só o resumo, já mascarado) e das regras da convenção. A resposta em frase é
pedida à IA local; sem ela, o próprio sistema devolve os trechos. Nada aqui
chama a IA de verdade, e nenhum dado pessoal de morador aparece nos trechos.
"""
from datetime import date
from unittest import mock

from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.core import memoria
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo
from apps.governanca.constants import DisciplinaTecnica, TipoAta, TipoItemAta
from apps.governanca.models import Ata, ItemAta
from apps.governanca.tests.apoio import (
    criar_documento,
    criar_local_do,
    criar_tipo_documento,
)

TITULO_DO_PPCI = "PPCI 08/15 · Playground"


class BaseDosDocumentosTests(TestCase):
    """Um prédio com a prancha do PPCI, o laudo do SPDA e as atas do reajuste."""

    def setUp(self):
        self.condominio = criar_condominio()
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        memoria.invalidar(self.condominio)

        # A prancha do PPCI, no playground, com o texto que a leitura alcançou.
        self.playground = criar_local_do(
            self.condominio, self.gestao, nome="Playground"
        )
        tipo = criar_tipo_documento(self.condominio)
        self.ppci = criar_documento(
            self.condominio,
            self.gestao,
            titulo=TITULO_DO_PPCI,
            tipo_documento=tipo,
            disciplina=DisciplinaTecnica.INCENDIO,
            prancha="08/15",
            ficha="PPCI · prancha 08/15, playground.",
            texto_extraido="Legenda: CENTRAL DE ALARME junto à guarita, acionador manual.",
        )
        self.ppci.locais.set([self.playground])

        # O laudo do SPDA, na cobertura.
        self.spda = criar_documento(
            self.condominio,
            self.gestao,
            titulo="Laudo do SPDA",
            tipo_documento=tipo,
            disciplina=DisciplinaTecnica.SPDA,
            prancha="SPDA-01",
            texto_extraido="Sistema de para-raios Franklin na cobertura, com aterramento.",
        )

        # O reajuste: a decisão vigente e a versão antiga, substituída.
        ata_2025 = Ata.objects.create(
            condominio=self.condominio,
            tipo=TipoAta.AGO,
            data=date(2025, 8, 20),
            assunto="Reajuste da taxa",
            criado_por=self.gestao,
        )
        ItemAta.objects.create(
            ata=ata_2025,
            numero=1,
            tipo=TipoItemAta.DECISAO,
            resumo="Reajuste de 10,5% aprovado",
        )
        self.ata_antiga = Ata.objects.create(
            condominio=self.condominio,
            tipo=TipoAta.AGO,
            data=date(2024, 8, 20),
            assunto="Reajuste da taxa",
            criado_por=self.gestao,
        )
        ItemAta.objects.create(
            ata=self.ata_antiga,
            numero=1,
            tipo=TipoItemAta.DECISAO,
            resumo="Reajuste de 8%",
            situacao="substituido",
        )

        # Um item com dado pessoal: só o resumo mascarado entra nos trechos.
        ata_pessoal = Ata.objects.create(
            condominio=self.condominio,
            tipo=TipoAta.AGO,
            data=date(2025, 9, 1),
            assunto="Reclamação de morador",
            criado_por=self.gestao,
        )
        ItemAta.objects.create(
            ata=ata_pessoal,
            numero=1,
            tipo=TipoItemAta.DECISAO,
            resumo="Apto 302 Fulano de Tal reclamou, CPF 123.456.789-09",
        )


class BuscaNosDocumentosTests(BaseDosDocumentosTests):
    """A busca acha o trecho certo pelo termo da pergunta."""

    def test_a_prancha_do_ppci_responde_onde_fica_o_alarme(self):
        achados = memoria.buscar(self.condominio, "onde fica a central de alarme")
        self.assertTrue(achados)
        self.assertEqual(achados[0]["fonte_id"], str(self.ppci.pk))

    def test_o_laudo_do_spda_e_encontrado(self):
        for pergunta in ("o que diz o laudo de spda", "para raios"):
            with self.subTest(pergunta=pergunta):
                achados = memoria.buscar(self.condominio, pergunta)
                self.assertIn(
                    str(self.spda.pk), [t["fonte_id"] for t in achados]
                )

    def test_reajuste_traz_as_duas_atas_e_a_antiga_marcada(self):
        achados = memoria.buscar(self.condominio, "reajuste")
        ids = [t["fonte_id"] for t in achados]
        self.assertIn(str(self.ata_antiga.pk), ids)
        antiga = next(t for t in achados if t["fonte_id"] == str(self.ata_antiga.pk))
        self.assertFalse(antiga["vigente"])

    def test_nenhum_trecho_traz_dado_pessoal(self):
        texto = " ".join(
            t["trecho"] for t in memoria.trechos_do_condominio(self.condominio)
        )
        self.assertNotIn("Fulano", texto)
        self.assertNotIn("302", texto)
        self.assertNotIn("123.456.789-09", texto)


class RespostaDosDocumentosTests(BaseDosDocumentosTests):
    """A frase é da IA local; sem ela, o sistema devolve os trechos."""

    def test_o_pedido_a_ia_leva_os_trechos_numerados_sem_dado_pessoal(self):
        with mock.patch("apps.governanca.importacao.ia_ligada", return_value=True):
            with mock.patch(
                "apps.core.llm.pedir_json_para",
                return_value={"resposta": "Fica junto à guarita.", "usados": [1]},
            ) as pedir:
                memoria.responder(self.condominio, "onde fica a central de alarme")
        pedido = pedir.call_args.kwargs["pedido"]
        self.assertIn("[1]", pedido)
        self.assertNotIn("Fulano", pedido)

    def test_usados_fora_do_intervalo_e_ignorado(self):
        with mock.patch("apps.governanca.importacao.ia_ligada", return_value=True):
            with mock.patch(
                "apps.core.llm.pedir_json_para",
                return_value={"resposta": "Ok.", "usados": [1, 99]},
            ):
                resultado = memoria.responder(
                    self.condominio, "onde fica a central de alarme"
                )
        self.assertEqual([f["numero"] for f in resultado["fontes"]], [1])

    def test_sem_ia_devolve_os_trechos(self):
        with mock.patch("apps.governanca.importacao.ia_ligada", return_value=False):
            resultado = memoria.responder(
                self.condominio, "onde fica a central de alarme"
            )
        self.assertTrue(resultado["resposta"].startswith("Encontrei isto nos documentos"))

    def test_pergunta_sem_termo_nao_encontra(self):
        with mock.patch("apps.governanca.importacao.ia_ligada", return_value=False):
            resultado = memoria.responder(self.condominio, "onde fica a?")
        self.assertTrue(resultado["resposta"].startswith("Não encontrei"))


class TelaDoPredioTests(BaseDosDocumentosTests):
    """A pergunta na tela do prédio: quem entra responde e vê o destaque."""

    def test_a_sindica_ve_a_resposta_e_o_destaque(self):
        self.client.force_login(self.gestao)
        with mock.patch("apps.governanca.importacao.ia_ligada", return_value=False):
            resposta = self.client.get(
                reverse("core:predio"), {"pergunta": "central de alarme"}
            )
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, 'data-destaque="playground"')
        self.assertContains(resposta, TITULO_DO_PPCI)

    def test_operacional_nao_ve_a_resposta(self):
        operacional = criar_pessoa("operacao@exemplo.test", "Operação")
        criar_vinculo(operacional, self.condominio, papel=Papel.OPERACIONAL)
        self.client.force_login(operacional)
        with mock.patch("apps.governanca.importacao.ia_ligada", return_value=False):
            resposta = self.client.get(
                reverse("core:predio"), {"pergunta": "central de alarme"}
            )
        self.assertEqual(resposta.status_code, 403)
