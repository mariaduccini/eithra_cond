"""A foto lida pela IA local: sugestão de legenda, etapa e comparação.

Anexar uma foto já basta para guardar a prova. O passo seguinte é dizer o que
ela mostra e sugerir a legenda e a etapa para a pessoa só confirmar — e, quando
o equipamento tem foto de referência, comparar o estado atual com ela.

Estes testes prendem o contrato: a leitura é sempre sugerida, nunca decidida. O
cliente da IA é simulado (nada de rede, nada de serviço externo); a foto vive no
storage em memória. O que se verifica é o que as Manutenções fazem com a
sugestão, não o que o modelo responderia.
"""
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.core.tests.apoio import StorageDeMentira
from apps.manutencoes.constants import ContextoEvidencia
from apps.manutencoes.evidencias import adicionar_evidencia
from apps.manutencoes.models import EvidenciaManutencao
from apps.manutencoes.services import criar_manutencao
from apps.manutencoes.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
    jpg,
)

TITULO = "Trocar o selo mecânico da bomba"

# Um JSON válido, como o modelo de visão devolveria.
LEITURA_VALIDA = {
    "descricao": "Bomba com vazamento no selo mecânico",
    "etapa": "durante",
    "problemas_visiveis": ["vazamento no selo"],
    "parece_com_referencia": "sim",
    "observacao_referencia": "",
}


@override_settings(
    EITHRA_INSPETOR_BASE_URL="http://127.0.0.1:11434/v1",
    EITHRA_INSPETOR_MODEL="modelo-de-teste",
    EITHRA_INSPETOR_API_KEY="",
)
class BaseDoAnexoGuiado(TestCase):
    """Uma gestão ligada ao condomínio e um storage em memória no lugar do bucket.

    O endereço do Inspetor aponta para a própria máquina — sem IA de verdade —
    porque a configuração de teste zera o endereço real. O cliente da IA é
    trocado por um simulado em cada teste, então nenhuma chamada de rede
    acontece; o que se prende é o que as Manutenções fazem com a resposta.
    """

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

        self.provider = StorageDeMentira()
        patcher = patch(
            "apps.manutencoes.evidencias.obter_provider", return_value=self.provider
        )
        self.patch_do_storage = patcher.start()
        self.addCleanup(patcher.stop)

    def _manutencao(self, **campos):
        base = {
            "condominio": self.condominio,
            "criado_por": self.gestao,
            "titulo": TITULO,
        }
        base.update(campos)
        return criar_manutencao(**base)

    def _anexar(self, leitura=None, *, manutencao=None):
        """Anexa uma foto com a leitura da IA simulada.

        O cliente local é trocado por um que devolve o JSON pedido — ou ``None``,
        que é como o transporte responde quando a IA demora além do prazo.
        """
        with patch(
            "apps.core.leitura_foto.llm.pedir_json_para", return_value=leitura
        ):
            return adicionar_evidencia(
                manutencao=manutencao or self._manutencao(),
                arquivo=jpg(),
                usuario=self.gestao,
                contexto=ContextoEvidencia.GERAL,
            )


