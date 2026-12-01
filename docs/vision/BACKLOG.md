# Eithra Vision — Backlog de execução do Ciclo 02

Estado persistente da execução autônoma. Cada item traz situação, evidência e
critério de aceite. Atualizado a cada etapa; não perder requisitos em
compactações de contexto.

- **Base:** commit `b54a0a7` (primeira fatia do Ciclo 02).
- **Regra de commit:** um commit local por etapa; sem push remoto (§6).
- **Legenda de situação:** FEITO · PARCIAL · PENDENTE · BLOQUEADO.

## Requisitos do protocolo anterior (§) → Etapas

| # | Requisito | Etapa | Situação | Evidência |
| --- | --- | --- | --- | --- |
| 4 | Trava de execução robusta | §4 | FEITO | `trava.py`, `tests/test_trava.py`, commit `b54a0a7` |
| 6 | Imagem congelada/degradada | §6 | FEITO | `analise.py`, `services.py`, `test_monitoramento.py`; suspeita + limites configuráveis |
| 8 | Análise só com finalidade/regra | §8 | FEITO | `eventos.py`, `RegraOperacional`, `b54a0a7` |
| 5 | Monitoramento robusto (DVR) | A | FEITO | `configuracao.py`, manutenção, prazo de rodada, timeout por câmera, retenção |
| 10 | Configuração das câmeras | B | FEITO | `forms.py`, `views.configurar_camera`, `camera.html`, `eithra-roi.js`, `test_configuracao.py` |
| — | Gestão das regras | C | FEITO | `FormularioDeRegra`, `views.regras/salvar_regra/alternar_regra`, `regras.html`, `confianca_min`, `test_regras.py` |
| 11 | Experiência do usuário | D | FEITO | `views.visao_geral/historico`, `visao_geral.html`, `historico.html`, `test_navegacao.py` |
| 12 | Indicadores | E | FEITO | `indicadores.py`, `views.indicadores`, `indicadores.html`, `indicadores.md`, `test_indicadores.py` |
| 7 | IA local / alternativas ao HOG | F | FEITO | `deteccao.py` (registro plugável), `vision_diagnostico`, `vision_benchmark`, `ia_local.md`, `test_ia_local.py` |
| 13 | Worker / continuidade | G | FEITO | `worker.py`, `vision_worker`, `vision_saude`, `scripts/vision/`, `worker.md`, `test_worker.py` |
| 14/15 | Segurança e dependências | H | FEITO | pin do OpenCV corrigido (`opencv-python==5.1.0.95`), máscara do último `@` em `seguranca.py`, `docs/vision/seguranca.md`, `test_seguranca.py` |
| 16 | Homologação real (procedimento) | I | FEITO | `docs/vision/homologacao.md` (roteiro; não executado — §6) |
| 17 | Documentação completa | J | FEITO | `docs/vision/README.md` (índice), `CHANGELOG.md` com A–I |
| 18/19 | Homologação automatizada | K | FEITO | `tests/test_integracao.py` (trava com **subprocesso real**), suíte `apps.vision` = 151 OK |

## Revisão da entrega anterior (§3)

- **3.1 Trava:** teste com **subprocesso real** feito na Etapa K
  (`tests/test_integracao.py`): processo vivo → desiste; processo morto → assume a
  órfã. §3.1 **FEITO**.
- **3.2 Congelado:** dois degraus (suspeita → confirmado) e limites
  configuráveis. → FEITO na Etapa A.
- **3.3 Degradado:** distingue momentâneo/persistente; política configurável e
  desligada por padrão. → FEITO na Etapa A.
- **3.4 Regras:** retenção/minimização das observações via `vision_limpar`. →
  FEITO na Etapa A.

## Etapas (executadas em ordem, respeitando dependências)

- [x] **A** — Monitoramento robusto (correlação por DVR, tempestade de alertas,
      intervalos configuráveis, timeout por câmera, limite por rodada, suspeita
      de congelamento, degradação persistente, causas prováveis).
- [x] **B** — Configuração das câmeras (form `FormularioDeCamera`, tela
      `camera.html`, ROI em porcentagem com prévia em JS sem React; validação no
      backend — análise exige finalidade; configuração inválida não salva).
- [x] **C** — Gestão das regras operacionais: tela `regras.html`, CRUD
      (`FormularioDeRegra`), ativar/desligar (`alternar_regra`), parâmetros
      (janela, repetições, confiança mínima, resultado, finalidades), auditoria
      (`criado_por`/`atualizado_por`). Regra **nasce desligada**; associação às
      câmeras **por finalidade** (sem M2M). Migração `0005` (não destrutiva).
