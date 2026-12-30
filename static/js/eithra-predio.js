// O prédio vivo: um toque no nível abre o painel do que há ali.
//
// O desenho não busca nada: cada nível já chegou montado no painel, e o que
// este script faz é mostrar o bloco do nível tocado e abrir o painel lateral.
// Se o Bootstrap não estiver presente, o desenho continua válido — apenas não
// abre, e nada quebra por causa disso.
(function () {
  "use strict";

  var raiz = document.querySelector(".eithra-predio-layout") || document.querySelector(".eithra-predio");
  var painel = document.getElementById("painel-do-predio");
  if (!raiz || !painel || !window.bootstrap || !window.bootstrap.Offcanvas) {
    return;
  }

  var titulo = document.getElementById("painel-do-predio-titulo");
  var instancia = new window.bootstrap.Offcanvas(painel);
  var nivelAtual = null;

  function mostrar(nivel) {
    var blocos = painel.querySelectorAll(".eithra-predio-nivel");
    Array.prototype.forEach.call(blocos, function (bloco) {
      bloco.hidden = bloco.getAttribute("data-nivel") !== nivel;
    });

    var aberto = painel.querySelector(
      '.eithra-predio-nivel[data-nivel="' + nivel + '"]'
    );
    var nome = aberto ? aberto.querySelector(".eithra-predio-nivel-titulo") : null;
    if (titulo) {
      titulo.textContent = nome ? nome.textContent : "Prédio";
    }
    Array.prototype.forEach.call(raiz.querySelectorAll("[data-nivel]"), function (el) {
      el.classList.toggle("selecionado", el.getAttribute("data-nivel") === nivel);
    });
    var desenhoSvg = raiz.querySelector(".predio-ilustrado");
    if (desenhoSvg) {
      desenhoSvg.classList.toggle("tem-selecao", nivel !== "predio");
    }
    nivelAtual = nivel;
  }

  // O nível aberto viaja no endereço — "#nivel=g4" — para sobreviver à
  // recarga automática sem devolver a pessoa ao começo.
  function nivelDoEndereco() {
    var achado = /^#nivel=([a-z0-9_-]+)$/i.exec(window.location.hash || "");
    return achado ? achado[1] : null;
  }

  // No computador o painel fica sempre aberto ao lado do desenho; no celular,
  // ele abre por cima. Com o nível no endereço, reabre esse; sem ele, na tela
  // larga, começa no mais urgente. No celular nunca abre o painel sozinho.
  var largo = window.matchMedia("(min-width: 992px)");
  var doEndereco = nivelDoEndereco();
  if (doEndereco) {
    mostrar(doEndereco);
  } else if (largo.matches) {
    var inicial = document.querySelector(".eithra-predio .ponto-urgente, .eithra-predio .ponto-atencao");
    mostrar(inicial ? inicial.getAttribute("data-nivel") : "predio");
  }

  // O destaque da pergunta: quando a pessoa chega pelo "Pergunte ao prédio", o
  // desenho pisca os níveis citados na resposta, um a um, e para no primeiro.
  // A classe some sozinha com a animação; o nível selecionado é o que fica.
  var desenhoEl = raiz.querySelector(".eithra-predio-desenho");
  var niveisDestacados = (desenhoEl ? desenhoEl.getAttribute("data-destaque") || "" : "")
    .split(",")
    .map(function (nivel) {
      return nivel.trim();
    })
    .filter(Boolean);

  if (niveisDestacados.length) {
    var indiceDoDestaque = 0;
    var passoDoDestaque = function () {
      if (indiceDoDestaque >= niveisDestacados.length) {
        mostrar(niveisDestacados[0]);
        if (!largo.matches) {
          instancia.show();
        }
        return;
      }
      var nivel = niveisDestacados[indiceDoDestaque];
      indiceDoDestaque += 1;
      mostrar(nivel);
      Array.prototype.forEach.call(
        raiz.querySelectorAll('[data-nivel="' + nivel + '"]'),
        function (el) {
          el.classList.remove("destaque-pergunta");
          void el.offsetWidth; // reinicia a animação do pulso
          el.classList.add("destaque-pergunta");
        }
      );
      if (!largo.matches) {
        instancia.show();
      }
      window.setTimeout(passoDoDestaque, 900);
    };
    passoDoDestaque();
  }

  // Com mouse: passar por cima de um nível mostra as demandas abertas dele,
  // lidas do próprio painel (nada é buscado de novo).
  if (window.matchMedia("(hover: hover)").matches) {
    var desenho = raiz.querySelector(".eithra-predio-desenho");
    var dica = document.createElement("div");
    dica.className = "eithra-predio-dica";
    dica.hidden = true;
    document.body.appendChild(dica);

    var montar = function (nivel) {
      var secao = painel.querySelector('.eithra-predio-nivel[data-nivel="' + nivel + '"]');
      if (!secao) {
        return false;
      }
      var nome = secao.querySelector(".eithra-predio-nivel-titulo");
      var demandas = secao.querySelectorAll(".eithra-predio-demanda .eithra-predio-demanda-titulo");
      dica.textContent = "";
      var titulo = document.createElement("strong");
      titulo.textContent = nome ? nome.textContent : nivel;
      dica.appendChild(titulo);
      var lista = document.createElement("ul");
      var limite = Math.min(demandas.length, 4);
      for (var i = 0; i < limite; i++) {
        var item = document.createElement("li");
        item.textContent = demandas[i].textContent.trim();
        lista.appendChild(item);
      }
      if (demandas.length > limite) {
        var mais = document.createElement("li");
        mais.textContent = "+" + (demandas.length - limite) + " demanda(s)";
        lista.appendChild(mais);
      }
      if (!demandas.length) {
        var nada = document.createElement("li");
        nada.textContent = "Nenhuma demanda aberta";
        lista.appendChild(nada);
      }
      dica.appendChild(lista);
      var rodape = document.createElement("small");
      rodape.textContent = "Clique para ver tudo";
      dica.appendChild(rodape);
      return true;
    };

    var atual = null;
    desenho.addEventListener("mousemove", function (evento) {
      var alvo = evento.target.closest("[data-nivel]");
      if (!alvo) {
        dica.hidden = true;
        atual = null;
        return;
      }
      var nivel = alvo.getAttribute("data-nivel");
      if (nivel !== atual) {
        atual = nivel;
        if (!montar(nivel)) {
          dica.hidden = true;
          return;
        }
      }
      dica.hidden = false;
      var x = evento.clientX + 16;
      var y = evento.clientY + 16;
      if (x + dica.offsetWidth > window.innerWidth - 8) {
        x = evento.clientX - dica.offsetWidth - 16;
      }
      if (y + dica.offsetHeight > window.innerHeight - 8) {
        y = evento.clientY - dica.offsetHeight - 16;
      }
      dica.style.left = x + "px";
      dica.style.top = y + "px";
    });
    desenho.addEventListener("mouseleave", function () {
      dica.hidden = true;
      atual = null;
    });
  }

  // As chaves do desenho: "Locais" mostra ou esconde os alfinetes; "Só
  // emergência" deixa só os vermelhos. Nada disso é salvo — é só o que se vê.
  var chaves = document.querySelector("[data-eithra-predio-chaves]");
  var desenhoChaves = raiz.querySelector(".eithra-predio-desenho");
  if (chaves && desenhoChaves) {
    var alternarLocais = function () {
      var caixa = chaves.querySelector('[data-chave="locais"]');
      desenhoChaves.classList.toggle("eithra-predio-locais-off", !(caixa && caixa.checked));
    };
    var alternarEmergencia = function () {
      var caixa = chaves.querySelector('[data-chave="emergencia"]');
      desenhoChaves.classList.toggle("eithra-predio-so-emergencia", !!(caixa && caixa.checked));
    };
    chaves.addEventListener("change", function (evento) {
      var chave = evento.target.getAttribute("data-chave");
      if (chave === "locais") {
        alternarLocais();
      } else if (chave === "emergencia") {
        alternarEmergencia();
      }
    });
    alternarLocais();
    alternarEmergencia();
  }

  // O balão do alfinete: o toque num local mostra o texto dele e, se houver um
  // local cadastrado com nome parecido, o link para abri-lo. Os textos moram no
  // SVG; a lista de locais vem pronta do contexto, nada é buscado aqui.
  var balao = document.createElement("div");
  balao.className = "eithra-predio-balao";
  balao.hidden = true;
  document.body.appendChild(balao);

  var locaisDoDesenho = [];
  var dadosDosLocais = document.getElementById("eithra-predio-locais");
  if (dadosDosLocais) {
    try {
      locaisDoDesenho = JSON.parse(dadosDosLocais.textContent) || [];
    } catch (erro) {
      locaisDoDesenho = [];
    }
  }

  var urlDoLocal = function (texto) {
    var alvo = (texto || "").toLowerCase();
    if (!alvo) {
      return null;
    }
    for (var i = 0; i < locaisDoDesenho.length; i++) {
      var nome = (locaisDoDesenho[i].nome || "").toLowerCase();
      if (nome && (alvo.indexOf(nome) !== -1 || nome.indexOf(alvo) !== -1)) {
        return locaisDoDesenho[i].url;
      }
    }
    return null;
  };

  var fecharBalao = function () {
    balao.hidden = true;
  };

  var abrirBalao = function (pino, evento) {
    var texto = pino.getAttribute("data-local") || "";
    balao.textContent = "";
    var forte = document.createElement("strong");
    forte.textContent = texto;
    balao.appendChild(forte);
    var url = urlDoLocal(texto);
    if (url) {
      var link = document.createElement("a");
      link.href = url;
      link.textContent = "Abrir o local";
      balao.appendChild(link);
    }
    balao.hidden = false;
    var x = evento.clientX + 12;
    var y = evento.clientY + 12;
    if (x + balao.offsetWidth > window.innerWidth - 8) {
      x = window.innerWidth - balao.offsetWidth - 8;
    }
    balao.style.left = x + "px";
    balao.style.top = y + "px";
  };

  document.addEventListener("click", function (evento) {
    if (!evento.target.closest(".local-pin") && !evento.target.closest(".eithra-predio-balao")) {
      fecharBalao();
    }
  });

  // O andar tocado abre já no seu lugar: mostra o nível e rola o painel até a
  // linha daquele andar, abrindo-a. O que não tem item nenhum fica como está.
  var irParaAndar = function (nivel, andar) {
    var secao = painel.querySelector('.eithra-predio-nivel[data-nivel="' + nivel + '"]');
    if (!secao) {
      return;
    }
    var linha = secao.querySelector('.eithra-predio-andar[data-andar="' + andar + '"]');
    if (!linha) {
      return;
    }
    linha.open = true;
    if (linha.scrollIntoView) {
      linha.scrollIntoView({ block: "start" });
    }
  };

  raiz.addEventListener("click", function (evento) {
    var pino = evento.target.closest(".local-pin");
    if (pino) {
      abrirBalao(pino, evento);
      return;
    }
    var alvo = evento.target.closest("[data-nivel]");
    if (!alvo) {
      return;
    }
    var nivel = alvo.getAttribute("data-nivel");
    if (!nivel) {
      return;
    }
    mostrar(nivel);
    var andar = alvo.getAttribute("data-andar");
    if (andar) {
      irParaAndar(nivel, andar);
    }
    if (!largo.matches) {
      instancia.show();
    }
  });

  // A tela se refaz sozinha quando algo muda: a cada 30 segundos pergunta ao
  // servidor só "mudou?". Se mudou e ninguém está digitando nem com o painel
  // aberto, recarrega guardando o nível. Se não dá agora, confere de novo
  // quando o painel fecha ou a aba volta.
  var raizPredio = document.querySelector(".eithra-predio[data-versao-url]");
  var urlVersao = raizPredio ? raizPredio.getAttribute("data-versao-url") : "";
  var versaoAtual = raizPredio ? raizPredio.getAttribute("data-versao") : "";
  var INTERVALO_DA_CONFERENCIA = 30 * 1000;
  var mudouEsperando = false;
  var conferindo = false;

  function campoEmFoco() {
    var alvo = document.activeElement;
    if (!alvo) {
      return false;
    }
    return (
      alvo.isContentEditable ||
      alvo.tagName === "INPUT" ||
      alvo.tagName === "TEXTAREA" ||
      alvo.tagName === "SELECT"
    );
  }

  function painelAberto() {
    return painel && painel.classList.contains("show");
  }

  function podeRecarregar() {
    return document.visibilityState === "visible" && !campoEmFoco() && !painelAberto();
  }

  function recarregar() {
    if (nivelAtual) {
      window.location.hash = "nivel=" + nivelAtual;
    }
    window.location.reload();
  }

  function conferir() {
    if (!urlVersao || conferindo || document.visibilityState !== "visible") {
      return;
    }
    if (mudouEsperando) {
      if (podeRecarregar()) { recarregar(); }
      return;
    }
    conferindo = true;
    fetch(urlVersao, { credentials: "same-origin", cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (dados) {
        if (dados && dados.versao && dados.versao !== versaoAtual) {
          mudouEsperando = true;
          if (podeRecarregar()) { recarregar(); }
        }
      })
      .catch(function () { /* sem rede: tenta na próxima volta */ })
      .finally(function () { conferindo = false; });
  }

  if (urlVersao) {
    window.setInterval(conferir, INTERVALO_DA_CONFERENCIA);
    document.addEventListener("visibilitychange", conferir);
    if (painel) {
      painel.addEventListener("hidden.bs.offcanvas", conferir);
    }
  }
})();
