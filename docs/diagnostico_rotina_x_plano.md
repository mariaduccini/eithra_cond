# Diagnóstico: Atividade programada (rotina) × Plano preventivo

**Por que só diagnóstico.** Rotina (`apps/rotinas`) e Plano preventivo (`apps/manutencoes`) fazem coisas parecidas e confundem quem usa — "onde cadastro a limpeza da caixa d'água?". Unificar mexe em modelo, em dados reais e em muitos testes. Antes de tocar em código, este documento mede o que existe.

**Escopo.** Este documento é só leitura e medição. Nada foi implementado, nenhuma migração foi criada, nenhum teste novo.

---

## 1. Campos, lado a lado

### 1.1. A regra que se repete

| | `RotinaRecorrente` (rotinas) | `PlanoPreventivo` (manutenções) |
|---|---|---|
| Vínculo | `condominio` | `condominio` |
| Texto | `titulo`, `descricao` | `titulo`, `descricao` |
| Contexto | `local`, `equipamento`, `fornecedor`, `responsavel` | `local`, `equipamento`, `fornecedor`, `responsavel` |
| Ritmo | `periodicidade_tipo` + `intervalo` + `dia_semana` / `dia_mes` / `mes_ano` | `frequencia_unidade` (dias/meses/anos) + `frequencia_intervalo` |
| Janela | `data_inicio`, `data_fim` | — |
| Próxima data | `proxima_execucao` (calculada e persistida) | `proxima_data_prevista` (autoridade única) |
| Classificação | `tipo` (operacional/inspeção/limpeza/preventiva/administrativa/segurança/outra), `prioridade` | — |
| Checklist | `checklist_modelo` → `ModeloChecklist` | — |
| Conferência | — | `exige_conferencia` (copia para a ocorrência) |
| Ponte | `gera_manutencao` (bool) | — |
| Estado | `ativo`, `criado_por` | `ativo`, `criado_por` |

### 1.2. A ocorrência gerada

| | `ExecucaoRotina` (rotinas) | `Manutencao` (manutenções) |
|---|---|---|
| Origem | `rotina`, `condominio` | `plano_preventivo`, `demanda_origem`, `competencia_preventiva`, `condominio` |
| Data | `data_prevista` | `data_prevista`, `data_inicio`, `data_execucao`, `data_conclusao` |
| Situação | `status` (pendente/em andamento/concluída/ignorada/cancelada) | `status` (aberta/a caminho/concluída/cancelada) + `tipo` (corretiva/preventiva) |
| O que se achou | `resultado` (ok/atenção/problema/não aplicável), `observacao_execucao` | `descricao_problema`, `descricao_servico` |
| Conferência | — | `exige_conferencia`, `status_conferencia`, `CriterioConferenciaOcorrencia` |
| Custos | — | `custo_previsto`, `custo_real` |
| Provas | — | `EvidenciaManutencao` |
| Histórico | a lista de execuções já é o histórico | `HistoricoManutencao` (eventos, antes/depois) |
| Consequência | `demanda_gerada`, `manutencao_gerada` | `demanda_origem` |
| Responsável | `responsavel`, `iniciado_em`, `concluido_em` | `responsavel`, `prioridade`, `criado_por`, `ativo` |

---

## 2. O que só um tem

**Só a Rotina tem:**
- Checklist (`ModeloChecklist` → `ItemModeloChecklist` → cópia em `ItemExecucaoChecklist`).
- Recorrência em linguagem de calendário (`dia_semana`, `dia_mes`, `mes_ano`).
- O "que se encontrou" (`resultado`) e os desfechos "ignorar" e "cancelar" sem virar serviço.
- Abrir demanda a partir da ocorrência.
- A biblioteca de modelos de atividade (`ModeloAtividadeProgramada`) e as decisões por condomínio (`DecisaoModeloAtividade`), com sugestão por equipamento/local cadastrado.

**Só o Plano tem:**
- Frequência em dias/meses/anos com `proxima_data_prevista` como autoridade única.
- Conferência com critérios e aprovação/reprovação (`ModeloConferenciaPreventiva`, `CriterioConferenciaPreventiva`, `CriterioConferenciaOcorrencia`).
- Evidências (foto/vídeo/PDF) com leitura pela IA local.
- Histórico de eventos da ocorrência (`HistoricoManutencao`).
- Custos previsto e real.
- Origem corretiva/preventiva e vínculo com a demanda de origem.
- Geração automática das ocorrências vencidas (comando `gerar_preventivas`).

**A ponte entre os dois, hoje:** `RotinaRecorrente.gera_manutencao` → `ExecucaoRotina.manutencao_gerada` → `rotinas/services.py` (`criar_manutencao_da_execucao`) cria uma `Manutencao` do tipo `preventiva`. Ou seja, a rotina já consegue "virar" manutenção — mas só manualmente, dentro da ocorrência.

---

## 3. Volumes reais (banco local, só contagem, sem dado pessoal)

