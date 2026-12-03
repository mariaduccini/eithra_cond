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
| 05b | 05b_G2_regras_da_convencao.txt | Alçada de aprovação (20%), convocação e quórum, procurações, ocorrências do regimento | 04, 05 |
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
- Antes do 05: rodar fracoes_convencao.py (simulação) e fracoes_convencao_gravar.py; confirmar no original a fração da 1601.
- Antes do 05: cadastrar os projetos de 2027 com classe e valor (ou pedir o script ao Claude).
- No 15: criar conta e domínio na Cloudflare (o passo a passo vem no docs/colocar_no_ar.md).
- No 16: decidir abrir para os moradores.

---

# Vision — prompts (02/12/2026)

Hoje no main: Ciclo 02 completo (cadastro e configuração de câmeras, região de interesse, disponibilidade com congelada/degradada, regras que nascem desligadas, visão geral, histórico, indicadores, IA plugável, worker com trava, segurança, 151 testes). Falta provar em campo, ter o primeiro caso útil com imagem e deixar rodando sozinho.

| # | Arquivo | O que faz | Depende de |
|---|---|---|---|
| V0 | V0_regras_do_vision.txt | Regras que valem para todos os V* | — |
| V1 | V1_homologacao_em_campo.txt | Prova real com o DVR 01, 24 h, reinícios, mapeamento das câmeras | conta do DVR só visualização |
| V2 | V2_portao_aberto.txt | Portão aberto por tempo excessivo (sem IA, por comparação) e retirada do HOG | V1 |
| V3 | V3_telas_e_tratamento.txt | Visão geral por exceção, lista e detalhe no padrão Eithra, "Ver agora" auditado, confirmar → demanda | V1 |
| V4 | V4_implantacao.txt | Worker sobe sozinho, batida de coração, recuperação, checklist, DVR 02 pronto | V1 (junto do N1) |
| V5 | V5_residuos_fora_do_conteiner.txt | Lixo fora do contêiner | V2 validado |

Onde encaixar na fila geral: V1 pode rodar já (não mexe no resto). V2, V3 e V4 entram antes do 15 (N1). V5 depois de tudo.

Decisões tomadas nestes prompts (a Maria pode vetar):
- HOG retirado.
- Primeiro caso com imagem = portão; segundo = resíduos. "Água no piso" fica fora.
- Imagem nunca guardada, exceto o recorte de referência do portão/área limpa.
- "Ver agora": 1 quadro sob demanda, só síndica e supervisão, com auditoria.
- Nada vira demanda sem confirmação humana.

Só a Maria faz: conta do DVR só com visualização; Tailscale para conta do condomínio; comunicado aos moradores e funcionários; ajustes de energia nos dois PCs; liberar o DVR 02.

---

# Pendentes antigos (das filas de 24/11 a 27/11 e do plano de finalização)

Conferi no código o que já foi feito: C1 (concluir e lote), C2 (etiqueta e WhatsApp), C8 (Meu dia), C9 (Vencimentos), C12 (lista de demandas), C13 (avaliação do morador), C4/C5 via U1 e I7 (Inspetor) já existem. Os abaixo ainda faltam.

| # | Arquivo | O que faz |
|---|---|---|
| 17 | 17_C10_aviso_programado.txt | Falta d'água/elevador/obra com data em destaque, selo "É amanhã", some sozinho |
| 18 | 18_C11_passagem_de_turno.txt | Resumo automático do turno + recado falado + "Li" |
| 19 | 19_C15_sugestoes_de_atividades.txt | Modelos preventivos com ativação em um toque |
| 20 | 20_U7_modais_restantes.txt | Modais curtos e "Repete" em linguagem simples nos que faltam |
| 21 | 21_C6_economia_de_ia.txt | Áudio e texto separados, limite de 90 s, cache, filtro do Gmail, contador |
| 22 | 22_R1_resumo_da_manha.txt | E-mail às 7h com o que pede ação hoje |
| 23 | 23_I1_I2_garantia_e_reincidencia.txt | "Em garantia, acione antes de pagar" e "3ª vez em 6 meses" |
| 24 | 24_I3_agrupar_reclamacoes.txt | Várias reclamações iguais viram uma demanda com N pedidos |
| 25 | 25_I6_prestacao_de_contas_do_mes.txt | Relatório do mês pronto (conselho e moradores) |
| 26 | 26_DOC1_vencimento_lido_do_documento.txt | Validade, tipo e número lidos do PDF ao anexar |
| 27 | 27_J1_demanda_e_compra.txt | Comprar material a partir da demanda/manutenção |
| 28 | 28_J2_rotina_x_plano_preventivo.txt | Só diagnóstico antes de unificar (você decide) |
| 29 | 29_AJ_ajustes_pequenos.txt | Balancete grande, teste do prédio, arquivos que não deviam estar no git |
| 30 | 30_I5_pergunte_ao_predio.txt | Perguntar em voz e receber resposta com as fontes (por último) |

Ordem sugerida, depois da fila principal (01–16) e do Vision:
29 → 23 → 27 → 18 → 17 → 19 → 20 → 26 → 24 → 21 → 22 → 25 → 28 → 30.
O 29 pode entrar já, a qualquer momento (é pequeno).

Fora da lista de propósito: WhatsApp automático pela API oficial da Meta (custo e cadastro empresarial; o wa.me resolve por enquanto).
