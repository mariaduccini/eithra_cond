/* A rede viva do prédio.
   ----------------------------------------------------------------------------
   O grafo vem pronto do servidor: aqui só se desenha. Cada nó é um lugar, um
   equipamento, um fornecedor, uma demanda, um serviço, um plano, um documento,
   uma obra ou um material; cada ligação é o que já existe entre eles, com peso
   pela repetição. O tamanho do nó e a grossura do fio contam esse peso; o que
   está aberto pulsa. Clicar num nó aprofunda a rede nele e abre o painel; a
   trilha no alto volta a qualquer passo. Quando a pergunta chega, a rede acende
   em onda o que a resposta toca. Nada aqui decide quem pode ver a rede: quem não
   pode não recebe o JSON, e nem o quadro.
   ---------------------------------------------------------------------------- */
(function () {
  "use strict";

  var CHAVE_DA_VISTA = "eithra-predio-vista";
  var PESO_DO_ROTULO = 6;
  var INTERVALO_DO_SINAL = 1200;
  var PASSOS_DA_ONDA = 3;
  var ESPERA_DA_ONDA = 450;
  var COR_DO_SINAL = "#cfe8ff";
  var COR_DA_ONDA = "#ff9ecb";

  var CORES = {
    nivel: "#E8EEF5",
    local: "#5DCAA5",
    equipamento: "#7F77DD",
    fornecedor: "#D85A30",
    documento: "#B3B3B3",
    ata: "#B3B3B3",
    demanda: "#D4537E",
    servico: "#ED93B1",
    obra: "#EF9F27",
    plano: "#378ADD",
    material: "#97C459"
  };

  var ROTULOS = {
    nivel: "Nível",
    local: "Local",
    equipamento: "Equipamento",
    fornecedor: "Fornecedor",
    documento: "Documento",
    ata: "Ata",
    demanda: "Demanda",
    servico: "Serviço",
    obra: "Obra",
    plano: "Plano",
    material: "Material"
  };

  function cor(tipo) {
    return CORES[tipo] || "#8e7ab5";
  }

  /* A rede: liga o desenho ao servidor e devolve o que a chave da tela usa. */
  function montarRede(raiz) {
    var base = raiz.getAttribute("data-url") || "";
    var quadro = raiz.querySelector(".eithra-rede-quadro");
    var svg = d3.select(raiz.querySelector(".eithra-rede-svg"));
    var aviso = raiz.querySelector("[data-eithra-rede-ocultos]");
    var botaoCentro = raiz.querySelector("[data-eithra-rede-centro]");
    var painelDoNo = raiz.querySelector("[data-eithra-rede-no]");
    var trilha = raiz.querySelector("[data-eithra-rede-trilha]");
    var formPergunta = raiz.querySelector("[data-eithra-rede-pergunte]");
    var campoPergunta = raiz.querySelector("[data-eithra-rede-pergunta-campo]");
    var respostaEl = raiz.querySelector("[data-eithra-rede-resposta]");
    var respostaFrase = raiz.querySelector("[data-eithra-rede-resposta-frase]");
    var respostaFontes = raiz.querySelector("[data-eithra-rede-resposta-fontes]");
    var campoProcurar = raiz.querySelector("[data-eithra-rede-procurar]");
    var listaProcurar = raiz.querySelector("[data-eithra-rede-procurar-lista]");
    var semMovimento = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    var filtros = { tipos: [], nivel: "", abertos: false };
    var aberto = false;
    var sim = null;
    var zoom = null;
    var camada = null;
    var ligacao = null;
    var noGrupo = null;
    var camadaSinais = null;
    var relogio = null;

    var mapaNos = {};        /* id -> objeto do nó, com a posição que já tinha */
    var ligacoesVistas = {}; /* chave do par -> já desenhada alguma vez */
    var ultimasLigacoes = []; /* as ligações desenhadas agora, para a onda */
    var pilha = [];           /* os focos por onde se passou, sem o "Prédio" */
    var focoAtual = null;
    var origemDaCarga = null; /* de onde os nós novos nascem */
    var relogioDaOnda = null;
    var relogioProcurar = null;
    var reenquadrarDepois = false; /* o ponto procurado pode estar fora da vista */

    function raio(no) {
      return 5 + Math.min(10, Math.sqrt(Number(no.peso) || 0) * 1.5);
    }

    /* O ponto movimentado mostra o nome sozinho: são poucos e são os procurados
       no dia a dia. Nos pequenos, o nome aparece quando o dedo ou o mouse passa
       por cima, e sempre no ponto que está aberto no painel. */
    function rotuloVisivel(no) {
      return (Number(no.peso) || 0) >= PESO_DO_ROTULO;
    }

    function caminho(d) {
      var dx = d.target.x - d.source.x;
      var dy = d.target.y - d.source.y;
      var dr = Math.sqrt(dx * dx + dy * dy) * 1.4;
      return (
        "M" + d.source.x + "," + d.source.y +
        "A" + dr + "," + dr + " 0 0,1 " + d.target.x + "," + d.target.y
      );
    }

    function juntar(partes) {
      return base + (base.indexOf("?") >= 0 ? "&" : "?") + partes.join("&");
    }

    function enderecoRede() {
      var partes = ["formato=json", "visao=rede"];
      if (focoAtual) {
        partes.push("foco=" + encodeURIComponent(focoAtual));
        partes.push("prof=1");
      }
      filtros.tipos.forEach(function (tipo) {
        partes.push("tipo=" + encodeURIComponent(tipo));
      });
      if (filtros.nivel) {
        partes.push("nivel=" + encodeURIComponent(filtros.nivel));
      }
      if (filtros.abertos) {
        partes.push("abertos=1");
      }
      return juntar(partes);
    }

    function enderecoPainel(id) {
      return juntar([
        "formato=json", "visao=rede",
        "no=" + encodeURIComponent(id), "painel=1"
      ]);
    }

    function enderecoPergunta(texto) {
      return juntar([
        "formato=json", "visao=pergunta",
        "pergunta=" + encodeURIComponent(texto)
      ]);
    }

    function medir() {
      return {
        largura: Math.max(320, quadro.clientWidth || 900),
        altura: Math.max(280, quadro.clientHeight || 480)
      };
    }

    function arrastar() {
      function comecou(evento, d) {
        if (!evento.active) {
          sim.alphaTarget(0.2).restart();
        }
        d.fx = d.x;
        d.fy = d.y;
      }
      function moveu(evento, d) {
        d.fx = evento.x;
        d.fy = evento.y;
      }
      function soltou(evento, d) {
        if (!evento.active) {
          sim.alphaTarget(0);
        }
        d.fx = null;
        d.fy = null;
      }
      return d3.drag().on("start", comecou).on("drag", moveu).on("end", soltou);
    }

    function marcar(no) {
      if (!noGrupo) {
        return;
      }
      noGrupo.classed("selecionado", function (d) {
        return !!no && d.id === no.id;
      });
    }

    /* O painel do nó: o rótulo e o tipo agora; os números depois, do servidor. */
    function mostrarNo(d) {
      if (!painelDoNo) {
        return;
      }
      painelDoNo.querySelector("[data-eithra-rede-no-rotulo]").textContent = d.rotulo;
      painelDoNo.querySelector("[data-eithra-rede-no-tipo]").textContent =
        ROTULOS[d.tipo] || d.tipo;
      painelDoNo.querySelector("[data-eithra-rede-no-situacao]").textContent =
        d.aberto ? "Em aberto" : "Em dia";
      painelDoNo.hidden = false;
      marcar(d);
    }

    function limparPainel() {
      var numeros = painelDoNo.querySelector("[data-eithra-rede-no-numeros]");
      var achados = painelDoNo.querySelector("[data-eithra-rede-no-achados]");
      var perguntas = painelDoNo.querySelector("[data-eithra-rede-no-perguntas]");
      var chips = painelDoNo.querySelector("[data-eithra-rede-no-chips]");
      var abrir = painelDoNo.querySelector("[data-eithra-rede-no-abrir]");
      numeros.hidden = true;
      numeros.innerHTML = "";
      achados.hidden = true;
      achados.innerHTML = "";
      perguntas.hidden = true;
      chips.innerHTML = "";
      if (abrir) {
        abrir.hidden = true;
        abrir.removeAttribute("href");
      }
    }

    function linhaDeNumero(rotulo, valor) {
      var li = document.createElement("li");
      var nome = document.createElement("span");
      nome.className = "eithra-rede-no-numero-rotulo";
      nome.textContent = rotulo;
      var numero = document.createElement("strong");
      numero.className = "eithra-rede-no-numero-valor";
      numero.textContent = valor;
      li.appendChild(nome);
      li.appendChild(numero);
      return li;
    }

    function pintarPainel(dados) {
      if (!painelDoNo || !dados || !dados.no) {
        return;
      }
      mostrarNo(dados.no);
      var numeros = dados.numeros || {};
      var lista = painelDoNo.querySelector("[data-eithra-rede-no-numeros]");
      lista.innerHTML = "";
      lista.appendChild(linhaDeNumero("Serviços", String(numeros.servicos || 0)));
      lista.appendChild(linhaDeNumero("Gasto em 12 meses", numeros.gasto_12m || "R$ 0,00"));
      lista.appendChild(linhaDeNumero("Demandas abertas", String(numeros.demandas_abertas || 0)));
      lista.appendChild(linhaDeNumero("Documentos", String(numeros.documentos || 0)));
      lista.hidden = false;

      var achadosEl = painelDoNo.querySelector("[data-eithra-rede-no-achados]");
      achadosEl.innerHTML = "";
      (dados.achados || []).forEach(function (achado) {
        var item = document.createElement("div");
        item.className = "eithra-rede-no-achado";
        var texto = document.createElement("p");
        texto.className = "mb-1";
        texto.textContent = achado.texto;
        item.appendChild(texto);
        if (achado.url) {
          var acao = document.createElement("a");
          acao.className = "eithra-rede-no-achado-acao";
          acao.href = achado.url;
          acao.textContent = achado.acao || "Ver";
          item.appendChild(acao);
        }
        achadosEl.appendChild(item);
      });
      achadosEl.hidden = !(dados.achados || []).length;

      var perguntasEl = painelDoNo.querySelector("[data-eithra-rede-no-perguntas]");
      var chips = painelDoNo.querySelector("[data-eithra-rede-no-chips]");
      chips.innerHTML = "";
      (dados.perguntas || []).forEach(function (texto) {
        var chip = document.createElement("button");
        chip.type = "button";
        chip.className = "eithra-rede-chip eithra-rede-no-chip";
        chip.textContent = texto;
        chip.addEventListener("click", function () {
          perguntar(texto);
        });
        chips.appendChild(chip);
      });
      perguntasEl.hidden = !(dados.perguntas || []).length;

      /* O "Abrir" leva à ficha do ponto. Só aparece quando o ponto tem para onde
         levar; sem isso, o link ficava no painel sem destino nenhum. */
      var abrir = painelDoNo.querySelector("[data-eithra-rede-no-abrir]");
      if (abrir) {
        var destino = dados.no.url || "";
        abrir.hidden = !destino;
        if (destino) {
          abrir.href = destino;
        } else {
          abrir.removeAttribute("href");
        }
      }
    }

    function carregarPainel(id) {
      if (!painelDoNo) {
        return;
      }
      limparPainel();
      d3.json(enderecoPainel(id))
        .then(function (dados) {
          if (dados) {
            pintarPainel(dados);
          }
        })
        .catch(function () {
          /* sem os números, o painel fica com o que já mostrou */
        });
    }

    /* Desenha o que veio. Os nós que já estavam guardam a posição; os novos
       nascem onde estava o nó que foi clicado e crescem até o tamanho normal. */
    function desenhar(dados) {
      var medida = medir();
      var orig = origemDaCarga;
      origemDaCarga = null;

      var nos = (dados.nos || []).map(function (bruto) {
        bruto.peso = Number(bruto.peso) || 0;
        var existente = mapaNos[bruto.id];
        if (existente) {
          existente.rotulo = bruto.rotulo;
          existente.tipo = bruto.tipo;
          existente.nivel = bruto.nivel;
          existente.aberto = bruto.aberto;
          existente.url = bruto.url;
          existente.peso = bruto.peso;
          existente.novo = false;
          return existente;
        }
        var criado = bruto;
        criado.x = orig ? orig.x : medida.largura / 2 + (Math.random() - 0.5) * 80;
        criado.y = orig ? orig.y : medida.altura / 2 + (Math.random() - 0.5) * 80;
        criado.novo = true;
        mapaNos[criado.id] = criado;
        return criado;
      });

      var porId = {};
      nos.forEach(function (no) {
        porId[no.id] = no;
      });

      ultimasLigacoes = (dados.ligacoes || []).filter(function (l) {
        return porId[l.de] && porId[l.para];
      });

      var ligacoes = ultimasLigacoes.map(function (l) {
        var chave = l.de + "|" + l.para;
        var nova = !ligacoesVistas[chave];
        ligacoesVistas[chave] = true;
        return {
          source: l.de,
          target: l.para,
          tipo: l.tipo,
          peso: Number(l.peso) || 1,
          nova: nova
        };
      });

      if (aviso) {
        aviso.hidden = !dados.ocultos;
        aviso.textContent = dados.ocultos ? "+" + dados.ocultos + " ocultos" : "";
      }
      if (botaoCentro) {
        botaoCentro.hidden = false;
      }

      svg.attr("viewBox", [0, 0, medida.largura, medida.altura]);
      svg.selectAll("*").remove();

      camada = svg.append("g");
      var camadaLigacoes = camada.append("g").attr("class", "eithra-rede-ligacoes");
      var camadaNos = camada.append("g").attr("class", "eithra-rede-nos");
      camadaSinais = camada.append("g").attr("class", "eithra-rede-sinais");

      sim = d3
        .forceSimulation(nos)
        .force(
          "ligacao",
          d3
            .forceLink(ligacoes)
            .id(function (no) {
              return no.id;
            })
            .distance(60)
            .strength(function (l) {
              return Math.min(1, 0.1 + l.peso * 0.08);
            })
        )
        .force("corpo", d3.forceManyBody().strength(-120))
        .force("centro", d3.forceCenter(medida.largura / 2, medida.altura / 2))
        .force(
          "colisao",
          d3.forceCollide(function (no) {
            return raio(no) + 4;
          })
        )
        .on("tick", function () {
          ligacao.attr("d", caminho);
          noGrupo.attr("transform", function (d) {
            return "translate(" + d.x + "," + d.y + ")";
          });
        });

      ligacao = camadaLigacoes
        .selectAll("path")
        .data(ligacoes, function (l) {
          return l.source.id + "|" + l.target.id;
        })
        .join("path")
        .attr("class", "eithra-rede-ligacao")
        .attr("fill", "none")
        .attr("stroke", "rgba(255,255,255,.18)")
        .attr("stroke-width", function (d) {
          return 0.6 + Math.min(4, d.peso * 0.5);
        });

      ligacao
        .filter(function (l) {
          return l.nova;
        })
        .style("opacity", 0)
        .transition()
        .duration(500)
        .style("opacity", 1);

      noGrupo = camadaNos
        .selectAll("g")
        .data(nos, function (d) {
          return d.id;
        })
        .join("g")
        .attr("class", "eithra-rede-ponto")
        .call(arrastar());

      noGrupo
        .filter(function (d) {
          return !!d.aberto && !semMovimento;
        })
        .append("circle")
        .attr("class", "eithra-rede-halo")
        .attr("r", function (d) {
          return raio(d) + 4;
        })
        .attr("fill", function (d) {
          return cor(d.tipo);
        });

      var bolas = noGrupo
        .append("circle")
        .attr("class", "eithra-rede-bola")
        .attr("r", function (d) {
          return d.novo ? 0 : raio(d);
        })
        .attr("fill", function (d) {
          return cor(d.tipo);
        });

      bolas
        .filter(function (d) {
          return d.novo;
        })
        .transition()
        .duration(500)
        .attr("r", raio);

      noGrupo
        .append("text")
        .attr("class", "eithra-rede-rotulo")
        .classed("eithra-rede-rotulo-visivel", rotuloVisivel)
        .attr("dy", function (d) {
          return raio(d) + 13;
        })
        .attr("text-anchor", "middle")
        .text(function (d) {
          return d.rotulo;
        });

      noGrupo
        .on("mouseenter", function () {
          d3.select(this).classed("sob-o-mouse", true).raise();
        })
        .on("mouseleave", function () {
          d3.select(this).classed("sob-o-mouse", false);
        })
        .on("click", function (evento, d) {
          evento.stopPropagation();
          aprofundar(d);
        })
        .on("dblclick", function (evento, d) {
          evento.stopPropagation();
          if (d.url) {
            window.location.assign(d.url);
          }
        });

      zoom = d3
        .zoom()
        .scaleExtent([0.3, 3])
        .on("zoom", function (evento) {
          camada.attr("transform", evento.transform);
        });
      svg.call(zoom);

      svg.on("click", function () {
        if (painelDoNo) {
          painelDoNo.hidden = true;
        }
        marcar(null);
        limparOnda();
      });

      /* Quem chegou aqui pela busca pode ter deixado a vista longe: reenquadra
         para o ponto procurado não ficar fora da tela. */
      if (reenquadrarDepois) {
        reenquadrarDepois = false;
        reenquadrar();
      }
    }

    /* A trilha: "Prédio › G4 › Bombas de recalque". Cada passo volta ao seu foco. */
    function desenharTrilha() {
      if (!trilha) {
        return;
      }
      trilha.innerHTML = "";
      var passos = [{ id: "", rotulo: "Prédio" }].concat(pilha);
      passos.forEach(function (passo, indice) {
        var li = document.createElement("li");
        var botao = document.createElement("button");
        botao.type = "button";
        botao.className = "eithra-rede-trilha-passo";
        botao.textContent = passo.rotulo;
        if (indice === passos.length - 1) {
          botao.setAttribute("aria-current", "true");
        } else {
          botao.addEventListener("click", function () {
            voltarPara(indice);
          });
        }
        li.appendChild(botao);
        trilha.appendChild(li);
      });
      trilha.hidden = pilha.length === 0;
    }

    function irPara(pilhaNova) {
      pilha = pilhaNova;
      focoAtual = pilha.length ? pilha[pilha.length - 1].id : null;
      var anterior = focoAtual ? mapaNos[focoAtual] : null;
      origemDaCarga = anterior ? { x: anterior.x, y: anterior.y } : null;
      limparOnda();
      desenharTrilha();
      carregar();
    }

    function aprofundar(no) {
      if (pilha.length && pilha[pilha.length - 1].id === no.id) {
        carregarPainel(no.id);
        return;
      }
      /* O ponto pode não estar desenhado — veio da busca. Nesse caso o
         reenquadramento fica para depois de ele chegar. */
      var jaDesenhado = !!mapaNos[no.id];
      irPara(pilha.concat([{ id: no.id, rotulo: no.rotulo }]));
      carregarPainel(no.id);
      if (jaDesenhado) {
        centralizar(no.id);
      } else {
        reenquadrarDepois = true;
      }
    }

    function voltarPara(indice) {
      irPara(indice <= 0 ? [] : pilha.slice(0, indice));
    }

    /* O nó clicado desliza para o centro do quadro. */
    function centralizar(id) {
      var no = mapaNos[id];
      if (!no || !zoom) {
        return;
      }
      var medida = medir();
      var escala = d3.zoomTransform(svg.node()).k || 1;
      var destino = d3.zoomIdentity
        .translate(medida.largura / 2, medida.altura / 2)
        .scale(escala)
        .translate(-no.x, -no.y);
      svg.transition().duration(600).call(zoom.transform, destino);
    }

    /* O ponto que percorre uma ligação, como se algo passasse por ela. */
    function sinalNoCaminho(elemento, corDoPonto) {
      var total = 0;
      try {
        total = elemento.getTotalLength();
      } catch (erro) {
        total = 0;
      }
      if (!total) {
        return;
      }
      var ponto = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      ponto.setAttribute("class", "eithra-rede-sinal");
      ponto.setAttribute("r", 2);
      ponto.setAttribute("fill", corDoPonto);
      camadaSinais.node().appendChild(ponto);
      elemento.classList.add("eithra-rede-ligacao-ativa");
      var inicio = window.performance ? window.performance.now() : Date.now();
      function passo(agora) {
        var t = Math.min(1, (agora - inicio) / 1100);
        var pontoNoFio = elemento.getPointAtLength(t * total);
        ponto.setAttribute("cx", pontoNoFio.x);
        ponto.setAttribute("cy", pontoNoFio.y);
        ponto.setAttribute("opacity", String(0.9 * (1 - t)));
        if (t < 1) {
          window.requestAnimationFrame(passo);
        } else {
          if (ponto.parentNode) {
            ponto.parentNode.removeChild(ponto);
          }
          elemento.classList.remove("eithra-rede-ligacao-ativa");
        }
      }
      window.requestAnimationFrame(passo);
    }

    function sinalizar() {
      if (semMovimento || !ligacao || !camadaSinais) {
        return;
      }
      var caminhos = ligacao.nodes();
      if (!caminhos.length) {
        return;
      }
      d3.shuffle(d3.range(caminhos.length))
        .slice(0, 6)
        .forEach(function (indice) {
          sinalNoCaminho(caminhos[indice], COR_DO_SINAL);
        });
    }

    /* A onda da pergunta: acende o que a resposta toca, passo a passo. */
    function vizinhosDasLigacoes() {
      var vizinhos = {};
      ultimasLigacoes.forEach(function (l) {
        (vizinhos[l.de] = vizinhos[l.de] || []).push(l.para);
        (vizinhos[l.para] = vizinhos[l.para] || []).push(l.de);
      });
      return vizinhos;
    }

    function acenderPor(conjunto) {
      if (!noGrupo) {
        return;
      }
      noGrupo.classed("aceso", function (d) {
        return !!conjunto[d.id];
      });
      noGrupo.classed("esmaecido", function (d) {
        return !conjunto[d.id];
      });
      if (!ligacao) {
        return;
      }
      ligacao.classed("acesa", function (l) {
        return !!conjunto[l.source.id] && !!conjunto[l.target.id];
      });
    }

    function mostrarResposta(dados) {
      if (!respostaEl) {
        return;
      }
      respostaFrase.textContent = dados.resposta || "";
      respostaFontes.innerHTML = "";
      (dados.fontes || []).forEach(function (fonte) {
        var li = document.createElement("li");
        var link = document.createElement("a");
        link.href = fonte.url;
        link.target = "_blank";
        link.rel = "noopener";
        link.textContent = fonte.texto;
        li.appendChild(link);
        respostaFontes.appendChild(li);
      });
      respostaEl.hidden = false;
    }

    function limparOnda() {
      if (relogioDaOnda) {
        window.clearTimeout(relogioDaOnda);
        relogioDaOnda = null;
      }
      if (noGrupo) {
        noGrupo.classed("aceso", false).classed("esmaecido", false);
      }
      if (ligacao) {
        ligacao.classed("acesa", false);
      }
      if (respostaEl) {
        respostaEl.hidden = true;
      }
    }

    function onda(dados) {
      limparOnda();
      if (!dados) {
        return;
      }

      var alvos = {};
      (dados.locais_ids || []).forEach(function (id) {
        alvos["local:" + id] = true;
      });
      var urlsDasFontes = {};
      (dados.fontes || []).forEach(function (fonte) {
        if (fonte.url) {
          urlsDasFontes[fonte.url] = true;
        }
      });
      Object.keys(mapaNos).forEach(function (id) {
        var no = mapaNos[id];
        if (no.url && urlsDasFontes[no.url]) {
          alvos[id] = true;
        }
      });

      var raizes = Object.keys(alvos).filter(function (id) {
        return mapaNos[id];
      });
      if (!raizes.length) {
        mostrarResposta(dados);
        return;
      }
      raizes.sort(function (a, b) {
        return (mapaNos[b].peso || 0) - (mapaNos[a].peso || 0);
      });

      if (semMovimento) {
        var tudo = {};
        raizes.forEach(function (id) {
          tudo[id] = true;
        });
        acenderPor(tudo);
        mostrarResposta(dados);
        return;
      }

      var vizinhos = vizinhosDasLigacoes();
      var visitados = {};
      var fronteira = raizes.slice();
      var passo = 0;

      function avanca() {
        relogioDaOnda = null;
        if (passo > PASSOS_DA_ONDA || !fronteira.length) {
          mostrarResposta(dados);
          return;
        }
        var proxima = [];
        fronteira.forEach(function (id) {
          if (visitados[id]) {
            return;
          }
          visitados[id] = true;
          (vizinhos[id] || []).forEach(function (v) {
            proxima.push(v);
          });
        });
        acenderPor(visitados);
        fronteira = proxima;
        passo += 1;
        relogioDaOnda = window.setTimeout(avanca, ESPERA_DA_ONDA);
      }
      avanca();
    }

    function perguntar(texto) {
      var pergunta = (texto || "").trim();
      if (!pergunta) {
        return;
      }
      limparOnda();
      if (respostaEl) {
        respostaFrase.textContent = "Procurando…";
        respostaFontes.innerHTML = "";
        respostaEl.hidden = false;
      }
      d3.json(enderecoPergunta(pergunta))
        .then(function (dados) {
          onda(dados);
        })
        .catch(function () {
          mostrarResposta({
            resposta: "Não foi possível responder agora.",
            fontes: []
          });
        });
    }

    /* A busca por nome: sem IA, só compara o que a pessoa digitou com o nome dos
       pontos. O servidor devolve os candidatos do prédio inteiro — inclusive o
       que não está desenhado agora — e escolher um aprofunda a rede nele, pelo
       mesmo caminho do clique. */
    function esconderCandidatos() {
      if (!listaProcurar) {
        return;
      }
      listaProcurar.innerHTML = "";
      listaProcurar.hidden = true;
    }

    function mostrarCandidatos(pontos) {
      if (!listaProcurar) {
        return;
      }
      listaProcurar.innerHTML = "";
      if (!pontos.length) {
        listaProcurar.hidden = true;
        return;
      }
      pontos.forEach(function (ponto) {
        var li = document.createElement("li");
        var botao = document.createElement("button");
        botao.type = "button";
        botao.className = "eithra-rede-procurar-item";
        var nome = document.createElement("span");
        nome.className = "eithra-rede-procurar-nome";
        nome.textContent = ponto.rotulo;
        var tipo = document.createElement("span");
        tipo.className = "eithra-rede-procurar-tipo";
        tipo.textContent = ROTULOS[ponto.tipo] || ponto.tipo;
        botao.appendChild(nome);
        botao.appendChild(tipo);
        botao.addEventListener("click", function () {
          esconderCandidatos();
          if (campoProcurar) {
            campoProcurar.value = "";
          }
          aprofundar(ponto);
        });
        li.appendChild(botao);
        listaProcurar.appendChild(li);
      });
      listaProcurar.hidden = false;
    }

    function procurar() {
      if (!campoProcurar || !aberto) {
        return;
      }
      var texto = campoProcurar.value.trim();
      if (texto.length < 2) {
        esconderCandidatos();
        return;
      }
      d3.json(
        juntar([
          "formato=json",
          "visao=procurar",
          "busca=" + encodeURIComponent(texto)
        ])
      )
        .then(function (dados) {
          mostrarCandidatos((dados && dados.pontos) || []);
        })
        .catch(function () {
          esconderCandidatos();
        });
    }

    if (campoProcurar) {
      /* Espera a digitação parar antes de perguntar ao servidor. */
      campoProcurar.addEventListener("input", function () {
        if (relogioProcurar) {
          window.clearTimeout(relogioProcurar);
        }
        relogioProcurar = window.setTimeout(procurar, 250);
      });
      campoProcurar.addEventListener("keydown", function (evento) {
        if (evento.key === "Escape") {
          esconderCandidatos();
        }
      });
    }

    function reenquadrar() {
      if (zoom) {
        svg.transition().duration(400).call(zoom.transform, d3.zoomIdentity);
      }
    }

    function reajustar() {
      if (!sim) {
        return;
      }
      var medida = medir();
      svg.attr("viewBox", [0, 0, medida.largura, medida.altura]);
      var centro = sim.force("centro");
      if (centro) {
        centro.x(medida.largura / 2).y(medida.altura / 2);
      }
      sim.alpha(0.3).restart();
    }

    function carregar() {
      if (!aberto) {
        return;
      }
      d3.json(enderecoRede())
        .then(function (dados) {
          if (dados) {
            desenhar(dados);
          }
        })
        .catch(function () {
          if (aviso) {
            aviso.textContent = "Não foi possível carregar a rede.";
            aviso.hidden = false;
          }
        });
    }

    /* Filtros: tipo de nó, nível do prédio e o que está aberto. */
    Array.prototype.forEach.call(raiz.querySelectorAll("[data-eithra-rede-tipo]"), function (botao) {
      botao.addEventListener("click", function () {
        var tipo = botao.getAttribute("data-eithra-rede-tipo");
        var posicao = filtros.tipos.indexOf(tipo);
        if (posicao >= 0) {
          filtros.tipos.splice(posicao, 1);
          botao.setAttribute("aria-pressed", "false");
        } else {
          filtros.tipos.push(tipo);
          botao.setAttribute("aria-pressed", "true");
        }
        carregar();
      });
    });

    Array.prototype.forEach.call(raiz.querySelectorAll("[data-eithra-rede-nivel]"), function (botao) {
      botao.addEventListener("click", function () {
        var nivel = botao.getAttribute("data-eithra-rede-nivel");
        filtros.nivel = filtros.nivel === nivel ? "" : nivel;
        Array.prototype.forEach.call(raiz.querySelectorAll("[data-eithra-rede-nivel]"), function (outro) {
          var ativo =
            filtros.nivel !== "" && outro.getAttribute("data-eithra-rede-nivel") === filtros.nivel;
          outro.setAttribute("aria-pressed", String(ativo));
        });
        carregar();
      });
    });

    var botaoAbertos = raiz.querySelector("[data-eithra-rede-abertos]");
    if (botaoAbertos) {
      botaoAbertos.addEventListener("click", function () {
        filtros.abertos = !filtros.abertos;
        botaoAbertos.setAttribute("aria-pressed", String(filtros.abertos));
        carregar();
      });
    }

    if (botaoCentro) {
      botaoCentro.addEventListener("click", reenquadrar);
    }

    if (formPergunta) {
      formPergunta.addEventListener("submit", function (evento) {
        evento.preventDefault();
        if (campoPergunta) {
          perguntar(campoPergunta.value);
        }
      });
    }

    /* O campo "Pergunte ao prédio" do painel do nível, quando a Rede está aberta,
       responde na própria rede em vez de recarregar a página. */
    var formDoPainel = document.querySelector(".eithra-pergunte-form");
    if (formDoPainel && formDoPainel !== formPergunta) {
      formDoPainel.addEventListener("submit", function (evento) {
        if (!aberto) {
          return;
        }
        evento.preventDefault();
        var campo = formDoPainel.querySelector('[name="pergunta"]');
        if (campo) {
          perguntar(campo.value);
        }
      });
    }

    var fechar = painelDoNo ? painelDoNo.querySelector("[data-eithra-rede-no-fechar]") : null;
    if (fechar) {
      fechar.addEventListener("click", function () {
        painelDoNo.hidden = true;
        marcar(null);
      });
    }

    window.addEventListener("resize", function () {
      if (aberto) {
        reajustar();
      }
    });

    return {
      abrir: function () {
        aberto = true;
        reajustar();
        carregar();
        if (!relogio && !semMovimento) {
          relogio = window.setInterval(sinalizar, INTERVALO_DO_SINAL);
        }
      }
    };
  }

  var raiz = document.querySelector(".eithra-rede");
  var rede = raiz && typeof d3 !== "undefined" ? montarRede(raiz) : null;

  /* A chave Desenho | Rede. A escolha fica no navegador da pessoa. */
  var alternador = document.querySelector("[data-eithra-predio-vistas]");
  var paineis = document.querySelectorAll("[data-vista-painel]");

  function escolherVista(vista) {
    Array.prototype.forEach.call(paineis, function (painel) {
      painel.hidden = painel.getAttribute("data-vista-painel") !== vista;
    });
    if (alternador) {
      Array.prototype.forEach.call(alternador.querySelectorAll("[data-vista]"), function (botao) {
        botao.setAttribute("aria-pressed", String(botao.getAttribute("data-vista") === vista));
      });
    }
    try {
      window.localStorage.setItem(CHAVE_DA_VISTA, vista);
    } catch (erro) {
      /* sem localStorage: a escolha vale só nesta visita */
    }
    if (vista === "rede" && rede) {
      rede.abrir();
    }
  }

  if (alternador) {
    Array.prototype.forEach.call(alternador.querySelectorAll("[data-vista]"), function (botao) {
      botao.addEventListener("click", function () {
        escolherVista(botao.getAttribute("data-vista"));
      });
    });
    var lembrada = "";
    try {
      lembrada = window.localStorage.getItem(CHAVE_DA_VISTA) || "";
    } catch (erro) {
      lembrada = "";
    }
    if (lembrada === "rede" && rede) {
      escolherVista("rede");
    }
  }
})();
