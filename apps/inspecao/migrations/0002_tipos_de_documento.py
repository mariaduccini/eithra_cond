"""Cria, para cada condomínio, os tipos de documento que o Inspetor confere.

São as obrigações que um prédio precisa ter em ordem — o laudo de inspeção
predial, o AVCB, os relatórios de extintores, mangueiras, alarme, SPDA,
estanqueidade de gás e fachada, o Manual do Proprietário, o Habite-se e a
apólice de seguro. O tipo só dá nome ao que se registra: quem guarda o
documento de verdade é a governança.

A maioria exige validade. O Manual do Proprietário e o Habite-se não vencem —
são entregues uma vez e ficam.
"""
from django.db import migrations

# O nome de cada tipo e se ele exige validade. O Inspetor casa por este nome,
# sem acento e sem diferença de maiúsculas.
TIPOS_OBRIGATORIOS = (
    ("Laudo de inspeção predial", True),
    ("AVCB", True),
    ("Relatório de manutenção de extintores", True),
    ("Relatório de inspeção/ensaio de mangueiras", True),
    ("Relatório de manutenção do alarme", True),
    ("Laudo de SPDA", True),
    ("Laudo de estanqueidade de gás", True),
    ("Laudo de fachada", True),
    ("Manual do Proprietário", False),
    ("Habite-se", False),
    ("Apólice de seguro", True),
)


def criar_tipos(apps, schema_editor):
    Condominio = apps.get_model("condominios", "Condominio")
    TipoDocumento = apps.get_model("governanca", "TipoDocumento")

    for condominio in Condominio.objects.all():
        for nome, exige in TIPOS_OBRIGATORIOS:
            tipo, criado = TipoDocumento.objects.get_or_create(
                condominio=condominio,
                nome=nome,
                defaults={
                    "exige_validade": exige,
                    "antecedencia_alerta_padrao_dias": 30,
                    "ativo": True,
                },
            )
            if not criado and tipo.exige_validade != exige:
                tipo.exige_validade = exige
                tipo.save(update_fields=["exige_validade"])


def apagar_tipos(apps, schema_editor):
    """Volta atrás só no que esta migração criou.

    O tipo pode ter sido ligado a documentos de verdade depois; apagar tudo
    levaria o histórico junto. Por isso a volta não remove nada — o tipo que
    sobrar é inofensivo, e apagar registro de gente não é trabalho de migração.
    """
    return None


class Migration(migrations.Migration):

    dependencies = [
        ("inspecao", "0001_initial"),
        ("governanca", "0001_initial"),
        ("condominios", "0008_condominio_cor_principal"),
    ]

    operations = [
        migrations.RunPython(criar_tipos, apagar_tipos),
    ]
