# Eithra Vision — IA local

A análise de imagem do Vision roda **na própria máquina**: nada de nuvem, nada de
imagem saindo do condomínio. A camada é trocável por desenho — todo detector
fala a mesma língua, uma lista de `Deteccao`, então trocar de modelo não mexe no
resto (`eventos.py`, `services.py`, telas).

Este documento registra **onde a IA local está hoje**, com evidência medida — e a
decisão honesta desta etapa: **não trocar o detector ainda**, porque neste
ambiente o detector atual nem chega a rodar.

## A máquina (diagnóstico real)

Medido com `python manage.py vision_diagnostico` na máquina do condomínio
(MSI Modern 15 F1MG, Windows 11):

| Item | Valor |
| --- | --- |
| Sistema | Windows 11 (10.0.26200) |
| Processador | Intel64 Family 6 Model 186 (12 núcleos lógicos) |
| Memória | 15,7 GB |
| GPU | Intel(R) Graphics (integrada, ~2 GB) |
| Python | 3.12.10 |
| OpenCV | **5.1.0** (pacote `opencv-python 5.1.0.95`) |
| NumPy | 2.5.5 |
| onnxruntime | **1.32.0** (instalado) |
| openvino | ausente |
| torch / tensorflow | ausentes |

Hardware modesto, sem GPU dedicada. Qualquer modelo escolhido precisa rodar em
CPU ou na GPU integrada Intel — o que aponta para modelos leves.

## O achado: o HOG não funciona neste OpenCV

O detector atual (`DetectorDePessoasHOG`) usa o descritor HOG que **deveria** vir
dentro do OpenCV. Nesta instalação, ele não vem:

- O `requirements.txt` declara `opencv-python-headless==5.1.0`, mas o pacote
  **instalado** é `opencv-python 5.1.0.95`.
- Verificação direta no `.venv`:
  - `cv2.__version__` → `5.1.0`
  - `hasattr(cv2, "objdetect")` → **False**
  - `hasattr(cv2, "HOGDescriptor")` → **False**
  - `hasattr(cv2, "dnn")` → **True**
  - `hasattr(cv2, "face")` → False

Sem o módulo `objdetect`, não há `HOGDescriptor`. Antes, isso **estourava** no
meio da rodada (`AttributeError`). Agora a resposta é honesta:

- `DetectorDePessoasHOG.disponivel()` devolve **False** quando não há
  `HOGDescriptor`; `detectar()` devolve `[]` em vez de estourar.
- `detector_disponivel()` reflete o **detector configurado**, não só a presença
  do OpenCV — hoje: **indisponível**.
- `vision_benchmark` avisa "O detector não está disponível neste ambiente" e
  encerra sem erro.
- `vision_diagnostico` imprime `Análise local: indisponível`.

**Consequência:** neste ambiente, hoje, a análise local **não roda**. Não é
silencioso nem fingido — é declarado, no diagnóstico e no benchmark.

## O detector é plugável

O registro fica em `deteccao.py`:

```python
DETECTORES = {"hog": DetectorDePessoasHOG}
DETECTOR_PADRAO = "hog"

detector_por_nome(nome)  # lê settings.EITHRA_VISION["detector"]
```

- Trocar de detector é trocar o nome na configuração
  (`EITHRA_VISION = {"detector": "..."}`), sem migração e sem tocar no código.
- Nome desconhecido **não cega** o Vision: cai no padrão.
- Um detector novo só precisa implementar `Detector` (`disponivel()` e
  `detectar(quadro) -> list[Deteccao]`).

## Comandos

```
python manage.py vision_diagnostico
python manage.py vision_benchmark --quadros 5 --lado 320 [--detector hog]
```

- `vision_benchmark` mede latência média e quadros/s sobre **quadros sintéticos**
  (ruído), sem imagem real — só para comparar alternativas com o mesmo material.
  Serve à comparação de latência, não à qualidade.

## Caminhos possíveis (ainda não escolhidos)

1. **Deixar o HOG operante.** Trocar/instalar um OpenCV que traga `objdetect`
   (o contrato do detector já está pronto). Exige mexer em dependências —
   **precisa de autorização**.
2. **ONNX Runtime** (`onnxruntime 1.32.0` já instalado): implementar um
   `Detector` que carrega um modelo `.onnx` e roda local. Também dá para usar
   `cv2.dnn`, que está presente. Modelo leve, sem download em runtime.
3. **OpenVINO** (ausente): otimizado para Intel CPU/GPU integrada. Instalar
   exige autorização.
4. **torch / tensorflow:** ausentes e pesados para este hardware — evitar.

## Licenças (importa porque é produto comercial)

| Componente | Licença | Observação |
| --- | --- | --- |
| OpenCV 4.5+/5.x | Apache-2.0 | permissiva |
| NumPy | BSD-3-Clause | permissiva |
| onnxruntime | MIT | permissiva |
| OpenVINO | Apache-2.0 | permissiva (se instalado) |
| Detector HOG de pessoas | embutido no OpenCV (Apache-2.0/BSD) | permissiva |

- **Cuidado com modelos pré-treinados.** Modelos YOLO da Ultralytics são
  **AGPL-3.0** — uso comercial exige licença paga e o código precisa ser aberto
  sob AGPL. **Evitar por padrão.** Se for usar modelo pré-treinado, escolher um
  com licença permissiva (Apache/MIT) e conferir a licença **do modelo**, não só
  a da ferramenta.

## Decisão desta etapa

**Não trocar o detector.** O registro plugável está pronto, o diagnóstico é
honesto e o benchmark não estoura. A troca por ONNX só se justifica com **número
na mão**: (a) o HOG operante como linha de base, ou (b) um caso de uso real que o
HOG visivelmente não atenda. Sem número, não se troca por impressão.

## Limites

- Não houve leitura de câmera real nem imagem de pessoa; nenhum modelo foi
  baixado nem treinado.
- O benchmark é sobre ruído sintético — mede latência, não qualidade.
- O HOG **não pôde** ser medido neste ambiente (não roda aqui); o número fica
  pendente para quando houver uma build de OpenCV com `objdetect`.
- Nenhuma dependência nova foi instalada nesta etapa.