- [x] **D** — Experiência do usuário: visão geral (áreas + resumo) e histórico de
      disponibilidade; organização por áreas, um só item de menu; layout
      responsivo por classes Bootstrap (desktop/mobile não validado visualmente).
- [x] **E** — Indicadores: módulo `indicadores.py` (fórmulas e denominadores à
      vista), tela `indicadores.html`, atalho na visão geral e
      `docs/vision/indicadores.md`. Princípio: o que não foi avaliado nunca entra
      como disponível — é "sem avaliação", e a disponibilidade fica "não
      confirmada" em vez de 100%. Sem migração (usa as tabelas existentes).
- [x] **F** — IA local: diagnóstico real da máquina (`vision_diagnostico`:
      MSI Modern 15 F1MG, OpenCV 5.1.0, onnxruntime 1.32.0, sem OpenVINO) e
      benchmark (`vision_benchmark`). **Achado:** o OpenCV instalado
      (`opencv-python 5.1.0.95`) não traz `objdetect` → **sem `HOGDescriptor`**;
      o HOG não roda aqui, e agora se declara indisponível em vez de estourar.
      Detector plugável (`DETECTORES`/`detector_por_nome`). **Decisão:** não
      trocar o detector sem número/necessidade. Licenças em `ia_local.md`.
      Sem migração; nenhuma dependência nova.
- [x] **G** — Worker e continuidade: laço fora do Django web (`worker.py`),
      batida de coração, saúde (`vision_saude`), desligamento seguro, controle de
      concorrência (trava), de frequência e de recursos; scripts de implantação
      futura em `scripts/vision/` (**não executados**; nenhum serviço
      permanente). `docs/vision/worker.md`. Sem migração.
- [x] **H** — Segurança e dependências: pin do OpenCV corrigido em
      `requirements.txt` (`opencv-python-headless==5.1.0` → `opencv-python==5.1.0.95`;
      versão inexistente e provedor errado — o `rapidocr` já traz `opencv-python`).
      Máscara de credencial endurecida (`sem_credencial` agora alcança o **último**
      `@`: senha com `@` e usuário sem senha deixam de vazar). Revisão registrada em
      `docs/vision/seguranca.md` (credencial só como nome de variável; permissões no
      domínio; isolamento; retenção; licenças). Sem migração; nenhuma dependência
      nova instalada.
- [x] **I** — Preparação para homologação real: roteiro em
      `docs/vision/homologacao.md` (pré-requisitos, variáveis, comandos reais,
      evidências, critério de aceite, reversão). **Não executado** — não se
      acessou câmera nem DVR 02. Documento apenas; nenhum código alterado.
- [x] **J** — Documentação completa: índice `docs/vision/README.md` (estado →
      decisões → operação) e `CHANGELOG.md` completado com as Etapas A–I.
      Documentos existentes conferidos. Documento apenas; nenhum código alterado.
- [x] **K** — Homologação automatizada integral: teste da trava com **subprocesso
      real** (`tests/test_integracao.py`) — processo vivo → `TravaOcupada`;
      processo morto (sai com `os._exit(0)`, sem liberar) → a órfã é assumida.
      Achado de plataforma: no Windows o `python.exe` do venv é um *shim*, então o
      teste não usa o PID do `Popen`. Suíte `apps.vision` = **151 OK**. Sem
      migração.

## Backlog para os próximos ciclos (fora do escopo A–K)

- **Fase 10** — Levar o alerta à portaria/notificação, reutilizando o existente.
- **Fase 13** — Preparação para implantação (worker como serviço, credenciais de
  produção, licenciamento).
- **IA local** — Trocar/instalar OpenCV com `objdetect` **ou** detector ONNX, só
  com número na mão (ver `ia_local.md`).
- **Homologação real** — Executar `homologacao.md` com autorização da responsável.

## Limites (§6)

Sem push remoto; sem alterar banco operacional; sem aplicar migrations ao banco
operacional; sem demandas reais; sem acessar câmeras/DVR; sem expor credenciais;
sem operações destrutivas. Preservar as alterações preexistentes da responsável
(`.env.example`, `.env.local.example`, `acesso-remoto.ps1`, `local_data/`,
`manage-local.ps1`).
