"""O modal curto da compra: valor, data e fornecedor à vista; cartão da síndica vira reembolso."""
from datetime import date
from decimal import Decimal

from django.urls import reverse

from apps.estoque.constants import StatusReembolso
from apps.estoque.forms import CompraForm
from apps.estoque.models import Compra
from apps.estoque.tests.apoio import criar_fornecedor
from apps.estoque.tests.test_compra_da_demanda import BaseDeCompraDaDemanda


class ModalCurtoDaCompraTests(BaseDeCompraDaDemanda):
    def _postar(self, **extra):
        fornecedor = criar_fornecedor(self.condominio, "Ferreira Costa")
        dados = {
            "condominio": str(self.condominio.pk),
            "data_compra": date.today().isoformat(),
            "fornecedor": str(fornecedor.pk),
            "observacao": "Placa não desligue",
        }
        dados.update(extra)
        return self.client.post(reverse("compras:criar"), dados)

    def test_valor_vira_uma_linha_de_uso_imediato(self):
        resposta = self._postar(valor_total="1.234,56")
        self.assertEqual(resposta.status_code, 302)
        compra = Compra.objects.get()
        self.assertEqual(compra.itens.count(), 1)
        self.assertEqual(compra.itens.get().valor_total, Decimal("1234.56"))

    def test_cartao_da_sindica_vira_reembolso_pendente(self):
        self._postar(valor_total="89,90", pago_no_meu_cartao="on")
        compra = Compra.objects.get()
        self.assertTrue(compra.precisa_reembolso)
        self.assertEqual(compra.reembolso_para, self.gestao)
        self.assertEqual(compra.status_reembolso, StatusReembolso.PENDENTE)

    def test_sem_valor_continua_rascunho_sem_linhas(self):
        self._postar()
        self.assertEqual(Compra.objects.get().itens.count(), 0)

    def test_valor_aceita_formatos(self):
        for texto, esperado in (("1.234,56", "1234.56"), ("1234.56", "1234.56"), ("R$ 10", "10.00")):
            form = CompraForm(data={"valor_total": texto})
            form.is_valid()
            self.assertEqual(form.cleaned_data.get("valor_total"), Decimal(esperado), texto)

    def test_modal_abre_com_a_data_de_hoje_e_a_origem_em_etiqueta(self):
        demanda = self._demanda()
        resposta = self.client.get(reverse("compras:listagem"), {"demanda": str(demanda.pk)})
        html = resposta.content.decode()
        self.assertIn("Nova compra", html)
        self.assertIn("Para a demanda:", html)
        self.assertIn(date.today().isoformat(), html)
