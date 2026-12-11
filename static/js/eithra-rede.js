/* A rede viva do prédio.
   ----------------------------------------------------------------------------
   O grafo vem pronto do servidor: aqui só se desenha. Cada nó é um lugar, um
   equipamento, um fornecedor, uma demanda, um serviço, um plano, um documento,
   uma obra ou um material; cada ligação é o que já existe entre eles, com peso
   pela repetição. O tamanho do nó e a grossura do fio contam esse peso; o que
   está aberto pulsa. Nada aqui decide quem pode ver a rede: quem não pode não
   recebe o JSON, e nem o quadro.
   ---------------------------------------------------------------------------- */
(function () {
  "use strict";

  var CHAVE_DA_VISTA = "eithra-predio-vista";
  var PESO_DO_ROTULO = 6;
  var INTERVALO_DO_SINAL = 1200;

  var CORES = {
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
    var url = raiz.getAttribute("data-url") || "";
    var quadro = raiz.querySelector(".eithra-rede-quadro");
    var svg = d3.select(raiz.querySelector(".eithra-rede-svg"));
    var aviso = raiz.querySelector("[data-eithra-rede-ocultos]");
    var botaoCentro = raiz.querySelector("[data-eithra-rede-centro]");
    var painelDoNo = raiz.querySelector("[data-eithra-rede-no]");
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

    function raio(no) {
      return 5 + Math.min(10, Math.sqrt(Number(no.peso) || 0) * 1.5);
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

    function endereco() {
      var partes = filtros.tipos.map(function (tipo) {
        return "tipo=" + encodeURIComponent(tipo);
      });
      if (filtros.nivel) {
        partes.push("nivel=" + encodeURIComponent(filtros.nivel));
      }
      if (filtros.abertos) {
        partes.push("abertos=1");
      }
      if (!partes.length) {
        return url;
      }
      return url + (url.indexOf("?") >= 0 ? "&" : "?") + partes.join("&");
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

    function mostrarNo(d) {
      if (!painelDoNo) {
        return;
      }
      painelDoNo.querySelector("[data-eithra-rede-no-rotulo]").textContent = d.rotulo;
      painelDoNo.querySelector("[data-eithra-rede-no-tipo]").textContent =
        (ROTULOS[d.tipo] || d.tipo) + (d.aberto ? " · em aberto" : "");
      var abrir = painelDoNo.querySelector("[data-eithra-rede-no-abrir]");
      if (d.url) {
        abrir.setAttribute("href", d.url);
        abrir.hidden = false;
      } else {
        abrir.removeAttribute("href");
        abrir.hidden = true;
      }
      painelDoNo.hidden = false;
      marcar(d);
    }

    function desenhar(dados) {
      var nos = dados.nos || [];
      nos.forEach(function (no) {
        no.peso = Number(no.peso) || 0;
      });
      var porId = {};
      nos.forEach(function (no) {
        porId[no.id] = no;
      });
      var ligacoes = (dados.ligacoes || [])
        .filter(function (l) {
          return porId[l.de] && porId[l.para];
        })
        .map(function (l) {
          return {
            source: l.de,
            target: l.para,
            tipo: l.tipo,
            peso: Number(l.peso) || 1
          };
        });

      if (aviso) {
        aviso.hidden = !dados.ocultos;
        aviso.textContent = dados.ocultos ? "+" + dados.ocultos + " ocultos" : "";
      }
      if (botaoCentro) {
        botaoCentro.hidden = false;
      }

      var medida = medir();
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
        .data(ligacoes)
        .join("path")
        .attr("class", "eithra-rede-ligacao")
        .attr("fill", "none")
        .attr("stroke", "rgba(255,255,255,.18)")
        .attr("stroke-width", function (d) {
          return 0.6 + Math.min(4, d.peso * 0.5);
        });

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

      noGrupo
        .append("circle")
        .attr("class", "eithra-rede-bola")
        .attr("r", raio)
        .attr("fill", function (d) {
          return cor(d.tipo);
        });

      noGrupo
        .append("text")
        .attr("class", "eithra-rede-rotulo")
        .attr("dy", function (d) {
          return raio(d) + 13;
        })
        .attr("text-anchor", "middle")
        .text(function (d) {
          return d.rotulo;
        });

      noGrupo
        .on("mouseenter", function (evento, d) {
          d3.select(this).classed("sob-o-mouse", true).raise();
          if (d.peso < PESO_DO_ROTULO) {
            d3.select(this).select("text").style("opacity", 1);
          }
        })
        .on("mouseleave", function (evento, d) {
          d3.select(this).classed("sob-o-mouse", false);
          if (d.peso < PESO_DO_ROTULO) {
            d3.select(this).select("text").style("opacity", 0);
          }
        })
        .on("click", function (evento, d) {
          evento.stopPropagation();
          mostrarNo(d);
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

    /* O sinal: um ponto de 2px percorre a ligação, como se algo passasse por ela. */
    function sinalizar() {
      if (semMovimento || !ligacao || !camadaSinais) {
        return;
      }
      var caminhos = ligacao.nodes();
      if (!caminhos.length) {
        return;
      }
      d3.shuffle(
        d3.range(caminhos.length)
      )
        .slice(0, 6)
        .forEach(function (indice) {
          var elemento = caminhos[indice];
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
          ponto.setAttribute("fill", "#cfe8ff");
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
        });
    }

    function carregar() {
      if (!aberto) {
        return;
      }
      d3.json(endereco())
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
