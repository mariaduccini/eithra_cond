// 71 — Simular na seção 2 da assembleia. Tudo na tela, nada gravado.
(function () {
  "use strict";

  function moeda(valor) {
    return valor.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
  }

  function numeroDigitado(texto) {
    var limpo = String(texto || "").replace(/[^\d,\.]/g, "");
    if (limpo.indexOf(",") !== -1) {
      limpo = limpo.replace(/\./g, "").replace(",", ".");
    } else if ((limpo.match(/\./g) || []).length > 1 || /\.\d{3}$/.test(limpo)) {
      limpo = limpo.replace(/\./g, "");
    }
    var numero = parseFloat(limpo);
    return isNaN(numero) || numero <= 0 ? null : Math.round(numero * 100) / 100;
  }

  document.addEventListener("DOMContentLoaded", function () {
    var caixa = document.querySelector("[data-eithra-sim]");
    if (!caixa) {
      return;
    }
    var secao = caixa.closest("section") || document;
    var ligar = caixa.querySelector("[data-eithra-sim-ligar]");
    var painel = caixa.querySelector("[data-eithra-sim-painel]");
    var totalCaixa = caixa.querySelector("[data-eithra-sim-total-caixa]");
    var totalEl = caixa.querySelector("[data-eithra-sim-total]");
    var tudoEl = caixa.querySelector("[data-eithra-sim-tudo]");
    var form = caixa.querySelector("[data-eithra-sim-form]");
    var incluidosEl = caixa.querySelector("[data-eithra-sim-incluidos]");
    var aviso = caixa.querySelector("[data-eithra-sim-aviso]");
    var incluidos = [];

    var cartoes = Array.prototype.slice.call(secao.querySelectorAll("[data-eithra-valor]"));
    cartoes.forEach(function (cartao) {
      var rotulo = document.createElement("label");
      rotulo.className = "eithra-sim-chave";
      rotulo.innerHTML = '<input type="checkbox" checked> <span>entra na conta</span>';
      rotulo.addEventListener("click", function (evento) { evento.stopPropagation(); });
      rotulo.querySelector("input").addEventListener("change", function (evento) {
        cartao.classList.toggle("eithra-sim-fora", !evento.target.checked);
        somar();
      });
      cartao.appendChild(rotulo);
    });

    function visiveis() {
      return cartoes.filter(function (c) { return !c.classList.contains("eithra-oculto"); });
    }

    function somar() {
      var tudo = 0;
      var escolhido = 0;
      visiveis().forEach(function (c) {
        var valor = parseFloat(c.getAttribute("data-eithra-valor")) || 0;
        tudo += valor;
        if (!c.classList.contains("eithra-sim-fora")) {
          escolhido += valor;
        }
      });
      incluidos.forEach(function (item) {
        tudo += item.valor;
        escolhido += item.valor;
      });
      totalEl.textContent = moeda(escolhido);
      tudoEl.textContent = moeda(tudo);
    }

    function desenharIncluidos() {
      incluidosEl.innerHTML = "";
      incluidos.forEach(function (item, i) {
        var cartao = document.createElement("div");
        cartao.className = "eithra-plano-cartao eithra-sim-incluido";
        var nome = document.createElement("span");
        nome.className = "eithra-plano-cartao-nome";
        nome.textContent = item.nome;
        var valor = document.createElement("span");
        valor.className = "eithra-plano-cartao-valor";
        valor.textContent = moeda(item.valor);
        var selo = document.createElement("span");
        selo.className = "eithra-sim-selo";
        selo.textContent = "simulação · incluído na reunião";
        var tirar = document.createElement("button");
        tirar.type = "button";
        tirar.className = "eithra-sim-tirar";
        tirar.setAttribute("aria-label", "Tirar " + item.nome);
        tirar.innerHTML = '<i class="bx bx-x" aria-hidden="true"></i>';
        tirar.addEventListener("click", function () {
          incluidos.splice(i, 1);
          desenharIncluidos();
          somar();
        });
        cartao.appendChild(tirar);
        cartao.appendChild(nome);
        cartao.appendChild(valor);
        cartao.appendChild(selo);
        incluidosEl.appendChild(cartao);
      });
    }

    ligar.addEventListener("click", function () {
      var ligado = document.documentElement.classList.toggle("eithra-simulando");
      ligar.setAttribute("aria-pressed", ligado ? "true" : "false");
      ligar.querySelector("span").textContent = ligado ? "Sair da simulação" : "Simular";
      painel.hidden = !ligado;
      totalCaixa.hidden = !ligado;
      somar();
    });

    form.addEventListener("submit", function (evento) {
      evento.preventDefault();
      var nome = (form.elements.nome.value || "").trim();
      var valor = numeroDigitado(form.elements.valor.value);
      if (!nome || valor === null) {
        aviso.textContent = "Escreva o item e um valor.";
        return;
      }
      incluidos.push({ nome: nome.slice(0, 80), valor: valor });
      form.reset();
      aviso.textContent = "";
      desenharIncluidos();
      somar();
      form.elements.nome.focus();
    });

    caixa.querySelector("[data-eithra-sim-limpar]").addEventListener("click", function () {
      incluidos = [];
      desenharIncluidos();
      cartoes.forEach(function (c) {
        c.classList.remove("eithra-sim-fora");
        var chave = c.querySelector(".eithra-sim-chave input");
        if (chave) {
          chave.checked = true;
        }
      });
      aviso.textContent = "";
      somar();
    });

    caixa.querySelector("[data-eithra-sim-copiar]").addEventListener("click", function () {
      function nomeDo(c) {
        var el = c.querySelector(".eithra-plano-cartao-nome");
        return el ? el.textContent.trim() : "";
      }
      var dentro = [];
      var fora = [];
      visiveis().forEach(function (c) {
        var linha = nomeDo(c) + " (" + moeda(parseFloat(c.getAttribute("data-eithra-valor")) || 0) + ")";
        (c.classList.contains("eithra-sim-fora") ? fora : dentro).push(linha);
      });
      var texto = [
        "Simulação da assembleia",
        "Entraram: " + (dentro.join("; ") || "nenhum"),
        "Ficaram de fora: " + (fora.join("; ") || "nenhum"),
        "Incluídos na reunião: " + (incluidos.map(function (i) { return i.nome + " (" + moeda(i.valor) + ", aproximado)"; }).join("; ") || "nenhum"),
        "Total escolhido: " + totalEl.textContent,
      ].join("\n");
      function feito() { aviso.textContent = "Copiado."; }
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(texto).then(feito, function () { aviso.textContent = texto; });
      } else {
        var area = document.createElement("textarea");
        area.value = texto;
        document.body.appendChild(area);
        area.select();
        try { document.execCommand("copy"); feito(); } catch (erro) { aviso.textContent = texto; }
        document.body.removeChild(area);
      }
    });

    // Esconder um cartão no olhinho muda o total da simulação.
    new MutationObserver(somar).observe(secao, { attributes: true, subtree: true, attributeFilter: ["class"] });
  });
})();
