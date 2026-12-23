"""Uma demanda em vários lugares: alvos, andamento por lugar e a leitura (2g).

A demanda deixa de ser de um lugar só: "pintar os andares 1º ao 4º" alcança
quatro lugares, e cada um anda por conta própria. Estes testes travam o que
sustenta isso — a multi-seleção do formulário, a lista de alvos do domínio, o
ciclo do ícone que percorre os três estados, a leitura de intervalos de andares
e o prédio contando o que ainda falta em cada nível.
"""
from django.http import QueryDict
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.condominios.models import Condominio
from apps.demandas.constants import StatusAlvo, TipoEventoDemanda
from apps.demandas.derivacao import locais_do_relato
from apps.demandas.forms import DemandaForm, chave_do_lugar, chaves_dos_lugares
from apps.demandas.services import (
    alterar_status_alvo,
    criar_demanda,
    definir_alvos,
    proximo_status_alvo,
)
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_equipamento,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)
from apps.demandas.views import _alvos_para_tela


class ChavesDosLugaresTests(TestCase):
    """A identidade de um lugar na multi-seleção, sem confundir local e equipamento."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()

    def test_local_e_equipamento_tem_chaves_distintas(self):
        local = criar_local(self.condominio, "Garagem")
        equipamento = criar_equipamento(self.condominio, "Elevador")
        self.assertEqual(chave_do_lugar(local), f"local:{local.pk}")
        self.assertEqual(chave_do_lugar(equipamento), f"equipamento:{equipamento.pk}")

    def test_chaves_mantem_a_ordem_e_ignoram_vazio(self):
        a = criar_local(self.condominio, "A")
        b = criar_local(self.condominio, "B")
        self.assertEqual(
            chaves_dos_lugares([a, None, b]),
            [chave_do_lugar(a), chave_do_lugar(b)],
        )


class DemandaFormAlvosTests(TestCase):
    """A multi-seleção de lugares do formulário (§16)."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()

    def _dados(self, **campos):
        data = QueryDict(mutable=True)
        data["condominio"] = str(self.condominio.pk)
        data["titulo"] = campos.pop("titulo", "Pintar os andares")
        for chave, valor in campos.items():
            if isinstance(valor, (list, tuple)):
                data.setlist(chave, valor)
            else:
                data[chave] = valor
        return data

    def _form(self, **campos):
        return DemandaForm(
            self._dados(**campos),
            condominios=Condominio.objects.filter(pk=self.condominio.pk),
        )

    def test_as_escolhas_sao_os_locais_e_equipamentos_do_cadastro(self):
        local = criar_local(self.condominio, "Garagem")
        equipamento = criar_equipamento(self.condominio, "Elevador")
        form = self._form()

        escolhas = dict(form.fields["alvos"].choices)
        self.assertEqual(escolhas[chave_do_lugar(local)], "Garagem")
        self.assertEqual(
            escolhas[chave_do_lugar(equipamento)], "Equipamento: Elevador"
        )

    def test_o_local_simples_vem_primeiro_na_lista(self):
        primeiro = criar_local(self.condominio, "1º andar")
        segundo = criar_local(self.condominio, "2º andar")
        form = self._form(alvos=[chave_do_lugar(segundo)], local_texto="1º andar")

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["alvos"], [primeiro, segundo])

    def test_a_ordem_escolhida_e_preservada_sem_local_simples(self):
        a = criar_local(self.condominio, "1º andar")
        b = criar_local(self.condominio, "2º andar")
        form = self._form(alvos=[chave_do_lugar(a), chave_do_lugar(b)])

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["alvos"], [a, b])

    def test_equipamento_primeiro_nao_repete_o_local_dele(self):
        onde_fica = criar_local(self.condominio, "Casa de bombas")
        bomba = criar_equipamento(self.condominio, "Bomba", local=onde_fica)
        form = self._form(
            alvos=[chave_do_lugar(bomba), chave_do_lugar(onde_fica)],
            equipamento=str(bomba.pk),
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["alvos"], [bomba])

    def test_sem_o_campo_na_tela_a_lista_nao_e_mexida(self):
        form = self._form(titulo="Sem lista de lugares")

        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["alvos"])


