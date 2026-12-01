# Eithra Vision — Diagnóstico (04a)

Etapa **só de leitura**. Nada foi implementado, nada foi alterado, nenhuma
conexão foi aberta com o DVR e nenhum processo (8000/cloudflared) foi tocado.
Cada afirmação está marcada como **VERIFICADO** (com arquivo ou comando) ou
**HIPÓTESE**.

Contexto já validado fora do sistema: este notebook chega ao DVR 01 (Intelbras
MHDX 1216, `192.168.0.5`, só TCP 554) pelo Tailscale, e o RTSP do canal 1
(`/cam/realmonitor?channel=1&subtype=1`) abriu no VLC. As credenciais do DVR não
aparecem em nenhum ponto deste documento.

---

## A) Máquina

| Item | Medida | Fonte |
| --- | --- | --- |
| Processador | Intel(R) Core(TM) 7 150U — 10 núcleos / 12 threads | VERIFICADO (`Get-CimInstance Win32_Processor`) |
| RAM total | 15,73 GB | VERIFICADO (`Win32_OperatingSystem`) |
| RAM livre (no momento) | 2,04 GB | VERIFICADO (`Win32_OperatingSystem`) |
| Sistema | Windows 11 Home, 10.0.26200, 64 bits | VERIFICADO |
| GPU | Intel(R) Graphics (iGPU), driver 32.0.101.5542; **sem NVIDIA dedicada** | VERIFICADO (`Win32_VideoController`) |
| VRAM reportada | ~2 GB (`AdapterRAM` = 2.147.479.552) — teto do WMI, memória compartilhada | VERIFICADO (valor é impreciso por natureza) |
| Python | 3.12.10, venv em `.venv\Scripts\python.exe`, AMD64 | VERIFICADO (`python -c`) |
| ffmpeg | **ausente** no PATH | VERIFICADO (`Get-Command ffmpeg`) |
| OpenCV | **presente**: `cv2 5.1.0` — e **não** consta do `requirements.txt` | VERIFICADO |
| numpy / onnxruntime | 2.5.5 / 1.32.0 (este vem de `rapidocr-onnxruntime`) | VERIFICADO (`requirements.txt`) |
| OpenVINO | **ausente** | VERIFICADO (`importlib.find_spec`) |
| Disco C: | 776,85 GB livres (de 932,5 GB) | VERIFICADO (`Get-PSDrive`) |
| Disco D: (projeto) | 185,17 GB livres (de 446,51 GB) | VERIFICADO |

Notas: a **RAM livre de 2 GB** foi lida com o servidor e o cloudflared no ar — é
o piso, não a média. Sem GPU NVIDIA dedicada, a inferência de visão fica na CPU;
a iGPU Intel só acelera com OpenVINO, que não está instalado. O OpenCV existir
fora do `requirements.txt` significa que uma reconstrução do ambiente o perde.

---

## B) Repositório — o que o Vision vai reaproveitar

