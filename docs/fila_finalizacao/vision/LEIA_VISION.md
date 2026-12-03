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
