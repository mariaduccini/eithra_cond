"""O pagamento do balanço ligado ao que ele pagou.

O balancete traz o pagamento; o vínculo é a ponte que faltava entre a linha e o
serviço — manutenção, demanda, entrega de projeto ou item de ata. Aqui se trava
o que o vínculo promete: exatamente um alvo, a soma atribuída que não passa da
linha, o custo da manutenção calculado dos balanços, a releitura que leva o
vínculo para a versão nova, a sugestão que reconhece o fornecedor e não oferece
tributo, e a migração dos pagamentos de ata.

Todos os dados são genéricos: Condomínio A, pessoas de teste e uma linha de
serralheiro. Nenhum arquivo ou valor real entra aqui.
"""
import datetime
import importlib
from decimal import Decimal

from django.apps import apps as registro_de_apps
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.balancos import vinculos as dominio
from apps.balancos.constants import StatusBalanco
from apps.balancos.models import OrigemVinculo, VinculoDePagamento

# O balanço confirmado e as suas linhas vivem no apoio: os testes de cada app
# tocado usam o mesmo material, sem uma segunda cópia.
from apps.balancos.tests.apoio import (
    criar_balanco_confirmado as _criar_balanco,
    criar_pessoa,
    criar_vinculo,
    id_da_linha as _id_da_linha,
    linha_de_despesa as _despesa,
)
from apps.cadastros.models import Fornecedor
from apps.condominios.constants import Papel
from apps.condominios.models import Condominio
from apps.demandas.models import Demanda
from apps.manutencoes.services import criar_manutencao

OUTUBRO = datetime.date(2026, 10, 1)


class BaseDeVinculosTests(TestCase):
    """Condomínio, síndica e o cenário mínimo, sem rede nem arquivo real."""

    def setUp(self):
        self.condominio = Condominio.objects.create(nome="Condomínio A")
        self.sindica = criar_pessoa("sindica@exemplo.com.br", "Síndica Teste")
        criar_vinculo(self.sindica, self.condominio, Papel.SINDICA)


class ExatamenteUmAlvoTests(BaseDeVinculosTests):
    """O vínculo liga a linha a exatamente um alvo — nem nenhum, nem dois."""

    def setUp(self):
        super().setUp()
        self.balanco = _criar_balanco(
            self.condominio,
            self.sindica,
            _despesa("Serviço de Serralheiro - Gilmar da Silva", "1800.00"),
        )
        self.demanda = Demanda.objects.create(
            condominio=self.condominio, criado_por=self.sindica, titulo="Demanda"
        )
        self.manutencao = criar_manutencao(
            condominio=self.condominio,
            criado_por=self.sindica,
            titulo="Manutenção",
        )

    def _base(self):
        return {
            "balanco": self.balanco,
            "linha_id": "linha-1",
            "descricao": "Serviço de Serralheiro - Gilmar da Silva",
            "valor": Decimal("1800.00"),
            "competencia": OUTUBRO,
            "usuario": self.sindica,
        }

    def test_sem_alvo_e_recusado(self):
        with self.assertRaises(ValidationError):
            dominio.criar_vinculo(**self._base())

    def test_dois_alvos_sao_recusados(self):
        with self.assertRaises(ValidationError):
            dominio.criar_vinculo(
                **self._base(),
                manutencao=self.manutencao,
                demanda=self.demanda,
            )

    def test_um_alvo_e_aceito(self):
        vinculo = dominio.criar_vinculo(**self._base(), manutencao=self.manutencao)
        self.assertEqual(vinculo.manutencao_id, self.manutencao.pk)
        self.assertEqual(vinculo.tipo_alvo, "manutencao")
        self.assertEqual(vinculo.origem, OrigemVinculo.MANUAL)
        # Sem valor atribuído, o vínculo vale o valor cheio da linha.
        self.assertEqual(vinculo.definido, Decimal("1800.00"))

    def test_o_banco_recusa_vinculo_sem_alvo(self):
        """A regra vale no banco, e não só na validação de tela."""
        with self.assertRaises(IntegrityError), transaction.atomic():
            VinculoDePagamento.objects.create(
                balanco=self.balanco,
                linha_id="linha-2",
                descricao="Serviço",
                valor=Decimal("100.00"),
                competencia=OUTUBRO,
            )