| Modelo | Registros |
|---|---|
| `RotinaRecorrente` | 8 (8 ativas, 3 com `gera_manutencao`) |
| `ExecucaoRotina` | 39 |
| `ModeloChecklist` / `ItemModeloChecklist` | 8 / 43 |
| `ModeloAtividadeProgramada` | 75 (29 ativos) |
| `DecisaoModeloAtividade` | 4 |
| `PlanoPreventivo` | 29 (29 ativos) |
| `Manutencao` | 2 (1 aberta, 1 preventiva, 0 nascidas de plano) |
| `ModeloConferenciaPreventiva` / `CriterioModeloConferenciaPreventiva` | 9 / 54 |
| `CriterioConferenciaPreventiva` / `CriterioConferenciaOcorrencia` | 0 / 0 |
| `EvidenciaManutencao` / `HistoricoManutencao` | 0 / 10 |

Leitura: a base real hoje é muito mais de planos (29) do que de rotinas (8). Quase nenhuma ocorrência é exercida: 0 critérios de conferência aplicados e 0 evidências.

---

## 4. Telas, comandos e quem usa cada um

### Rotinas — `/rotinas/`, menu "Atividades programadas"
- Telas (`templates/pages/rotinas/`): listagem, detalhe, execuções, execução, checklists (+detalhe), biblioteca preventiva, revisar modelo preventivo.
- Comando: `popular_biblioteca_preventiva` (carrega `MODELOS_INICIAIS` de `catalogo_preventivo.py`).
- Serviço: `rotinas/services.py` (`criar_rotina`, `gerar_proxima_execucao`, `concluir_execucao`, `criar_manutencao_da_execucao`, `abrir_demanda_da_execucao`).
- Biblioteca: `rotinas/biblioteca.py` (`modelos_para_condominio`, `ativar_modelo`) — cria rotina e checklist; **não** usa `PlanoPreventivo`.

### Manutenções — `/manutencoes/`, menu "Manutenções"
- Telas (`templates/pages/manutencoes/`): listagem, detalhe, planos, modelos de conferência.
- Comandos: `gerar_preventivas` (gera as `Manutencao` preventivas dos planos via `gerar_preventivas_pendentes`), `ler_fotos_pendentes`, `popular_modelos_conferencia_piloto`.
- Serviço: `manutencoes/services.py` (`criar_manutencao`, `gerar_preventivas_pendentes`).

### Inspetor — `/inspecao/`
- Usa **`PlanoPreventivo`** em `inspecao/regras.py` (checa se equipamentos que exigem preventiva têm plano: sem plano → achado; plano vencido → achado). Usa também `OCORRENCIAS_PARA_ACHADO` de `manutencoes/garantia_reincidencia.py`.
- **Não** referencia `RotinaRecorrente` nem `ExecucaoRotina`.

---

## 5. Proposta: dois caminhos e o custo de cada

### A) Unificar só a entrada — sem migração
Uma única tela "Atividades programadas" que, ao criar, pergunta "é manutenção de equipamento?". Sim → cria `PlanoPreventivo`; não → cria `RotinaRecorrente`. A lista passa a mostrar as duas origens juntas.
- **Arquivos:** 1 view + 1 template + rota; reaproveita `criar_rotina` e o fluxo de plano já existentes. Ajuste na listagem atual (`rotinas:listagem`).
- **Migração:** nenhuma.
- **Risco:** baixo — não toca dados; as duas regras e as duas ocorrências continuam por baixo.

### B) Unificar o modelo — com migração de dados
Uma regra única com os campos dos dois; unificar `ExecucaoRotina` com `Manutencao`.
- **Escopo:** migrar 8 rotinas, 39 execuções, 29 planos e 2 manutenções; fundir conferência, evidência, custo e histórico (que não têm equivalente em rotina).
- **Arquivos:** os dois apps inteiros, mais os pontos de consumo (Inspetor, biblioteca, agendador, home/resumo, permissões, URLs, templates).
- **Migração:** obrigatória e irreversível na prática.
- **Risco:** alto — perda/ambiguidade de dado, e quebra em cascata sobre a suíte (hoje 566 testes em `apps.balancos` + dezenas em rotinas/manutenções/inspeção).

---

## 6. Recomendação

**Recomendo o caminho A.** A dor citada ("onde cadastro a limpeza da caixa d'água?") é de entrada e descoberta, não de modelo. As duas regras têm semânticas distintas de verdade — checklist e resultado de um lado, conferência, evidência e custo do outro — que uma fusão apagaria. O caminho A resolve a confusão sem migração, sem risco de dado e mexendo em poucos arquivos. O B só se justificaria se, medido depois do A, a duplicação continuasse gerando erro de uso — e ele exigiria migração de dados reais. A ponte já existe no código (rotina gera manutenção preventiva); o caminho A apenas a expõe na porta de entrada.

**Nada foi implementado. A Maria decide antes de qualquer código.**
