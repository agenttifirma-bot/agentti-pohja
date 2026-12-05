"""Testit aivo/jatko.py (aivo-rakennus 2/3, osa 7): rajaan/keskeytykseen osuessa silmukka jatkaa talletetusta
tilasta eika aloita alusta. Minimitila: koneprofiili + suunnitelma + vaihe (+ virheloki + viimeiset askeleet).
Vain keksittya dataa, ei verkkoa."""
import json
import os
import stat
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

from aivo import jatko


@dataclass
class FeikkiLokirivi:
    askel: int
    nimi: str
    ok: bool
    selite: str


@dataclass
class FeikkiTulos:
    """Jaljittelee aivo.agentti.silmukka.Tulos-olion luettuja kenttia (tila, loki, askelia)."""
    tila: str
    syy: str
    loki: tuple
    askelia: int


def kirjoita(kansio, nimi, sisalto=""):
    (Path(kansio) / nimi).write_text(sisalto, encoding="utf-8")


class TallennaJaLataa(unittest.TestCase):
    def setUp(self):
        self.kansio = tempfile.mkdtemp()

    def test_tallenna_ja_lataa_kiertokulku(self):
        viitteet = [jatko.Viite(11, "komento", "rc=0 portti 80 auki"),
                    jatko.Viite(12, "komento", "rc=2 aikakatkaisu")]
        jatko.tallenna(self.kansio, 2, "hyodynna", 12, viitteet, nyt=lambda: "2026-12-05T10:00:00+00:00")
        t = jatko.lataa(self.kansio)
        self.assertIsNotNone(t)
        self.assertEqual(t.vaihe, 2)
        self.assertEqual(t.vaihe_nimi, "hyodynna")
        self.assertEqual(t.askelia, 12)
        self.assertEqual(len(t.viimeiset), 2)
        self.assertEqual(t.viimeiset[-1].selite, "rc=2 aikakatkaisu")

    def test_tiedosto_ascii_ja_0600(self):
        jatko.tallenna(self.kansio, 1, "kartoita \u00e4\u00f6", 3)
        polku = Path(self.kansio) / jatko.TIEDOSTO
        raaka = polku.read_bytes()
        self.assertTrue(all(b < 128 for b in raaka))
        self.assertEqual(stat.S_IMODE(os.stat(polku).st_mode), 0o600)

    def test_viitteet_rajautuvat_viimeisiin(self):
        viitteet = [jatko.Viite(i, "k", "s%d" % i) for i in range(20)]
        jatko.tallenna(self.kansio, 1, "kartoita", 20, viitteet)
        t = jatko.lataa(self.kansio)
        self.assertEqual(len(t.viimeiset), jatko.VIITTEITA_MAX)
        self.assertEqual(t.viimeiset[-1].askel, 19)

    def test_lataa_puuttuva_on_none(self):
        self.assertIsNone(jatko.lataa(self.kansio))

    def test_lataa_rikkinainen_on_none(self):
        (Path(self.kansio) / jatko.TIEDOSTO).write_text("ei jsonia", encoding="ascii")
        self.assertIsNone(jatko.lataa(self.kansio))


class SilmukanTulos(unittest.TestCase):
    def setUp(self):
        self.kansio = tempfile.mkdtemp()

    def test_pitaisiko_jatkaa_rajalla_tosi(self):
        t = FeikkiTulos(tila=jatko.RAJA, syy="askelraja", loki=(), askelia=30)
        self.assertTrue(jatko.pitaisiko_jatkaa(t))

    def test_pitaisiko_jatkaa_valmiilla_epatosi(self):
        t = FeikkiTulos(tila="valmis", syy="", loki=(), askelia=5)
        self.assertFalse(jatko.pitaisiko_jatkaa(t))

    def test_tallenna_tuloksesta_poimii_viimeiset_lokirivit(self):
        loki = tuple(FeikkiLokirivi(i, "komento", True, "selite %d" % i) for i in range(1, 11))
        t = FeikkiTulos(tila=jatko.RAJA, syy="aikaraja", loki=loki, askelia=10)
        jatko.tallenna_tuloksesta(self.kansio, t, 3, "laajenna")
        tila = jatko.lataa(self.kansio)
        self.assertEqual(tila.askelia, 10)
        self.assertEqual(tila.vaihe, 3)
        self.assertEqual(len(tila.viimeiset), jatko.VIITTEITA_MAX)
        self.assertEqual(tila.viimeiset[-1].askel, 10)


