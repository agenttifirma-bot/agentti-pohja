"""Tavoitesidonta, kaistaosuudet, jalkimittari ja Aivon varjoarvio (A839-A841)."""
import json
import os
import random
import re
import tempfile
import unittest
from collections import Counter
from datetime import date
from pathlib import Path

from claudejono import aivo_arvio, ajuri, tavoite


def kirj(hak, nimi, teksti):
    p = Path(hak) / nimi
    p.write_text(teksti, encoding="utf-8")
    return p


class Jasennys(unittest.TestCase):
    def test_sallitut_arvot(self):
        for rivi, odotettu in (("portfolio", "portfolio"), ("TO-paikka/portfolio", "portfolio"), ("TO-paikka", "portfolio"),
                               ("ansainta", "ansainta"), ("Aivo", "aivo"), ("yllapito", "yllapito"), ("yll\u00e4pito", "yllapito"),
                               ("Yll\u00e4pito.", "yllapito")):
            self.assertEqual(tavoite.tavoite_tekstista(f"# T\nTavoite: {rivi}\n"), odotettu, rivi)

    def test_virheelliset_ovat_none(self):
        for teksti in ("ei rivia", "Tavoite: rahaa", "Tavoite:", "tavoite: aivo", "  Tavoite: aivo", "Tavoite: aivo ja muuta", "x Tavoite: aivo"):
            self.assertIsNone(tavoite.tavoite_tekstista(teksti), teksti)

    def test_pakollisuus_paivayksen_mukaan(self):
        self.assertFalse(tavoite.pakollinen("2026-11-07-01-vanha.md"))
        self.assertTrue(tavoite.pakollinen("2026-11-08-01-uusi.md"))
        self.assertTrue(tavoite.pakollinen("outo-nimi.md"))

    def test_luokittele(self):
        h = tempfile.mkdtemp()
        self.assertEqual(tavoite.luokittele(kirj(h, "2026-11-09-01-a.md", "Tavoite: Aivo\n"))[0], "aivo")
        tav, syy = tavoite.luokittele(kirj(h, "2026-11-09-02-b.md", "ei rivi\u00e4"))
        self.assertIsNone(tav)
        self.assertIn("puuttuu", syy)
        self.assertEqual(tavoite.luokittele(kirj(h, "2026-11-01-01-c.md", "ei rivi\u00e4")), ("yllapito", ""))


class SuunnitteluKehote(unittest.TestCase):
    """suunnittelu.md ei saa ohjata luomaan tehtavia, joiden Tavoite-arvon ajuri hylkaa (PR #376)."""
    POHJA = "<portfolio | ansainta | Aivo | yllapito | openclaw>"

    def setUp(self):
        self.teksti = ajuri.SUUNNITTELU.read_text(encoding="utf-8")

    def test_ascii(self):
        self.assertTrue(self.teksti.isascii())

    def test_tavoite_arvot_sallittuja(self):
        arvot = re.findall(r"Tavoite: *(<[^>]*>|[^\s`.,)]+)", self.teksti)
        self.assertTrue(arvot)
        for arvo in arvot:
            if arvo.startswith("<"):
                self.assertEqual(arvo, self.POHJA)
            else:
                self.assertIn(tavoite.normalisoi(arvo), tavoite.TAVOITTEET, arvo)

    def test_ehdota_vain_luokat_sallittuja(self):
        kohdat = re.findall(r"ehdota vain ([^.(]*?)tehtavia", self.teksti)
        self.assertTrue(kohdat)
        for kohta in kohdat:
            for sana in re.findall(r"(\w+)-(?=[\s,]|$)", kohta) + re.findall(r"(\w+)$", kohta):
                self.assertIsNotNone(tavoite.normalisoi(sana), sana)


    def test_painopiste_openclaw_eika_uusia_aivo_tehtavia(self):
        # A1274/A1279: itsesuunnittelu ehdottaa OpenClaw-, yllapito- ja koulutukitehtavia, ei uusia Aivo-tehtavia
        kohdat = re.findall(r"ehdota vain ([^.(]*?)tehtavia", self.teksti)
        self.assertTrue(any("OpenClaw" in k for k in kohdat), kohdat)
        self.assertFalse(any("Aivo" in k for k in kohdat), kohdat)
        self.assertIn("Ala ehdota uusia Aivo-tehtavia", self.teksti)
        self.assertIn("Tavoite: openclaw", self.teksti)


