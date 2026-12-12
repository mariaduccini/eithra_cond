"""A IA local do Inspetor: só o resumo e as perguntas — nunca a decisão.

O que se trava aqui é o contrato de contenção e de segurança: só os achados
abertos entram no pedido, e só o essencial deles — chave, ficha, gravidade,
título e motivo, sem pessoa, sem unidade, sem telefone, sem valor. A chave que a
IA inventar é descartada; uma data ou uma quantidade de dias que não está nos
achados faz o resumo ser recusado; e falha, Ollama desligado ou resposta
ilegível terminam em ``erro_ia`` sem quebrar nada. Nada aqui fala com a rede: o
transporte é substituído.
"""
import json
from unittest.mock import patch

from django.test import TestCase

from apps.condominios.constants import Papel
from apps.core import llm
from apps.inspecao import ia, servicos
from apps.inspecao.models import AchadoInspecao, SituacaoAchado
from apps.inspecao.tests.apoio import (
    BackupJaVerificadoMixin,
    criar_condominio,
    criar_pessoa,
    criar_tipo_documento,
    criar_vinculo,
)

# O caminho do transporte que a IA usa — substituído em todos os testes.
TRANSPORTE = "apps.inspecao.ia.llm.pedir_json_para"


def _json_do_pedido(pedido: str):
    """O JSON de achados que foi enviado à IA, lido de volta para o teste."""
    return json.loads(pedido[pedido.index("[") : pedido.rindex("]") + 1])


class BaseDaIA(BackupJaVerificadoMixin, TestCase):
    """Um condomínio com um achado aberto e a inspeção do momento."""

    def setUp(self):
        self.registrar_backup_verificado()
        self.condominio = criar_condominio()
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, Papel.SINDICA)
        # Um achado garantido: o tipo existe e não há documento dele.
        criar_tipo_documento(self.condominio, "AVCB")
        self.inspecao = servicos.inspecionar(self.condominio)
        self.achado = AchadoInspecao.objects.get(condominio=self.condominio)

    def resumir(self, resposta, *, efeito=None):
        """Roda o resumo com o transporte substituído pela resposta informada."""
        if efeito is not None:
            contexto = patch(TRANSPORTE, side_effect=efeito)
        else:
            contexto = patch(TRANSPORTE, return_value=resposta)
        with contexto as transporte:
            inspecao = ia.resumir_com_ia(self.inspecao)
        return inspecao, transporte


class ResumoValidoTests(BaseDaIA):
    """Uma resposta boa grava o resumo, a ordem e as perguntas."""

    def test_json_valido_grava_resumo_e_ordem(self):
        resposta = {
            "resumo": "Há um documento obrigatório em falta.",
            "ordem": [self.achado.chave],
            "perguntas": ["A documentação está em dia?"],
        }

        inspecao, _ = self.resumir(resposta)

        self.assertEqual(inspecao.resumo_ia, "Há um documento obrigatório em falta.")
        self.assertEqual(inspecao.ordem_ia, [self.achado.chave])
        self.assertEqual(inspecao.perguntas_ia, ["A documentação está em dia?"])
        self.assertEqual(inspecao.erro_ia, "")

    def test_chave_inventada_e_descartada(self):
        resposta = {
            "resumo": "Há um documento obrigatório em falta.",
            "ordem": [self.achado.chave, "inventada:sem_documento:x:999"],
            "perguntas": [],
        }

        inspecao, _ = self.resumir(resposta)

        self.assertEqual(inspecao.ordem_ia, [self.achado.chave])

    def test_perguntas_ficam_no_maximo_cinco(self):
        resposta = {
            "resumo": "Há um documento obrigatório em falta.",
            "ordem": [],
            "perguntas": [f"Pergunta {numero}?" for numero in range(7)],
        }

        inspecao, _ = self.resumir(resposta)

        self.assertEqual(len(inspecao.perguntas_ia), ia.MAXIMO_DE_PERGUNTAS)


class RecusaDoResumoTestes(BaseDaIA):
    """Data ou quantidade de dias inventada faz o resumo ser recusado."""

    def test_data_inventada_recusa_o_resumo(self):
        resposta = {
            "resumo": "O laudo venceu em 01/01/2030.",
            "ordem": [],
            "perguntas": [],
        }

        inspecao, _ = self.resumir(resposta)

        self.assertEqual(inspecao.resumo_ia, "")
        self.assertTrue(inspecao.erro_ia)

    def test_quantidade_de_dias_inventada_recusa_o_resumo(self):
        resposta = {
            "resumo": "A demanda está parada há 400 dias.",
            "ordem": [],
            "perguntas": [],
        }

        inspecao, _ = self.resumir(resposta)

        self.assertEqual(inspecao.resumo_ia, "")
        self.assertTrue(inspecao.erro_ia)


class FalhaDaIA(BaseDaIA):
    """Serviço desligado ou fora do prazo termina em ``erro_ia``, sem quebrar."""

    def test_falha_nao_quebra_nem_grava_resumo(self):
        inspecao, _ = self.resumir(None)

        self.assertEqual(inspecao.resumo_ia, "")
        self.assertTrue(inspecao.erro_ia)
        # A inspeção continua válida, com o achado que as regras acharam.
        self.assertTrue(
            AchadoInspecao.objects.filter(
                condominio=self.condominio, situacao=SituacaoAchado.ABERTO
            ).exists()
        )


class RecusaComMotivoTests(BaseDaIA):
    """A recusa do serviço aparece com o motivo, em vez da frase genérica."""

    def test_recusa_do_servico_mostra_o_motivo(self):
        def recusa(**_kwargs):
            raise llm.RecusaDaLeitura(404, "model 'gemma3:4b' not found")

        inspecao, _ = self.resumir(None, efeito=recusa)

        self.assertEqual(inspecao.resumo_ia, "")
        self.assertIn("gemma3:4b", inspecao.erro_ia)
        self.assertIn("404", inspecao.erro_ia)

    def test_o_inspetor_pede_o_motivo_da_recusa(self):
        _, transporte = self.resumir(
            {"resumo": "Há um documento em falta.", "ordem": [], "perguntas": []}
        )

        self.assertTrue(transporte.call_args.kwargs["detalhar_recusa"])


class ConteudoDoPedidoTests(BaseDaIA):
    """O que sai para a IA: só o essencial do achado, nada de pessoa."""

    def test_o_pedido_leva_apenas_os_campos_do_achado(self):
        resposta = {"resumo": "Há um documento em falta.", "ordem": [], "perguntas": []}

        _, transporte = self.resumir(resposta)

        pedido = transporte.call_args.kwargs["pedido"]
        enviados = _json_do_pedido(pedido)
        self.assertEqual(len(enviados), 1)
        self.assertEqual(
            set(enviados[0]),
            {"chave", "ficha", "gravidade", "titulo", "motivo"},
        )


class SemAchadosTests(BackupJaVerificadoMixin, TestCase):
    """Sem achado aberto, a IA nem é chamada."""

    def setUp(self):
        self.registrar_backup_verificado()

    def test_sem_achados_nao_chama_a_ia(self):
        condominio = criar_condominio()
        inspecao = servicos.inspecionar(condominio)

        with patch(TRANSPORTE) as transporte:
            ia.resumir_com_ia(inspecao)

        transporte.assert_not_called()
