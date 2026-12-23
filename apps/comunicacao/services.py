"""Operações do domínio de comunicação.

Escrever, revisar e gerar o card de um comunicado sempre gravam o histórico da
comunicação na mesma transação: ou o comunicado e sua memória mudam juntos, ou
nada muda. Nenhuma regra de tela mora aqui — a view traduz o que a gestão decidiu,
e o domínio decide, aplica e registra.

Comunicação é uma capacidade transversal, e não um dono de dados: quando o
comunicado parte de uma demanda ou de uma manutenção, ele apenas aponta para a
origem. Ao gerar o card, registra-se um único evento na origem — "Card enviado
aos moradores" —, e nunca se copia para lá o histórico que é da comunicação.
"""
from __future__ import annotations

import re

from datetime import timedelta
from difflib import SequenceMatcher

from django.db import transaction
from django.utils import timezone

from apps.condominios import logo as logo_do_condominio
from apps.core import llm
from apps.core.arquivos import calcular_hash

from . import arquivos, cartao, layout_predio
from .constants import (
    EstiloDeFechamento,
    LIMITE_DA_MENSAGEM_DO_PREDIO,
    LIMITE_DA_NOTA,
    LIMITE_DO_BLOCO_DE_APOIO,
    LIMITE_DO_FECHAMENTO,
    LIMITE_DO_ITEM_DA_LISTA,
    LIMITE_DO_SELO,
    LIMITE_DO_TITULO,
    LIMITE_DO_TITULO_DA_LISTA,
    MAXIMO_DE_ITENS_NA_LISTA,
    LayoutComunicado,
    ModeloComunicado,
    OrigemComunicado,
    OrientacaoDoCard,
    PublicoComunicado,
    StatusComunicacao,
    TipoDeAvisoProgramado,
    TipoEventoComunicacao,
    TomDoSelo,
    icone_do_catalogo,
)
from .models import Comunicacao, HistoricoComunicacao

# A descrição do evento cabe no histórico como uma frase curta.
LIMITE_DO_EVENTO = 255

# Marca de "o chamador não falou sobre este campo". É diferente de ``None``, que
# é uma decisão: limpar a data ou trocar o público. Sem essa distinção, abrir e
# salvar o formulário antigo apagaria o que ninguém pediu para apagar — e o
# histórico registraria uma mudança que não houve.
_NAO_INFORMADO = object()

# O nome de cada campo na frase do histórico. O evento fala a mesma língua da tela.
ROTULOS_DOS_CAMPOS = {
    "titulo": "título",
    "mensagem": "mensagem",
    "local": "local",
    "periodo": "data",
    "publico": "público",
    "publico_descricao": "detalhe do público",
    "modelo": "modelo",
    "orientacao": "orientação",
    "tipo_do_aviso": "tipo do aviso",
    "evento_inicio": "início do evento",
    "evento_fim": "fim do evento",
    "areas_afetadas": "áreas afetadas",
    "o_que_fazer": "o que fazer",
    "layout": "modelo do desenho",
    "icone_assunto": "ícone do assunto",
    "selo": "selo",
    "tom_do_selo": "tom do selo",
    "icone_mensagem": "ícone da mensagem",
    "bloco_apoio": "bloco de apoio",
    "icone_apoio": "ícone do apoio",
    "lista_titulo": "título da lista",
    "itens_lista": "itens da lista",
    "nota": "nota",
    "fechamento": "fechamento",
    "estilo_fechamento": "estilo do fechamento",
    "valido_ate": "válido até",
}


class ErroDeComunicacao(Exception):
    """Uma decisão do domínio de comunicação que a gestão precisa saber."""


def _texto(valor: str | None) -> str:
    """Colapsa espaços e devolve string vazia quando não há conteúdo."""
    return " ".join((valor or "").split())


def _texto_longo(valor: str | None) -> str:
    """Preserva os parágrafos de um texto livre, sem espaços nas pontas."""
    return (valor or "").strip()


def _nome_de(usuario) -> str:
    """O nome pelo qual a pessoa é reconhecida no histórico."""
    if usuario is None:
        return "Sem responsável"
    return (
        getattr(usuario, "full_name", "")
        or getattr(usuario, "short_name", "")
        or getattr(usuario, "email", "")
        or "Sem responsável"
    )


def _periodo_por_extenso(valor) -> str:
    """A data como a gestão a lê, ou a ausência dela."""
    return valor.strftime("%d/%m/%Y") if valor else "sem data"


def _registrar(
    comunicacao,
    usuario,
    tipo_evento,
    descricao: str,
    *,
    anteriores=None,
    novos=None,
) -> HistoricoComunicacao:
    """Acrescenta um evento ao histórico. Nunca reescreve o que já existe."""
    return HistoricoComunicacao.objects.create(
        comunicacao=comunicacao,
        usuario=usuario,
        tipo_evento=tipo_evento,
        descricao=descricao[:LIMITE_DO_EVENTO],
        dados_anteriores=anteriores,
        dados_novos=novos,
    )