class SomaAtribuidaTests(BaseDeVinculosTests):
    """Uma linha pode se dividir entre alvos, mas a soma não passa do valor dela."""

    def setUp(self):
        super().setUp()
        self.balanco = _criar_balanco(
            self.condominio,
            self.sindica,
            _despesa("Serviço avulso", "100.00"),
        )
        self.manutencao_a = criar_manutencao(
            condominio=self.condominio, criado_por=self.sindica, titulo="Manutenção A"
        )
        self.manutencao_b = criar_manutencao(
            condominio=self.condominio, criado_por=self.sindica, titulo="Manutenção B"
        )

    def _vinculo(self, alvo, atribuido):
        return dominio.criar_vinculo(
            balanco=self.balanco,
            linha_id="linha-1",
            descricao="Serviço avulso",
            valor=Decimal("100.00"),
            valor_atribuido=Decimal(atribuido),
            competencia=OUTUBRO,
            manutencao=alvo,
            usuario=self.sindica,
        )

    def test_soma_dentro_do_valor_e_aceita(self):
        self._vinculo(self.manutencao_a, "60.00")
        self._vinculo(self.manutencao_b, "40.00")
        self.assertEqual(
            sum(
                v.definido for v in VinculoDePagamento.objects.filter(balanco=self.balanco)
            ),
            Decimal("100.00"),
        )

    def test_soma_acima_do_valor_e_recusada(self):
        self._vinculo(self.manutencao_a, "60.00")
        with self.assertRaises(ValidationError):
            self._vinculo(self.manutencao_b, "50.00")


class CustoDaManutencaoTests(BaseDeVinculosTests):
    """O "Pago" da manutenção é a soma dos vínculos, lida dos balanços."""

    def test_pago_e_a_soma_dos_vinculos(self):
        balanco = _criar_balanco(
            self.condominio,
            self.sindica,
            _despesa("Peça da bomba", "800.00"),
            _despesa("Mão de obra hidráulica", "200.00"),
        )
        manutencao = criar_manutencao(
            condominio=self.condominio, criado_por=self.sindica, titulo="Troca da bomba"
        )
        dominio.criar_vinculo(
            balanco=balanco,
            linha_id=_id_da_linha(balanco, "Peça da bomba"),
            descricao="Peça da bomba",
            valor=Decimal("800.00"),
            competencia=OUTUBRO,
            manutencao=manutencao,
            usuario=self.sindica,
        )
        dominio.criar_vinculo(
            balanco=balanco,
            linha_id=_id_da_linha(balanco, "Mão de obra hidráulica"),
            descricao="Mão de obra hidráulica",
            valor=Decimal("200.00"),
            competencia=OUTUBRO,
            manutencao=manutencao,
            usuario=self.sindica,
        )

        self.assertEqual(dominio.pago_da_manutencao(manutencao), Decimal("1000.00"))

    def test_sem_vinculo_o_pago_e_zero(self):
        manutencao = criar_manutencao(
            condominio=self.condominio, criado_por=self.sindica, titulo="Sem pagamento"
        )
        self.assertEqual(dominio.pago_da_manutencao(manutencao), Decimal("0.00"))


