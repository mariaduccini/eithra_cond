/* O service worker do Eithra — o que faz o app abrir como aplicativo e
   continuar útil quando o celular fica sem sinal.

   Ele precisa morar na raiz do site (/sw.js) para poder comandar todas as
   telas; o arquivo abaixo é servido por essa rota. Três ideias sustentam o
   comportamento:

   - estáticos (CSS, scripts, imagens): servem primeiro do cache e a rede só
     completa o que faltou — a tela fica instantânea e funciona sem sinal;
   - telas de navegação: a rede manda, mas a última versão vista fica guardada
     e é mostrada quando não há internet;
   - leituras de dados (o "Prédio agora", por exemplo): a rede manda e, sem
     ela, aparece o último resultado conhecido.

   O que ele nunca guarda: o admin, os arquivos enviados (fotos, contratos,
   PDFs) e o próprio service worker. E, ao chegar na tela de entrada, a sessão
   anterior terminou — as telas guardadas são descartadas, porque podem trazer
   nome de morador e este aparelho pode ser compartilhado.
*/

/* Ao mudar o conteúdo abaixo, troque a versão: o navegador só aplica uma
   revisão nova do worker quando o texto muda. */
var VERSAO = "eithra-2026.12.24";
var CACHE_SHELL = "eithra-shell-" + VERSAO;
var CACHE_PAGINAS = "eithra-paginas-" + VERSAO;

/* O mínimo para o app abrir de qualquer jeito: a tela de sem internet. */
var SHELL = ["/offline/", "/static/img/pwa/icone-192.png"];

self.addEventListener("install", function (evento) {
  evento.waitUntil(
    caches
      .open(CACHE_SHELL)
      .then(function (cache) {
        return cache.addAll(SHELL);
      })
      .then(function () {
        return self.skipWaiting();
      })
  );
});

self.addEventListener("activate", function (evento) {
  evento.waitUntil(
    caches
      .keys()
      .then(function (nomes) {
        return Promise.all(
          nomes.map(function (nome) {
            if (nome !== CACHE_SHELL && nome !== CACHE_PAGINAS) {
              return caches.delete(nome);
            }
            return null;
          })
        );
      })
      .then(function () {
        return self.clients.claim();
      })
  );
});

/* Guarda uma cópia da resposta, se ela for digna de cache. */
function guardar(nomeDoCache, requisicao, resposta) {
  if (!resposta || resposta.status !== 200 || resposta.type === "opaque") {
    return resposta;
  }
  var controle = resposta.headers.get("Cache-Control") || "";
  if (controle.indexOf("no-store") !== -1) {
    return resposta;
  }
  var copia = resposta.clone();
  caches.open(nomeDoCache).then(function (cache) {
    cache.put(requisicao, copia);
  });
  return resposta;
}

/* Descarta as telas guardadas e a cópia da portaria. Chamado quando alguém
   entra no sistema: a sessão anterior terminou, e o aparelho pode ser
   compartilhado. A cópia offline da portaria vive no IndexedDB, que o worker
   também alcança — por isso ela sai junto com as páginas. */
function limparPaginas() {
  var tarefas = [caches.delete(CACHE_PAGINAS)];
  if (self.indexedDB) {
    tarefas.push(
      new Promise(function (resolve) {
        var pedido = self.indexedDB.deleteDatabase("eithra-portaria");
        pedido.onsuccess = function () {
          resolve();
        };
        pedido.onerror = function () {
          resolve();
        };
        pedido.onblocked = function () {
          resolve();
        };
      })
    );
  }
  return Promise.all(tarefas);
}

self.addEventListener("fetch", function (evento) {
  var requisicao = evento.request;
  if (requisicao.method !== "GET") {
    return;
  }

  var endereco = new URL(requisicao.url);
  if (endereco.origin !== self.location.origin) {
    return;
  }
  /* O admin e os arquivos enviados não entram no cache: são dados sensíveis e
     não têm por que ficar guardados no aparelho. */
  if (endereco.pathname.indexOf("/admin/") === 0) {
    return;
  }
  if (endereco.pathname.indexOf("/media/") === 0) {
    return;
  }
  /* O worker e o manifest nunca vêm do cache, senão a revisão nova não pega. */
  if (endereco.pathname === "/sw.js" || endereco.pathname === "/manifest.webmanifest") {
    return;
  }

  /* Estáticos: cache primeiro. */
  if (endereco.pathname.indexOf("/static/") === 0) {
    evento.respondWith(
      caches.match(requisicao).then(function (guardada) {
        if (guardada) {
          return guardada;
        }
        return fetch(requisicao).then(function (resposta) {
          return guardar(CACHE_SHELL, requisicao, resposta);
        });
      })
    );
    return;
  }

  /* Navegação: rede primeiro; sem rede, a última versão da tela; sem ela, o aviso. */
  if (requisicao.mode === "navigate") {
    evento.respondWith(
      fetch(requisicao)
        .then(function (resposta) {
          if (endereco.pathname.indexOf("/conta/entrar") === 0) {
            limparPaginas();
          }
          return guardar(CACHE_PAGINAS, requisicao, resposta);
        })
        .catch(function () {
          return caches.match(requisicao).then(function (guardada) {
            if (guardada) {
              return guardada;
            }
            return caches.match("/offline/").then(function (aviso) {
              return aviso || Response.error();
            });
          });
        })
    );
    return;
  }

  /* Leituras de dados: rede primeiro; sem rede, o último resultado conhecido. */
  evento.respondWith(
    fetch(requisicao)
      .then(function (resposta) {
        return guardar(CACHE_PAGINAS, requisicao, resposta);
      })
      .catch(function () {
        return caches.match(requisicao).then(function (guardada) {
          return guardada || Response.error();
        });
      })
  );
});

/* A notificação que chega com o app fechado (Android). O envio fica no
   servidor; aqui é só o lado que mostra o aviso e abre a tela certa. */
self.addEventListener("push", function (evento) {
  var dados = { titulo: "Eithra", corpo: "Há algo novo no Eithra." };
  if (evento.data) {
    try {
      var recebido = evento.data.json();
      dados.titulo = recebido.titulo || dados.titulo;
      dados.corpo = recebido.corpo || dados.corpo;
      dados.url = recebido.url;
    } catch (erro) {
      dados.corpo = evento.data.text();
    }
  }
  evento.waitUntil(
    self.registration.showNotification(dados.titulo, {
      body: dados.corpo,
      icon: "/static/img/pwa/icone-192.png",
      badge: "/static/img/pwa/icone-192.png",
      data: { url: dados.url || "/" },
    })
  );
});

self.addEventListener("notificationclick", function (evento) {
  evento.notification.close();
  var destino =
    (evento.notification.data && evento.notification.data.url) || "/";
  evento.waitUntil(
    self.clients
      .matchAll({ type: "window", includeUncontrolled: true })
      .then(function (janelas) {
        for (var i = 0; i < janelas.length; i += 1) {
          if (janelas[i].url.indexOf(destino) !== -1 && "focus" in janelas[i]) {
            return janelas[i].focus();
          }
        }
        if (self.clients.openWindow) {
          return self.clients.openWindow(destino);
        }
        return null;
      })
  );
});
