# Eithra Vision — worker e continuidade

Como a checagem do Vision roda de forma contínua e **fora** do Django web, e como
se sabe que ela está viva. O desenho técnico está em [diagnostico.md](diagnostico.md);
a instalação passo a passo, em [agendador.md](agendador.md).

## O princípio: vídeo nunca segura a web

O processamento de imagem não pode rodar dentro de uma requisição do Django: uma
câmera lenta seguraria a resposta ao usuário. Por isso a checagem sempre roda em
**processo separado** — nunca numa view. Há dois jeitos de rodar esse processo, e
os dois usam o mesmo caminho de código (`services.checar_todos`):

| Jeito | Comando | Quando usar |
| --- | --- | --- |
| Rodada avulsa por agendador | `python manage.py vision_checar` | hoje, no piloto: o Agendador dispara de 10 em 10 min |
| Worker em laço | `python manage.py vision_worker` | operação contínua: o processo fica de pé e cuida do próprio ritmo |

Não são para rodar os dois ao mesmo tempo: a **trava de arquivo** de sempre
envolve o laço inteiro, então um `vision_checar` agendado nunca roda junto com o
worker. Escolha um.

## O que o worker acrescenta

### Batida de coração (heartbeat)

Enquanto roda, o worker grava um arquivo pequeno — `eithra-vision-worker.heartbeat.json`,
na pasta temporária do sistema — com:

```json
{
  "versao": 1,
  "pid": 12345,
  "host": "NOTEBOOK",
  "iniciado_em": "2026-12-01T12:00:00+00:00",
  "batida_em": 1764590400.0,
  "rodada": 7,
  "ultimo_erro": ""
}
```

A gravação é **atômica** (escreve num `.tmp` e troca o nome): quem lê nunca
encontra o arquivo pela metade, mesmo que o processo morra no meio da escrita. É
um arquivo de verdade, não memória — sobrevive à queda e é o que **outro**
processo consegue ler.

### Saúde (health check)

```
python manage.py vision_saude
```

Lê só a batida — **não abre câmera, não toca no banco** — e imprime um JSON. Sai
com código `0` quando o worker está vivo e `!= 0` quando não, para um monitor
reagir sem interpretar texto. Estados possíveis:

| Estado | Significado |
| --- | --- |
| `ok` | batida recente deste host — worker vivo |
| `ausente` | nenhum arquivo — worker não está rodando |
| `corrompida` | arquivo ilegível |
| `atrasada` | batida mais velha que o limite (`batida_valida_segundos`, padrão 30 min) |
| `outra_maquina` | batida de outro host (não dá para julgar o PID) |

### Desligamento seguro

`Ctrl+C` (SIGINT) e SIGTERM viram um **pedido de parada**: a rodada em curso
**termina** e só então o laço sai, gravando a batida final. Nunca se mata a
rodada no meio de uma conexão ao gravador. O código de saída do comando é normal
quando o desligamento é limpo.

### Concorrência, frequência e recursos

- **Concorrência:** a trava de arquivo (`trava.py`) envolve o laço inteiro. A
  trava é robusta contra órfãs (o processo pode morrer sem apagar o arquivo).
- **Frequência:** intervalo entre rodadas configurável (`--intervalo`, em
  segundos; padrão = `intervalo_base_min` × 60 = 600 s).
- **Recursos:** teto de duração por rodada (o já existente
  `limite_rodada_segundos`), mais teto de **memória** (`memoria_max_mb`) e de
  **CPU** (`cpu_max_pct`). Acima do teto, a rodada é **pulada** — não travada — e
  o laço espera e tenta de novo. Zero significa "sem teto".
- **Limitação honesta:** os tetos de memória/CPU só valem quando há um medidor
  (`psutil`). Sem ele, o teto **não se aplica** e isso fica registrado; medir sem
  dependência nova não é possível. Hoje o ambiente do condomínio **não tem
  `psutil`** — então esses dois tetos estão inativos (documentado, não escondido).

### Descarte de frames antigos

Já é uma propriedade do desenho, não algo a acrescentar: `captura.ler_quadro`
**abre a URL, lê um único quadro e fecha**. Não existe buffer acumulando quadros
antigos para descartar — cada leitura pega o quadro do momento e o descarta em
seguida. Nada de imagem é gravada em disco.

### Logs estruturados

Pelo `log.registrar`, que já passa tudo por `sem_credencial`: eventos
`worker_inicio`, `worker_rodada`, `worker_rodada_pulada`, `worker_rodada_erro`,
`worker_trava_ocupada` e `worker_fim`, sempre com campos nomeados e sem segredo.

## Execução independente de sessão interativa

O worker não depende de uma janela aberta: quem o mantém de pé é o Agendador de
Tarefas do Windows, que o sobe no logon e o reabre se ele cair. Os scripts ficam
em `scripts/vision/` e são para **implantação futura** — não foram executados
neste ciclo, e **nenhum serviço permanente foi instalado**:

- `instalar_tarefa_worker.ps1` — registra a tarefa `Eithra - Vision Worker`
  (sobe no logon, reabre em caso de falha, sem limite de tempo de execução).
- `remover_tarefa_worker.ps1` — rollback: apaga a tarefa e para o worker.

Decisão registrada: a tarefa roda **no logon** (AtLogOn), não "sem usuário
conectado". Ligar "sem usuário conectado" exigiria guardar a senha da conta na
tarefa, o que não combina com a regra do projeto de não espalhar credenciais.

## Uso

```
# uma rodada, mas com batida (equivale ao vision_checar)
python manage.py vision_worker --uma-vez

# laço contínuo, ritmo próprio (padrão: a cada 600 s)
python manage.py vision_worker

# laço limitado (útil para ensaio e para os testes)
python manage.py vision_worker --intervalo 60 --rodadas 5
python manage.py vision_worker --max-minutos 30

# a saúde, a qualquer momento
python manage.py vision_saude
```

## Configuração (sem migração)

Lidas de `settings.EITHRA_VISION` em runtime (ver `configuracao.py`):

| Chave | Padrão | Efeito |
| --- | --- | --- |
| `intervalo_base_min` | 10 | ritmo base da checagem (e do worker) |
| `limite_rodada_segundos` | 600 | teto de duração de uma rodada |
| `batida_valida_segundos` | 1800 | acima disso, a saúde acusa `atrasada` |
| `memoria_max_mb` | 0 | teto de memória do worker (0 = sem teto) |
| `cpu_max_pct` | 0 | teto de CPU por rodada (0 = sem teto) |

## Limites

- Nenhum serviço permanente foi instalado; nenhum processamento contínuo de
  câmera real foi iniciado. O worker foi rodado apenas com rodada injetada nos
  testes — nunca contra o DVR.
- Os tetos de memória/CPU estão **inativos** sem `psutil` (ausente no ambiente
  atual).
- A batida mora na pasta temporária: limpeza automática do sistema operacional
  pode apagá-la; nesse caso a saúde acusa `ausente` e o worker regrava na rodada
  seguinte.