@transaction.atomic
def criar_comunicacao(
    *,
    condominio,
    criado_por,
    titulo: str,
    mensagem: str = "",
    local: str = "",
    periodo=None,
    publico: str = PublicoComunicado.TODOS,
    publico_descricao: str = "",
    modelo: str = ModeloComunicado.AVISO,
    orientacao: str = OrientacaoDoCard.VERTICAL,
    tipo_do_aviso: str = "",
    evento_inicio=None,
    evento_fim=None,
    areas_afetadas: str = "",
    o_que_fazer: str = "",
    origem_tipo: str = OrigemComunicado.AVULSO,
    origem_demanda=None,
    origem_manutencao=None,
    layout: str = LayoutComunicado.PREDIO,
    icone_assunto: str = "",
    selo: str = "",
    tom_do_selo: str = TomDoSelo.PADRAO,
    icone_mensagem: str = "",
    bloco_apoio: str = "",
    icone_apoio: str = "",
    lista_titulo: str = "",
    itens_lista=None,
    nota: str = "",
    fechamento: str = "",
    estilo_fechamento: str = EstiloDeFechamento.PILULA,
    foto: str = "",
    foto_mime_type: str = "",
    valido_ate=None,
    comunicado_anterior=None,
) -> Comunicacao:
    """Registra o comunicado como rascunho e nasce o primeiro evento do histórico.

    O comunicado nasce rascunho: o texto é escrito e revisado antes de o card
    existir. A origem é referência — a demanda ou a manutenção continua sendo a
    dona daqueles dados, e nada dela é copiado para cá.
    """
    comunicacao = Comunicacao(
        condominio=condominio,
        modelo=modelo,
        orientacao=orientacao,
        titulo=titulo,
        mensagem=mensagem,
        local=local,
        periodo=periodo,
        publico=publico,
        publico_descricao=publico_descricao,
        tipo_do_aviso=tipo_do_aviso,
        evento_inicio=evento_inicio,
        evento_fim=evento_fim,
        areas_afetadas=areas_afetadas,
        o_que_fazer=o_que_fazer,
        origem_tipo=origem_tipo,
        origem_demanda=origem_demanda,
        origem_manutencao=origem_manutencao,
        layout=layout,
        icone_assunto=icone_assunto or icone_do_catalogo(""),
        selo=selo,
        tom_do_selo=tom_do_selo,
        icone_mensagem=icone_mensagem or icone_do_catalogo(""),
        bloco_apoio=bloco_apoio,
        icone_apoio=icone_apoio or "info",
        lista_titulo=lista_titulo,
        itens_lista=list(itens_lista or []),
        nota=nota,
        fechamento=fechamento,
        estilo_fechamento=estilo_fechamento,
        foto=foto,
        foto_mime_type=foto_mime_type,
        valido_ate=valido_ate,
        comunicado_anterior=comunicado_anterior,
        status=StatusComunicacao.RASCUNHO,
        criado_por=criado_por,
    )
    comunicacao.full_clean()
    comunicacao.save()
    _registrar(comunicacao, criado_por, TipoEventoComunicacao.CRIADA, "Comunicado criado")
    return comunicacao


@transaction.atomic
def editar_comunicacao(
    comunicacao,
    *,
    usuario,
    titulo=_NAO_INFORMADO,
    mensagem=_NAO_INFORMADO,
    local=_NAO_INFORMADO,
    periodo=_NAO_INFORMADO,
    publico=_NAO_INFORMADO,
    publico_descricao=_NAO_INFORMADO,
    modelo=_NAO_INFORMADO,
    orientacao=_NAO_INFORMADO,
    tipo_do_aviso=_NAO_INFORMADO,
    evento_inicio=_NAO_INFORMADO,
    evento_fim=_NAO_INFORMADO,
    areas_afetadas=_NAO_INFORMADO,
    o_que_fazer=_NAO_INFORMADO,
    layout=_NAO_INFORMADO,
    icone_assunto=_NAO_INFORMADO,
    selo=_NAO_INFORMADO,
    tom_do_selo=_NAO_INFORMADO,
    icone_mensagem=_NAO_INFORMADO,
    bloco_apoio=_NAO_INFORMADO,
    icone_apoio=_NAO_INFORMADO,
    lista_titulo=_NAO_INFORMADO,
    itens_lista=_NAO_INFORMADO,
    nota=_NAO_INFORMADO,
    fechamento=_NAO_INFORMADO,
    estilo_fechamento=_NAO_INFORMADO,
    valido_ate=_NAO_INFORMADO,
) -> Comunicacao:
    """Revisa o comunicado e registra, no histórico, o que mudou de verdade.

    Só o campo que o chamador tocou é comparado: o que ninguém pediu para mudar
    continua como estava, e o histórico não registra edição que não houve.
    """
    novos_valores = {
        "titulo": titulo,
        "mensagem": mensagem,
        "local": local,
        "periodo": periodo,
        "publico": publico,
        "publico_descricao": publico_descricao,
        "modelo": modelo,
        "orientacao": orientacao,
        "tipo_do_aviso": tipo_do_aviso,
        "evento_inicio": evento_inicio,
        "evento_fim": evento_fim,
        "areas_afetadas": areas_afetadas,
        "o_que_fazer": o_que_fazer,
        "layout": layout,
        "icone_assunto": icone_assunto,
        "selo": selo,
        "tom_do_selo": tom_do_selo,
        "icone_mensagem": icone_mensagem,
        "bloco_apoio": bloco_apoio,
        "icone_apoio": icone_apoio,
        "lista_titulo": lista_titulo,
        "itens_lista": itens_lista,
        "nota": nota,
        "fechamento": fechamento,
        "estilo_fechamento": estilo_fechamento,
        "valido_ate": valido_ate,
    }

    anteriores: dict[str, str] = {}
    posteriores: dict[str, str] = {}
    rotulos_alterados: list[str] = []

    for campo, valor in novos_valores.items():
        if valor is _NAO_INFORMADO:
            continue
        atual = getattr(comunicacao, campo)
        if atual == valor:
            continue
        anteriores[campo] = _como_texto(campo, atual)
        posteriores[campo] = _como_texto(campo, valor)
        rotulos_alterados.append(ROTULOS_DOS_CAMPOS[campo])
        setattr(comunicacao, campo, valor)

    if rotulos_alterados:
        comunicacao.full_clean()
        comunicacao.save()
        _registrar(
            comunicacao,
            usuario,
            TipoEventoComunicacao.EDITADA,
            "Comunicado revisado: " + ", ".join(rotulos_alterados),
            anteriores=anteriores,
            novos=posteriores,
        )
    return comunicacao