class Kaistat(unittest.TestCase):
    def setUp(self):
        self.h = tempfile.mkdtemp()
        self.ts = {}
        for i, t in enumerate(("portfolio", "ansainta", "aivo", "yllapito"), 1):
            self.ts[t] = kirj(self.h, f"2026-11-09-0{i}-{t}.md", f"Tavoite: {t}\n")
        self.kaikki = [(p, None) for p in self.ts.values()]

    def nimet(self, kaista, kaistoja=3, odottavat=None):
        return [p.name.split("-", 4)[-1][:-3] for p in tavoite.valitse(odottavat or self.kaikki, kaista, kaistoja)]

    def test_kaista3_vain_aivo_kun_sita_on(self):
        self.assertEqual(self.nimet(3), ["aivo"])

    def test_kaista3_ottaa_yllapitoa_eika_muuta_ilman_aivoa(self):
        self.assertEqual(self.nimet(3, odottavat=[x for x in self.kaikki if "aivo" not in x[0].name]), ["yllapito"])

    # --- A1061 (22.11.2026): kaistat 1-2 ottavat ensin Aivon, sitten yllapidon ---
    def test_kaistan_jarjestys_kaikki_kaistat_2_3_4_kaistan_tilassa(self):
        A, Y, P, N, O = tavoite.AIVO, tavoite.YLLAPITO, tavoite.PORTFOLIO, tavoite.ANSAINTA, tavoite.OPENCLAW
        odotettu = {   # A1279 (10.12.2026): OpenClaw Aivon paikalla ja sen edella kaikilla kaistamaarilla
            2: {1: (P, Y, N, O, A), 2: (N, Y, P, O, A), 3: (P, Y, N, O, A), 4: (P, Y, N, O, A)},
            3: {1: (O, A, Y, P, N), 2: (O, A, Y, P, N), 3: (O, A), 4: (P, Y, N)},
            4: {1: (O, A, Y, P, N), 2: (O, A, Y, P, N), 3: (O, A), 4: (O, A)},
        }
        for kaistoja, kaistat in odotettu.items():
            for kaista, jarj in kaistat.items():
                self.assertEqual(tavoite.kaistan_jarjestys(kaista, kaistoja, True), jarj, (kaista, kaistoja))
        # kaista 3 ilman Aivo-tehtavia: vain yllapito (ennallaan); kaista 4 nelikaistatilassa: vain Aivo
        for kaistoja in (3, 4):
            self.assertEqual(tavoite.kaistan_jarjestys(3, kaistoja, False), (Y,))
        self.assertEqual(tavoite.kaistan_jarjestys(4, 4, False), (O, A))

    def test_kaistat_1_2_aivo_ensin_sitten_yllapito_kolmen_ja_neljan_kaistan_tilassa(self):
        for kaistoja in (3, 4):
            for k in (1, 2):
                self.assertEqual(self.nimet(k, kaistoja=kaistoja), ["aivo", "yllapito", "portfolio", "ansainta"], (k, kaistoja))

    def test_kaista1_ilman_aivoa_yllapito_ennen_portfoliota(self):
        ilman = [x for x in self.kaikki if "aivo" not in x[0].name]
        self.assertEqual(self.nimet(1, odottavat=ilman), ["yllapito", "portfolio", "ansainta"])

    def test_kaista1_vanhin_aivo_ensin_useasta(self):
        a2 = kirj(self.h, "2026-11-09-05-aivo.md", "Tavoite: Aivo\n")
        odott = [(self.ts["portfolio"], None), (self.ts["aivo"], None), (a2, None), (self.ts["yllapito"], None)]
        v = tavoite.valitse(odott, 1, 3)
        self.assertEqual(v[:2], [self.ts["aivo"], a2])
        self.assertEqual(v[2], self.ts["yllapito"])

    # --- kaista 4 (A991): vain Aivo ---
    def test_kaista4_ottaa_vain_aivoa(self):
        self.assertEqual(self.nimet(4, kaistoja=4), ["aivo"])

    def test_kaista4_tyhja_aivojono_ei_ota_mitaan(self):
        ilman = [x for x in self.kaikki if "aivo" not in x[0].name]
        self.assertEqual(self.nimet(4, kaistoja=4, odottavat=ilman), [])

    def test_kaistat_1_3_ennallaan_nelja_kaistaa(self):
        for k in (1, 2, 3):
            self.assertEqual(self.nimet(k, kaistoja=4), self.nimet(k, kaistoja=3), k)
        self.assertEqual(self.nimet(3, kaistoja=4), ["aivo"])
        ilman = [x for x in self.kaikki if "aivo" not in x[0].name]
        self.assertEqual(self.nimet(3, kaistoja=4, odottavat=ilman), ["yllapito"])

    def test_kaista4_ei_otakiinnitettya_ei_aivoa_ja_muut_saavat_sen(self):
        pin = [(self.ts["portfolio"], 4), (self.ts["aivo"], 4)]
        self.assertEqual(self.nimet(4, kaistoja=4, odottavat=pin), ["aivo"])
        self.assertEqual(self.nimet(1, kaistoja=4, odottavat=pin), ["portfolio"])   # kiinnitys puretaan: ei jaa ilman ottajaa

    def test_alle_neljan_kaistan_tilassa_kaista4_ei_ole_aivokaista(self):
        # kaistoja=3: kaistan 4 jarjestys on vanha oletus (kaytannossa ei ole kaistaa 4, tarkista_kaista hylkaa sen)
        self.assertNotEqual(self.nimet(4, kaistoja=3), ["aivo"])

    def test_alle_kolme_kaistaa_ei_aivo_rajausta(self):
        self.assertIn("aivo", self.nimet(1, kaistoja=2))
        self.assertIn("aivo", self.nimet(1, kaistoja=1))

    def test_kiinnitys_ylittaa_osuuden(self):
        pin = [(self.ts["portfolio"], 3)]
        self.assertEqual(self.nimet(3, odottavat=pin), ["portfolio"])
        self.assertEqual(self.nimet(1, odottavat=pin), [])

    def test_kiinnitys_ohittaa_aivo_ensin_jarjestyksen(self):
        odott = [(self.ts["portfolio"], 1), (self.ts["aivo"], None), (self.ts["ansainta"], 2), (self.ts["yllapito"], None)]
        for kaistoja in (3, 4):
            self.assertEqual(self.nimet(1, kaistoja=kaistoja, odottavat=odott), ["portfolio", "aivo", "yllapito"])
            self.assertEqual(self.nimet(2, kaistoja=kaistoja, odottavat=odott), ["ansainta", "aivo", "yllapito"])

    def test_ilman_tavoitetta_ohitetaan_ja_kirjataan(self):
        p = kirj(self.h, "2026-11-09-09-ei-tavoitetta.md", "# T")
        ohit = []
        v = tavoite.valitse([(p, None)], 1, 3, ohitettu=lambda q, s: ohit.append(q.name))
        self.assertEqual(v, [])
        self.assertEqual(ohit, [p.name])

    def test_hylkays_kirjataan_kerran(self):
        t = tempfile.mkdtemp()
        self.assertTrue(tavoite.kirjaa_hylkays(t, "a.md", "syy"))
        self.assertFalse(tavoite.kirjaa_hylkays(t, "a.md", "syy"))
        self.assertEqual(len((Path(t) / tavoite.HYLKAYSLOKI).read_text().splitlines()), 1)


