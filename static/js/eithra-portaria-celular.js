/* A tela da portaria no celular da guarita.

   Três comportamentos, os mesmos que o pedido descreve:

   - busca ao vivo: enquanto se digita, a resposta vem do servidor; sem
     internet, vem da cópia guardada no aparelho — unidade, nome, placa, sem
     CPF, telefone de morador, e-mail, foto ou observação;
   - o que muda o turno se refaz sozinho: a cada cinco minutos e toda vez que
     a aba volta à frente;
   - a cópia mínima fica no IndexedDB, vence em sete dias sem atualizar e é
     apagada quando a sessão acaba (ao sair, o servidor também manda limpar).

   O que este arquivo nunca faz: mostrar o que a cópia não tem. Offline, a
   foto do morador não aparece — por decisão, ela não desce para o aparelho.
*/
(function () {
  "use strict";

  var BANCO = "eithra-portaria";
  var LOJA = "copia";
  var CHAVE = "atual";
  var VALIDADE = 7 * 24 * 60 * 60 * 1000; // sete dias
  var INTERVALO = 5 * 60 * 1000; // cinco minutos
  var ESPERA = 200; // espera entre uma tecla e a busca

  function dois(valor) {
    return (valor < 10 ? "0" : "") + valor;
  }

  function normalizar(valor) {
    return (valor == null ? "" : String(valor))
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .trim();
  }

  function escapar(valor) {
    return (valor == null ? "" : String(valor))
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function abrirBanco() {
    return new Promise(function (resolve, reject) {
      if (!window.indexedDB) {
        reject(new Error("sem IndexedDB"));
        return;
      }
      var pedido = window.indexedDB.open(BANCO, 1);
      pedido.onupgradeneeded = function () {
        var banco = pedido.result;
        if (!banco.objectStoreNames.contains(LOJA)) {
          banco.createObjectStore(LOJA, { keyPath: "id" });
        }
      };
      pedido.onsuccess = function () {
        resolve(pedido.result);
      };
      pedido.onerror = function () {
        reject(pedido.error);
      };
    });
  }

  function guardarCopia(dados) {
    return abrirBanco()
      .then(function (banco) {
        return new Promise(function (resolve, reject) {
          var tx = banco.transaction(LOJA, "readwrite");
          tx.objectStore(LOJA).put({
            id: CHAVE,
            guardado_em: Date.now(),
            dados: dados,
          });
          tx.oncomplete = function () {
            resolve();
          };
          tx.onerror = function () {
            reject(tx.error);
          };
        });
      })
      .catch(function () {});
  }

  function apagarCopia() {
    return abrirBanco()
      .then(function (banco) {
        return new Promise(function (resolve) {
          var tx = banco.transaction(LOJA, "readwrite");
          tx.objectStore(LOJA).delete(CHAVE);
          tx.oncomplete = function () {
            resolve();
          };
          tx.onerror = function () {
            resolve();
          };
        });
      })
      .catch(function () {});
  }

  function lerCopia() {
    return abrirBanco()
      .then(function (banco) {
        return new Promise(function (resolve) {
          var tx = banco.transaction(LOJA, "readonly");
          var pedido = tx.objectStore(LOJA).get(CHAVE);
          pedido.onsuccess = function () {
            var registro = pedido.result;
            if (!registro) {
              resolve(null);
              return;
            }
            if (Date.now() - registro.guardado_em > VALIDADE) {
              apagarCopia();
              resolve(null);
              return;
            }
            resolve(registro);
          };
          pedido.onerror = function () {
            resolve(null);
          };
        });
      })
      .catch(function () {
        return null;
      });
  }

  /* A busca offline: mesma regra da busca online, feita sobre a cópia. */
  function buscarNaCopia(registro, termo) {
    var vazio = {
      termo: termo,
      unidades: [],
      pessoas: [],
      veiculos: [],
      total: 0,
      offline: true,
    };
    if (!registro) {
      return vazio;
    }
    var alvo = normalizar(termo);
    if (alvo.length < 2) {
      return vazio;
    }
    var dados = registro.dados || registro;
    var alvoPlaca = alvo.replace(/[-.\s]/g, "");
    var unidades = (dados.unidades || []).filter(function (item) {
      return (item.busca || "").indexOf(alvo) !== -1;
    });
    var pessoas = (dados.pessoas || []).filter(function (item) {
      return (item.busca || "").indexOf(alvo) !== -1;
    });
    var veiculos = (dados.veiculos || []).filter(function (item) {
      var batePlaca = alvoPlaca && (item.busca || "").indexOf(alvoPlaca) !== -1;
      var bateModelo = normalizar(item.modelo).indexOf(alvo) !== -1;
      return batePlaca || bateModelo;
    });
    return {
      termo: termo,
      unidades: unidades,
      pessoas: pessoas,
      veiculos: veiculos,
      total: unidades.length + pessoas.length + veiculos.length,
      offline: true,
    };
  }

  function linha(icone, titulo, linhas, selo, foto) {
    var avatar = foto
      ? '<img class="eithra-avatar-foto" src="' + escapar(foto) + '" alt="" aria-hidden="true">'
      : '<span class="eithra-avatar" aria-hidden="true"><i class="bx ' +
        escapar(icone) +
        '" aria-hidden="true"></i></span>';
    var corpo = linhas
      .filter(function (texto) {
        return texto;
      })
      .map(function (texto) {
        return '<div class="eithra-linha-contexto">' + escapar(texto) + "</div>";
      })
      .join("");
    return (
      '<li class="eithra-linha eithra-portaria-linha">' +
      avatar +
      '<div class="eithra-linha-corpo"><div class="eithra-linha-nome">' +
      escapar(titulo) +
      (selo ? ' <span class="badge bg-label-secondary">' + escapar(selo) + "</span>" : "") +
      "</div>" +
      corpo +
      "</div></li>"
    );
  }

  function moradoresDe(unidade) {
    return (unidade.moradores || [])
      .map(function (morador) {
        if (typeof morador === "string") {
          return morador;
        }
        return morador.nome + (morador.vinculo ? " (" + morador.vinculo + ")" : "");
      })
      .join(", ");
  }

  function autorizadosDe(unidade) {
    return (unidade.autorizados || [])
      .map(function (item) {
        return item.nome + (item.relacao ? " (" + item.relacao + ")" : "");
      })
      .join(", ");
  }

  function veiculosDe(unidade) {
    return (unidade.veiculos || [])
      .map(function (item) {
        return [item.modelo, item.cor, item.placa]
          .filter(function (parte) {
            return parte;
          })
          .join(" ");
      })
      .join(", ");
  }

  function renderResultado(destino, json) {
    if (!json || !json.total) {
      destino.innerHTML =
        '<p class="eithra-portaria-vazio">Não encontrei. Confirme com o morador pelo interfone antes de liberar.</p>';
      return;
    }
    var html = '<ul class="eithra-lista eithra-portaria-lista">';
    (json.unidades || []).forEach(function (unidade) {
      html += linha("bx-building", unidade.rotulo, [
        moradoresDe(unidade) ? "Moradores: " + moradoresDe(unidade) : "",
        autorizadosDe(unidade) ? "Autorizados: " + autorizadosDe(unidade) : "",
        veiculosDe(unidade) ? "Veículos: " + veiculosDe(unidade) : "",
        unidade.observacao ? "Acesso: " + unidade.observacao : "",
      ]);
    });
    (json.pessoas || []).forEach(function (pessoa) {
      var vinculos = (pessoa.vinculos || [])
        .map(function (vinculo) {
          return vinculo.unidade + (vinculo.vinculo ? " (" + vinculo.vinculo + ")" : "");
        })
        .join(", ");
      html += linha(
        "bx-user",
        pessoa.nome,
        [vinculos, pessoa.telefone ? "Telefone: " + pessoa.telefone : ""],
        "",
        pessoa.foto
      );
    });
    (json.veiculos || []).forEach(function (veiculo) {
      html += linha("bx-car", veiculo.placa, [
        [veiculo.modelo, veiculo.cor]
          .filter(function (parte) {
            return parte;
          })
          .join(" "),
        (veiculo.unidades || []).length
          ? "Unidade" + (veiculo.unidades.length > 1 ? "s" : "") + ": " + veiculo.unidades.join(", ")
          : "",
        (veiculo.condutores || []).length
          ? "Condutores: " + veiculo.condutores.join(", ")
          : "",
      ]);
    });
    html += "</ul>";
    destino.innerHTML = html;
  }

  function iniciar(root) {
    var busca = root.querySelector("[data-eithra-portaria-busca]");
    var resultado = root.querySelector("[data-eithra-portaria-resultado]");
    var secao = root.querySelector("[data-eithra-portaria-resumo]");
    var faixaSemRede = root.querySelector("[data-eithra-sem-rede]");
    var textoSemRede = root.querySelector("[data-eithra-sem-rede-texto]");
    var urlBusca = root.dataset.urlBusca;
    var urlResumo = root.dataset.urlResumo;
    var urlOffline = root.dataset.urlOffline;
    var condominio = root.dataset.condominio;
    var relogio = null;
    var copia = null;

    function comCondominio(url) {
      return url + "?condominio=" + encodeURIComponent(condominio);
    }

    /* Uma resposta que volta redirecionada é sessão encerrada: a cópia do
       celular não vale mais e sai do aparelho na próxima vez que ele se liga. */
    function respostaBoa(resposta) {
      if (resposta.redirected || !resposta.ok) {
        throw new Error("sessão encerrada");
      }
      return resposta;
    }

    function mostrarSemRede() {
      if (!faixaSemRede) {
        return;
      }
      if (navigator.onLine) {
        faixaSemRede.hidden = true;
        return;
      }
      faixaSemRede.hidden = false;
      var quando = copia && copia.guardado_em ? new Date(copia.guardado_em) : null;
      textoSemRede.textContent = quando
        ? "Sem internet · dados de " +
          dois(quando.getDate()) +
          "/" +
          dois(quando.getMonth() + 1) +
          " " +
          dois(quando.getHours()) +
          ":" +
          dois(quando.getMinutes())
        : "Sem internet";
    }

    function baixarCopia() {
      if (!navigator.onLine) {
        return;
      }
      fetch(comCondominio(urlOffline), {
        headers: { "X-Requested-With": "XMLHttpRequest" },
      })
        .then(respostaBoa)
        .then(function (resposta) {
          return resposta.json();
        })
        .then(function (dados) {
          copia = { guardado_em: Date.now(), dados: dados };
          return guardarCopia(dados);
        })
        .catch(function () {
          copia = null;
          apagarCopia();
        });
    }

    function atualizarResumo() {
      if (!navigator.onLine || !secao) {
        return;
      }
      fetch(comCondominio(urlResumo))
        .then(respostaBoa)
        .then(function (resposta) {
          return resposta.text();
        })
        .then(function (html) {
          secao.innerHTML = html;
        })
        .catch(function () {});
    }

    function buscarOffline(termo) {
      lerCopia().then(function (registro) {
        copia = registro;
        renderResultado(resultado, buscarNaCopia(registro, termo));
      });
    }

    function buscar(termo) {
      if (!navigator.onLine) {
        buscarOffline(termo);
        return;
      }
      fetch(
        comCondominio(urlBusca) + "&q=" + encodeURIComponent(termo),
        { headers: { "X-Requested-With": "XMLHttpRequest" } }
      )
        .then(respostaBoa)
        .then(function (resposta) {
          return resposta.json();
        })
        .then(function (json) {
          renderResultado(resultado, json);
        })
        .catch(function () {
          buscarOffline(termo);
        });
    }

    if (busca && resultado) {
      busca.addEventListener("input", function () {
        window.clearTimeout(relogio);
        var termo = busca.value;
        if (normalizar(termo).length < 2) {
          resultado.innerHTML = "";
          return;
        }
        relogio = window.setTimeout(function () {
          buscar(termo);
        }, ESPERA);
      });
    }

    function acordar() {
      mostrarSemRede();
      baixarCopia();
      atualizarResumo();
    }

    lerCopia().then(function (registro) {
      copia = registro;
      mostrarSemRede();
    });
    baixarCopia();
    atualizarResumo();

    window.addEventListener("online", acordar);
    window.addEventListener("offline", mostrarSemRede);
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) {
        acordar();
      }
    });
    window.setInterval(acordar, INTERVALO);
  }

  document.addEventListener("DOMContentLoaded", function () {
    var root = document.querySelector("[data-eithra-celular]");
    if (root) {
      iniciar(root);
    }
  });
})();
