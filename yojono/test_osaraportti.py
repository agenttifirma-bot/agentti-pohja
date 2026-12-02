"""osaraportti.py: claude-virran purku tulokseksi ja osittaiseksi raportiksi (ei claudea, ei verkkoa)."""
import json
import tempfile
import unittest
from pathlib import Path

from yojono import osaraportti


def teksti(x):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": x}]}}


def virta(*rivit):
    return "".join(json.dumps(r) + "\n" for r in rivit)


BUDJETTI = {"type": "result", "subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 2.63, "terminal_reason": "budget_exhausted"}


class LueVirta(unittest.TestCase):
    def test_budjetti_loppui_tekstit_talteen(self):
        tulos, tekstit = osaraportti.lue_virta(virta({"type": "system", "subtype": "init"}, teksti("# Runko"),
                                                     {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read"}]}},
                                                     {"type": "user", "message": {"content": [{"type": "tool_result", "content": "salainen sisalto"}]}},
                                                     teksti("  loydos 1  "), teksti("   "), BUDJETTI))
        self.assertEqual(tulos["subtype"], "error_max_budget_usd")
        self.assertEqual(tekstit, ["# Runko", "loydos 1"])

    def test_vanha_monirivinen_json_kelpaa(self):
        tulos, tekstit = osaraportti.lue_virta(json.dumps({"result": "r", "total_cost_usd": 0.1}, indent=2))
        self.assertEqual((tulos["result"], tekstit), ("r", []))

    def test_vanha_yksirivinen_ilman_tyyppia_kelpaa(self):
        tulos, _ = osaraportti.lue_virta('{"total_cost_usd": 0.3, "result": "agentti valmis"}\n')
        self.assertEqual(tulos["result"], "agentti valmis")

    def test_roska_ja_puuttuva_tulos(self):
        self.assertEqual(osaraportti.lue_virta(""), (None, []))
        self.assertEqual(osaraportti.lue_virta("ei jsonia\n[1, 2]\n"), (None, []))
        tulos, tekstit = osaraportti.lue_virta(virta(teksti("kesken")) + '{"type": "assistant", "message": {"content": [{"type": "te')
        self.assertEqual((tulos, tekstit), (None, ["kesken"]))    # katkennut viimeinen rivi ei kaada

    def test_rakenteelta_virheelliset_viestit_ohitetaan(self):
        _, tekstit = osaraportti.lue_virta(virta({"type": "assistant", "message": "x"}, {"type": "assistant", "message": {"content": "x"}},
                                                 {"type": "assistant", "message": {"content": [None, {"type": "text", "text": 5}]}}))
        self.assertEqual(tekstit, [])


class Osittainen(unittest.TestCase):
    def test_raja_ottaa_lopun(self):
        o = osaraportti.osittainen(["a" * 50, "b" * 50], raja=60)
        self.assertTrue(o.startswith("[alku katkaistu]"))
        self.assertTrue(o.endswith("b" * 50))
        self.assertEqual(osaraportti.osittainen(["x", "y"]), "x\n\ny")


class Pura(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.d = Path(self._t.name)

    def pura(self, sisalto):
        (self.d / "v").write_text(sisalto, encoding="utf-8")
        rc = osaraportti.main(["x", "pura", str(self.d / "v"), str(self.d / "j"), str(self.d / "o")])
        return rc, (self.d / "j").read_text(encoding="utf-8"), (self.d / "o").read_text(encoding="utf-8")

    def test_budjetti_loppui_paluukoodi_3_ja_tulos_jsoniin(self):
        rc, j, o = self.pura(virta(teksti("# Runko"), BUDJETTI))
        self.assertEqual(rc, osaraportti.EI_LOPPUTULOSTA)
        self.assertEqual(json.loads(j)["total_cost_usd"], 2.63)
        self.assertEqual(o, "# Runko")

    def test_lopullinen_vastaus_paluukoodi_0(self):
        rc, j, _ = self.pura(virta(teksti("valiteksti"), {"type": "result", "subtype": "success", "result": "# R", "total_cost_usd": 0.2}))
        self.assertEqual((rc, json.loads(j)["result"]), (0, "# R"))

    def test_ilman_tulosta_virta_kopioidaan(self):
        sisalto = virta(teksti("a"), teksti("b"))
        rc, j, o = self.pura(sisalto)
        self.assertEqual((rc, j, o), (osaraportti.EI_LOPPUTULOSTA, sisalto, "a\n\nb"))

    def test_puuttuva_virta_ei_kaada(self):
        rc = osaraportti.main(["x", "pura", str(self.d / "ei-ole"), str(self.d / "j"), str(self.d / "o")])
        self.assertEqual(rc, osaraportti.EI_LOPPUTULOSTA)
        self.assertEqual((self.d / "o").read_text(), "")

    def test_vaarat_argumentit(self):
        self.assertEqual(osaraportti.main(["x", "pura", "a"]), 2)


if __name__ == "__main__":
    unittest.main()