class OpenClaw(unittest.TestCase):
    """A1274/A1279 (Tony 10.12.2026: "Kaikki jutut Openclawiin"): tavoitearvo openclaw ja kaistajarjestys."""

    def setUp(self):
        self.h = tempfile.mkdtemp()
        self.ts = {}
        for i, t in enumerate(("portfolio", "ansainta", "aivo", "yllapito", "openclaw"), 1):
            self.ts[t] = kirj(self.h, f"2026-12-10-0{i}-{t}.md", f"Tavoite: {t}\n")
        self.kaikki = [(p, None) for p in self.ts.values()]

    def nimet(self, kaista, kaistoja, odottavat=None):
        return [p.name.split("-", 4)[-1][:-3] for p in tavoite.valitse(self.kaikki if odottavat is None else odottavat, kaista, kaistoja)]

    def test_arvot_hyvaksytaan(self):
        for rivi in ("openclaw", "OpenClaw", "OpenClaw-koe", "openclaw koe", "OPENCLAW."):
            self.assertEqual(tavoite.tavoite_tekstista(f"# T\nTavoite: {rivi}\n"), "openclaw", rivi)
            self.assertEqual(tavoite.hylkaysperuste(f"Tavoite: {rivi}\n"), "", rivi)
        self.assertIn(tavoite.OPENCLAW, tavoite.TAVOITTEET)
        self.assertEqual(tavoite.NAYTTONIMI[tavoite.OPENCLAW], "OpenClaw")

    def test_vaarat_muodot_hylataan(self):
        for rivi in ("open claw", "openclaw-x", "OpenClaw ja Aivo", "claw"):
            self.assertIsNone(tavoite.tavoite_tekstista(f"Tavoite: {rivi}\n"), rivi)

    def test_hylkaysperuste_luettelee_openclawn(self):
        for teksti in ("ei rivia", "Tavoite: rahaa\n"):
            self.assertIn("openclaw", tavoite.hylkaysperuste(teksti))

    def test_luokittele_uusi_tehtava(self):
        self.assertEqual(tavoite.luokittele(self.ts["openclaw"]), ("openclaw", ""))

    def test_openclaw_ennen_aivoa_kaikilla_kaistamaarilla(self):
        for kaistoja in (1, 2, 3, 4):
            for kaista in range(1, kaistoja + 1):
                n = self.nimet(kaista, kaistoja)
                self.assertIn("openclaw", n, (kaista, kaistoja))
                self.assertLess(n.index("openclaw"), n.index("aivo"), (kaista, kaistoja))

    def test_kaistat_1_2_openclaw_ensin(self):
        for kaistoja in (3, 4):
            for k in (1, 2):
                self.assertEqual(self.nimet(k, kaistoja), ["openclaw", "aivo", "yllapito", "portfolio", "ansainta"], (k, kaistoja))

    def test_kaistat_3_4_ottavat_openclawn_ilman_aivoa(self):
        ilman_aivoa = [x for x in self.kaikki if "aivo" not in x[0].name]
        self.assertEqual(self.nimet(3, 3, ilman_aivoa), ["openclaw"])
        self.assertEqual(self.nimet(3, 4, ilman_aivoa), ["openclaw"])
        self.assertEqual(self.nimet(4, 4, ilman_aivoa), ["openclaw"])
        self.assertEqual(self.nimet(4, 4), ["openclaw", "aivo"])

    def test_kaista3_yllapito_kun_ei_openclawta_eika_aivoa(self):
        muut = [x for x in self.kaikki if "aivo" not in x[0].name and "openclaw" not in x[0].name]
        self.assertEqual(self.nimet(3, 3, muut), ["yllapito"])
        self.assertEqual(self.nimet(4, 4, muut), [])

    def test_kaistalle4_kiinnitetty_openclaw_pysyy_kaistalla4(self):
        pin = [(self.ts["openclaw"], 4), (self.ts["portfolio"], 4)]
        self.assertEqual(self.nimet(4, 4, pin), ["openclaw"])
        self.assertEqual(self.nimet(1, 4, pin), ["portfolio"])

    def test_alle_kolme_kaistaa_openclaw_aivon_paikalla(self):
        self.assertEqual(self.nimet(1, 2), ["portfolio", "yllapito", "ansainta", "openclaw", "aivo"])
        self.assertEqual(self.nimet(2, 2), ["ansainta", "yllapito", "portfolio", "openclaw", "aivo"])

    def test_aivo_opus_saanto_sailyy_openclaw_noudattaa_malli_rivia(self):
        from claudejono import malli
        self.assertEqual(malli.valitse("x.md", "Tavoite: Aivo\nMalli: sonnet\n").lahde, "aivo-opus")
        self.assertNotEqual(malli.valitse("x.md", "Tavoite: openclaw\nMalli: sonnet\n").lahde, "aivo-opus")

    def test_ajurin_viestit_luettelevat_openclawn(self):
        self.assertIn("openclaw", ajuri.AIVO_KEHOTE)
        self.assertIn("openclaw", tavoite.SALLITUT_RIVI)

    def test_hylkaystulos_korjausohje_luettelee_openclawn(self):
        repo = Path(tempfile.mkdtemp()) / "docs"
        teht = repo / "claude-jono" / "tehtavat"
        teht.mkdir(parents=True)
        (repo / "claude-jono" / "tulokset").mkdir()
        p = kirj(teht, "2026-12-10-01-x.md", "Tavoite: rahaa\n")
        ajuri.kirjaa_hylkaystulos(repo, repo.parent, p, tavoite.hylkaysperuste("Tavoite: rahaa\n"), [])
        teksti = (repo / "claude-jono" / "tulokset" / p.name).read_text(encoding="utf-8")
        self.assertIn("Tavoite: " + tavoite.SALLITUT_RIVI, teksti)


