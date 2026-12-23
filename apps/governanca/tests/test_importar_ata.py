"""A ata que chega em arquivo e é lida antes de a síndica gravar.

A leitura acontece em duas camadas: as regras sempre rodam — acham o tipo, a
data, os presentes e os itens numerados, com valor, parcelas e competência — e
a IA local só entra quando o endereço é local. Um compromisso atravessa as
duas: a IA nunca inventa número. Valor, parcelas e data só valem se o mesmo
número aparecer literalmente no texto; senão ficam vazios e viram chip âmbar na
conferência.

Os dados são sintéticos: Condomínio Aurora, texto de ata escrito à mão, sem PDF
real e sem nome de morador. A IA é simulada — nenhum teste chama serviço pago
nem sai para a rede.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
    entrar_como,
)
from apps.condominios.constants import Papel
from apps.core.tests.apoio import StorageDeMentira, pdf
from apps.governanca import importacao, services
from apps.governanca import views as governanca_views
from apps.governanca.constants import (
    SITUACOES_EM_ACOMPANHAMENTO,
    SituacaoImportacaoAta,
    SituacaoItemAta,
    TipoAta,
    TipoItemAta,
)
from apps.governanca.models import Ata, ImportacaoAta, ItemAta

# Uma ata de assembleia escrita à mão: título, data, presentes e três itens
# numerados. Nada de nomes reais — o condomínio e os valores são de teste.
TEXTO = (
    "Ata da Assembleia Geral Extraordinária do Condomínio Aurora\n"
    "realizada em 06/11/2025, às 19 horas, na portaria.\n"
    "Presentes 8 condôminos.\n"
    "\n"
    "1) Aprovar a reforma da piscina no valor de R$ 25.405,33, em 10 parcelas, "
    "a partir de novembro de 2025.\n"
    "2) Aprovar o orçamento de pintura da fachada.\n"
    "3) Fica proibido o uso da churrasqueira após as 22 horas.\n"
)


def _importacao(condominio, autor, leitura):
    """Um rascunho de importação pronto para a conferência."""
    return services.registrar_importacao(
        condominio=condominio,
        criado_por=autor,
        leitura=leitura,
        nome_do_arquivo="ata.pdf",
    )


class RegrasDaAtaTests(TestCase):
    """As regras sozinhas já leem o essencial de uma ata comum."""

    def test_regras_acham_tipo_data_presentes_e_tres_itens(self):
        leitura = importacao.ler_por_regras(TEXTO)
        self.assertEqual(leitura.tipo, TipoAta.AGE)
        self.assertEqual(leitura.data, date(2025, 11, 6))
        self.assertEqual(leitura.presentes, 8)
        self.assertEqual(len(leitura.itens), 3)
        self.assertEqual(leitura.itens[0].tipo, TipoItemAta.FINANCEIRA)
        self.assertEqual(leitura.itens[0].valor_aprovado, Decimal("25405.33"))
        self.assertEqual(leitura.itens[0].parcelas, 10)
        self.assertEqual(leitura.itens[0].primeira_competencia, date(2025, 11, 1))
        self.assertEqual(leitura.itens[1].tipo, TipoItemAta.DECISAO)
        self.assertEqual(leitura.itens[2].tipo, TipoItemAta.REGRA)


class IALocalTests(TestCase):
    """A camada de IA só roda local e nunca inventa número."""

    def test_endereco_nao_local_nao_chama_a_ia(self):
        with patch("apps.governanca.importacao.llm.pedir_json_para") as pedir:
            leitura = importacao.interpretar(
                TEXTO, base_url="https://api.exemplo.com/v1", modelo="modelo-remoto"
            )
        pedir.assert_not_called()
        self.assertFalse(leitura.usou_ia)
        self.assertEqual(len(leitura.itens), 3)

    def test_valor_da_ia_fora_do_texto_e_descartado_e_vira_chip_ambar(self):
        resposta = {
            "itens": [
                {
                    "tipo": "financeira",
                    "resumo": "Reforma da piscina",
                    "trecho": "reforma da piscina",
                    "parcelas": 10,
                    "valor_aprovado": "999.999,99",  # não está escrito na ata
                }
            ]
        }
        with patch(
            "apps.governanca.importacao.llm.pedir_json_para", return_value=resposta
        ) as pedir:
            leitura = importacao.interpretar(
                TEXTO, base_url="http://localhost:11434/v1", modelo="gemma3:4b"
            )
        pedir.assert_called_once()
        self.assertTrue(leitura.usou_ia)
        item = leitura.itens[0]
        self.assertIsNone(item.valor_aprovado)  # o número inventado não entra
        self.assertEqual(item.parcelas, 10)  # este número está no texto
        tela = governanca_views._item_importado_para_tela(item.como_dicionario(), 0)
        self.assertIn("+ valor", tela["faltando"])


class GravacaoDaImportacaoTests(TestCase):
    """Gravar usa os serviços de sempre e fecha o rascunho."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Aurora")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _dados(self, **campos):
        padrao = {"tipo": TipoAta.AGO, "data": date(2026, 6, 10), "assunto": "Reforma"}
        return {**padrao, **campos}

    def test_ata_duplicada_bloqueia_gravar(self):
        services.criar_ata(
            condominio=self.condominio,
            criado_por=self.gestao,
            dados={"tipo": TipoAta.AGO, "data": date(2026, 3, 10), "assunto": "Antiga"},
        )
        rascunho = _importacao(
            self.condominio, self.gestao, {"tipo": "ago", "data": "2026-03-10"}
        )
        with self.assertRaises(services.ErroDeGovernanca):
            services.gravar_importacao(
                importacao=rascunho,
                usuario=self.gestao,
                dados=self._dados(data=date(2026, 3, 10)),
                itens=[],
            )
        rascunho.refresh_from_db()
        self.assertEqual(rascunho.situacao, SituacaoImportacaoAta.PARA_CONFERIR)
        self.assertEqual(Ata.objects.count(), 1)

    def test_gravar_cria_ata_e_itens_e_marca_a_importacao(self):
        rascunho = _importacao(
            self.condominio, self.gestao, {"tipo": "ago", "data": "2025-11-06"}
        )
        itens = [
            {
                "tipo": TipoItemAta.FINANCEIRA,
                "resumo": "Reforma da piscina",
                "trecho": "reforma da piscina",
                "pagina": 2,
                "pauta_numero": 1,
                "votacao": "unanimidade",
                "valor_aprovado": Decimal("25405.33"),
                "parcelas": 10,
                "primeira_competencia": date(2025, 11, 1),
                "chave_receita": "TAXA EXTRA",
                "fonte": "taxa_extra",
                "rateio": "fracao",
                "ainda_vale": False,
            }
        ]
        ata = services.gravar_importacao(
            importacao=rascunho,
            usuario=self.gestao,
            dados=self._dados(),
            itens=itens,
        )
        self.assertEqual(Ata.objects.count(), 1)
        self.assertEqual(ata.itens.count(), 1)
        item = ata.itens.get()
        self.assertEqual(item.tipo, TipoItemAta.FINANCEIRA)
        self.assertEqual(item.valor_aprovado, Decimal("25405.33"))
        self.assertEqual(item.pagina, 2)
        rascunho.refresh_from_db()
        self.assertEqual(rascunho.situacao, SituacaoImportacaoAta.GRAVADA)

    def test_gravar_pela_tela_recusa_a_duplicada(self):
        services.criar_ata(
            condominio=self.condominio,
            criado_por=self.gestao,
            dados={"tipo": TipoAta.AGO, "data": date(2026, 3, 10), "assunto": "Antiga"},
        )
        rascunho = _importacao(
            self.condominio, self.gestao, {"tipo": "ago", "data": "2026-03-10"}
        )
        resposta = self.client.post(
            reverse("governanca:gravar_importacao", args=[rascunho.pk]),
            {
                "condominio": str(self.condominio.pk),
                "tipo": TipoAta.AGO,
                "data": "2026-03-10",
                "assunto": "Nova",
                "itens": "",
            },
        )
        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(Ata.objects.count(), 1)

    def test_ata_antiga_nasce_concluida_e_entra_na_busca(self):
        rascunho = _importacao(
            self.condominio, self.gestao, {"tipo": "ago", "data": "2019-05-10"}
        )
        ata = services.gravar_importacao(
            importacao=rascunho,
            usuario=self.gestao,
            dados=self._dados(data=date(2019, 5, 10), assunto="Ata antiga"),
            itens=[
                {
                    "tipo": TipoItemAta.DECISAO,
                    "resumo": "Reforma da piscina",
                    "trecho": "reforma da piscina",
                    "ainda_vale": False,
                },
                {
                    "tipo": TipoItemAta.DECISAO,
                    "resumo": "Pintura da fachada",
                    "trecho": "pintura da fachada",
                    "ainda_vale": True,
                },
            ],
        )
        itens = list(ata.itens.order_by("numero"))
        self.assertEqual(itens[0].situacao, SituacaoItemAta.CONCLUIDO)
        self.assertEqual(itens[1].situacao, SituacaoItemAta.ABERTO)
        pendentes = ItemAta.objects.filter(
            ata=ata, situacao__in=SITUACOES_EM_ACOMPANHAMENTO
        )
        self.assertEqual(pendentes.count(), 1)
        self.assertEqual(pendentes.get().resumo, "Pintura da fachada")

        resposta = self.client.get(
            f"{reverse('governanca:atas')}?condominio={self.condominio.pk}&q=piscina"
        )
        self.assertContains(resposta, "piscina")
        self.assertContains(resposta, "10/05/2019")


