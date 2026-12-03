# Colocar o Eithra no ar

Este documento é o passo a passo de quem deixa o Eithra funcionando no
computador do condomínio. O Eithra sobe sozinho quando o computador liga, fica
acessível de fora de casa, roda as tarefas do dia sem ninguém lembrar e guarda
um backup conferido. Nada disso exige abrir porta no roteador: quem leva o
Eithra até a internet é o túnel da Cloudflare.

O acesso de fora tem dois modos:

- **Quick Tunnel (padrão, grátis, sem domínio).** A Cloudflare entrega de graça
  um endereço `https://algo-aleatorio.trycloudflare.com`. Funciona sem conta e
  sem domínio, mas o endereço **muda a cada reinício** do túnel. O endereço em
  vigor fica sempre em `logs\tunel_atual.txt`.
- **Túnel nomeado (opcional, com domínio).** Dá um endereço **fixo**, como
  `https://eithra.seudominio.com.br`, mas exige uma conta na Cloudflare e um
  domínio. É a seção 1-B.

Nenhum segredo mora neste documento. As senhas ficam no `.env.local`, que não vai
para o Git; aqui só se explica o que fazer.

## Antes de começar

- O computador onde o Eithra roda precisa ficar ligado. O acesso de fora funciona
  enquanto ele estiver de pé.
- Para o modo padrão (Quick Tunnel), não é preciso nada além da máquina.
- Só para o endereço fixo (seção 1-B) são necessários uma conta na Cloudflare e
  um domínio.

## 1-A. Instalar o `cloudflared` (uma vez só)

Nos dois modos, o programa que abre o túnel precisa estar instalado no
computador do Eithra:

```
winget install --id Cloudflare.cloudflared
```

Depois disso, o modo padrão (Quick Tunnel) já funciona: basta rodar o
`registrar_tarefas.ps1` (seção 3). O endereço grátis aparece em
`logs\tunel_atual.txt` e muda a cada reinício.

## 1-B. (Opcional) Endereço fixo com um domínio

Faça esta parte só se quiser um endereço que não muda. Ela troca o Quick Tunnel
por um **túnel nomeado**.

1. **Criar a conta.** Acesse <https://dash.cloudflare.com> e crie a conta. Se
   ainda não tiver um domínio, registre um ou traga um que já exista e adicione-o
   à Cloudflare (a Cloudflare mostra como fazer).
2. **Entrar na conta pelo programa.** No PowerShell:

   ```
   cloudflared tunnel login
   ```

   Uma página abre no navegador; escolha o domínio. A credencial é gravada em
   `%USERPROFILE%\.cloudflared` — ela **não** vai para o repositório do projeto.

3. **Criar o túnel nomeado.** Dê a ele o nome `eithra`:

   ```
   cloudflared tunnel create eithra
   ```

4. **Apontar o endereço.** Escolha o subdomínio que será o endereço fixo do
   Eithra e ligue-o ao túnel:

   ```
   cloudflared tunnel route dns eithra eithra.seudominio.com.br
   ```

5. **Dizer ao túnel para onde levar.** Crie (ou edite) o arquivo
   `%USERPROFILE%\.cloudflared\config.yml` com o trecho abaixo, trocando o nome
   do túnel e o subdomínio pelos seus:

   ```yaml
   tunnel: eithra
   credentials-file: C:\Users\SEU_USUARIO\.cloudflared\SEU_ID_DE_TUNEL.json
   ingress:
     - hostname: eithra.seudominio.com.br
       service: http://127.0.0.1:8000
     - service: http_status:404
   ```

   O `credentials-file` é o arquivo que o passo 3 criou (o nome dele tem o
   identificador do túnel).

## 2. Dizer o nome do túnel ao projeto (só no modo com domínio)

No modo padrão (Quick Tunnel), pule esta seção. No modo com domínio, acrescente
no arquivo `.env.local` (que não vai para o Git) uma linha com o nome do túnel
criado no passo 3:

```
EITHRA_TUNEL_NOME=eithra
```

Com essa linha, o `scripts\iniciar_tunel.ps1` abre o túnel nomeado e o endereço
passa a ser o domínio fixo. Sem ela, ele abre o Quick Tunnel grátis.

## 3. Registrar as tarefas do dia

Com o PowerShell aberto na pasta do projeto:

```powershell
cd 'D:\github\eithra_v3'
.\scripts\registrar_tarefas.ps1
```

Isso registra, de uma vez, tudo o que o Eithra precisa fazer sozinho:

| Tarefa | Quando | O que faz |
| --- | --- | --- |
| Eithra - Servidor | ao fazer logon | sobe o servidor (waitress) em 127.0.0.1:8000 |
| Eithra - Túnel | ao fazer logon | abre o túnel da Cloudflare (Quick Tunnel ou nomeado) |
| Eithra - Backup | 02:00, todo dia | backup do banco e dos arquivos, criptografado |
| Eithra - Inspetor | 03:00, todo dia | confere o que está vencido e sem documento |
| Eithra - Verificar backup | 04:00, domingo | restaura o último backup num banco descartável e confere |
| Eithra - Preventivas | 05:00, todo dia | gera as preventivas e as rotinas do dia |
| Eithra - Fotos pendentes | a cada 30 minutos | relê com a IA local as fotos que ficaram sem leitura |