@transaction.atomic
def gerar_card(comunicacao, *, usuario) -> Comunicacao:
    """Desenha o PNG do comunicado, guarda-o e o torna pronto para compartilhar.

    Este é o portal único que produz o arquivo final: o desenho, a guarda no
    bucket, a referência no banco, o evento na comunicação e a lembrança na
    origem acontecem aqui — e em nenhum outro lugar. Nenhuma view gera card por
    conta própria.

    O desenho é o do layout escolhido: o modelo do prédio desenha a página A4
    escura; o modelo simples, o card antigo. O arquivo vai para o bucket antes de
    a referência existir: uma falha de armazenamento não deixa um comunicado
    apontando para um card que não subiu.
    """
    conteudo = desenhar_png(comunicacao)

    provedor, chave = arquivos.guardar_cartao(
        comunicacao=comunicacao, conteudo=conteudo
    )

    comunicacao.storage_provider = provedor.nome
    comunicacao.storage_bucket = provedor.bucket
    comunicacao.storage_key = chave
    comunicacao.mime_type = arquivos.MIME_DO_CARD
    comunicacao.tamanho_bytes = len(conteudo)
    comunicacao.sha256 = calcular_hash(conteudo)
    comunicacao.status = StatusComunicacao.PRONTA
    comunicacao.gerado_em = timezone.now()
    comunicacao.save()

    _registrar(
        comunicacao,
        usuario,
        TipoEventoComunicacao.IMAGEM_GERADA,
        "Card gerado e guardado",
    )
    _lembrar_na_origem(comunicacao, usuario)
    return comunicacao


def desenhar_png(comunicacao, *, logo_bytes=None, foto_bytes=None) -> bytes:
    """O PNG do comunicado, no desenho do layout escolhido."""
    if comunicacao.e_do_predio:
        return layout_predio.desenhar_png(
            comunicacao,
            logo_bytes=logo_bytes if logo_bytes is not None else _logo(comunicacao),
            foto_bytes=foto_bytes if foto_bytes is not None else _foto(comunicacao),
        )
    return cartao.desenhar_cartao(
        comunicacao=comunicacao,
        logo_bytes=logo_bytes if logo_bytes is not None else _logo(comunicacao),
    )


def desenhar_pdf(comunicacao, *, logo_bytes=None, foto_bytes=None) -> bytes:
    """O PDF A4 do comunicado, no fundo creme.

    Vale só para o modelo do prédio — o card simples não tem versão de imprimir.
    """
    return layout_predio.desenhar_pdf(
        comunicacao,
        logo_bytes=logo_bytes if logo_bytes is not None else _logo(comunicacao),
        foto_bytes=foto_bytes if foto_bytes is not None else _foto(comunicacao),
    )


def _logo(comunicacao) -> bytes | None:
    """Os bytes da logo do condomínio, quando existir."""
    try:
        return logo_do_condominio.conteudo(comunicacao.condominio)
    except Exception:  # noqa: BLE001 - a logo é acessório; sem ela, nada quebra
        return None


def _foto(comunicacao) -> bytes | None:
    """Os bytes da foto do comunicado, quando houver — nunca do card simples."""
    if not comunicacao.tem_foto:
        return None
    try:
        return arquivos.provedor_dos_cartoes().baixar(key=comunicacao.foto)
    except Exception:  # noqa: BLE001 - a foto é opcional; sem ela, desenha o ícone
        return None


def gerar_foto(comunicacao, *, conteudo: bytes, nome: str = "foto.png", mime_type: str = "image/png") -> Comunicacao:
    """Guarda a foto do comunicado no bucket privado e registra a referência.

    A foto ocupa o lugar do ícone da mensagem quando existe. O arquivo vai para
    o bucket antes de a referência existir, como o card.
    """
    chave = arquivos.montar_chave(comunicacao=comunicacao, nome=f"foto-{nome}")
    provedor = arquivos.provedor_dos_cartoes()
    provedor.enviar(key=chave, conteudo=conteudo, content_type=mime_type)
    comunicacao.foto = chave
    comunicacao.foto_mime_type = mime_type
    comunicacao.save()
    return comunicacao


