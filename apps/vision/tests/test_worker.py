"""O worker do Vision: batida de coração, saúde, parada limpa e limites.

O que estes testes vigiam é a continuidade: saber se o worker está vivo sem
tocar em câmera nem banco; terminar a rodada antes de sair; não girar sem fim
quando o recurso está no teto; e não deixar um erro de uma volta derrubar o laço.
Nada aqui abre câmera nem fala com a rede — a rodada é injetada.
"""
import json
import socket
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from apps.vision import worker


class _TravaFalsa:
    """Uma trava que nunca ocupa — isola o laço da trava real em disco."""

    def __enter__(self):
        return self

    def __exit__(self, *excecao):
        return False


class BatidaTests(SimpleTestCase):
    """A batida grava e lê, de forma atômica e sobrevivente à queda."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.diretorio = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_grava_e_le_de_volta(self):
        dados = {"pid": 1, "host": "maquina", "batida_em": 123.0, "rodada": 2}
        worker.gravar_batida(dados, diretorio=self.diretorio)
        self.assertEqual(worker.ler_batida(diretorio=self.diretorio), dados)

    def test_sem_arquivo_devolve_none(self):
        self.assertIsNone(worker.ler_batida(diretorio=self.diretorio))

    def test_arquivo_ilegivel_devolve_none(self):
        worker.caminho_batida(self.diretorio).write_text("{ isso nao e json", encoding="utf-8")
        self.assertIsNone(worker.ler_batida(diretorio=self.diretorio))

    def test_nao_deixa_arquivo_temporario_para_tras(self):
        worker.gravar_batida({"batida_em": 1.0}, diretorio=self.diretorio)
        temporarios = list(Path(self.diretorio).glob("*.tmp"))
        self.assertEqual(temporarios, [])


class SaudeTests(SimpleTestCase):
    """A saúde responde sem abrir câmera nem tocar no banco."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.diretorio = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _gravar(self, **campos):
        dados = {
            "host": socket.gethostname(),
            "batida_em": 1000.0,
        }
        dados.update(campos)
        worker.gravar_batida(dados, diretorio=self.diretorio)

    def test_sem_batida_esta_ausente(self):
        estado = worker.saude(diretorio=self.diretorio)
        self.assertEqual(estado["estado"], worker.SAUDE_AUSENTE)
        self.assertFalse(estado["vivo"])

    def test_batida_ilegivel_esta_corrompida(self):
        worker.caminho_batida(self.diretorio).write_text("nao e json", encoding="utf-8")
        estado = worker.saude(diretorio=self.diretorio)
        self.assertEqual(estado["estado"], worker.SAUDE_CORROMPIDA)
        self.assertFalse(estado["vivo"])

    @override_settings(EITHRA_VISION={"batida_valida_segundos": 1800})
    def test_batida_recente_esta_ok(self):
        self._gravar(batida_em=1000.0)
        estado = worker.saude(diretorio=self.diretorio, agora=lambda: 1100.0)
        self.assertEqual(estado["estado"], worker.SAUDE_OK)
        self.assertTrue(estado["vivo"])
        self.assertEqual(estado["idade_segundos"], 100.0)

    @override_settings(EITHRA_VISION={"batida_valida_segundos": 1800})
    def test_batida_velha_esta_atrasada(self):
        self._gravar(batida_em=1000.0)
        estado = worker.saude(diretorio=self.diretorio, agora=lambda: 5000.0)
        self.assertEqual(estado["estado"], worker.SAUDE_ATRASADA)
        self.assertFalse(estado["vivo"])

    def test_batida_de_outra_maquina_nao_e_julgada(self):
        self._gravar(batida_em=1000.0, host="outra-maquina")
        estado = worker.saude(diretorio=self.diretorio, agora=lambda: 1010.0)
        self.assertEqual(estado["estado"], worker.SAUDE_OUTRA_MAQUINA)
        self.assertFalse(estado["vivo"])


class RecursoTests(SimpleTestCase):
    """O teto de recurso em zero é "sem teto"; sem medidor, não barra a rodada."""

    def test_sem_teto_nunca_excede(self):
        excedido, motivo = worker.recurso_excedido()
        self.assertFalse(excedido)
        self.assertEqual(motivo, "")

    @override_settings(EITHRA_VISION={"memoria_max_mb": 1})
    def test_teto_de_memoria_barra_quando_medido(self):
        with patch.object(worker, "_memoria_usada_mb", return_value=500.0):
            excedido, motivo = worker.recurso_excedido()
        self.assertTrue(excedido)
        self.assertIn("memoria", motivo)

    @override_settings(EITHRA_VISION={"memoria_max_mb": 1})
    def test_sem_medidor_nao_barra(self):
        with patch.object(worker, "_memoria_usada_mb", return_value=None):
            excedido, _ = worker.recurso_excedido()
        self.assertFalse(excedido)


