"""A origem da compra: lançada na tela, lida da nota ou vinda do balancete.

Até aqui a compra não dizia de onde veio: reconhecia-se uma compra importada
pela ponte que o balancete cria — o vínculo da linha com a compra. Esta migração
troca essa leitura indireta por um campo, classificando o que já existe: quem
tem vínculo de balancete é do balancete, quem tem documento anexado é da nota, e
o resto foi lançado na tela.
"""
from django.db import migrations, models


def marcar_origens(apps, schema_editor):
    """Classifica as compras existentes pela ponte que cada uma revela."""
    Compra = apps.get_model("estoque", "Compra")
    DocumentoCompra = apps.get_model("estoque", "DocumentoCompra")
    Vinculo = apps.get_model("balancos", "VinculoDePagamento")

    # A linha do balancete ligada à compra é a prova de que a compra veio dele.
    # O vínculo guarda a competência da linha; o balanço, o mês do balancete.
    competencias = {}
    for compra_id, competencia in (
        Vinculo.objects.filter(compra__isnull=False).values_list(
            "compra_id", "balanco__competencia"
        )
    ):
        competencias.setdefault(compra_id, competencia)

    for compra_id, competencia in competencias.items():
        Compra.objects.filter(pk=compra_id).update(
            origem="balancete",
            competencia_balancete=competencia,
        )

    # O que ainda está como lançada e tem documento anexado nasceu de uma nota.
    com_documento = list(
        DocumentoCompra.objects.values_list("compra_id", flat=True).distinct()
    )
    Compra.objects.filter(pk__in=com_documento, origem="tela").update(origem="nota")


class Migration(migrations.Migration):

    dependencies = [
        ("balancos", "0010_remove_vinculodepagamento_vinculo_um_unico_alvo_and_more"),
        ("estoque", "0005_movimentacaoestoque_retirado_por_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="compra",
            name="origem",
            field=models.CharField(
                choices=[
                    ("tela", "Lançada na tela"),
                    ("nota", "Lida da nota"),
                    ("balancete", "Do balancete"),
                ],
                default="tela",
                help_text=(
                    "Como a compra chegou ao sistema: lançada, lida de nota ou do balancete."
                ),
                max_length=12,
                verbose_name="Origem",
            ),
        ),
        migrations.AddField(
            model_name="compra",
            name="competencia_balancete",
            field=models.DateField(
                blank=True,
                help_text="O primeiro dia do mês do balancete que deu origem à compra.",
                null=True,
                verbose_name="Competência no balancete",
            ),
        ),
        migrations.RunPython(marcar_origens, migrations.RunPython.noop),
    ]
