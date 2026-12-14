/* Ler o documento do arquivo: tipo, emissor, número e validade.
 *
 * Este controlador não grava nada. Ele manda o arquivo escolhido — ou o
 * arquivo já guardado de um documento — para o endereço indicado, recebe o
 * que a leitura propôs e preenche os campos do próprio formulário, marcando
 * cada um com o ponto lilás "Lido do arquivo". Quem grava é a síndica, no
 * botão de salvar; a leitura é proposta, não fato.
 *
 * Três gestos, e só:
 *
 * - o campo de arquivo (`data-eithra-leitura`) lê o que foi escolhido;
 * - o botão (`data-eithra-leitura-botao`, com `data-eithra-leitura-documento`)
 *   lê o arquivo que já está guardado no documento;
 * - quando o arquivo traz mais de uma data, quem escolhe é a pessoa — o
 *   controlador só oferece as datas em botões e nunca decide por conta própria.
 *
 * Como usar, dentro do formulário que os campos preenchem:
 *
 *   <input
 *     type="file"
 *     data-eithra-leitura
 *     data-eithra-leitura-url="/caminho/ler-validade/">
 *
 *   <button
 *     type="button"
 *     data-eithra-leitura-botao
 *     data-eithra-leitura-documento="<pk>"
 *     data-eithra-leitura-url="/caminho/ler-validade/">Ler do arquivo</button>
 *
 * O recado e as sugestões aparecem no próprio formulário, nos elementos
 * marcados com `data-eithra-leitura-recado` e `data-eithra-leitura-sugestoes`.
 * O condomínio em vista vai no envio, lido do campo `[name="condominio"]` do
 * formulário — a autorização continua sendo decidida no backend.
 */
