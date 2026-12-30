"""A tela da portaria no celular da guarita.

O morador não usa o sistema; quem usa é a portaria, num aparelho próprio. Estes
testes prendem o que essa tela promete: a busca que responde enquanto se digita
— por unidade, por nome sem acento e por placa sem hífen —, a privacidade (nada
de CPF, e-mail ou valor; telefone só quando o cadastro autoriza), o aviso que
aparece no topo e some quando a origem é concluída, o registro das consultas, a
cópia que sustenta o trabalho sem internet e a lista confidencial em PDF.

Nada aqui toca a rede: o e-mail do aviso vai para o backend em memória.
"""
import json
from datetime import date, timedelta

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.comunidade.tests import apoio as comunidade_apoio
from apps.condominios.constants import Papel
from apps.demandas.constants import StatusDemanda
from apps.demandas.services import alterar_status, criar_demanda
from apps.demandas.tests.apoio import criar_equipamento
from apps.portaria.constants import (
    OrigemPortaria,
    TipoAcessoPortaria,
    ValidadeAvisoPortaria,
)
from apps.portaria.models import AvisoDaPortaria, ConsultaDaPortaria
from apps.portaria.services import (
    avisar_portaria,
    avisos_no_ar,
    buscar_na_copia,
    buscar_na_portaria,
    copia_offline,
    unidades_para_a_lista,
)
from apps.portaria.tests import apoio


class BaseDaGuarita(TestCase):
    """Um condomínio e o porteiro do celular da guarita."""

    def setUp(self):
        self.condominio = apoio.criar_condominio("Alpha")
        self.porteiro = apoio.criar_pessoa("guarita@exemplo.test", "Porteiro")
        apoio.criar_vinculo(self.porteiro, self.condominio, papel=Papel.PORTEIRO)
        self.client.force_login(self.porteiro)


# -- Busca ------------------------------------------------------------------


class BuscaDaGuaritaTests(BaseDaGuarita):
    """Acha pela unidade, pelo nome sem acento e pela placa sem hífen."""

    def setUp(self):
        super().setUp()
        self.unidade = comunidade_apoio.criar_unidade(
            self.condominio, identificador="101"
        )
        self.morador = comunidade_apoio.criar_pessoa_da_comunidade(
            self.condominio, nome="José Antônio"
        )
        comunidade_apoio.criar_vinculo_pessoa_unidade(
            self.condominio, self.morador, self.unidade
        )
        self.veiculo = comunidade_apoio.criar_veiculo(
            self.condominio, placa="ABC1D23"
        )
        comunidade_apoio.criar_vinculo_veiculo_unidade(
            self.condominio, self.veiculo, self.unidade
        )

    def test_acha_pela_unidade(self):
        resultado = buscar_na_portaria(self.condominio, "101")
        self.assertEqual([unidade["rotulo"] for unidade in resultado["unidades"]], ["101"])

    def test_acha_pelo_nome_sem_acento(self):
        resultado = buscar_na_portaria(self.condominio, "jose")
        self.assertEqual([pessoa["nome"] for pessoa in resultado["pessoas"]], ["José Antônio"])

    def test_acha_pela_placa_sem_hifen(self):
        resultado = buscar_na_portaria(self.condominio, "abc-1d23")
        self.assertEqual([veiculo["placa"] for veiculo in resultado["veiculos"]], ["ABC1D23"])

    def test_uma_letra_ainda_nao_busca(self):
        self.assertEqual(buscar_na_portaria(self.condominio, "1")["unidades"], [])


# -- Privacidade ------------------------------------------------------------


