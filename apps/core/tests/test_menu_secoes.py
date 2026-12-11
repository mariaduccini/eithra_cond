"""O menu em seções: cada item agrupado pela pergunta de quem abre o sistema.

O menu deixou de ser uma lista de itens soltos. Agora cada item de topo
pertence a uma seção com título — o que se toca no dia a dia, o prédio, os
materiais, a administração e a configuração —, e o título só sai quando existe
ao menos um item visível para quem está vendo. Estes testes travam o desenho:
a ordem das seções para a síndica, o sumiço dos itens antigos, o destaque que
não mistura os dois grupos de governança e as seções que o operacional não
recebe.
"""
from types import SimpleNamespace

from django.test import RequestFactory, TestCase

from apps.accounts.models import User
from apps.condominios.constants import Papel
from apps.core.context_processors import navigation
from apps.portaria.tests.apoio import criar_condominio, criar_vinculo


def _navegacao(usuario, view_name="core:home", **consulta):
    """A navegação que o contexto entregaria nesta tela, para esta pessoa."""
    pedido = RequestFactory().get("/", consulta)
    pedido.user = usuario
    pedido.resolver_match = SimpleNamespace(view_name=view_name)
    return navigation(pedido)["navigation"]


def _por_label(navegacao):
    return {item["label"]: item for item in navegacao}


class SecoesDaSindicaTests(TestCase):
    """A síndica enxerga o menu inteiro, na ordem das perguntas."""

    def setUp(self):
        self.condominio = criar_condominio()
        self.sindica = User.objects.create_user(
            email="sindica@exemplo.test",
            password="senha-forte-123",
            full_name="Síndica",
        )
        criar_vinculo(self.sindica, self.condominio, papel=Papel.SINDICA)

    def test_a_sindica_ve_as_cinco_secoes_na_ordem(self):
        navegacao = _navegacao(self.sindica)
        secoes = [item["secao"] for item in navegacao if item.get("mostra_secao")]
        self.assertEqual(
            secoes,
            ["DIA A DIA", "PRÉDIO", "MATERIAIS", "ADMINISTRAÇÃO", "CONFIGURAÇÃO"],
        )

    def test_os_itens_antigos_deixaram_de_existir(self):
        """Não há mais item de topo "Governança", "Gestão" nem "Contagem".

        "Manutenções" também saiu: o serviço mora dentro da demanda que o pediu,
        e a lista dele continua alcançável pelo endereço.
        """
        navegacao = _navegacao(self.sindica)
        labels = [item["label"] for item in navegacao]
        for antigo in ("Governança", "Gestão", "Contagem do estoque", "Manutenções"):
            with self.subTest(item=antigo):
                self.assertNotIn(antigo, labels)
        self.assertIn("Obras", labels)

    def test_editar_contrato_acende_so_contratos_e_garantias(self):
        navegacao = _por_label(_navegacao(self.sindica, "governanca:editar_contrato"))
        self.assertTrue(navegacao["Contratos e garantias"]["ativo"])
        self.assertFalse(navegacao["Assembleias e regras"]["ativo"])

    def test_editar_ata_acende_so_assembleias_e_regras(self):
        navegacao = _por_label(_navegacao(self.sindica, "governanca:conferir_ata"))
        self.assertTrue(navegacao["Assembleias e regras"]["ativo"])
        self.assertFalse(navegacao["Contratos e garantias"]["ativo"])


class SecoesRestritasTests(TestCase):
    """Quem só conduz o dia a dia não recebe as seções de gestão."""

    def setUp(self):
        self.condominio = criar_condominio()
        self.operacao = User.objects.create_user(
            email="operacao@exemplo.test",
            password="senha-forte-123",
            full_name="Operação",
        )
        criar_vinculo(self.operacao, self.condominio, papel=Papel.OPERACIONAL)

    def test_nao_recebe_administracao_materiais_nem_configuracao(self):
        navegacao = _navegacao(self.operacao)
        secoes = {item["secao"] for item in navegacao if item.get("mostra_secao")}
        for proibida in ("ADMINISTRAÇÃO", "MATERIAIS", "CONFIGURAÇÃO"):
            with self.subTest(secao=proibida):
                self.assertNotIn(proibida, secoes)


class AcervoTecnicoNoPredioTests(TestCase):
    """A prancha do prédio mora em PRÉDIO, não na administração.

    Quem procura o desenho da G2 olha no prédio. O item abre a mesma tela de
    documentos, mas na aba do acervo, e só acende nesse recorte — a tela inteira
    continua sendo de Contratos e garantias. O operacional enxerga o item; o
    morador nunca.
    """

    def setUp(self):
        self.condominio = criar_condominio()
        self.sindica = self._pessoa("sindica@exemplo.test", "Síndica", Papel.SINDICA)
        self.operacao = self._pessoa(
            "operacao@exemplo.test", "Operação", Papel.OPERACIONAL
        )
        self.morador = self._pessoa("morador@exemplo.test", "Morador", Papel.MORADOR)

    def _pessoa(self, email, nome, papel):
        usuario = User.objects.create_user(
            email=email, password="senha-forte-123", full_name=nome
        )
        criar_vinculo(usuario, self.condominio, papel=papel)
        return usuario

    def test_sindica_e_operacional_veem_o_acervo_no_predio(self):
        for usuario in (self.sindica, self.operacao):
            with self.subTest(pessoa=usuario.full_name):
                navegacao = _por_label(_navegacao(usuario))
                self.assertIn("Acervo técnico", navegacao)
                self.assertEqual(navegacao["Acervo técnico"]["secao"], "PRÉDIO")

    def test_morador_nao_ve_o_acervo(self):
        navegacao = _por_label(_navegacao(self.morador))
        self.assertNotIn("Acervo técnico", navegacao)

    def test_a_aba_do_acervo_acende_so_o_acervo(self):
        navegacao = _por_label(
            _navegacao(self.sindica, "governanca:documentos", aba="acervo")
        )
        self.assertTrue(navegacao["Acervo técnico"]["ativo"])
        self.assertFalse(navegacao["Contratos e garantias"]["ativo"])

    def test_documentos_sem_aba_acende_so_contratos_e_garantias(self):
        navegacao = _por_label(_navegacao(self.sindica, "governanca:documentos"))
        self.assertFalse(navegacao["Acervo técnico"]["ativo"])
        self.assertTrue(navegacao["Contratos e garantias"]["ativo"])


class MeuDiaForaDoMenuTests(TestCase):
    """A tela "Meu dia" continua existindo, mas saiu do menu.

    Quem abria o sistema pela lista não a encontra mais ali — nem a síndica,
    que teria acesso, nem a operação. A tela segue acessível pelo endereço.
    """

    def setUp(self):
        self.condominio = criar_condominio()
        self.sindica = User.objects.create_user(
            email="sindica@exemplo.test",
            password="senha-forte-123",
            full_name="Síndica",
        )
        criar_vinculo(self.sindica, self.condominio, papel=Papel.SINDICA)
        self.operacao = User.objects.create_user(
            email="operacao@exemplo.test",
            password="senha-forte-123",
            full_name="Operação",
        )
        criar_vinculo(self.operacao, self.condominio, papel=Papel.OPERACIONAL)

    def test_sindica_e_operacional_nao_tem_meu_dia_no_menu(self):
        for usuario in (self.sindica, self.operacao):
            with self.subTest(pessoa=usuario.full_name):
                labels = [item["label"] for item in _navegacao(usuario)]
                self.assertNotIn("Meu dia", labels)

