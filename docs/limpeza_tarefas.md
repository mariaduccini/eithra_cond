# Carga da limpeza — `limpeza_rve.json` v2 (Etapa 4)

A carga única que transforma o arquivo combinado da limpeza em atividades
programadas do condomínio. Ela reaproveita os serviços que já existem
(`criar_checklist`, `criar_item_do_checklist`, `criar_rotina`) — o que a limpeza
cria é uma rotina como qualquer outra, sem motor próprio.

- Lógica da carga: [apps/rotinas/carga_limpeza.py](../apps/rotinas/carga_limpeza.py)
- Linha de comando: [scripts/carga_limpeza.py](../scripts/carga_limpeza.py)
- Testes: [apps/rotinas/tests/test_carga_limpeza.py](../apps/rotinas/tests/test_carga_limpeza.py)

---

## Como rodar

Sempre simula primeiro — sem `--gravar`, nada é escrito.

```
.\.venv\Scripts\python.exe scripts/carga_limpeza.py "CAMINHO\limpeza_rve.json" --condominio "Rio Vermelho Exclusive"
.\.venv\Scripts\python.exe scripts/carga_limpeza.py "CAMINHO\limpeza_rve.json" --condominio "Rio Vermelho Exclusive" --gravar
```

- `--condominio` aceita o **nome** (exato, sem diferenciar maiúsculas) ou o **id**.
- `--usuario` (opcional) é quem assina a carga; sem ele, usa o primeiro
  superusuário.
- Com `--gravar`, tudo roda dentro de uma transação: ou grava por inteiro, ou
  nada.

## Regras da carga

1. **Não cria locais.** Cada item aponta para um `LocalOperacional` do cadastro
   pelo **nome exato** (sem diferenciar maiúsculas). Local é cadastro do
   condomínio; a carga não inventa.
2. **Se faltar local, nada é gravado.** Antes de escrever qualquer coisa, a carga
   confere todos os nomes citados. Se algum não existir, ela para e lista os que
   faltam — o operador cadastra os locais e roda de novo.
3. **É idempotente.** Uma atividade cujo **título** já existe no condomínio é
   pulada. Rodar a carga duas vezes não duplica rotina, checklist, executante
   nem ocorrência.
4. **Cria os executantes que faltarem** como `Pessoa` do condomínio (sem login),
   apenas quando `--gravar` é usado.

## O que o arquivo traz (versão 2)

- `versao` — precisa ser `2`; outra versão é recusada.
- `tarefas` — catálogo de referência (T01…). Serve à documentação; as atividades
  é que viram rotina.
- `atividades` — cada uma vira **uma** atividade programada:
  - `titulo`, `executante`, `posto`, `dia_semana`, `primeira_data`, `inicio`, `fim`;
  - `repete` — "a cada 2 semanas";
  - `itens` — viram o checklist, na ordem em que aparecem. Cada item tem
    `titulo`, `horario`, `minutos`, `local` (texto que casa por nome exato com o
    cadastro), `detalhe` e `olhe_tambem`.
- `executantes` — os nomes citados; os que não existirem são criados.

### O que a atividade vira

Cada atividade do arquivo gera:

- um `ModeloChecklist` com os itens (item do arquivo → `ItemModeloChecklist`,
  com `local`, `horario_sugerido`, `minutos` e `olhe_tambem`);
- uma `RotinaRecorrente` com `tipo`/`categoria` = Limpeza, periodicidade
  **semanal** com **intervalo 2** (a cada duas semanas), no `dia_semana` e a
  partir da `primeira_data` — é o que separa a **semana A** da **semana B**;
- a primeira ocorrência já preparada, como em qualquer rotina (o serviço copia o
  checklist para a execução).

## Limitações

- A carga não atualiza atividade já existente — apenas cria o que falta. Para
  corrigir algo depois, use a edição pelo app.
- A carga não cria nem ajusta locais: depende de o cadastro estar pronto.