class PrivacidadeDaGuaritaTests(BaseDaGuarita):
    """O que a portaria nunca vê — e o telefone só com a marca explícita."""

    def setUp(self):
        super().setUp()
        self.unidade = comunidade_apoio.criar_unidade(
            self.condominio, identificador="202"
        )
        self.morador = comunidade_apoio.criar_pessoa_da_comunidade(
            self.condominio,
            nome="Marina Costa",
            documento="12345678901",
            email="marina@exemplo.test",
            telefone="11987654321",
        )
        comunidade_apoio.criar_vinculo_pessoa_unidade(
            self.condominio, self.morador, self.unidade
        )

    def test_cpf_email_e_telefone_nao_aparecem(self):
        texto = json.dumps(buscar_na_portaria(self.condominio, "marina"))
        self.assertNotIn("12345678901", texto)
        self.assertNotIn("marina@exemplo.test", texto)
        self.assertNotIn("11987654321", texto)

    def test_telefone_so_aparece_com_a_marca(self):
        sem = buscar_na_portaria(self.condominio, "marina")
        self.assertEqual(sem["pessoas"][0]["telefone"], "")

        self.morador.mostrar_telefone_portaria = True
        self.morador.save(update_fields=["mostrar_telefone_portaria"])

        com = buscar_na_portaria(self.condominio, "marina")
        self.assertEqual(com["pessoas"][0]["telefone"], "11987654321")


# -- Consultas registradas --------------------------------------------------


class ConsultaRegistradaTests(BaseDaGuarita):
    """Cada busca real fica anotada para a síndica ler depois."""

    def setUp(self):
        super().setUp()
        comunidade_apoio.criar_unidade(self.condominio, identificador="303")

    def test_a_busca_fica_registrada(self):
        resposta = self.client.get(reverse("portaria:buscar_celular"), {"q": "303"})

        self.assertEqual(resposta.status_code, 200)
        registro = ConsultaDaPortaria.objects.get()
        self.assertEqual(registro.usuario, self.porteiro)
        self.assertEqual(registro.termo, "303")
        self.assertEqual(registro.resultados, 1)

    def test_busca_muito_curta_nao_registra(self):
        self.client.get(reverse("portaria:buscar_celular"), {"q": "3"})
        self.assertFalse(ConsultaDaPortaria.objects.exists())


# -- Avisos -----------------------------------------------------------------


class AvisoNaTelaTests(BaseDaGuarita):
    """O aviso aparece no topo da guarita e o "Até resolver" some ao concluir."""

    def test_aviso_aparece_na_tela(self):
        AvisoDaPortaria.objects.create(
            condominio=self.condominio,
            titulo="Elevador 2 parado",
            texto="Previsão: amanhã à tarde.",
            validade=ValidadeAvisoPortaria.HOJE,
            criado_por=self.porteiro,
        )
        resposta = self.client.get(reverse("portaria:tela"))
        self.assertContains(resposta, "Elevador 2 parado")

    def test_ate_resolver_some_quando_a_demanda_conclui(self):
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.porteiro,
            titulo="Elevador 2 parado",
        )
        avisar_portaria(
            condominio=self.condominio,
            usuario=self.porteiro,
            titulo="Elevador 2 parado",
            validade=ValidadeAvisoPortaria.ATE_RESOLVER,
            demanda=demanda,
        )
        self.assertEqual(len(avisos_no_ar(self.condominio)), 1)

        alterar_status(
            demanda=demanda,
            usuario=self.porteiro,
            novo_status=StatusDemanda.CONCLUIDA,
        )

        self.assertEqual(avisos_no_ar(self.condominio), [])
        resposta = self.client.get(reverse("portaria:tela"))
        self.assertNotContains(resposta, "Elevador 2 parado")


