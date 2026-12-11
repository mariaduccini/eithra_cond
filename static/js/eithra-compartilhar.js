// O botão "Compartilhar imagem" pega os bytes do comunicado aqui mesmo e os
// entrega ao WhatsApp. O endereço temporário do armazenamento vive em outro
// domínio, e o fetch do navegador pode recusá-lo — por isso a imagem sai da
// própria aplicação. A ordem das tentativas é a que dá menos trabalho a quem
// usa: compartilhar nativo, depois copiar para colar, e por fim baixar.
(function () {
  function avisar(botao, mensagem) {
    var raiz = botao.closest("[data-eithra-compartilhar-raiz]") || document;
    var alvo = raiz.querySelector(".eithra-compartilhar-aviso");
    if (alvo) {
      alvo.textContent = mensagem;
    }
  }

  document.querySelectorAll("[data-eithra-compartilhar-imagem]").forEach(function (botao) {
    botao.addEventListener("click", async function () {
      var resposta = await fetch(botao.dataset.url + "?registrar=1", {
        credentials: "same-origin",
      });
      var blob = await resposta.blob();
      var arquivo = new File([blob], botao.dataset.nome, { type: "image/png" });

      if (navigator.canShare && navigator.canShare({ files: [arquivo] })) {
        try {
          await navigator.share({ files: [arquivo], text: botao.dataset.texto });
        } catch (erro) {}
        return;
      }

      try {
        await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
        window.open("https://web.whatsapp.com/", "_blank", "noopener");
        avisar(botao, "Imagem copiada — cole (Ctrl+V) na conversa do grupo.");
      } catch (erro) {
        var a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = botao.dataset.nome;
        a.click();
        avisar(botao, "Imagem baixada — anexe na conversa do grupo.");
      }
    });
  });
})();