class LeituraDaFotoTests(BaseDoAnexoGuiado):
    """O que a IA devolve vira sugestão guardada e mostrada na tela."""

    def test_json_valido_grava_leitura_e_mostra_a_sugestao(self):
        evidencia = self._anexar(LEITURA_VALIDA)
        evidencia.refresh_from_db()
        self.assertEqual(evidencia.leitura_ia["etapa"], "durante")
        self.assertEqual(
            evidencia.leitura_ia["descricao"], "Bomba com vazamento no selo mecânico"
        )

        resposta = self.client.get(
            reverse("manutencoes:detalhe", args=[evidencia.manutencao_id])
        )
        self.assertContains(resposta, "Bomba com vazamento no selo mecânico")

    @override_settings(EITHRA_INSPETOR_BASE_URL="https://api.externa.invalido/v1")
    def test_endereco_nao_local_nao_chama_a_ia(self):
        # Endereço que não é a própria máquina nem a rede local: a foto não sai
        # daqui. A evidência entra normalmente, só sem leitura.
        with patch("apps.core.leitura_foto.llm.pedir_json_para") as cliente:
            evidencia = adicionar_evidencia(
                manutencao=self._manutencao(),
                arquivo=jpg(),
                usuario=self.gestao,
                contexto=ContextoEvidencia.GERAL,
            )
        cliente.assert_not_called()
        self.assertIsNone(evidencia.leitura_ia)

    def test_timeout_salva_a_evidencia_e_deixa_pendente_para_o_comando(self):
        # O transporte devolve ``None`` quando a IA estoura o prazo: a prova
        # continua salva e a leitura fica pendente para o comando do Agendador.
        evidencia = self._anexar(None)
        evidencia.refresh_from_db()
        self.assertIsNone(evidencia.leitura_ia)
        self.assertIn(
            evidencia,
            EvidenciaManutencao.objects.filter(
                leitura_ia__isnull=True, mime_type__startswith="image/"
            ),
        )

        with patch(
            "apps.core.leitura_foto.llm.pedir_json_para", return_value=LEITURA_VALIDA
        ):
            call_command("ler_fotos_pendentes")
        evidencia.refresh_from_db()
        self.assertIsNotNone(evidencia.leitura_ia)

    def test_descricao_com_pessoa_ou_placa_e_descartada(self):
        leitura = dict(LEITURA_VALIDA, descricao="Pessoa ao lado do carro, placa ABC1234")
        evidencia = self._anexar(leitura)
        evidencia.refresh_from_db()
        self.assertEqual(evidencia.leitura_ia["descricao"], "")


class AjusteDaSugestaoTests(BaseDoAnexoGuiado):
    """A pessoa confirma ou corrige a sugestão; a IA nunca grava sozinha."""

    def test_aceitar_legenda_grava_a_legenda(self):
        evidencia = self._anexar(LEITURA_VALIDA)
        resposta = self.client.post(
            reverse(
                "manutencoes:ajustar_evidencia",
                args=[evidencia.manutencao_id, evidencia.pk],
            ),
            {"legenda": "Vazamento no selo mecânico"},
        )
        self.assertEqual(resposta.status_code, 302)
        evidencia.refresh_from_db()
        self.assertEqual(evidencia.legenda, "Vazamento no selo mecânico")

    def test_diferente_da_referencia_aparece_quando_nao(self):
        leitura = dict(
            LEITURA_VALIDA,
            descricao="Selo gasto e sem a tampa",
            etapa="depois",
            parece_com_referencia="nao",
            observacao_referencia="A referência mostra a tampa no lugar",
        )
        evidencia = self._anexar(leitura)
        resposta = self.client.get(
            reverse("manutencoes:detalhe", args=[evidencia.manutencao_id])
        )
        self.assertContains(resposta, "Diferente da referência")
        self.assertContains(resposta, "A referência mostra a tampa no lugar")


class ConclusaoSemFotoDoDepoisTests(BaseDoAnexoGuiado):
    """Sem foto lida como "depois", o modal lembra — sem bloquear a conclusão."""

    def test_concluir_sem_foto_do_depois_mostra_o_chip(self):
        manutencao = self._manutencao()
        resposta = self.client.get(
            reverse("manutencoes:detalhe", args=[manutencao.pk])
        )
        self.assertContains(resposta, "foto do depois")

    def test_concluir_com_foto_do_depois_nao_mostra_o_chip(self):
        manutencao = self._manutencao()
        self._anexar(dict(LEITURA_VALIDA, etapa="depois"), manutencao=manutencao)
        resposta = self.client.get(
            reverse("manutencoes:detalhe", args=[manutencao.pk])
        )
        self.assertNotContains(resposta, "foto do depois")
