"""Semeia os comunicados prontos de um condomínio.

A lista é fixa e o comando é idempotente: rodar de novo atualiza o texto em vez
de criar duplicado, porque o nome identifica o modelo dentro do condomínio. Os
pares são ligados nos dois sentidos — "parado" aponta para "funcionando" e
vice-versa —, e é isso que a volta ao normal usa para achar o texto certo.
"""
from django.core.management.base import BaseCommand, CommandError

from apps.comunicacao.constants import LIMITE_DA_NOTA, TomDoSelo
from apps.comunicacao.models import ModeloDeComunicado
from apps.condominios.models import Condominio

CHAVE_DATA = {"chave": "data", "rotulo": "Data", "tipo": "data"}
CHAVE_DATA_FIM = {"chave": "data_fim", "rotulo": "Até", "tipo": "data"}
CHAVE_INICIO = {"chave": "hora_inicio", "rotulo": "Início", "tipo": "hora"}
CHAVE_FIM = {"chave": "hora_fim", "rotulo": "Fim", "tipo": "hora"}
CHAVE_LOCAL = {"chave": "local", "rotulo": "Local", "tipo": "texto"}

MODELOS = (
    {
        "nome": "Elevador de serviço parado",
        "icone_assunto": "elevador",
        "titulo": "Elevador de serviço parado",
        "selo": "PARADO",
        "tom_do_selo": TomDoSelo.URGENTE,
        "mensagem": "O elevador de serviço está fora de funcionamento para "
        "manutenção. O elevador social segue funcionando normalmente.",
        "bloco_apoio": "A equipe já foi acionada e trabalha para restabelecer o serviço.",
        "fechamento": "Agradecemos a compreensão de todos.",
        "par": "Elevador de serviço funcionando",
    },
    {
        "nome": "Elevador de serviço funcionando",
        "icone_assunto": "elevador",
        "titulo": "Elevador de serviço funcionando",
        "selo": "FUNCIONANDO",
        "tom_do_selo": TomDoSelo.RESOLVIDO,
        "mensagem": "O elevador de serviço voltou a funcionar normalmente.",
        "fechamento": "Agradecemos a compreensão de todos.",
        "par": "Elevador de serviço parado",
    },
    {
        "nome": "Elevador social parado",
        "icone_assunto": "elevador",
        "titulo": "Elevador social parado",
        "selo": "PARADO",
        "tom_do_selo": TomDoSelo.URGENTE,
        "mensagem": "O elevador social está fora de funcionamento para manutenção. "
        "Pedimos que utilizem o elevador de serviço enquanto isso.",
        "bloco_apoio": "A equipe já foi acionada e trabalha para restabelecer o serviço.",
        "fechamento": "Agradecemos a compreensão de todos.",
        "par": "Elevador social funcionando",
    },
    {
        "nome": "Elevador social funcionando",
        "icone_assunto": "elevador",
        "titulo": "Elevador social funcionando",
        "selo": "FUNCIONANDO",
        "tom_do_selo": TomDoSelo.RESOLVIDO,
        "mensagem": "O elevador social voltou a funcionar normalmente.",
        "fechamento": "Agradecemos a compreensão de todos.",
        "par": "Elevador social parado",
    },
    {
        "nome": "Falta de água programada",
        "icone_assunto": "agua",
        "titulo": "Falta de água programada",
        "selo": "PROGRAMADO",
        "tom_do_selo": TomDoSelo.PADRAO,
        "mensagem": "No dia {data}, das {hora_inicio} às {hora_fim}, o fornecimento "
        "de água será interrompido para manutenção.",
        "bloco_apoio": "Guarde água para o período.",
        "fechamento": "Contamos com a colaboração de todos.",
        "lacunas": [CHAVE_DATA, CHAVE_INICIO, CHAVE_FIM],
        "par": "Água normalizada",
    },
    {
        "nome": "Água normalizada",
        "icone_assunto": "agua",
        "titulo": "Água normalizada",
        "selo": "FUNCIONANDO",
        "tom_do_selo": TomDoSelo.RESOLVIDO,
        "mensagem": "O fornecimento de água foi restabelecido e tudo voltou ao normal.",
        "fechamento": "Agradecemos a compreensão de todos.",
        "par": "Falta de água programada",
    },
    {
        "nome": "Limpeza das caixas d'água",
        "icone_assunto": "agua",
        "titulo": "Limpeza das caixas d'água",
        "selo": "PROGRAMADO",
        "tom_do_selo": TomDoSelo.PADRAO,
        "mensagem": "No dia {data}, faremos a limpeza das caixas d'água.",
        "bloco_apoio": "Guarde água para o período.",
        "fechamento": "Contamos com a colaboração de todos.",
        "lacunas": [CHAVE_DATA],
    },
    {
        "nome": "Dedetização das áreas comuns",
        "icone_assunto": "dedetizacao",
        "titulo": "Dedetização das áreas comuns",
        "selo": "PROGRAMADO",
        "tom_do_selo": TomDoSelo.PADRAO,
        "mensagem": "No dia {data}, a partir das {hora_inicio}, faremos a dedetização "
        "das áreas comuns.",
        "itens_lista": [
            {"icone": "porta", "texto": "Mantenha portas e ralos fechados"},
            {"icone": "pessoas", "texto": "Mantenha crianças e animais longe"},
        ],
        "fechamento": "Contamos com a colaboração de todos.",
        "lacunas": [CHAVE_DATA, CHAVE_INICIO],
    },
    {
        "nome": "Piscina interditada para manutenção",
        "icone_assunto": "piscina",
        "titulo": "Piscina interditada para manutenção",
        "selo": "INTERDITADA",
        "tom_do_selo": TomDoSelo.URGENTE,
        "mensagem": "A piscina ficará interditada para manutenção no dia {data}.",
        "bloco_apoio": "Pedimos que não utilizem a área enquanto o serviço acontece.",
        "fechamento": "Agradecemos a compreensão de todos.",
        "lacunas": [CHAVE_DATA],
        "par": "Piscina liberada",
    },
    {
        "nome": "Piscina liberada",
        "icone_assunto": "piscina",
        "titulo": "Piscina liberada",
        "selo": "LIBERADA",
        "tom_do_selo": TomDoSelo.RESOLVIDO,
        "mensagem": "A piscina foi liberada e volta a funcionar normalmente.",
        "fechamento": "Bom descanso a todos.",
        "par": "Piscina interditada para manutenção",
    },
    {
        "nome": "Portão de veículos em manutenção",
        "icone_assunto": "portao",
        "titulo": "Portão de veículos em manutenção",
        "selo": "EM MANUTENÇÃO",
        "tom_do_selo": TomDoSelo.URGENTE,
        "mensagem": "O portão de veículos está em manutenção. Use o acesso de "
        "pedestres enquanto isso.",
        "bloco_apoio": "A equipe trabalha para normalizar o acesso o quanto antes.",
        "fechamento": "Agradecemos a compreensão de todos.",
        "par": "Portão normalizado",
    },
    {
        "nome": "Portão normalizado",
        "icone_assunto": "portao",
        "titulo": "Portão normalizado",
        "selo": "FUNCIONANDO",
        "tom_do_selo": TomDoSelo.RESOLVIDO,
        "mensagem": "O portão de veículos voltou a funcionar normalmente.",
        "fechamento": "Agradecemos a compreensão de todos.",
        "par": "Portão de veículos em manutenção",
    },
    {
        "nome": "Manutenção elétrica programada",
        "icone_assunto": "energia",
        "titulo": "Manutenção elétrica programada",
        "selo": "PROGRAMADO",
        "tom_do_selo": TomDoSelo.PADRAO,
        "mensagem": "No dia {data}, das {hora_inicio} às {hora_fim}, haverá "
        "manutenção elétrica e o fornecimento de energia será interrompido.",
        "bloco_apoio": "Desligue os equipamentos sensíveis antes do horário.",
        "fechamento": "Contamos com a colaboração de todos.",
        "lacunas": [CHAVE_DATA, CHAVE_INICIO, CHAVE_FIM],
    },
    {
        "nome": "Obra em unidade",
        "icone_assunto": "obra",
        "titulo": "Obra em unidade",
        "selo": "OBRA",
        "tom_do_selo": TomDoSelo.PADRAO,
        "mensagem": "Obra na unidade {local}, de {data} a {data_fim}.",
        "bloco_apoio": "Horários permitidos: segunda a sexta, 8h–12h e 14h–17h; "
        "sábado, 8h–12h.",
        "fechamento": "Contamos com a colaboração de todos.",
        "lacunas": [CHAVE_LOCAL, CHAVE_DATA, CHAVE_DATA_FIM],
    },
    {
        "nome": "Lembrete: lixo no horário e no contêiner",
        "icone_assunto": "lixo",
        "titulo": "Lembrete: lixo no horário e no contêiner",
        "tom_do_selo": TomDoSelo.PADRAO,
        "mensagem": "Pedimos que o lixo seja descartado no contêiner, dentro do "
        "horário permitido.",
        "fechamento": "Contamos com a colaboração de todos.",
    },
    {
        "nome": "Lembrete: academia",
        "icone_assunto": "academia",
        "titulo": "Lembrete: academia",
        "tom_do_selo": TomDoSelo.PADRAO,
        "mensagem": "Ao terminar o uso, coloque a capa nas esteiras e deixe o "
        "espaço em ordem.",
        "fechamento": "Contamos com a colaboração de todos.",
    },
    {
        "nome": "Convocação de assembleia",
        "icone_assunto": "pessoas",
        "titulo": "Convocação de assembleia",
        "selo": "ASSEMBLEIA",
        "tom_do_selo": TomDoSelo.PADRAO,
        "mensagem": "Convocamos todos os moradores para a assembleia no dia {data}, "
        "às {hora_inicio}, em {local}.",
        "fechamento": "A pauta estará no mural e no grupo.",
        "lacunas": [CHAVE_DATA, CHAVE_INICIO, CHAVE_LOCAL],
    },
)

