# Automações do Eithra — as tarefas agendadas

Este documento é o passo a passo de quem instala as **tarefas periódicas** do
Eithra no computador onde o sistema roda. Ele amplia o que já está em
`docs/agendador.md`: cada tarefa listada aqui tem o comando pronto do Agendador
de Tarefas do Windows (`schtasks`), a frequência esperada e onde fica o log.

Nada de segredo mora aqui: as variáveis ficam no `.env.local`, e este arquivo
nunca guarda valor nenhum.

## Como cada tarefa se registra

Todas as tarefas rodam na pasta do projeto (`D:\github\eithra_v3`), usam o
interpretador do ambiente virtual (`.venv\Scripts\python.exe`) e escrevem a
saída em `local_data\<tarefa>.log`. A saída é só para conferência manual: o que
a tela mostra vem do próprio comando, que grava uma linha de execução a cada
rodada.

Cada comando roda uma vez e termina. O registro do que rodou é lido pela tela
**Prédio › Automações** (só a síndica e a administradora veem) e pelo bloco
"Precisa de você" do painel, que avisa quando uma tarefa para ou falha.

Para instalar uma tarefa pelo `schtasks /Create`:

```
schtasks /Create /TN "Eithra - <Nome>" /SC <frequência> /ST <hora> /TR "<comando>"
```

O campo `/TR` é o comando completo, entre aspas, já com a troca de pasta e com a
saída redirecionada para o log.

## 1. Inspetor do prédio — `inspecionar_predio`

Confere por regras o que está vencido, sem documento, sem manutenção preventiva
ou parado em demanda crítica, em todos os condomínios ativos. Com a IA local de
pé, pede o resumo — quem encontra os achados são as regras.

- Frequência esperada: **diário, às 03:00**.
- Log: `local_data\inspecionar_predio.log`.

```
schtasks /Create /TN "Eithra - Inspetor" /SC DAILY /ST 03:00 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py inspecionar_predio >> local_data\inspecionar_predio.log 2>&1\""
```

## 2. Sugestão de balanços — `sugerir_balancos`

Depois do Inspetor, a IA local sugere categoria para o que ficou em aberto e
escreve um rascunho do resumo do mês. É sugestão e só: nada é decidido.

- Frequência esperada: **diário, às 03:30**.
- Log: `local_data\sugerir_balancos.log`.

```
schtasks /Create /TN "Eithra - Balancos" /SC DAILY /ST 03:30 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py sugerir_balancos >> local_data\sugerir_balancos.log 2>&1\""
```

## 3. Atividades programadas — `gerar_programadas`

Deixa prontas as ocorrências que esperam alguém amanhã: as prevenções vencidas e
a próxima ocorrência de cada rotina ativa.

- Frequência esperada: **diário, às 04:00**.
- Log: `local_data\gerar_programadas.log`.

```
schtasks /Create /TN "Eithra - Programadas" /SC DAILY /ST 04:00 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py gerar_programadas >> local_data\gerar_programadas.log 2>&1\""
```

## 4. Rascunhos de demanda — `limpar_rascunhos_de_demanda`

Apaga os rascunhos de evidência parados há mais de um dia, arquivo incluído.

- Frequência esperada: **diário, às 04:15**.
- Log: `local_data\limpar_rascunhos_de_demanda.log`.

```
schtasks /Create /TN "Eithra - Rascunhos de demanda" /SC DAILY /ST 04:15 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py limpar_rascunhos_de_demanda >> local_data\limpar_rascunhos_de_demanda.log 2>&1\""
```

## 5. Rascunhos de compra — `limpar_rascunhos_vazios`

Apaga os rascunhos de compra que nasceram vazios e nunca viraram nada.

- Frequência esperada: **diário, às 04:20**.
- Log: `local_data\limpar_rascunhos_vazios.log`.

```
schtasks /Create /TN "Eithra - Rascunhos de compra" /SC DAILY /ST 04:20 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py limpar_rascunhos_vazios >> local_data\limpar_rascunhos_vazios.log 2>&1\""
```

## 6. Sugestão de fora de uso — `sugerir_fora_de_uso`

Relata as demandas e manutenções abertas que a leitura do relato marcaria como
fora de uso. Só grava com `--gravar`; a tarefa agendada apenas relata.

