# Eithra Vision — Changelog

Só o que mudou de comportamento, por entrega. A ordem é a do trabalho.

## Não lançado — Ciclo 02 (revisão e amadurecimento)

- **Trava de execução robusta.** `trava.py` deixa de ficar presa: o arquivo
  guarda dono (PID, máquina, carimbo) e quem chega depois assume a trava órfã
  sozinho — processo morto, máquina diferente ou idade acima do teto. Recuperação
  segura em paralelo, **sem** depender de apagar o arquivo à mão.
- **Imagem degradada.** Novo estado `degradada`: imagem muito escura ou muito
  clara chegou, mas não serve. Não conta falha e não gera demanda.
- **Congelamento com duração.** "Imagem congelada" só é afirmada quando a
  repetição do quadro dura o mínimo (20 min). Cena parada (garagem vazia, elevador
  parado) não é câmera travada.
- **Presença não é alerta.** Uma detecção nasce sempre como **observação**. Só
  uma `RegraOperacional` **ativa** promove para alerta ou sugestão; a regra nasce
  desligada, à espera da aprovação da gestão.
- **Análise exige finalidade.** A câmera só entra na análise com `finalidade`
  cadastrada e `analise_habilitada`.
- **`monitoramento_ativo`.** Retira a câmera da checagem sem apagá-la.
- **Migração `0003`.** Campos `congelado_desde`, `monitoramento_ativo`, ajuste de
  `estado` e o modelo `RegraOperacional`. Não destrutiva.

### Ciclo 02 — etapas A a I

- **A — Monitoramento robusto.** Limiares em `configuracao.py` lidos de
  `settings.EITHRA_VISION` em runtime; congelamento em dois degraus; teto de
  duração por rodada; timeout por câmera; manutenção programada com volta
  automática; queda do gravador não multiplica avisos; retenção via `vision_limpar`.
  **Migração `0004`** (não destrutiva).
- **B — Configuração das câmeras.** Tela `camera.html` + `FormularioDeCamera`
  (nome, local, finalidade, criticidade, monitoramento, análise, manutenção,
  timeout, ROI); análise exige finalidade; ROI validado em %; `eithra-roi.js`.
- **C — Gestão das regras.** Tela `regras.html` + `FormularioDeRegra`; regra
  **nasce desligada**; confiança mínima consultada pelo motor; associação às
  câmeras **por finalidade**. **Migração `0005`**.
- **D — Experiência do usuário.** Tela `visao_geral.html` (resumo + áreas) e
  `historico.html` (mudanças de estado); layout responsivo por Bootstrap.
- **E — Indicadores.** Módulo `indicadores.py`, tela `indicadores.html` e
  `indicadores.md`; princípio "sem avaliação não é bem"; sem migração.
- **F — IA local.** `vision_diagnostico` e `vision_benchmark`; achado do HOG
  indisponível (`opencv-python 5.1.0.95` sem `objdetect`); detector plugável;
  decisão de não trocar o detector. Sem migração; nenhuma dependência nova.
- **G — Worker e continuidade.** `worker.py` (laço fora do web), batida de
  coração, `vision_saude`, desligamento limpo, controle de concorrência/frequência/
  recursos; scripts de Agendador em `scripts/vision/` (**não executados**). Sem
  migração.
- **H — Segurança e dependências.** Pin do OpenCV corrigido
  (`opencv-python-headless==5.1.0` → `opencv-python==5.1.0.95`); máscara de
  credencial endurecida (alcança o **último** `@`); revisão em `seguranca.md`.
  Sem migração.
- **I — Homologação real.** Roteiro em `homologacao.md` (**não executado**).
  Sem código alterado.

## Não lançado — Fases 06–11

- **Disponibilidade com memória (Fase 06).** `ConfiguracaoGravador` e
  `ConfiguracaoCamera` passam a guardar `ultima_falha_em`, `ultima_recuperacao_em`
  e `proxima_checagem_em`. Novo modelo `EventoDeDisponibilidade`: registra a
  mudança de estado no tempo — só quando o estado muda, não a cada batida.
- **Reconexão progressiva (Fase 06).** Quem está bem volta no ritmo normal
  (10 min); a cada falha o intervalo dobra, até 60 min. `checar_todos` pula quem
  ainda não está na hora.
- **Abstração de fonte de vídeo (Fase 07).** `fontes.py` — `FonteRTSP`,
  `FonteDeArquivo`, `FonteSintetica`. A checagem deixa de falar direto com o
  OpenCV e passa a pedir um quadro a uma fonte.
- **Log estruturado sem credencial (Fase 07).** `log.py` — todo valor passa por
  `sem_credencial` antes de virar log.
- **Análise local de pessoas (Fase 08).** `deteccao.py` — detector HOG embutido
  no OpenCV, sem download e sem nuvem. Detecta "pessoa", nunca identifica quem.
- **Motor de eventos (Fase 09).** `eventos.py` e o modelo `EventoVision`: uma
  detecção é indício; repetida na janela, vira a mesma ocorrência; repetida o
  bastante, vira **sugestão**. Nada cria demanda sozinho.
- **Tela de atenção (Fase 11).** `vision:atencao` — o que a análise viu e espera
  decisão. Confirmar cria a demanda pelo fluxo de sempre; descartar não cria nada.
  Alcançada pelo botão "Atenção" na tela de câmeras.
- **Migração `0002`.** Campos de disponibilidade/ROI e as tabelas `EventoVision`
  e `EventoDeDisponibilidade`. Não destrutiva: só acrescenta.

## V1 — base (`1b3e79c`)

- Câmeras e DVRs como `Equipamento`; descoberta de canais do gravador; aviso de
  câmera sem imagem pela demanda de sempre; tela de câmeras com estado, local e
  marca de crítica.
