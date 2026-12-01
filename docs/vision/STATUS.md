# Eithra Vision — Status

Memória operacional do Eithra Vision. É o que permite retomar o trabalho sem
reler a conversa: onde estamos, o que falta e o que foi provado.

- **Atualizado em:** 2026-12-01 (Asia/Shanghai)
- **Branch:** `main`
- **Último commit do Vision:** `1b3e79c` (V1: câmeras, descoberta, aviso)
- **Trabalho em andamento:** Fases 06–11 (backend + tela de atenção) — pronto,
  rodando testes; **ainda não commitado**.

## Fase atual

V1 entregue e no `main`. Sobre ela, o ciclo autônomo acrescentou:

| Fase | Tema | Situação |
| --- | --- | --- |
| 04 | Diagnóstico e arquitetura | CONCLUÍDA (`diagnostico.md`) |
| 05 | Inventário de dispositivos/câmeras | CONCLUÍDA (V1) |
| 06 | Monitoramento de disponibilidade | CONCLUÍDA (histórico + reconexão progressiva) |
| 07 | Captura controlada / abstração de fonte | CONCLUÍDA (`fontes.py`) |
| 08 | IA local (visão computacional) | CONCLUÍDA EM AMBIENTE SIMULADO (`deteccao.py`, HOG) |
| 09 | Motor de regras e eventos | CONCLUÍDA (`eventos.py`) |
| 10 | Integração com o Eithra | PARCIAL (demanda via `criar_demanda`; falta portaria/notificações) |
| 11 | UX e indicadores | PARCIAL (tela de atenção; falta configuração de regras/ROI na tela) |
| 12 | Homologação automatizada | PARCIAL (46 testes em `apps.vision`) |
| 13 | Preparação para implantação | NÃO INICIADA |

## Próxima atividade

1. Tela de configuração da câmera: `finalidade`, `analise_habilitada` e
   `regiao_de_interesse` (hoje só existem no modelo).
2. Indicadores: disponibilidade por período a partir de `EventoDeDisponibilidade`.
3. Fase 10: levar o alerta à portaria/notificação, reutilizando o existente.

## Testes

- Comando: `.\test-local.ps1 --noinput --keepdb apps.vision apps.demandas`
- Resultado: **585 testes OK** (46 em `apps.vision`).
- Cobertura nova: `test_eventos.py`, `test_atencao.py`, `test_disponibilidade.py`.

## Commits locais

Nenhum desde `1b3e79c`. As mudanças das Fases 06–11 estão na árvore de trabalho.

## Riscos e limitações

- A IA de visão roda **em ambiente simulado** nos testes (HOG sobre quadros
  sintéticos). Não houve leitura de câmera real nem imagem de pessoa.
- `EventoVision` nunca grava imagem — só rótulo, região em fração do quadro e
  confiança. Não há reconhecimento facial nem identificação individual.
- O agendamento da checagem depende do Agendador do sistema (ver `agendador.md`).
- Não houve `migrate` no banco operacional: só `makemigrations`.
