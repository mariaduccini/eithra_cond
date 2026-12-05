"""O resumo da manhã: o que pede ação hoje, por e-mail, para síndica e supervisão.

O resumo não decide nada — reúne as respostas que cada domínio já sabe dar.
Estes testes travam o essencial: bloco sem item some; sem nada, a frase é a
combinada; o assunto traz os números certos; quem não responde pelo condomínio
não recebe; ``--simular`` imprime e não envia e-mail nenhum.
"""
from datetime import timedelta
from io import StringIO

from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.core.resumo_da_manha import (
    FRASE_SEM_URGENCIA,
    destinatarios_do_resumo,
    montar_resumo,
    pode_ver_resumo,
    texto_do_resumo,
)
from apps.demandas.models import Demanda
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)
from apps.inspecao.models import AchadoInspecao, Ficha, Gravidade, SituacaoAchado


class BaseDoResumoDaManhaTests(TestCase):
    """Um condomínio, a síndica, a supervisão e quem não responde por ele."""

    def setUp(self):
        self.hoje = timezone.localdate()
        self.condominio = criar_condominio("Alpha")
        self.sindica = criar_pessoa("sindica@exemplo.test", "Sofia Síndica")
        criar_vinculo(self.sindica, self.condominio, Papel.SINDICA)
        self.supervisora = criar_pessoa("super@exemplo.test", "Sueli Supervisora")
        criar_vinculo(self.supervisora, self.condominio, Papel.SUPERVISORA)
        self.operador = criar_pessoa("operador@exemplo.test", "Operador")
        criar_vinculo(self.operador, self.condominio, Papel.OPERACIONAL)

    def _achado(
        self,
        titulo,
        *,
        chave=None,
        gravidade=Gravidade.URGENTE,
        situacao=SituacaoAchado.ABERTO,
    ):
        return AchadoInspecao.objects.create(
            condominio=self.condominio,
            chave=chave or f"incendio:{titulo}",
            ficha=Ficha.INCENDIO,
            regra="extintor_vencido",
            gravidade=gravidade,
            titulo=titulo,
            motivo="motivo de teste",
            situacao=situacao,
        )

    def _demanda_atrasada(self, titulo, dias=2):
        return Demanda.objects.create(
            condominio=self.condominio,
            criado_por=self.sindica,
            titulo=titulo,
            prazo=self.hoje - timedelta(days=dias),
        )


class VazioDoResumoTests(BaseDoResumoDaManhaTests):
    """Sem nada pedindo ação, o resumo é só a frase combinada."""

    def test_sem_nada_nao_ha_bloco(self):
        resumo = montar_resumo(self.condominio, self.hoje)
        self.assertTrue(resumo.vazio)
        self.assertEqual(resumo.blocos, ())

    def test_sem_nada_o_assunto_e_so_o_nome(self):
        resumo = montar_resumo(self.condominio, self.hoje)
        self.assertEqual(resumo.assunto, "Alpha · hoje")

    def test_sem_nada_o_texto_traz_a_frase(self):
        texto = texto_do_resumo(montar_resumo(self.condominio, self.hoje))
        self.assertIn(FRASE_SEM_URGENCIA, texto)


class BlocosDoResumoTests(BaseDoResumoDaManhaTests):
    """Bloco vazio some; bloco com item aparece com o que importa."""

    def test_bloco_sem_item_some(self):
        """Um achado já resolvido não pede ação e não vira bloco."""
        self._achado("Já resolvido", situacao=SituacaoAchado.RESOLVIDO)
        resumo = montar_resumo(self.condominio, self.hoje)
        self.assertTrue(resumo.vazio)

    def test_urgentes_aparecem_e_respeitam_o_limite(self):
        for indice in range(5):
            self._achado(f"Falha {indice}", chave=f"incendio:{indice}")
        resumo = montar_resumo(self.condominio, self.hoje)
        bloco = next(b for b in resumo.blocos if b.chave == "urgentes")
        self.assertEqual(len(bloco.itens), 3)
        self.assertEqual(resumo.urgentes, 5)

    def test_atrasada_aparece_no_bloco(self):
        self._demanda_atrasada("Trocar lâmpada do hall")
        resumo = montar_resumo(self.condominio, self.hoje)
        bloco = next(b for b in resumo.blocos if b.chave == "atrasadas")
        self.assertEqual(bloco.itens, ("Trocar lâmpada do hall",))


