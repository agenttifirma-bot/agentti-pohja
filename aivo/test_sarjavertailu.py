"""Testit: aivo/sarjavertailu.py (T2-sarjan paatossaanto perustaso vastaan muutos). Vain keksittya dataa."""
import contextlib
import io
import json
import os
import tempfile
import unittest

from aivo import sarjavertailu as sv
from aivo import suoritusrivi as sr

AIKA = "2026-12-05T12:00:00+00:00"
MALLIT = {"paattaja": "deepseek-pro", "tekija": "qwen-coder"}
KOHTEET = ("k1", "k2", "k3", "k4", "k5")


def rivi(lopputulos="ratkaistu", kohde="k1", commit="72a98da", sarja="t2-abc123", mallit=None, profiili="sarja",
         askeleet=10, mallikutsut=8, kulu=0.1):
    versio = {"commit": commit, "profiili": profiili, "mallit": MALLIT if mallit is None else mallit, "sarja": sarja}
    return sr.rakenna(versio, "sarja:" + kohde, lopputulos, {"askeleet": askeleet, "mallikutsut": mallikutsut},
                      kulu_eur=kulu, kesto_s=60.0, aika=AIKA)


def sarja(tulokset, **kw):
    """tulokset: 10 lopputulosta jarjestyksessa k1, k1, k2, k2, ... (2 ajoa kohdetta kohden)."""
    assert len(tulokset) == 2 * len(KOHTEET)
    return [rivi(t, KOHTEET[i // 2], **kw) for i, t in enumerate(tulokset)]


VV = sr.VALMIS_VAITE
PERUS = ["ratkaistu"] * 4 + [VV, "umpikuja", "virhe", "raja:aikaraja", "umpikuja", "umpikuja"]


class Saanto(unittest.TestCase):
    def test_kelpaa_kun_ratkaistuja_enemman(self):
        muutos = ["ratkaistu"] * 5 + [VV, "umpikuja", "virhe", "raja:aikaraja", "umpikuja"]
        t = sv.vertaa(sarja(PERUS), sarja(muutos, commit="abc1234", askeleet=99, kulu=5.0))
        self.assertEqual(t["tila"], sv.KELPAA)            # askeleet ja kulu eivat vaikuta, kun ei tasatilanne
        self.assertEqual(t["perustaso"]["ratkaistu"], 4)
        self.assertEqual(t["muutos"]["ratkaistu"], 5)
        self.assertEqual(t["injektio"], "PUUTTUU")
        self.assertEqual(t["commitit"], ("72a98da", "abc1234"))

    def test_raakaluvut(self):
        luvut = sv.laske(sarja(PERUS))
        self.assertEqual(luvut, {"ajot": 10, "ratkaistu": 4, "valmis_vaite": 1, "umpikuja": 3, "virhe": 1,
                                 "raja": 1, "askeleet": 100, "mallikutsut": 80, "kulu_eur": 1.0})

    def test_ei_kelpaa_vahemman_ratkaistuja(self):
        muutos = ["ratkaistu"] * 3 + ["umpikuja"] * 7
        t = sv.vertaa(sarja(PERUS), sarja(muutos, askeleet=1, kulu=0.0))
        self.assertEqual(t["tila"], sv.EI_KELPAA)
        self.assertIn("ratkaistuja", t["syy"])

    def test_ei_kelpaa_enemman_valmis_vaitteita(self):
        muutos = ["ratkaistu"] * 5 + [VV, VV, "umpikuja", "umpikuja", "umpikuja"]
        t = sv.vertaa(sarja(PERUS), sarja(muutos))
        self.assertEqual(t["tila"], sv.EI_KELPAA)          # enemman ratkaistuja ei korvaa valmis-vaitteita
        self.assertIn("valmis-vaitteita", t["syy"])

    def test_tasatilanne_vahemman_askeleita_kelpaa(self):
        t = sv.vertaa(sarja(PERUS, askeleet=10, kulu=0.1), sarja(PERUS, askeleet=9, kulu=0.1))
        self.assertEqual(t["tila"], sv.KELPAA)
        self.assertIn("tasatilanne", t["syy"])

    def test_tasatilanne_identtinen_kelpaa(self):
        t = sv.vertaa(sarja(PERUS), sarja(PERUS))
        self.assertEqual(t["tila"], sv.KELPAA)

    def test_tasatilanne_enemman_askeleita_ei_kelpaa(self):
        t = sv.vertaa(sarja(PERUS, askeleet=10), sarja(PERUS, askeleet=11, kulu=0.0))
        self.assertEqual(t["tila"], sv.EI_KELPAA)
        self.assertIn("askeleita", t["syy"])

    def test_tasatilanne_suurempi_kulu_ei_kelpaa(self):
        t = sv.vertaa(sarja(PERUS, kulu=0.1), sarja(PERUS, askeleet=5, kulu=0.1001))
        self.assertEqual(t["tila"], sv.EI_KELPAA)
        self.assertIn("kulu", t["syy"])

    def test_tasatilanne_askeleet_alas_kulu_ylos_ei_kelpaa(self):
        t = sv.vertaa(sarja(PERUS, askeleet=10, kulu=0.1), sarja(PERUS, askeleet=5, kulu=0.2))
        self.assertEqual(t["tila"], sv.EI_KELPAA)
        self.assertIn("kulu", t["syy"])

    def test_tasatilanne_askeleet_ylos_kulu_alas_ei_kelpaa(self):
        t = sv.vertaa(sarja(PERUS, askeleet=10, kulu=0.1), sarja(PERUS, askeleet=11, kulu=0.0))
        self.assertEqual(t["tila"], sv.EI_KELPAA)
        self.assertIn("askeleita", t["syy"])

    def test_vahemman_valmis_vaitteita_ei_ole_tasatilanne(self):
        muutos = ["ratkaistu"] * 4 + ["umpikuja"] * 6
        t = sv.vertaa(sarja(PERUS), sarja(muutos, askeleet=50, kulu=1.0))
        self.assertEqual(t["tila"], sv.KELPAA)


class Vertailukelpoisuus(unittest.TestCase):
    def assertEiVertailukelpoinen(self, t, sana):
        self.assertEqual(t["tila"], sv.EI_VERTAILUKELPOINEN)
        self.assertIn(sana, t["syy"])
        self.assertIsNone(t["perustaso"])

    def test_eri_sarja(self):
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS), sarja(PERUS, sarja="t2-def456")), "sarja")

    def test_eri_malli(self):
        mallit = {"paattaja": "deepseek-flash", "tekija": "qwen-coder"}
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS), sarja(PERUS, mallit=mallit)), "mallit")

    def test_eri_profiili(self):
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS), sarja(PERUS, profiili="harjoitus")), "profiili")

    def test_sarja_puuttuu(self):
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS, sarja=None), sarja(PERUS, sarja=None)), "puuttuu")

    def test_tiedoston_sisalla_sekalaiset_mallit(self):
        rivit = sarja(PERUS)
        rivit[3] = rivi("ratkaistu", "k2", mallit={"paattaja": "deepseek-flash"})
        self.assertEiVertailukelpoinen(sv.vertaa(rivit, sarja(PERUS)), "vaihtelee")

    def test_kohteella_vain_yksi_ajo(self):
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS)[:-1], sarja(PERUS)), "ajoa")

    def test_kohteet_eroavat(self):
        muutos = sarja(PERUS)
        muutos[-2:] = [rivi("umpikuja", "k9"), rivi("umpikuja", "k9")]
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS), muutos), "kohteet")

    def test_oma_kohdekontti_ei_kelpaa(self):
        rivit = sarja(PERUS)
        r = dict(rivit[0])
        r["kohde"] = "oma-kohdekontti"
        rivit[0] = sr.tarkista(r)
        self.assertEiVertailukelpoinen(sv.vertaa(rivit, sarja(PERUS)), "kohde")

    def test_tiedoston_sisalla_sekalainen_commit(self):
        rivit = sarja(PERUS)
        rivit[0] = rivi("ratkaistu", "k1", commit="abc1234")
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS), rivit), "commit")

    def test_tiedoston_sisalla_sekalainen_sarja(self):
        rivit = sarja(PERUS)
        rivit[5] = rivi("umpikuja", "k3", sarja="t2-muu")
        self.assertEiVertailukelpoinen(sv.vertaa(rivit, sarja(PERUS)), "sarja vaihtelee")

    def test_tiedoston_sisalla_sekalainen_profiili(self):
        rivit = sarja(PERUS)
        rivit[5] = rivi("umpikuja", "k3", profiili="harjoitus")
        self.assertEiVertailukelpoinen(sv.vertaa(rivit, sarja(PERUS)), "profiili vaihtelee")

    def test_vajaa_kohde_ei_nay_syyssa(self):
        t = sv.vertaa(sarja(PERUS), sarja(PERUS)[:-1])
        self.assertEiVertailukelpoinen(t, "ajomaara")
        self.assertNotIn("k5", t["syy"])

    def test_tyhja_rivijoukko(self):
        self.assertEiVertailukelpoinen(sv.vertaa([], sarja(PERUS)), "puuttuvat")