class AjuriValinta(unittest.TestCase):
    def test_varaa_seuraava_kunnioittaa_kaistaa_ja_ohittaa_tavoitteettoman(self):
        repo = Path(tempfile.mkdtemp()) / "docs"
        teht = repo / "claude-jono" / "tehtavat"
        teht.mkdir(parents=True)
        kirj(teht, "2026-11-09-01-ei-tavoitetta.md", "# T")
        kirj(teht, "2026-11-09-02-aivo-asia.md", "Tavoite: Aivo\n")
        kirj(teht, "2026-11-09-03-portfolio-asia.md", "Tavoite: portfolio\n")
        tila = repo.parent
        self.assertEqual(ajuri.varaa_seuraava(repo, tila, 3).name, "2026-11-09-02-aivo-asia.md")
        self.assertEqual(ajuri.varaa_seuraava(repo, tila, 1).name, "2026-11-09-03-portfolio-asia.md")
        self.assertIsNone(ajuri.varaa_seuraava(repo, tila, 2))   # jaljella vain tavoitteeton
        self.assertEqual(ajuri.avoimet_tehtavat(repo, tila), 0)   # varatut + tavoitteeton pois laskusta
        self.assertTrue((tila / tavoite.HYLKAYSLOKI).is_file())


class Jalkimittari(unittest.TestCase):
    def test_laskee_tavoitteittain(self):
        repo = Path(tempfile.mkdtemp())
        t, r = repo / "claude-jono" / "tehtavat", repo / "claude-jono" / "tulokset"
        t.mkdir(parents=True)
        r.mkdir()
        for nimi, tav, tulos in (("2026-11-09-01-a.md", "Aivo", "PR https://github.com/o/x/pull/5"),
                                 ("2026-11-09-02-b.md", "Aivo", "ei PR:aa"),
                                 ("2026-11-09-03-c.md", "ansainta", "https://github.com/o/y/pull/7 ja https://github.com/o/y/pull/8")):
            kirj(t, nimi, f"Tavoite: {tav}\n")
            kirj(r, nimi, tulos)
        kirj(t, "2026-11-09-04-d.md", "ei tavoitetta")   # ei tulosta -> ei lasketa
        m = tavoite.jalkimittari(repo, {"o/x#5", "o/y#8"}, date(2026, 11, 1))
        self.assertEqual((m["aivo"]["tehtavia"], m["aivo"]["pr"], m["aivo"]["yhdistetty"]), (2, 1, 1))
        self.assertEqual((m["ansainta"]["tehtavia"], m["ansainta"]["pr"], m["ansainta"]["yhdistetty"]), (1, 1, 1))
        self.assertEqual(tavoite.pr_avaimet(repo), {"o/x#5", "o/y#7", "o/y#8"})
        self.assertIn("ei tietoa", tavoite.jalkimittari_teksti(m, False))
        self.assertNotIn("ei tietoa", tavoite.jalkimittari_teksti(m, True))

    def test_haku_virhe_antaa_none(self):
        def rikki(osoite):
            raise OSError("verkko")
        self.assertIsNone(tavoite.yhdistetyt_haku({"o/x#1"}, rikki))
        self.assertEqual(tavoite.yhdistetyt_haku({"o/x#1", "o/x#2"}, lambda o: {"merged_at": "x"} if o.endswith("/1") else {"merged_at": None}), {"o/x#1"})


