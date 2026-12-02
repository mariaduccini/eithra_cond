# Agendador de tarefas do Eithra

Este documento é o passo a passo de quem instala as tarefas periódicas do Eithra
no computador onde o sistema roda. Ele cobre só o que é operação — o que cada
tarefa roda, como registrá-la e o que conferir depois. Nada de segredo mora
aqui: as variáveis ficam no `.env.local`, e este arquivo nunca guarda valor
nenhum.

## 1. Inspetor do prédio — conferência da madrugada

O Inspetor confere, por **regras**, o que está vencido, sem documento, sem
manutenção preventiva ou parado em demanda crítica, e grava a lista de achados
de cada condomínio ativo. Depois, quando a IA local (Ollama) está de pé, pede o
resumo em linguagem simples e as perguntas para a síndica. A IA não decide nada:
quem encontra os achados são as regras.

O comando roda todos os condomínios ativos de uma vez:

```
.\.venv\Scripts\python.exe manage.py inspecionar_predio
```

Com `--sem-ia`, a rodada é só de regras — grava os achados e não chama o Ollama.
Serve para o horário em que a máquina está sem o modelo ligado, ou para conferir
sem esperar pelo resumo:

```
.\.venv\Scripts\python.exe manage.py inspecionar_predio --sem-ia
```

### A tarefa no Agendador de Tarefas do Windows

- Nome da tarefa: **`Eithra - Inspetor`**.
- Frequência: **todo dia, às 03:00**.
- Comando: `powershell.exe -NoProfile -ExecutionPolicy Bypass -Command
  "cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py inspecionar_predio"`.

A opção **"Executar mesmo sem o usuário estar conectado"** fica **desligada**:
ligá-la exigiria guardar a senha da conta na tarefa, o que contraria a regra do
projeto de não espalhar credenciais. O Ollama precisa estar de pé para o resumo;
sem ele, a rodada ainda grava os achados — o resumo apenas não aparece.

Para registrar a tarefa pelo PowerShell:

```powershell
$acao = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument '-NoProfile -ExecutionPolicy Bypass -Command "cd ''D:\github\eithra_v3''; .\.venv\Scripts\python.exe manage.py inspecionar_predio"'
$gatilho = New-ScheduledTaskTrigger -Daily -At 03:00
$config = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries

Register-ScheduledTask -TaskName 'Eithra - Inspetor' -Action $acao -Trigger $gatilho `
    -Settings $config
```

### A IA local

A configuração do Ollama é própria do Inspetor e reaproveitável pelas próximas
rotinas (o balancete da noite, a leitura de foto). Ela mora no `.env.local`:

```
EITHRA_INSPETOR_BASE_URL=http://localhost:11434/v1
EITHRA_INSPETOR_MODEL=gemma3:4b
EITHRA_INSPETOR_API_KEY=ollama
EITHRA_INSPETOR_TIMEOUT=600
```

Sem o serviço de pé, o Inspetor continua funcionando: as regras acham o que há
de errado e a tela apenas mostra que o resumo fica pronto na próxima rodada.

## 2. Balanços — sugestão da madrugada, depois do Inspetor

Depois do Inspetor, a IA local ajuda nos balanços do mês: sugere uma categoria
para o que as regras não alcançaram — as linhas que continuam em "A classificar"
ou "Outros" — e escreve um rascunho do resumo do mês a partir dos totais **já
calculados**. É sugestão e só: nada é decidido, nenhum valor nem total é tocado,
e a categoria sugerida vale apenas com o toque da gestão.

O comando usa a mesma configuração do Inspetor (`EITHRA_INSPETOR_*`) e roda
todos os condomínios de uma vez; com `--condominio`, alcança só um:

```
.\.venv\Scripts\python.exe manage.py sugerir_balancos
.\.venv\Scripts\python.exe manage.py sugerir_balancos --condominio 1
```

Nenhuma linha de Pessoal com nome de pessoa, nem unidade ou apartamento, é
enviada ao modelo. Sem o Ollama de pé, o comando sai sem erro — apenas não deixa
sugestão nem resumo. O resumo é recusado inteiro se trouxer um número que não
esteja nos totais.

### A tarefa no Agendador de Tarefas do Windows

- Nome da tarefa: **`Eithra - Balanços`**.
- Frequência: **todo dia, às 03:30** (depois do Inspetor).
- Comando: `powershell.exe -NoProfile -ExecutionPolicy Bypass -Command
  "cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py sugerir_balancos"`.

Para registrar a tarefa pelo PowerShell:

```powershell
$acao = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument '-NoProfile -ExecutionPolicy Bypass -Command "cd ''D:\github\eithra_v3''; .\.venv\Scripts\python.exe manage.py sugerir_balancos"'
$gatilho = New-ScheduledTaskTrigger -Daily -At 03:30
$config = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries

Register-ScheduledTask -TaskName 'Eithra - Balanços' -Action $acao -Trigger $gatilho `
    -Settings $config
```

## 3. O que conferir depois de instalar

1. `manage.py inspecionar_predio --sem-ia` roda sem erro e diz quantos
   condomínios conferiu.
2. A tela **Inspetor do prédio** (grupo **Gestão**) mostra os achados por ficha
   e por gravidade.
3. Com o Ollama de pé, `manage.py inspecionar_predio` grava o resumo da IA.
4. Com o Ollama de pé, `manage.py sugerir_balancos` deixa sugestões e o rascunho
   do resumo na tela **Despesas a classificar** do balanço.
5. A tarefa do Agendador está ativa e a última execução deu certo.
