"""A IA local: o detector é trocável, e dizer "não dá" é melhor que estourar.

O ponto que estes testes vigiam é a honestidade do ambiente. Trocar de detector
é trocar um nome na configuração; um nome errado não pode cegar o Vision (cai no
padrão). E um detector que não funciona neste OpenCV — como o HOG num build sem
``objdetect`` — tem de se declarar indisponível, nunca estourar no meio da
rodada nem fingir que viu alguém.
"""
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from apps.vision import deteccao


def _deteccao(x, y):
    return deteccao.Deteccao(
        rotulo="pessoa",
        confianca=0.9,
        caixa={"x": x, "y": y, "largura": 0.1, "altura": 0.1},
    )


class _DetectorFalso(deteccao.Detector):
    """Um detector que devolve o que mandarem, sem tocar em OpenCV."""

    rotulo = "pessoa"

    def __init__(self, disponivel=True, deteccoes=None):
        self._disponivel = disponivel
        self._deteccoes = list(deteccoes or [])

    def disponivel(self):
        return self._disponivel

    def detectar(self, quadro):
        return list(self._deteccoes)


class _DetectorLigado(_DetectorFalso):
    def __init__(self):
        super().__init__(disponivel=True)


class _DetectorDesligado(_DetectorFalso):
    def __init__(self):
        super().__init__(disponivel=False)


class RegistroDeDetectoresTests(SimpleTestCase):
    """O detector é escolhido por nome; nome errado não derruba a análise."""

    def test_o_padrao_esta_registrado(self):
        self.assertIn(deteccao.DETECTOR_PADRAO, deteccao.DETECTORES)

    def test_nome_registrado_devolve_a_classe(self):
        detector = deteccao.detector_por_nome("hog")
        self.assertIsInstance(detector, deteccao.DETECTORES["hog"])

    def test_nome_desconhecido_cai_no_padrao(self):
        detector = deteccao.detector_por_nome("modelo-que-nao-existe")
        self.assertIsInstance(detector, deteccao.DETECTORES[deteccao.DETECTOR_PADRAO])

    @override_settings(EITHRA_VISION={"detector": "hog"})
    def test_le_o_detector_da_configuracao(self):
        detector = deteccao.detector_por_nome()
        self.assertIsInstance(detector, deteccao.DETECTORES["hog"])

    @override_settings(EITHRA_VISION={"detector": "inexistente"})
    def test_configuracao_invalida_nao_cega_o_vision(self):
        detector = deteccao.detector_por_nome()
        self.assertIsInstance(detector, deteccao.DETECTORES[deteccao.DETECTOR_PADRAO])


class DisponibilidadeTests(SimpleTestCase):
    """A disponibilidade reflete o detector configurado, não só o OpenCV."""

    def test_disponivel_quando_o_detector_esta_ligado(self):
        with patch.dict(deteccao.DETECTORES, {"fake": _DetectorLigado}):
            with override_settings(EITHRA_VISION={"detector": "fake"}):
                self.assertTrue(deteccao.detector_disponivel())

    def test_indisponivel_quando_o_detector_esta_desligado(self):
        with patch.dict(deteccao.DETECTORES, {"fake": _DetectorDesligado}):
            with override_settings(EITHRA_VISION={"detector": "fake"}):
                self.assertFalse(deteccao.detector_disponivel())

    def test_hog_segue_o_que_o_opencv_instalado_oferece(self):
        cv2 = deteccao._cv2()
        esperado = cv2 is not None and hasattr(cv2, "HOGDescriptor")
        self.assertEqual(deteccao.DetectorDePessoasHOG().disponivel(), esperado)

    def test_hog_nao_estoura_quando_indisponivel(self):
        detector = deteccao.DetectorDePessoasHOG()
        if detector.disponivel():
            self.skipTest("HOG disponível neste OpenCV: nada a provar aqui.")
        self.assertEqual(detector.detectar(object()), [])


class AnaliseDeQuadroTests(SimpleTestCase):
    """A análise passa por um ponto só: detector indisponível e recorte."""

    def test_detector_indisponivel_nao_analisa(self):
        detector = _DetectorFalso(disponivel=False, deteccoes=[_deteccao(0.5, 0.5)])
        self.assertEqual(deteccao.analisar_quadro(None, detector=detector), [])

    def test_sem_regiao_o_quadro_inteiro_vale(self):
        dentro = _deteccao(0.5, 0.5)
        fora = _deteccao(0.05, 0.05)
        detector = _DetectorFalso(deteccoes=[dentro, fora])
        self.assertEqual(
            deteccao.analisar_quadro(None, detector=detector), [dentro, fora]
        )

    def test_regiao_recorta_o_que_interessa(self):
        dentro = _deteccao(0.5, 0.5)
        fora = _deteccao(0.05, 0.05)
        detector = _DetectorFalso(deteccoes=[dentro, fora])
        regiao = {"x": 0.4, "y": 0.4, "largura": 0.2, "altura": 0.2}
        self.assertEqual(
            deteccao.analisar_quadro(None, detector=detector, regiao=regiao), [dentro]
        )

    def test_regiao_vazia_aceita_tudo(self):
        deteccao_ = _deteccao(0.5, 0.5)
        self.assertTrue(deteccao_.dentro_de(None))
        self.assertTrue(deteccao_.dentro_de({}))


class ComandosDeDiagnosticoTests(SimpleTestCase):
    """O diagnóstico e o benchmark contam a verdade sem estourar."""

    def test_diagnostico_roda_e_aponta_o_detector(self):
        saida = StringIO()
        call_command("vision_diagnostico", stdout=saida)
        texto = saida.getvalue()
        self.assertIn("OpenCV:", texto)
        self.assertIn("Detectores registrados:", texto)
        self.assertIn("Análise local:", texto)

    def test_benchmark_avisa_quando_o_detector_nao_esta_disponivel(self):
        with patch.dict(deteccao.DETECTORES, {"fake": _DetectorDesligado}):
            erro = StringIO()
            call_command("vision_benchmark", "--detector", "fake", stderr=erro)
            self.assertIn("não está disponível", erro.getvalue())

    def test_benchmark_mede_com_um_detector_operante(self):
        with patch.dict(deteccao.DETECTORES, {"fake": _DetectorLigado}):
            saida = StringIO()
            call_command(
                "vision_benchmark",
                "--detector",
                "fake",
                "--quadros",
                "2",
                "--lado",
                "64",
                stdout=saida,
            )
            self.assertIn("Latência média:", saida.getvalue())