class LacoTests(SimpleTestCase):
    """O laço roda as voltas certas, para limpo e não gira sem fim."""

    def _worker(self, **campos):
        campos.setdefault("rodada", lambda: [])
        campos.setdefault("dormir", lambda *_: None)
        return worker.Worker(**campos)

    def test_roda_o_numero_de_rodadas_e_para(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(worker, "Trava", _TravaFalsa):
                resumo = self._worker(rodadas=3, diretorio=tmp).executar()
        self.assertEqual(resumo["rodadas"], 3)
        self.assertEqual(resumo["motivo"], "rodadas")

    def test_nao_dorme_depois_da_ultima_volta(self):
        dormidas = []
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(worker, "Trava", _TravaFalsa):
                executor = self._worker(
                    rodadas=3, diretorio=tmp, dormir=lambda s: dormidas.append(s)
                )
                executor.executar()
        # Três voltas → duas esperas (a última volta não espera).
        self.assertEqual(len(dormidas), 2)

    def test_pedido_de_parada_encerra_com_limpeza(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(worker, "Trava", _TravaFalsa):
                executor = self._worker(diretorio=tmp)

                def rodada():
                    executor.parar()
                    return []

                executor._rodada = rodada
                resumo = executor.executar()
        self.assertEqual(resumo["motivo"], "parada")
        self.assertEqual(resumo["rodadas"], 1)

    def test_erro_de_uma_volta_nao_derruba_o_laco(self):
        def rodada_ruim():
            raise RuntimeError("gravador fora do ar")

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(worker, "Trava", _TravaFalsa):
                resumo = self._worker(
                    rodadas=2, diretorio=tmp, rodada=rodada_ruim
                ).executar()
        self.assertEqual(resumo["rodadas"], 2)

    @override_settings(EITHRA_VISION={"memoria_max_mb": 1})
    def test_recurso_no_teto_pula_e_nao_gira_sem_fim(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(worker, "Trava", _TravaFalsa):
                with patch.object(worker, "recurso_excedido", return_value=(True, "memoria: alto")):
                    resumo = self._worker(rodadas=2, diretorio=tmp).executar()
        self.assertEqual(resumo["puladas"], 2)
        self.assertEqual(resumo["rodadas"], 0)
        self.assertEqual(resumo["motivo"], "rodadas")

    def test_trava_ocupada_encerra_sem_rodar(self):
        from apps.vision.trava import TravaOcupada

        class _TravaCheia:
            def __enter__(self):
                raise TravaOcupada("ocupada")

            def __exit__(self, *excecao):
                return False

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(worker, "Trava", _TravaCheia):
                resumo = self._worker(rodadas=1, diretorio=tmp).executar()
        self.assertEqual(resumo["motivo"], "trava_ocupada")
        self.assertEqual(resumo["rodadas"], 0)


class ComandosTests(SimpleTestCase):
    """Os comandos do worker e da saúde falam a verdade, sem tocar em câmera."""

    def test_saude_sem_batida_encerra_com_erro(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(worker.tempfile, "gettempdir", return_value=tmp):
                with self.assertRaises(SystemExit) as contexto:
                    call_command("vision_saude")
        self.assertEqual(contexto.exception.code, 1)

    def test_saude_com_batida_recente_encerra_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            worker.gravar_batida(
                {"host": socket.gethostname(), "batida_em": worker._agora_segundos()},
                diretorio=tmp,
            )
            with patch.object(worker.tempfile, "gettempdir", return_value=tmp):
                call_command("vision_saude")

    def test_uma_vez_roda_e_sai(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(worker, "Trava", _TravaFalsa):
                with patch.object(worker.tempfile, "gettempdir", return_value=tmp):
                    with patch("apps.vision.services.checar_todos", return_value=[]):
                        call_command("vision_worker", "--uma-vez")
            batida = json.loads(worker.caminho_batida(tmp).read_text(encoding="utf-8"))
        self.assertEqual(batida["rodada"], 1)
