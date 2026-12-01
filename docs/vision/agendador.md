# Eithra Vision — agendador da checagem das câmeras

Este documento é o passo a passo de quem instala o Eithra Vision em um
computador. Ele cobre só o que é operação: a tarefa que roda a checagem e as
variáveis que guardam a credencial do gravador. O desenho técnico está em
[diagnostico.md](diagnostico.md).

## 1. O que roda

O comando `vision_checar` confere, a cada rodada, se cada gravador responde e se
cada câmera está entregando imagem. Uma rodada é curta de propósito: a porta do
gravador é conferida em 3 segundos; sem resposta, nem se tenta abrir RTSP. Com
resposta, cada câmera ativa é lida uma de cada vez.

- Nada é gravado em disco, banco ou log: o quadro é reduzido a um resumo
  numérico em memória e descartado.
- A senha nunca vai ao banco: o cadastro guarda só o **nome** da variável.
- Três rodadas ruins seguidas viram **uma** demanda para a gestão, pelo caminho
  de sempre (o módulo de demandas), assinada pelo ator automático.

```
.\.venv\Scripts\python.exe manage.py vision_checar
```

## 2. Variáveis no `.env.local`

A credencial do gravador mora **só** no `.env.local` (nunca no banco, nunca no
Git). Acrescente as duas linhas abaixo **sem valor** e preencha localmente:

```
EITHRA_DVR01_USUARIO=
EITHRA_DVR01_SENHA=
```

O nome `DVR01` é o do gravador. Se o condomínio tiver mais de um, crie um par de
variáveis por gravador (por exemplo `EITHRA_DVR02_USUARIO` / `EITHRA_DVR02_SENHA`)
e informe esses nomes ao registrar cada gravador (`vision_preparar`).

Para o vision conseguir avisar a gestão, o ator automático também precisa estar
configurado no `.env.local` (a mesma variável usada pelo resto do Eithra):

```
EITHRA_AUTOMATION_USER_EMAIL=
```

## 3. A tarefa no Agendador de Tarefas do Windows

- Nome da tarefa: **`Eithra - Vision`**.
- Frequência: a cada **10 minutos**, repetindo indefinidamente.
- Comando: `powershell.exe -NoProfile -ExecutionPolicy Bypass -Command
  "cd 'D:\github\eithra_v3'; .\.venv\Scripts\python.exe manage.py vision_checar"`.

A opção **"Executar mesmo sem o usuário estar conectado"** fica **desligada**.
Nesta fase o piloto roda com o usuário logado; ligar essa opção exigiria guardar
a senha da conta na tarefa, o que não combina com a regra do projeto de não
espalhar credenciais. Se a máquina precisar rodar a checagem com a sessão
fechada, reavalie essa decisão com a instalação (veja o precedente do backup em
[seguranca_e_backup.md](../seguranca_e_backup.md), seção 3).

Para registrar a tarefa pelo PowerShell:

```powershell
$acao = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument '-NoProfile -ExecutionPolicy Bypass -Command "cd ''D:\github\eithra_v3''; .\.venv\Scripts\python.exe manage.py vision_checar"'
$gatilho = New-ScheduledTaskTrigger -Once -At (Get-Date) `
    -RepetitionInterval (New-TimeSpan -Minutes 10)
$config = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries

Register-ScheduledTask -TaskName 'Eithra - Vision' -Action $acao -Trigger $gatilho `
    -Settings $config
```

## 4. Trava e limpeza

A checagem usa uma trava por arquivo
(`%TEMP%\eithra-vision-checagem.lock`) para impedir duas rodadas ao mesmo tempo:
a anterior pode ainda estar falando com um gravador lento. Se o processo morrer
no meio da rodada, a trava fica presa e a próxima rodada é recusada.

Nesse caso, apague o arquivo e rode a checagem de novo:

```powershell
Remove-Item "$env:TEMP\eithra-vision-checagem.lock"
```

## 5. O que conferir depois de instalar

1. `manage.py vision_preparar` criou os tipos do condomínio e o cadastro do
   gravador.
2. `manage.py vision_descobrir --gravador DVR01` listou canais com imagem.
3. A tela **Câmeras** mostra as câmeras e permite dizer o local de cada uma.
4. `manage.py vision_checar` roda sem erro e mostra quantos gravadores checou.
5. A tarefa do Agendador está ativa e a última execução deu certo.
