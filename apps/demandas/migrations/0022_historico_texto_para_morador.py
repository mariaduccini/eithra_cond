# A atualização ganha um campo próprio para o que o morador vai ler.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("demandas", "0021_alter_demanda_criado_em"),
    ]

    operations = [
        migrations.AddField(
            model_name="historicodemanda",
            name="texto_para_morador",
            field=models.CharField(
                blank=True,
                default="",
                help_text="O texto que o morador lê sobre esta atualização. O "
                "relato interno não é reaproveitado aqui: sem este texto, nada é "
                "oferecido ao morador.",
                max_length=500,
                verbose_name="O que o morador vai ler",
            ),
        ),
    ]
