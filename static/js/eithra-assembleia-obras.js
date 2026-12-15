// 85 — Camada de obras no desenho do prédio (seção 2 da assembleia).
// Só os projetos que a síndica marcou ("[prédio] <local>" na observação) vêm na
// página. O local marcado ganha um contorno; clicar nele abre a ficha da obra no
// painel lateral que a assembleia já tem. Nada é gravado.
(function () {
  "use strict";

  function normal(texto) {
    return String(texto || "")
      .normalize("NFD")
      .replace(/[̀-ͯ]/g, "")
      .toLowerCase()
      .replace(/\s+/g, " ")
      .trim();
  }

  function nomesDoAlvo(el) {
    var nomes = [];
    var pino = el.closest(".local-pin");
    if (pino) { nomes.push(pino.getAttribute("data-local")); }
    var alvo = el.closest(".icone-alvo");
    if (alvo) {
      var titulo = alvo.querySelector("title");
      if (titulo) { nomes.push(titulo.textContent); }
    }
    var sinal = el.closest("[data-sinal]");
    if (sinal) { nomes.push(sinal.getAttribute("data-sinal")); }
    var equip = el.closest("[data-equip]");
    if (equip) { nomes.push(equip.getAttribute("data-equip").replace(/-/g, " ")); }
    return nomes.filter(Boolean).map(normal);
  }

  // O local marcado casa com o nome do desenho quando um começa pelo outro:
  // "Piscina" casa com "Piscina (borda infinita) e deck", mas não com
  // "Casa de bombas da piscina".
  function casa(local, nomes) {
    var marcado = normal(local);
    if (!marcado) { return false; }
    return nomes.some(function (nome) {
      return nome && (nome.indexOf(marcado) === 0 || marcado.indexOf(nome) === 0);
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    var fonte = document.getElementById("eithra-obras-no-predio");
    var desenho = document.querySelector("[data-eithra-pendencias] .eithra-assembleia-predio-desenho");
    var painelEl = document.getElementById("assembleia-detalhe");
    if (!fonte || !desenho || !painelEl) { return; }
    var obras;
    try {
      obras = JSON.parse(fonte.textContent || "[]");
    } catch (erro) {
      return;
    }
    if (!obras.length) { return; }

    function obrasDoElemento(el) {
      var nomes = nomesDoAlvo(el);
      if (!nomes.length) { return []; }
      return obras.filter(function (obra) {
        return (obra.locais || []).some(function (local) { return casa(local, nomes); });
      });
    }

    // Marca no desenho onde há obra, para a síndica saber onde clicar.
    // 89 — obra "só se pedirem" (discreta) abre no clique, mas não ganha destaque.
    desenho.querySelectorAll(".local-pin, .icone-alvo, [data-sinal], [data-equip]").forEach(function (el) {
      var visiveis = obrasDoElemento(el).filter(function (obra) { return !obra.discreta; });
      if (visiveis.length) {
        el.classList.add("eithra-tem-obra");
      }
    });

    desenho.addEventListener("click", function (evento) {
      var el = evento.target.closest(".local-pin, .icone-alvo, [data-sinal], [data-equip]");
      if (!el || !desenho.contains(el)) { return; }
      var achadas = obrasDoElemento(el);
      if (!achadas.length) { return; }
      var ids = achadas.map(function (obra) { return "obra-" + obra.id; });
      painelEl.querySelectorAll("[data-eithra-detalhe-bloco]").forEach(function (bloco) {
        bloco.hidden = ids.indexOf(bloco.getAttribute("data-eithra-detalhe-bloco")) === -1;
      });
      if (window.bootstrap) {
        window.bootstrap.Offcanvas.getOrCreateInstance(painelEl).show();
      }
    });
  });
})();
