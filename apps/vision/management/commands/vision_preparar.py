"""Prepara o Eithra Vision em um condomínio.

Cria os tipos de equipamento "Gravador (DVR)" e "Câmera" — que são o que faz um
Equipamento ser um gravador ou uma câmera — e, quando pedido, registra o próprio
gravador: o Equipamento e a configuração de acesso a ele.

A senha nunca é pedida aqui. O que se informa é o **nome** da variável do
``.env.local`` que a guarda; o valor fica só no ambiente.

Uso:
    python manage.py vision_preparar --condominio <uuid>
    python manage.py vision_preparar --condominio <uuid> \\
        --gravador DVR01 --host 192.168.0.5 \\
        --usuario-var EITHRA_DVR01_USUARIO --senha-var EITHRA_DVR01_SENHA
"""
from django.core.management.base import BaseCommand, CommandError

from apps.condominios.models import Condominio
from apps.core.automacao import ErroDeAutomacao, resolver_ator_automatico

from apps.vision import services


class Command(BaseCommand):
    help = "Cria os tipos do Vision e, se pedido, o cadastro do gravador."

    def add_arguments(self, parser):
        parser.add_argument("--condominio", required=True, help="UUID do condomínio.")
        parser.add_argument("--gravador", help="Nome do Equipamento do gravador.")
        parser.add_argument("--host", help="Endereço do gravador na rede.")
        parser.add_argument("--porta", type=int, default=554, help="Porta RTSP (padrão 554).")
        parser.add_argument("--usuario-var", default="", help="Variável do .env.local com o usuário.")
        parser.add_argument("--senha-var", default="", help="Variável do .env.local com a senha.")
        parser.add_argument("--canais", type=int, default=16, help="Quantos canais o gravador tem.")

    def handle(self, *args, **opcoes):
        condominio = Condominio.objects.filter(pk=opcoes["condominio"]).first()
        if condominio is None:
            raise CommandError("Condomínio não encontrado.")

        try:
            criado_por = resolver_ator_automatico()
        except ErroDeAutomacao:
            criado_por = None

        tipos = services.preparar_tipos(condominio, criado_por=criado_por)
        if tipos:
            for tipo in tipos:
                self.stdout.write(f"Tipo criado: {tipo.nome}")
        else:
            self.stdout.write("Tipos já existiam neste condomínio.")

        nome = (opcoes.get("gravador") or "").strip()
        host = (opcoes.get("host") or "").strip()
        if nome and host:
            gravador = services.garantir_gravador(
                condominio,
                nome=nome,
                host=host,
                porta_rtsp=opcoes["porta"],
                variavel_usuario=opcoes["usuario_var"],
                variavel_senha=opcoes["senha_var"],
                max_canais=opcoes["canais"],
                criado_por=criado_por,
            )
            self.stdout.write(
                f"Gravador pronto: {gravador.nome} em {gravador.host}:{gravador.porta_rtsp}"
            )
        elif nome or host:
            raise CommandError("Informe --gravador e --host juntos para registrar o gravador.")
        else:
            self.stdout.write(
                "Nenhum gravador informado. Use --gravador e --host para registrá-lo."
            )
