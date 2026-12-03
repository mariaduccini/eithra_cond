"""Apoio aos testes do Inspetor do prédio.

Reúne só o que os testes repetem: condomínios, pessoas, vínculos e os cadastros
que as regras leem — tipos e documentos, equipamentos e planos, contratos e
demandas. Nenhum dado real entra aqui: nomes, títulos e datas são de teste.

As regras recebem o dia de referência, então os testes usam ``HOJE`` em vez do
relógio: a conferência não depende de quando o teste roda.
"""
import tempfile
from datetime import date, timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import override_settings

from apps.cadastros.models import Equipamento, Fornecedor, LocalOperacional, TipoEquipamento
from apps.condominios.constants import Papel
from apps.condominios.models import AcessoUsuarioCondominio, Condominio
from apps.core import backup_verificacao
from apps.demandas.models import Demanda
from apps.governanca.models import (
    ContratoFornecedor,
    DocumentoOperacional,
    TipoDocumento,
)
from apps.manutencoes.models import PlanoPreventivo

# O dia de referência dos testes. Nada aqui lê o relógio.
HOJE = date(2026, 6, 15)


class BackupJaVerificadoMixin:
    """Tira o aviso de backup do caminho dos testes de domínio.

    O Inspetor avisa quando o backup anda sem conferência — um achado do
    sistema inteiro, que aparece em toda conferência e poluiria as asserções
    das regras de documentos, equipamentos e demandas. Aqui se registra uma
    verificação recente e bem-sucedida num diretório de logs temporário, que
    some no fim do teste. O aviso em si tem testes próprios.
    """

    def registrar_backup_verificado(self):
        self._pasta_de_logs = tempfile.TemporaryDirectory()
        self.addCleanup(self._pasta_de_logs.cleanup)
        self._ajuste_de_logs = override_settings(
            EITHRA_LOGS_DIR=Path(self._pasta_de_logs.name)
        )
        self._ajuste_de_logs.enable()
        self.addCleanup(self._ajuste_de_logs.disable)
        backup_verificacao.registrar(ok=True)


def criar_condominio(nome="Condomínio de Teste"):
    """Um condomínio de teste, sempre novo."""
    return Condominio.objects.create(nome=nome)


def criar_pessoa(email, nome="Pessoa de Teste"):
    """Uma pessoa de teste. Nunca usa dados reais."""
    return get_user_model().objects.create_user(
        email=email, password="senha-forte-123", full_name=nome
    )


def criar_vinculo(usuario, condominio, papel=Papel.SINDICA, ativo=True):
    """Liga uma pessoa a um condomínio, com o papel exercido lá."""
    return AcessoUsuarioCondominio.objects.create(
        usuario=usuario, condominio=condominio, papel=papel, ativo=ativo
    )


def criar_local(condominio, nome="Casa de máquinas"):
    """Um lugar do condomínio, para o equipamento e o plano citarem."""
    return LocalOperacional.objects.create(condominio=condominio, nome=nome)


def criar_tipo_documento(condominio, nome, exige_validade=True, **campos):
    """Um tipo de documento de teste. Casa com as regras pelo nome."""
    return TipoDocumento.objects.create(
        condominio=condominio,
        nome=nome,
        exige_validade=exige_validade,
        **campos,
    )


def criar_documento(condominio, criado_por, tipo, validade=None, **campos):
    """Um documento ativo do tipo informado, com a validade que o teste quiser."""
    return DocumentoOperacional.objects.create(
        condominio=condominio,
        criado_por=criado_por,
        tipo_documento=tipo,
        titulo=campos.pop("titulo", tipo.nome),
        data_validade=validade,
        **campos,
    )


def criar_tipo_equipamento(condominio, nome):
    """Um tipo de equipamento do condomínio."""
    return TipoEquipamento.objects.create(condominio=condominio, nome=nome)


def criar_equipamento(condominio, nome="Bomba de recalque", local=None, tipo=None, **campos):
    """Um equipamento ativo do condomínio."""
    return Equipamento.objects.create(
        condominio=condominio,
        nome=nome,
        local=local,
        tipo_equipamento=tipo,
        **campos,
    )


def criar_plano(condominio, criado_por, proxima, equipamento=None, local=None, **campos):
    """Um plano preventivo ativo com a próxima data que o teste escolher."""
    return PlanoPreventivo.objects.create(
        condominio=condominio,
        criado_por=criado_por,
        titulo=campos.pop("titulo", "Revisão preventiva"),
        equipamento=equipamento,
        local=local,
        proxima_data_prevista=proxima,
        **campos,
    )


def criar_fornecedor(condominio, nome="Fornecedor de Teste"):
    """Um fornecedor do condomínio, para o contrato citar."""
    return Fornecedor.objects.create(condominio=condominio, nome_razao_social=nome)


def criar_contrato(condominio, criado_por, data_fim, objeto="Manutenção de elevadores", **campos):
    """Um contrato ativo do condomínio, com o fim que o teste escolher."""
    fornecedor = campos.pop("fornecedor", None) or criar_fornecedor(condominio)
    return ContratoFornecedor.objects.create(
        condominio=condominio,
        criado_por=criado_por,
        fornecedor=fornecedor,
        objeto=objeto,
        data_inicio=campos.pop("data_inicio", data_fim - timedelta(days=365)),
        data_fim=data_fim,
        **campos,
    )


def criar_demanda(condominio, criado_por, titulo="Demanda de teste", **campos):
    """Uma demanda do condomínio, do jeito que o teste precisar."""
    return Demanda.objects.create(
        condominio=condominio,
        criado_por=criado_por,
        titulo=titulo,
        **campos,
    )
