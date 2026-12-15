// 84 — Seção 2 da assembleia: o prédio e as pendências de cada nível.
// - Clicar num nível do desenho (ou abrir um nível da lista) acende o nível e
//   abre as pendências dele; os outros fecham.
// - A estrela marca o que os moradores sinalizarem. Fica só neste navegador
//   (localStorage por condomínio). Nada vai para o servidor.
// - "Copiar lista" leva os sinalizados para a área de transferência (ata/WhatsApp).
(function () {
  "use strict";

  function iniciar(raiz) {
    var condominio = raiz.getAttribute("data-eithra-condominio") || "";
    var chave = "eithra-sinalizados:" + condominio;
    var desenho = raiz.querySelector(".eithra-assembleia-predio-desenho");
    var niveis = Array.prototype.slice.call(raiz.querySelectorAll("details.eithra-pend-nivel"));
    var botoes = Array.prototype.slice.call(raiz.querySelectorAll("[data-eithra-sinal]"));
    var total = raiz.querySelector("[data-eithra-sinal-total]");
    var botaoVer = raiz.querySelector("[data-eithra-sinal-ver]");
    var botaoCopiar = raiz.querySelector("[data-eithra-sinal-copiar]");
    var botaoLimpar = raiz.querySelector("[data-eithra-sinal-limpar]");

    function ler() {
      try {
        return JSON.parse(window.localStorage.getItem(chave) || "{}") || {};
      } catch (erro) {
        return {};
      }
    }
    var marcados = ler();

    function guardar() {
      try {
        window.localStorage.setItem(chave, JSON.stringify(marcados));
      } catch (erro) {
        /* sem armazenamento: a marcação vale só enquanto a página estiver aberta */
      }
    }

    function pintar() {
      botoes.forEach(function (botao) {
        var ligado = Object.prototype.hasOwnProperty.call(marcados, botao.getAttribute("data-eithra-sinal"));
        botao.setAttribute("aria-pressed", ligado ? "true" : "false");
        botao.classList.toggle("is-ligado", ligado);
        var icone = botao.querySelector("i");
        if (icone) {
          icone.className = "bx " + (ligado ? "bxs-star" : "bx-star");
        }
        var item = botao.closest(".eithra-pend-item");
        if (item) {
          item.classList.toggle("is-sinalizado", ligado);
        }
      });
      niveis.forEach(function (nivel) {
        var quantos = nivel.querySelectorAll(".eithra-pend-item.is-sinalizado").length;
        var selo = nivel.querySelector("[data-eithra-sinal-nivel]");
        if (selo) {
          selo.hidden = quantos === 0;
          selo.textContent = quantos ? "★ " + quantos : "";
        }
        nivel.classList.toggle("tem-sinalizado", quantos > 0);
      });
      if (total) {
        total.textContent = String(Object.keys(marcados).length);
      }
    }

    function acender(chaveNivel) {
      if (!desenho) {
        return;
      }
      desenho.querySelectorAll(".eithra-nivel-ativo").forEach(function (el) {
        el.classList.remove("eithra-nivel-ativo");
      });
      desenho.classList.toggle("tem-ativo", !!chaveNivel);
      if (chaveNivel) {
        desenho.querySelectorAll('[data-nivel="' + chaveNivel + '"]').forEach(function (el) {
          el.classList.add("eithra-nivel-ativo");
        });
      }
    }

    function abrir(chaveNivel, rolar) {
      var achado = null;
      niveis.forEach(function (nivel) {
        var este = nivel.getAttribute("data-nivel") === chaveNivel;
        nivel.open = este;
        if (este) {
          achado = nivel;
        }
      });
      acender(achado ? chaveNivel : "");
      if (achado && rolar) {
        achado.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    }

    niveis.forEach(function (nivel) {
      nivel.addEventListener("toggle", function () {
        if (nivel.open) {
          niveis.forEach(function (outro) {
            if (outro !== nivel) {
              outro.open = false;
            }
          });
          acender(nivel.getAttribute("data-nivel"));
        } else if (!niveis.some(function (n) { return n.open; })) {
          acender("");
        }
      });
    });

    if (desenho) {
      desenho.addEventListener("click", function (evento) {
        var alvo = evento.target.closest("[data-nivel]");
        if (!alvo || !desenho.contains(alvo)) {
          return;
        }
        evento.preventDefault();
        abrir(alvo.getAttribute("data-nivel"), true);
      });
    }

    botoes.forEach(function (botao) {
      botao.addEventListener("click", function (evento) {
        evento.preventDefault();
        evento.stopPropagation();
        var pk = botao.getAttribute("data-eithra-sinal");
        if (Object.prototype.hasOwnProperty.call(marcados, pk)) {
          delete marcados[pk];
        } else {
          marcados[pk] = {
            titulo: botao.getAttribute("data-titulo") || "",
            nivel: botao.getAttribute("data-nivel-titulo") || "",
          };
        }
        guardar();
        pintar();
      });
    });

    if (botaoVer) {
      botaoVer.addEventListener("click", function () {
        var ligado = !raiz.classList.contains("so-sinalizados");
        raiz.classList.toggle("so-sinalizados", ligado);
        botaoVer.setAttribute("aria-pressed", ligado ? "true" : "false");
        botaoVer.textContent = ligado ? "Ver todos" : "Ver só sinalizados";
        niveis.forEach(function (nivel) {
          nivel.open = ligado && nivel.classList.contains("tem-sinalizado");
        });
        acender("");
      });
    }

    function texto() {
      var hoje = new Date();
      var data = ("0" + hoje.getDate()).slice(-2) + "/" + ("0" + (hoje.getMonth() + 1)).slice(-2) + "/" + hoje.getFullYear();
      var linhas = ["Sinalizado pelos moradores na assembleia de " + data + " (para estudar o plano de 2027):"];
      Object.keys(marcados).forEach(function (pk) {
        var item = marcados[pk] || {};
        linhas.push("- " + (item.titulo || "") + (item.nivel ? " (" + item.nivel + ")" : ""));
      });
      return linhas.join("\n");
    }

    if (botaoCopiar) {
      botaoCopiar.addEventListener("click", function () {
        var conteudo = texto();
        var avisar = function () {
          var antes = botaoCopiar.textContent;
          botaoCopiar.textContent = "Copiado";
          window.setTimeout(function () { botaoCopiar.textContent = antes; }, 1600);
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(conteudo).then(avisar, function () { copiarNaMao(conteudo); avisar(); });
        } else {
          copiarNaMao(conteudo);
          avisar();
        }
      });
    }

    function copiarNaMao(conteudo) {
      var area = document.createElement("textarea");
      area.value = conteudo;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      try { document.execCommand("copy"); } catch (erro) { /* nada */ }
      document.body.removeChild(area);
    }

    if (botaoLimpar) {
      var armado = false;
      botaoLimpar.addEventListener("click", function () {
        // Dois cliques para limpar, sem janela de confirmação.
        if (!armado) {
          armado = true;
          botaoLimpar.textContent = "Clique de novo para limpar";
          window.setTimeout(function () {
            armado = false;
            botaoLimpar.textContent = "Limpar";
          }, 3000);
          return;
        }
        armado = false;
        botaoLimpar.textContent = "Limpar";
        marcados = {};
        guardar();
        pintar();
      });
    }

    pintar();
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-eithra-pendencias]").forEach(iniciar);
  });
})();
