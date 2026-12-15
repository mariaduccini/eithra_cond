"""74 — etapas no texto da pauta: "- [x]" feita, "- [ ]" a fazer, " | " separa a legenda."""
from django.test import SimpleTestCase

from apps.governanca.assembleia_tela import partes_da_proposta


class EtapasDaPropostaTests(SimpleTestCase):
    def test_separa_texto_e_etapas(self):
        partes = partes_da_proposta(
            "Desde setembro cobramos a empresa.\n"
            "- [x] Aprovada na AGE | nov/2025\n"
            "- [x] Obra entregue | jul/2026\n"
            "- [ ] Decisão: laudo ou acordo | próximo passo"
        )
        self.assertEqual(partes["texto"], "Desde setembro cobramos a empresa.")
        self.assertEqual([e["rotulo"] for e in partes["etapas"]], ["Aprovada na AGE", "Obra entregue", "Decisão: laudo ou acordo"])
        self.assertEqual([e["feito"] for e in partes["etapas"]], [True, True, False])
        self.assertEqual(partes["etapas"][0]["legenda"], "nov/2025")
        self.assertTrue(partes["etapas"][1]["antes_de_pendente"])

    def test_sem_etapa_fica_igual(self):
        self.assertEqual(partes_da_proposta("Só um texto.\nSegunda linha."),
                         {"texto": "Só um texto.\nSegunda linha.", "etapas": []})
