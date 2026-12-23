# Diagnóstico — caixa de entrada do e-mail (E1, etapa 0)

Leitura feita só no código do repositório. Conta-alvo: `sindico.rve@gmail.com` (leitura).
Nenhuma linha foi alterada para produzir este documento.

## 1. O que já existe de Gmail

### 1.1 Provider (camada de rede, sem interpretar)

`apps/core/gmail.py` — só fala com a API e normaliza. Não grava nada: sem model,
sem migration, sem scheduler, sem comando.

- Escopo: **somente leitura** — `ESCOPO_LEITURA = "https://www.googleapis.com/auth/gmail.readonly"`
  ([gmail.py](file:///d:/github/..//d:/github/eithra_v3/apps/core/gmail.py#L72)).
  Não marca, não arquiva, não exclui, não responde, não envia.
- Autenticação: **fluxo *refresh token* servidor a servidor**, montado a partir do ambiente
  ([credenciais_do_ambiente](file:///d:/github/eithra_v3/apps/core/gmail.py#L227),
  [refresh token](file:///d:/github/eithra_v3/apps/core/gmail.py#L236)).
  **Não há OAuth de navegador nem token em arquivo.** O docstring do módulo diz
  explicitamente que o refresh token é obtido fora do Eithra, por consentimento
  ([gmail.py linhas 40-42](file:///d:/github/eithra_v3/apps/core/gmail.py#L40)).
- Contrato de dados: `MensagemGmail` já traz `anexos` (`AnexoGmail` com `attachment_id`,
  `nome`, `mime_type`, `tamanho`) e `authentication_results`; há
  `baixar_anexo(message_id, attachment_id) -> bytes`
  ([baixar_anexo](file:///d:/github/eithra_v3/apps/core/gmail.py#L357)).
  **Nenhum chamador baixa anexo hoje.**
- Filtro de massa já embutido: `lista_de_cancelamento` (List-Unsubscribe) e `precedencia`.

### 1.2 Settings

Em [base.py](file:///d:/github/eithra_v3/config/settings/base.py#L558): `EITHRA_GMAIL_ATIVO`
(default `False`), `EITHRA_GMAIL_CLIENT_ID`, `EITHRA_GMAIL_CLIENT_SECRET`,
`EITHRA_GMAIL_REFRESH_TOKEN`, `EITHRA_GMAIL_CONTA`, `EITHRA_GMAIL_TIMEOUT`.

### 1.3 Comandos

- `sincronizar_gmail` ([sincronizar_gmail.py](file:///d:/github/eithra_v3/apps/core/management/commands/sincronizar_gmail.py)):
  `--condominio`, `--consulta`, `--desde`, `--limite`, `--dry-run`. Chama
  [ingerir_do_gmail](file:///d:/github/eithra_v3/apps/core/management/commands/sincronizar_gmail.py#L264),
  que registra cada mensagem como `ItemImportacaoHistorica`
  ([registrar_item](file:///d:/github/eithra_v3/apps/core/management/commands/sincronizar_gmail.py#L321)).
  Já desvia o pedido de entrada do morador (PT2) chamando
  [processar_mensagem](file:///d:/github/eithra_v3/apps/core/management/commands/sincronizar_gmail.py#L317).
  **Não baixa anexo e não interpreta.** Desligado por `EITHRA_GMAIL_ATIVO=False`.
- `importar_demandas_historicas` ([importar_demandas_historicas.py](file:///d:/github/eithra_v3/apps/core/management/commands/importar_demandas_historicas.py)):
  lê a caixa e cria demandas via `demandas_historicas.importar()`. Conta fixa
  `CONTA_DEMANDAS = "fernandaduccini.rve@gmail.com"`
  ([linha 53](file:///d:/github/eithra_v3/apps/core/management/commands/importar_demandas_historicas.py#L53)).
  Exige `--responsavel` para gravar; `--dry-run` simula. Manual.

### 1.4 Modelos

`ItemImportacaoHistorica`, `LoteImportacaoHistorica`, `VinculoImportacaoHistorica`
em [core/models.py](file:///d:/github/eithra_v3/apps/core/models.py#L367) (item/nascimento
em [registrar_item, linha 174](file:///d:/github/eithra_v3/apps/core/models.py#L174)).
Ciclo de estados em `ItemImportacaoHistoricaQuerySet.TRANSICOES_PERMITIDAS`
([linha 142](file:///d:/github/eithra_v3/apps/core/models.py#L142)):
`PENDENTE → PROCESSANDO → {PROCESSADO, AGUARDANDO_CONFIRMACAO, ERRO}`.

### 1.5 Já existe um fluxo de "e-mail vira sugestão + confirmação humana"

Além de gravar o item, o repositório **já tem** a leitura semântica e a fila de decisão:

- `apps/core/email_interpretacao.py` — leitura por regras + IA local
  ([Ollama](file:///d:/github/eithra_v3/apps/core/llm.py#L85)), com
  [`processar_item_gmail`](file:///d:/github/eithra_v3/apps/core/email_interpretacao.py#L1514)
  que leva o item a `AGUARDANDO_CONFIRMACAO`.
- `apps/core/email_acoes.py` — [`pendencias_para`](file:///d:/github/eithra_v3/apps/core/email_acoes.py#L136)
  e [`confirmar_acao_email`](file:///d:/github/eithra_v3/apps/core/email_acoes.py#L204),
  que executam: criar demanda ([linha 361](file:///d:/github/eithra_v3/apps/core/email_acoes.py#L361)),
  relacionar demanda/manutenção, criar autorização da portaria.
- Tela de confirmação: `core/urls.py` → `decisoes/<uuid:pk>/` e `.../confirmar/`
  ([linhas 25-26](file:///d:/github/eithra_v3/apps/core/urls.py#L25)); view
  [`confirmacao`](file:///d:/github/eithra_v3/apps/core/views.py#L1618).
- A home mostra as pendências: [`pendencias_para` na home](file:///d:/github/eithra_v3/apps/core/views.py#L250).
- Testes: `apps/core/tests/test_email_acoes.py`, `test_autorizacao_email.py`,
  `test_leitura_email.py`, `test_gmail_desligado.py`.

## 2. Como as demandas "Veio por e-mail" nasceram e se ainda rodam

Duas origens, ambas com `OrigemDemanda.EMAIL`
([constants](file:///d:/github/eithra_v3/apps/demandas/constants.py#L76)):

1. **Confirmação humana** — `email_acoes._criar_nova_demanda`
   ([linha 361](file:///d:/github/eithra_v3/apps/core/email_acoes.py#L361)), a partir de um
   item em `AGUARDANDO_CONFIRMACAO`.
2. **Carga histórica** — `demandas_historicas.importar()`, via `importar_demandas_historicas`.

Rótulo "Veio por e-mail" é só visual na listagem/detalhe de demanda.

**Situação de execução hoje:**

- `EITHRA_GMAIL_ATIVO=False` → todo o caminho do Gmail está desligado (comando é no-op,
  telas somem).
- **Nada leva itens a `AGUARDANDO_CONFIRMACAO` automaticamente.** `processar_item_gmail`
  não é chamado por comando, scheduler, signal nem view — só pelos testes
  (busca em todo o código fora de `tests/` não encontra chamador). Não há `post_save`/signal.
- Consequência: a fila de decisão (`/decisoes/`) e o bloco de pendências da home
  **existem, mas ficam dormentes** enquanto não houver interpretação chamada e o Gmail ligado.
- Não existe tela, rota, template nem item de menu "caixa de entrada" / "Chegou por e-mail".

## 3. Leitores existentes para reaproveitar

- **Nota das compras / OCR local** — `apps/estoque/leitura_compra.py`:
  [`sugerir_dados(conteudo, mime_type)`](file:///d:/github/eithra_v3/apps/estoque/leitura_compra.py#L1577),
  [`processar_texto(texto, chave)`](file:///d:/github/eithra_v3/apps/estoque/leitura_compra.py#L1230),
  [`ocr_disponivel()`](file:///d:/github/eithra_v3/apps/estoque/leitura_compra.py#L1294) e
  [`_motor_ocr()`](file:///d:/github/eithra_v3/apps/estoque/leitura_compra.py#L1304)
  (motor **RapidOCR** + `pypdfium2`, sem tesseract). Lê PDF nativo, imagem e PDF escaneado.
  Criar compra com arquivo: `apps/estoque/services.py` →
  [`criar_compra_com_documento`](file:///d:/github/eithra_v3/apps/estoque/services.py#L505)
  (origem `NOTA`), [`adicionar_documento_compra`](file:///d:/github/eithra_v3/apps/estoque/services.py#L558),
  [`criar_compra`](file:///d:/github/eithra_v3/apps/estoque/services.py#L423).
  Campo `Compra.origem` existe
  ([models, linha 720](file:///d:/github/eithra_v3/apps/estoque/models.py#L720)) com
  `OrigemCompra.TELA / NOTA / BALANCETE`
  ([constants, linha 62](file:///d:/github/eithra_v3/apps/estoque/constants.py#L62)).
  **Não há leitura de XML de NF-e** — o leitor é de PDF/imagem.
- **Leitor de documentos do acervo** — `apps/governanca/acervo.py`:
  [`texto_do_acervo`](file:///d:/github/eithra_v3/apps/governanca/acervo.py#L390),
  [`texto_do_pdf`](file:///d:/github/eithra_v3/apps/governanca/acervo.py#L333) (camada textual
  via pypdf, senão OCR local), [`disciplina_do_texto`](file:///d:/github/eithra_v3/apps/governanca/acervo.py#L86),
  [`do_acervo`](file:///d:/github/eithra_v3/apps/governanca/acervo.py#L54).
  Não há um "classificador DOC1" de tipo de documento separado; a disciplina é a pista existente.
- **Leitor de propostas** — `apps/governanca/propostas.py`:
  [`ler_proposta`](file:///d:/github/eithra_v3/apps/governanca/propostas.py#L363),
  [`verificar`](file:///d:/github/eithra_v3/apps/governanca/propostas.py#L698),
  [`escopo_com_ia`](file:///d:/github/eithra_v3/apps/governanca/propostas.py#L1187) (IA local),
  [`comparar`](file:///d:/github/eithra_v3/apps/governanca/propostas.py#L1267).
  Modelo `PropostaFornecedor`. Leitor de atas separado: `apps/governanca/importacao.py`.
- **Ollama local** — `apps/core/llm.py`:
  [`disponivel()`](file:///d:/github/eithra_v3/apps/core/llm.py#L58),
  [`pedir_json(...)`](file:///d:/github/eithra_v3/apps/core/llm.py#L85),
  [`pedir_json_para(...)`](file:///d:/github/eithra_v3/apps/core/llm.py#L137).

## 4. Funções de anexar arquivo que já existem

| Onde | Função | Modelo |
| --- | --- | --- |
| Demanda | [`anexar_evidencia`](file:///d:/github/eithra_v3/apps/demandas/evidencias.py#L462), [`anexar_evidencias`](file:///d:/github/eithra_v3/apps/demandas/evidencias.py#L521) | `EvidenciaDemanda` ([models 964](file:///d:/github/eithra_v3/apps/demandas/models.py#L964)) |
| Manutenção | [`adicionar_evidencia`](file:///d:/github/eithra_v3/apps/manutencoes/evidencias.py#L484) | `EvidenciaManutencao` ([models 1187](file:///d:/github/eithra_v3/apps/manutencoes/models.py#L1187)) |
| Execução de atividade | — (anexa na **demanda gerada**) | [rotinas/views.py:876](file:///d:/github/eithra_v3/apps/rotinas/views.py#L876) usa `anexar_evidencias` |
| Documento do acervo | [`anexar_arquivo`](file:///d:/github/eithra_v3/apps/governanca/arquivos.py#L137) | `ArquivoDocumento` ([models 1712](file:///d:/github/eithra_v3/apps/governanca/models.py#L1712)) |

Todos usam **storage privado** com `storage_key`, `mime_type`, `tamanho_bytes`, `sha256`
(não `FileField`).

## 5. Encaixe do pedido E1 e colisões

**Compatível e reaproveitável:**

- O **provider** (`gmail.py`) já expõe anexos e `baixar_anexo`, com escopo só de leitura — é o
  que o E1 quer. Nada a reescrever no leitor.
- O **comando** `sincronizar_gmail` já tem `--dry-run`, `--desde`, `--limite` e já desvia o
  pedido de entrada do morador — o E1 quer acrescentar anexos e trocar o destino, não criar
  leitor/comando/token novos.
- Os **leitores** (nota, OCR, acervo, propostas, Ollama) existem e são os que o E1 manda chamar.
- As **funções de anexar** (demanda, manutenção, documento) existem.

**Divergências que exigem decisão:**

1. **Autenticação.** O código atual usa **refresh token no ambiente**, obtido fora do Eithra,
   sem OAuth de navegador e sem token em arquivo. O E1 pede um **OAuth interativo** com comando
   `conectar_gmail` e token em `local_data/gmail_token.json`, recusando conta diferente de
   `sindico.rve@gmail.com`. São dois modelos de credencial diferentes; o E1 prevê o comando
   "se ainda não houver", então é um acréscimo — mas o fluxo atual não é reaproveitado nesse ponto.
2. **Segundo destino paralelo.** O E1 cria `EmailRecebido`/`AnexoRecebido` e diz que a fila
   "Chegou por e-mail" **substitui o `ItemImportacaoHistorica`** para mensagens novas. Mas já
   existe um fluxo completo **em cima do `ItemImportacaoHistorica`** (`email_interpretacao` +
   `email_acoes` + `/decisoes/` + pendências na home) que faz exatamente "e-mail vira sugestão,
   a gestão confirma". O E1 não menciona esse fluxo. Do jeito especificado, ficariam **duas
   caixas de entrada concorrentes** (a nova `EmailRecebido` e a antiga `ItemImportacaoHistorica`),
   e a antiga ficaria sem mensagens novas.
3. **Token fora do .gitignore.** O [.gitignore](file:///d:/github/eithra_v3/.gitignore#L40) só
   ignora `/local_data/carga_historica/` — **`local_data/gmail_token.json` não está ignorado**.
   Gravar o token ali sem ajustar o `.gitignore` arrisca commitar segredo. `media/` e `.env*`
   já estão cobertos.

## 6. Conclusão (gate do E1)

O **leitor** e o **comando** são compatíveis e devem ser reaproveitados — como o E1 exige.
O que **não** bate com o enunciado é o item 5.2: o repositório **não** tem só "um leitor que
grava `ItemImportacaoHistorica`"; já existe um fluxo de e-mail → sugestão → confirmação
(`email_interpretacao`/`email_acoes`/`/decisoes/`) sobre esse mesmo modelo. Criar `EmailRecebido`
como destino novo, sem tratar esse fluxo, produz duas filas concorrentes.

Por isso **paro aqui**, conforme a etapa 0 ("se o código de Gmail existente for incompatível,
PARE e mande o diagnóstico"), para uma decisão antes de implementar:

- **A)** Implementar o E1 como especificado (nova fila `EmailRecebido`/`AnexoRecebido`), deixando
  `email_interpretacao`/`email_acoes`/`/decisoes/` como estão (ficam sem mensagens novas).
- **B)** Implementar o E1 **integrando** com o fluxo existente (a nova fila reaproveita
  `email_interpretacao`; a confirmação reaproveita `email_acoes`), sem criar destino paralelo.
- **C)** Antes de codar, aposentar/religar explicitamente o fluxo antigo (por exemplo,
  desativar a interpretação semântica de texto e manter só a fila de anexos do E1).
