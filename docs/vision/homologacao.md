# Eithra Vision — roteiro de homologação real

Procedimento para levar o Vision de "ambiente simulado" a **uma** câmera real, em
janela controlada. Este documento é o **roteiro** — não foi executado nesta
etapa (§6 do protocolo: não acessar câmera nem DVR). Quem homologa segue os
passos com autorização da responsável.

## 0. Regras desta homologação

- **Um gravador só.** Use um DVR de bancada/piloto. **Não** use o DVR 02.
- **Sem custo:** nenhuma chamada paga, nenhum serviço de nuvem. Só RTSP local.
- **Janela combinada:** rodar fora do horário de operação da portaria.
- **Credencial fora do Git:** a senha do piloto existe só no `.env.local` da
  máquina de homologação. Ao final, o par de variáveis do piloto é removido.
- **Nada destrutivo:** não alterar dados oficiais; não aplicar migração ao banco
  operacional; não apagar eventos reais.

## 1. Pré-requisitos (a responsável providencia)

1. Um DVR/câmera alcançável na rede, com **usuário e senha** conhecidos.
2. O UUID do condomínio de teste (`Condominio.pk`).
3. A máquina de homologação com o `.venv` do projeto e o ambiente local ativo
   (`.env.local`).
4. O ator automático configurado, para o Vision poder abrir demanda:
   `EITHRA_AUTOMATION_USER_EMAIL` no `.env.local`.

## 2. Variáveis de ambiente

Acrescente ao `.env.local` **sem valor** e preencha localmente (nunca no Git):

```
EITHRA_DVRPILOTO_USUARIO=
EITHRA_DVRPILOTO_SENHA=
```

## 3. Roteiro (comandos reais, um passo por vez)

### Passo 1 — Diagnóstico da máquina

```
.\.venv\Scripts\python.exe manage.py vision_diagnostico
```

**Esperado:** a ficha já conhecida (Windows 11, Python 3.12.10, OpenCV 5.1.0,
onnxruntime 1.32.0) e a linha **`Análise local: indisponível`** — neste OpenCV o
HOG não roda (ver `ia_local.md`). Isso **não** impede a homologação de
disponibilidade, que é o que esta fase entrega.

### Passo 2 — Preparar tipos e cadastrar o gravador

```
.\.venv\Scripts\python.exe manage.py vision_preparar --condominio <UUID> ^
    --gravador DVRPILOTO --host <IP> ^
    --usuario-var EITHRA_DVRPILOTO_USUARIO --senha-var EITHRA_DVRPILOTO_SENHA ^
    --canais <N>
```

**Esperado:** "Tipos já existiam" (ou "Tipo criado") e
`Gravador pronto: DVRPILOTO em <IP>:554`. **Nenhuma senha aparece na saída.**

### Passo 3 — Descobrir os canais

```
.\.venv\Scripts\python.exe manage.py vision_descobrir --gravador DVRPILOTO --ate <N>
```

**Esperado:** os canais com imagem viram Equipamento "Câmera" (`DVRPILOTO · canal
N`), sem local — a síndica liga cada um na tela depois. Rodar de novo **não
duplica**.

### Passo 4 — Primeira checagem avulsa

```
.\.venv\Scripts\python.exe manage.py vision_checar
```

**Esperado:** `1 gravador(es) checado(s).` e, na tela **Câmeras**, cada canal com
o estado certo (`ok` para quem entrega imagem). Confira o **Histórico** logo
abaixo.

### Passo 5 — Saúde do worker (opcional, se usar o worker)

```
.\.venv\Scripts\python.exe manage.py vision_worker --rodadas 1 --uma-vez
.\.venv\Scripts\python.exe manage.py vision_saude
```

**Esperado:** a rodada avulsa termina; `vision_saude` devolve
`{"estado": "ok", "vivo": true, ...}`. Com o worker parado, `vivo: false`.

### Passo 6 — Tela e indicadores

Com o usuário **SÍNDICO** do condomínio de teste: abrir **Visão geral** → as
áreas do módulo; **Câmeras** (dizer o local de cada uma); **Indicadores**. Com um
usuário **morador**: confirmar **403** ao tentar abrir o Vision.

**Esperado:** o síndico vê tudo; o morador é barrado. A câmera só entra na
análise se tiver **finalidade** cadastrada (ver `eventos.py`).

### Passo 7 — Retenção (opcional)

```
.\.venv\Scripts\python.exe manage.py vision_limpar
```

**Esperado:** apaga só observações antigas que nunca viraram alerta/sugestão;
nunca alertas, sugestões ou eventos decididos.

## 4. Evidências a coletar

- Saída de `vision_diagnostico` (com a linha "Análise local").
- Saída de `vision_preparar` (sem senha) e de `vision_descobrir` (canais achados).
- Saída de `vision_checar` e o **Histórico** com a transição de estado.
- Captura da tela **Câmeras** com o local definido; **403** do morador.
- `vision_saude` com o worker vivo.

## 5. Critério de aceite

A homologação é **APROVADA** quando, com **uma** câmera real:

1. `vision_descobrir` cadastra o canal sem duplicar em reexecuções.
2. `vision_checar` reflete o estado real (imagem chegando = `ok`).
3. Ao desconectar a câmera e reconectar, o estado acompanha e o **Histórico**
   registra as transições.
4. Só o síndico/supervisora enxerga; morador recebe **403**.
5. **Nenhuma senha** aparece em tela, log ou saída de comando.

Qualquer item que falhe torna a homologação **PARCIAL**, com o desvio descrito.

## 6. Reversão (se algo der errado)

1. Desativar o gravador de piloto: `ConfiguracaoGravador.ativo = False` (não
   apaga o cadastro).
2. Parar a tarefa/worker do piloto, se estiver rodando.
3. Remover as variáveis `EITHRA_DVRPILOTO_*` do `.env.local`.
4. Se a tela mostrar dado do piloto, o dado é de teste — **não** é produção.
5. Nenhuma migração foi aplicada; nada precisa ser revertido no banco.

## 7. O que este roteiro NÃO faz

- Não valida a **qualidade generativa** da análise: o HOG não roda neste OpenCV
  (`ia_local.md`). Aqui se homologa **disponibilidade e integração**, não
  detecção.
- Não testa a câmera por nuvem, Tailscale, SIM Next, BIOS nem reinício da
  portaria (§6 do protocolo).
- Não é executado automaticamente: é passo a passo humano, com autorização.
