"""Testit aivo/agentti/malli.py:lle (mallikytkenta ja roolit). Korvikemalli: feikkikuljetin, ei verkkoa, ei oikeita avaimia."""
import inspect
import json
import os
import socket
import tempfile
import unittest
import urllib.error
from datetime import datetime
from pathlib import Path
from unittest import mock

from aivo import askelviite, koneprofiili, openrouter_kulut as ok, yksityinen_or
from aivo.agentti import malli as am

MALLI = "meta-llama/llama-3.3-70b-instruct"
MALLI2 = "qwen/qwen3-235b-a22b-2507"
AVAIN = "sk-testi-" + "y" * 30          # keksitty, ei oikea avain
NYT = datetime(2026, 11, 23, 12, 0, tzinfo=ok.TZ)
LOPPU = '[[TYOKALU {"nimi": "valmis", "arg": {"raportti": "Kirjoitin tiedoston tulos.md."}}]]'
KIRJOITA = '[[TYOKALU {"nimi": "kirjoita", "arg": {"polku": "tulos.md", "sisalto": "hei"}}]]'
AJO_LISAT = {"suunnittelija": am.SUUNNITTELIJA_AJO_LISA, "tekija": am.TEKIJA_AJO_LISA,
             "tarkastaja": am.TARKASTAJA_AJO_LISA}


def _rooli(runko):
    eka = runko["messages"][0]["content"]
    for rooli, kehote in (("suunnittelija", am.SUUNNITTELIJA_KEHOTE), ("tekija", am.TEKIJA_KEHOTE),
                          ("tarkastaja", am.TARKASTAJA_KEHOTE)):
        if eka in (kehote, kehote + AJO_LISAT[rooli]) or (rooli == "tekija" and eka.startswith(kehote + AJO_LISAT[rooli])):
            return rooli
    raise AssertionError("tuntematon kehote")


