// Os ícones do desenho: passar o mouse mostra o nome (o <title> do alvo); tocar
// abre, na lateral, o local de mesmo nome dentro do nível. Se o local não está
// cadastrado naquele nível, a lateral diz isso — e diz como resolver.
(function () {
  "use strict";

  function semAcento(texto) {
    return (texto || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  }

  function avisar(secao, nome) {
    var antigo = secao.querySelector(".eithra-predio-sem-cadastro");
    if (antigo) {
      antigo.remove();
    }
    var aviso = document.createElement("p");
    aviso.className = "eithra-predio-sem-cadastro";
    aviso.textContent =
      "“" + nome + "” ainda não está cadastrado neste nível. Confira o nome do local: ele precisa começar pelo nível (ex.: “G3 · " +
      nome + "”).";
    var acoes = secao.querySelector(".eithra-predio-acoes");
    (acoes || secao.firstChild).insertAdjacentElement("afterend", aviso);
  }

  document.addEventListener("click", function (evento) {
    var alvo = evento.target.closest && evento.target.closest(".icone-alvo");
    if (!alvo) {
      return;
    }
    var nivel = alvo.getAttribute("data-nivel");
    var titulo = alvo.querySelector("title");
    var nome = titulo ? titulo.textContent : "";
    var procura;
    try {
      procura = new RegExp(alvo.getAttribute("data-procura") || "^$", "i");
    } catch (erro) {
      return;
    }
    // O clique já selecionou o nível (o script do prédio ouve [data-nivel]);
    // espera o painel trocar de nível antes de procurar o local.
    window.setTimeout(function () {
      var secao = document.querySelector('.eithra-predio-nivel[data-nivel="' + nivel + '"]');
      if (!secao) {
        return;
      }
      var achado = null;
      secao.querySelectorAll("details.eithra-predio-andar").forEach(function (linha) {
        var resumo = linha.querySelector("summary");
        if (!achado && resumo && procura.test(semAcento(resumo.textContent))) {
          achado = linha;
        }
      });
      if (!achado) {
        avisar(secao, nome);
        return;
      }
      var recolhidos = achado.closest("details.eithra-predio-recolhidos");
      if (recolhidos) {
        recolhidos.open = true;
      }
      achado.open = true;
      achado.scrollIntoView({ behavior: "smooth", block: "center" });
      achado.classList.add("eithra-predio-andar--achado");
      window.setTimeout(function () {
        achado.classList.remove("eithra-predio-andar--achado");
      }, 1800);
    }, 80);
  });
})();