CAMPOS = (
    "icone_assunto",
    "titulo",
    "selo",
    "tom_do_selo",
    "mensagem",
    "bloco_apoio",
    "itens_lista",
    "nota",
    "fechamento",
    "lacunas",
)

CAMPOS_JSON = ("itens_lista", "lacunas")


class Command(BaseCommand):
    help = "Cria os comunicados prontos do condomínio, com lacunas e pares."

    def add_arguments(self, parser):
        parser.add_argument("--condominio", required=True, help="UUID do condomínio.")

    def handle(self, *args, **options):
        condominio = Condominio.objects.filter(pk=options["condominio"]).first()
        if condominio is None:
            raise CommandError("Condomínio não encontrado.")

        criados = {}
        for base in MODELOS:
            # O que o modelo não declara cai no vazio do campo: texto vazio,
            # lista vazia. O banco não aceita nulo, e o modelo é sempre completo.
            campos = {
                campo: base[campo]
                if base.get(campo) is not None
                else ([] if campo in CAMPOS_JSON else "")
                for campo in CAMPOS
            }
            campos["nota"] = self._nota(base)
            modelo, _ = ModeloDeComunicado.objects.update_or_create(
                condominio=condominio, nome=base["nome"], defaults=campos
            )
            criados[base["nome"]] = modelo

        for base in MODELOS:
            if not base.get("par"):
                continue
            modelo = criados[base["nome"]]
            par = criados.get(base["par"])
            if par is not None and modelo.par_id != par.pk:
                modelo.par = par
                modelo.save(update_fields=["par"])

        self.stdout.write(
            self.style.SUCCESS(
                f"{len(MODELOS)} comunicados prontos em {condominio.nome}."
            )
        )

    def _nota(self, base) -> str:
        """A nota do modelo: o texto do próprio modelo, ou a regra do prédio.

        O lembrete do lixo busca a regra da convenção quando ela existe — é o
        texto institucional, nunca um dado de morador.
        """
        if base.get("nota"):
            return base["nota"]
        if base["nome"] != "Lembrete: lixo no horário e no contêiner":
            return ""
        from apps.governanca.convencao import regras_sobre

        regras = regras_sobre("lixo")
        if not regras:
            return ""
        return (regras[0].get("texto") or "")[:LIMITE_DA_NOTA]