class ForaDeUsoAgoraTests(BaseDaGuarita):
    """A seção lista só a marca explícita "fora de uso" — e não a situação parada."""

    def test_equipamento_marcado_aparece_com_a_previsao(self):
        elevador = criar_equipamento(self.condominio, nome="Elevador 2")
        criar_demanda(
            condominio=self.condominio,
            criado_por=self.porteiro,
            titulo="O elevador 2 parou",
            equipamento=elevador,
            fora_de_uso=True,
            prazo=date(2027, 1, 5),
        )

        resposta = self.client.get(reverse("portaria:tela"))

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Fora de uso agora")
        self.assertContains(resposta, "Elevador 2")
        self.assertContains(resposta, "previsão 05/01")

    def test_compra_parada_nao_aparece(self):
        local = apoio.criar_local(self.condominio, nome="Hall de entrada")
        criar_demanda(
            condominio=self.condominio,
            criado_por=self.porteiro,
            titulo="Comprar tapete quebrado para o hall",
            local=local,
        )

        resposta = self.client.get(reverse("portaria:tela"))

        self.assertEqual(resposta.status_code, 200)
        self.assertNotContains(resposta, "Fora de uso agora")


class ObrasDeHojeTests(BaseDaGuarita):
    """Só o que traz gente de fora ou muda a circulação aparece em Obras."""

    def test_atividade_interna_nao_aparece(self):
        from apps.manutencoes.constants import StatusManutencao, TipoManutencao
        from apps.manutencoes.models import Manutencao

        Manutencao.objects.create(
            condominio=self.condominio,
            criado_por=self.porteiro,
            titulo="Inspeção de iluminação",
            status=StatusManutencao.ABERTA,
            tipo=TipoManutencao.PREVENTIVA,
            data_prevista=timezone.localdate(),
        )

        resposta = self.client.get(reverse("portaria:tela"))

        self.assertEqual(resposta.status_code, 200)
        self.assertNotContains(resposta, "Inspeção de iluminação")


class EmailDoAvisoTests(BaseDaGuarita):
    """O aviso sai por e-mail quando há endereço e conta de envio — e nada quebra sem."""

    def _condominio_com_email(self):
        self.condominio.email_administrativo = "portaria@exemplo.test"
        self.condominio.save(update_fields=["email_administrativo"])

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        EMAIL_HOST_USER="conta@exemplo.test",
        EMAIL_HOST_PASSWORD="senha-de-app",
        DEFAULT_FROM_EMAIL="Eithra <nao-responda@exemplo.test>",
    )
    def test_o_aviso_sai_por_email_quando_configurado(self):
        self._condominio_com_email()
        avisar_portaria(
            condominio=self.condominio,
            usuario=self.porteiro,
            titulo="Elevador 2 parado",
            validade=ValidadeAvisoPortaria.HOJE,
        )
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(mail.outbox[0].subject.startswith("Portaria · AVISO · "))

    @override_settings(EMAIL_HOST_USER="", EMAIL_HOST_PASSWORD="")
    def test_sem_conta_de_envio_o_aviso_continua_valendo(self):
        self._condominio_com_email()
        aviso = avisar_portaria(
            condominio=self.condominio,
            usuario=self.porteiro,
            titulo="Elevador 2 parado",
            validade=ValidadeAvisoPortaria.HOJE,
        )
        self.assertIsNotNone(aviso)
        self.assertEqual(len(mail.outbox), 0)


# -- Autorizados hoje -------------------------------------------------------


class AutorizadosPorEmailTests(BaseDaGuarita):
    """A autorização vinda por e-mail leva o selo "Por e-mail" na tela."""

    def test_autorizado_por_email_aparece_com_selo(self):
        agora = timezone.localtime()
        apoio.criar_autorizacao(
            self.condominio,
            self.porteiro,
            tipo_acesso=TipoAcessoPortaria.VISITANTE,
            nome="Visita do morador",
            origem=OrigemPortaria.EMAIL,
            inicio_previsto=agora,
            fim_previsto=agora + timedelta(hours=1),
        )
        resposta = self.client.get(reverse("portaria:tela"))
        self.assertContains(resposta, "Visita do morador")
        self.assertContains(resposta, "Por e-mail")


# -- Cópia offline ----------------------------------------------------------