class DemandaSemDuplaContagemTests(BaseDeVinculosTests):
    """O pagamento liga a um ou a outro: a demanda não conta o da manutenção."""

    def test_pagamento_na_manutencao_nao_conta_na_demanda(self):
        balanco = _criar_balanco(
            self.condominio, self.sindica, _despesa("Serviço", "500.00")
        )
        demanda = Demanda.objects.create(
            condominio=self.condominio, criado_por=self.sindica, titulo="Demanda"
        )
        manutencao = criar_manutencao(
            condominio=self.condominio,
            criado_por=self.sindica,
            titulo="Manutenção da demanda",
            demanda_origem=demanda,
        )
        dominio.criar_vinculo(
            balanco=balanco,
            linha_id=_id_da_linha(balanco, "Serviço"),
            descricao="Serviço",
            valor=Decimal("500.00"),
            competencia=OUTUBRO,
            manutencao=manutencao,
            usuario=self.sindica,
        )

        # O dinheiro está na manutenção e não é contado de novo na demanda.
        self.assertEqual(dominio.pago_da_manutencao(manutencao), Decimal("500.00"))
        self.assertEqual(dominio.pago_da_demanda(demanda), Decimal("0.00"))

    def test_pagamento_ligado_direto_a_demanda(self):
        balanco = _criar_balanco(
            self.condominio, self.sindica, _despesa("Serviço", "300.00")
        )
        demanda = Demanda.objects.create(
            condominio=self.condominio, criado_por=self.sindica, titulo="Demanda"
        )
        dominio.criar_vinculo(
            balanco=balanco,
            linha_id=_id_da_linha(balanco, "Serviço"),
            descricao="Serviço",
            valor=Decimal("300.00"),
            competencia=OUTUBRO,
            demanda=demanda,
            usuario=self.sindica,
        )
        self.assertEqual(dominio.pago_da_demanda(demanda), Decimal("300.00"))


class ReleituraLevaVinculoTests(BaseDeVinculosTests):
    """A releitura não perde o vínculo: ele viaja para a versão nova pelo mesmo
    critério das correções — descrição normalizada e valor."""

    def _vinculo_na_versao(self, balanco):
        return dominio.criar_vinculo(
            balanco=balanco,
            linha_id=_id_da_linha(balanco, "Serviço de Serralheiro - Gilmar da Silva"),
            descricao="Serviço de Serralheiro - Gilmar da Silva",
            valor=Decimal("1800.00"),
            competencia=OUTUBRO,
            manutencao=criar_manutencao(
                condominio=self.condominio,
                criado_por=self.sindica,
                titulo="Manutenção",
            ),
            usuario=self.sindica,
        )

    def test_leva_o_vinculo_para_a_versao_nova(self):
        from apps.balancos.services import _levar_vinculos

        anterior = _criar_balanco(
            self.condominio,
            self.sindica,
            _despesa("Serviço de Serralheiro - Gilmar da Silva", "1800.00"),
        )
        vinculo = self._vinculo_na_versao(anterior)
        # Na releitura real, a versão anterior sai de vigor antes de a nova
        # entrar: só um balanço em vigor por competência.
        anterior.status = StatusBalanco.SUBSTITUIDO
        anterior.save(update_fields=["status", "atualizado_em"])
        novo = _criar_balanco(
            self.condominio,
            self.sindica,
            _despesa("Serviço de Serralheiro - Gilmar da Silva", "1800.00"),
            versao=2,
        )

        _levar_vinculos(anterior, novo)

        vinculo.refresh_from_db()
        self.assertEqual(vinculo.balanco_id, novo.pk)
        self.assertEqual(vinculo.linha_id, _id_da_linha(novo, "Serviço de Serralheiro - Gilmar da Silva"))
        self.assertEqual(vinculo.aviso, "")

    def test_linha_sumida_fica_sinalizada(self):
        from apps.balancos.services import _levar_vinculos

        anterior = _criar_balanco(
            self.condominio,
            self.sindica,
            _despesa("Serviço de Serralheiro - Gilmar da Silva", "1800.00"),
        )
        vinculo = self._vinculo_na_versao(anterior)
        # A versão nova não tem mais a linha: o vínculo permanece, com o aviso.
        anterior.status = StatusBalanco.SUBSTITUIDO
        anterior.save(update_fields=["status", "atualizado_em"])
        novo = _criar_balanco(
            self.condominio,
            self.sindica,
            _despesa("Outro serviço", "1800.00"),
            versao=2,
        )

        _levar_vinculos(anterior, novo)

        vinculo.refresh_from_db()
        self.assertEqual(vinculo.balanco_id, novo.pk)
        self.assertIn("não encontrada", vinculo.aviso)
        self.assertIn(str(novo.versao), vinculo.aviso)


