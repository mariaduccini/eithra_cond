"""Configuração do app de inspeção do prédio.

O Inspetor confere o condomínio pelas fichas — incêndio, inspeção predial,
SPDA, gás, fachada e o geral — e entrega uma lista única de achados por
gravidade. Ele fica em um app próprio porque olha para vários domínios ao mesmo
tempo — documentos, equipamentos, planos, contratos e demandas — sem que nenhum
deles precise olhar de volta.

A leitura é determinística: quem decide o que está vencido, sem documento ou sem
preventiva são as regras, nunca a IA. A IA local só escreve o resumo em
linguagem simples e as perguntas para a síndica.
"""
from django.apps import AppConfig


class InspecaoConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.inspecao"
    verbose_name = "Inspeção do prédio"
