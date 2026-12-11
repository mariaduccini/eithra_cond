(function () {
  "use strict";

  function atualizarReembolso(form) {
    const toggle = form.querySelector("#id_paguei_com_meu_dinheiro");
    const campos = form.querySelector("[data-reembolso-campos]");
    const valor = form.querySelector("#id_valor_reembolso");
    if (!toggle || !campos) return;

    campos.hidden = !toggle.checked;
    campos.querySelectorAll("input, select, textarea").forEach(function (campo) {
      campo.disabled = campos.hidden;
    });
    if (!campos.hidden && valor && !valor.value) {
      valor.value = form.dataset.totalCompra || "";
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-confirmar-compra]").forEach(function (form) {
      const toggle = form.querySelector("#id_paguei_com_meu_dinheiro");
      if (toggle) {
        toggle.addEventListener("change", function () {
          atualizarReembolso(form);
        });
      }
      atualizarReembolso(form);
    });
  });
})();