class DefinirAlvosTests(TestCase):
    """A lista de lugares do domínio: grava, troca e preserva o andamento."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        cls.a = criar_local(cls.condominio, "1º andar")
        cls.b = criar_local(cls.condominio, "2º andar")
        cls.c = criar_local(cls.condominio, "3º andar")

    def test_criar_com_alvos_grava_a_lista_e_o_primeiro_local(self):
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Pintar",
            alvos=[self.a, self.b],
        )

        self.assertEqual(
            [alvo.local for alvo in demanda.alvos.all()], [self.a, self.b]
        )
        self.assertEqual(demanda.local, self.a)

    def test_trocar_a_lista_preserva_o_andamento_do_que_fica(self):
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Pintar",
            alvos=[self.a, self.b],
        )
        alterar_status_alvo(
            alvo=demanda.alvos.get(local=self.b),
            usuario=self.gestao,
            novo_status=StatusAlvo.FEITO,
        )

        definir_alvos(demanda=demanda, alvos=[self.b, self.c], usuario=self.gestao)

        self.assertEqual(
            [alvo.local for alvo in demanda.alvos.all()], [self.b, self.c]
        )
        self.assertEqual(demanda.alvos.get(local=self.b).status, StatusAlvo.FEITO)
        self.assertEqual(demanda.local, self.b)

    def test_lista_vazia_remove_todos_os_alvos(self):
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Pintar",
            alvos=[self.a, self.b],
        )
        definir_alvos(demanda=demanda, alvos=[], usuario=self.gestao)
        self.assertEqual(demanda.alvos.count(), 0)


class CicloDoAlvoTests(TestCase):
    """O ícone percorre pendente, feito e não precisou — e volta ao começo."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")

    def setUp(self):
        local = criar_local(self.condominio, "1º andar")
        self.demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Pintar",
            alvos=[local],
        )
        self.alvo = self.demanda.alvos.first()

    def test_proximo_status_percorre_os_tres_estados(self):
        self.assertEqual(proximo_status_alvo(StatusAlvo.PENDENTE), StatusAlvo.FEITO)
        self.assertEqual(proximo_status_alvo(StatusAlvo.FEITO), StatusAlvo.NAO_PRECISOU)
        self.assertEqual(proximo_status_alvo(StatusAlvo.NAO_PRECISOU), StatusAlvo.PENDENTE)
        self.assertEqual(proximo_status_alvo("desconhecido"), StatusAlvo.PENDENTE)

    def test_um_toque_avanca_e_registra_no_historico(self):
        evento = alterar_status_alvo(alvo=self.alvo, usuario=self.gestao)

        self.alvo.refresh_from_db()
        self.assertEqual(self.alvo.status, StatusAlvo.FEITO)
        self.assertEqual(evento.tipo_evento, TipoEventoDemanda.ACOMPANHAMENTO)
        self.assertEqual(evento.demanda, self.demanda)

    def test_o_ciclo_inteiro_volta_ao_comeco(self):
        alterar_status_alvo(alvo=self.alvo, usuario=self.gestao)
        alterar_status_alvo(alvo=self.alvo, usuario=self.gestao)
        alterar_status_alvo(alvo=self.alvo, usuario=self.gestao)

        self.alvo.refresh_from_db()
        self.assertEqual(self.alvo.status, StatusAlvo.PENDENTE)

    def test_para_o_mesmo_status_nao_registra(self):
        evento = alterar_status_alvo(
            alvo=self.alvo, usuario=self.gestao, novo_status=StatusAlvo.PENDENTE
        )
        self.assertIsNone(evento)


class MudarStatusAlvoViewTests(TestCase):
    """O POST que avança um lugar, e a recusa do GET (§21, §23)."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)
        primeiro = criar_local(self.condominio, "1º andar")
        segundo = criar_local(self.condominio, "2º andar")
        self.demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Pintar",
            alvos=[primeiro, segundo],
        )
        self.alvo = self.demanda.alvos.get(local=primeiro)

    def test_post_avanca_o_lugar_e_volta_ao_detalhe(self):
        resposta = self.client.post(
            reverse(
                "demandas:mudar_status_alvo",
                args=[self.demanda.pk, self.alvo.pk],
            )
        )

        self.assertRedirects(
            resposta, reverse("demandas:detalhe", args=[self.demanda.pk])
        )
        self.alvo.refresh_from_db()
        self.assertEqual(self.alvo.status, StatusAlvo.FEITO)

    def test_get_nao_muda_nada(self):
        resposta = self.client.get(
            reverse(
                "demandas:mudar_status_alvo",
                args=[self.demanda.pk, self.alvo.pk],
            )
        )
        self.assertEqual(resposta.status_code, 405)


class AlvosParaTelaTests(TestCase):
    """O que a lista de lugares do detalhe mostra, por estado."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        cls.a = criar_local(cls.condominio, "1º andar")
        cls.b = criar_local(cls.condominio, "2º andar")
        cls.demanda = criar_demanda(
            condominio=cls.condominio,
            criado_por=cls.gestao,
            titulo="Pintar",
            alvos=[cls.a, cls.b],
        )
        alterar_status_alvo(
            alvo=cls.demanda.alvos.get(local=cls.b),
            usuario=cls.gestao,
            novo_status=StatusAlvo.FEITO,
        )

    def test_icone_e_tom_seguem_o_status(self):
        tela = _alvos_para_tela(self.demanda)

        self.assertEqual([item["rotulo"] for item in tela], ["1º andar", "2º andar"])
        self.assertEqual(tela[0]["icone"], "bx-circle")
        self.assertTrue(tela[0]["pendente"])
        self.assertEqual(tela[1]["icone"], "bx-check-circle")
        self.assertFalse(tela[1]["pendente"])