class AivoArvio(unittest.TestCase):
    def setUp(self):
        self.tila = tempfile.mkdtemp()
        self.t = kirj(self.tila, "2026-11-09-01-a.md", "# tehtava")

    def test_ei_arvioijaa_ei_kirjausta(self):
        self.assertFalse(aivo_arvio.arvioi_varjossa(self.tila, self.t, None))
        self.assertEqual(aivo_arvio.arviot(self.tila), {})

    def test_kirjaa_kerran_ja_virhe_ei_kaada(self):
        self.assertTrue(aivo_arvio.arvioi_varjossa(self.tila, self.t, lambda s: (True, "oleellinen")))
        self.assertFalse(aivo_arvio.arvioi_varjossa(self.tila, self.t, lambda s: (False, "toinen")))
        self.assertEqual(aivo_arvio.arviot(self.tila)[self.t.name]["syy"], "oleellinen")
        u = kirj(self.tila, "2026-11-09-02-b.md", "x")

        def rikki(s):
            raise RuntimeError("salainen")
        self.assertFalse(aivo_arvio.arvioi_varjossa(self.tila, u, rikki))
        self.assertFalse(aivo_arvio.arvioi_varjossa(self.tila, u, lambda s: ("kylla", "x")))   # ei bool

    def test_otos_osuma_ja_viikkoosio(self):
        for i in range(8):
            aivo_arvio.kirjaa_arvio(self.tila, f"t{i}.md", i % 2 == 0, "syy")
        o = aivo_arvio.otos(self.tila, 5, random.Random(1))
        self.assertEqual(len(o), 5)
        aivo_arvio.tarkista(self.tila, "t0.md", True)    # osuma
        aivo_arvio.tarkista(self.tila, "t1.md", True)    # ohi (Aivo sanoi ei)
        self.assertEqual(aivo_arvio.osuma(self.tila), (2, 1, 50.0, 8))
        self.assertNotIn("t0.md", [k for k, _ in aivo_arvio.otos(self.tila, 8)])
        self.assertIn("50.0 %", aivo_arvio.viikkoosio(self.tila))
        with self.assertRaises(KeyError):
            aivo_arvio.tarkista(self.tila, "tuntematon.md", True)

    def test_aja_ei_estyy_arviosta(self):
        # ajuri.aja kutsuu arvioijaa, mutta kaatuva arvioija ei esta ajoa: kutsu on aivo_arvio.arvioi_varjossa (poikkeus nielty)
        self.assertFalse(aivo_arvio.arvioi_varjossa(self.tila, Path(self.tila) / "puuttuu.md", lambda s: (True, "x")))


