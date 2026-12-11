"""A etiqueta lida pela pessoa: nome limpo, unidade pelo morador e complemento.

O caso que originou isto é real: o OCR leu "DESTINATARIO Mara Femanda DuccImi
13/11/2026 B CORREDOR" e a sugestão veio vazia — o nome levou a data e a
logística junto, e a etiqueta de triagem não trazia o número do apartamento.
Aqui se prende o que a leitura determinística passou a fazer: cortar o nome no
primeiro token que não é nome, casar palavra a palavra apesar do erro do OCR,
propor a unidade do morador quando o número não foi lido, ler o complemento
colado e reconhecer a transportadora pelas marcas de triagem. Nada grava.
"""
from unittest.mock import patch

from django.test import TestCase

from apps.comunidade.constants import TipoVinculoPessoaUnidade
from apps.comunidade.tests import apoio as comunidade_apoio
from apps.demandas.tests.apoio import criar_condominio
from apps.portaria import etiqueta

# O caso real, com o resto da triagem que veio na etiqueta.
TEXTO_DO_CASO_REAL = (
    "DESTINATARIO Mara Femanda DuccImi 13/11/2026 B CORREDOR\n"
    "Hub_BA_Salvador\n"
    "GAIOLA\n"
    "Parada"
)


class BaseDaEtiqueta(TestCase):
    """Um condomínio com a unidade 902 e a moradora Maria Fernanda Duccini."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.unidade = comunidade_apoio.criar_unidade(
            self.condominio, identificador="902"
        )
        self.moradora = comunidade_apoio.criar_pessoa_da_comunidade(
            self.condominio, nome="Maria Fernanda Duccini"
        )
        comunidade_apoio.criar_vinculo_pessoa_unidade(
            self.condominio,
            self.moradora,
            self.unidade,
            tipo_vinculo=TipoVinculoPessoaUnidade.MORADOR,
        )

    def _ler(self, texto):
        with patch("apps.portaria.etiqueta._texto_da_foto", return_value=texto):
            return etiqueta.ler_etiqueta(b"foto", self.condominio)

    def _unidade_1502(self):
        return comunidade_apoio.criar_unidade(self.condominio, identificador="1502")


class NomeTests(BaseDaEtiqueta):
    """O nome sai limpo e casa com quem mora, apesar do erro do OCR."""

    def test_caso_real_casa_com_a_moradora_e_propoe_a_unidade(self):
        dados = self._ler(TEXTO_DO_CASO_REAL)

        self.assertEqual(dados["pessoa_id"], str(self.moradora.pk))
        self.assertEqual(dados["nome"], "Maria Fernanda Duccini")
        # O número não foi lido: a unidade vem do vínculo, e por isso a
        # confiança fica média — a etiqueta não disse o apartamento.
        self.assertEqual(dados["unidade_id"], str(self.unidade.pk))
        self.assertEqual(dados["confianca"], "media")

    def test_nome_sem_cadastro_fica_so_com_o_nome(self):
        dados = self._ler("DESTINATARIO: Joaquim Pereira")

        self.assertEqual(dados["pessoa_id"], "")
        self.assertEqual(dados["nome"], "Joaquim Pereira")
        self.assertEqual(dados["unidade_id"], "")

    def test_dois_homonimos_voltam_como_opcoes(self):
        outra_unidade = comunidade_apoio.criar_unidade(
            self.condominio, identificador="903"
        )
        homonima = comunidade_apoio.criar_pessoa_da_comunidade(
            self.condominio, nome="Maria Fernanda Duccini"
        )
        comunidade_apoio.criar_vinculo_pessoa_unidade(
            self.condominio,
            homonima,
            outra_unidade,
            tipo_vinculo=TipoVinculoPessoaUnidade.MORADOR,
        )

        dados = self._ler(TEXTO_DO_CASO_REAL)

        # Duas pessoas casam: o Eithra não escolhe — devolve as opções para o
        # porteiro tocar.
        self.assertEqual(dados["pessoa_id"], "")
        self.assertEqual(len(dados["opcoes"]), 2)
        self.assertEqual(
            {opcao["pessoa_id"] for opcao in dados["opcoes"]},
            {str(self.moradora.pk), str(homonima.pk)},
        )


class ComplementoTests(BaseDaEtiqueta):
    """O apartamento sem rótulo de sempre: "Complemento: 1502" e "AP1502"."""

    def test_complemento_com_rotulo_acha_a_unidade(self):
        unidade = self._unidade_1502()

        dados = self._ler("DESTINATARIO: João Souza\nComplemento: 1502")

        self.assertEqual(dados["unidade_id"], str(unidade.pk))

    def test_apartamento_colado_acha_a_unidade(self):
        unidade = self._unidade_1502()

        dados = self._ler("DESTINATARIO: João Souza\nAP1502")

        self.assertEqual(dados["unidade_id"], str(unidade.pk))


class TransportadoraTests(BaseDaEtiqueta):
    """A transportadora pelas marcas de triagem da etiqueta."""

    def test_spx_vira_shopee(self):
        dados = self._ler("DESTINATARIO: Maria Fernanda Duccini\nAPTO 902\nSPX")

        self.assertEqual(dados["transportadora"], "Shopee")

    def test_hub_sem_marca_deixa_a_transportadora_vazia(self):
        dados = self._ler(TEXTO_DO_CASO_REAL)

        self.assertEqual(dados["transportadora"], "")
