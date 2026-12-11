"""Orçamentos na ocorrência do plano preventivo, e as próximas datas coerentes.

O orçamento é da vez, não do plano: pedir orçamentos abre a ocorrência da vez
seguinte, e escolher grava o prestador e o custo nela — nunca no plano, salvo
quando a gestão marca "usar nas próximas vezes". Este teste prova o caminho
inteiro: abrir uma vez só, escolher na ocorrência, o prestador da última vez e
o ajuste das próximas datas que ficaram no passado.

Nada aqui chama serviço pago: a leitura da proposta é por regras, e a IA fica
desligada pelo override.
"""
import io
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.tests.apoio import criar_fornecedor
from apps.condominios.constants import Papel
from apps.governanca import services
from apps.governanca.constants import SituacaoProposta
from apps.governanca.models import PropostaFornecedor
from apps.governanca.propostas_tela import bloco_da_manutencao
from apps.manutencoes.models import Manutencao, PlanoPreventivo
from apps.manutencoes.services import gerar_ocorrencia_preventiva
from apps.manutencoes.tests.apoio import (
    criar_condominio,
    criar_demanda,
    criar_pessoa,
    criar_vinculo,
)
from apps.manutencoes.views import _plano_para_tela

# Um CNPJ de teste com os dois verificadores corretos.
CNPJ_VALIDO = "11.222.333/0001-81"

# A leitura generativa não entra nestes testes: sem chave, o serviço não sai
# para a rede.
SEM_IA = dict(EITHRA_LLM_API_KEY="", EITHRA_LLM_MODEL="")