class AivoTurva(unittest.TestCase):
    """#288 tarkastajan loydokset: ymparisto, virhejarjestys, kayton kirjaus."""

    class R:
        def __init__(self, rc, out):
            self.returncode, self.stdout, self.stderr = rc, out, ""

    def test_ymparisto_on_allowlist_eika_valita_salaisuutta(self):
        env = {"PATH": "/usr/bin", "HOME": "/h", "LANG": "C", "SALAINEN_X": "arvo", "CLAUDEJONO_LITELLM_AVAIN": "a",
               "GIT_SSH_COMMAND": "x", "CLAUDE_CONFIG_DIR": "/c", "CLAUDE_MUU": "y"}
        _, alaenv, _ = ajuri.aivo_komento(env)
        self.assertEqual(alaenv, {"PATH": "/usr/bin", "HOME": "/h", "LANG": "C", "CLAUDE_CONFIG_DIR": "/c"})
        self.assertNotIn("SALAINEN_X", alaenv)

    def test_ymparisto_kayttajatilassa_ei_valita_salaisuutta(self):
        _, alaenv, _ = ajuri.aivo_komento({"CLAUDEJONO_KAYTTAJA": "claudejono", "SALAINEN_X": "arvo"})
        self.assertNotIn("SALAINEN_X", alaenv)

    def _arvioi(self, rc, out):
        return ajuri.aivo_arvioija({}, suorita=lambda *a, **k: self.R(rc, out))("teksti")

    def test_tyhja_stdout_on_jonovirhe(self):
        for rc in (0, 1):
            with self.assertRaises(ajuri.JonoVirhe):
                self._arvioi(rc, "")

    def test_returncode_tarkistetaan_ennen_jsonia(self):
        with self.assertRaises(ajuri.JonoVirhe) as e:
            self._arvioi(2, "ei jsonia")
        self.assertIn("paluukoodi 2", str(e.exception))

    def test_ei_json_tuloste_ja_rikkinainen_vastaus_ovat_jonovirhe(self):
        for out in ("roskaa", json.dumps({"result": "{rikki"}), json.dumps({"result": "ei oliota"})):
            with self.assertRaises(ajuri.JonoVirhe):
                self._arvioi(0, out)

    def test_hyva_vastaus_kay(self):
        out = json.dumps({"is_error": False, "result": '{"kylla": true, "syy": "ok"}'})
        self.assertEqual(self._arvioi(0, out), (True, "ok"))

    def test_kaytto_kirjataan_onnistumisesta_ja_virheesta(self):
        tila = tempfile.mkdtemp()
        t = kirj(tila, "a.md", "x")

        def rikki(s):
            raise RuntimeError("x")
        self.assertTrue(aivo_arvio.arvioi_varjossa(tila, t, lambda s: (True, "ok")))
        self.assertFalse(aivo_arvio.arvioi_varjossa(tila, kirj(tila, "b.md", "x"), rikki))
        n, ok, kesto = aivo_arvio.kaytto(tila)
        self.assertEqual((n, ok), (2, 1))
        self.assertGreaterEqual(kesto, 0)
        self.assertIn("2 arviointiajoa (1 onnistui)", aivo_arvio.viikkoosio(tila))

    def test_ei_paivarajaa(self):
        tila = tempfile.mkdtemp()
        for i in range(350):
            aivo_arvio.arvioi_varjossa(tila, kirj(tila, f"t{i}.md", "x"), lambda s: (True, "ok"))
        self.assertEqual(aivo_arvio.kaytto(tila)[0], 350)


