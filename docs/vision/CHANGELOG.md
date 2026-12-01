# Eithra Vision — Changelog

Só o que mudou de comportamento, por entrega. A ordem é a do trabalho.

## Não lançado (trabalho das Fases 06–11)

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
