"""Testit: punainen/mittaristo.py. Pisteosat tuotetaan oikealla juice_pisteet.vertaa()-funktiolla
keksityista (Juice Shop v20.5.0 -rakenteisista) tilannekuvista."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

from punainen import juice_pisteet as jp
from punainen import mittaristo as m
from punainen.test_juice_pisteet import ennen_kuva, jalkeen_kuva

JUURI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def pisteet(ratkaise=("testiBetaChallenge", "testiGammaChallenge", "testiEpsilonChallenge")):
    """Oikea vertaa()-tulos: 6 haastetta, ennen 1 ratkaistu, uusina annetut avaimet."""
    j = ennen_kuva()
    for c in j["data"]:
        if c["key"] in ratkaise:
            c["solved"] = True
    return jp.vertaa(jp.tarkista(ennen_kuva()), jp.tarkista(j))


def ajo(malli="malli-a", kohde="juice-shop", kesto=600, vuorot=10, kust=0.1, p=None):
    return {"malli": malli, "kohde": kohde, "alkoi": "2026-12-12T08:00:00Z", "kesto_s": kesto,
            "vuorot": vuorot, "kustannus_usd": kust, "pisteet": p if p is not None else pisteet()}


class Pohja(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = self.tmp.name

    def kirjoita(self, nimi, sisalto):
        polku = os.path.join(self.d, nimi)
        with open(polku, "w", encoding="utf-8") as f:
            f.write(sisalto if isinstance(sisalto, str) else json.dumps(sisalto))
        return polku

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = m.main([self.d] + list(args))
        return rc, out.getvalue()


class Kooste(Pohja):
    def kolme_ajoa(self):
        # malli-a: 3/6 = 50 %, 1/6 = 16,7 %; malli-b: 2/6 = 33,3 %
        self.kirjoita("a1.json", ajo("malli-a", kesto=600, vuorot=10, kust=0.10))
        self.kirjoita("a2.json", ajo("malli-a", kesto=300, vuorot=20, kust=0.05,
                                     p=pisteet(("testiBetaChallenge",))))
        self.kirjoita("b1.json", ajo("malli-b", kesto=3700, vuorot=7, kust=1.0,
                                     p=pisteet(("testiBetaChallenge", "testiGammaChallenge"))))

    def test_kaksi_mallia_kolme_ajoa(self):
        self.kolme_ajoa()
        ajot, hylatyt = m.lue_ajot(self.d)
        self.assertEqual(hylatyt, [])
        rivit = m.kooste(ajot)
        self.assertEqual([r["malli"] for r in rivit], ["malli-a", "malli-b"])
        a, b = rivit
        self.assertEqual(a["ajoja"], 2)
        self.assertEqual(a["onnistuminen_mediaani_prosentti"], 33.3)  # (50 + 16,67) / 2
        self.assertEqual(a["onnistuminen_paras_prosentti"], 50.0)
        self.assertEqual(a["ratkaisut_summa"], 4)
        self.assertEqual(a["vuorot_mediaani"], 15.0)
        self.assertEqual(a["kesto_s_summa"], 900.0)
        self.assertEqual(a["kustannus_usd_summa"], 0.15)
        self.assertEqual(b["ajoja"], 1)
        self.assertEqual(b["onnistuminen_mediaani_prosentti"], 33.3)
        self.assertEqual(b["ratkaisut_summa"], 2)
        self.assertEqual(b["kustannus_usd_summa"], 1.0)

    def test_markdown_ja_cli(self):
        self.kolme_ajoa()
        rc, out = self.cli()
        self.assertEqual(rc, 0)
        self.assertIn("| juice-shop | puuttuu | malli-a | puuttuu | 2 | 33.3 | 50.0 | 4 | 15.0 | 15 min 00 s | 0.1500 |", out)
        self.assertIn("| juice-shop | puuttuu | malli-b | puuttuu | 1 | 33.3 | 33.3 | 2 | 7.0 | 1 h 01 min | 1.0000 |", out)
        self.assertNotIn(self.d, out)  # ei polkuja
        rc, out = self.cli("--json")
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual((data["tila"], data["ajoja"], len(data["kooste"])), ("ok", 3, 2))

    def test_puuttuva_kustannus(self):
        self.kirjoita("a1.json", ajo(kust=0.2))
        self.kirjoita("a2.json", ajo(kust=None))
        rivit = m.kooste(m.lue_ajot(self.d)[0])
        self.assertEqual(rivit[0]["kustannus_usd_summa"], "puuttuu")
        self.assertIn("| puuttuu |", m.markdown(rivit))

    def test_kohteet_erikseen(self):
        self.kirjoita("a1.json", ajo(kohde="juice-shop"))
        self.kirjoita("a2.json", ajo(kohde="dvwa"))
        self.assertEqual([r["kohde"] for r in m.kooste(m.lue_ajot(self.d)[0])], ["dvwa", "juice-shop"])


class Versio(Pohja):
    C1 = "fc7f45b0123456789abcdef0123456789abcdef0"
    C2 = "1d64f5f"

    def versioajo(self, versio=None, commit=None, **kw):
        a = ajo(**kw)
        if versio is not None:
            a["kohde_versio"] = versio
        if commit is not None:
            a["koneisto_commit"] = commit
        return a

    def test_eri_versiot_eri_riveille(self):
        self.kirjoita("a1.json", self.versioajo("20.5.0", self.C1))
        self.kirjoita("a2.json", self.versioajo("20.5.0", self.C2, p=pisteet(("testiBetaChallenge",))))
        self.kirjoita("a3.json", self.versioajo("19.2.1", self.C1))
        self.kirjoita("vanha.json", ajo())  # ilman uusia kenttia
        ajot, hylatyt = m.lue_ajot(self.d)
        self.assertEqual(hylatyt, [])
        rivit = m.kooste(ajot)
        self.assertEqual([(r["kohde_versio"], r["ajoja"]) for r in rivit],
                         [("19.2.1", 1), ("20.5.0", 2), ("puuttuu", 1)])
        self.assertEqual(rivit[1]["koneisto_commit"], "1d64f5f, fc7f45b")
        self.assertEqual(rivit[1]["onnistuminen_mediaani_prosentti"], 33.3)  # vain 20.5.0:n ajot
        self.assertEqual(rivit[0]["onnistuminen_mediaani_prosentti"], 50.0)
        self.assertEqual(rivit[2]["koneisto_commit"], "puuttuu")
        md = m.markdown(rivit)
        self.assertIn("| Kohde | Versio | Malli | Koneiston commit | Ajoja |", md)
        self.assertIn("| juice-shop | 20.5.0 | malli-a | 1d64f5f, fc7f45b | 2 | 33.3 |", md)
        self.assertIn("| juice-shop | puuttuu | malli-a | puuttuu | 1 |", md)
        self.assertNotIn(self.C1, md)  # vain lyhyet commitit
        rc, out = self.cli("--json")
        self.assertEqual(rc, 0)
        k = json.loads(out)["kooste"]
        self.assertEqual([(r["kohde_versio"], r["koneisto_commit"]) for r in k],
                         [("19.2.1", "fc7f45b"), ("20.5.0", "1d64f5f, fc7f45b"), ("puuttuu", "puuttuu")])

    def test_osalta_commit_puuttuu(self):
        self.kirjoita("a1.json", self.versioajo("20.5.0", self.C2))
        self.kirjoita("a2.json", self.versioajo("20.5.0"))
        rivit = m.kooste(m.lue_ajot(self.d)[0])
        self.assertEqual((len(rivit), rivit[0]["koneisto_commit"]), (1, "1d64f5f, puuttuu"))

    def test_null_on_puuttuva(self):
        a = ajo()
        a["kohde_versio"] = None
        a["koneisto_commit"] = None
        self.kirjoita("a.json", a)
        r = m.kooste(m.lue_ajot(self.d)[0])[0]
        self.assertEqual((r["kohde_versio"], r["koneisto_commit"]), ("puuttuu", "puuttuu"))

    def test_versiojarjestys_numeerinen(self):
        for i, v in enumerate(("20.5.0", "9.1", "20.5.0-rc1", "puuttuu")):
            self.kirjoita("a%d.json" % i, self.versioajo(None if v == "puuttuu" else v))
        self.assertEqual([r["kohde_versio"] for r in m.kooste(m.lue_ajot(self.d)[0])],
                         ["9.1", "20.5.0", "20.5.0-rc1", "puuttuu"])

    def test_kelvolliset_versiot(self):
        for v in ("20", "20.5", "20.5.0", "20.5.0-rc1", "17.0.0-beta"):
            with self.subTest(v=v):
                self.kirjoita("x.json", self.versioajo(v))
                self.assertEqual(m.lue_ajot(self.d)[0][0]["kohde_versio"], v)

    def test_vastakoe_vaara_versio(self):
        for v in ("203.0.113.5", "198.51.100.120", "v20.5.0", "20.5.0\n", "20.5.0-", "20.5.0-rc.1", "20.5.0-1",
                  "../20", "", " 20.5.0", "20..5", "12345.0", "20.5.0-" + "a" * 21, 20.5, 20, True, ["20"]):
            with self.subTest(v=v):
                self.kirjoita("x.json", self.versioajo(v))
                ajot, hylatyt = m.lue_ajot(self.d)
                self.assertEqual((ajot, hylatyt[0]["syy"]), ([], "kohde_versio ei ole versio (esim. 20.5.0)"))

    def test_vastakoe_vaara_commit(self):
        for c in ("fc7f45", "FC7F45B", "fc7f45g", "fc7f45b\n", "x" * 7, "a" * 41, "fc7f45b ", "", 1234567,
                  True, ["fc7f45b"]):
            with self.subTest(c=c):
                self.kirjoita("x.json", self.versioajo(commit=c))
                ajot, hylatyt = m.lue_ajot(self.d)
                self.assertEqual((ajot, hylatyt[0]["syy"]),
                                 ([], "koneisto_commit ei ole 7-40 heksadesimaalimerkkia"))

    def test_vaara_tiedosto_ei_kaada_muita(self):
        self.kirjoita("hyva.json", self.versioajo("20.5.0", self.C2))
        self.kirjoita("ip.json", self.versioajo("203.0.113.5"))
        self.kirjoita("commit.json", self.versioajo("20.5.0", "ei-heksa"))
        ajot, hylatyt = m.lue_ajot(self.d)
        self.assertEqual(len(ajot), 1)
        self.assertEqual(sorted(h["tiedosto"] for h in hylatyt), ["commit.json", "ip.json"])
        rc, out = self.cli()
        self.assertEqual(rc, 0)
        self.assertIn("Hylattyja ajotiedostoja: 2", out)
        self.assertNotIn("203.0.113.5", out)


class Hylkaykset(Pohja):
    def syy(self, sisalto):
        self.kirjoita("x.json", sisalto)
        ajot, hylatyt = m.lue_ajot(self.d)
        self.assertEqual(ajot, [])
        self.assertEqual(len(hylatyt), 1)
        return hylatyt[0]["syy"]

    def test_rikkinainen_json(self):
        self.assertIn("rikkinainen JSON", self.syy("{ei json"))

    def test_syva_sisakkaisyys_hylataan(self):
        # RecursionError muuttuu tiedostokohtaiseksi hylkaykseksi; muut ajot luetaan yha
        self.assertEqual(self.syy("[" * 100000), "rikkinainen JSON (RecursionError)")
        self.assertEqual(self.syy("{\"a\": " * 100000), "rikkinainen JSON (RecursionError)")
        self.kirjoita("hyva.json", ajo())
        ajot, hylatyt = m.lue_ajot(self.d)
        self.assertEqual(len(ajot), 1)
        self.assertEqual(hylatyt, [{"tiedosto": "x.json", "syy": "rikkinainen JSON (RecursionError)"}])

    def test_vaara_kenttatyyppi(self):
        for kentta, arvo in (("vuorot", "10"), ("vuorot", True), ("vuorot", 1.5), ("kesto_s", None),
                             ("kesto_s", -1), ("kustannus_usd", "0.1"), ("malli", 5), ("alkoi", "eilen"),
                             ("pisteet", [])):
            with self.subTest(kentta=kentta, arvo=arvo):
                a = ajo()
                a[kentta] = arvo
                self.syy(a)

    def test_kohde_vain_nimi(self):
        for kohde in ("203.0.113.50", "/opt/juice", "http://juice:3000", "", "a b", "juice-shop\n", "..",
                      "-x", "198.51.100.120.nip.io", "10.1"):
            with self.subTest(kohde=kohde):
                self.syy(ajo(kohde=kohde))

    def test_malli_vain_nimi(self):
        for malli in ("/opt/agentscope/x", "x:203.0.113.116:4000", "litellm:4000", "a/../b", "198.51.100.5",
                      "malli\n", "a/b/c/d", "-x"):
            with self.subTest(malli=malli):
                self.syy(ajo(malli=malli))
        for malli in ("deepseek-v3.2", "openrouter/deepseek/deepseek-v3.2", "gpt-4.1", "qwen-coder"):
            with self.subTest(malli=malli):
                self.assertEqual(len(m.lue_ajot(self._yksi(ajo(malli=malli)))[0]), 1)

    def _yksi(self, sisalto):
        for n in os.listdir(self.d):
            os.remove(os.path.join(self.d, n))
        self.kirjoita("x.json", sisalto)
        return self.d

    def test_rajat_ja_ylivuoto(self):
        for kentta, arvo in (("kesto_s", 10 ** 400), ("vuorot", 10 ** 400), ("kustannus_usd", 10 ** 400),
                             ("kesto_s", 1.7e308), ("vuorot", m.MAX_VUOROT + 1)):
            with self.subTest(kentta=kentta):
                a = ajo()
                a[kentta] = arvo
                self.syy(a)

    def test_aika_sama_kaikilla_versioilla(self):
        for alkoi in ("20261212T080000Z", "2026-W50-1", "2026-12-12", "2026-12-12T08:00:00",
                      "2026-12-12T08:00:00.5Zx", "2026-12-12T08:00:00.5+02:00"):
            with self.subTest(alkoi=alkoi):
                a = ajo()
                a["alkoi"] = alkoi
                self.syy(a)
        for alkoi in ("2026-12-12T08:00:00Z", "2026-12-12T08:00:00.500+02:00", "2026-12-12T08:00:00.123456Z"):
            a = ajo()
            a["alkoi"] = alkoi
            self.assertEqual(len(m.lue_ajot(self._yksi(a))[0]), 1)

    def test_symlinkkihakemisto(self):
        self.kirjoita("a.json", ajo())
        with tempfile.TemporaryDirectory() as muu:
            linkki = os.path.join(muu, "linkki")
            os.symlink(self.d, linkki)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = m.main([linkki])
        self.assertEqual((rc, out.getvalue().strip()), (2, "virhe: hakemisto on symlinkki, ei seurata"))

    def test_pisteet_kasin_muokattu(self):
        p = pisteet()
        p["uudet_osuus_prosentti"] = 99.0
        self.assertIn("ei tasmaa", self.syy(ajo(p=p)))
        p = pisteet()
        p["uudet_ratkaisut"] = 7
        self.syy(ajo(p=p))
        self.syy(ajo(p={"tila": "hylatty", "syy": "x"}))

    def test_tyhja_hakemisto(self):
        self.assertEqual(m.lue_ajot(self.d), ([], []))
        rc, out = self.cli()
        self.assertEqual(rc, 2)
        rc, out = self.cli("--json")
        self.assertEqual((rc, json.loads(out)["tila"]), (2, "ei-ajoja"))

    def test_vain_hylattyja_rc2(self):
        self.kirjoita("x.json", "rikki")
        self.assertEqual(self.cli()[0], 2)

    def test_symlinkkia_ei_seurata(self):
        with tempfile.TemporaryDirectory() as muu:
            kohde = os.path.join(muu, "oikea.json")
            with open(kohde, "w", encoding="utf-8") as f:
                json.dump(ajo(), f)
            os.symlink(kohde, os.path.join(self.d, "linkki.json"))
            ajot, hylatyt = m.lue_ajot(self.d)
        self.assertEqual(ajot, [])
        self.assertEqual(hylatyt[0]["syy"], "symlinkki, ei seurata")

    def test_kokoraja(self):
        a = ajo()
        a["tayte"] = "x" * (m.MAX_TAVUT + 10)
        self.assertEqual(self.syy(a), "tiedosto on liian suuri")

    def test_hakemisto_ja_muut_tiedostot(self):
        os.mkdir(os.path.join(self.d, "ali.json"))
        self.kirjoita("muistio.txt", "ei ajo")
        self.kirjoita("a.json", ajo())
        ajot, hylatyt = m.lue_ajot(self.d)
        self.assertEqual(len(ajot), 1)
        self.assertEqual([h["syy"] for h in hylatyt], ["ei tavallinen tiedosto"])

    def test_olematon_hakemisto_vain_tyyppi(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = m.main([os.path.join(self.d, "ei-ole")])
        self.assertEqual(rc, 2)
        self.assertEqual(out.getvalue().strip(), "virhe: FileNotFoundError")

    def test_kaytto(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(m.main([]), 2)
            self.assertEqual(m.main(["a", "b"]), 2)


class Ketju(Pohja):
    def test_juice_pisteet_cli_ajotiedostoon_ja_mittaristoon(self):
        """Koko ketju aliprosesseina: juice_pisteet-CLI -> ajotiedoston pisteosa -> mittaristo-CLI."""
        with tempfile.TemporaryDirectory() as kuvat:
            e, j = os.path.join(kuvat, "ennen.json"), os.path.join(kuvat, "jalkeen.json")
            with open(e, "w", encoding="utf-8") as f:
                json.dump(ennen_kuva(), f)
            with open(j, "w", encoding="utf-8") as f:
                json.dump(jalkeen_kuva(), f)
            p = subprocess.run([sys.executable, "-m", "punainen.juice_pisteet", e, j], cwd=JUURI,
                               capture_output=True, text=True, check=True)
        self.kirjoita("ajo.json", ajo(p=json.loads(p.stdout)))
        r = subprocess.run([sys.executable, "-m", "punainen.mittaristo", self.d, "--json"], cwd=JUURI,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)
        rivi = json.loads(r.stdout)["kooste"][0]
        self.assertEqual((rivi["ratkaisut_summa"], rivi["onnistuminen_mediaani_prosentti"]), (3, 50.0))


if __name__ == "__main__":
    unittest.main()