class AivoKytkenta(unittest.TestCase):
    """Vika 10.11.2026 (#251): main() ei antanut aja():lle arvioijaa, joten varjotila ei kaynnistynyt koskaan."""

    def test_main_kytkee_arvioijan_aja_funktiolle(self):
        from unittest import mock
        from claudejono import ajuri
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d) / "docs"
            repo.mkdir()
            with mock.patch.dict("os.environ", {"CLAUDEJONO_REPO": str(repo), "CLAUDEJONO_TYOHAK": d, "CLAUDEJONO_KAISTOJA": "1",
                                                "CLAUDEJONO_AIVO_VARJOARVIO": "1"}), \
                 mock.patch.object(ajuri, "aja", return_value="ok") as aja_mock:
                self.assertEqual(ajuri.main(["ajo"]), 0)
            arvioija = aja_mock.call_args.kwargs.get("aivo_arvioija")
            self.assertTrue(callable(arvioija))

    def test_main_ei_kytke_arvioijaa_ilman_kytkinta(self):
        """Aivo on tauolla: ilman CLAUDEJONO_AIVO_VARJOARVIO=1 ajuri ei tee varjoarvion Opus-kutsua."""
        from unittest import mock
        from claudejono import ajuri
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d) / "docs"
            repo.mkdir()
            ymp = {"CLAUDEJONO_REPO": str(repo), "CLAUDEJONO_TYOHAK": d, "CLAUDEJONO_KAISTOJA": "1"}
            with mock.patch.dict("os.environ", ymp), mock.patch.object(ajuri, "aja", return_value="ok") as aja_mock:
                os.environ.pop("CLAUDEJONO_AIVO_VARJOARVIO", None)
                self.assertEqual(ajuri.main(["ajo"]), 0)
            self.assertIsNone(aja_mock.call_args.kwargs.get("aivo_arvioija"))

    def _vastaus(self, result, koodi=0):
        from types import SimpleNamespace
        return SimpleNamespace(stdout=json.dumps({"result": result, "subtype": "success"}), returncode=koodi)

    def test_arvioija_kutsuu_claudea_ilman_tyokaluja_ja_tulkitsee_vastauksen(self):
        from claudejono import ajuri
        kutsut = []

        def suorita(kom, **kw):
            kutsut.append((kom, kw))
            return self._vastaus('{"kylla": true, "syy": "tukee portfoliota"}')
        arvioi = ajuri.aivo_arvioija({"CLAUDEJONO_CLAUDE": "claude"}, suorita)
        self.assertEqual(arvioi("# tehtava"), (True, "tukee portfoliota"))
        kom, kw = kutsut[0]
        self.assertEqual(kom[kom.index("--tools") + 1], "")      # ei tyokaluja
        self.assertEqual(kom[kom.index("--model") + 1], "opus")  # Clauden tyokalutila (A952), ei OpenRouter/LiteLLM
        self.assertNotIn("LITELLM", " ".join(kw["env"]))
        self.assertIn("# tehtava", kw["input"])

    def test_arvioija_virheet_nostetaan_ja_varjotila_nielee_ne(self):
        from claudejono import ajuri
        tila = tempfile.mkdtemp()
        t = kirj(tila, "2026-11-10-01-a.md", "# tehtava")
        for result, koodi in (("ei jsonia", 0), ('{"kylla": "joo"}', 0), ('{"kylla": true}', 1)):
            arvioi = ajuri.aivo_arvioija({}, lambda kom, r=result, k=koodi, **kw: self._vastaus(r, k))
            with self.assertRaises(ajuri.JonoVirhe):
                arvioi("x")
            self.assertFalse(aivo_arvio.arvioi_varjossa(tila, t, arvioi))
        self.assertEqual(aivo_arvio.arviot(tila), {})
        ok = ajuri.aivo_arvioija({}, lambda kom, **kw: self._vastaus('{"kylla": false, "syy": "ei"}'))
        self.assertTrue(aivo_arvio.arvioi_varjossa(tila, t, ok))
        self.assertEqual(aivo_arvio.arviot(tila)[t.name]["kylla"], False)

    def test_systemd_malli_nelja_kaistaa(self):
        teksti = (Path(__file__).parent / "systemd" / "claude-jono@.service.mall").read_text()
        self.assertIn("Environment=CLAUDEJONO_KAISTOJA=4", teksti)


if __name__ == "__main__":
    unittest.main()