class AssuntoDoResumoTests(BaseDoResumoDaManhaTests):
    """O assunto é a primeira coisa que se lê: nome e números."""

    def test_assunto_com_os_numeros_certos(self):
        self._achado("Extintor vencido", chave="incendio:1")
        self._demanda_atrasada("Trocar lâmpada")
        resumo = montar_resumo(self.condominio, self.hoje)
        self.assertEqual(resumo.assunto, "Alpha · hoje: 1 urgente, 1 atrasada")

    def test_assunto_pluraliza(self):
        self._achado("A", chave="incendio:a")
        self._achado("B", chave="incendio:b")
        self._demanda_atrasada("D1")
        self._demanda_atrasada("D2")
        resumo = montar_resumo(self.condominio, self.hoje)
        self.assertEqual(resumo.assunto, "Alpha · hoje: 2 urgentes, 2 atrasadas")


class DestinatariosDoResumoTests(BaseDoResumoDaManhaTests):
    """Quem responde pelo condomínio recebe; a operação não."""

    def test_sindica_e_supervisao_recebem(self):
        emails = {usuario.email for usuario in destinatarios_do_resumo(self.condominio)}
        self.assertEqual(
            emails, {"sindica@exemplo.test", "super@exemplo.test"}
        )

    def test_operacao_nao_recebe(self):
        destinatarios = destinatarios_do_resumo(self.condominio)
        self.assertNotIn(self.operador, destinatarios)

    def test_vinculo_inativo_nao_recebe(self):
        inativo = criar_pessoa("inativo@exemplo.test", "Inativo")
        criar_vinculo(inativo, self.condominio, Papel.SINDICA, ativo=False)
        emails = {usuario.email for usuario in destinatarios_do_resumo(self.condominio)}
        self.assertNotIn("inativo@exemplo.test", emails)

    def test_pessoa_sem_email_nao_entra_na_lista(self):
        sem_email = criar_pessoa("sememail@exemplo.test", "Sem Email")
        sem_email.email = ""
        sem_email.save(update_fields=["email"])
        criar_vinculo(sem_email, self.condominio, Papel.SINDICA)
        destinatarios = destinatarios_do_resumo(self.condominio)
        self.assertEqual(len(destinatarios), 2)

    def test_pode_ver_resumo_so_para_quem_responde(self):
        self.assertTrue(pode_ver_resumo(self.sindica, self.condominio))
        self.assertTrue(pode_ver_resumo(self.supervisora, self.condominio))
        self.assertFalse(pode_ver_resumo(self.operador, self.condominio))


class ComandoDoResumoTests(BaseDoResumoDaManhaTests):
    """O comando do Agendador: simular imprime; sem simular, envia."""

    def test_simular_imprime_e_nao_envia(self):
        self._demanda_atrasada("Trocar lâmpada")
        saida = StringIO()
        call_command("enviar_resumo_da_manha", "--simular", stdout=saida)
        self.assertEqual(len(mail.outbox), 0)
        self.assertIn("Alpha · hoje: 1 atrasada", saida.getvalue())

    def test_envia_para_sindica_e_supervisao(self):
        self._demanda_atrasada("Trocar lâmpada")
        saida = StringIO()
        call_command("enviar_resumo_da_manha", stdout=saida)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, "Alpha · hoje: 1 atrasada")
        self.assertCountEqual(
            mail.outbox[0].to, ["sindica@exemplo.test", "super@exemplo.test"]
        )

    def test_sem_destinatario_nada_e_enviado(self):
        vazio = criar_condominio("Sem gente")
        saida = StringIO()
        call_command("enviar_resumo_da_manha", "--condominio", str(vazio.pk), stdout=saida)
        self.assertEqual(len(mail.outbox), 0)
        self.assertIn("sem destinatários", saida.getvalue())