(function () {
  "use strict";

  var FALHA =
    "Não foi possível ler o arquivo agora. Preencha os campos à mão se precisar.";
  var LENDO = "Lendo o arquivo…";
  var PRONTO = "Sugestões do arquivo preenchidas. Confira e salve.";

  // Os campos que a leitura preenche, pelo nome que o formulário usa.
  var CAMPOS = {
    tipo: "tipo_documento",
    emissor: "emissor",
    numero: "numero_referencia",
    validade: "data_validade"
  };

  function campoDo(formulario, nome) {
    return formulario ? formulario.querySelector('[name="' + nome + '"]') : null;
  }

  function avisar(recado, texto, erro) {
    if (!recado) {
      return;
    }
    recado.textContent = texto || "";
    recado.hidden = !texto;
    recado.classList.toggle("text-danger", !!erro);
  }

  // O ponto lilás que diz de onde veio o valor: fica no rótulo do campo, ao
  // lado do nome, e não se repete se o campo já estiver marcado.
  function marcar(campo) {
    if (!campo) {
      return;
    }
    var caixa = campo.closest(".mb-6") || campo.parentElement;
    var rotulo = caixa ? caixa.querySelector("label") : null;
    if (!rotulo || rotulo.querySelector("[data-eithra-lido]")) {
      return;
    }
    var marca = document.createElement("span");
    marca.className = "eithra-lido-arquivo";
    marca.setAttribute("data-eithra-lido", "true");
    marca.textContent = "Lido do arquivo";
    rotulo.appendChild(marca);
  }

  function limpar(formulario) {
    formulario.querySelectorAll("[data-eithra-lido]").forEach(function (marca) {
      marca.remove();
    });
    var sugestoes = formulario.querySelector("[data-eithra-leitura-sugestoes]");
    if (sugestoes) {
      sugestoes.textContent = "";
    }
  }

  function emData(iso) {
    var partes = String(iso || "").split("-");
    if (partes.length !== 3) {
      return iso;
    }
    return partes[2] + "/" + partes[1] + "/" + partes[0];
  }

  function escrever(campo, valor) {
    if (!campo || !valor) {
      return;
    }
    campo.value = valor;
    campo.dispatchEvent(new Event("input", { bubbles: true }));
    campo.dispatchEvent(new Event("change", { bubbles: true }));
    marcar(campo);
  }

  // Mais de uma data no arquivo: quem escolhe é a síndica, e não o palpite.
  function oferecerDatas(destino, campo, candidatos) {
    destino.textContent = "";
    var rotulo = document.createElement("div");
    rotulo.className = "form-text mb-1";
    rotulo.textContent = "Datas encontradas no arquivo:";
    destino.appendChild(rotulo);

    var grupo = document.createElement("div");
    grupo.className = "eithra-sugestoes";
    candidatos.forEach(function (iso) {
      var botao = document.createElement("button");
      botao.type = "button";
      botao.className = "eithra-sugestao";
      botao.textContent = emData(iso);
      botao.addEventListener("click", function () {
        escrever(campo, iso);
        destino.textContent = "";
      });
      grupo.appendChild(botao);
    });
    destino.appendChild(grupo);
  }

  // Sem validade no arquivo: um chip âmbar lembra que o campo ficou para a mão.
  function lembrarValidade(destino, campo) {
    destino.textContent = "";
    var chip = document.createElement("button");
    chip.type = "button";
    chip.className = "eithra-validade-pendente";
    chip.textContent = "+ validade";
    chip.title = "O arquivo não trouxe a validade";
    chip.addEventListener("click", function () {
      if (campo) {
        campo.focus();
      }
    });
    destino.appendChild(chip);
  }

  function preencher(formulario, leitura) {
    limpar(formulario);
    var sugestoes = formulario.querySelector("[data-eithra-leitura-sugestoes]");

    escrever(campoDo(formulario, CAMPOS.tipo), leitura.tipo);
    escrever(campoDo(formulario, CAMPOS.emissor), leitura.emissor);
    escrever(campoDo(formulario, CAMPOS.numero), leitura.numero);

    var data = campoDo(formulario, CAMPOS.validade);
    var candidatos = leitura.candidatos || [];
    if (leitura.validade) {
      escrever(data, leitura.validade);
    } else if (candidatos.length > 1 && sugestoes) {
      oferecerDatas(sugestoes, data, candidatos);
    } else if (candidatos.length === 1) {
      escrever(data, candidatos[0]);
    } else if (sugestoes) {
      lembrarValidade(sugestoes, data);
    }
  }

  function ler(elemento) {
    var formulario = elemento.closest("form");
    if (!formulario) {
      return;
    }
    var url = elemento.getAttribute("data-eithra-leitura-url");
    var recado = formulario.querySelector("[data-eithra-leitura-recado]");
    var token = formulario.querySelector("input[name='csrfmiddlewaretoken']");
    var condominio = formulario.querySelector("[name='condominio']");

    var dados = new FormData();
    if (condominio && condominio.value) {
      dados.append("condominio", condominio.value);
    }

    var documento = elemento.getAttribute("data-eithra-leitura-documento");
    if (documento) {
      dados.append("documento", documento);
    } else {
      var arquivo = (elemento.files || [])[0];
      if (!arquivo) {
        return;
      }
      dados.append("arquivo", arquivo, arquivo.name);
    }

    elemento.disabled = true;
    avisar(recado, LENDO);

    var esperar = window.EithraProcessando ? window.EithraProcessando.durante : function (p) { return p; };
    esperar(fetch(url, {
      method: "POST",
      body: dados,
      headers: token ? { "X-CSRFToken": token.value } : {}
    }), "Lendo o documento…")
      .then(function (resposta) {
        return resposta.json().then(function (corpo) {
          return { ok: resposta.ok, corpo: corpo || {} };
        });
      })
      .then(function (resultado) {
        elemento.disabled = false;
        if (!resultado.ok || resultado.corpo.erro) {
          avisar(recado, resultado.corpo.erro || FALHA, true);
          return;
        }
        preencher(formulario, resultado.corpo);
        avisar(recado, PRONTO);
      })
      .catch(function () {
        elemento.disabled = false;
        avisar(recado, FALHA, true);
      });
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-eithra-leitura]").forEach(function (entrada) {
      entrada.addEventListener("change", function () {
        if ((entrada.files || []).length) {
          ler(entrada);
        }
      });
    });

    document.querySelectorAll("[data-eithra-leitura-botao]").forEach(function (botao) {
      botao.addEventListener("click", function () {
        ler(botao);
      });
    });
  });
})();
