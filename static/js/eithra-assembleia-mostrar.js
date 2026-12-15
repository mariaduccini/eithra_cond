// 70 — Escolher o que aparece na assembleia, e as dicas do "ⓘ".
//
// Cada seção pública e cada bloco marcado com data-eithra-ocultavel ganha um
// olhinho. O que estiver escondido não entra no Apresentar nem no PDF. A
// escolha fica guardada neste navegador, por condomínio (nada vai ao servidor).
// Sem escolha guardada, valem os padrões marcados com data-eithra-oculto-padrao.
(function () {
  "use strict";

  document.addEventListener("DOMContentLoaded", function () {
    var raiz = document.querySelector("[data-eithra-assembleia]");
    if (!raiz) {
      return;
    }

    // Dicas: hover na tela normal. No telão o clique abre o painel de detalhe.
    if (window.bootstrap && bootstrap.Tooltip) {
      raiz.querySelectorAll("[data-eithra-dica]").forEach(function (el) {
        var texto = el.getAttribute("data-eithra-dica");
        if (texto) {
          el.setAttribute("title", texto);
          bootstrap.Tooltip.getOrCreateInstance(el, { placement: "top", trigger: "hover focus" });
        }
      });
    }

    if (!raiz.hasAttribute("data-eithra-pode-escolher")) {
      return;
    }

    // A chave leva versão: quando os padrões mudam, a escolha antiga guardada no
    // navegador não pode continuar mandando na tela.
    var chave = "eithra-assembleia-oculto:v2:" + (raiz.getAttribute("data-eithra-condominio") || "");
    var alvos = [];

    // A seção privada (convocação) também ganha olhinho: ela nunca entra no
    // telão, mas some e volta nesta tela como as outras.
    raiz.querySelectorAll("[data-eithra-secao]").forEach(function (secao) {
      if (secao.id && !secao.hasAttribute("data-eithra-vazia")) {
        secao.setAttribute("data-eithra-ocultavel", secao.id);
      }
    });
    raiz.querySelectorAll("[data-eithra-ocultavel]").forEach(function (el) {
      alvos.push(el);
    });

    function ler() {
      try {
        var salvo = window.localStorage.getItem(chave);
        if (salvo !== null) {
          return JSON.parse(salvo) || [];
        }
      } catch (erro) { /* sem armazenamento: usa o padrão */ }
      return alvos
        .filter(function (el) { return el.hasAttribute("data-eithra-oculto-padrao"); })
        .map(function (el) { return el.getAttribute("data-eithra-ocultavel"); });
    }

    function gravar(lista) {
      try {
        window.localStorage.setItem(chave, JSON.stringify(lista));
      } catch (erro) { /* segue só nesta página */ }
    }

    var ocultos = ler();

    function aplicar() {
      alvos.forEach(function (el) {
        var id = el.getAttribute("data-eithra-ocultavel");
        var escondido = ocultos.indexOf(id) !== -1;
        el.classList.toggle("eithra-oculto", escondido);
        var botao = el.eithraOlho;
        if (botao) {
          botao.innerHTML = escondido
            ? '<i class="bx bx-hide" aria-hidden="true"></i> Escondido'
            : '<i class="bx bx-show" aria-hidden="true"></i> Aparece';
          botao.setAttribute("aria-pressed", escondido ? "true" : "false");
        }
      });
      document.querySelectorAll(".eithra-assembleia-atalhos a[href^='#']").forEach(function (atalho) {
        var alvo = document.getElementById(atalho.getAttribute("href").slice(1));
        var some = !!alvo && (alvo.classList.contains("eithra-oculto") || alvo.hasAttribute("data-eithra-vazia"));
        atalho.hidden = some && !document.documentElement.classList.contains("eithra-escolhendo");
      });
    }

    alvos.forEach(function (el) {
      var botao = document.createElement("button");
      botao.type = "button";
      botao.className = "eithra-olho";
      botao.setAttribute("data-eithra-olho", "");
      botao.setAttribute("title", "Mostrar ou esconder no telão e no PDF");
      el.eithraOlho = botao;
      botao.addEventListener("click", function (evento) {
        evento.preventDefault();
        evento.stopPropagation();
        var id = el.getAttribute("data-eithra-ocultavel");
        var i = ocultos.indexOf(id);
        if (i === -1) {
          ocultos.push(id);
        } else {
          ocultos.splice(i, 1);
        }
        gravar(ocultos);
        aplicar();
      });
      var titulo = el.matches("section") ? el.querySelector(":scope > .eithra-assembleia-titulo") : null;
      if (titulo) {
        var lugar = document.createElement("span");
        lugar.className = "eithra-olho-lugar";
        lugar.appendChild(botao);
        titulo.appendChild(lugar);
      } else {
        el.insertBefore(botao, el.firstChild);
      }
    });

    var escolher = document.querySelector("[data-eithra-escolher]");
    if (escolher) {
      escolher.addEventListener("click", function () {
        var ligado = document.documentElement.classList.toggle("eithra-escolhendo");
        escolher.setAttribute("aria-pressed", ligado ? "true" : "false");
        aplicar();
      });
    }

    aplicar();
  });
})();
