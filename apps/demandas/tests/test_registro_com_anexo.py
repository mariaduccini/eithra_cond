"""A foto e o arquivo no mesmo gesto que registra a demanda.

O rodapé do "Registrar demanda" oferece a câmera e o clipe, e o que for escolhido
viaja no mesmo envio que cria a demanda: as provas e a demanda nascem juntas, na
mesma transação. Se um arquivo for recusado, nada fica — nem a demanda, nem o
objeto no bucket —, e o modal continua aberto com o relato.

Nenhum teste fala com armazenamento nem com IA de verdade: o provider é trocado
por um storage em memória e a leitura local da foto fica desligada.
"""
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.demandas.models import Demanda, EvidenciaDemanda
from apps.demandas.tests.apoio import (
    StorageDeMentira,
    arquivo_qualquer,
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
    jpg,
    pdf,
)

RELATO = "A lâmpada do corredor do bloco B está queimada."


class BaseDoRegistroComAnexo(TestCase):
    """A gestão registra; o storage é em memória e a IA local fica desligada."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

        self.provider = StorageDeMentira()
        storage = patch(
            "apps.demandas.evidencias.obter_provider", return_value=self.provider
        )
        self.patch_do_storage = storage.start()
        self.addCleanup(storage.stop)

        leitura = patch(
            "apps.demandas.evidencias.leitura_foto.ler_e_guardar",
            return_value=False,
        )
        self.patch_da_leitura = leitura.start()
        self.addCleanup(leitura.stop)

    def _registrar(self, *arquivos, **extra):
        """A confirmação final: o mesmo envio que cria a demanda leva as provas."""
        dados = {
            "condominio": str(self.condominio.pk),
            "relato": RELATO,
            "titulo": RELATO,
            "evidencias": list(arquivos),
        }
        dados.update(extra)
        return self.client.post(reverse("demandas:criar"), dados)


class RegistroComAnexoTests(BaseDoRegistroComAnexo):
    """A demanda e as provas entram juntas — ou não entra nada."""

    def test_foto_e_pdf_gravam_a_demanda_e_os_dois_anexos(self):
        resposta = self._registrar(jpg(), pdf())

        self.assertEqual(resposta.status_code, 302)
        demanda = Demanda.objects.get()
        self.assertEqual(demanda.descricao, RELATO)

        evidencias = EvidenciaDemanda.objects.filter(demanda=demanda)
        self.assertEqual(evidencias.count(), 2)
        self.assertEqual(
            sorted(evidencia.mime_type for evidencia in evidencias),
            ["application/pdf", "image/jpeg"],
        )
        # Os dois chegaram ao bucket: nenhuma prova ficou só no banco.
        self.assertEqual(len(self.provider.objetos), 2)

    def test_registrar_sem_arquivo_continua_funcionando(self):
        resposta = self._registrar()

        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(Demanda.objects.count(), 1)
        self.assertEqual(EvidenciaDemanda.objects.count(), 0)

    def test_arquivo_recusado_nao_cria_a_demanda_e_mantem_o_relato(self):
        resposta = self._registrar(arquivo_qualquer())

        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(Demanda.objects.count(), 0)
        self.assertEqual(EvidenciaDemanda.objects.count(), 0)
        # Nada subiu para o bucket: a recusa não deixa objeto sem dono.
        self.assertEqual(self.provider.objetos, {})

        # O modal continua aberto, na revisão, com o relato à frente.
        self.assertEqual(resposta.context["modal_aberto"], "criar")
        self.assertEqual(resposta.context["registro_etapa"], "revisao")
        self.assertContains(resposta, RELATO, status_code=400)


class MoradorNaoRegistraTests(TestCase):
    """Quem não responde pelo condomínio não registra — nem descobre a porta."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.morador = criar_pessoa("morador@exemplo.test", "Moradora")
        criar_vinculo(cls.morador, cls.condominio, papel=Papel.MORADOR)

    def setUp(self):
        self.client.force_login(self.morador)

    def test_morador_recebe_404_ao_registrar(self):
        resposta = self.client.post(
            reverse("demandas:criar"),
            {
                "condominio": str(self.condominio.pk),
                "relato": RELATO,
                "titulo": RELATO,
            },
        )

        self.assertEqual(resposta.status_code, 404)
        self.assertEqual(Demanda.objects.count(), 0)