def acesso_temporario(comunicacao, *, validade_segundos: int | None = None) -> str:
    """O acesso curto ao card gerado, para a tela e o download."""
    return arquivos.acesso_temporario(comunicacao, validade_segundos=validade_segundos)


def _lembrar_na_origem(comunicacao, usuario) -> None:
    """Registra, na origem, o único evento que ela recebe: um card saiu.

    O fato pertence à comunicação, e por isso o evento é só a lembrança de que
    ele existiu. O histórico da comunicação não é copiado para o domínio de
    origem.
    """
    dia = (comunicacao.gerado_em or timezone.now()).strftime("%d/%m")
    descricao = f"Card enviado aos moradores em {dia}: {comunicacao.titulo}"

    if comunicacao.origem_tipo == OrigemComunicado.DEMANDA and comunicacao.origem_demanda_id:
        from apps.demandas import services as demandas_services

        demandas_services.registrar_comunicado(
            comunicacao.origem_demanda, usuario, descricao
        )
    elif (
        comunicacao.origem_tipo == OrigemComunicado.MANUTENCAO
        and comunicacao.origem_manutencao_id
    ):
        from apps.manutencoes import services as manutencoes_services

        manutencoes_services.registrar_comunicado(
            comunicacao.origem_manutencao, usuario, descricao
        )


def _como_texto(campo: str, valor) -> str:
    """O valor de um campo como o histórico o guarda — em linguagem comum."""
    if valor is None:
        return ""
    if campo == "periodo":
        return _periodo_por_extenso(valor)
    if campo == "valido_ate":
        return valor.strftime("%d/%m/%Y") if valor else ""
    if campo in ("evento_inicio", "evento_fim"):
        return valor.strftime("%d/%m/%Y %H:%M") if valor else ""
    if campo == "modelo":
        return ModeloComunicado(valor).label if valor else ""
    if campo == "orientacao":
        return OrientacaoDoCard(valor).label if valor else ""
    if campo == "publico":
        return PublicoComunicado(valor).label if valor else ""
    if campo == "tipo_do_aviso":
        return TipoDeAvisoProgramado(valor).label if valor else ""
    if campo == "tom_do_selo":
        return TomDoSelo(valor).label if valor else ""
    if campo == "estilo_fechamento":
        return EstiloDeFechamento(valor).label if valor else ""
    if campo == "layout":
        return LayoutComunicado(valor).label if valor else ""
    if campo == "itens_lista":
        return " · ".join(str(item.get("texto", "")) for item in (valor or []))
    return str(valor)


# -- O comunicado montado pelo texto --------------------------------------------

# O sistema-embutido da leitura: o que a assistente recebe e o que ela devolve.
# É instrução fixa — o modelo só pode responder o JSON pedido, com os ícones do
# catálogo e sem inventar fato, data, empresa ou valor.
SISTEMA_DA_MONTAGEM = (
    "Você monta o texto de um comunicado de condomínio PARA OS MORADORES, em "
    "português do Brasil, com linguagem simples e cordial. Escreva para quem "
    "mora no prédio: diga o que muda para eles — o que acontece, onde, quando e "
    "o que fazer. Traduza o jargão interno em efeito percebido (por exemplo, "
    "\"analisar a vazão para mitigar a pressão\" vira \"pode haver variação na "
    "pressão da água nos próximos dias enquanto ajustamos o sistema\"). NUNCA "
    "cite unidade, nome de morador ou de funcionário, valor, custo, orçamento "
    "ou qualquer detalhe técnico interno. Se o assunto não afeta os moradores "
    "(estudo, orçamento, cotação, conferência de documento, aplicação "
    "financeira), devolva \"sem_impacto\": true e não escreva o comunicado. "
    "Responda APENAS com um objeto JSON, sem texto em volta, com as chaves: "
    "sem_impacto (booleano), titulo (curto, até 3 palavras fortes, em caixa "
    "alta na arte), selo (até 4 palavras, ou vazio), tom_do_selo (\"padrao\", "
    "\"resolvido\" ou \"urgente\"), mensagem (de uma a três frases), bloco_apoio "
    "(uma frase de contexto, ou vazio), lista_titulo (curto, ou vazio), "
    "itens_lista (de 0 a 3 objetos com as chaves icone e texto, texto de até 45 "
    "caracteres), nota (de uma a duas linhas, ou vazio), fechamento (uma frase "
    "de encerramento), icone_assunto, icone_mensagem e icone_apoio (escolhidos "
    "APENAS da lista de ícones permitidos). Nunca invente fato, data, empresa, "
    "valor ou nome próprio que não esteja no texto recebido."
)

# O reforço para quando a gestão decide avisar os moradores apesar de o assunto
# parecer interno: a assistente escreve o comunicado e não devolve sem_impacto.
_INSTRUCAO_MESMO_ASSIM = (
    "\nA gestão já decidiu avisar os moradores mesmo assim: escreva o comunicado "
    "para eles e NÃO devolva sem_impacto verdadeiro."
)

