# Eithra Vision — Relatório de execução (ciclo autônomo)

- **Data:** 2026-12-01
- **Branch:** `main`
- **Base:** `1b3e79c` (V1) · trabalho das Fases 06–11 na árvore, sem commit ainda.

## O que foi feito

O ciclo avançou o Vision da V1 (só disponibilidade) para **disponibilidade com
memória + análise local + motor de eventos + tela de atenção**, sem tocar em
câmera real, sem IA na nuvem e sem aplicar migração no banco operacional.

## Classificação por fase

| Fase | Tema | Classificação |
| --- | --- | --- |
| 04 | Diagnóstico e arquitetura | CONCLUÍDA |
| 05 | Inventário de dispositivos/câmeras | CONCLUÍDA |
| 06 | Monitoramento de disponibilidade | CONCLUÍDA |
| 07 | Captura controlada / abstração de fonte | CONCLUÍDA |
| 08 | IA local (visão computacional) | CONCLUÍDA EM AMBIENTE SIMULADO |
| 09 | Motor de regras e eventos | CONCLUÍDA |
| 10 | Integração com o Eithra | PARCIAL |
| 11 | UX e indicadores | PARCIAL |
| 12 | Homologação automatizada | PARCIAL |
| 13 | Preparação para implantação | NÃO INICIADA |

"CONCLUÍDA EM AMBIENTE SIMULADO" quer dizer: a lógica está pronta e testada, mas
a qualidade sobre vídeo real **não foi medida** — não houve câmera real.

## Arquivos

- **Editados:** `apps/vision/constants.py`, `models.py`, `services.py`,
  `permissoes.py`, `views.py`, `urls.py`; `templates/pages/vision/cameras.html`.
- **Criados (código):** `apps/vision/fontes.py`, `log.py`, `deteccao.py`,
  `eventos.py`; `migrations/0002_...py`;
  `templates/pages/vision/atencao.html`;
  `tests/test_eventos.py`, `tests/test_atencao.py`, `tests/test_disponibilidade.py`.
- **Criados (documentação):** `docs/vision/STATUS.md`, `CHANGELOG.md`, este relatório.

## Testes

- `.\test-local.ps1 --noinput --keepdb apps.vision` → **46 OK**.
- `.\test-local.ps1 --noinput --keepdb apps.vision apps.demandas` → **585 OK**.
- `check`: sem problemas.

## Segurança e limites respeitados

- Nenhuma câmera real aberta; nenhum quadro real; nenhuma imagem de pessoa.
- Nenhuma chamada paga; nenhuma nuvem; nada instalado.
- Nenhuma migração aplicada ao banco operacional (`makemigrations` só).
- Credencial só em memória; todo log passa por `sem_credencial`.
- Alterações preexistentes da responsável (`.env.example`, `.env.local.example`,
  `acesso-remoto.ps1`, `local_data/`, `manage-local.ps1`) **não** entram no commit.

## Riscos e pendências

- A detecção HOG é a primeira camada: acerta pessoa de corpo inteiro e de frente,
  erra em ângulos ruins. Trocar por modelo melhor é plugável.
- A tela ainda não expõe a configuração de análise (ROI, finalidade).
- Falta a Fase 10 completa (portaria/notificação) e a Fase 13 (implantação).

## Próxima atividade

Tela de configuração da câmera (finalidade/ROI/análise) e indicadores de
disponibilidade por período.

---

# Ciclo 02 — revisão e amadurecimento

- **Data:** 2026-12-01
- **Base:** `c0b2823` (Fases 06–11) · trabalho do Ciclo 02 na árvore, sem commit.
- **Escopo entregue:** robustez da trava de execução (§4), detecção de imagem
  degradada e congelamento com duração (§6) e princípio "presença não é alerta"
  com `RegraOperacional` (§8/§9). Telas (§10/§11), indicadores (§12),
  implantação (§13), homologação real (§16) e documentação ampliada (§17)
  permanecem **pendentes** — ver STATUS.md.

## O que foi feito

- **`trava.py` reescrita.** Trava por arquivo que não fica presa: guarda dono
  (PID, máquina, token, carimbo), detecta órfã por processo morto (confirmado via
  `OpenProcess`/`GetExitCodeProcess` no Windows), máquina diferente ou idade
  acima do teto; assume com marca de reivindicação exclusiva (seguro em paralelo);
  libera só se ainda for dona.
- **`analise.py`.** `classificar_quadro` devolve média, desvio e as leituras
  `uniforme`, `escuro` e `claro`.
- **`services.py`.** Estado `DEGRADADA` (não conta falha, não gera demanda);
  congelamento exige repetição **e** duração (`CONGELADO_MINIMO_MIN`); filtro
  `monitoramento_ativo`; análise exige `finalidade` e `analise_habilitada`.
- **`eventos.py` + `RegraOperacional`.** Detecção nasce como observação; só regra
  ativa promove a alerta/sugestão. Regra nasce desligada.
- **Migração `0003`** (não destrutiva).

## Arquivos

- **Editados:** `apps/vision/analise.py`, `constants.py`, `eventos.py`,
  `models.py`, `services.py`, `trava.py`; `docs/vision/STATUS.md`, `CHANGELOG.md`,
  este relatório.
- **Criados:** `apps/vision/tests/test_trava.py`;
  `apps/vision/migrations/0003_...py`.
- **Atualizados (testes):** `tests/test_eventos.py`, `tests/test_checagem.py`,
  `tests/apoio.py`.
- **Alterações preexistentes da responsável** (`.env.example`,
  `.env.local.example`, `acesso-remoto.ps1`, `local_data/`, `manage-local.ps1`)
  **não** entram no commit.

## Testes

- `.\test-local.ps1 --noinput --keepdb apps.vision` → **66 OK**.
- `.\test-local.ps1 --noinput --keepdb apps.demandas` → **539 OK**.
- `.\manage-local.ps1 check` → sem problemas.

## Segurança e limites respeitados

- Nenhuma câmera real aberta; nenhum quadro real; nenhuma imagem de pessoa.
- Nenhuma chamada paga; nenhuma nuvem; nada instalado.
- Nenhuma migração aplicada ao banco operacional (`makemigrations` só).
- Sem push remoto (decisão do ciclo).

## Pendências do Ciclo 02

- §5 (revisão de monitoramento/frequência) e correlacionar por gravador.
- §7 (hardware do MSI, alternativas de detector: ONNX/OpenVINO/YOLO + licença).
- §10/§11 (telas de configuração da câmera e regras; ROI visual em JS sem React).
- §12 (indicadores com fórmulas documentadas).
- §13–§17 (worker/serviço, credenciais, licenciamento, roteiro de homologação,
  documentação ampliada).

