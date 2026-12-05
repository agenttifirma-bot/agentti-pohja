"""Testit: aivo/suoritusrivi.py (rivin tarkistus, jumikohta, kirjoitus 0700/0600 ilman symbolisia linkkeja)."""
import json
import os
import stat
import tempfile
import unittest

from aivo import suoritusrivi as sr
from aivo.suoritusrivi import SuoritusriviVirhe

VERSIO = {"commit": "d64ed9a", "profiili": "harjoitus", "mallit": {"paattaja": "deepseek-pro"}, "sarja": None}
AIKA = "2026-12-05T12:00:00+00:00"


def rivi(**muutokset):
    arvot = {"versio": VERSIO, "kohde": "oma-kohdekontti", "lopputulos": "ratkaistu",
             "maarat": {"askeleet": 12, "komennot": 9}, "jumikohta": None, "kulu_eur": 0.0421, "kesto_s": 81.26,
             "aika": AIKA}
    arvot.update(muutokset)
    return sr.rakenna(**arvot)


class Rakenna(unittest.TestCase):
    def test_kelvollinen_rivi(self):
        r = rivi()
        self.assertEqual(set(r), set(sr.RIVI_AVAIMET))
        self.assertEqual(r["skeema"], sr.SKEEMA)
        self.assertEqual(r["lopputulos"], "ratkaistu")
        self.assertEqual(r["maarat"]["askeleet"], 12)
        self.assertEqual(r["maarat"]["haut"], 0)                      # puuttuva maara = 0
        self.assertEqual(r["jumikohta"], {"pituus": 0, "alku": 0, "kuvio": "ei"})
        self.assertEqual(r["kesto_s"], 81.3)
        self.assertEqual(sr.tarkista(r), r)
        json.dumps(r, allow_nan=False)

    def test_kaikki_lopputulokset(self):
        for arvo in ("ratkaistu", "valmis-v\u00e4ite", "umpikuja", "virhe", "raja:kutsut", "raja:aika"):
            self.assertEqual(rivi(lopputulos=arvo)["lopputulos"], arvo)

    def test_vaara_lopputulos_hylataan(self):
        for arvo in ("valmis", "Ratkaistu", "ratkaistu\n", "raja:", "raja:Iso", "raja:x y", "", None, 1,
                     "valmis-vaite"):
            with self.subTest(arvo=arvo), self.assertRaises(SuoritusriviVirhe):
                rivi(lopputulos=arvo)

    def test_kohteen_luokat(self):
        self.assertEqual(rivi(kohde="sarja:t1-web")["kohde"], "sarja:t1-web")
        for arvo in ("oma", "sarja:", "sarja:T1", "kohde:x", "oma-kohdekontti\n", None):
            with self.subTest(arvo=arvo), self.assertRaises(SuoritusriviVirhe):
                rivi(kohde=arvo)

    def test_osoitteen_nakoinen_kohde_hylataan(self):
        for arvo in ("192.0.2.5", "sarja:192.0.2.5", "sarja:ip-192-0-2-5", "http://kohde", "sarja:fe80::1",
                     "https://example.com/x", "kohde.example.com", "sarja:a.b.fi"):
            with self.subTest(arvo=arvo), self.assertRaises(SuoritusriviVirhe) as k:
                rivi(kohde=arvo)
            self.assertNotIn(arvo, str(k.exception))               # virhe ei toista arvoa

    def test_versio_tarkistetaan(self):
        for v in ({**VERSIO, "commit": "xyz"}, {**VERSIO, "profiili": "a b"}, {**VERSIO, "ylimaarainen": 1},
                  {**VERSIO, "mallit": {"rooli": "http://203.0.113.1/malli"}}, {**VERSIO, "sarja": "1.2.3.4"},
                  {**VERSIO, "mallit": {"Rooli": "m"}}):
            with self.subTest(v=v), self.assertRaises(SuoritusriviVirhe):
                rivi(versio=v)
        self.assertEqual(rivi(versio={**VERSIO, "mallit": {"tekija": "openrouter/qwen-2.5:7b"}})
                         ["versio"]["mallit"], {"tekija": "openrouter/qwen-2.5:7b"})

    def test_mallinimi_ei_paasta_vapaata_tekstia(self):
        for m in ("root:x:0:0:root:/root:/bin/bash", "FLAG-abc123/salainen_lippu", "kohde.internal/admin",
                  "evil.xyz", "Iso-Kirjain", "a b", "x/y/z/w", "malli\n"):
            with self.subTest(m=m), self.assertRaises(SuoritusriviVirhe):
                rivi(versio={**VERSIO, "mallit": {"tekija": m}})
        for m in ("deepseek-pro", "qwen-coder", "openrouter/deepseek/deepseek-chat", "gpt-4.1-mini", "qwen2.5:7b"):
            with self.subTest(m=m):
                self.assertEqual(rivi(versio={**VERSIO, "mallit": {"tekija": m}})["versio"]["mallit"]["tekija"], m)

    def test_raja_syy_ilman_numeroita(self):
        with self.assertRaises(SuoritusriviVirhe):
            rivi(lopputulos="raja:flag-3f9a2b")
        with self.assertRaises(SuoritusriviVirhe):
            rivi(versio={**VERSIO, "mallit": []})

    def test_maarat_ja_luvut(self):
        for m in ({"askeleet": -1}, {"askeleet": True}, {"askeleet": 1.5}, {"tuntematon": 1},
                  {"askeleet": sr.RAJA_MAARA + 1}):
            with self.subTest(m=m), self.assertRaises(SuoritusriviVirhe):
                rivi(maarat=m)
        for kentta, arvo in (("kulu_eur", float("nan")), ("kulu_eur", -0.1), ("kesto_s", float("inf")),
                             ("kesto_s", "5")):
            with self.subTest(kentta=kentta, arvo=arvo), self.assertRaises(SuoritusriviVirhe):
                rivi(**{kentta: arvo})

    def test_jumikohdan_muoto(self):
        self.assertEqual(rivi(jumikohta={"pituus": 3, "alku": 4, "kuvio": "toisto:1"})["jumikohta"]["pituus"], 3)
        for j in ({"pituus": 1}, {"pituus": 1, "alku": 0, "kuvio": "ls -la"},
                  {"pituus": 1, "alku": 0, "kuvio": "toisto:1\n"}):
            with self.subTest(j=j), self.assertRaises(SuoritusriviVirhe):
                rivi(jumikohta=j)

    def test_aika(self):
        self.assertRegex(rivi(aika=None)["aika"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00\Z")
        with self.assertRaises(SuoritusriviVirhe):
            rivi(aika="eilen")


class Jumikohta(unittest.TestCase):
    def test_toistuva_tuloste_laskee_jakson(self):
        t = ["a\nb", "c", "c", "c", "c", "uusi", "a\nb"]  # jaksot [2..4] ja [6]
        self.assertEqual(sr.jumikohta(t), {"pituus": 3, "alku": 2, "kuvio": "toisto:1"})

    def test_uusi_tuloste_katkaisee_jakson(self):
        t = ["a", "a", "a", "uusi", "a", "uusi"]
        # jaksot: [1,2] pituus 2 ja [4,5] pituus 2 -> tasapelissa myohaisin
        self.assertEqual(sr.jumikohta(t), {"pituus": 2, "alku": 4, "kuvio": "vaihteleva"})

    def test_vuorotteleva_kuvio(self):
        t = ["x", "y", "x", "y", "x", "y"]
        self.assertEqual(sr.jumikohta(t), {"pituus": 4, "alku": 2, "kuvio": "toisto:2"})

    def test_pariton_vuorottelu(self):
        t = ["x", "y", "x", "y", "x"]
        self.assertEqual(sr.jumikohta(t), {"pituus": 3, "alku": 2, "kuvio": "toisto:2"})

    def test_ei_jumia(self):
        self.assertEqual(sr.jumikohta(["a", "b", "c"]), {"pituus": 0, "alku": 0, "kuvio": "ei"})
        self.assertEqual(sr.jumikohta([]), {"pituus": 0, "alku": 0, "kuvio": "ei"})

    def test_tyhja_tuloste_ja_loppuvalit(self):
        t = ["a", "", "a  \n\n", "b"]
        self.assertEqual(sr.jumikohta(t), {"pituus": 2, "alku": 1, "kuvio": "vaihteleva"})

    def test_kelvoton_syote(self):
        for s in ("a", [b"bytes"], [None], ["x"] * (sr.RAJA_TULOSTEET + 1)):
            with self.assertRaises(SuoritusriviVirhe):
                sr.jumikohta(s)

    def test_tulos_kelpaa_riviin(self):
        j = sr.jumikohta(["salainen-lippu-123", "salainen-lippu-123"])
        r = rivi(jumikohta=j)
        self.assertNotIn("salainen", json.dumps(r))


def _jakso_suoraan(jono):
    """Vertailutoteutus: kokeillaan jokainen k suoraan (O(n^2))."""
    n = len(jono)
    for k in range(1, n):
        if all(jono[i] == jono[i - k] for i in range(k, n)):
            return k
    return None


class _Laskuri:
    """Allekirjoituksen korvike, joka laskee vertailut."""
    vertailut = 0

    def __init__(self, arvo):
        self.arvo = arvo

    def __eq__(self, muu):
        _Laskuri.vertailut += 1
        return self.arvo == muu.arvo

    def __ne__(self, muu):
        _Laskuri.vertailut += 1
        return self.arvo != muu.arvo

    __hash__ = None


class Jakso(unittest.TestCase):
    def test_sama_tulos_kuin_suora_haku(self):
        import random
        satunnainen = random.Random(534)
        tapaukset = [[], ["a"], ["a", "a"], ["a", "b"], list("abab"), list("abcab"), list("aabaab"), list("abaabab")]
        for _ in range(3000):
            n = satunnainen.randint(0, 14)
            aakkosto = "ab" if satunnainen.random() < 0.7 else "abc"
            tapaukset.append([satunnainen.choice(aakkosto) for _ in range(n)])
        for jono in tapaukset:
            self.assertEqual(sr._jakso(jono), _jakso_suoraan(jono), "".join(jono))

    def test_pahin_tapaus_lineaarinen(self):
        # Tarkastajan huomio 5.12.2026: vanha haku teki tassa noin n^2/2 vertailua (n=10 000: ~5e7, mitattu 3,5 s).
        n = sr.RAJA_TULOSTEET
        jono = [_Laskuri("x")] * (n - 1) + [_Laskuri("y")]
        _Laskuri.vertailut = 0
        self.assertIsNone(sr._jakso(jono))
        self.assertLess(_Laskuri.vertailut, 4 * n)

    def test_jumikohta_pahin_tapaus(self):
        n = sr.RAJA_TULOSTEET
        t = ["x\ny"] + ["x"] * (n - 2) + ["y"]
        self.assertEqual(sr.jumikohta(t), {"pituus": n - 1, "alku": 1, "kuvio": "vaihteleva"})


class Kirjoita(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.perus = self.td.name
        self.polku = os.path.join(self.perus, "suoritus", "rivit.jsonl")

    def tearDown(self):
        self.td.cleanup()

    def test_oikeudet_0700_ja_0600(self):
        vanha = os.umask(0o022)
        try:
            sr.kirjoita(self.polku, rivi())
        finally:
            os.umask(vanha)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.polku)).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(self.polku).st_mode), 0o600)

    def test_laajat_oikeudet_kavennetaan(self):
        os.mkdir(os.path.dirname(self.polku), 0o755)
        os.chmod(os.path.dirname(self.polku), 0o755)
        with open(self.polku, "w"):
            pass
        os.chmod(self.polku, 0o644)
        sr.kirjoita(self.polku, rivi())
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.polku)).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(self.polku).st_mode), 0o600)

    def test_rivit_lisataan_jsonl(self):
        sr.kirjoita(self.polku, rivi())
        sr.kirjoita(self.polku, rivi(lopputulos="umpikuja"))
        with open(self.polku, encoding="utf-8") as f:
            rivit = [json.loads(x) for x in f]
        self.assertEqual([r["lopputulos"] for r in rivit], ["ratkaistu", "umpikuja"])
        self.assertEqual(rivit[0], rivi())

    def test_symbolinen_linkki_tiedostona_hylataan(self):
        os.mkdir(os.path.dirname(self.polku), 0o700)
        kohde = os.path.join(self.perus, "muu.txt")
        with open(kohde, "w") as f:
            f.write("ennallaan")
        os.symlink(kohde, self.polku)
        with self.assertRaises(SuoritusriviVirhe):
            sr.kirjoita(self.polku, rivi())
        with open(kohde) as f:
            self.assertEqual(f.read(), "ennallaan")

    def test_symbolinen_linkki_kansiona_hylataan(self):
        oikea = os.path.join(self.perus, "oikea")
        os.mkdir(oikea, 0o700)
        os.symlink(oikea, os.path.dirname(self.polku))
        with self.assertRaises(SuoritusriviVirhe):
            sr.kirjoita(self.polku, rivi())
        self.assertEqual(os.listdir(oikea), [])

    def test_kova_linkki_hylataan(self):
        os.mkdir(os.path.dirname(self.polku), 0o700)
        muu = os.path.join(self.perus, "muu.jsonl")
        with open(muu, "w"):
            pass
        os.link(muu, self.polku)
        with self.assertRaises(SuoritusriviVirhe):
            sr.kirjoita(self.polku, rivi())

    def test_rivissa_ei_tulostetekstia(self):
        tulosteet = ["root:x:0:0:root:/root:/bin/bash", "FLAG{salainen_lippu}", "FLAG{salainen_lippu}"]
        j = sr.jumikohta(tulosteet)
        sr.kirjoita(self.polku, rivi(jumikohta=j, lopputulos="valmis-v\u00e4ite"))
        with open(self.polku, encoding="utf-8") as f:
            sisalto = f.read()
        for pala in ("root", "FLAG", "salainen", "/bin/bash"):
            self.assertNotIn(pala, sisalto)
        self.assertEqual(json.loads(sisalto)["jumikohta"], {"pituus": 1, "alku": 2, "kuvio": "vaihteleva"})

    def test_muokattu_rivi_tarkistetaan_ennen_kirjoitusta(self):
        r = rivi()
        r["raportti"] = "agentin raportti"
        with self.assertRaises(SuoritusriviVirhe):
            sr.kirjoita(self.polku, r)
        r = rivi()
        r["kohde"] = "192.0.2.5"
        with self.assertRaises(SuoritusriviVirhe):
            sr.kirjoita(self.polku, r)
        self.assertFalse(os.path.exists(self.polku))

    def test_fifo_hylataan_jumittamatta(self):
        os.mkdir(os.path.dirname(self.polku), 0o700)
        os.mkfifo(self.polku, 0o600)
        with self.assertRaises(SuoritusriviVirhe):
            sr.kirjoita(self.polku, rivi())

    def test_kelvoton_polku(self):
        with self.assertRaises(SuoritusriviVirhe):
            sr.kirjoita("rivit.jsonl", rivi())


if __name__ == "__main__":
    unittest.main()