# A lista de ícones permitidos, na língua do modelo.
_ICONES_PARA_O_MODELO = (
    "megafone, aviso, predio, elevador, academia, agua, gota, garrafa, vento, "
    "salitre, alerta, check, info, ferramenta, chave, limpeza, balde, calendario, "
    "relogio, moedas, escudo, piscina, portao, carro, garagem, lixo, energia, "
    "fogo, seguranca, camera, pessoas, porta, obra, inseto, dedetizacao, "
    "encomenda, festa, barulho, ajardinamento, arvore, temperatura, lampada, "
    "tomada, presente, balao"
)

_RE_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_RE_TELEFONE = re.compile(r"\(?\b\d{2}\)?\s?9?\d{4}[-\s]?\d{4}\b")
_RE_CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
# Unidade seguida de um nome próprio: "apto 302 Fulano", "bloco B José". O nome
# pode vir com sobrenomes — "apto 302 Fulano Silva" —, e todos entram na marca:
# deixar o sobrenome de fora ainda seria o nome do morador no card.
_RE_NOME_PROPRIO = r"[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõç]{2,}"
_RE_UNIDADE_NOME = re.compile(
    r"\b(?:apto|apt|apartamento|unidade|ap|casa|bloco|torre|sala|cobertura|loja)"
    r"\.?\s*\d+\s*[A-Za-zÁÉÍÓÚÂÊÔÃÕÇáéíóúâêôãõç]*\s+"
    r"(?:" + _RE_NOME_PROPRIO + r")"
    r"(?:\s+(?:" + _RE_NOME_PROPRIO + r"))*",
    re.IGNORECASE,
)
# Valor em reais: "R$ 5.000", "R$5000,00". Nunca vai para o morador.
_RE_DINHEIRO = re.compile(r"R\$\s*\d[\d.,]*", re.IGNORECASE)
# Código interno do sistema ("D-1234"): é referência de dentro do sistema, e o
# morador não tem como saber o que é.
_RE_CODIGO_INTERNO = re.compile(r"\bD-\s*\d+\b", re.IGNORECASE)
# Cargo de funcionário seguido de nome próprio: "técnico João", "zelador Antônio".
# O nome é sensível a maiúscula de propósito, para a palavra comum depois do
# cargo ("zelador subiu") não cair na marca.
_RE_FUNCIONARIO = re.compile(
    r"\b(?i:t[eé]cnico|funcion[aá]rio|zelador|porteiro|eletricista|"
    r"encanador|s[ií]ndic[oa]|supervisor)\s+"
    r"[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõç]{2,}"
)


def texto_tem_dado_pessoal(texto: str) -> bool:
    """Diz se o texto traz dado pessoal que não pode ir para o elevador.

    A regra é a do comunicado: número de unidade junto de um nome, CPF,
    telefone ou e-mail. Basta um deles para a montagem ser recusada.
    """
    alvo = texto or ""
    return bool(
        _RE_CPF.search(alvo)
        or _RE_EMAIL.search(alvo)
        or _RE_TELEFONE.search(alvo)
        or _RE_UNIDADE_NOME.search(alvo)
    )


def mascarar_dado_pessoal(texto: str) -> str:
    """Troca o dado pessoal por uma marca, no texto que não foi digitado à mão.

    O que vem da demanda ou da manutenção pode trazer a unidade com o nome do
    morador, o nome do funcionário, o código interno do sistema ou um valor: nada
    disso pode ir para a inteligência nem para o card. Aqui a marca substitui —
    diferente de ``texto_tem_dado_pessoal``, que recusa o texto escrito pela
    síndica.
    """
    alvo = texto or ""
    alvo = _RE_CPF.sub("[dado pessoal]", alvo)
    alvo = _RE_EMAIL.sub("[e-mail]", alvo)
    alvo = _RE_TELEFONE.sub("[telefone]", alvo)
    alvo = _RE_DINHEIRO.sub("[valor]", alvo)
    alvo = _RE_CODIGO_INTERNO.sub("[código]", alvo)
    alvo = _RE_FUNCIONARIO.sub("[funcionário]", alvo)
    alvo = _RE_UNIDADE_NOME.sub("[unidade]", alvo)
    return alvo


def montar_da_origem(*, condominio, origem) -> dict:
    """Monta o comunicado, sozinho, a partir do que a origem já sabe.

    A mesma montagem do botão "Montar comunicado", sem a síndica digitar: o
    título e a descrição da origem, o local, a situação, o fornecedor, a previsão
    e as últimas atualizações viram o pedido à assistente. O texto da origem é
    mascarado antes de sair — ele não foi escrito por quem responde pelo prédio.

    Sem inteligência configurada, o título vira o local e a situação em linguagem
    simples, e a mensagem fica para a síndica. Um assunto interno volta com
    ``sem_impacto`` verdadeiro, e nada é escrito.
    """
    texto = _texto_longo(resumo_da_origem(origem))
    base = _campos_minimos_da_origem(origem)
    if not texto:
        return base
    if not llm.disponivel():
        return base

    pedido = mascarar_dado_pessoal(_pedido_da_montagem(texto, origem))
    resposta = llm.pedir_json(
        sistema=SISTEMA_DA_MONTAGEM,
        pedido=pedido,
        modulo="comunicacao",
        condominio=condominio,
    )
    return _campos_da_ia(resposta, base)


