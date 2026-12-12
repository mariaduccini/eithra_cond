// O prédio agora: a outra camada de marcadores do MESMO desenho.
//
// A gestão mostra o status de cada nível; a portaria mostra o que está
// acontecendo — quem está dentro, quem se espera, as encomendas à espera, a
// obra do dia e o que está parado. A pílula fica na coluna da direita, na
// altura do nível (ou do andar), e o toque abre o cartão com o detalhe e as
// unidades do andar, cada uma levando à ficha. Nada aqui mostra nome de morador
// nem documento.
(function () {
  "use strict";

  var NS = "http://www.w3.org/2000/svg";
  var CORES = {
    dentro: "#D85A30",
    esperado: "#7F77DD",
    encomenda: "#1D9E75",
    obra: "#BA7517",
    alerta: "#E24B4A",
  };
  var NOME_DO_SINAL = {
    piscina: "piscina",
    "elevador-social": "elevador social",
    "elevador-servico": "elevador de serviço",
  };
  var COLUNA = 328; // a borda direita da coluna de marcadores
  var ESPACO = 3; // o vão entre uma pílula e a próxima
  var ONDA_DA_PILULA = true;

  var raiz = document.querySelector("[data-eithra-predio-agora]");
  if (!raiz) {
    return;
  }

  var url = raiz.getAttribute("data-url");
  var intervalo = parseInt(raiz.getAttribute("data-intervalo"), 10) || 60000;
  var desenho = raiz.querySelector(".eithra-predio-agora-desenho");
  var svg = desenho ? desenho.querySelector("svg") : null;
  if (!url || !svg) {
    return;
  }

  var grupo = svg.querySelector(".marcadores-agora");
  var cartao = raiz.querySelector("[data-eithra-cartao]");
  var painelQuem = raiz.querySelector("[data-eithra-quem]");
  var leitura = null;
  var chaveAtual = null;

  function elemento(tag, atributos) {
    var no = document.createElementNS(NS, tag);
    Object.keys(atributos || {}).forEach(function (chave) {
      no.setAttribute(chave, atributos[chave]);
    });
    return no;
  }

  // O lugar da pílula no desenho: o centro da área do andar, quando o nível
  // tem andar; senão, a altura do ponto de status daquele nível.
  function yDaChave(chave) {
    var partes = chave.split(":");
    var nivel = partes[0];
    var andar = partes[1];
    if (andar) {
      var area = svg.querySelector(
        '.area[data-nivel="' + nivel + '"][data-andar="' + andar + '"]'
      );
      if (area) {
        var base = parseFloat(area.getAttribute("y")) || 0;
        var altura = parseFloat(area.getAttribute("height")) || 0;
        return base + altura / 2;
      }
    }
    var miolo = svg.querySelector('.ponto[data-nivel="' + nivel + '"] .miolo');
    if (miolo) {
      return parseFloat(miolo.getAttribute("cy")) || 0;
    }
    return null;
  }

  // Uma pílula na coluna da direita. A largura vem do tamanho do texto — sem
  // medir o desenho, que pode estar escondido quando a aba troca.
  function pilula(y, texto, cor, comOnda, deslocamento) {
    var largura = Math.max(18, texto.length * 6 + 10);
    var direita = COLUNA - deslocamento;
    var x = direita - largura;
    var grupoDaPilula = elemento("g", { class: "pilula" });
    if (comOnda) {
      grupoDaPilula.setAttribute("class", "pilula pilula-onda");
      grupoDaPilula.appendChild(
        elemento("circle", {
          class: "onda",
          cx: x + largura / 2,
          cy: y,
          r: 7,
          fill: cor,
        })
      );
    }
    grupoDaPilula.appendChild(
      elemento("rect", {
        class: "pilula-fundo",
        x: x,
        y: y - 8,
        width: largura,
        height: 16,
        rx: 8,
        fill: cor,
      })
    );
    var rotulo = elemento("text", {
      class: "pilula-texto",
      x: x + largura / 2,
      y: y + 3.5,
      "text-anchor": "middle",
    });
    rotulo.textContent = texto;
    grupoDaPilula.appendChild(rotulo);
    return { grupo: grupoDaPilula, largura: largura + ESPACO };
  }

  function desenharMarcadores(dados) {
    if (!grupo) {
      return;
    }
    while (grupo.firstChild) {
      grupo.removeChild(grupo.firstChild);
    }
    var niveis = (dados && dados.niveis) || {};
    Object.keys(niveis)
      .sort()
      .forEach(function (chave) {
        var bloco = niveis[chave] || {};
        var y = yDaChave(chave);
        if (y === null) {
          return;
        }
        var deslocamento = 0;
        var linhas = [];
        if (bloco.dentro) {
          linhas.push([String(bloco.dentro), CORES.dentro, "dentro", ONDA_DA_PILULA]);
        }
        (bloco.esperados || []).forEach(function (esperado) {
          linhas.push([esperado.hora || "iFood", CORES.esperado, "esperado", false]);
        });
        if (bloco.encomendas) {
          linhas.push([String(bloco.encomendas), CORES.encomenda, "encomenda", false]);
        }
        if (bloco.obra) {
          linhas.push(["obra", CORES.obra, "obra", false]);
        }
        if (!linhas.length) {
          return;
        }
        var camada = elemento("g", {
          class: "marcador-nivel",
          "data-chave": chave,
          "data-nivel": chave.split(":")[0],
        });
        if (chave.indexOf(":") !== -1) {
          camada.setAttribute("data-andar", chave.split(":")[1]);
        }
        linhas.forEach(function (linha) {
          var feita = pilula(y, linha[0], linha[1], linha[3], deslocamento);
          feita.grupo.setAttribute("data-tipo", linha[2]);
          camada.appendChild(feita.grupo);
          deslocamento += feita.largura;
        });
        grupo.appendChild(camada);
      });

    // O alerta do G1: algo fora de uso no prédio.
    var parados = (dados && dados.resumo && dados.resumo.fora_de_uso) || [];
    if (parados.length) {
      var yG1 = yDaChave("g1");
      if (yG1 !== null) {
        var alerta = elemento("g", {
          class: "marcador-nivel",
          "data-chave": "g1",
          "data-nivel": "g1",
          "data-tipo": "alerta",
        });
        alerta.appendChild(pilula(yG1, "!", CORES.alerta, false, 0).grupo);
        grupo.appendChild(alerta);
      }
    }
  }

  function nomesForaDeUso(parados) {
    return (parados || [])
      .map(function (item) {
        return NOME_DO_SINAL[item.sinal] || item.sinal;
      })
      .join(", ");
  }

  function atualizarTopo(dados) {
    var resumo = (dados && dados.resumo) || {};
    var valores = {
      dentro: resumo.dentro || 0,
      esperados: resumo.esperados || 0,
      encomendas: resumo.encomendas || 0,
      fora_de_uso: (resumo.fora_de_uso || []).length,
    };
    Object.keys(valores).forEach(function (nome) {
      var numero = raiz.querySelector('[data-agora="' + nome + '"]');
      if (!numero) {
        return;
      }
      var valor = numero.querySelector("[data-valor]");
      if (valor) {
        valor.textContent = valores[nome];
      }
    });
    var rotulo = raiz.querySelector('[data-agora="fora_de_uso"] [data-rotulo]');
    if (rotulo) {
      var parados = resumo.fora_de_uso || [];
      rotulo.textContent = parados.length
        ? "fora de uso: " + nomesForaDeUso(parados)
        : "nada fora de uso";
    }
  }

  function atualizarQuem(dados) {
    if (!painelQuem) {
      return;
    }
    painelQuem.textContent = "";
    var pessoas = (dados && dados.quem_esta_dentro) || [];
    var titulo = document.createElement("h3");
    titulo.className = "eithra-predio-agora-quem-titulo";
    titulo.textContent = "Quem está dentro agora";
    painelQuem.appendChild(titulo);
    if (!pessoas.length) {
      var vazio = document.createElement("p");
      vazio.className = "eithra-predio-agora-quem-vazio";
      vazio.textContent = "Ninguém de fora está dentro neste momento.";
      painelQuem.appendChild(vazio);
      return;
    }
    var lista = document.createElement("ul");
    lista.className = "eithra-predio-agora-quem-lista";
    pessoas.forEach(function (pessoa) {
      var item = document.createElement("li");
      var forte = document.createElement("strong");
      forte.textContent = pessoa.nome || pessoa.rotulo || "Acesso";
      item.appendChild(forte);
      var resto = document.createElement("span");
      resto.textContent =
        " · " + (pessoa.rotulo || "") + " em " + (pessoa.andar || "") + " desde " + (pessoa.desde || "");
      item.appendChild(resto);
      lista.appendChild(item);
    });
    painelQuem.appendChild(lista);
  }

  function marcarSelecionado(chave) {
    chaveAtual = chave;
    var nivel = (chave || "").split(":")[0];
    var andar = (chave || "").split(":")[1];
    Array.prototype.forEach.call(desenho.querySelectorAll(".area"), function (area) {
      var ehDele =
        area.getAttribute("data-nivel") === nivel &&
        (area.getAttribute("data-andar") || "") === (andar || "");
      area.classList.toggle("selecionado", ehDele);
    });
    Array.prototype.forEach.call(desenho.querySelectorAll("[data-chave]"), function (camada) {
      camada.classList.toggle("selecionado", camada.getAttribute("data-chave") === chave);
    });
  }

  function mostrarCartao(chave) {
    if (!cartao) {
      return;
    }
    var bloco = (leitura && leitura.niveis && leitura.niveis[chave]) || null;
    cartao.textContent = "";
    if (!bloco) {
      cartao.hidden = true;
      return;
    }
    var titulo = document.createElement("h3");
    titulo.className = "eithra-predio-agora-cartao-titulo";
    titulo.textContent = chave.indexOf(":") !== -1
      ? chave.split(":")[0] + " · andar " + chave.split(":")[1]
      : chave;
    cartao.appendChild(titulo);

    var linhas = bloco.detalhe || [];
    if (linhas.length) {
      var lista = document.createElement("ul");
      lista.className = "eithra-predio-agora-cartao-linhas";
      linhas.forEach(function (texto) {
        var item = document.createElement("li");
        item.textContent = texto;
        lista.appendChild(item);
      });
      cartao.appendChild(lista);
    } else {
      var vazio = document.createElement("p");
      vazio.className = "eithra-predio-agora-cartao-vazio";
      vazio.textContent = "Nada registrado neste nível agora.";
      cartao.appendChild(vazio);
    }

    var unidades = bloco.unidades || [];
    if (unidades.length) {
      var botoes = document.createElement("div");
      botoes.className = "eithra-predio-agora-cartao-unidades";
      unidades.forEach(function (unidade) {
        var link = document.createElement("a");
        link.className = "eithra-predio-agora-unidade";
        link.href = unidade.url;
        link.textContent = unidade.rotulo;
        botoes.appendChild(link);
      });
      cartao.appendChild(botoes);
    }
    cartao.hidden = false;
  }

  function desenhar(dados) {
    leitura = dados;
    atualizarTopo(dados);
    atualizarQuem(dados);
    desenharMarcadores(dados);
    if (chaveAtual) {
      mostrarCartao(chaveAtual);
      marcarSelecionado(chaveAtual);
    }
  }

  function buscar() {
    if (document.visibilityState !== "visible") {
      return;
    }
    fetch(url, { headers: { "X-Requested-With": "XMLHttpRequest" } })
      .then(function (resposta) {
        return resposta.ok ? resposta.json() : null;
      })
      .then(function (dados) {
        if (dados) {
          desenhar(dados);
        }
      })
      .catch(function () {
        // Sem rede, o desenho fica como está: a próxima volta tenta de novo.
      });
  }

  // O balão do alfinete: o texto do local no desenho e, quando o cadastro tem
  // um local de nome parecido, o link para abri-lo. Nada é buscado aqui.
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

  function urlDoLocal(texto) {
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
  }

  function abrirBalao(pino, evento) {
    var texto = pino.getAttribute("data-local") || "";
    balao.textContent = "";
    var forte = document.createElement("strong");
    forte.textContent = texto;
    balao.appendChild(forte);
    var endereco = urlDoLocal(texto);
    if (endereco) {
      var link = document.createElement("a");
      link.href = endereco;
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
  }

  document.addEventListener("click", function (evento) {
    if (
      !evento.target.closest(".local-pin") &&
      !evento.target.closest(".eithra-predio-balao")
    ) {
      balao.hidden = true;
    }
  });

  // O toque no andar (área ou pílula) pinta a faixa azul e abre o cartão.
  desenho.addEventListener("click", function (evento) {
    var pino = evento.target.closest(".local-pin");
    if (pino) {
      abrirBalao(pino, evento);
      return;
    }
    var alvo = evento.target.closest("[data-chave], [data-nivel]");
    if (!alvo) {
      return;
    }
    var chave = alvo.getAttribute("data-chave") || alvo.getAttribute("data-nivel");
    if (!chave) {
      return;
    }
    marcarSelecionado(chave);
    mostrarCartao(chave);
    if (cartao && cartao.scrollIntoView) {
      cartao.scrollIntoView({ block: "nearest" });
    }
  });

  // As chaves "Locais" e "Só emergência" só escondem o que se vê.
  var chaves = raiz.querySelector("[data-eithra-predio-chaves]");
  var desenhoChaves = raiz.querySelector(".eithra-predio-agora-desenho");
  if (chaves && desenhoChaves) {
    var alternarLocais = function () {
      var caixa = chaves.querySelector('[data-chave="locais"]');
      desenhoChaves.classList.toggle("eithra-predio-locais-off", !(caixa && caixa.checked));
    };
    var alternarEmergencia = function () {
      var caixa = chaves.querySelector('[data-chave="emergencia"]');
      desenhoChaves.classList.toggle(
        "eithra-predio-so-emergencia",
        !!(caixa && caixa.checked)
      );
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

  var botaoQuem = raiz.querySelector("[data-eithra-quem-esta-dentro]");
  if (botaoQuem && painelQuem) {
    botaoQuem.addEventListener("click", function () {
      painelQuem.hidden = !painelQuem.hidden;
    });
  }

  buscar();
  window.setInterval(buscar, intervalo);

  // As abas "Buscar | Prédio agora" no celular; no computador as duas aparecem.
  var dupla = document.querySelector("[data-eithra-portaria-dupla]");
  if (dupla) {
    var botoes = dupla.querySelectorAll("[data-eithra-abas] [data-aba]");
    Array.prototype.forEach.call(botoes, function (botao) {
      botao.addEventListener("click", function () {
        var escolhida = botao.getAttribute("data-aba");
        Array.prototype.forEach.call(botoes, function (outro) {
          outro.setAttribute("aria-pressed", String(outro === botao));
        });
        Array.prototype.forEach.call(dupla.querySelectorAll("[data-painel]"), function (painel) {
          painel.hidden = painel.getAttribute("data-painel") !== escolhida;
        });
      });
    });
  }
})();
