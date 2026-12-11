/*
 * A busca de equipamento na demanda.
 *
 * O cadastro tem muitos equipamentos e repete nomes: o mesmo "Acionador e
 * sirene de alarme" existe em cada andar, e a lista antiga mostrava todos
 * iguais. Aqui o select comprido vira um campo de busca: quem digita vê
 * sugestões filtradas, e cada sugestão traz o que distingue o equipamento —
 * nome, local e patrimônio, como vieram do cadastro.
 *
 * O select original continua sendo o campo do formulário: é ele que guarda o
 * valor e viaja no envio. Este código só o esconde quando consegue assumir a
 * tela; sem JavaScript, a lista antiga permanece. Nada é gravado sem um toque,
 * e "Sem equipamento definido" continua sendo uma resposta válida.
 */
(function () {
  'use strict';

  var CONTAINER = '[data-eithra-busca-equipamento]';
  var LIMPAR = { pk: '', rotulo: 'Sem equipamento definido', limpar: true };

  function semAcento(texto) {
    return (texto || '')
      .normalize('NFKD')
      .replace(/[\u0300-\u036f]/g, '')
      .toLowerCase()
      .trim();
  }

  function termos(termo) {
    var partes = semAcento(termo).split(/\s+/);
    return partes.filter(function (parte) {
      return parte;
    });
  }

  function combina(item, alvos) {
    if (!alvos.length) {
      return true;
    }
    return alvos.every(function (alvo) {
      return item.busca.indexOf(alvo) !== -1;
    });
  }

  function Equipamento(container) {
    this.container = container;
    this.select = container.querySelector('select[name="equipamento"]');
    this.painel = container.querySelector('[data-eithra-equipamento-painel]');
    this.campo = container.querySelector('[data-eithra-equipamento-campo]');
    this.lista = container.querySelector('[data-eithra-equipamento-sugestoes]');
    this.vazio = container.querySelector('[data-eithra-equipamento-vazio]');
    this.nota = container.querySelector('[data-eithra-equipamento-local-nota]');
    if (!this.select || !this.painel || !this.campo || !this.lista || !this.vazio) {
      return;
    }
    // O local escolhido recorta as sugestões. O vínculo vem do próprio
    // formulário: o campo de texto do lugar e a lista de locais do cadastro.
    this.form = container.closest('form');
    this.localInput = this.form
      ? this.form.querySelector('input[name="local_texto"]')
      : null;
    this.datalist = null;
    if (this.localInput) {
      var listaId = this.localInput.getAttribute('list');
      this.datalist = listaId ? document.getElementById(listaId) : null;
    }
    this.itens = this.ler();
    this.filtrados = [];
    this.ativo = -1;
    this.ligar();
  }

  Equipamento.prototype.ler = function () {
    var itens = [];
    Array.prototype.forEach.call(this.select.options, function (opcao) {
      if (!opcao.value) {
        return;
      }
      var rotulo = (opcao.textContent || '').trim();
      itens.push({
        pk: opcao.value,
        rotulo: rotulo,
        busca: semAcento(rotulo),
        local: opcao.getAttribute('data-local') || '',
        localNome: opcao.getAttribute('data-local-nome') || '',
      });
    });
    return itens;
  };

  // O local do cadastro que combina com o que está escrito no campo do lugar.
  // Sem cadastro correspondente não há recorte: o texto livre continua valendo
  // como referência.
  Equipamento.prototype.localEscolhido = function () {
    if (!this.localInput || !this.datalist) {
      return null;
    }
    var nome = semAcento(this.localInput.value);
    if (!nome) {
      return null;
    }
    var opcoes = this.datalist.options;
    for (var i = 0; i < opcoes.length; i += 1) {
      if (semAcento(opcoes[i].value) === nome) {
        return {
          id: opcoes[i].getAttribute('data-local-id') || '',
          nome: opcoes[i].value,
        };
      }
    }
    return null;
  };

  Equipamento.prototype.ligar = function () {
    var self = this;
    // Só esconde a lista antiga quando a busca está (mesmo) pronta.
    this.container.classList.add('is-ligado');

    var etiqueta = document.querySelector('label[for="' + this.select.id + '"]');
    if (etiqueta && this.campo.id) {
      etiqueta.setAttribute('for', this.campo.id);
    }

    var escolhido = this.atual();
    this.campo.value = escolhido ? escolhido.rotulo : '';

    this.campo.addEventListener('input', function () {
      self.mostrar(self.filtrar(self.campo.value));
    });
    this.campo.addEventListener('focus', function () {
      self.mostrar(self.filtrar(self.campo.value));
    });
    this.campo.addEventListener('keydown', function (evento) {
      self.teclar(evento);
    });
    this.campo.addEventListener('blur', function () {
      self.fechar();
      self.restaurar();
    });
    // O clique tira o foco do campo antes de reagir; segurar o foco evita que a
    // lista feche antes da escolha.
    this.lista.addEventListener('mousedown', function (evento) {
      evento.preventDefault();
    });
    this.lista.addEventListener('click', function (evento) {
      var botao = evento.target.closest('[data-eithra-equipamento-opcao]');
      if (botao) {
        self.escolher(Number(botao.getAttribute('data-indice')));
      }
    });

    // Trocar o local recorta as sugestões. A nota acompanha o recorte: diz
    // quantos equipamentos o lugar tem e que ficar em branco é uma resposta.
    if (this.localInput) {
      var aoTrocarLocal = function () {
        self.aoTrocarLocal();
      };
      this.localInput.addEventListener('input', aoTrocarLocal);
      this.localInput.addEventListener('change', aoTrocarLocal);
      this.atualizarNota();
    }

    // A escolha pode vir de fora — do atalho que usa a sugestão do cadastro. A
    // busca visível acompanha o select e a nota do local se refaz.
    this.select.addEventListener('change', function () {
      self.restaurar();
      self.atualizarNota();
    });
  };

  Equipamento.prototype.aoTrocarLocal = function () {
    this.atualizarNota();
    // Só refaz a lista se ela estiver aberta: mexer no local não deve abrir
    // sugestões por conta própria.
    if (!this.lista.hidden) {
      this.mostrar(this.filtrar(this.campo.value));
    }
  };

  Equipamento.prototype.atualizarNota = function () {
    if (!this.nota) {
      return;
    }
    var escolhido = this.localEscolhido();
    if (!escolhido || !escolhido.id) {
      this.nota.hidden = true;
      this.nota.textContent = '';
      return;
    }
    var doLocal = this.itens.filter(function (item) {
      return item.local === escolhido.id;
    });
    this.nota.hidden = false;
    if (!doLocal.length) {
      this.nota.textContent =
        'O local ' +
        escolhido.nome +
        ' não tem equipamento cadastrado — o equipamento pode ficar em branco.';
      return;
    }
    if (doLocal.length === 1) {
      this.nota.textContent =
        'Equipamento do local ' +
        escolhido.nome +
        ': ' +
        doLocal[0].rotulo +
        '.';
      return;
    }
    this.nota.textContent =
      'Mostrando os ' +
      doLocal.length +
      ' equipamentos de ' +
      escolhido.nome +
      '.';
  };

  Equipamento.prototype.atual = function () {
    var valor = this.select.value;
    for (var i = 0; i < this.itens.length; i += 1) {
      if (this.itens[i].pk === valor) {
        return this.itens[i];
      }
    }
    return null;
  };

  Equipamento.prototype.restaurar = function () {
    var escolhido = this.atual();
    this.campo.value = escolhido ? escolhido.rotulo : '';
  };

  // Filtra os itens do cadastro pelo que foi digitado. Todo termo digitado
  // precisa aparecer no rótulo — assim "10 andar" acha o equipamento do 10º
  // andar e "al 10" acha pelo patrimônio. Quando um local está escolhido, a
  // lista se recorta aos equipamentos dele; o resto do cadastro continua
  // alcançável pela busca, para a divergência aparecer em vez de ser escondida.
  Equipamento.prototype.filtrar = function (termo) {
    var alvos = termos(termo);
    var escolhido = this.localEscolhido();
    var dentro = this.itens;
    if (escolhido && escolhido.id) {
      dentro = this.itens.filter(function (item) {
        return item.local === escolhido.id;
      });
    }
    var encontrados = dentro.filter(function (item) {
      return combina(item, alvos);
    });
    if (escolhido && escolhido.id && !encontrados.length && alvos.length) {
      encontrados = this.itens.filter(function (item) {
        return item.local !== escolhido.id && combina(item, alvos);
      });
    }
    return encontrados;
  };

  Equipamento.prototype.mostrar = function (encontrados) {
    // "Sem equipamento definido" fica sempre à mão: a escolha pode ser não ter
    // equipamento nenhum.
    var lista = [LIMPAR].concat(encontrados);
    this.filtrados = lista;
    this.ativo = -1;

    var self = this;
    this.lista.textContent = '';
    lista.forEach(function (item, indice) {
      self.lista.appendChild(self.construir(item, indice));
    });

    this.rotuloVazio(encontrados.length === 0);
    this.lista.hidden = false;
    this.campo.setAttribute('aria-expanded', 'true');
  };

  Equipamento.prototype.rotuloVazio = function (semResultado) {
    this.vazio.hidden = !semResultado;
  };

  Equipamento.prototype.construir = function (item, indice) {
    var opcao = document.createElement('li');
    opcao.setAttribute('role', 'option');
    opcao.setAttribute('aria-selected', 'false');

    var botao = document.createElement('button');
    botao.type = 'button';
    botao.className = 'eithra-equipamento-sugestao';
    if (item.limpar) {
      botao.classList.add('eithra-equipamento-sugestao--limpar');
    }
    botao.setAttribute('data-eithra-equipamento-opcao', '');
    botao.setAttribute('data-indice', String(indice));
    botao.textContent = item.rotulo;

    opcao.appendChild(botao);
    return opcao;
  };

  Equipamento.prototype.escolher = function (indice) {
    var item = this.filtrados[indice];
    if (!item) {
      return;
    }
    this.select.value = item.pk;
    this.select.dispatchEvent(new Event('change', { bubbles: true }));
    this.campo.value = item.limpar ? '' : item.rotulo;
    this.fechar();
    this.campo.focus();
  };

  Equipamento.prototype.fechar = function () {
    this.lista.hidden = true;
    this.vazio.hidden = true;
    this.campo.setAttribute('aria-expanded', 'false');
    this.ativo = -1;
  };

  Equipamento.prototype.teclar = function (evento) {
    if (evento.key === 'Escape') {
      this.fechar();
      return;
    }
    if (evento.key !== 'ArrowDown' && evento.key !== 'ArrowUp') {
      if (evento.key === 'Enter' && !this.lista.hidden && this.ativo >= 0) {
        evento.preventDefault();
        this.escolher(this.ativo);
      }
      return;
    }
    evento.preventDefault();
    if (this.lista.hidden) {
      this.mostrar(this.filtrar(this.campo.value));
      return;
    }
    var total = this.filtrados.length;
    if (!total) {
      return;
    }
    var passo = evento.key === 'ArrowDown' ? 1 : -1;
    this.ativo = (this.ativo + passo + total) % total;
    this.destacar();
  };

  Equipamento.prototype.destacar = function () {
    var ativo = this.ativo;
    var botoes = this.lista.querySelectorAll('[data-eithra-equipamento-opcao]');
    Array.prototype.forEach.call(botoes, function (botao, indice) {
      var marcado = indice === ativo;
      botao.setAttribute('aria-selected', marcado ? 'true' : 'false');
      botao.parentNode.setAttribute('aria-selected', marcado ? 'true' : 'false');
    });
  };

  function iniciar() {
    document.querySelectorAll(CONTAINER).forEach(function (container) {
      if (!container.eithraEquipamento) {
        container.eithraEquipamento = new Equipamento(container);
      }
    });
  }

  // O atalho "usar" da sugestão de ligação: completa o lugar e o equipamento do
  // cadastro no formulário. Nada é gravado — só os campos são preenchidos.
  document.addEventListener('click', function (evento) {
    var alvo = evento.target;
    var botao = alvo && alvo.closest && alvo.closest('[data-eithra-usar-sugestao]');
    if (!botao) {
      return;
    }
    var formulario = botao.closest('form');
    if (!formulario) {
      return;
    }
    var localNome = botao.getAttribute('data-local-nome') || '';
    var localId = botao.getAttribute('data-local-id') || '';
    var equipamentoId = botao.getAttribute('data-equipamento-id') || '';
    var localTexto = formulario.querySelector('input[name="local_texto"]');
    if (localTexto && localNome) {
      localTexto.value = localNome;
      localTexto.dispatchEvent(new Event('change', { bubbles: true }));
    }
    var selectLocal = formulario.querySelector('select[name="local"]');
    if (selectLocal && localId) {
      selectLocal.value = localId;
    }
    var select = formulario.querySelector('select[name="equipamento"]');
    if (select && equipamentoId) {
      select.value = equipamentoId;
      select.dispatchEvent(new Event('change', { bubbles: true }));
    }
  });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', iniciar);
  } else {
    iniciar();
  }
})();
