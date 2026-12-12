"""Páginas de erro, o manifest e o service worker no nível do projeto.

Cada página de erro reaproveita o shell visual do Eithra para manter a
identidade mesmo quando algo dá errado. As mensagens são humanas e não expõem
detalhes técnicos ao usuário final.

Além delas, este módulo serve o que transforma o Eithra em aplicativo no
celular: o manifest, que o sistema lê ao "Adicionar à tela inicial", e o
service worker, que guarda as telas para o app abrir mesmo sem internet.
"""
from django.conf import settings
from django.contrib.staticfiles import finders
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render


def manifest(request: HttpRequest) -> JsonResponse:
    """O manifest do aplicativo instalável no celular.

    Traz os ícones que o Android usa para montar o atalho — inclusive o
    "maskable", que é o que permite ao sistema recortar o ícone no formato da
    launcher sem cortar a logo. O endereço dos ícones é montado a partir de
    STATIC_URL, e não pelo armazenamento de estáticos: assim o manifest não
    depende de o collectstatic ter rodado para ser montado.
    """
    return JsonResponse(
        {
            "id": "/",
            "name": "Eithra",
            "short_name": "Eithra",
            "description": "Eithra — gestão condominial",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "background_color": "#f7f6f9",
            "theme_color": "#36545b",
            "lang": "pt-BR",
            "dir": "ltr",
            "categories": ["business", "productivity"],
            "icons": [
                {
                    "src": f"{settings.STATIC_URL}img/pwa/icone-192.png",
                    "sizes": "192x192",
                    "type": "image/png",
                    "purpose": "any",
                },
                {
                    "src": f"{settings.STATIC_URL}img/pwa/icone-512.png",
                    "sizes": "512x512",
                    "type": "image/png",
                    "purpose": "any",
                },
                {
                    "src": f"{settings.STATIC_URL}img/pwa/icone-maskable-512.png",
                    "sizes": "512x512",
                    "type": "image/png",
                    "purpose": "maskable",
                },
            ],
            "shortcuts": [
                {"name": "Portaria", "url": "/portaria/"},
                {"name": "Prédio", "url": "/predio/"},
            ],
        },
        content_type="application/manifest+json",
    )


def service_worker(request: HttpRequest) -> HttpResponse:
    """O service worker, servido na raiz para poder comandar o site inteiro.

    Um arquivo guardado em /static/js/ só teria alcance sobre /static/. Servido
    em /sw.js, ele passa a valer para todas as telas do Eithra. O cabeçalho
    Service-Worker-Allowed confirma esse alcance, e o no-cache impede que o
    navegador guarde uma versão antiga do worker e deixe de aplicar a nova.
    """
    caminho = finders.find("js/eithra-sw.js")
    if not caminho:
        raise Http404("O service worker não foi encontrado.")
    with open(caminho, "rb") as arquivo:
        conteudo = arquivo.read()
    resposta = HttpResponse(conteudo, content_type="text/javascript")
    resposta["Service-Worker-Allowed"] = "/"
    resposta["Cache-Control"] = "no-cache"
    return resposta


def offline(request: HttpRequest) -> HttpResponse:
    """A tela mostrada quando o celular está sem internet.

    Fica fora do shell do sistema de propósito: a página precisa abrir mesmo
    com o cache incompleto, então ela não pede CSS, fonte nem script de fora.
    """
    return render(request, "errors/offline.html")


def permission_denied_view(
    request: HttpRequest, exception: Exception | None = None
) -> HttpResponse:
    """403 — o acesso existe, mas não é permitido para este usuário."""
    return render(request, "errors/403.html", status=403)


def page_not_found_view(
    request: HttpRequest, exception: Exception | None = None
) -> HttpResponse:
    """404 — o conteúdo não existe ou não é acessível a este usuário."""
    return render(request, "errors/404.html", status=404)


def server_error_view(request: HttpRequest) -> HttpResponse:
    """500 — falha inesperada na aplicação."""
    return render(request, "errors/500.html", status=500)
