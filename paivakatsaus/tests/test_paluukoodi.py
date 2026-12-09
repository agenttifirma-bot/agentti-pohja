"""Testit paluukoodi.py:lle (vain stdlib; ei tuo run.py:ta, koska main ei sisalla kaikkia sen moduuleja)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from paluukoodi import paluukoodi  # noqa: E402


class PaluukoodiTesti(unittest.TestCase):
    def test_tyhja_lista_on_0(self):
        self.assertEqual(paluukoodi([], True), 0)
        self.assertEqual(paluukoodi([], False), 0)

    def test_pelkat_sisaltokoodit_on_0(self):
        for koodit in (["collector_virhe"], ["profiili_virhe"], ["ehdotukset_virhe"], ["llm_skeema"],
                       ["llm_http_500"], ["llm_aikakatkaisu", "collector_virhe"]):
            self.assertEqual(paluukoodi(koodit, True), 0, koodit)

    def test_toimituskoodit_on_1(self):
        for koodi in ("laheta_virhe", "laheta_estetty", "lukko_virhe", "lukko_kirjoitus_epaonnistui",
                      "odottamaton_ValueError", "asetus"):
            self.assertEqual(paluukoodi([koodi], True), 1, koodi)

    def test_tuntematon_on_1(self):
        self.assertEqual(paluukoodi(["uusi_outo_virhe"], True), 1)
        self.assertEqual(paluukoodi(["llm_"], True), 1)
        self.assertEqual(paluukoodi(["LLM_x"], True), 1)
        self.assertEqual(paluukoodi([None], True), 1)

    def test_sekalista_on_1(self):
        self.assertEqual(paluukoodi(["llm_skeema", "laheta_virhe"], True), 1)

    def test_ei_lahetetty_sisaltokoodilla_on_1(self):
        self.assertEqual(paluukoodi(["llm_skeema"], False), 1)

    def test_ilman_lukkoa_on_3(self):
        self.assertEqual(paluukoodi([], True, ilman_lukkoa=True), 3)
        self.assertEqual(paluukoodi(["llm_skeema"], True, ilman_lukkoa=True), 3)


if __name__ == "__main__":
    unittest.main()