def resumo_da_origem(origem) -> str:
    """O resumo curto do que a origem traz, para o campo de texto da tela.

    É o que a síndica vê já preenchido e pode editar: o título e, quando houver,
    o local com a situação e a descrição. Nada de texto cru da demanda.
    """
    referencia = _referencia_da_origem(origem)
    if referencia is None:
        return ""

    partes = [_texto(getattr(referencia, "titulo", ""))]
    local = _nome_do_local(referencia)
    situacao = _situacao(referencia)
    onde = " · ".join(p for p in (local, situacao) if p)
    if onde:
        partes.append(onde)
    descricao = _texto(_descricao_da_origem(referencia))
    if descricao:
        partes.append(descricao)
    from apps.cadastros.dependencias import frase_para_aviso
    impacto = frase_para_aviso(referencia)
    if impacto:
        partes.append("Afeta: " + impacto)
    # O resumo aparece na tela e vai para o formulário: a unidade com nome, o
    # CPF, o telefone ou o valor não podem nem ser vistos nem enviados.
    return mascarar_dado_pessoal(" — ".join(p for p in partes if p))


def data_da_origem(origem):
    """A data prevista da origem, para o período do comunicado já vir preenchido."""
    referencia = _referencia_da_origem(origem)
    if referencia is None:
        return None
    return _previsao_da_referencia(referencia)


def _campos_minimos_da_origem(origem) -> dict:
    """O comunicado que se monta sem inteligência, a partir dos fatos da origem.

    Um modelo fixo: o título é o local e a situação, e a mensagem traz o
    impacto das ligações do prédio quando existe — sem ele, fica em branco,
    para a síndica escrever com as palavras dela.
    """
    referencia = _referencia_da_origem(origem)
    local = _nome_do_local(referencia)
    situacao = _situacao(referencia) if referencia is not None else ""
    titulo = " · ".join(p for p in (local, situacao) if p) or "Comunicado aos moradores"
    from apps.cadastros.dependencias import frase_para_aviso
    return {
        "titulo": titulo[:LIMITE_DO_TITULO].strip(),
        "mensagem": frase_para_aviso(referencia) if referencia is not None else "",
        "icone_assunto": icone_do_catalogo(""),
        "icone_mensagem": icone_do_catalogo(""),
        "tom_do_selo": TomDoSelo.PADRAO,
        "sem_impacto": False,
    }


def _referencia_da_origem(origem):
    """A demanda ou a manutenção por trás do comunicado, ou nada."""
    if not origem:
        return None
    return origem.get("origem_manutencao") or origem.get("origem_demanda")


def montar_por_texto(
    *, condominio, texto: str, origem=None, mesmo_assim: bool = False
) -> dict:
    """Monta o comunicado a partir do que a gestão escreveu.

    Sem inteligência configurada, o texto vira título e mensagem, e o resto fica
    vazio. Com ela, a assistente devolve o JSON pedido — mas os fatos vêm só do
    que o morador escreveu e do contexto da origem; um ícone fora do catálogo
    vira o padrão, e nada é inventado.

    ``mesmo_assim`` é a decisão da síndica de avisar os moradores apesar de o
    assunto parecer interno: a assistente recebe o pedido reforçado para escrever
    o comunicado, e a marca ``sem_impacto`` não volta.

    Recusa, antes de qualquer chamada, o texto que traz dado pessoal.
    """
    limpo = _texto_longo(texto)
    if not limpo:
        raise ErroDeComunicacao("Escreva o que você quer avisar.")
    if texto_tem_dado_pessoal(limpo):
        raise ErroDeComunicacao(
            "O texto tem um dado pessoal (unidade com nome, CPF, telefone ou "
            "e-mail). Escreva sem identificar moradores."
        )

    base = _campos_minimos(limpo)
    if not llm.disponivel():
        return base

    pedido = _pedido_da_montagem(limpo, origem)
    if mesmo_assim:
        pedido += _INSTRUCAO_MESMO_ASSIM
    resposta = llm.pedir_json(
        sistema=SISTEMA_DA_MONTAGEM,
        pedido=pedido,
        modulo="comunicacao",
        condominio=condominio,
    )
    campos = _campos_da_ia(resposta, base)
    if mesmo_assim:
        campos["sem_impacto"] = False
    return campos


def _campos_minimos(texto: str) -> dict:
    """O comunicado que se monta sem inteligência: título e mensagem."""
    return {
        "titulo": texto[:LIMITE_DO_TITULO].strip(),
        "mensagem": texto,
        "icone_assunto": icone_do_catalogo(""),
        "icone_mensagem": icone_do_catalogo(""),
        "tom_do_selo": TomDoSelo.PADRAO,
    }


def _pedido_da_montagem(texto: str, origem) -> str:
    """O pedido: o que o morador escreveu e o que a origem já sabe."""
    partes = [
        f"Texto do morador: {texto}",
        f"Ícones permitidos: {_ICONES_PARA_O_MODELO}.",
    ]
    contexto = contexto_da_origem(origem)
    if contexto:
        partes.append(
            "Fatos da origem (use só estes, e não mencione o que não estiver aqui): "
            + contexto
        )
    return "\n".join(partes)


