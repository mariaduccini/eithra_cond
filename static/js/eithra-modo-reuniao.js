// 72 — Menu recolhível (como no Sneat) e Modo reunião.
//
// Recolher: o menu fica só com ícones; passando o mouse ele abre por cima.
// Modo reunião: recolhe o menu e mostra só o que pode aparecer num telão
// (Assembleia, Prédio, Obras, Acervo técnico). NÃO muda permissão: as outras
// telas continuam no endereço; isto só evita o clique errado na frente de todos.
// O estado fica neste navegador. O <html> já recebe as classes antes do menu
// ser desenhado (script curto no topo do app.html), então não pisca.
(function () {
  "use strict";

  var CHAVE_RECOLHIDO = "eithra-menu-recolhido";
  var CHAVE_REUNIAO = "eithra-modo-reuniao";
  var raiz = document.documentElement;

  function ler(chave) {
    try { return window.localStorage.getItem(chave) === "1"; } catch (erro) { return false; }
  }

  function gravar(chave, ligado) {
    try { window.localStorage.setItem(chave, ligado ? "1" : "0"); } catch (erro) { /* só nesta página */ }
  }

  function telaLarga() {
    var limite = (window.Helpers && window.Helpers.LAYOUT_BREAKPOINT) || 1200;
    return window.innerWidth >= limite;
  }

  function aplicar() {
    var reuniao = ler(CHAVE_REUNIAO);
    var recolhido = reuniao || ler(CHAVE_RECOLHIDO);
    raiz.classList.toggle("eithra-modo-reuniao", reuniao);
    raiz.classList.toggle("layout-menu-collapsed", recolhido && telaLarga());
    document.querySelectorAll("[data-eithra-modo-reuniao]").forEach(function (botao) {
      botao.setAttribute("aria-pressed", reuniao ? "true" : "false");
      botao.classList.toggle("eithra-reuniao-ligado", reuniao);
      var texto = botao.querySelector("[data-eithra-modo-reuniao-texto]");
      if (texto) {
        texto.textContent = reuniao ? "Sair do modo reunião" : "Modo reunião";
      }
    });
    document.querySelectorAll("[data-eithra-recolher-menu]").forEach(function (botao) {
      botao.setAttribute("aria-pressed", recolhido ? "true" : "false");
      botao.setAttribute("aria-label", recolhido ? "Fixar o menu aberto" : "Recolher o menu");
      botao.setAttribute("title", recolhido ? "Fixar o menu aberto" : "Recolher o menu");
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    var menu = document.getElementById("layout-menu");

    document.querySelectorAll("[data-eithra-recolher-menu]").forEach(function (botao) {
      botao.addEventListener("click", function (evento) {
        evento.preventDefault();
        gravar(CHAVE_RECOLHIDO, !ler(CHAVE_RECOLHIDO));
        aplicar();
      });
    });

    document.querySelectorAll("[data-eithra-modo-reuniao]").forEach(function (botao) {
      botao.addEventListener("click", function (evento) {
        evento.preventDefault();
        gravar(CHAVE_REUNIAO, !ler(CHAVE_REUNIAO));
        aplicar();
      });
    });

    // Menu recolhido: passar o mouse abre por cima, sair fecha.
    if (menu) {
      menu.addEventListener("mouseenter", function () {
        if (raiz.classList.contains("layout-menu-collapsed")) {
          raiz.classList.add("layout-menu-hover");
        }
      });
      menu.addEventListener("mouseleave", function () {
        raiz.classList.remove("layout-menu-hover");
      });
    }

    window.addEventListener("resize", aplicar);
    aplicar();
  });
})();
