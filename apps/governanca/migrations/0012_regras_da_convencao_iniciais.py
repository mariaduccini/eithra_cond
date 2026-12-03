"""Preenche as regras da convenção dos condomínios já cadastrados.

O sistema não inventa regra nenhuma: o que ele aplica é o que está escrito na
convenção. Enquanto a gestão não revisar, cada condomínio recebe os valores
padrão do Rio Vermelho Exclusive — a referência que originou o módulo.

A migração é idempotente: só cria as regras que ainda não existem. Reverter não
apaga nada, porque apagar o cadastro de um prédio por causa de um rollback
seria pior do que deixar o registro.
"""
from django.db import migrations

NOME_DE_REFERENCIA = "Rio Vermelho Exclusive"


def criar_regras(apps, schema_editor):
    """Cria RegrasDaConvencao para quem ainda não tem."""
    Condominio = apps.get_model("condominios", "Condominio")
    RegrasDaConvencao = apps.get_model("governanca", "RegrasDaConvencao")

    for condominio in Condominio.objects.all():
        RegrasDaConvencao.objects.get_or_create(condominio=condominio)


def sem_volta(apps, schema_editor):
    """A reversão não desfaz o cadastro: só o schema volta atrás."""


class Migration(migrations.Migration):

    dependencies = [
        ("governanca", "0011_procuracaoassembleia_regrasdaconvencao_and_more"),
    ]

    operations = [
        migrations.RunPython(criar_regras, sem_volta),
    ]
