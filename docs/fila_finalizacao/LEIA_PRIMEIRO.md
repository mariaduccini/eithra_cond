# Fila de prompts para finalizar o EithraCond (02/12/2026)

Colar no Trae UM de cada vez, nesta ordem. Esperar commit + push + relatório antes do próximo.
Mandar cada relatório ao Claude. Junto do primeiro, cole 00_regras_comuns.txt.

| # | Arquivo | O que faz | Depende de |
|---|---|---|---|
| 01 | 01_A4b_saldo_final.txt | Saldo final de junho (regressão do A4) | — (em andamento) |
| 02 | 02_ajuste_teste_concluir.txt | Teste do Concluir volta para 1 + commit do ux9 | ux9 aplicado |
| 03 | 03_F1_pagamentos.txt | Liga linhas do balanço a manutenção, demanda, projeto e ata | 01 |
| 04 | 04_G1_importar_ata.txt | Importar atas (lote, antigas, página, busca) com IA local | — |
| 05 | 05_A5_assembleia.txt (+ anexar o .png) | Tela da Assembleia nova, pedidos sem dado pessoal, detalhes ao clicar | 03, 04 |
| 06 | 06_2t_transparencia_saldo_conferido.txt | Saldo conferido, diferença com a administradora, 12 meses | 01, 03 |
| 07 | 07_D1_aviso_morador.txt | Avisar morador ao atualizar demanda | — |
| 08 | 08_propostas_parte1.txt | Ler, conferir e comparar propostas (sem IA) | — |
| 09 | 09_propostas_parte2.txt | Escopo e perguntas com IA local (opcional) | 08 |
| 10 | 10_2q3_portaria_link_sem_janela.txt | Caso raro do aviso da portaria | — |
| 11 | 11_2p_portaria_empresa_e_local.txt | Empresa ≠ pessoa; local da ocorrência | — |
| 12 | 12_6b_manutencao_pelo_relato.txt | Registrar manutenção falando | — |
| 13 | 13_6d_foto_de_referencia_do_equipamento.txt | Foto de referência do equipamento | — |
| 14 | 14_6c_anexo_guiado.txt | Foto lida pela IA local | 13 |
| 15 | 15_N1_colocar_no_ar.txt | Servidor + túnel fixo + tarefas + backup verificado | — |
| 16 | 16_M1_acesso_do_morador.txt | Publicar balanço e área do morador | só quando a síndica decidir |

Pontos que só a Maria faz:
- Antes do 05: cadastrar os projetos de 2027 com classe e valor (ou pedir o script ao Claude).
- No 15: criar conta e domínio na Cloudflare (o passo a passo vem no docs/colocar_no_ar.md).
- No 16: decidir abrir para os moradores.