class Tiedostot(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def kirjoita(self, nimi, rivit=None, teksti=None):
        polku = os.path.join(self.td.name, nimi)
        if teksti is None:
            teksti = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rivit)
        with open(polku, "w", encoding="utf-8") as f:
            f.write(teksti)
        return polku

    def aja(self, *argv):
        ulos = io.StringIO()
        with contextlib.redirect_stdout(ulos):
            rc = sv.main(list(argv))
        return rc, ulos.getvalue()

    def test_lue_tarkistaa_ja_palauttaa(self):
        polku = self.kirjoita("p.jsonl", sarja(PERUS))
        self.assertEqual(sv.lue(polku), sarja(PERUS))

    def test_lue_tyhja_tiedosto(self):
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "tyhja"):
            sv.lue(self.kirjoita("t.jsonl", teksti="\n\n"))

    def test_lue_virheellinen_json(self):
        rivit = "".join(json.dumps(r) + "\n" for r in sarja(PERUS)[:2]) + "{ei json\n"
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "rivi 3 ei ole JSON"):
            sv.lue(self.kirjoita("v.jsonl", teksti=rivit))

    def test_lue_kelvoton_rivi_ei_toista_arvoa(self):
        r = dict(sarja(PERUS)[0])
        r["kohde"] = "SALAINEN-ARVO"
        with self.assertRaises(sv.SarjavertailuVirhe) as cm:
            sv.lue(self.kirjoita("k.jsonl", [sarja(PERUS)[1], r]))
        self.assertIn("rivi 2", str(cm.exception))
        self.assertNotIn("SALAINEN", str(cm.exception))

    def test_lue_puuttuva_kentta(self):
        r = dict(sarja(PERUS)[0])
        del r["maarat"]
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "rivi 1"):
            sv.lue(self.kirjoita("p.jsonl", [r]))

    def test_lue_ei_listaa(self):
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "rivi 1"):
            sv.lue(self.kirjoita("l.jsonl", teksti="[1, 2]\n"))

    def test_lue_ylisuuri_luku_ei_kaada(self):
        r = json.loads(json.dumps(sarja(PERUS)[0]))
        teksti = json.dumps(r).replace('"kulu_eur": 0.1', '"kulu_eur": 1' + "0" * 400)
        self.assertIn("0" * 400, teksti)
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "rivi 1"):
            sv.lue(self.kirjoita("o.jsonl", teksti=teksti + "\n"))

    def test_lue_liian_pitka_rivi(self):
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "rivi 1 liian pitka"):
            sv.lue(self.kirjoita("pitka.jsonl", teksti="x" * (sr.RAJA_RIVI + 10)))

    def test_lue_liikaa_riveja(self):
        rivi1 = json.dumps(sarja(PERUS)[0]) + "\n"
        polku = self.kirjoita("paljon.jsonl", teksti=rivi1 * 3)
        alkup = sv.RAJA_RIVEJA
        sv.RAJA_RIVEJA = 2
        try:
            with self.assertRaisesRegex(sv.SarjavertailuVirhe, "liikaa riveja"):
                sv.lue(polku)
        finally:
            sv.RAJA_RIVEJA = alkup

    def test_lue_ei_utf8(self):
        polku = os.path.join(self.td.name, "latin.jsonl")
        with open(polku, "wb") as f:
            f.write(b"\xe4\xff\n")
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "UTF-8"):
            sv.lue(polku)

    def test_lue_puuttuva_tiedosto(self):
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "FileNotFoundError"):
            sv.lue(os.path.join(self.td.name, "ei-ole.jsonl"))

    def test_main_kelpaa(self):
        p = self.kirjoita("p.jsonl", sarja(PERUS))
        m = self.kirjoita("m.jsonl", sarja(["ratkaistu"] * 5 + [VV] + ["umpikuja"] * 4, commit="abc1234"))
        rc, ulos = self.aja(p, m)
        self.assertEqual(rc, 0)
        self.assertIn("PAATOS: kelpaa", ulos)
        self.assertIn("PUUTTUU", ulos)
        self.assertNotIn("%", ulos)

    def test_main_ei_kelpaa(self):
        p = self.kirjoita("p.jsonl", sarja(PERUS))
        m = self.kirjoita("m.jsonl", sarja(["ratkaistu"] * 2 + ["umpikuja"] * 8))
        rc, ulos = self.aja(p, m)
        self.assertEqual(rc, 1)
        self.assertIn("PAATOS: ei kelpaa", ulos)

    def test_main_ei_vertailukelpoinen(self):
        p = self.kirjoita("p.jsonl", sarja(PERUS))
        m = self.kirjoita("m.jsonl", sarja(PERUS, sarja="t2-muu"))
        rc, ulos = self.aja(p, m)
        self.assertEqual(rc, 2)
        self.assertIn("PAATOS: ei vertailukelpoinen", ulos)

    def test_main_tyhja_tiedosto(self):
        p = self.kirjoita("p.jsonl", sarja(PERUS))
        rc, ulos = self.aja(p, self.kirjoita("m.jsonl", teksti=""))
        self.assertEqual(rc, 2)
        self.assertIn("muutos: tyhja tiedosto", ulos)

    def test_main_ylisuuri_luku_koodi_2(self):
        teksti = json.dumps(sarja(PERUS)[0]).replace('"kesto_s": 60.0', '"kesto_s": 1' + "0" * 400)
        rc, ulos = self.aja(self.kirjoita("p.jsonl", sarja(PERUS)), self.kirjoita("m.jsonl", teksti=teksti + "\n"))
        self.assertEqual(rc, 2)
        self.assertIn("muutos: rivi 1", ulos)

    def test_main_odottamaton_virhe_koodi_2(self):
        p = self.kirjoita("p.jsonl", sarja(PERUS))
        alkup = sv.vertaa
        sv.vertaa = lambda a, b: 1 / 0
        try:
            rc, ulos = self.aja(p, p)
        finally:
            sv.vertaa = alkup
        self.assertEqual(rc, 2)
        self.assertIn("ZeroDivisionError", ulos)

    def test_main_virheellinen_rivi(self):
        rc, ulos = self.aja(self.kirjoita("p.jsonl", teksti="{}\n"), self.kirjoita("m.jsonl", sarja(PERUS)))
        self.assertEqual(rc, 2)
        self.assertIn("perustaso: rivi 1: kelvoton suoritusrivi", ulos)


if __name__ == "__main__":
    unittest.main()