- Frequência esperada: **diário, às 04:45**.
- Log: `local_data\sugerir_fora_de_uso.log`.

```
schtasks /Create /TN "Eithra - Fora de uso" /SC DAILY /ST 04:45 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py sugerir_fora_de_uso >> local_data\sugerir_fora_de_uso.log 2>&1\""
```

## 7. Limpeza do cache de IA — `limpar_cache_ia`

Apaga as leituras de IA em cache mais velhas que a retenção (30 dias).

- Frequência esperada: **semanal, domingo às 04:30**.
- Log: `local_data\limpar_cache_ia.log`.

```
schtasks /Create /TN "Eithra - Cache de IA" /SC WEEKLY /D SUN /ST 04:30 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py limpar_cache_ia >> local_data\limpar_cache_ia.log 2>&1\""
```

## 8. Verificação de backup — `verificar_backup`

Restaura o backup mais recente num banco descartável, conta as tabelas
principais e registra o resultado.

- Frequência esperada: **diário, às 05:00**.
- Log: `local_data\verificar_backup.log`.

```
schtasks /Create /TN "Eithra - Backup" /SC DAILY /ST 05:00 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py verificar_backup >> local_data\verificar_backup.log 2>&1\""
```

## 9. Resumo da manhã — `enviar_resumo_da_manha`

Envia por e-mail o resumo do dia para a síndica e a supervisão de cada
condomínio. Com `--simular`, imprime na tela e não envia nada.

- Frequência esperada: **diário, às 07:00**.
- Log: `local_data\enviar_resumo_da_manha.log`.

```
schtasks /Create /TN "Eithra - Resumo da manha" /SC DAILY /ST 07:00 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py enviar_resumo_da_manha >> local_data\enviar_resumo_da_manha.log 2>&1\""
```

## 10. Leitura de fotos — `ler_fotos_pendentes`

Relê, com a IA local, as fotos de evidência que ficaram sem leitura. Sem IA
configurada, não faz nada.

- Frequência esperada: **a cada 30 minutos**.
- Log: `local_data\ler_fotos_pendentes.log`.

```
schtasks /Create /TN "Eithra - Leitura de fotos" /SC MINUTE /MO 30 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py ler_fotos_pendentes >> local_data\ler_fotos_pendentes.log 2>&1\""
```

## 11. Visão: câmeras e gravadores — `vision_checar`

Confere a disponibilidade das câmeras e gravadores e avisa a gestão quando
falham. Uma trava impede duas rodadas ao mesmo tempo.

- Frequência esperada: **a cada 10 minutos**.
- Log: `local_data\vision_checar.log`.

```
schtasks /Create /TN "Eithra - Visao" /SC MINUTE /MO 10 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py vision_checar >> local_data\vision_checar.log 2>&1\""
```

## 12. Leitura do Gmail — `sincronizar_gmail` (opcional)

Registra as mensagens do Gmail como itens da carga histórica. **Ainda não está
ligada**: enquanto a integração estiver desligada (`EITHRA_GMAIL_ATIVO=False`),
o comando termina sem fazer nada. Só instale a tarefa depois de ligar a
integração, e sempre com um filtro (`--consulta` ou `--desde`) ou um `--limite`.

- Frequência esperada (quando ligada): **a cada 5 minutos**.
- Log: `local_data\sincronizar_gmail.log`.

```
schtasks /Create /TN "Eithra - Gmail" /SC MINUTE /MO 5 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py sincronizar_gmail --condominio <ID> --limite 100 >> local_data\sincronizar_gmail.log 2>&1\""
```

## O que conferir depois de instalar

1. Cada comando roda sozinho, sem erro, e escreve a linha em `local_data\`.
2. A tela **Prédio › Automações** mostra a última execução de cada tarefa e há
   quanto tempo ela rodou.
3. Quando uma tarefa para (passa mais que uma vez e meia a frequência) ou a
   última execução falha, a linha aparece em **Precisa de você** no painel.
4. As tarefas do Agendador estão ativas. `schtasks /Query /TN "Eithra - <Nome>"`
   confere uma; `schtasks /Delete /TN "Eithra - <Nome>" /F` remove.