| Componente | Arquivo | Como se usa | Serve como está? |
| --- | --- | --- | --- |
| **Equipamento** | [models.py:495](file:///d:/github/eithra_v3/apps/cadastros/models.py#L495) | FK `condominio` (PROTECT) + `local` (LocalOperacional, opcional) + `tipo_equipamento`; nome único por local | **Sim** — representa DVR e câmera sem cadastro novo (decisão 1) |
| **TipoEquipamento** | [models.py:160](file:///d:/github/eithra_v3/apps/cadastros/models.py#L160) | Nome **livre por condomínio**, único (`Lower(nome)+condominio`) | Com ressalva: **não há catálogo fixo** de "Gravador (DVR)"/"Câmera" (ver lacuna 1) |
| **LocalOperacional** | [models.py:353](file:///d:/github/eithra_v3/apps/cadastros/models.py#L353) | Lugar por condomínio (Portaria, Garagem…) | Sim |
| **Demanda + `criar_demanda`** | [services.py:136](file:///d:/github/eithra_v3/apps/demandas/services.py#L136) | Aceita `equipamento`, `local`, `origem`, `tipo_problema`, `classificacao_sugerida`; nasce o 1º evento do histórico | **Sim** — é o caminho da decisão 2 |
| **`OrigemDemanda.SISTEMA`** | [constants.py:78](file:///d:/github/eithra_v3/apps/demandas/constants.py#L78) | Valor já existe para procedência automática (`"sistema"`, "Sistema") | Sim |
| **Ocorrência da portaria** | — | **Não existe** modelo de ocorrência. [apps/portaria](file:///d:/github/eithra_v3/apps/portaria/models.py) tem `AutorizacaoPortaria`, `AcessoPortaria`, `HistoricoAcessoPortaria` | O fluxo de "ocorrência" é a **Demanda** — não o app portaria |
| **Permissões por papel** | [permissoes.py](file:///d:/github/eithra_v3/apps/demandas/permissoes.py) + [Papel](file:///d:/github/eithra_v3/apps/condominios/constants.py#L5) | Sempre pelo vínculo ativo; 6 papéis (administradora, síndica, supervisão, operacional, portaria, morador) | Sim |
| **Isolamento por condomínio** | [acesso.py](file:///d:/github/eithra_v3/apps/condominios/acesso.py) | `condominios_do_usuario`, `condominios_com_papel`, `tem_acesso_ativo`; todo modelo tem `condominio` (PROTECT) | Sim |
| **Segredos / env** | [base.py](file:///d:/github/eithra_v3/config/settings/base.py) + [storage.py](file:///d:/github/eithra_v3/apps/core/storage.py) | `django-environ` lê `.env.local` (`EITHRA_ENV_FILE`); credencial vive **só no ambiente**, usada só no backend; persiste-se a **referência do objeto**, nunca segredo/URL | Sim, e é o modelo para a credencial do DVR |
| **Ator automático** | [automacao.py](file:///d:/github/eithra_v3/apps/core/automacao.py) + `EITHRA_AUTOMATION_USER_EMAIL` | Quem assina a ação que o sistema faz sozinho; sem ator, a ação não acontece | Sim — assina a demanda criada pelo Vision |
| **Worker / comando em laço** | — | **Não existe** celery, scheduler nem thread de laço. O precedente é [gerar_preventivas.py](file:///d:/github/eithra_v3/apps/manutencoes/management/commands/gerar_preventivas.py), comando de `manage.py` pensado para agendador (rodado à mão no piloto) | Não — a decisão 3 não tem precedente (ver lacuna 4) |

---

## C) Lacunas para as decisões 1 e 2 funcionarem

1. **Catálogo de TipoEquipamento.** "Gravador (DVR)" e "Câmera" **não são
   constantes** do código; `TipoEquipamento` é criado por condomínio com nome
   livre. Ou a instalação cadastra esses tipos, ou o Vision os procura por nome
   (frágil). **HIPÓTESE** de solução: tipo cadastrado na instalação, referenciado
   por `TipoEquipamento`, sem inventar coluna nova em `Equipamento`.
2. **Referência da credencial do DVR.** Não existe tabela de credenciais. O
   padrão do projeto é segredo **só no ambiente** ([storage.py](file:///d:/github/eithra_v3/apps/core/storage.py)).
   **HIPÓTESE** de solução: a config do canal guarda apenas o **nome** da
   variável de ambiente (ex.: `EITHRA_VISION_DVR_..._SENHA`), e o backend lê de
   lá — nunca a senha no banco.
3. **Agendamento no Windows.** Não há agendador no código. O precedente é comando
   de `manage.py` disparado pelo **Agendador de Tarefas do Windows**. A checagem
   de disponibilidade **não pode** rodar dentro de requisição (decisão 3).
4. **Processo separado.** Sem worker nem trava existente, é preciso um comando em
   laço (com trava para não duplicar trabalho) ou tarefa agendada — um único
   ponto de execução, fora do Django web.
5. **Tabelas do Vision.** As tabelas de configuração (canal, stream, endereço,
   referência da credencial, análises permitidas) e as de evento **não existem**;
   são para criar em outra etapa. Fora do escopo deste diagnóstico.
6. **Origem "sistema" sem uso.** Hoje nenhuma demanda nasce com
   `OrigemDemanda.SISTEMA` (só manual/morador). **HIPÓTESE**: usar `SISTEMA` no
   Vision — convém checar se alguma tela filtra por origem antes.

---

## D) Riscos verificados e perguntas da síndica

**Riscos (verificados, não hipotéticos):**

- **RAM apertada no mesmo notebook que serve o Eithra.** 2,04 GB livres com o
  servidor no ar; captura + inferência local competem com a operação.
- **Sem GPU dedicada e sem OpenVINO.** A visão roda na CPU do `Core 7 150U`.
- **OpenCV fora do `requirements.txt`.** Um `pip install -r` limpo não traz
  `cv2`; o ambiente atual só funciona por acaso de instalação.
- **ffmpeg ausente.** A captura RTSP hoje dependeria do FFMPEG embutido no wheel
  do OpenCV — **HIPÓTESE** a confirmar quando abrir o stream.
- **Credencial do DVR em risco de log.** O projeto já fixa a regra de nunca
  registrar segredo ([storage.py](file:///d:/github/eithra_v3/apps/core/storage.py));
  um comando em laço que imprima URL/credencial quebraria isso.
- **Só TCP 554 no DVR** (do relato, não verificado no código): sem HTTP/ONVIF não
  há descoberta automática de canais — canal e stream precisam estar na config.

**Perguntas que só a síndica responde:**

1. Quais câmeras/canais importam primeiro, e o que significa "sem imagem" para
   ela (tela preta? imagem congelada? hora errada?).
2. Quando a câmera falhar, para **quem** nasce a demanda e com que **prioridade**.
3. Quem pode ver os eventos/vídeo — todos os papéis que já veem Demanda, ou só a
   gestão?
4. Retenção de imagens/eventos (LGPD): guardar por quanto tempo, e o que exibir.
5. Horários e frequência da checagem (24 h ou horário comercial?).

**Verificações negativas registradas:** nenhum arquivo alterado; nenhuma conexão
com o DVR; nenhum servidor iniciado nem processo parado; nenhum dado lido ou
gravado no banco.