O script é idempotente: pode rodar quantas vezes quiser, ele apenas regrava as
mesmas tarefas — nunca duplica.

As tarefas rodam **só com a sessão aberta**, por decisão do projeto: rodar sem a
pessoa conectada exigiria guardar a senha da conta dentro da tarefa, e nenhuma
credencial é espalhada. Se o computador reiniciar e a sessão for aberta, tudo
volta ao ar; se ficar na tela de login, o Eithra fica fora do ar até alguém
entrar.

## 4. Como ver se está no ar

- **No próprio computador.** Abra <http://127.0.0.1:8000/>. A página de entrada
  do Eithra deve aparecer.
- **Pelo endereço de fora.** No modo padrão, o endereço atual está em
  `logs\tunel_atual.txt` (ele muda a cada reinício do túnel). No modo com
  domínio, é o subdomínio fixo escolhido no passo 1-B. Abra esse endereço no
  celular, fora de casa.
- **Pela saúde do sistema.** Acrescente `/saude/` ao endereço (por exemplo
  `https://algo-aleatorio.trycloudflare.com/saude/`). Ele responde um texto
  curto, sempre assim, sem mostrar nenhum dado do condomínio:

  ```json
  {"ok": true, "banco": true, "versao": "df6704e"}
  ```

  Se aparecer `"ok": false`, o servidor está no ar mas o banco não respondeu —
  confira o PostgreSQL e os `logs\`.

- **Pelas tarefas.** Abra o "Agendador de Tarefas" do Windows e veja a coluna
  "Última execução" de cada tarefa `Eithra - ...`.

## 5. Backup e como restaurar

O backup roda sozinho às 02:00 e é guardado criptografado em `D:\backups_eithra`
(ou no destino de `EITHRA_BACKUP_DESTINO`). Ficam guardados os **14 backups
diários** mais recentes e o último de cada uma das **8 últimas semanas**.

Todo domingo, às 04:00, o Eithra abre o último backup num banco descartável só
para conferir que ele restaura e traz os dados. Se passar **mais de 8 dias** sem
essa conferência, o **Inspetor** cria um aviso: "Backup não verificado há mais de
8 dias". É o sinal de que algo na rotina precisa de atenção.

Para restaurar um backup à mão (num banco separado, nunca no banco em uso):

```powershell
cd 'D:\github\eithra_v3'
.\scripts\restaurar_backup.ps1 D:\backups_eithra\eithra_dev_AAAA-MM-DD_HH-MM-SS.zip
```

A restauração usa um banco chamado `eithra_restaurado` — o banco do dia a dia
(`eithra_dev`) nunca é tocado.

Para conferir o último backup sem restaurar nada à mão:

```powershell
.\.venv\Scripts\python.exe manage.py verificar_backup
```

## 6. Se o computador ficar sem energia ou reiniciar

- Quando o computador ligar e a sessão do usuário for aberta, as tarefas
  "Eithra - Servidor" e "Eithra - Túnel" sobem o servidor e o túnel sozinhos
  (gatilho "ao fazer logon").
- As tarefas do dia usam "iniciar quando disponível": se o horário marcado
  passou enquanto a máquina estava desligada, a tarefa roda assim que der.
- Se uma tarefa do servidor ou do túnel falhar, o Windows tenta de novo a cada 5
  minutos, no máximo 3 vezes.
- Se o servidor cair repetidamente, o script `iniciar_eithra.ps1` para após 5
  reinícios em uma hora e grava o motivo em `logs\servidor_<data>.log`. Veja esse
  arquivo antes de tentar de novo.

## 7. Segurança — o que fica de fora

- O servidor escuta **apenas** em `127.0.0.1:8000`. Ninguém na rede local o
  alcança direto; quem chega de fora passa pelo túnel.
- O ambiente do túnel roda com `config.settings.remoto`: a depuração
  (`DEBUG`) é **sempre falsa**, os cookies só viajam por HTTPS e nenhuma página
  mostra dado técnico ou credencial.
- O senha do banco, a senha do backup e a credencial do túnel vivem **só** no
  `.env.local` e em `%USERPROFILE%\.cloudflared` — nunca no repositório.
- Enquanto o domínio definitivo não estiver confirmado, o HSTS é curto (1 dia).

## 8. Conferência final

1. `.\scripts\registrar_tarefas.ps1` roda sem erro e lista as tarefas.
2. `http://127.0.0.1:8000/saude/` responde `"ok": true`.
3. O endereço de fora (em `logs\tunel_atual.txt`, ou o domínio fixo) abre no
   celular, fora de casa.
4. A pasta `D:\backups_eithra` tem um `.zip` recente.
5. O "Agendador de Tarefas" mostra a última execução de cada tarefa como
   bem-sucedida.
