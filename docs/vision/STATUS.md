# Eithra Vision — Status

Memória operacional do Eithra Vision. É o que permite retomar o trabalho sem
reler a conversa: onde estamos, o que falta e o que foi provado.

- **Atualizado em:** 2026-12-01 (Asia/Shanghai)
- **Branch:** `main`
- **Último commit do Vision:** commit desta etapa (Ciclo 02, Etapa K)
- **Trabalho em andamento:** Ciclo 02 (revisão e amadurecimento) — **Etapas A a K
  concluídas**; a Etapa K (homologação automatizada) foi commitada nesta etapa.

## Fase atual

V1 e as Fases 06–11 estão no `main`. Sobre elas, o Ciclo 02 acrescentou:

| Fase | Tema | Situação |
| --- | --- | --- |
| 04 | Diagnóstico e arquitetura | CONCLUÍDA (`diagnostico.md`) |
| 05 | Inventário de dispositivos/câmeras | CONCLUÍDA (V1) |
| 06 | Monitoramento de disponibilidade | CONCLUÍDA (histórico + reconexão progressiva) |
| 07 | Captura controlada / abstração de fonte | CONCLUÍDA (`fontes.py`) |
| 08 | IA local (visão computacional) | CONCLUÍDA EM AMBIENTE SIMULADO (`deteccao.py`; HOG plugável — ver achado na Etapa F) |
| 09 | Motor de regras e eventos | CONCLUÍDA (`eventos.py` + `RegraOperacional`) |
| 10 | Integração com o Eithra | PARCIAL (demanda via `criar_demanda`; falta portaria/notificações) |
| 11 | UX e indicadores | CONCLUÍDA (telas de câmeras/atenção/configuração + indicadores) |
| 12 | Homologação automatizada | PARCIAL (151 testes em `apps.vision`; falta a homologação real em campo) |
| 13 | Preparação para implantação | NÃO INICIADA |

## Ciclo 02 — revisão e amadurecimento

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

### Etapa A — monitoramento robusto (commit `359ebbb`)

- Limiares em `configuracao.py`, lidos de `settings.EITHRA_VISION` em runtime —
  sem recompilar. Congelamento em **dois degraus** (suspeita 5 min → confirmado
  20 min).
- Teto de duração por rodada (`LIMITE_RODADA_SEGUNDOS`): rodada parcial em vez de
  rodada que nunca termina. Timeout por câmera (`timeout_s`).
- Manutenção programada (`manutencao_ate`) com volta automática; queda do
  gravador não multiplica avisos por câmera.
- Degradação persistente só vira aviso com `degradada_gera_aviso` (nasce
  desligado). Retenção de observações via comando `vision_limpar`.
- **Migração `0004`** (`degradada_desde`, `manutencao_ate`, `timeout_s`). Não
  destrutiva.

### Etapa B — configuração das câmeras (na árvore)

- Tela `camera.html` + `FormularioDeCamera`: nome, local, finalidade,
  criticidade, monitoramento, análise, manutenção, timeout e região de interesse.
- **Validação no backend**: análise habilitada exige finalidade; ROI validado
  (0–100%, precisa caber no quadro). Configuração inválida **não** é salva — e
  nada começa a analisar.
- ROI pedido em porcentagem com prévia em JS (`eithra-roi.js`, sem React); o
  modelo guarda fração do quadro.

### Etapa C — gestão das regras operacionais (na árvore)

- Tela `regras.html` + `FormularioDeRegra`: criar, editar, ativar/desligar.
  Parâmetros: rótulo, finalidades, janela, repetições, **confiança mínima** e
  resultado. Auditoria por `criado_por`/`atualizado_por`.
- A regra **nasce desligada**; a ativação é decisão à parte — nenhuma regra real
  é habilitada automaticamente.
- A confiança mínima da regra é consultada pelo motor (`eventos._regra_aplicavel`):
  detecção fraca não dispara regra exigente.
- Associação às câmeras **por finalidade** (sem M2M). **Migração `0005`**.

### Etapa D — experiência do usuário (commit `2aa8a5c`)

- **Visão geral** (`visao_geral.html`): resumo das câmeras, o que está na atenção
  e as áreas do módulo (Câmeras, Atenção, Regras, Histórico). Continua um só item
  de menu; a visão geral organiza as áreas.
