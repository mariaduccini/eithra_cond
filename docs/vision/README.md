# Eithra Vision — documentação

Ponto de entrada dos documentos do Eithra Vision. A ordem abaixo é a de quem
chega: primeiro **onde estamos**, depois **por quê**, por fim **como operar**.

## Estado e acompanhamento

| Documento | Para quê |
| --- | --- |
| [STATUS.md](STATUS.md) | Memória operacional: onde estamos, o que falta e o que foi provado. **Comece por aqui.** |
| [BACKLOG.md](BACKLOG.md) | Backlog de execução do Ciclo 02: cada requisito → etapa, situação e evidência. |
| [CHANGELOG.md](CHANGELOG.md) | O que mudou de comportamento, por entrega. |
| [18_RELATORIO_EXECUCAO.md](18_RELATORIO_EXECUCAO.md) | Relatório do ciclo autônomo (V1 → Fases 06–11 e primeira fatia do Ciclo 02). |

## Desenho e decisões

| Documento | Para quê |
| --- | --- |
| [diagnostico.md](diagnostico.md) | Diagnóstico da máquina e do repositório (só leitura, tudo marcado VERIFICADO/HIPÓTESE) — a base arquitetural. |
| [ia_local.md](ia_local.md) | IA local: máquina real, achado do HOG indisponível, detector plugável, alternativas e **licenças**. |
| [indicadores.md](indicadores.md) | Fórmula e denominador de cada indicador; princípio "sem avaliação não é bem". |
| [seguranca.md](seguranca.md) | Credencial só em memória, máscara de segredo, permissões, isolamento, retenção e dependências. |

## Operação e implantação

| Documento | Para quê |
| --- | --- |
| [agendador.md](agendador.md) | Instalação da checagem no Agendador do Windows, variáveis do `.env.local` e conferência pós-instalação. |
| [worker.md](worker.md) | Worker em laço, batida de coração, saúde e desligamento limpo. |
| [homologacao.md](homologacao.md) | Roteiro da homologação real (passo a passo; **não executado** — §6 do protocolo). |

## Como ler "CONCLUÍDA EM AMBIENTE SIMULADO"

Vários documentos dizem que algo está "concluída em ambiente simulado". Isso
significa: a lógica está pronta e **testada**, mas a qualidade sobre vídeo **real**
não foi medida — não houve câmera real. Não confunda código testado com
comportamento validado em campo. Neste OpenCV, o detector HOG **não roda** (ver
`ia_local.md`).

## Limites que valem para toda a documentação

- Sem push remoto, sem migração no banco operacional, sem câmera/DVR real nesta
  fase (decisão do Ciclo 02).
- Testes por módulo, sempre com `.\test-local.ps1 --noinput --keepdb apps.vision`.
