/*
 * Tela de "processando": escurece a página e mostra um predinho cujas janelas
 * acendem uma a uma, com a mensagem do que está acontecendo e o tempo passando.
 *
 * Liga sozinho em:
 *   - todo <form method="post"> enviado (depois de 400 ms, para não piscar no que é rápido);
 *   - form, botão de envio ou link com data-eithra-processando="Mensagem".
 * Não liga em: data-eithra-sem-espera, target="_blank", link com download,
 *   envio que outro script cancelou (preventDefault).
 * Para fetch: window.EithraProcessando.durante(promessa, "Lendo o documento…").
 * Também: EithraProcessando.mostrar("…") / EithraProcessando.esconder().
 */
(function () {
  "use strict";

  var ATRASO_MS = 400;
  var DICA_APOS_S = 15;
  var DEMORA_APOS_S = 90;
  var DOWNLOAD_ESCONDE_MS = 4000;

  var CSS = [
    ".eithra-proc{position:fixed;inset:0;z-index:2000;display:none;align-items:center;justify-content:center;",
    "background:rgba(20,22,35,.55);backdrop-filter:blur(2px);-webkit-backdrop-filter:blur(2px)}",
    ".eithra-proc.is-on{display:flex}",
    ".eithra-proc__card{background:var(--bs-body-bg,#fff);color:var(--bs-body-color,#384551);border-radius:16px;",
    "padding:24px 28px;min-width:240px;max-width:min(88vw,360px);text-align:center;box-shadow:0 10px 40px rgba(0,0,0,.25)}",
    ".eithra-proc__msg{font-weight:600;margin:14px 0 4px;font-size:1rem}",
    ".eithra-proc__tempo{font-size:.85rem;opacity:.7;margin:0}",
    ".eithra-proc__dica{font-size:.8rem;opacity:.75;margin:8px 0 0;display:none}",
    ".eithra-proc__dica.is-on{display:block}",
    ".eithra-proc__recarregar{margin-top:10px;display:none}",
    ".eithra-proc__recarregar.is-on{display:inline-block}",
    ".eithra-proc svg .jan{fill:#d9dee3;animation:eithraJanela 2.4s infinite}",
    "@keyframes eithraJanela{0%,100%{fill:#d9dee3}35%,60%{fill:var(--bs-warning,#ffab00)}}",
    "@media (prefers-reduced-motion:reduce){.eithra-proc svg .jan{animation:none;fill:var(--bs-warning,#ffab00)}}"
  ].join("");

  function predinho() {
    var jan = "";
    var n = 0;
    for (var andar = 0; andar < 4; andar++) {
      for (var col = 0; col < 2; col++) {
        var x = 30 + col * 22;
        var y = 22 + andar * 18;
        jan += '<rect class="jan" x="' + x + '" y="' + y + '" width="14" height="10" rx="2" style="animation-delay:' +
          (n * 0.3).toFixed(1) + 's"/>';
        n++;
      }
    }
    return (
      '<svg width="96" height="110" viewBox="0 0 110 110" aria-hidden="true">' +
      '<path d="M22 100V20a14 14 0 0 1 14-14h22a14 14 0 0 1 14 14v80z" fill="var(--bs-primary,#696cff)" opacity=".9"/>' +
      jan +
      '<rect x="46" y="88" width="14" height="12" rx="2" fill="#fff" opacity=".85"/>' +
      '<rect x="10" y="100" width="90" height="4" rx="2" fill="currentColor" opacity=".25"/>' +
      "</svg>"
    );
  }

  var raiz, msgEl, tempoEl, dicaEl, recarregarEl;
  var timerAtraso = null, timerRelogio = null, inicio = 0, ativo = 0;

  function montar() {
    if (raiz) return;
    var estilo = document.createElement("style");
    estilo.textContent = CSS;
    document.head.appendChild(estilo);
    raiz = document.createElement("div");
    raiz.className = "eithra-proc";
    raiz.setAttribute("role", "status");
    raiz.setAttribute("aria-live", "polite");
    raiz.innerHTML =
      '<div class="eithra-proc__card">' + predinho() +
      '<p class="eithra-proc__msg"></p><p class="eithra-proc__tempo"></p>' +
      '<p class="eithra-proc__dica"></p>' +
      '<button type="button" class="btn btn-sm btn-label-secondary eithra-proc__recarregar">Recarregar a página</button>' +
      "</div>";
    document.body.appendChild(raiz);
    msgEl = raiz.querySelector(".eithra-proc__msg");
    tempoEl = raiz.querySelector(".eithra-proc__tempo");
    dicaEl = raiz.querySelector(".eithra-proc__dica");
    recarregarEl = raiz.querySelector(".eithra-proc__recarregar");
    recarregarEl.addEventListener("click", function () { window.location.reload(); });
  }

  function tique() {
    var s = Math.floor((Date.now() - inicio) / 1000);
    tempoEl.textContent = s + " s";
    if (s >= DEMORA_APOS_S) {
      dicaEl.textContent = "Está demorando mais que o normal. Pode esperar ou recarregar a página.";
      dicaEl.classList.add("is-on");
      recarregarEl.classList.add("is-on");
    } else if (s >= DICA_APOS_S) {
      dicaEl.textContent = "Isso pode levar até um minuto. Não feche a página.";
      dicaEl.classList.add("is-on");
    }
  }

  function exibir(mensagem) {
    montar();
    msgEl.textContent = mensagem || "Processando…";
    dicaEl.classList.remove("is-on");
    recarregarEl.classList.remove("is-on");
    inicio = Date.now();
    tempoEl.textContent = "0 s";
    raiz.classList.add("is-on");
    clearInterval(timerRelogio);
    timerRelogio = setInterval(tique, 1000);
  }

  function mostrar(mensagem, atraso) {
    ativo++;
    clearTimeout(timerAtraso);
    if (atraso) {
      timerAtraso = setTimeout(function () { if (ativo > 0) exibir(mensagem); }, atraso);
    } else {
      exibir(mensagem);
    }
  }

  function esconder(tudo) {
    ativo = tudo ? 0 : Math.max(0, ativo - 1);
    if (ativo > 0) return;
    clearTimeout(timerAtraso);
    clearInterval(timerRelogio);
    if (raiz) raiz.classList.remove("is-on");
  }

  function durante(promessa, mensagem) {
    mostrar(mensagem, ATRASO_MS);
    return Promise.resolve(promessa).then(
      function (v) { esconder(); return v; },
      function (e) { esconder(); throw e; }
    );
  }

  function ehDownload(el) {
    return !!(el && (el.hasAttribute("download") || el.hasAttribute("data-eithra-download")));
  }

  function mensagemPadrao(form) {
    if ((form.enctype || "").indexOf("multipart") !== -1) {
      var temArquivo = Array.prototype.some.call(form.querySelectorAll('input[type="file"]'), function (i) {
        return i.files && i.files.length;
      });
      if (temArquivo) return "Enviando o arquivo…";
    }
    return "Salvando…";
  }

  document.addEventListener("submit", function (evento) {
    var form = evento.target;
    if (!(form instanceof HTMLFormElement)) return;
    var quem = evento.submitter || null;
    if (form.hasAttribute("data-eithra-sem-espera") || (quem && quem.hasAttribute("data-eithra-sem-espera"))) return;
    var marcado = (quem && quem.getAttribute("data-eithra-processando")) || form.getAttribute("data-eithra-processando");
    var post = (form.getAttribute("method") || "get").toLowerCase() === "post";
    if (!marcado && !post) return;
    if ((form.getAttribute("target") || "") === "_blank") return;
    var mensagem = marcado || mensagemPadrao(form);
    var download = ehDownload(form) || ehDownload(quem);
    // Outro script pode cancelar o envio depois deste: confere no fim do evento.
    setTimeout(function () {
      if (evento.defaultPrevented) return;
      mostrar(mensagem, ATRASO_MS);
      if (download) setTimeout(function () { esconder(true); }, DOWNLOAD_ESCONDE_MS);
    }, 0);
  });

  function linkQueNavega(el) {
    if (!el || el.tagName !== "A") return false;
    var href = el.getAttribute("href") || "";
    if (!href || href.charAt(0) === "#" || href.toLowerCase().indexOf("javascript:") === 0) return false;
    if (el.hasAttribute("data-bs-toggle") || el.hasAttribute("data-eithra-sem-espera")) return false;
    try {
      var destino = new URL(el.href, window.location.href);
      if (destino.origin !== window.location.origin) return false;
      // Mesmo endereço, só com âncora diferente: não navega.
      if (destino.pathname === window.location.pathname && destino.search === window.location.search && destino.hash) return false;
    } catch (erro) {
      return false;
    }
    return true;
  }

  document.addEventListener("click", function (evento) {
    // Só links que navegam. Botão que chama fetch usa EithraProcessando.durante().
    if (!evento.target.closest) return;
    var el = evento.target.closest("a[data-eithra-processando]");
    var mensagem = el ? el.getAttribute("data-eithra-processando") : "";
    if (!el && document.documentElement.classList.contains("eithra-modo-reuniao")) {
      // 88 — no modo reunião, todo link interno avisa que está abrindo.
      var link = evento.target.closest("a[href]");
      if (linkQueNavega(link)) {
        el = link;
        mensagem = "Abrindo…";
      }
    }
    if (!el) return;
    if (ehDownload(el) || el.getAttribute("target") === "_blank") return;
    if (evento.ctrlKey || evento.metaKey || evento.shiftKey || evento.button !== 0) return;
    setTimeout(function () {
      if (!evento.defaultPrevented) mostrar(mensagem, ATRASO_MS);
    }, 0);
  });

  // Voltar pelo navegador traz a página da memória: a tela não pode ficar presa.
  window.addEventListener("pageshow", function (e) { if (e.persisted) esconder(true); });

  window.EithraProcessando = { mostrar: function (m) { mostrar(m, ATRASO_MS); }, esconder: esconder, durante: durante };
})();
