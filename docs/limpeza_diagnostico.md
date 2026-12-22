# Limpeza dentro de Atividades programadas — diagnóstico (Etapa 0)

Leitura feita antes de qualquer alteração de código. Cada resposta aponta arquivo
e linha. A conclusão está no fim: **nada do que a limpeza pede quebra o
comportamento atual**, então as etapas seguintes podem ser implementadas.

---

## a) Como `RotinaRecorrente` guarda a periodicidade — e se já faz "a cada 2 semanas, na quinta"

O ritmo não é uma expressão de calendário: são campos simples.

- `RotinaRecorrente.periodicidade_tipo` — `CharField` com `choices=Periodicidade`
  ([apps/rotinas/models.py:320](../apps/rotinas/models.py#L320-L325)).
- `RotinaRecorrente.intervalo` — `PositiveIntegerField` (quantos períodos entre
  uma ocorrência e a seguinte)
  ([apps/rotinas/models.py:326](../apps/rotinas/models.py#L326-L330)).
- `RotinaRecorrente.dia_semana` — `PositiveSmallIntegerField` (0 = segunda)
  ([apps/rotinas/models.py:331](../apps/rotinas/models.py#L331-L337)).
- `dia_mes` e `mes_ano` completam o caso mensal e anual
  ([apps/rotinas/models.py:338](../apps/rotinas/models.py#L338-L353)).

Os valores de `Periodicidade` são `diaria`, `semanal`, `mensal`, `anual` e
`intervalo_dias` ([apps/core/recorrencia.py:25](../apps/core/recorrencia.py#L25-L38)).

A conta vive em `calcular_proxima_data`
([apps/core/recorrencia.py:145](../apps/core/recorrencia.py#L145-L181)) e, para o
caso semanal, em `_proxima_semanal`
([apps/core/recorrencia.py:76](../apps/core/recorrencia.py#L76-L84)): ela respeita
o `intervalo` (a cada N semanas) e o `dia_semana`.

**Já faz "a cada 2 semanas, na quinta".** Basta `periodicidade_tipo=semanal`,
`intervalo=2`, `dia_semana=3`. Exemplo de leitura: início numa segunda 01/12/2025,
dia 08/12 e 22/12 (saltando o 15/12). **Não falta campo no modelo** — falta só
deixar a escolha mais visível na tela (item 4 da Etapa 1: "a cada [1|2|3|4]
semanas" dentro de "Toda semana").

Na tela, o componente `templates/components/_repete.html` já sabe montar esse
ritmo pela opção "Outra → A cada N → semanas"
([_repete.html:109](../templates/components/_repete.html#L109),
[_repete.html:369](../templates/components/_repete.html#L369-L371)) e reabre
corretamente um ritmo semanal com N>1 como "outra"
([_repete.html:251](../templates/components/_repete.html#L251)).

## b) Como é o checklist de uma atividade e o que a execução copia dele

O modelo do checklist é `ModeloChecklist`
([apps/rotinas/models.py:81](../apps/rotinas/models.py#L81)), e cada tarefa é um
`ItemModeloChecklist` com `descricao`, `ordem`, `obrigatorio` e `ativo`
([apps/rotinas/models.py:147](../apps/rotinas/models.py#L147-L205)).

Na geração da ocorrência, `_copiar_checklist`
([apps/rotinas/services.py:456](../apps/rotinas/services.py#L456-L479)) cria um
`ItemExecucaoChecklist` por tarefa ativa, **copiando o texto** (e a ordem e a
obrigatoriedade). O item da execução guarda cópia do texto **e** aponta para o
modelo de origem por `item_modelo`, que é vínculo frouxo (`SET_NULL`) e serve só
de rastro — não reescreve o histórico
([apps/rotinas/models.py:914](../apps/rotinas/models.py#L914-L927)).

Ou seja: **é retrato**, não referência viva. Mudar o modelo depois não toca no
que já foi gerado. É exatamente o comportamento que o item 3 da Etapa 1 precisa
estender (copiar também `local`, `horario_sugerido`, `minutos` e `olhe_tambem`).

## c) Marcar um item, "não aplicável" com motivo e "Abrir demanda"

- **Marcar / não aplicável:** `tratar_item_checklist`
  ([apps/rotinas/services.py:609](../apps/rotinas/services.py#L609-L654)) recebe
  `status` igual a `concluido` ou `nao_aplicavel`
  (`STATUS_QUE_TRATAM_O_ITEM`,
  [apps/rotinas/constants.py:101](../apps/rotinas/constants.py#L101-L104)).
  View: `tratar_item` ([apps/rotinas/views.py:574](../apps/rotinas/views.py#L574)).
- **"Não aplicável" com motivo:** **não há campo `motivo` dedicado.** O motivo é
  gravado em `ItemExecucaoChecklist.observacao`
  ([apps/rotinas/models.py:944](../apps/rotinas/models.py#L944-L948)), junto com
  o status ([apps/rotinas/services.py:648](../apps/rotinas/services.py#L648-L650)).
  Para os motivos em chips ("Faltou tempo", …) da Etapa 3, basta escrever esse
  texto na `observacao`; **não é preciso migração** (decisão: reaproveitar
  `observacao`, evitando campo novo sem necessidade).
- **"Abrir demanda":** `abrir_demanda_da_execucao`
  ([apps/rotinas/services.py:736](../apps/rotinas/services.py#L736-L769)) cria a
  demanda pelo `criar_demanda` (procedência `OrigemDemanda.SISTEMA`), já com o
  **local da rotina** preenchido, e grava o vínculo único
  `ExecucaoRotina.demanda_gerada`
  ([apps/rotinas/models.py:704](../apps/rotinas/models.py#L704-L712)).
  View: `demanda` ([apps/rotinas/views.py:727](../apps/rotinas/views.py#L727)).
  Hoje a demanda nasce **no nível da execução**, não por item — a Etapa 3 pede o
  local da linha, o que se resolve passando o local do item quando a demanda vier
  de um item do checklist.

## d) Existe cadastro de funcionário?

Existe **Pessoa** (`comunidade.Pessoa`,
[apps/comunidade/models.py:341](../apps/comunidade/models.py#L341)), por
condomínio, com nome, telefone, e-mail e conta opcional. **Não há marca de
"funcionário do condomínio".**

O vínculo existente é `VinculoPessoaUnidade` com
`TipoVinculoPessoaUnidade.FUNCIONARIO_UNIDADE` = "Funcionário da unidade"
([apps/comunidade/constants.py:30](../apps/comunidade/constants.py#L30)) — e ele
**exige uma Unidade**: é o funcionário *da unidade* (a diarista da casa), não o
funcionário do prédio.

Conclusão: para o executante da limpeza (quem faz, **sem acesso ao app**), o
cadastro certo é **`Pessoa`**, sem login. É o que a Etapa 1, item 2 usa
(`RotinaRecorrente.executante = FK comunidade.Pessoa`). A carga inicial (Etapa 4)
cria as `Pessoa`s que faltarem; o "vínculo funcionário" a que o prompt se refere
é essa ligação por `Pessoa`, e não `Funcionario_unidade` (que exigiria unidade).

## e) Onde as execuções aparecem no Painel e nos atrasados

- **Painel "Precisa de você":** montado por `precisa_de_voce`
  ([apps/core/painel.py:74](../apps/core/painel.py#L74-L97)); as ocorrências de
  rotina entram por `_das_rotinas`, que traz as **atrasadas** (`data_prevista <
  hoje`, pendentes) **agrupadas por rotina — uma linha por rotina**
  ([apps/core/painel.py:495](../apps/core/painel.py#L495-L533)).
- **"Meu dia":** `itens_do_meu_dia`
  ([apps/core/meu_dia.py:172](../apps/core/meu_dia.py#L172)) chama `_das_rotinas`
  ([apps/core/meu_dia.py:220](../apps/core/meu_dia.py#L220-L243)), com as
  ocorrências **minhas** (`responsavel=usuário`) previstas até hoje.
- **Lista de execuções e "atrasadas":** a tela `rotinas:execucoes`
  ([apps/rotinas/views.py:560](../apps/rotinas/views.py#L560)) com o recorte
  `atrasadas` ([apps/rotinas/views.py:1652](../apps/rotinas/views.py#L1652-L1653)).

É nesses dois lugares (Painel e Meu dia) que o item 5 da Etapa 1 entra: em vez de
listar as execuções de limpeza item a item, mostrar a linha-resumo
"Limpeza de hoje: N de M folhas lançadas" (Painel) e "Folhas de limpeza sem
lançar: N".

---

## Conclusão da Etapa 0

- A periodicidade "a cada N semanas" **já existe** no domínio e na conta
  (`_proxima_semanal`) — só a interface precisa do atalho. Sem migração.
- O item do checklist **já copia o texto** para a execução (é retrato). Estender
  a cópia a mais quatro campos é aditivo (`null`/`blank`), não quebra nada.
- "Não aplicável" **já existe**; o motivo cabe na `observacao` já existente.
- "Abrir demanda" **já existe** no nível da execução.
- O executante usa `Pessoa`, cadastro que já existe.
- Nada disso exige alterar o comportamento atual de forma incompatível.

**Portanto: sigo para a Etapa 1.** As extensões são todas opcionais/nulas e a
leitura continua funcionando para os registros antigos (que já existem com estes
campos vazios).
