from django.db import migrations, models

from apps.demandas.models import parece_compra


def marcar_demandas_de_compra(apps, schema_editor):
    """Marca como compra as demandas que já falam de compra.

    O campo é novo, mas o critério não: a mesma leitura que a lista já fazia
    pela linguagem do título e da natureza passa a valer como marca guardada.
    Sem isso, toda demanda de compra aberta antes desta migração ficaria fora da
    lista "Para comprar" até alguém marcá-la à mão.
    """
    Demanda = apps.get_model("demandas", "Demanda")
    for demanda in Demanda.objects.all().only("id", "titulo", "tipo_problema"):
        natureza = demanda.get_tipo_problema_display()
        if parece_compra(demanda.titulo, natureza):
            Demanda.objects.filter(pk=demanda.pk).update(e_compra=True)


class Migration(migrations.Migration):

    dependencies = [
        ("demandas", "0027_demanda_sugerida_em"),
    ]

    operations = [
        migrations.AddField(
            model_name="demanda",
            name="e_compra",
            field=models.BooleanField(
                default=False,
                help_text="Marcada quando a demanda pede uma compra.",
                verbose_name="É compra",
            ),
        ),
        migrations.AddField(
            model_name="demanda",
            name="o_que_comprar",
            field=models.CharField(
                blank=True,
                default="",
                help_text="O item ou material a comprar, quando já se sabe.",
                max_length=200,
                verbose_name="O que comprar",
            ),
        ),
        migrations.AddField(
            model_name="demanda",
            name="quantidade",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Quanto é preciso comprar, nas palavras da operação.",
                max_length=60,
                verbose_name="Quantidade",
            ),
        ),
        migrations.AddField(
            model_name="demanda",
            name="valor_estimado",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                help_text="Quanto se estima gastar, quando houver uma estimativa.",
                max_digits=12,
                null=True,
                verbose_name="Valor estimado",
            ),
        ),
        migrations.RunPython(marcar_demandas_de_compra, migrations.RunPython.noop),
    ]