class ImportarPelaTelaTests(TestCase):
    """A importação pela tela: o arquivo entra, o rascunho nasce para conferir."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Aurora")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)
        self.provider = StorageDeMentira("bucket-documentos")
        patcher = patch(
            "apps.governanca.arquivos.obter_provider", return_value=self.provider
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    @override_settings(EITHRA_INSPETOR_MODEL="")
    def test_importar_le_o_arquivo_e_abre_a_conferencia(self):
        with patch("apps.governanca.importacao.texto_do_arquivo", return_value=TEXTO):
            resposta = self.client.post(
                reverse("governanca:importar_ata"), {"arquivos": pdf("ata.pdf")}
            )
        self.assertEqual(resposta.status_code, 302)
        rascunho = ImportacaoAta.objects.get()
        self.assertEqual(rascunho.situacao, SituacaoImportacaoAta.PARA_CONFERIR)
        self.assertEqual(len(rascunho.leitura["itens"]), 3)


class PermissaoDaImportacaoTests(TestCase):
    """Só quem responde pelo condomínio importa; a supervisão lê, não grava."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Aurora")

    def test_morador_recebe_403(self):
        entrar_como(
            self.client, Papel.MORADOR, self.condominio, email="morador@exemplo.test"
        )
        resposta = self.client.post(reverse("governanca:importar_ata"), {})
        self.assertEqual(resposta.status_code, 403)

    def test_supervisora_le_a_conferencia_mas_nao_importa(self):
        autor = entrar_como(
            self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test"
        )
        rascunho = _importacao(
            self.condominio, autor, {"tipo": "ago", "data": "2025-11-06"}
        )
        entrar_como(
            self.client, Papel.SUPERVISORA, self.condominio, email="super@exemplo.test"
        )
        conferencia = self.client.get(
            reverse("governanca:conferir_importacao", args=[rascunho.pk])
        )
        self.assertEqual(conferencia.status_code, 200)
        importar = self.client.post(reverse("governanca:importar_ata"), {})
        self.assertEqual(importar.status_code, 403)
