"""Relê o texto das pranchas do acervo que já estão cadastradas.

A prancha é um PDF de desenho: o que se consegue ler está na legenda, e a
leitura alimenta a consulta "Pergunte ao prédio" (PL2). Este comando percorre
os documentos que têm disciplina e, para cada arquivo, tenta a camada textual
pelo ``pypdf`` e, vazia ela, o OCR local do estoque — nunca a nuvem e nunca a
IA. O que não se lê fica em branco.

Por padrão ele **só mostra**. Com ``--gravar``, o texto lido vai para
``texto_extraido`` do documento (com o CPF mascarado, como o modelo já faz).
"""
from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.core import memoria
from apps.core.storage import ErroDeStorage
from apps.governanca import acervo
from apps.governanca.arquivos import provedor_dos_documentos
from apps.governanca.models import DocumentoOperacional


class Command(BaseCommand):
    help = (
        "Relê o texto das pranchas do acervo já cadastradas. Sem --gravar, "
        "apenas mostra o que a releitura encontraria."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--condominio",
            type=int,
            default=None,
            help="Restringe a releitura a um condomínio (pelo id).",
        )
        parser.add_argument(
            "--gravar",
            action="store_true",
            help="Grava o texto lido; sem esta opção, apenas mostra.",
        )

    def handle(self, *args, **opcoes):
        consulta = (
            acervo.do_acervo()
            .select_related("condominio")
            .prefetch_related("arquivos")
            .order_by("condominio__nome", "disciplina", "titulo")
        )
        if opcoes["condominio"] is not None:
            consulta = consulta.filter(condominio_id=opcoes["condominio"])

        gravar = opcoes["gravar"]
        if not gravar:
            self.stdout.write("Somente leitura. Use --gravar para guardar a releitura.")

        documentos = list(consulta)
        if not documentos:
            self.stdout.write("Nenhuma prancha do acervo para reler.")
            return

        com_texto = sem_arquivo = vazios = falhas = gravados = 0
        for documento in documentos:
            registro = documento.arquivos.order_by("enviado_em").first()
            if registro is None or not registro.storage_key:
                sem_arquivo += 1
                self.stdout.write(f"{_cabecalho(documento)} — sem arquivo")
                continue

            try:
                conteudo = provedor_dos_documentos().baixar(key=registro.storage_key)
            except ErroDeStorage as erro:
                falhas += 1
                self.stderr.write(f"{_cabecalho(documento)} — arquivo inacessível: {erro}")
                continue

            texto = acervo.texto_do_acervo(conteudo=conteudo, mime_type=registro.mime_type)
            if not texto:
                vazios += 1
                self.stdout.write(f"{_cabecalho(documento)} — sem texto legível")
                continue

            com_texto += 1
            self.stdout.write(f"{_cabecalho(documento)} — {len(texto)} caracteres")
            if gravar:
                documento.texto_extraido = texto
                documento.save(update_fields=["texto_extraido", "atualizado_em"])
                memoria.invalidar(documento.condominio)
                gravados += 1

        self.stdout.write(
            f"Pranchas: {len(documentos)}. Com texto: {com_texto}. "
            f"Sem texto: {vazios}. Sem arquivo: {sem_arquivo}. "
            f"Falhas: {falhas}." + (f" Gravados: {gravados}." if gravar else "")
        )


def _cabecalho(documento) -> str:
    """O nome legível da prancha, com o condomínio para localizá-la."""
    prancha = f" [{documento.prancha}]" if documento.prancha else ""
    return f"{documento.condominio.nome} · {documento.titulo}{prancha}"