class Jatkettavissa(unittest.TestCase):
    def setUp(self):
        self.kansio = tempfile.mkdtemp()

    def test_vaatii_koneprofiilin(self):
        kirjoita(self.kansio, jatko.SUUNNITELMA, "# suunnitelma")
        jatko.tallenna(self.kansio, 1, "kartoita", 1)
        ok, syy = jatko.jatkettavissa(self.kansio)
        self.assertFalse(ok)
        self.assertIn("koneprofiili", syy)

    def test_vaatii_suunnitelman(self):
        kirjoita(self.kansio, jatko.KONEPROFIILI, "{}")
        jatko.tallenna(self.kansio, 1, "kartoita", 1)
        ok, syy = jatko.jatkettavissa(self.kansio)
        self.assertFalse(ok)
        self.assertIn("suunnitelma", syy)

    def test_vaatii_jatkotietueen(self):
        kirjoita(self.kansio, jatko.KONEPROFIILI, "{}")
        kirjoita(self.kansio, jatko.SUUNNITELMA, "# suunnitelma")
        ok, syy = jatko.jatkettavissa(self.kansio)
        self.assertFalse(ok)
        self.assertIn("jatkotietue", syy)

    def test_minimitila_riittaa(self):
        kirjoita(self.kansio, jatko.KONEPROFIILI, "{}")
        kirjoita(self.kansio, jatko.SUUNNITELMA, "# suunnitelma")
        jatko.tallenna(self.kansio, 2, "tunnista", 5)
        ok, syy = jatko.jatkettavissa(self.kansio)
        self.assertTrue(ok)
        self.assertEqual(syy, "jatkettavissa")


class Kehote(unittest.TestCase):
    def setUp(self):
        self.kansio = tempfile.mkdtemp()

    def test_kehote_tyhja_ilman_minimitilaa(self):
        jatko.tallenna(self.kansio, 1, "kartoita", 1)   # koneprofiili + suunnitelma puuttuvat
        self.assertEqual(jatko.kehoteteksti(self.kansio), "")

    def test_kehote_kertoo_vaiheen_ja_askeleet(self):
        kirjoita(self.kansio, jatko.KONEPROFIILI, "{}")
        kirjoita(self.kansio, jatko.SUUNNITELMA, "# suunnitelma")
        jatko.tallenna(self.kansio, 3, "hyodynna", 12,
                       [jatko.Viite(12, "komento", "rc=2 aikakatkaisu")])
        teksti = jatko.kehoteteksti(self.kansio)
        self.assertIn("Ala aloita alusta", teksti)
        self.assertIn("vaihe: 3 (hyodynna)", teksti)
        self.assertIn("askel 12", teksti)


class Mainkautta(unittest.TestCase):
    def setUp(self):
        self.kansio = tempfile.mkdtemp()

    def test_main_tallenna_nayta_jatkuuko(self):
        import contextlib
        import io
        self.assertEqual(jatko.main(["tallenna", self.kansio, "2", "tunnista", "4"]), 0)
        # ilman koneprofiilia/suunnitelmaa jatko ei ole mahdollista
        self.assertEqual(jatko.main(["jatkuuko", self.kansio]), 1)
        kirjoita(self.kansio, jatko.KONEPROFIILI, "{}")
        kirjoita(self.kansio, jatko.SUUNNITELMA, "# s")
        ulos = io.StringIO()
        with contextlib.redirect_stdout(ulos):
            self.assertEqual(jatko.main(["jatkuuko", self.kansio]), 0)
        self.assertIn("kylla", ulos.getvalue())


if __name__ == "__main__":
    unittest.main()