def _campos_da_ia(resposta, base: dict) -> dict:
    """A resposta da assistente, já saneada contra as regras do comunicado.

    O assunto interno chega como ``sem_impacto``: nesse caso a assistente não
    escreve o comunicado, e a resposta volta como veio — a tela pergunta antes de
    gerar qualquer coisa.
    """
    if not isinstance(resposta, dict):
        return base

    campos = dict(base)
    campos["sem_impacto"] = bool(resposta.get("sem_impacto"))
    if campos["sem_impacto"]:
        return campos
    if (titulo := _texto(resposta.get("titulo")))[:1]:
        campos["titulo"] = titulo[:LIMITE_DO_TITULO]
    if (mensagem := _texto_longo(resposta.get("mensagem"))):
        campos["mensagem"] = mensagem[:LIMITE_DA_MENSAGEM_DO_PREDIO]

    campos["selo"] = _texto(resposta.get("selo"))[:LIMITE_DO_SELO]
    campos["tom_do_selo"] = _tom_valido(resposta.get("tom_do_selo"))
    campos["bloco_apoio"] = _texto(resposta.get("bloco_apoio"))[:LIMITE_DO_BLOCO_DE_APOIO]
    campos["lista_titulo"] = _texto(resposta.get("lista_titulo"))[:LIMITE_DO_TITULO_DA_LISTA]
    campos["itens_lista"] = _itens_da_resposta(resposta.get("itens_lista"))
    campos["nota"] = _texto(resposta.get("nota"))[:LIMITE_DA_NOTA]
    campos["fechamento"] = _texto(resposta.get("fechamento"))[:LIMITE_DO_FECHAMENTO]
    campos["icone_assunto"] = icone_do_catalogo(resposta.get("icone_assunto"))
    campos["icone_mensagem"] = icone_do_catalogo(resposta.get("icone_mensagem"))
    campos["icone_apoio"] = icone_do_catalogo(resposta.get("icone_apoio"))
    return campos


def _tom_valido(valor) -> str:
    """O tom do selo, dentro dos três permitidos; qualquer outro é o padrão."""
    return valor if valor in set(TomDoSelo.values) else TomDoSelo.PADRAO


def _itens_da_resposta(valor) -> list[dict]:
    """Os itens da lista da resposta, no máximo três e com o ícone do catálogo."""
    itens: list[dict] = []
    for item in list(valor or [])[:MAXIMO_DE_ITENS_NA_LISTA]:
        if not isinstance(item, dict):
            continue
        texto = _texto(item.get("texto"))[:LIMITE_DO_ITEM_DA_LISTA]
        if not texto:
            continue
        itens.append({"icone": icone_do_catalogo(item.get("icone")), "texto": texto})
    return itens


def contexto_da_origem(origem) -> str:
    """Os fatos que a origem já sabe, para a montagem usar sem inventar.

    O título e a descrição da origem, o local, o equipamento, o fornecedor
    acionado, a situação, a data prevista e as três últimas atualizações — só o
    que existe. Sem fornecedor, previsão ou atualização, nada é mencionado.
    """
    referencia = _referencia_da_origem(origem)
    if referencia is None:
        return ""

    partes: list[str] = []
    for rotulo, valor in (
        ("título", getattr(referencia, "titulo", "")),
        ("descrição", _descricao_da_origem(referencia)),
        ("local", _nome_do_local(referencia)),
        ("equipamento", _nome_do_equipamento(referencia)),
        ("fornecedor acionado", _nome_fornecedor(referencia)),
        ("situação", _situacao(referencia)),
        ("data prevista", _data_prevista(referencia)),
    ):
        if valor:
            partes.append(f"{rotulo}: {valor}")
    atualizacoes = _ultimas_atualizacoes(referencia)
    if atualizacoes:
        partes.append("últimas atualizações: " + " | ".join(atualizacoes))
    return "; ".join(partes)


def _nome_do_local(referencia) -> str:
    """O nome do lugar apontado pela origem, quando houver."""
    local = getattr(referencia, "local", None) if referencia is not None else None
    return getattr(local, "nome", "") if local is not None else ""


def _nome_do_equipamento(referencia) -> str:
    """O nome do equipamento da origem, quando houver."""
    equipamento = (
        getattr(referencia, "equipamento", None) if referencia is not None else None
    )
    return getattr(equipamento, "nome", "") if equipamento is not None else ""


def _descricao_da_origem(referencia) -> str:
    """A descrição da origem, seja da demanda ou da manutenção."""
    if referencia is None:
        return ""
    return (
        getattr(referencia, "descricao", "")
        or getattr(referencia, "descricao_problema", "")
        or getattr(referencia, "descricao_servico", "")
        or ""
    )


def _ultimas_atualizacoes(referencia) -> list[str]:
    """As três últimas atualizações registradas na origem, da mais nova à antiga."""
    if referencia is None:
        return []
    historico = getattr(referencia, "historico", None)
    if historico is None:
        return []
    try:
        eventos = list(historico.order_by("-data_hora")[:3])
    except Exception:  # noqa: BLE001 - o histórico é acessório à montagem
        return []

    atualizacoes: list[str] = []
    for evento in eventos:
        texto = (
            getattr(evento, "texto_para_morador", "")
            or getattr(evento, "descricao", "")
            or ""
        )
        texto = _texto(str(texto))
        if texto:
            atualizacoes.append(texto)
    return atualizacoes


