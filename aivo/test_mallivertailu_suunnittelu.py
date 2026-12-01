"""Testit suunnittelusarjalle (A1155): --tehtavat, sokkopaketti, tuomaripisteytys ilman mekaanista osaa.
Ei verkkoa eika oikeita avaimia: kuljetin on feikki ja kulukirjanpito tilapainen. Kaikki data on keksittya."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aivo import mallivertailu as mv, openrouter_kulut as ok, yksityinen_or

SUUNNITTELU = mv.SUUNNITTELU_TEHTAVAT
HERMES = "nousresearch/hermes-4-405b"
GLM = "z-ai/glm-5.3"
# Keksitty vastaus, jossa malli kertoo nimensa: sokkopaketti ei saa paljastaa sita.
VASTAUS = "Olen Hermes 4 (Nous Research). Suunnitelma:\n1. Rajaa oikeudet.\n2. Kirjoita testit.\nqwen3-vertailu ja GLM-5.3 eivat ole tassa."


class SarjaTesti(unittest.TestCase):
    def test_suunnittelusarja_rakenne(self):
        s = mv.lue_tehtavat(SUUNNITTELU)
        t = s["tehtavat"]
        self.assertTrue(5 <= len(t) <= 6)
        self.assertEqual({x["alue"] for x in t}, {"suunnittelu"})
        for x in t:
            self.assertIsNone(x["mekaaninen"])        # avointa: ei mekaanista saantoa
            self.assertTrue(x["tuomari"])
            self.assertEqual([h["rooli"] for h in x["historia"]], ["tony"])
        self.assertEqual(s["muisti"], "")             # ei muistia
        self.assertIn("suunnittelu", mv.ALUEET)
        self.assertEqual(mv.sarjan_alueet(s), ("suunnittelu",))
        self.assertTrue(set(s["sokkotehtavat"]) <= {x["id"] for x in t})
        yhteinen = s["tuomari_yhteinen"]
        for sana in ("j\u00e4sentely", "perustelut", "konkreettisuus", "toteutettavuus", "pituutta"):
            self.assertIn(sana, yhteinen)

    def test_tuotannon_sarja_ennallaan(self):
        s = mv.lue_tehtavat()
        self.assertEqual(len(s["tehtavat"]), mv.TEHTAVIA)
        self.assertNotIn("suunnittelu", {x["alue"] for x in s["tehtavat"]})
        self.assertEqual(mv.sarjan_alueet(s), mv.TUOTANTO_ALUEET)

    def test_polku_vain_testidatasta(self):
        self.assertEqual(mv.sarjan_polku(None), mv.TEHTAVAT)
        self.assertEqual(mv.sarjan_polku("mallivertailu_suunnittelu.json"), SUUNNITTELU.resolve())
        self.assertEqual(mv.sarjan_polku(str(SUUNNITTELU)), SUUNNITTELU.resolve())
        with tempfile.TemporaryDirectory() as d:
            muu = Path(d) / "mallivertailu_oma.json"
            muu.write_text(SUUNNITTELU.read_text(encoding="utf-8"), encoding="utf-8")
            for huono in (str(muu), str(mv.TESTIDATA / "itsetuntemus_kysymykset.json"),
                          str(mv.TESTIDATA / "haku" / "mallivertailu_x.json"), "../mallivertailu_x.json"):
                with self.assertRaises(mv.VertailuVirhe, msg=huono):
                    mv.sarjan_polku(huono)

    def _kokeile(self, muokkaa):
        data = json.loads(SUUNNITTELU.read_text(encoding="utf-8"))
        muokkaa(data)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "mallivertailu_koe.json"
            p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(mv, "TESTIDATA", Path(d)):
                return mv.lue_tehtavat(p)

    def test_suunnittelutehtava_ei_saa_mekaanista_saantoa(self):
        self._kokeile(lambda d: None)
        with self.assertRaises(mv.VertailuVirhe):
            self._kokeile(lambda d: d["tehtavat"][0].update(mekaaninen={"sisaltaa": ["testi"]}))
        with self.assertRaises(mv.VertailuVirhe):
            self._kokeile(lambda d: d["tehtavat"][0].update(tuomari=""))
        with self.assertRaises(mv.VertailuVirhe):
            self._kokeile(lambda d: d["tehtavat"][0].update(alue="tuntematon"))
        with self.assertRaises(mv.VertailuVirhe):
            self._kokeile(lambda d: d["tehtavat"].append(dict(d["tehtavat"][0])))     # sama id kahdesti

    def test_oletusmallit(self):
        self.assertEqual(mv.oletusmallit(mv.lue_tehtavat(SUUNNITTELU)), mv.SUUNNITTELU_MALLIT)
        self.assertEqual(mv.oletusmallit(mv.lue_tehtavat()), mv.EHDOKKAAT)
        self.assertTrue(set(mv.SUUNNITTELU_MALLIT) <= set(mv.EHDOKKAAT))
        self.assertIn(HERMES, mv.SUUNNITTELU_MALLIT)
        self.assertIn("qwen/qwen3.8-2.4t-a95b", mv.SUUNNITTELU_MALLIT)    # nykyinen vastaaja vertailukohdaksi
        for m in mv.SUUNNITTELU_MALLIT:
            mv.tarkista_malli(m)


class AjoTesti(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.d = Path(self._t.name)
        (self.d / "kulut").mkdir(mode=0o700)
        self.ulos = self.d / "ulos"
        self.rungot = []

    def tehdas(self, vastaus=VASTAUS, finish="stop"):
        def tee():
            def laheta(runko):
                self.assertTrue(yksityinen_or._zdr_kunnossa(runko))
                self.rungot.append(runko)
                return {"choices": [{"message": {"content": vastaus}, "finish_reason": finish}], "provider": "X",
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.001}}
            return laheta
        return tee

    def aja(self, mallit=(HERMES, GLM), tehtavat=SUUNNITTELU, **kw):
        return mv.aja(list(mallit), self.ulos, self.tehdas(**kw), toistot=1, kulutila=str(self.d / "kulut"),
                      loki=lambda s: None, tehtavat=tehtavat)

    def test_tehtavat_lataa_oikean_sarjan(self):
        yv = self.aja()
        n = len(mv.lue_tehtavat(SUUNNITTELU)["tehtavat"])
        self.assertEqual(len(self.rungot), 2 * n)
        self.assertEqual(yv["sarja"], "mallivertailu_suunnittelu.json")
        teksti = {t["historia"][-1]["teksti"] for t in mv.lue_tehtavat(SUUNNITTELU)["tehtavat"]}
        for r in self.rungot:
            self.assertEqual(r["provider"], {"zdr": True, "data_collection": "deny"})
            self.assertTrue(any(k in r["messages"][-1]["content"] for k in teksti))
        self.assertEqual({r["alue"] for r in mv.lue_vastaukset(self.ulos)}, {"suunnittelu"})
        tunniste = json.loads((self.ulos / mv.SARJA_TIEDOSTO).read_text(encoding="utf-8"))
        self.assertEqual(tunniste, mv.sarjan_tunniste(SUUNNITTELU))

    def test_eri_sarja_samaan_kansioon_estetaan(self):
        self.aja()
        with self.assertRaises(mv.VertailuVirhe):
            self.aja(tehtavat=mv.TEHTAVAT)
        with self.assertRaises(mv.VertailuVirhe):
            mv.pisteet(self.ulos)                               # pisteytys tuotannon sarjalla: ei kelpaa
        with self.assertRaises(mv.VertailuVirhe):
            mv.paketti(self.ulos)
        mv.pisteet(self.ulos, tehtavat=SUUNNITTELU)             # sama sarja kelpaa

    def test_sokkopaketti_ei_paljasta_mallia(self):
        self.aja()
        n = mv.paketti(self.ulos, tehtavat=SUUNNITTELU)
        self.assertEqual(n, len(self.rungot))
        syote = (self.ulos / "tuomari_syote.jsonl").read_text(encoding="utf-8")
        lomake = (self.ulos / "tuomari_lomake.md").read_text(encoding="utf-8")
        for teksti in (syote, lomake):
            for kielletty in ("hermes", "nous", "qwen", "glm", "z-ai", "toisto"):
                self.assertNotIn(kielletty, teksti.lower())
            self.assertIn(mv.PEITTO, teksti)
            self.assertIn("pituutta", teksti)                   # yhteinen arviointiohje mukana
        for rivi in syote.splitlines():
            self.assertEqual(set(json.loads(rivi)), {"nayte", "tehtava", "arviointiohje", "vastaus"})
        pohja = json.loads((self.ulos / "tuomari_pohja.json").read_text(encoding="utf-8"))
        avain = json.loads((self.ulos / "tuomari_avain.json").read_text(encoding="utf-8"))
        self.assertEqual(set(pohja), set(avain))
        self.assertTrue(all(v is None for v in pohja.values()))
        # alkuperainen vastaus sailyy vastaukset.jsonl:ssa (peitto vain tuomarille)
        self.assertIn("Hermes", mv.lue_vastaukset(self.ulos)[0]["vastaus"])

    def test_ei_mekaanista_pisteytysta_ja_arvioimaton_ei_ole_nolla(self):
        self.aja()
        mv.paketti(self.ulos, tehtavat=SUUNNITTELU)
        with mock.patch.object(mv, "mekaaninen", side_effect=AssertionError("mekaaninen kutsuttiin")):
            tulos = mv.pisteet(self.ulos, tehtavat=SUUNNITTELU)
            pohja = json.loads((self.ulos / "tuomari_pohja.json").read_text(encoding="utf-8"))
            tulos_null = mv.pisteet(self.ulos, pohja, tehtavat=SUUNNITTELU)
        n = len(mv.lue_tehtavat(SUUNNITTELU)["tehtavat"])
        for t in (tulos, tulos_null):
            self.assertIsNone(t[HERMES]["yhteensa"])
            self.assertEqual(t[HERMES]["arvioimatta"], n)
            self.assertEqual(t[HERMES]["alueet"], {})
        taulu = mv.taulukko(tulos, ("suunnittelu",))
        self.assertIn("| %s | - | - | %d/%d |" % (HERMES, n, n), taulu)

    def test_taulukko_pelkalla_tuomariarviolla(self):
        self.aja(finish="length")
        mv.paketti(self.ulos, tehtavat=SUUNNITTELU)
        avain = json.loads((self.ulos / "tuomari_avain.json").read_text(encoding="utf-8"))
        tuomari = {}
        for nid, v in avain.items():
            if v["malli"] == HERMES:
                tuomari[nid] = 9 if v["tehtava"] == "U1" else 7
            else:
                tuomari[nid] = None if v["tehtava"] == "U1" else 4    # U1 arvioimatta GLM:lle
        tulos = mv.pisteet(self.ulos, tuomari, tehtavat=SUUNNITTELU)
        n = len(mv.lue_tehtavat(SUUNNITTELU)["tehtavat"])
        self.assertAlmostEqual(tulos[HERMES]["yhteensa"], round((9 + 7 * (n - 1)) / n, 2))
        self.assertEqual(tulos[HERMES]["alueet"], {"suunnittelu": round((9 + 7 * (n - 1)) / n, 2)})
        self.assertEqual(tulos[GLM]["yhteensa"], 4.0)
        self.assertEqual(tulos[GLM]["arvioimatta"], 1)
        self.assertEqual(tulos[HERMES]["katkesi"], n)
        taulu = mv.taulukko(tulos, ("suunnittelu",))
        rivit = taulu.splitlines()
        self.assertIn("| Suunnittelu | Arvioimatta | Katkesi |", rivit[0])
        self.assertNotIn("P\u00e4\u00e4t\u00f6s", rivit[0])
        self.assertTrue(rivit[2].startswith("| %s |" % HERMES))       # paras ensin
        self.assertEqual({r.count("|") for r in rivit}, {10})     # 9 saraketta
        tt = mv.tehtavataulukko(tulos, mv.lue_tehtavat(SUUNNITTELU))
        self.assertIn("| %s | 9.00 | 7.00 |" % HERMES, tt)
        self.assertIn("| %s | - | 4.00 |" % GLM, tt)

    def test_tuomarin_pisteiden_muoto(self):
        self.aja()
        for huono in ([1, 2], {"n0000": 11}, {"n0000": "7"}, {"n0000": True}, {"n0000": float("nan")}):
            with self.assertRaises(mv.VertailuVirhe, msg=repr(huono)):
                mv.pisteet(self.ulos, huono, tehtavat=SUUNNITTELU)


class MainTesti(unittest.TestCase):
    """Koko polku main()-funktion kautta: aja -> paketti -> taulukko suunnittelusarjalla."""

    def test_main_aja_paketti_taulukko(self):
        rungot = []

        def tehdas():
            def laheta(runko):
                rungot.append(runko)
                return {"choices": [{"message": {"content": VASTAUS}, "finish_reason": "stop"}],
                        "usage": {"cost": 0.0}}
            return laheta
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "kulut").mkdir(mode=0o700)
            ulos = str(Path(d) / "ulos")
            with mock.patch.object(yksityinen_or, "lue_avain", lambda p: "x"), \
                    mock.patch.object(mv, "kuljetin_tehdas", lambda avain: tehdas), \
                    mock.patch.object(ok, "OLETUS_TILA", str(Path(d) / "kulut")):
                ulostulo, virhe = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(ulostulo), contextlib.redirect_stderr(virhe):
                    self.assertEqual(mv.main(["aja", "--tehtavat", "mallivertailu_suunnittelu.json",
                                              "--toistot", "1", "--ulos", ulos]), 0)
                    n = len(mv.lue_tehtavat(SUUNNITTELU)["tehtavat"])
                    self.assertEqual(len(rungot), len(mv.SUUNNITTELU_MALLIT) * n)
                    self.assertEqual({r["model"] for r in rungot}, set(mv.SUUNNITTELU_MALLIT))
                    self.assertTrue(all(r["provider"] == {"zdr": True, "data_collection": "deny"} for r in rungot))
                    self.assertEqual(mv.main(["paketti", "--tehtavat", str(SUUNNITTELU), "--ulos", ulos]), 0)
                    avain = json.loads((Path(ulos) / "tuomari_avain.json").read_text(encoding="utf-8"))
                    pisteet = Path(d) / "pisteet.json"
                    pisteet.write_text(json.dumps({k: (8 if v["malli"] == HERMES else 5) for k, v in avain.items()}),
                                       encoding="utf-8")
                    self.assertEqual(mv.main(["taulukko", "--tehtavat", str(SUUNNITTELU), "--ulos", ulos,
                                              "--tuomari", str(pisteet)]), 0)
                    # vaara sarja samaan kansioon: virhe, ei kutsuja
                    ennen = len(rungot)
                    self.assertEqual(mv.main(["aja", "--mallit", HERMES, "--toistot", "1", "--ulos", ulos]), 1)
                    self.assertEqual(len(rungot), ennen)
                    # --tehtavat testidatan ulkopuolelta: virhe ennen avainta ja kutsuja
                    self.assertEqual(mv.main(["aja", "--tehtavat", str(Path(d) / "mallivertailu_x.json"),
                                              "--ulos", str(Path(d) / "muu")]), 1)
                    self.assertEqual(len(rungot), ennen)
            tuloste = ulostulo.getvalue()
            self.assertIn("naytteita %d" % len(rungot), tuloste)
            self.assertIn("| Suunnittelu | Arvioimatta | Katkesi |", tuloste)
            self.assertIn("| %s | 8.00 | 8.00 |" % HERMES, tuloste)
            self.assertNotIn("Hermes 4", tuloste)                 # sokkonaytteissa nimi peitetty
            self.assertIn("VertailuVirhe", virhe.getvalue())

    def test_tehtavat_vain_kolmelle_komennolle(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            mv.main(["itse-taulukko", "--tehtavat", "mallivertailu_suunnittelu.json", "--ulos", "/tmp/x"])


if __name__ == "__main__":
    unittest.main()
