/* A região de interesse na tela de configuração da câmera.
 *
 * Os quatro campos dizem, em porcentagem, que pedaço do quadro interessa. Aqui
 * só se desenha esse retângulo sobre uma moldura vazia, para a pessoa conferir
 * de relance o que digitou. Não há imagem — a câmera não é capturada na tela —,
 * então a moldura é só proporção, e serve de referência visual. */
(function () {
  var grupo = document.querySelector("[data-eithra-roi]");
  var quadro = document.querySelector("[data-eithra-roi-quadro]");
  var caixa = document.querySelector("[data-eithra-roi-caixa]");
  if (!grupo || !quadro || !caixa) {
    return;
  }

  var campos = {
    x: grupo.querySelector("#id_roi_x"),
    y: grupo.querySelector("#id_roi_y"),
    largura: grupo.querySelector("#id_roi_largura"),
    altura: grupo.querySelector("#id_roi_altura"),
  };

  function ler(campo) {
    var valor = parseInt(campo && campo.value, 10);
    return isNaN(valor) ? null : valor;
  }

  function desenhar() {
    var x = ler(campos.x);
    var y = ler(campos.y);
    var largura = ler(campos.largura);
    var altura = ler(campos.altura);
    if (x === null || y === null || largura === null || altura === null) {
      caixa.hidden = true;
      return;
    }
    caixa.hidden = false;
    caixa.style.left = x + "%";
    caixa.style.top = y + "%";
    caixa.style.width = largura + "%";
    caixa.style.height = altura + "%";
  }

  Object.keys(campos).forEach(function (chave) {
    if (campos[chave]) {
      campos[chave].addEventListener("input", desenhar);
    }
  });
  desenhar();
})();
