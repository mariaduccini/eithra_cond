"""Migra os pagamentos de itens de ata para o vínculo único de pagamento.

O ``VinculoDePagamento`` nasce para servir a todos os alvos — manutenção,
demanda, entrega de projeto e item de ata. O ``PagamentoItemAta`` já fazia, só
para atas, o que o vínculo novo passa a fazer para tudo. Esta migração de dados
copia os registros existentes para o modelo novo; a tabela antiga não é
apagada nesta entrega, apenas deixa de ser usada.
"""
from django.db import migrations


def copiar_para_vinculos(apps, schema_editor):
    """Copia cada pagamento de item de ata para um vínculo de item de ata."""
    from apps.balancos.normalizadores import chave_de_comparacao

    PagamentoItemAta = apps.get_model("governanca", "PagamentoItemAta")
    VinculoDePagamento = apps.get_model("balancos", "VinculoDePagamento")

    for pagamento in PagamentoItemAta.objects.all().iterator():
        VinculoDePagamento.objects.create(
            balanco_id=pagamento.balanco_id,
            linha_id=pagamento.linha_id,
            competencia=pagamento.competencia,
            descricao=pagamento.descricao,
            descricao_normalizada=chave_de_comparacao(pagamento.descricao),
            valor=pagamento.valor,
            valor_atribuido=pagamento.valor,
            item_ata_id=pagamento.item_id,
            origem="manual",
        )


def voltar_para_pagamentos_de_ata(apps, schema_editor):
    """Devolve ao modelo antigo os vínculos de item de ata, sem tocar nos outros."""
    PagamentoItemAta = apps.get_model("governanca", "PagamentoItemAta")
    VinculoDePagamento = apps.get_model("balancos", "VinculoDePagamento")

    for vinculo in VinculoDePagamento.objects.filter(
        item_ata__isnull=False
    ).iterator():
        PagamentoItemAta.objects.update_or_create(
            balanco_id=vinculo.balanco_id,
            linha_id=vinculo.linha_id,
            defaults={
                "item_id": vinculo.item_ata_id,
                "descricao": vinculo.descricao,
                "valor": vinculo.valor,
                "competencia": vinculo.competencia,
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ("balancos", "0005_vinculodepagamento"),
        ("governanca", "0010_propostafornecedor"),
    ]

    operations = [
        migrations.RunPython(copiar_para_vinculos, voltar_para_pagamentos_de_ata),
    ]
