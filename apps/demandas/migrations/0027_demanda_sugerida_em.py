from django.db import migrations, models


def preencher_sugerida_em(apps, schema_editor):
    """Dá data às demandas já sugeridas para o plano.

    O campo é novo, mas o estado não: quem já estava marcado continua marcado. A
    data da sugestão não foi guardada antes, então vale a da última atualização
    do registro — a melhor aproximação disponível, e melhor que a tela mostre um
    vazio para uma demanda que já está no plano.
    """
    Demanda = apps.get_model("demandas", "Demanda")
    Demanda.objects.filter(sugestao_para_plano=True, sugerida_em__isnull=True).update(
        sugerida_em=models.F("atualizado_em")
    )


class Migration(migrations.Migration):

    dependencies = [
        ("demandas", "0026_demanda_protocolo_fornecedor"),
    ]

    operations = [
        migrations.AddField(
            model_name="demanda",
            name="sugerida_em",
            field=models.DateTimeField(
                blank=True,
                null=True,
                help_text="Quando a gestão sugeriu a demanda para o plano do condomínio.",
                verbose_name="Sugerida em",
            ),
        ),
        migrations.RunPython(preencher_sugerida_em, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="historicodemanda",
            name="tipo_evento",
            field=models.CharField(
                choices=[
                    ("criada", "Demanda criada"),
                    ("status", "Situação alterada"),
                    ("responsavel", "Responsável alterado"),
                    ("prioridade", "Prioridade alterada"),
                    ("prazo", "Prazo alterado"),
                    ("edicao", "Edição"),
                    ("observacao", "Observação"),
                    ("evidencia", "Evidência anexada"),
                    ("acompanhamento", "Acompanhamento atualizado"),
                    ("concluida", "Demanda concluída"),
                    ("cancelada", "Demanda cancelada"),
                    ("comunicado", "Comunicado gerado"),
                    ("manutencao", "Manutenção vinculada"),
                    ("compra", "Compra registrada"),
                    ("pedido_agrupado", "Pedido agrupado"),
                    ("avaliacao", "Avaliação do morador"),
                    ("plano", "Plano do condomínio"),
                ],
                max_length=20,
                verbose_name="Tipo de evento",
            ),
        ),
    ]
