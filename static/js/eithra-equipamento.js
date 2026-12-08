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
    if (!this.select || !this.painel || !this.campo || !this.lista || !this.vazio) {
      return;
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
      itens.push({ pk: opcao.value, rotulo: rotulo, busca: semAcento(rotulo) });
    });
    return itens;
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
  // andar e "al 10" acha pelo patrimônio.
  Equipamento.prototype.filtrar = function (termo) {
    var alvos = termos(termo);
    var encontrados = this.itens.filter(function (item) {
      return combina(item, alvos);
    });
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

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', iniciar);
  } else {
    iniciar();
  }
})();