@override_settings(**SEM_IA)
class BaseDeOrcamentos(TestCase):
    """Um condomínio com a Administradora e a gestão que opera a tela."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")

        self.administradora = criar_pessoa(
            "administradora@exemplo.test", "Administradora"
        )
        criar_vinculo(self.administradora, self.condominio, papel=Papel.ADMINISTRADORA)

        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)

        self.client.force_login(self.gestao)

    def _dados(self, **campos):
        base = {
            "condominio": str(self.condominio.pk),
            "titulo": "Revisão anual do reservatório",
            "frequencia": "todo_mes",
            "proxima_data_prevista": "2026-12-01",
        }
        base.update(campos)
        return base

    def _plano(self, **campos):
        resposta = self.client.post(
            reverse("manutencoes:criar_plano"), self._dados(**campos)
        )
        self.assertEqual(resposta.status_code, 302)
        return PlanoPreventivo.objects.get()

    def _mover_a_proxima(self, plano, dias):
        """Empurra a próxima data sem passar pelo formulário."""
        alvo = timezone.localdate() + timedelta(days=dias)
        PlanoPreventivo.objects.filter(pk=plano.pk).update(proxima_data_prevista=alvo)
        plano.refresh_from_db()
        return plano

    def _registrar(self, *, nome, cnpj, valor, manutencao):
        texto = (
            f"{nome}\n"
            + (f"CNPJ {cnpj}\n" if cnpj else "")
            + f"Troca do rolamento 2 UN R$ {valor}\n"
            f"VALOR TOTAL R$ {valor}\n"
        )
        return services.registrar_proposta(
            condominio=self.condominio,
            criado_por=self.gestao,
            texto=texto,
            manutencao=manutencao,
        )


class PedirOrcamentosTests(BaseDeOrcamentos):
    """Pedir orçamentos abre a ocorrência da vez seguinte — uma única vez."""

    def test_pedir_orcamentos_gera_a_ocorrencia_uma_vez(self):
        plano = self._plano()
        url = reverse("manutencoes:pedir_orcamentos_do_plano", args=[plano.pk])

        resposta = self.client.post(url)

        self.assertEqual(resposta.status_code, 302)
        ocorrencia = Manutencao.objects.get(plano_preventivo=plano)
        self.assertEqual(
            resposta.url,
            reverse("manutencoes:detalhe", args=[ocorrencia.pk]) + "#orcamentos",
        )
        # O segundo toque não cria outra vez: a ocorrência aberta responde.
        self.client.post(url)
        self.assertEqual(
            Manutencao.objects.filter(plano_preventivo=plano).count(), 1
        )

    def test_anexar_escolher_grava_na_ocorrencia(self):
        plano = self._plano()
        ocorrencia = gerar_ocorrencia_preventiva(plano=plano, usuario=self.gestao)
        fornecedor = criar_fornecedor(
            self.condominio,
            nome_razao_social="Elevadores Silva Ltda.",
            documento="11222333000181",
        )
        barata = self._registrar(
            nome="Elevadores Silva Ltda.", cnpj=CNPJ_VALIDO, valor="900,00",
            manutencao=ocorrencia,
        )
        self._registrar(
            nome="Pinturas Alfa Ltda.", cnpj="", valor="1.200,00",
            manutencao=ocorrencia,
        )

        services.escolher_proposta(proposta=barata, usuario=self.gestao)

        ocorrencia.refresh_from_db()
        plano.refresh_from_db()
        self.assertEqual(ocorrencia.fornecedor_id, fornecedor.pk)
        self.assertEqual(ocorrencia.custo_previsto, Decimal("900.00"))
        # Sem o toggle, o plano continua sem prestador — o orçamento é da vez.
        self.assertIsNone(plano.fornecedor_id)

    def test_usar_nas_proximas_grava_tambem_no_plano(self):
        plano = self._plano()
        ocorrencia = gerar_ocorrencia_preventiva(plano=plano, usuario=self.gestao)
        fornecedor = criar_fornecedor(
            self.condominio,
            nome_razao_social="Elevadores Silva Ltda.",
            documento="11222333000181",
        )
        escolhida = self._registrar(
            nome="Elevadores Silva Ltda.", cnpj=CNPJ_VALIDO, valor="900,00",
            manutencao=ocorrencia,
        )

        services.escolher_proposta(
            proposta=escolhida, usuario=self.gestao, usar_nas_proximas=True
        )

        plano.refresh_from_db()
        self.assertEqual(plano.fornecedor_id, fornecedor.pk)

    def test_ocorrencia_seguinte_lembra_o_prestador_da_ultima_vez(self):
        plano = self._plano()
        primeira = gerar_ocorrencia_preventiva(plano=plano, usuario=self.gestao)
        escolhida = self._registrar(
            nome="Elevadores Silva Ltda.", cnpj=CNPJ_VALIDO, valor="900,00",
            manutencao=primeira,
        )
        services.escolher_proposta(proposta=escolhida, usuario=self.gestao)

        segunda = gerar_ocorrencia_preventiva(plano=plano, usuario=self.gestao)

        bloco = bloco_da_manutencao(SimpleNamespace(user=self.gestao), segunda)
        self.assertIn("Da última vez", bloco["da_ultima_vez"])
        self.assertIn("Elevadores Silva Ltda.", bloco["da_ultima_vez"])

    def test_proposta_nao_responde_a_dois_destinos(self):
        plano = self._plano()
        ocorrencia = gerar_ocorrencia_preventiva(plano=plano, usuario=self.gestao)
        demanda = criar_demanda(self.condominio, self.gestao)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PropostaFornecedor.objects.create(
                    condominio=self.condominio,
                    demanda=demanda,
                    manutencao=ocorrencia,
                    fornecedor_nome="Dois destinos",
                    situacao=SituacaoProposta.RECEBIDA,
                    criado_por=self.gestao,
                )


class ListaDePlanosTests(BaseDeOrcamentos):
    """A lista oferece pedir orçamentos só quando a vez se aproxima."""

    def test_pedir_orcamentos_so_com_a_proxima_a_menos_de_30_dias(self):
        plano = self._plano()

        self._mover_a_proxima(plano, 20)
        self.assertTrue(_plano_para_tela(plano)["pedir_orcamentos"])

        self._mover_a_proxima(plano, 40)
        self.assertFalse(_plano_para_tela(plano)["pedir_orcamentos"])

    def test_lista_nao_tem_mais_o_chip_de_conferencia(self):
        self._plano()

        resposta = self.client.get(reverse("manutencoes:planos"))

        self.assertEqual(resposta.status_code, 200)
        self.assertNotIn("Definir itens de conferência", resposta.content.decode())


class AjustarProximasTests(BaseDeOrcamentos):
    """O comando tira do passado a próxima data dos planos ativos."""

    def test_simulacao_nao_grava_e_gravar_deixa_no_futuro(self):
        plano = self._plano()
        self._mover_a_proxima(plano, -10)
        atrasada = plano.proxima_data_prevista

        call_command("ajustar_proximas_dos_planos", stdout=io.StringIO())
        plano.refresh_from_db()
        self.assertEqual(plano.proxima_data_prevista, atrasada)

        call_command(
            "ajustar_proximas_dos_planos", "--gravar", stdout=io.StringIO()
        )
        plano.refresh_from_db()
        self.assertGreaterEqual(plano.proxima_data_prevista, timezone.localdate())