class CopiaOfflineTests(BaseDaGuarita):
    """A cópia sustenta a busca sem internet sem carregar dado de quem mora."""

    def setUp(self):
        super().setUp()
        self.unidade = comunidade_apoio.criar_unidade(
            self.condominio, identificador="101"
        )
        self.morador = comunidade_apoio.criar_pessoa_da_comunidade(
            self.condominio,
            nome="José Antônio",
            documento="12345678901",
            email="jose@exemplo.test",
            telefone="11987654321",
            foto_autorizada_portaria=True,
        )
        comunidade_apoio.criar_vinculo_pessoa_unidade(
            self.condominio, self.morador, self.unidade
        )
        self.veiculo = comunidade_apoio.criar_veiculo(
            self.condominio, placa="ABC1D23"
        )
        comunidade_apoio.criar_vinculo_veiculo_unidade(
            self.condominio, self.veiculo, self.unidade
        )

    def test_offline_acha_pela_copia(self):
        copia = copia_offline(self.condominio)
        self.assertEqual(
            [unidade["rotulo"] for unidade in buscar_na_copia(copia, "101")["unidades"]],
            ["101"],
        )
        self.assertEqual(
            [pessoa["nome"] for pessoa in buscar_na_copia(copia, "jose")["pessoas"]],
            ["José Antônio"],
        )
        self.assertEqual(
            [veiculo["placa"] for veiculo in buscar_na_copia(copia, "abc-1d23")["veiculos"]],
            ["ABC1D23"],
        )

    def test_a_copia_nao_guarda_cpf_telefone_nem_foto(self):
        texto = json.dumps(copia_offline(self.condominio))
        self.assertNotIn("12345678901", texto)
        self.assertNotIn("jose@exemplo.test", texto)
        self.assertNotIn("11987654321", texto)
        self.assertNotIn("foto", texto)


# -- Lista impressa ---------------------------------------------------------


class ListaImpressaTests(BaseDaGuarita):
    """A lista confidencial: unidades, moradores e placas — só para a gestão."""

    def setUp(self):
        super().setUp()
        self.unidade = comunidade_apoio.criar_unidade(
            self.condominio, identificador="101"
        )
        self.morador = comunidade_apoio.criar_pessoa_da_comunidade(
            self.condominio, nome="José Antônio"
        )
        comunidade_apoio.criar_vinculo_pessoa_unidade(
            self.condominio, self.morador, self.unidade
        )
        self.veiculo = comunidade_apoio.criar_veiculo(
            self.condominio, placa="ABC1D23"
        )
        comunidade_apoio.criar_vinculo_veiculo_unidade(
            self.condominio, self.veiculo, self.unidade
        )
        self.sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(self.sindica, self.condominio, papel=Papel.SINDICA)

    def test_a_lista_traz_unidades_moradores_e_placas(self):
        unidades = unidades_para_a_lista(self.condominio)
        self.assertEqual(unidades[0]["rotulo"], "101")
        self.assertEqual(unidades[0]["moradores"][0]["nome"], "José Antônio")
        self.assertEqual(unidades[0]["veiculos"][0]["placa"], "ABC1D23")

    def test_a_gestao_baixa_o_pdf(self):
        self.client.force_login(self.sindica)
        resposta = self.client.get(reverse("portaria:imprimir"))
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta["Content-Type"], "application/pdf")
        self.assertTrue(resposta.content.startswith(b"%PDF"))

    def test_o_porteiro_nao_imprime_a_lista(self):
        resposta = self.client.get(reverse("portaria:imprimir"))
        self.assertEqual(resposta.status_code, 403)


# -- O acesso do porteiro ---------------------------------------------------


class AcessoDoPorteiroTests(BaseDaGuarita):
    """O celular da guarita não abre as telas de gestão."""

    def test_nao_acessa_demandas_compras_nem_cadastros(self):
        for nome in ("demandas:listagem", "compras:listagem", "cadastros:acessos"):
            with self.subTest(nome=nome):
                resposta = self.client.get(reverse(nome))
                self.assertIn(resposta.status_code, (403, 404))