class LocaisDoRelatoTests(TestCase):
    """A leitura de listas e intervalos de andares no relato."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.locais = {
            numero: criar_local(cls.condominio, f"{numero}º andar")
            for numero in range(1, 5)
        }

    def test_intervalo_expande_em_ordem(self):
        lugares = locais_do_relato("Pintar os andares 1º ao 4º", self.condominio)
        self.assertEqual(
            lugares,
            [self.locais[1], self.locais[2], self.locais[3], self.locais[4]],
        )

    def test_lista_de_ordinais_vira_a_lista_de_lugares(self):
        lugares = locais_do_relato("Pintar os 1º e 3º andares", self.condominio)
        self.assertEqual(lugares, [self.locais[1], self.locais[3]])

    def test_sem_a_palavra_andar_nenhum_numero_e_andar(self):
        self.assertEqual(
            locais_do_relato("Chamar 1 ao 4 moradores", self.condominio), []
        )

    def test_lugar_unico_continua_valendo(self):
        garagem = criar_local(self.condominio, "Garagem")
        self.assertEqual(
            locais_do_relato("Vazamento na garagem", self.condominio), [garagem]
        )

    def test_sem_lugar_a_lista_e_vazia(self):
        self.assertEqual(locais_do_relato("O elevador parou", self.condominio), [])


class AndaresDaFalaRealTests(TestCase):
    """A leitura do relato como a síndica fala, e não como o cadastro escreve.

    O caso que motivou isto — "trocar a válvula de pressão no 2 e no 10 andar" —
    não produzia lugar nenhum: a fala real não traz o ordinal depois de todo
    número. A leitura reconhece lista, intervalo, "todos os andares", garagens e
    o andar por extenso, sem que quantidade, preço ou unidade virem andar.
    """

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.andares = {
            numero: criar_local(cls.condominio, f"{numero}º andar")
            for numero in range(1, 17)
        }
        cls.garagens = {
            numero: criar_local(cls.condominio, f"G{numero}")
            for numero in range(1, 5)
        }

    def _lidos(self, texto):
        return locais_do_relato(texto, self.condominio)

    def test_numero_solto_ligado_a_palavra_andar(self):
        self.assertEqual(
            self._lidos("trocar a válvula de pressão no 2 e no 10 andar"),
            [self.andares[2], self.andares[10]],
        )

    def test_andar_por_extenso(self):
        self.assertEqual(
            self._lidos("trocar a válvula no segundo e décimo andar"),
            [self.andares[2], self.andares[10]],
        )

    def test_lista_de_ordinais(self):
        self.assertEqual(
            self._lidos("trocar a válvula no 2º e 10º andar"),
            [self.andares[2], self.andares[10]],
        )

    def test_intervalo_sem_ordinal(self):
        self.assertEqual(
            self._lidos("pintar do 1 ao 8 andar"),
            [self.andares[numero] for numero in range(1, 9)],
        )

    def test_todos_os_andares(self):
        self.assertEqual(
            self._lidos("revisar a válvula de todos os andares"),
            [self.andares[numero] for numero in range(1, 17)],
        )

    def test_todas_as_garagens(self):
        self.assertEqual(
            self._lidos("limpar todas as garagens"),
            [self.garagens[numero] for numero in range(1, 5)],
        )

    def test_garagens_nomeadas(self):
        self.assertEqual(
            self._lidos("limpar a G1 e a G3"),
            [self.garagens[1], self.garagens[3]],
        )

    def test_quantidade_de_pessoas_nao_vira_andar(self):
        self.assertEqual(
            self._lidos("2 ou 3 pessoas no 5 andar"), [self.andares[5]]
        )

    def test_unidade_nao_vira_andar(self):
        self.assertEqual(
            self._lidos("apto 1002 no 3 andar"), [self.andares[3]]
        )

    def test_final_da_unidade_nao_vira_andar(self):
        # "1002" não pode emprestar o "02" (ou o "2") para virar o 2º andar.
        self.assertEqual(
            self._lidos("vazamento no apto 1002, 10 andar"), [self.andares[10]]
        )

    def test_valor_em_dinheiro_nao_vira_andar(self):
        self.assertEqual(
            self._lidos("orçamento de R$ 10 no 4 andar"), [self.andares[4]]
        )

    def test_sem_lugar_a_lista_e_vazia(self):
        self.assertEqual(self._lidos("o elevador parou"), [])

    def test_o_alvo_leva_o_equipamento_do_proprio_andar(self):
        valvula2 = criar_equipamento(
            self.condominio, "Válvula de pressão", local=self.andares[2]
        )
        valvula10 = criar_equipamento(
            self.condominio, "Válvula de pressão", local=self.andares[10]
        )

        self.assertEqual(
            self._lidos("trocar a válvula de pressão no 2 e no 10 andar"),
            [valvula2, valvula10],
        )


class AtalhosDeAlvosTests(TestCase):
    """Os atalhos que marcam vários lugares de uma vez (§ da multi-seleção)."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        for numero in range(1, 17):
            criar_local(cls.condominio, f"{numero}º andar")
        for numero in range(1, 5):
            criar_local(cls.condominio, f"G{numero}")

    def _form(self):
        data = QueryDict(mutable=True)
        data["condominio"] = str(self.condominio.pk)
        data["titulo"] = "Pintar"
        return DemandaForm(
            data, condominios=Condominio.objects.filter(pk=self.condominio.pk)
        )

    def test_cada_atalho_marca_a_faixa_que_promete(self):
        atalhos = {
            atalho["rotulo"]: atalho["chaves"]
            for atalho in self._form().atalhos_de_alvos()
        }

        self.assertEqual(len(atalhos["1º ao 8º"]), 8)
        self.assertEqual(len(atalhos["9º ao 16º"]), 8)
        self.assertEqual(len(atalhos["Todos os andares"]), 16)
        self.assertEqual(len(atalhos["Todas as garagens"]), 4)

    def test_com_equipamento_escolhido_ha_atalho_de_todos_com_o_nome(self):
        criar_equipamento(self.condominio, "Válvula de pressão")
        escolhida = criar_equipamento(self.condominio, "Válvula de pressão")
        data = QueryDict(mutable=True)
        data["condominio"] = str(self.condominio.pk)
        data["titulo"] = "Pintar"
        data["equipamento"] = str(escolhida.pk)
        form = DemandaForm(
            data, condominios=Condominio.objects.filter(pk=self.condominio.pk)
        )

        rotulos = [atalho["rotulo"] for atalho in form.atalhos_de_alvos()]

        self.assertIn("Todos os Válvula de pressão (2)", rotulos)


