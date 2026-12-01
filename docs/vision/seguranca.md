# Eithra Vision — Segurança e dependências

O Vision olha câmera de condomínio, e uma câmera carrega uma credencial. Este
documento registra **o que já protege o sistema**, com o código que prova cada
ponto, e a **correção desta etapa** (o pin do OpenCV). É a memória da decisão de
segurança — não a lista de desejos.

Princípio que atravessa tudo: **a senha da câmera só existe em memória**, dentro
da URL RTSP montada na hora da leitura. Nada que saia do Vision — tela, log,
exceção, banco — pode carregá-la.

## 1. Credencial da câmera

- O banco guarda **só o nome da variável**, nunca o valor:
  `ConfiguracaoGravador.variavel_usuario` e `variavel_senha`
  (`apps/vision/models.py`). O `help_text` diz isso em letras claras: "O valor
  nunca vai ao banco."
- O valor vive no `.env.local` (fora do Git) e é lido em runtime por
  `credenciais()` → `_valor_da_variavel()` (`apps/vision/services.py`), via
  `os.environ.get(nome, "")`.
- Convenção de nome: `EITHRA_DVR01_USUARIO` / `EITHRA_DVR01_SENHA` (um par por
  gravador). É `vision_preparar --usuario-var/--senha-var` que grava os nomes.

## 2. URL RTSP: montada e nunca guardada

- A URL é montada em memória em `captura.url_da_camera()` e vive só na instância
  `FonteRTSP.url` (`apps/vision/fontes.py`). Não é persistida, nem impressa, nem
  devolvida em texto.
- `captura.ler_quadro()` abre, lê **um** quadro e fecha. Não há buffer de vídeo
  acumulando.

## 3. Higiene de segredo (a rede de proteção)

- `apps/vision/seguranca.py` → `sem_credencial()` troca o trecho de credencial por
  `***@`. Todo texto que cruza a fronteira do Vision (tela, log, exceção) passa
  por ela antes de sair.
- `apps/vision/log.py` → `registrar()` aplica `sem_credencial` a **cada campo** da
  linha. Um endereço que entre por engano sai como `***@`.
- **Correção desta etapa:** a máscara passou a alcançar o **último** `@` do
  endereço. Antes, a senha era tomada só até o primeiro `@`; uma senha que
  contivesse `@` (ex.: `p@ss`) deixava um resto visível, e usuário sem senha
  (`rtsp://user@host`) **não** era escondido. Agora os dois casos saem como
  `***@`. A máscara não atravessa a barra do caminho nem "esconde" uma URL sem
  credencial.

## 4. Imagem

- Nenhuma imagem toca o disco, o banco ou o log. `EventoVision` grava **só**
  rótulo, região em fração do quadro e confiança — nunca o quadro.
- Não há reconhecimento facial nem identificação individual por desenho.

## 5. Permissões

- `apps/vision/permissoes.py`: **a regra mora no domínio, nunca no template.** Só
  quem responde pelo condomínio (`SINDICA`) e quem supervisiona (`SUPERVISORA`)
  enxergam o Vision. O morador e a portaria recebem **403** — a visão é
  infraestrutura do condomínio, não conteúdo de morador.
- A resposta vem do **vínculo ativo** (`condominios_com_papel`), como no resto do
  Eithra — não de um campo solto. Sem certeza, a resposta é **negar**
  (`pode_ver_*` devolve `False` para objeto sem `pk`).
- Decidir sobre evento e alterar câmera têm o **mesmo alcance da leitura**: quem
  vê as câmeras decide o que elas viram. Não há privilégio novo.

## 6. Isolamento e concorrência

- A checagem contínua **nunca roda dentro de uma requisição web**: o worker
  (`apps/vision/worker.py`) e o comando avulso publicam o mesmo caminho
  (`services.checar_todos`).
- A **trava por arquivo** (`apps/vision/trava.py`) impede que worker e comando
  rodem ao mesmo tempo; a segunda tentativa recebe `TravaOcupada` e a rodada é
  pulada (`motivo = "trava_ocupada"`).

## 7. Retenção e minimização

- Observações antigas são recolhidas por `vision_limpar` (retenção configurável).
- O que é guardado é o **fato** (estado, mudança, evento), nunca o quadro nem o
  segredo. O evento existe para a decisão da gestão, não para arquivo de imagem.

## 8. Dependências

### Correção desta etapa: o pin do OpenCV

O `requirements.txt` declarava:

```
opencv-python-headless==5.1.0
```

Duas coisas estavam erradas:

1. **A versão não existe.** A série real é `5.1.0.95`, `5.0.0.93`, `4.14.0.94`…
   Não há `5.1.0` puro. O pin nunca resolveria numa instalação limpa.
2. **O provedor está errado.** `rapidocr-onnxruntime` (OCR, já no projeto) **já
   traz** `opencv-python`. Declarar a variante `headless` instalaria um **segundo
   provedor** de `cv2`; os dois escrevem na mesma pasta e um sobrescreve o outro.

Corrigido para a versão **realmente instalada e usada**:

```
opencv-python==5.1.0.95
```

O pacote instalado no ambiente é de fato `opencv-python 5.1.0.95`, o que confirma
o pin (e o achado da Etapa F: essa build **não** traz `objdetect` → sem
`HOGDescriptor`; ver `ia_local.md`).

### Licenças (importa porque é produto comercial)

| Componente | Licença | Observação |
| --- | --- | --- |
| OpenCV | Apache-2.0 | permissiva |
| rapidocr-onnxruntime | Apache-2.0 | permissiva |
| onnxruntime | MIT | permissiva |
| NumPy | BSD-3-Clause | permissiva |
| **YOLO / Ultralytics** | **AGPL-3.0** | evitar por padrão: uso comercial exige licença paga |

- **Nenhuma dependência nova foi instalada nesta etapa.** A correção é de
  declaração: o pin passa a descrever o que já está instalado.

## 9. Limites conhecidos

- A máscara assume que a credencial é a parte entre `//` e o **último** `@`, sem
  atravessar `/`. Serve para RTSP/HTTP reais; não é um sanitizador genérico de
  qualquer texto.
- Esta revisão foi **estática** (código e testes), sem leitura de câmera real
  nem DVR (§6 do protocolo). Não houve teste de penetração nem varredura de
  vulnerabilidades por ferramenta externa.
- Não houve `migrate` no banco operacional nem push remoto.

## 10. Testes

- `apps/vision/tests/test_seguranca.py` cobre a máscara (`test_senha_com_arroba_
  nao_escapa`, `test_usuario_sem_senha_tambem_e_escondido`,
  `test_url_sem_credencial_nao_e_mexida`) e a trava.
- Comando: `.\test-local.ps1 --noinput --keepdb apps.vision`.
