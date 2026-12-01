"""Apoio aos testes do Eithra Vision.

Reúne só o que os testes repetem: condomínios, pessoas, vínculos, o gravador e
as câmeras. Nenhum dado real entra aqui — nomes, e-mails e endereços são de
teste (o host é o reservado a documentação, nunca uma rede de verdade).

Nenhuma imagem real: quem simula a câmera devolve quadros feitos de números na
hora. O Vision não precisa da foto — só de saber se há variação na tela.
"""
import numpy as np
from django.contrib.auth import get_user_model

from apps.cadastros.models import Equipamento
from apps.condominios.constants import Papel
from apps.condominios.models import AcessoUsuarioCondominio, Condominio
from apps.vision import services
from apps.vision.models import ConfiguracaoCamera

# O endereço que a RFC 5737 reserva para documentação: nunca uma câmera real.
HOST_DE_TESTE = "192.0.2.5"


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


def criar_gravador(condominio, nome="DVR01", host=HOST_DE_TESTE, canais=4, **campos):
    """Um gravador de teste, com os tipos do Vision garantidos."""
    return services.garantir_gravador(
        condominio, nome=nome, host=host, max_canais=canais, **campos
    )


def criar_camera(gravador, canal, **campos):
    """Uma câmera de teste no canal informado, com Equipamento próprio."""
    equipamento = Equipamento.objects.create(
        condominio=gravador.condominio,
        nome=f"{gravador.nome} · canal {canal}",
    )
    return ConfiguracaoCamera.objects.create(
        equipamento=equipamento, gravador=gravador, canal=canal, **campos
    )


def quadro_ruido(semente=0, lado=64):
    """Um quadro com variação — imagem que "está chegando".

    É gerado de números, nunca uma foto. A mesma semente devolve o mesmo quadro
    de propósito: é assim que o teste de congelamento repete a mesma imagem.
    """
    return np.random.default_rng(semente).integers(
        0, 256, (lado, lado, 3), dtype=np.uint8
    )


def quadro_preto(lado=64):
    """Um quadro preto — o que a operação lê como "sem imagem"."""
    return np.zeros((lado, lado, 3), dtype=np.uint8)


def quadro_escuro(semente=3, lado=64):
    """Um quadro quase preto, mas com variação — escuro demais para uso.

    Não é "sem imagem": há sinal (desvio-padrão acima do limite de uniforme),
    mas a luz é baixa demais para a imagem servir. É o caso da madrugada sem
    iluminação, e o Vision o trata como degradada, nunca como falha. Os três
    canais são iguais ao cinza para que a variação sobreviva à média dos canais.
    """
    cinza = np.random.default_rng(semente).integers(
        0, 20, (lado, lado), dtype=np.uint8
    )
    return np.stack([cinza, cinza, cinza], axis=2)