class SugestaoTests(BaseDeVinculosTests):
    """A sugestão reconhece o fornecedor e nunca oferece o que não se liga."""

    def test_encontra_o_fornecedor_pelo_texto_da_linha(self):
        fornecedor = Fornecedor.objects.create(
            condominio=self.condominio, nome_razao_social="Gilmar da Silva - Inox"
        )
        manutencao = criar_manutencao(
            condominio=self.condominio,
            criado_por=self.sindica,
            titulo="Serviço de serralheria",
            fornecedor=fornecedor,
            custo_previsto=Decimal("1800.00"),
        )

        sugestoes = dominio.sugerir_alvos(
            self.condominio,
            descricao="Serviço de Serralheiro - Gilmar da Silva",
            valor=Decimal("1800.00"),
            competencia=OUTUBRO,
        )

        self.assertEqual(len(sugestoes), 1)
        self.assertEqual(sugestoes[0]["pk"], manutencao.pk)
        self.assertIn("mesmo fornecedor", sugestoes[0]["motivo"])

    def test_tributo_nao_entra_na_lista_de_sem_destino(self):
        balanco = _criar_balanco(
            self.condominio,
            self.sindica,
            _despesa("IRRF sobre serviços", "180.00"),
            _despesa("Serviço de Serralheiro - Gilmar da Silva", "1800.00"),
        )

        linhas = dominio.pagamentos_sem_destino(self.condominio)

        descricoes = [linha["descricao"] for linha in linhas if linha["balanco_id"] == str(balanco.pk)]
        self.assertIn("Serviço de Serralheiro - Gilmar da Silva", descricoes)
        self.assertNotIn("IRRF sobre serviços", descricoes)

    def test_nao_e_de_nada_tira_a_linha_da_lista(self):
        balanco = _criar_balanco(
            self.condominio, self.sindica, _despesa("Serviço avulso", "100.00")
        )
        linha_id = _id_da_linha(balanco, "Serviço avulso")
        self.assertEqual(len(dominio.pagamentos_sem_destino(self.condominio)), 1)

        dominio.marcar_sem_destino(balanco=balanco, linha_id=linha_id, usuario=self.sindica)
        self.assertEqual(dominio.pagamentos_sem_destino(self.condominio), [])

        dominio.reverter_sem_destino(balanco=balanco, linha_id=linha_id)
        self.assertEqual(len(dominio.pagamentos_sem_destino(self.condominio)), 1)


class MigracaoDePagamentosDeAtaTests(BaseDeVinculosTests):
    """A migração de dados copia o pagamento do item de ata para o vínculo novo."""

    def test_copia_pagamento_de_item_de_ata(self):
        migracao = importlib.import_module(
            "apps.balancos.migrations.0006_vinculos_de_pagamentos_de_atas"
        )

        from apps.governanca.models import Ata, ItemAta, PagamentoItemAta

        balanco = _criar_balanco(
            self.condominio, self.sindica, _despesa("Serviço", "1800.00")
        )
        ata = Ata.objects.create(
            condominio=self.condominio,
            criado_por=self.sindica,
            data=OUTUBRO,
            assunto="Assembleia",
        )
        item = ItemAta.objects.create(
            ata=ata, tipo="financeira", resumo="Aprovar o serviço"
        )
        PagamentoItemAta.objects.create(
            item=item,
            balanco=balanco,
            linha_id="linha-1",
            descricao="Serviço de Serralheiro - Gilmar da Silva",
            valor=Decimal("1800.00"),
            competencia=OUTUBRO,
        )

        migracao.copiar_para_vinculos(registro_de_apps, None)

        vinculo = VinculoDePagamento.objects.get(item_ata=item)
        self.assertEqual(vinculo.balanco_id, balanco.pk)
        self.assertEqual(vinculo.descricao_normalizada, "servico de serralheiro gilmar da silva")
        self.assertEqual(vinculo.valor, Decimal("1800.00"))
        self.assertEqual(vinculo.origem, OrigemVinculo.MANUAL)
