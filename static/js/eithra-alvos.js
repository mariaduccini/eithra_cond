// Os atalhos da multi-seleção de lugares: um botão marca vários andares,
// garagens ou equipamentos de uma vez. As chaves que ele marca viajam no
// próprio botão, então a tela não guarda uma segunda lista de lugares — o que
// o atalho faz é marcar opções que já existem na lista.
(function () {
  var ATALHO = "[data-eithra-alvo-atalho]";

  function aplicar(botao) {
    var campo = document.querySelector(botao.getAttribute("data-alvo-campo"));
    if (!campo) {
      return;
    }
    var chaves = (botao.getAttribute("data-alvo-chaves") || "").split(/\s+/);
    Array.prototype.forEach.call(campo.options, function (opcao) {
      if (chaves.indexOf(opcao.value) !== -1) {
        opcao.selected = true;
      }
    });
    campo.dispatchEvent(new Event("change", { bubbles: true }));
  }

  document.querySelectorAll(ATALHO).forEach(function (botao) {
    botao.addEventListener("click", function () {
      aplicar(botao);
    });
  });
})();