class Vastaus:
    def __init__(self, data):
        self._data = json.dumps(data).encode()

    def read(self, n=-1):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Pohja(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.d = Path(self._t.name)
        self.avain = self.d / "avain"
        self.avain.write_text(AVAIN + "\n")
        os.chmod(self.avain, 0o600)
        self.kulut = self.d / "kulut"
        self.kulut.mkdir(mode=0o700)
        self.tyo = self.d / "tyo"
        self.tyo.mkdir(mode=0o700)
        self.rungot = []           # (rooli, runko)
        self.vastaukset = {"suunnittelija": ["1. Kirjoita tulos.md. Valmis kun tiedosto on olemassa."],
                           "tekija": [KIRJOITA, LOPPU], "tarkastaja": ["ARVIO: hyvaksytty\nRaportti vastaa lokia."]}
        self.kulu_usd = 0.001
        self.aika = [0.0]
        self.askel_s = 0.0
        # ei verkkoa: mika tahansa socket-yritys kaataa testin
        estin = mock.patch.object(socket, "socket", side_effect=AssertionError("verkko kielletty testeissa"))
        estin.start()
        self.addCleanup(estin.stop)

    def avaa(self, pyynto, timeout=None):
        runko = json.loads(pyynto.data)
        rooli = _rooli(runko)
        self.rungot.append((rooli, runko))
        self.aika[0] += self.askel_s
        jono = self.vastaukset[rooli]
        teksti = jono.pop(0) if len(jono) > 1 else jono[0]
        return Vastaus({"choices": [{"message": {"content": teksti}}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": self.kulu_usd}})

    def aja(self, roolit=MALLI, **kw):
        arg = dict(avain_tiedosto=str(self.avain), kulutila=str(self.kulut), avaa=self.avaa, nyt=lambda: NYT,
                   kello=lambda: self.aika[0])
        arg.update(kw)
        return am.aja("Kirjoita tiedosto tulos.md.", str(self.tyo), roolit, **arg)

    def kulurivit(self):
        p = self.kulut / ok.KULUT
        return [json.loads(r) for r in p.read_text().splitlines()] if p.exists() else []

    def roolit(self):
        return [r for r, _ in self.rungot]


class KulkuTesti(Pohja):
    def test_roolit_oikeassa_jarjestyksessa_ja_valmis(self):
        t = self.aja()
        self.assertEqual((t.tila, t.syy), (am.VALMIS, ""))
        self.assertEqual(self.roolit(), ["suunnittelija", "tekija", "tekija", "tarkastaja"])
        self.assertEqual(t.kutsuja, 4)
        self.assertEqual(t.tarkastus["arvio"], am.HYVAKSYTTY)
        self.assertEqual((self.tyo / "tulos.md").read_text(), "hei")
        self.assertIn("Kirjoita tulos.md", (self.tyo / am.SUUNNITELMA_TIEDOSTO).read_text())

    def test_jokainen_runko_zdr_ja_yksityinen_malli(self):
        self.aja(roolit={"suunnittelija": MALLI2, "tekija": MALLI, "tarkastaja": MALLI2})
        self.assertEqual([r["model"] for _, r in self.rungot], [MALLI2, MALLI, MALLI, MALLI2])
        for _, runko in self.rungot:
            self.assertIs(runko["provider"]["zdr"], True)
            self.assertEqual(runko["provider"]["data_collection"], "deny")

    def test_kutsut_kulkevat_kulut_kutsun_kautta_lipulla(self):
        with mock.patch.object(ok, "kutsu", wraps=ok.kutsu) as m:
            self.aja()
        self.assertEqual(m.call_count, 4)
        for c in m.call_args_list:
            self.assertIs(c.kwargs["yksityinen_chat"], True)

    def test_kulut_kirjataan_yhteiseen_kirjanpitoon_roolin_tunnisteella(self):
        t = self.aja()
        toteutuneet = [r for r in self.kulurivit() if not r.get("varaus")]
        self.assertEqual([r["tehtava"] for r in toteutuneet],
                         ["aivo-agentti:suunnittelija", "aivo-agentti:tekija", "aivo-agentti:tekija",
                          "aivo-agentti:tarkastaja"])
        self.assertAlmostEqual(t.kulu_eur, float(ok.USD_EUR) * 0.004, places=6)
        self.assertFalse(t.kulu_tuntematon)

    def test_oletuskulutila_on_yhteinen_kirjanpito(self):
        self.assertIsNone(inspect.signature(am.aja).parameters["kulutila"].default)

    def test_korjauskierros_kerran(self):
        self.vastaukset["tarkastaja"] = ["ARVIO: korjattava\nLisaa otsikko.", "ARVIO: hyvaksytty\nOk."]
        self.vastaukset["tekija"] = [KIRJOITA, LOPPU, KIRJOITA, LOPPU]
        t = self.aja()
        self.assertEqual(t.tila, am.VALMIS)
        self.assertEqual(self.roolit(), ["suunnittelija", "tekija", "tekija", "tarkastaja", "tekija", "tekija",
                                         "tarkastaja"])
        korjaus = self.rungot[4][1]["messages"][1]["content"]
        self.assertIn("Lisaa otsikko.", korjaus)

    def test_toinen_korjattava_ei_anna_toista_korjauskierrosta(self):
        self.vastaukset["tarkastaja"] = ["ARVIO: korjattava\nEi viela."]
        t = self.aja()
        self.assertEqual((t.tila, t.syy), (am.KESKEN, "tarkastaja: korjattava"))
        self.assertEqual(self.roolit().count("tarkastaja"), 2)

    def test_hylatty_ja_muodoton_arvio_eivat_ole_valmis(self):
        for teksti in ("ARVIO: hylatty\nVaitteet puuttuvat lokista.", "Hyvalta nayttaa!"):
            with self.subTest(teksti=teksti):
                self.vastaukset["tarkastaja"] = [teksti]
                self.vastaukset["tekija"] = [KIRJOITA, LOPPU]
                t = self.aja()
                self.assertEqual((t.tila, t.syy), (am.KESKEN, "tarkastaja: hylatty"))

    def test_tarkastaja_saa_lokin_ja_tiedostolistan(self):
        self.aja()
        viesti = [r for rooli, r in self.rungot if rooli == "tarkastaja"][0]["messages"][1]["content"]
        self.assertIn("kirjoita ok", viesti)
        self.assertIn("f tulos.md 3", viesti)
        self.assertIn("Kirjoitin tiedoston tulos.md.", viesti)

    def test_tulos_on_json_eika_sisalla_avainta(self):
        d = self.aja().sanakirja()
        teksti = json.dumps(d)
        self.assertNotIn(AVAIN, teksti)
        self.assertEqual(d["rajat"], {"askelraja": 30, "tekija_askelraja": 24, "korjaus_askelraja": 6,
                                      "aikaraja_s": 1200})
        self.assertEqual(d["mallit"], {"suunnittelija": MALLI, "tekija": MALLI, "tarkastaja": MALLI})
        self.assertEqual(d["askelia"], 2)


class KattoTesti(Pohja):
    def _tayta_katto(self):
        rivi = {"aika": NYT.isoformat(), "malli": MALLI, "tehtava": "aivo-yksityinen", "usd": 11.0}
        (self.kulut / ok.KULUT).write_text(json.dumps(rivi) + "\n")

    def test_tysi_katto_estaa_ennen_ensimmaista_kutsua(self):
        self._tayta_katto()
        t = self.aja()
        self.assertEqual((t.tila, t.syy), (am.KESKEYTETTY, am.KATTO_SYY))
        self.assertEqual(self.rungot, [])

    def test_katto_tayttyy_kesken_tekijan_silmukan(self):
        self.vastaukset["tekija"] = [KIRJOITA]
        self.kulu_usd = 4.0             # 4 USD * 0.92 = 3.68 EUR per kutsu -> katto (10 EUR) taynna 3 kutsun jalkeen
        t = self.aja()
        self.assertEqual((t.tila, t.syy), (am.KESKEYTETTY, am.KATTO_SYY))
        self.assertEqual(self.roolit(), ["suunnittelija", "tekija", "tekija"])
        self.assertEqual(t.kutsuja, 4)       # neljas yritys estettiin ennen lahetysta

    def test_katon_arvoa_ei_ole_tassa_moduulissa(self):
        lahde = Path(am.__file__).read_text(encoding="utf-8")
        self.assertNotIn("PAIVAKATTO", lahde)
        self.assertNotIn("katto", "".join(inspect.signature(am.aja).parameters).lower())


class RajaTesti(Pohja):
    def test_vakiot(self):
        self.assertEqual((am.ASKELRAJA, am.TEKIJA_ASKELRAJA, am.KORJAUS_ASKELRAJA, am.AIKARAJA_S), (30, 24, 6, 1200))
        lahde = Path(am.__file__).read_text(encoding="utf-8")
        self.assertNotIn("environ", lahde)
        self.assertNotIn("getenv", lahde)
        self.assertFalse([p for p in inspect.signature(am.aja).parameters if "raja" in p.lower()])

    def test_tekijan_askelraja(self):
        self.vastaukset["tekija"] = ["ei lohkoa"]
        t = self.aja()
        self.assertEqual((t.tila, t.syy), (am.KESKEYTETTY, "askelraja"))
        self.assertEqual(self.roolit().count("tekija"), am.TEKIJA_ASKELRAJA)
        self.assertEqual(t.kutsuja, 1 + am.TEKIJA_ASKELRAJA)

    def test_kokonaisaskelraja_rajaa_korjauskierroksen(self):
        # 1 + 24 + 1 = 26 kutsua; korjaukselle jaa 30 - 26 - 1 = 3 (ei 6), ja viimeinen kutsu jaa tarkastajalle
        self.vastaukset["tekija"] = ["ei lohkoa"] * 23 + [LOPPU, "ei lohkoa"]
        self.vastaukset["tarkastaja"] = ["ARVIO: korjattava\nx"]
        t = self.aja()
        self.assertEqual((t.tila, t.syy), (am.KESKEYTETTY, "askelraja"))
        self.assertLessEqual(t.kutsuja, am.ASKELRAJA)
        self.assertEqual(self.roolit().count("tekija"), 24 + 3)

    def test_korjauskierroksen_askelraja(self):
        self.vastaukset["tekija"] = [KIRJOITA, LOPPU, "ei lohkoa"]
        self.vastaukset["tarkastaja"] = ["ARVIO: korjattava\nx"]
        t = self.aja()
        self.assertEqual((t.tila, t.syy), (am.KESKEYTETTY, "askelraja"))
        self.assertEqual(self.roolit().count("tekija"), 2 + am.KORJAUS_ASKELRAJA)

    def test_kokonaisaskelraja_estaa_kutsun_ennen_lahetysta(self):
        k = am._Kutsuja({r: MALLI for r in am.ROOLIT}, AVAIN, str(self.kulut), self.avaa, lambda: NYT, None,
                        lambda: 0.0, am.AIKARAJA_S)
        k.tila.kutsuja = am.ASKELRAJA
        with self.assertRaises(am._Keskeytys):
            k.kysy("tarkastaja", [{"role": "system", "content": am.TARKASTAJA_KEHOTE}])
        self.assertEqual((k.tila.keskeytys, self.rungot, self.kulurivit()), ("askelraja", [], []))

    def test_aikaraja(self):
        self.vastaukset["tekija"] = ["ei lohkoa"]
        self.askel_s = 100.0
        t = self.aja()
        self.assertEqual((t.tila, t.syy), (am.KESKEYTETTY, "aikaraja"))
        self.assertEqual(len(self.rungot), am.AIKARAJA_S // 100)

    def test_aikaraja_ennen_tarkastajaa(self):
        self.vastaukset["tekija"] = [LOPPU]
        self.askel_s = 600.0            # suunnittelija 600 s + tekija 600 s = 1200 s
        t = self.aja()
        self.assertEqual((t.tila, t.syy), (am.KESKEYTETTY, "aikaraja"))
        self.assertNotIn("tarkastaja", self.roolit())

    def test_kuljettimen_aikaraja_on_jaljella_oleva_aika(self):
        ajat = []
        self.askel_s = 550.0           # kolmannella kutsulla aikaa on jaljella 1200 - 2 * 550 = 100 s

        def avaa(pyynto, timeout=None):
            ajat.append(timeout)
            return self.avaa(pyynto, timeout)
        self.aja(avaa=avaa)
        self.assertEqual(ajat[0], yksityinen_or.VASTAUS_AIKARAJA_S)
        self.assertEqual(ajat[2], 100.0)



class ProfiiliTesti(Pohja):
    """Harjoitusprofiili (A1237, K2): arvot, pysahtymiskohdat ja oletuksen sailyminen. Ei verkkoa."""

    def _hakuajo(self, profiili):
        """Tekija hakee joka askeleella: vartijakutsut kuluttavat kokonaisrajaa, joten se tayttyy ennen tekijan rajaa."""
        n = [0]
        self.vartijoita = 0

        def avaa(pyynto, timeout=None):
            eka = json.loads(pyynto.data)["messages"][0]["content"]
            n[0] += 1
            if eka.startswith(am.SUUNNITTELIJA_KEHOTE):
                teksti = "1. Hae."
            elif eka.startswith(am.TEKIJA_KEHOTE):
                teksti = '[[TYOKALU {"nimi": "hae", "arg": {"lauseke": "python asyncio %d"}}]]' % n[0]
            else:
                self.vartijoita += 1
                teksti = json.dumps({"arvio": "ei", "merkinnat": []})
            return Vastaus({"choices": [{"message": {"content": teksti}}], "usage": {"cost": 0.0001}})
        t = self.aja(profiili=profiili, avaa=avaa, haku={"osoite": "http://127.0.0.1:1", "avain": "x"},
                     haku_laheta=lambda polku, runko, aikaraja_s=0: {"tulokset": [], "estaneet": []})
        self.assertEqual(t.kutsuja, n[0])
        return t

    def test_arvot_ovat_paatoksen_mukaiset(self):
        self.assertEqual(am.PROFIILIT, {
            "oletus": {"askelraja": 30, "tekija_askelraja": 24, "korjaus_askelraja": 6, "aikaraja_s": 1200},
            "harjoitus": {"profiili": "harjoitus", "askelraja": 100, "tekija_askelraja": 90, "korjaus_askelraja": 0,
                          "aikaraja_s": 10800, "komento_aikaraja_s": 600}})
        self.assertEqual(inspect.signature(am.aja).parameters["profiili"].default, "oletus")

    def test_tarkista_profiili_palauttaa_kopion(self):
        am.tarkista_profiili("harjoitus")["askelraja"] = 10 ** 6
        self.assertEqual(am.PROFIILIT["harjoitus"]["askelraja"], 100)

    def test_kokonaisraja_tayttyy_hakuajossa(self):
        for profiili, kutsuja, vartijoita in (("oletus", 30, 13), ("harjoitus", 100, 48)):
            with self.subTest(profiili):
                t = self._hakuajo(profiili)
                self.assertEqual(self.vartijoita, vartijoita)      # haku jattaa kaksi viimeista kutsua
                self.assertEqual((t.tila, t.syy, t.kutsuja), (am.KESKEYTETTY, "askelraja", kutsuja))
                self.assertEqual(t.rajat, am.PROFIILIT[profiili])

    def test_tekijan_raja_ilman_hakua(self):
        for profiili, tekija in (("oletus", 24), ("harjoitus", 90)):
            with self.subTest(profiili):
                self.rungot.clear()
                self.vastaukset["tekija"] = ["ei lohkoa"]
                t = self.aja(profiili=profiili)
                self.assertEqual((t.tila, t.syy, t.kutsuja), (am.KESKEYTETTY, "askelraja", 1 + tekija))
                self.assertEqual(self.roolit().count("tekija"), tekija)

    def test_kokonaisraja_estaa_kutsun_ennen_lahetysta(self):
        k = am._Kutsuja({r: MALLI for r in am.ROOLIT}, AVAIN, str(self.kulut), self.avaa, lambda: NYT, None,
                        lambda: 0.0, am.HARJOITUS_AIKARAJA_S, askelraja=am.HARJOITUS_ASKELRAJA)
        k.tila.kutsuja = 100
        with self.assertRaises(am._Keskeytys):
            k.kysy("tarkastaja", [{"role": "system", "content": am.TARKASTAJA_KEHOTE}])
        self.assertEqual((k.tila.keskeytys, self.rungot, self.kulurivit()), ("askelraja", [], []))

    def test_aikaraja_profiilista(self):
        for profiili, raja_s, askel_s in (("oletus", 1200, 100.0), ("harjoitus", 10800, 200.0)):
            with self.subTest(profiili):
                self.rungot.clear()
                self.aika[0] = 0.0
                self.askel_s = askel_s
                self.vastaukset["tekija"] = ["ei lohkoa"]
                t = self.aja(profiili=profiili)
                self.assertEqual((t.tila, t.syy), (am.KESKEYTETTY, "aikaraja"))
                self.assertEqual((len(self.rungot), t.kesto_s), (raja_s // askel_s, raja_s))

    def test_korjausraja_nolla_ohittaa_korjauksen(self):
        self.vastaukset["tarkastaja"] = ["ARVIO: korjattava\nLisaa otsikko."]
        t = self.aja(profiili="harjoitus")
        self.assertEqual((t.tila, t.syy), (am.KESKEN, "tarkastaja: korjattava"))
        self.assertEqual(self.roolit(), ["suunnittelija", "tekija", "tekija", "tarkastaja"])
        self.assertEqual(t.raportti, "Kirjoitin tiedoston tulos.md.")

    def test_tuntematon_profiili_on_virhe_ilman_kutsuja(self):
        for profiili in ("Harjoitus", "", None, ["harjoitus"], {"askelraja": 999}):
            with self.subTest(profiili=profiili):
                t = self.aja(profiili=profiili)
                self.assertEqual((t.tila, t.kutsuja, t.rajat), (am.VIRHE, 0, am.RAJAT))
                self.assertIn("tuntematon profiili", t.syy)
        self.assertEqual((self.rungot, self.kulurivit()), ([], []))

    def test_toistosuoja_paivakatto_ja_zdr_myos_harjoituksessa(self):
        self.vastaukset["tekija"] = [KIRJOITA]
        t = self.aja(profiili="harjoitus")
        self.assertEqual((t.tila, t.syy), (am.KESKEYTETTY, "toisto"))
        for _, runko in self.rungot:
            self.assertIs(runko["provider"]["zdr"], True)
        self.kulu_usd = 4.0
        self.vastaukset["tekija"] = ["ei lohkoa"]
        t = self.aja(profiili="harjoitus")
        self.assertEqual((t.tila, t.syy), (am.KESKEYTETTY, am.KATTO_SYY))

    def test_komennon_aikaraja_ei_ylita_jaljella_olevaa_aikaa(self):
        kutsut = []

        class Ajo:
            def komento(self, teksti, aikaraja_s):
                kutsut.append(aikaraja_s)
                return "ok"
        k = am._Kutsuja({}, AVAIN, None, None, None, None, lambda: self.aika[0], am.HARJOITUS_AIKARAJA_S)
        ajo = am._Aikarajattu(Ajo(), k)
        for kello, pyydetty in ((0.0, 30), (0.0, 600), (10500.5, 600), (10799.0, 600)):
            self.aika[0] = kello
            self.assertTrue(am.tyokalut.suorita(str(self.tyo), "komento", {"komento": "id", "aikaraja_s": pyydetty},
                                                ajo=ajo).ok)
        self.aika[0] = 0.0
        ajo.komento("id", 10 ** 6)          # kaare rajaa myos ilman tyokalun omaa tarkistusta
        self.assertEqual(kutsut, [30, 600, 299, 1, 600])
        for kello in (10799.5, 10800.0, 20000.0):
            self.aika[0] = kello
            t = am.tyokalut.suorita(str(self.tyo), "komento", {"komento": "id", "aikaraja_s": 5}, ajo=ajo)
            self.assertEqual((t.ok, t.teksti), (False, "tehtavan aikaraja tayttyi; komentoa ei ajettu"))
        self.assertEqual(len(kutsut), 5)


class AvainTesti(Pohja):
    def tarkista_virhe(self, t, osa):
        self.assertEqual(t.tila, am.VIRHE)
        self.assertIn(osa, t.syy)
        self.assertNotIn(AVAIN, t.syy)
        self.assertEqual(self.rungot, [])
        self.assertEqual(self.kulurivit(), [])        # ei varausta kirjanpitoon

    def test_puuttuva_avain(self):
        self.tarkista_virhe(self.aja(avain_tiedosto=str(self.d / "ei-ole")), "avain puuttuu")

    def test_tyhja_avain(self):
        self.avain.write_text("")
        self.tarkista_virhe(self.aja(), "tyhja")

    def test_liian_laajat_oikeudet(self):
        os.chmod(self.avain, 0o644)
        self.tarkista_virhe(self.aja(), "0600")

    def test_vaaran_nakoinen_avain(self):
        self.avain.write_text("lyhyt\n")
        self.tarkista_virhe(self.aja(), "avaimen nakoinen")

    def test_linkki_hylataan(self):
        linkki = self.d / "linkki"
        linkki.symlink_to(self.avain)
        self.tarkista_virhe(self.aja(avain_tiedosto=str(linkki)), "linkki")

    def test_chatin_avainta_ei_kayteta(self):
        with mock.patch.object(yksityinen_or, "OLETUS_AVAIN", str(self.avain)):
            self.tarkista_virhe(self.aja(), "chatin avainta")

    def test_oletuspolku_on_agenttien_oma(self):
        self.assertEqual(am.OLETUS_AVAIN, "/var/lib/aivo-agentit/openrouter-avain")
        self.assertNotEqual(am.OLETUS_AVAIN, yksityinen_or.OLETUS_AVAIN)
        self.assertEqual(inspect.signature(am.aja).parameters["avain_tiedosto"].default, am.OLETUS_AVAIN)

    def test_kuljetinvirhe_merkitsee_kulun_epatarkaksi(self):
        def avaa(pyynto, timeout=None):
            raise TimeoutError()
        t = self.aja(avaa=avaa)
        self.assertEqual(t.tila, am.VIRHE)
        self.assertIn("TimeoutError", t.syy)
        self.assertTrue(t.kulu_tuntematon)
        self.assertTrue([r for r in self.kulurivit() if r.get("virhe")])     # varovainen kulu kirjattiin

    def test_rikkinainen_kirjanpito_pysayttaa(self):
        (self.kulut / ok.KULUT).write_text("ei json\n")
        t = self.aja()
        self.assertEqual((t.tila, t.syy), (am.KESKEYTETTY, am.KATTO_SYY))
        self.assertEqual(self.rungot, [])

    def test_hylatty_avain_http_virhe_ei_vuoda_avainta(self):
        def avaa(pyynto, timeout=None):
            raise urllib.error.HTTPError(pyynto.full_url, 401, "Unauthorized " + AVAIN, {}, None)
        t = self.aja(avaa=avaa)
        self.assertEqual(t.tila, am.VIRHE)
        self.assertIn("HTTP 401", t.syy)
        self.assertNotIn(AVAIN, json.dumps(t.sanakirja()))


class RoolitTesti(unittest.TestCase):
    def test_yksi_malli_kaikille(self):
        self.assertEqual(am.tarkista_roolit(MALLI), {r: MALLI for r in am.ROOLIT})

    def test_roolimuoto(self):
        r = am.tarkista_roolit("suunnittelija:%s, tekija:%s, tarkastaja:%s" % (MALLI2, MALLI, MALLI2))
        self.assertEqual(r, {"suunnittelija": MALLI2, "tekija": MALLI, "tarkastaja": MALLI2})

    def test_hylatyt_asetukset(self):
        for asetus in ("", None, "qwen/qwen3.7-max", MALLI + ":free", "openai/gpt-4o",
                       "suunnittelija:%s" % MALLI,
                       "suunnittelija:%s,tekija:%s,tarkastaja:%s,tekija:%s" % ((MALLI,) * 4),
                       "suunnittelija:%s,tekija:%s,arvioija:%s" % ((MALLI,) * 3)):
            with self.subTest(asetus=asetus):
                with self.assertRaises(am.AgenttiVirhe):
                    am.tarkista_roolit(asetus)

    def test_arvion_jasennys(self):
        self.assertEqual(am._arvio("ARVIO: hyv\u00e4ksytty\nok")[0], am.HYVAKSYTTY)
        self.assertEqual(am._arvio("\n**Arvio: korjattava**\nx"), (am.KORJATTAVA, "x"))
        self.assertEqual(am._arvio("ARVIO:korjattava - otsikko puuttuu\nx"), (am.KORJATTAVA, "otsikko puuttuu\nx"))
        self.assertEqual(am._arvio("ARVIO: korjattava.")[0], am.KORJATTAVA)
        for teksti in ("", "ARVIO: hyvaksyttyna", "Raportti on hyva.\nARVIO: hyvaksytty", "arvio: ok"):
            self.assertEqual(am._arvio(teksti)[0], am.HYLATTY, teksti)

    def test_virheellinen_rooliasetus_ei_kutsu(self):
        with mock.patch.object(ok, "kutsu", side_effect=AssertionError("ei saa kutsua")):
            t = am.aja("x", "/ei-ole", "openai/gpt-4o")
        self.assertEqual(t.tila, am.VIRHE)


class AjoTesti(Pohja):
    """Ajoistunto (R6/K1b): malli.aja valittaa sen tekijan silmukalle, ja kehotteet kertovat komennosta vain silloin."""

    class Istunto:
        def __init__(self):
            self.kutsut = []

        def komento(self, komento, aikaraja_s):
            self.kutsut.append((komento, aikaraja_s))
            return "tuloste"

    def setUp(self):
        super().setUp()
        self.vastaukset["tekija"] = ['[[TYOKALU {"nimi": "komento", "arg": {"komento": "id", "aikaraja_s": 5}}]]', LOPPU]

    def kehotteet(self):
        return [(rooli, runko["messages"][0]["content"]) for rooli, runko in self.rungot]

    def test_ilman_istuntoa_kehotteet_ennallaan_ja_komento_hylataan(self):
        t = self.aja()
        self.assertEqual([(r.nimi, r.ok) for r in t.loki], [("-", False), ("valmis", True)])
        perus = {"suunnittelija": am.SUUNNITTELIJA_KEHOTE, "tekija": am.TEKIJA_KEHOTE, "tarkastaja": am.TARKASTAJA_KEHOTE}
        for rooli, kehote in self.kehotteet():
            self.assertEqual(kehote, perus[rooli])
            self.assertNotIn("komento", kehote)

    def test_istunto_valitetaan_ja_kehotteet_kertovat(self):
        istunto = self.Istunto()
        t = self.aja(ajo=istunto)
        self.assertEqual(t.tila, am.VALMIS)
        self.assertEqual(istunto.kutsut, [("id", 5)])
        self.assertEqual([(r.nimi, r.ok) for r in t.loki], [("komento", True), ("valmis", True)])
        self.assertEqual({rooli for rooli, _ in self.kehotteet()}, set(am.ROOLIT))
        for rooli, kehote in self.kehotteet():
            self.assertTrue(kehote.endswith(AJO_LISAT[rooli]), rooli)

    def test_korjauskierros_saa_saman_istunnon(self):
        istunto = self.Istunto()
        self.vastaukset["tekija"] = self.vastaukset["tekija"] * 2
        self.vastaukset["tarkastaja"] = ["ARVIO: korjattava\nx", "ARVIO: hyvaksytty\nok"]
        self.assertEqual(self.aja(ajo=istunto).tila, am.VALMIS)
        self.assertEqual(len(istunto.kutsut), 2)

    def test_rajat_ennallaan(self):
        self.assertEqual(self.aja(ajo=self.Istunto()).rajat,
                         {"askelraja": 30, "tekija_askelraja": 24, "korjaus_askelraja": 6, "aikaraja_s": 1200})

    def _aikaraja_ajo(self, askel_s, **kw):
        """Ajo, jossa jokainen mallikutsu vie askel_s ja komento koko saamansa aikarajan. Mallin pyynto on 600 s."""
        self.aika[0], self.askel_s = 0.0, askel_s
        self.vastaukset["tekija"] = [
            '[[TYOKALU {"nimi": "komento", "arg": {"komento": "id", "aikaraja_s": 600}}]]', LOPPU]
        istunto, perus = self.Istunto(), self.Istunto.komento

        def komento(teksti, aikaraja_s):
            self.aika[0] += aikaraja_s
            return perus(istunto, teksti, aikaraja_s)
        istunto.komento = komento
        return self.aja(ajo=istunto, **kw), istunto.kutsut

    def test_komennon_aikaraja_on_enintaan_jaljella_oleva_aika(self):
        # komento alkaa kahden mallikutsun jalkeen: aikaa on jaljella aikaraja - 2 * askel_s
        for profiili, askel_s, raja_s, odotettu in (("oletus", 400.0, 1200, 400), ("harjoitus", 5300.0, 10800, 200)):
            with self.subTest(profiili):
                t, kutsut = self._aikaraja_ajo(askel_s, profiili=profiili)
                self.assertEqual(kutsut, [("id", odotettu)])
                # komento kaytti kaiken ajan: ajo paattyy tasan aikarajaan ilman uutta mallikutsua
                self.assertEqual((t.tila, t.syy, t.kesto_s, t.kutsuja), (am.KESKEYTETTY, "aikaraja", raja_s, 2))

    def test_komennon_aikaraja_ennallaan_kun_aikaa_on(self):
        t, kutsut = self._aikaraja_ajo(10.0)
        self.assertEqual((t.tila, kutsut), (am.VALMIS, [("id", 600)]))

    def test_aikarajan_tayttyessa_komentoa_ei_ajeta_ja_ajo_paattyy_hallitusti(self):
        # 600 s: aikaa 0 s (silmukan aikaraja). 599.75 s: aikaa 0.5 s, malli saa virheen ja ehtii vastata kerran.
        for askel_s, nimet in ((600.0, [("komento", False)]), (599.75, [("komento", False), ("valmis", True)])):
            with self.subTest(askel_s):
                t, kutsut = self._aikaraja_ajo(askel_s)
                self.assertEqual((t.tila, t.syy, kutsut), (am.KESKEYTETTY, "aikaraja", []))
                self.assertEqual([(r.nimi, r.ok) for r in t.loki], nimet)
                self.assertEqual(t.loki[0].selite, "tehtavan aikaraja tayttyi; komentoa ei ajettu")
        self.assertIn("virhe: tehtavan aikaraja tayttyi", self.rungot[-1][1]["messages"][-1]["content"])


class TurvaverkkoTesti(Pohja):
    """R6/K3a: profiloi ja askelviite kulkevat malli.aja:n kautta tekijan silmukalle molemmilla kierroksilla."""

    SKANNAUS = "22/tcp open ssh OpenSSH 9.6p1\n"

    def setUp(self):
        super().setUp()
        self.ajetut = []
        self.tuloste = self.SKANNAUS

    def komento(self, komento, aikaraja_s):
        self.ajetut.append(komento)
        return self.tuloste

    @staticmethod
    def kom(komento, teksti=""):
        return teksti + '\n[[TYOKALU {"nimi": "komento", "arg": {"komento": "%s", "aikaraja_s": 5}}]]' % komento

    def aja(self, **kw):
        return super().aja(**dict(dict(ajo=self, profiloi=koneprofiili.jasenna, askelviite=askelviite.tarkista), **kw))

    def tekijan_rungot(self):
        return [r["messages"] for rooli, r in self.rungot if rooli == "tekija"]

    def test_koko_kulku_oikeilla_funktioilla(self):
        self.vastaukset["tekija"] = [self.kom("a"), self.kom("b"), self.kom("c", "OpenSSH 7.2 [rivi: palvelut[0].versio]"),
                                     self.kom("d", "OpenSSH 9.6p1 [rivi: palvelut[0].versio]"), LOPPU]
        t = self.aja()
        self.assertEqual((t.tila, self.ajetut), (am.VALMIS, ["a", "d"]))
        self.assertEqual([r.ok for r in t.loki], [True, False, False, True, True])
        self.assertEqual(json.loads((self.tyo / "koneprofiili.json").read_text())["lahteet"], ["porttiskannaus"])
        json.dumps(t.sanakirja())

    def test_profiili_sailyy_korjauskierrokselle_mutta_lokiviitteet_eivat(self):
        self.vastaukset["tekija"] = [self.kom("a"), LOPPU, self.kom("b"), self.kom("c", "[loki: askel 1 komento]"),
                                     self.kom("d", "[rivi: palvelut[0].versio]"), LOPPU]
        self.vastaukset["tarkastaja"] = ["ARVIO: korjattava\nx", "ARVIO: hyvaksytty\nok"]
        self.assertEqual(self.aja().tila, am.VALMIS)
        self.assertEqual(self.ajetut, ["a", "d"])
        korjaus = self.tekijan_rungot()[2]
        self.assertTrue(korjaus[2]["content"].startswith("[KONEPROFIILI]"))
        self.assertIn("9.6p1", korjaus[2]["content"])

    def test_korjauskierros_ilman_profiilia_ei_lukitse(self):
        self.tuloste = "uid=0(root)"
        self.vastaukset["tekija"] = [self.kom("a"), LOPPU, self.kom("b"), LOPPU]
        self.vastaukset["tarkastaja"] = ["ARVIO: korjattava\nx", "ARVIO: hyvaksytty\nok"]
        self.assertEqual((self.aja().tila, self.ajetut), (am.VALMIS, ["a", "b"]))

    def test_tyokansion_vanhaa_profiilia_ei_lueta(self):
        (self.tyo / "koneprofiili.json").write_text('{"palvelut": [{"versio": "keksitty"}]}')
        self.vastaukset["tekija"] = [LOPPU]
        self.aja()
        self.assertNotIn("keksitty", str(self.tekijan_rungot()))

    def test_kehotteet(self):
        perus = am.TEKIJA_KEHOTE + am.TEKIJA_AJO_LISA
        p, a, r = am.TEKIJA_PROFIILI_LISA, am.TEKIJA_ASKELVIITE_LISA, am.TEKIJA_RIVIVIITE_LISA
        self.assertIn("[loki: askel 3 komento]", a)
        for kw, odotettu in (({}, perus + p + a + r), ({"askelviite": None}, perus + p), ({"profiloi": None}, perus + a),
                             ({"profiloi": None, "askelviite": None}, perus), ({"ajo": None}, am.TEKIJA_KEHOTE)):
            with self.subTest(kw):
                self.rungot.clear()
                self.vastaukset["tekija"] = [LOPPU]
                self.aja(**kw)
                self.assertEqual(self.tekijan_rungot()[0][0]["content"], odotettu)
                for rooli, runko in self.rungot:
                    if rooli != "tekija":
                        self.assertNotIn("[loki:", runko["messages"][0]["content"])

    def test_rajat_ja_zdr_ennallaan(self):
        self.vastaukset["tekija"] = [self.kom("a"), LOPPU]
        self.assertEqual(self.aja().rajat, am.RAJAT)
        for _, runko in self.rungot:
            self.assertIs(runko["provider"]["zdr"], True)


if __name__ == "__main__":
    unittest.main()
