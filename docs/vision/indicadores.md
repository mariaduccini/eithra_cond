# Eithra Vision — Indicadores

Os números do Vision saem todos das tabelas que ele mesmo mantém: o estado atual
de cada câmera (`ConfiguracaoCamera`), o histórico de disponibilidade
(`EventoDeDisponibilidade`) e os eventos da análise (`EventoVision`). Nada é
medido por fora, e cada indicador abaixo traz a sua **fórmula** e o seu
**denominador** — porque um número sem denominador mente.

As contas ficam em `apps/vision/indicadores.py`; a tela é
`templates/pages/vision/indicadores.html`, em `vision:indicadores`.

## O princípio: sem avaliação não é "bem"

Uma câmera que o Vision **não chegou a olhar** não é "disponível". É
**sem avaliação** — nem bem, nem mal, porque não se sabe. O que não foi avaliado
nunca entra na conta como se estivesse bem:

- Sem nenhuma câmera avaliada, a disponibilidade é **"não confirmada"**
  (`None`), e a tela mostra "—". Nunca 100%.
- Câmera fora da checagem (`monitoramento_ativo` desligado, em manutenção, ou sem
  `ultima_checagem`) é "sem avaliação", e aparece listada à parte.
- Nos indicadores de tempo, só entram as câmeras com **estado conhecido no
  início da janela**. Câmera sem estado inicial não entra no denominador.

Estados considerados "de pé" (`ok`): `EstadoCamera.OK` e `EstadoGravador.OK`.
Todo o resto — sem imagem, imagem congelada, degradada, sem conexão, credencial
recusada — é indisponível para o indicador. O denominador é sempre explícito.

## Agora (retrato do momento)

| Indicador | Fórmula | Denominador |
| --- | --- | --- |
| Câmeras | nº de câmeras do condomínio | — |
| Avaliadas | câmeras com `monitoramento_ativo` e `ultima_checagem` | — |
| Sem avaliação | total − avaliadas | — |
| Com problema | avaliadas − ok | avaliadas |
| **Disponibilidade atual** | ok ÷ avaliadas | **avaliadas** (não o total) |

- **Por gravador:** a mesma conta, agrupada por gravador (`grupo.avaliadas`,
  `grupo.ok`, `grupo.disponibilidade`).
- **Por local:** a mesma conta, agrupada pelo local operacional do equipamento
  ("Sem local" quando não há).

## Últimos 7 dias (janela padrão)

`JANELA_PADRAO_DIAS = 7`. A janela é `(agora − 7 dias, agora)`; o início e o fim
são passados explicitamente (`janela_padrao`), para o cálculo ser reprodutível.

### Tempo indisponível

Para cada câmera com estado conhecido no início da janela, percorre-se a linha do
tempo das transições — **as da própria câmera e as do gravador dela** —, somando
o tempo em cada estado.

- **Fórmula:** `tempo fora do ar ÷ tempo observado`.
- **Denominador:** o tempo observado somado de todas as câmeras avaliadas
  (`segundos_observados`). Sem nenhuma, o resultado é `None`.
- Uma câmera está indisponível quando ela falha **ou** quando o gravador dela
  cai: as duas séries entram na mesma linha do tempo, para não contar a queda do
  DVR como se cada canal tivesse caído por conta própria.

### Recuperação média

Um intervalo de recuperação começa quando a câmera (ou o gravador) sai de "ok" e
termina quando volta a "ok".

- **Fórmula:** média dos intervalos de recuperação fechados na janela.
- **Denominador:** só os intervalos que **voltaram**. Uma falha ainda aberta no
  fim da janela não entra — não se mede a recuperação que não aconteceu. Sem
  nenhuma recuperação, `None`.

### Falhas no período

- **Fórmula:** uma falha é uma transição de "ok" para "não ok". `total` é a soma
  das quedas de todas as câmeras na janela.
- `por_camera` guarda as quedas por câmera; `recorrentes` (quando `minimo` é
  dado) são as que caíram `minimo` vezes ou mais.

### Degradação persistente

- **Fórmula:** câmeras com `degradada_desde` há mais que o limite da política
  (`configuracao.degradada_limite_min`, padrão 30 min).
- Degradação é imagem escura ou clara demais: chegou, mas não serve. Não conta
  falha e, por padrão, não gera aviso — só marca o estado.

## Eventos e decisões

| Indicador | Fórmula |
| --- | --- |
| Eventos pendentes | eventos `aberto` do tipo `alerta` ou `sugestao` |
| Sugestões confirmadas | sugestões com estado `confirmado` |
| Sugestões descartadas | sugestões com estado `descartado` |
| Demandas originadas | sugestões confirmadas com `demanda` não nula |

A confirmação usa o fluxo de sempre (`criar_demanda`): o Vision propõe, a pessoa
decide. O indicador só conta o que a gestão fez.