class DetalheDosAlvosTests(TestCase):
    """O andamento dos lugares no detalhe e a oferta de concluir a demanda."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.primeiro = criar_local(cls.condominio, "1º andar")
        cls.segundo = criar_local(cls.condominio, "2º andar")

    def setUp(self):
        self.client.force_login(self.gestao)
        self.demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Pintar",
            alvos=[self.primeiro, self.segundo],
        )

    def _detalhe(self):
        return self.client.get(reverse("demandas:detalhe", args=[self.demanda.pk]))

    def _marcar_feito(self, local):
        alterar_status_alvo(
            alvo=self.demanda.alvos.get(local=local),
            usuario=self.gestao,
            novo_status=StatusAlvo.FEITO,
        )

    def test_feito_em_conta_os_lugares_resolvidos(self):
        self._marcar_feito(self.primeiro)

        self.assertContains(self._detalhe(), "Feito em 1 de 2")

    def test_concluir_demanda_aparece_quando_nao_resta_pendente(self):
        self._marcar_feito(self.primeiro)
        self._marcar_feito(self.segundo)

        resposta = self._detalhe()

        self.assertContains(resposta, "data-eithra-alvos-concluir")
        self.demanda.refresh_from_db()
        self.assertFalse(self.demanda.esta_encerrada)

    def test_com_lugar_pendente_nao_oferece_concluir(self):
        self._marcar_feito(self.primeiro)

        self.assertNotContains(self._detalhe(), "data-eithra-alvos-concluir")
