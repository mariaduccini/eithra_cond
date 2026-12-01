# Eithra Vision — Status

Memória operacional do Eithra Vision. É o que permite retomar o trabalho sem
reler a conversa: onde estamos, o que falta e o que foi provado.

- **Atualizado em:** 2026-12-01 (Asia/Shanghai)
- **Branch:** `main`
- **Último commit do Vision:** `c0b2823` (Fases 06–11 — histórico, análise e eventos)
- **Trabalho em andamento:** Ciclo 02 (revisão e amadurecimento) na árvore de
  trabalho; **ainda não commitado**.

## Fase atual

V1 e as Fases 06–11 estão no `main`. Sobre elas, o Ciclo 02 acrescentou:

| Fase | Tema | Situação |
| --- | --- | --- |
| 04 | Diagnóstico e arquitetura | CONCLUÍDA (`diagnostico.md`) |
| 05 | Inventário de dispositivos/câmeras | CONCLUÍDA (V1) |
| 06 | Monitoramento de disponibilidade | CONCLUÍDA (histórico + reconexão progressiva) |
| 07 | Captura controlada / abstração de fonte | CONCLUÍDA (`fontes.py`) |
| 08 | IA local (visão computacional) | CONCLUÍDA EM AMBIENTE SIMULADO (`deteccao.py`, HOG) |
| 09 | Motor de regras e eventos | CONCLUÍDA (`eventos.py` + `RegraOperacional`) |
| 10 | Integração com o Eithra | PARCIAL (demanda via `criar_demanda`; falta portaria/notificações) |
| 11 | UX e indicadores | PARCIAL (tela de atenção; falta configuração de regras/ROI na tela) |
| 12 | Homologação automatizada | PARCIAL (66 testes em `apps.vision`) |
| 13 | Preparação para implantação | NÃO INICIADA |

## Ciclo 02 — revisão e amadurecimento (na árvore, sem commit)

- **Trava de execução robusta (`trava.py`).** A trava por arquivo deixa de ficar
  presa: o arquivo guarda dono (PID, máquina, carimbo) e quem chega depois decide
  sozinho se pode assumir. Três sinais de órfã — processo morto (confirmado de
  verdade, inclusive no Windows), máquina diferente com arquivo antigo, ou idade
  acima do teto. A recuperação é segura em paralelo (marca de reivindicação
  exclusiva). Não depende mais de apagar arquivo à mão.
- **Imagem degradada (`DEGRADADA`).** Imagem muito escura ou muito clara não é
  "sem imagem": chegou, mas não serve. Não conta falha e não gera demanda.
- **Congelamento com duração.** "Imagem congelada" só é afirmada quando o quadro
  igual se repete **e** a repetição já dura o mínimo (20 min): garagem vazia e
  elevador parado não são câmera travada.
- **Presença não é alerta (`RegraOperacional`).** Uma detecção nasce sempre como
  **observação**. Só uma regra operacional **ativa** — que nasce desligada, à
  espera de aprovação da gestão — promove para alerta ou sugestão. Ver uma pessoa
  não gera demanda sozinho.
- **Análise só com finalidade.** A câmera só entra na análise se tiver
  `finalidade` cadastrada e `analise_habilitada`. Sem isso, nada é analisado.
- **`monitoramento_ativo`.** Retira a câmera da checagem sem apagá-la (útil em
  manutenção programada).
- **Migração `0003`.** Campos `congelado_desde` e `monitoramento_ativo`, ajuste
  de `estado` e o modelo `RegraOperacional`. **Não destrutiva** — só acrescenta.

## Próxima atividade

1. Tela de configuração da câmera: `finalidade`, `analise_habilitada`,
   `regiao_de_interesse` (ROI visual) e `monitoramento_ativo`.
2. Indicadores: disponibilidade por período a partir de `EventoDeDisponibilidade`.
3. Tela/gestão de `RegraOperacional` (criar, ativar, finalidades).
4. Fase 10: levar o alerta à portaria/notificação, reutilizando o existente.

## Testes

- Comando: `.\test-local.ps1 --noinput --keepdb apps.vision apps.demandas`
- Resultado: **605 testes OK** (66 em `apps.vision`; 539 em `apps.demandas`).
- Cobertura nova do Ciclo 02: `test_trava.py`; casos de congelamento com duração,
  imagem degradada, câmera em manutenção, queda coletiva do gravador e promoção
  por regra em `test_eventos.py`/`test_checagem.py`.

## Commits locais

- `c0b2823` — Fases 06–11.
- Ciclo 02: **pendente de commit** (na árvore de trabalho).

## Riscos e limitações

- A IA de visão roda **em ambiente simulado** nos testes (HOG sobre quadros
  sintéticos). Não houve leitura de câmera real nem imagem de pessoa. A
  qualidade generativa real **não** foi medida.
- `EventoVision` nunca grava imagem — só rótulo, região em fração do quadro e
  confiança. Não há reconhecimento facial nem identificação individual.
- Obstrução da lente tende a cair em "sem imagem" (uniforme); não há detector
  dedicado de obstrução.
- A UI ainda não expõe finalidade/ROI/análise nem gestão de regras.
- O agendamento da checagem depende do Agendador do sistema (ver `agendador.md`).
- Não houve `migrate` no banco operacional: só `makemigrations`.
- **Sem push remoto** por decisão do ciclo (§1/§2 do protocolo).
