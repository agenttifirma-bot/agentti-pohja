import contextlib
import io
import os
import unittest
from unittest import mock

from agentti import digitony as d
from agentti import digitony_retro as retro

JUURI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ESIMERKKI = os.path.join(JUURI, "docs", "digitony-esimerkki.jsonl")


def paatos(luokka, valittu, vaihtoehdot):
    return {"luokka": luokka, "valittu": valittu, "vaihtoehdot": vaihtoehdot}


def arvaus(tila, valittu=None, luokka="a"):
    return d.Arvaus(tila, valittu, 0.5, "", luokka)


class ValitsePiilotettavatTesti(unittest.TestCase):
    def muisti(self):
        return [paatos("a", "x", ["x", "y"]) for _ in range(4)] + [paatos("b", "x", ["x", "y"])]

    def test_nolla_ei_valitse_mitaan(self):
        self.assertEqual(retro.valitse_piilotettavat(self.muisti(), 0), [])

    def test_tyhja_muisti(self):
        self.assertEqual(retro.valitse_piilotettavat([], 5), [])

    def test_kierto_luokkien_yli(self):
        self.assertEqual(retro.valitse_piilotettavat(self.muisti(), 2), [1, 4])

    def test_liian_suuri_n_palauttaa_kaikki_otettavat_ilman_toistoa(self):
        self.assertEqual(retro.valitse_piilotettavat(self.muisti(), 100), [1, 3, 4])

    def test_yhden_jasenen_luokka_otetaan_mukaan(self):
        self.assertIn(4, retro.valitse_piilotettavat(self.muisti(), 100))

    def test_tulos_on_kiintea_ja_jarjestetty(self):
        m = self.muisti()
        a = retro.valitse_piilotettavat(m, 3)
        self.assertEqual(a, retro.valitse_piilotettavat(m, 3))
        self.assertEqual(a, sorted(a))


class TiivistaTesti(unittest.TestCase):
    def test_laskurit_ja_perustasot(self):
        yn = ["kylla", "ei"]
        tulokset = [
            (paatos("a", "kylla", yn), arvaus("arvaus", "kylla"), yn),
            (paatos("a", "ei", yn), arvaus("arvaus", "kylla"), yn),
            (paatos("b", "x", ["x", "y"]), arvaus("en_tieda", luokka="b"), ["x", "y"]),
            (paatos("b", "x", ["x", "y"]), arvaus("tonylle", luokka="b"), ["y", "x"]),
        ]
        luokat = retro.tiivista(tulokset)
        self.assertEqual(sorted(luokat), ["a", "b"])
        self.assertEqual(luokat["a"], {"n": 2, "arvattu": 2, "osumia": 1, "en_tieda": 0, "tonylle": 0,
                                       "perus_ensimmainen": 1, "yn_n": 2, "yn_kylla": 1})
        self.assertEqual(luokat["b"], {"n": 2, "arvattu": 0, "osumia": 0, "en_tieda": 1, "tonylle": 1,
                                       "perus_ensimmainen": 1, "yn_n": 0, "yn_kylla": 0})

    def test_tonylle_ei_kuulu_perustasoihin(self):
        yn = ["kylla", "ei"]
        luokat = retro.tiivista([(paatos("raha", "kylla", yn), arvaus("tonylle", luokka="raha"), yn)])
        k = luokat["raha"]
        self.assertEqual((k["tonylle"], k["perus_ensimmainen"], k["yn_n"], k["yn_kylla"]), (1, 0, 0, 0))

    def test_tyhja_tulos(self):
        self.assertEqual(retro.tiivista([]), {})


class TulostaTesti(unittest.TestCase):
    def kirjoita(self, luokat):
        ulos = io.StringIO()
        retro.tulosta("OTSIKKO", luokat, ulos)
        return ulos.getvalue()

    def test_summa_yhdistaa_luokat(self):
        a = {"n": 2, "arvattu": 1, "osumia": 1}
        b = {"n": 3, "arvattu": 2, "osumia": 0}
        self.assertEqual(retro._summa({"a": a, "b": b}), {"n": 5, "arvattu": 3, "osumia": 1})

    def test_osumaprosentti_ja_yhteensa_rivi(self):
        yn = ["kylla", "ei"]
        tulokset = [
            (paatos("a", "kylla", yn), arvaus("arvaus", "kylla"), yn),
            (paatos("a", "ei", yn), arvaus("arvaus", "kylla"), yn),
        ]
        teksti = self.kirjoita(retro.tiivista(tulokset))
        self.assertTrue(teksti.startswith("OTSIKKO\n"))
        self.assertIn("YHTEENSA", teksti)
        self.assertIn("osuma/arvattu 50 %", teksti)
        self.assertIn("Kattavuus (arvattu / ei-raha): 2/2. Perustaso 'aina ensimmainen': 1/2. "
                      "Kylla/ei-kysymyksissa 'aina kylla': 1/2.", teksti)

    def test_ei_arvauksia_ei_jaa_nollalla(self):
        yn = ["kylla", "ei"]
        luokat = retro.tiivista([(paatos("raha", "kylla", yn), arvaus("tonylle", luokka="raha"), yn)])
        teksti = self.kirjoita(luokat)
        self.assertIn("osuma/arvattu -", teksti)
        self.assertIn("Kattavuus (arvattu / ei-raha): 0/0.", teksti)


class MainTesti(unittest.TestCase):
    def aja(self, *argv):
        ulos = io.StringIO()
        alkuperainen = retro.tulosta
        # tulosta sitoo oletuksena sys.stdout importtihetkella, joten redirect_stdout ei saisi sita kiinni
        with mock.patch.object(retro, "tulosta", lambda otsikko, luokat, u=ulos: alkuperainen(otsikko, luokat, u)):
            with contextlib.redirect_stdout(ulos):
                koodi = retro.main(list(argv))
        return koodi, ulos.getvalue()

    def test_oletusajo_tulostaa_otoksen(self):
        koodi, teksti = self.aja(ESIMERKKI, "--n", "3")
        self.assertEqual(koodi, 0)
        self.assertIn("piilotettu 3:", teksti)
        self.assertIn("== Piilotettu otos ==", teksti)
        self.assertNotIn("Yksi pois kerrallaan", teksti)

    def test_kaikki_lisaa_yksi_pois_kerrallaan_osion(self):
        muisti = d.lataa_muisti(ESIMERKKI)
        koodi, teksti = self.aja(ESIMERKKI, "--n", "2", "--kaikki")
        self.assertEqual(koodi, 0)
        self.assertIn("Muisti: %d paatosta" % len(muisti), teksti)
        self.assertIn("== Yksi pois kerrallaan (kaikki) ==", teksti)

    def test_sama_siemen_antaa_saman_tulosteen(self):
        self.assertEqual(self.aja(ESIMERKKI, "--siemen", "7"), self.aja(ESIMERKKI, "--siemen", "7"))

    def test_virheellinen_muisti_nostaa_muistivirheen(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "m.jsonl")
            with open(p, "w") as f:
                f.write("ei json\n")
            with self.assertRaises(d.MuistiVirhe):
                self.aja(p)


if __name__ == "__main__":
    unittest.main()