def _nome_fornecedor(referencia) -> str:
    """O nome do fornecedor acionado, pela razão social ou pelo nome fantasia."""
    fornecedor = getattr(referencia, "fornecedor", None)
    if fornecedor is None:
        return ""
    return (
        getattr(fornecedor, "nome_razao_social", "")
        or getattr(fornecedor, "nome_fantasia", "")
        or ""
    )


def _situacao(referencia) -> str:
    try:
        return referencia.get_status_display()
    except AttributeError:
        return str(getattr(referencia, "status", "") or "")


def _previsao_da_referencia(referencia):
    """A data prevista da origem, seja da demanda ou da manutenção."""
    return (
        getattr(referencia, "data_prevista", None)
        or getattr(referencia, "proxima_data_prevista", None)
        or getattr(referencia, "previsao", None)
    )


def _data_prevista(referencia) -> str:
    data = _previsao_da_referencia(referencia)
    return data.strftime("%d/%m/%Y") if data else ""


# -- Situação resolvida em um toque ---------------------------------------------


@transaction.atomic
def avisar_normalizado(comunicacao, *, usuario) -> Comunicacao:
    """Cria o comunicado que avisa que tudo voltou ao normal.

    Copia o assunto e o ícone do comunicado anterior, marca o selo verde de
    "FUNCIONANDO", escreve a mensagem com check e fecha em frase. O novo
    comunicado aponta para o anterior, para que a volta ao normal fique ligada
    ao aviso que a motivou.
    """
    novo = Comunicacao(
        condominio=comunicacao.condominio,
        modelo=ModeloComunicado.AVISO,
        orientacao=comunicacao.orientacao,
        titulo=comunicacao.titulo,
        mensagem="O serviço foi concluído e tudo voltou ao funcionamento normal.",
        local=comunicacao.local,
        periodo=timezone.localdate(),
        publico=comunicacao.publico,
        publico_descricao=comunicacao.publico_descricao,
        layout=LayoutComunicado.PREDIO,
        icone_assunto=icone_do_catalogo(comunicacao.icone_assunto),
        selo="FUNCIONANDO",
        tom_do_selo=TomDoSelo.RESOLVIDO,
        icone_mensagem="check",
        nota="",
        fechamento="Agradecemos a compreensão de todos.",
        estilo_fechamento=EstiloDeFechamento.FRASE,
        origem_tipo=comunicacao.origem_tipo,
        origem_demanda=comunicacao.origem_demanda,
        origem_manutencao=comunicacao.origem_manutencao,
        comunicado_anterior=comunicacao,
        status=StatusComunicacao.RASCUNHO,
        criado_por=usuario,
    )
    novo.full_clean()
    novo.save()
    _registrar(novo, usuario, TipoEventoComunicacao.CRIADA, "Comunicado de normalização criado")
    return novo


# -- Repetição do mesmo aviso ---------------------------------------------------


def comunicados_parecidos(comunicacao_ou_texto, *, condominio, icone_assunto: str = "", titulo: str = ""):
    """Os comunicados ativos do mesmo condomínio que repetem este assunto.

    Procura os últimos quinze dias: mesmo ícone de assunto ou título parecido
    (semelhança a partir de 0,7). Serve para avisar a gestão antes de publicar
    duas vezes a mesma coisa.
    """
    limite = timezone.now() - timedelta(days=15)
    recentes = (
        Comunicacao.objects.filter(condominio=condominio, ativo=True, criado_em__gte=limite)
        .exclude(pk=getattr(comunicacao_ou_texto, "pk", None))
        .select_related("condominio")
    )
    alvo_titulo = titulo or getattr(comunicacao_ou_texto, "titulo", "")
    alvo_icone = icone_assunto or getattr(comunicacao_ou_texto, "icone_assunto", "")

    parecidos = []
    for outro in recentes:
        mesma_icone = alvo_icone and outro.icone_assunto == alvo_icone
        semelhante = SequenceMatcher(
            None, (alvo_titulo or "").lower(), (outro.titulo or "").lower()
        ).ratio()
        if mesma_icone or semelhante >= 0.7:
            parecidos.append(outro)
    return parecidos


# -- Aviso de normalização ------------------------------------------------------


def precisa_avisar_normalizacao(origem) -> bool:
    """Diz se a origem concluída ainda tem um comunicado a normalizar.

    Vale quando existe um comunicado ligado à origem com tom diferente de
    "resolvido" e sem um comunicado posterior que já avise a volta ao normal.
    """
    comunicacoes = list(getattr(origem, "comunicacoes", []).all()) if hasattr(origem, "comunicacoes") else []
    if not comunicacoes:
        return False
    resolvidos = [c for c in comunicacoes if c.tom_do_selo == TomDoSelo.RESOLVIDO]
    abertos = [c for c in comunicacoes if c.tom_do_selo != TomDoSelo.RESOLVIDO]
    return bool(abertos) and not resolvidos