- **Histórico** (`historico.html`): mudanças de estado de gravadores e câmeras.
- Layout responsivo por classes Bootstrap (`col-6 col-lg-3`, `table-responsive`,
  `flex-wrap`).

### Etapa E — indicadores (commit `9976fbd`)

- **Módulo `indicadores.py`**: disponibilidade atual, tempo indisponível,
  recuperação média, falhas no período, degradação persistente, eventos
  pendentes e decisões sobre sugestões — tudo calculado das tabelas existentes,
  sem medição externa.
- **Princípio do "sem avaliação"**: câmera que o Vision não olhou não entra como
  disponível. Sem nenhuma avaliada, a disponibilidade é `None` ("não
  confirmada"), nunca 100%. Nos indicadores de tempo, só entram câmeras com
  estado conhecido no início da janela.
- A queda do gravador derruba os canais: as transições do gravador entram na
  mesma linha do tempo da câmera, para não contar a queda do DVR como se cada
  canal tivesse caído sozinho.
- **Tela** `indicadores.html` (atalho na visão geral) e definições em
  `docs/vision/indicadores.md`. **Sem migração** — só usa campos existentes.

### Etapa F — IA local (commit `01b8b19`)

- **Diagnóstico da máquina** (`vision_diagnostico`): MSI Modern 15 F1MG, Windows
  11, Intel 12 núcleos, 15,7 GB, GPU Intel integrada, Python 3.12.10, OpenCV
  5.1.0, NumPy 2.5.5, onnxruntime 1.32.0, sem OpenVINO/torch/tensorflow.
- **Achado:** o pacote instalado é `opencv-python 5.1.0.95` (não o
  `opencv-python-headless` declarado) e **não traz `objdetect`** — logo, **não há
  `HOGDescriptor`**. O HOG **não roda neste ambiente**.
- **Correção de honestidade:** `DetectorDePessoasHOG.disponivel()`/`detectar()`
  checam `HOGDescriptor` e se declaram **indisponíveis** em vez de estourar;
  `detector_disponivel()` passa a refletir o **detector configurado**.
- **Detector plugável:** registro `DETECTORES`/`DETECTOR_PADRAO` e
  `detector_por_nome()` (lê `settings.EITHRA_VISION["detector"]`; nome
  desconhecido cai no padrão). Trocar de modelo é trocar um nome.
- **Benchmark** (`vision_benchmark`): latência/FPS sobre quadros sintéticos, sem
  imagem real. Aqui ele **avisa** que o detector não está disponível.
- **Decisão:** não trocar o detector. A troca por ONNX/OpenVINO só com número na
  mão e/ou necessidade real. Sem migração; nenhuma dependência nova.
- Documentado em `docs/vision/ia_local.md` (máquina, achado, alternativas e
  licenças — inclui o alerta de que YOLO/Ultralytics é AGPL-3.0).

### Etapa G — worker e continuidade (commit desta etapa)

- **Laço fora do Django web** (`worker.py`): a checagem contínua nunca roda
  dentro de uma requisição. Dois modos usam o mesmo caminho (`services.checar_todos`):
  rodada avulsa por agendador (`vision_checar`) ou worker em laço
  (`vision_worker`). A trava de arquivo impede que os dois rodem juntos.
- **Batida de coração** gravada de forma atômica (`.tmp` + troca de nome) e
  **saúde** por comando `vision_saude` (lê só a batida; código de saída `!= 0`
  quando parado; estados `ok`/`ausente`/`corrompida`/`atrasada`/`outra_maquina`).
- **Desligamento seguro:** SIGINT/SIGTERM pedem a parada; a rodada em curso
  termina antes de o laço sair.
- **Concorrência** (trava), **frequência** (`--intervalo`) e **recursos**
  (tetos de memória/CPU; acima do teto, a rodada é **pulada**). Teto de recurso
  inativo sem `psutil` — dito com honestidade.
- **Descarte de frames antigos** já é propriedade do desenho: `captura.ler_quadro`
  abre, lê **um** quadro e fecha — não há buffer a acumular.
- **Scripts de implantação futura** em `scripts/vision/` (tarefa do Agendador no
  logon, com rollback). **Não executados**; nenhum serviço permanente instalado.
- Documentado em `docs/vision/worker.md`; `agendador.md` aponta para o worker.
  **Sem migração**; nenhuma dependência nova.

### Etapa H — segurança e dependências (commit desta etapa)

- **Pin do OpenCV corrigido** em `requirements.txt`: de
  `opencv-python-headless==5.1.0` (versão **inexistente** e provedor **errado**)
  para `opencv-python==5.1.0.95` — a versão realmente instalada e usada. O
  `rapidocr-onnxruntime` já traz `opencv-python`; declarar a variante `headless`
  instalaria um segundo provedor de `cv2` (os dois escrevem na mesma pasta).
- **Fenda de máscara fechada** em `seguranca.sem_credencial`: a máscara agora
  alcança o **último** `@` do endereço. Antes, senha com `@` (`admin:p@ss@host`)
  deixava resto visível, e usuário sem senha (`rtsp://user@host`) **não** era
  escondido. Agora ambos saem como `***@`; URL sem credencial não é mexida.
- **Revisão registrada** em `docs/vision/seguranca.md`: credencial só como nome de
  variável no banco (valor só no `.env.local`); URL montada e nunca guardada;
  imagem nunca toca disco/banco/log; permissões no domínio (só `SINDICA` e
  `SUPERVISORA`; morador **403**; sem certeza, negar); isolamento (worker fora do
  web + trava); retenção por `vision_limpar`; licenças (alerta AGPL do
  YOLO/Ultralytics). **Sem migração**; nenhuma dependência nova instalada.

### Etapa I — preparação para homologação real (commit desta etapa)

- **Roteiro** em `docs/vision/homologacao.md`: passo a passo para levar o Vision a
  **uma** câmera real, em janela controlada — pré-requisitos, variáveis de
  ambiente, os comandos reais (`vision_diagnostico`, `vision_preparar`,
  `vision_descobrir`, `vision_checar`, `vision_worker`/`vision_saude`,
  `vision_limpar`), evidências a coletar, critério de aceite e reversão.
- **Não executado** (§6): não se acessou câmera nem DVR. Reforça que a
  homologação valida **disponibilidade e integração**, não a análise generativa
  (o HOG não roda neste OpenCV). **Documento apenas — nenhum código alterado,
  nenhum teste se aplica.**

### Etapa J — documentação completa (commit desta etapa)

- **Índice `docs/vision/README.md`**: ponto de entrada que organiza os documentos
  em estado, decisões e operação/implantação, e explica o que significa
  "CONCLUÍDA EM AMBIENTE SIMULADO".
- **`CHANGELOG.md` completado** com as Etapas **A a I** do Ciclo 02 (antes só
  constava a primeira fatia).
- **Documentos existentes conferidos**: `diagnostico.md`, `ia_local.md`,
  `indicadores.md`, `worker.md`, `agendador.md`, `seguranca.md`, `homologacao.md`,
  `STATUS.md`, `BACKLOG.md`, `18_RELATORIO_EXECUCAO.md`. **Documento apenas —
  nenhum código alterado, nenhum teste se aplica.**

### Etapa K — homologação automatizada integral (commit desta etapa)

- **Teste da trava com subprocesso real** (`tests/test_integracao.py`), fechando a
  lacuna §3.1: um **processo real** pega a trava; enquanto ele vive, a rodada
  seguinte **desiste** (`TravaOcupada`); quando ele morre (sai com `os._exit(0)`,
  **sem** liberar), a trava vira órfã e a rodada seguinte **assume sozinha**.
- **Achado de plataforma registrado:** no Windows o `python.exe` do venv é um
  *shim* — o PID do `Popen` **não** é o do interpretador que roda o código. Por
  isso o teste detecta a posse pelo **conteúdo do arquivo da trava** (dono desta
  máquina) e a morte é pedida ao próprio filho. Fica documentado no teste.
- **Suíte integral executada:** `.\test-local.ps1 --noinput --keepdb apps.vision`
  → **151 testes OK** (149 na H + 2 novos). Sem regressão.

## Próxima atividade

1. Executar a homologação real (`homologacao.md`) quando a responsável autorizar.
2. Levar o alerta à portaria/notificação, reutilizando o existente (Fase 10).
3. Preparação para implantação (Fase 13).

## Testes

- Comando: `.\test-local.ps1 --noinput --keepdb apps.vision`
- Resultado: **151 testes OK** em `apps.vision` (após a Etapa K; eram 149 na H).
- Cobertura nova do Ciclo 02: `test_trava.py`; `test_monitoramento.py` (Etapa A);
  `test_configuracao.py` (Etapa B); `test_regras.py` (Etapa C);
  `test_navegacao.py` (Etapa D); `test_indicadores.py` (Etapa E);
  `test_ia_local.py` (Etapa F); `test_worker.py` (Etapa G); máscara de credencial
  em `test_seguranca.py` (Etapa H); **trava com subprocesso real** em
  `test_integracao.py` (Etapa K); casos de congelamento com duração, imagem
  degradada, câmera em manutenção, queda coletiva do gravador e promoção por
  regra em `test_eventos.py`/`test_checagem.py`.

## Commits locais

- `c0b2823` — Fases 06–11.
- `b54a0a7` — Ciclo 02, primeira fatia (trava, imagem degradada, regras).
- `359ebbb` — Ciclo 02, Etapa A (monitoramento robusto).
- `3bf20a0` — Ciclo 02, Etapa B (configuração das câmeras).
- `22483a7` — Ciclo 02, Etapa C (gestão das regras).
- `2aa8a5c` — Ciclo 02, Etapa D (visão geral e histórico).
- `9976fbd` — Ciclo 02, Etapa E (indicadores).
- `01b8b19` — Ciclo 02, Etapa F (IA local: diagnóstico, detector plugável,
  achado do HOG indisponível).
- `e6eb24d` — Ciclo 02, Etapa G (worker e continuidade).
- `598a56a` — Ciclo 02, Etapa H (segurança e dependências: pin do OpenCV e
  máscara de credencial).
- `20b12b8` — Ciclo 02, Etapa I (roteiro de homologação real).
- `7405908` — Ciclo 02, Etapa J (índice e changelog).
- Etapa K: **commit desta etapa** (homologação automatizada; trava com
  subprocesso real).

## Riscos e limitações

- A IA de visão roda **em ambiente simulado** nos testes (HOG sobre quadros
  sintéticos). Não houve leitura de câmera real nem imagem de pessoa. A
  qualidade generativa real **não** foi medida.
- **O HOG não roda na máquina do condomínio:** o OpenCV instalado
  (`opencv-python 5.1.0.95`) não traz `objdetect`. Hoje a análise local está
  **indisponível** ali (declarado, não silencioso). Voltar a operar exige build
  de OpenCV com `objdetect` ou um detector alternativo (ONNX/OpenVINO) — ver
  `ia_local.md`.
- `EventoVision` nunca grava imagem — só rótulo, região em fração do quadro e
  confiança. Não há reconhecimento facial nem identificação individual.
- Obstrução da lente tende a cair em "sem imagem" (uniforme); não há detector
  dedicado de obstrução.
- A UI expõe configuração de câmera (finalidade/ROI/análise), gestão de regras e
  a tela de indicadores (Etapa E). Os indicadores são calculados sob demanda; não
  há série histórica pré-agregada.
- **Desktop/mobile não validados visualmente:** não houve navegador nesta
  execução; a responsividade foi feita por classes Bootstrap, sem conferência na
  tela.
- O agendamento da checagem depende do Agendador do sistema (ver `agendador.md`).
- A revisão de segurança (Etapa H) foi **estática** (código e testes): sem leitura
  de câmera/DVR, sem teste de penetração e sem varredura por ferramenta externa.
  A `seguranca.sem_credencial` cobre RTSP/HTTP reais; não é sanitizador genérico.
- A homologação automatizada (Etapa K) prova a trava com um processo real, mas
  segue **sem câmera real**: a homologação em campo depende do roteiro de
  `homologacao.md` e de autorização da responsável.
- Não houve `migrate` no banco operacional: só `makemigrations`.
- **Sem push remoto** por decisão do ciclo (§1/§2 do protocolo).
