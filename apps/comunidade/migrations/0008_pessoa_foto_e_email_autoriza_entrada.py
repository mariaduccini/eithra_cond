from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("comunidade", "0007_pessoa_codigo_entrega"),
    ]

    operations = [
        migrations.AddField(
            model_name="pessoa",
            name="email_autoriza_entrada",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "O morador declarou que autoriza visitas por este e-mail. Só "
                    "os pedidos de entrada vindos de um e-mail marcado assim são "
                    "aceitos pela portaria. Sem esta marca, o pedido precisa de "
                    "confirmação."
                ),
                verbose_name="Autoriza entrada por este e-mail",
            ),
        ),
        migrations.AddField(
            model_name="pessoa",
            name="foto_storage_provider",
            field=models.CharField(
                blank=True,
                default="",
                max_length=40,
                verbose_name="provedor da foto",
            ),
        ),
        migrations.AddField(
            model_name="pessoa",
            name="foto_storage_bucket",
            field=models.CharField(
                blank=True,
                default="",
                max_length=120,
                verbose_name="bucket da foto",
            ),
        ),
        migrations.AddField(
            model_name="pessoa",
            name="foto_storage_key",
            field=models.CharField(
                blank=True,
                default="",
                max_length=255,
                verbose_name="referência da foto",
            ),
        ),
        migrations.AddField(
            model_name="pessoa",
            name="foto_autorizada_portaria",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "Só com esta autorização a foto do morador aparece na "
                    "portaria. Desmarcar esconde a foto na hora."
                ),
                verbose_name="Foto autorizada para a portaria",
            ),
        ),
        migrations.AddField(
            model_name="pessoa",
            name="foto_autorizada_em",
            field=models.DateField(
                blank=True,
                help_text="Quando o morador autorizou o uso da foto na portaria.",
                null=True,
                verbose_name="Foto autorizada em",
            ),
        ),
        migrations.AddField(
            model_name="pessoa",
            name="foto_autorizacao_como",
            field=models.CharField(
                blank=True,
                default="",
                help_text=(
                    'Como a autorização foi dada. Ex.: "termo assinado", '
                    '"e-mail de 10/12".'
                ),
                max_length=120,
                verbose_name="Autorização da foto por",
            ),
        ),
    ]
