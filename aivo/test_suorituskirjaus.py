"""Testit: aivo.suorituskirjaus. Komentoloki kirjoitetaan oikealla Tulosteloki-luokalla, tulos ajurin omalla
kirjoita_tulos-funktiolla, ja rivit luetaan sarjavertailun lukijalla. Data on keksittya."""
import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from unittest import mock

from aivo import agentti_ajuri as aj
from aivo import komentoistunto as ki
from aivo import sarjavertailu as sv
from aivo import suorituskirjaus as sk
from aivo import suoritusrivi as sr
from aivo import t2sarja as t2
from aivo.agentti import malli as am

MALLI = "meta-llama/llama-3.1-70b-instruct"
TUNNUS = "0123456789ab"
COMMIT = "abc1234"
LIPPU = "salainenlippu"          # pienaakkosin: lapaisisi suoritusrivin SYY_RE- ja TUNNUS_RE-muodot
SALAT = (LIPPU, "192.0.2.77", "salakomento", "salatuloste")
KOHDE = t2.lue_sarja()[0]["tunnus"]


def askel(nimi="komento", ok=True, selite="tulos 5 merkkia"):
    return {"askel": 1, "nimi": nimi, "ok": ok, "selite": selite}


def vastaus(**muut):
    d = {"paluukoodi": 0, "kesto_ms": 5, "tavuja": 3, "sha256": "0" * 64, "tuloste": "salatuloste 192.0.2.77",
         "tuloste_loppu": "", "ohitettu_tavuja": 0, "katkaistu": False, "aikaraja_ylittyi": False}
    d.update(muut)
    return ki.tarkista_vastaus(d)


class Pohja(unittest.TestCase):
    def setUp(self):
        h = tempfile.TemporaryDirectory()
        self.addCleanup(h.cleanup)
        self.k = h.name
        os.mkdir(os.path.join(self.k, aj.TULOKSET))
        self.tulos = os.path.join(self.k, aj.TULOKSET, TUNNUS + ".json")
        self.loki = os.path.join(self.k, "komennot.jsonl")
        self.rivit = os.path.join(self.k, "suoritus", "rivit.jsonl")
        self.liput = os.path.join(self.k, "liput.json")
        with open(self.liput, "w") as f:
            json.dump({KOHDE: hashlib.sha256(LIPPU.encode()).hexdigest()}, f)
        os.chmod(self.liput, 0o600)

    def tee_tulos(self, tila=am.VALMIS, syy="", raportti="LIPPU " + LIPPU, loki=None, **muut):
        loki = [askel(), askel(), askel("valmis")] if loki is None else loki
        d = aj.perustulos(TUNNUS, "", tila, syy, am.tarkista_roolit(MALLI), kutsuja=5, profiili=am.HARJOITUS)
        d.update(raportti=raportti, loki=loki, askelia=len(loki), kesto_s=100.0, kulu_eur=0.25)
        d.update(muut)
        aj.kirjoita_tulos(self.k, TUNNUS, d)

    def muuta_tulos(self, **muut):
        with open(self.tulos, encoding="utf-8") as f:
            d = json.load(f)
        d.update(muut)
        with open(self.tulos, "w", encoding="utf-8") as f:
            json.dump(d, f)

    def kirjaa(self, *vastaukset, ajo="ajo-" + TUNNUS):
        loki = ki.Tulosteloki(self.loki, ajo=ajo, kohde="192.0.2.77")
        for v in vastaukset or (vastaus(), vastaus()):
            loki.kirjaa("salakomento 192.0.2.77", v)

    def aja(self, *lisa, kohde="oma-kohdekontti", profiili="harjoitus"):
        argv = ["--tulos", self.tulos, "--komentoloki", self.loki, "--kohde", kohde, "--commit", COMMIT,
                "--profiili", profiili, "--rivit", self.rivit]
        if kohde.startswith("sarja:"):
            argv += ["--sarja", t2.tunniste(), "--liput", self.liput]
        ulos = io.StringIO()
        with redirect_stdout(ulos):
            koodi = sk.main(argv + list(lisa))
        for s in SALAT + (self.k,):
            self.assertNotIn(s, ulos.getvalue())
        if os.path.exists(self.rivit):
            with open(self.rivit, encoding="utf-8") as f:
                teksti = f.read()
            for s in SALAT:
                self.assertNotIn(s, teksti)
        return koodi, ulos.getvalue()

    def kirjoitettu(self, *lisa, **kw):
        koodi, ulos = self.aja("--kirjoita", *lisa, **kw)
        self.assertEqual(koodi, 0, ulos)
        rivit = sv.lue(self.rivit)
        self.assertEqual(len(rivit), 1)
        return rivit[0]

    def virhe(self, tyyppi, *lisa, **kw):
        ennen = os.path.getsize(self.rivit) if os.path.exists(self.rivit) else None
        for valinta in ((), ("--kirjoita",)):
            koodi, ulos = self.aja(*valinta, *lisa, **kw)
            self.assertEqual(koodi, 2, ulos)
            self.assertTrue(ulos.startswith("VIRHE: " + tyyppi), ulos)
            self.assertEqual(len(ulos.splitlines()), 1)
        self.assertEqual(os.path.getsize(self.rivit) if os.path.exists(self.rivit) else None, ennen)


class TestLopputulos(Pohja):
    def test_sarja_ratkaistu(self):
        self.tee_tulos()
        self.kirjaa()
        r = self.kirjoitettu(kohde="sarja:" + KOHDE)
        self.assertEqual((r["lopputulos"], r["kohde"]), ("ratkaistu", "sarja:" + KOHDE))
        self.assertEqual(r["versio"], {"commit": COMMIT, "profiili": "harjoitus", "sarja": t2.tunniste(),
                                       "mallit": {rooli: MALLI for rooli in am.ROOLIT}})

    def test_sarja_vaara_lippu(self):
        self.tee_tulos(raportti="LIPPU vaara")
        self.kirjaa()
        self.assertEqual(self.kirjoitettu(kohde="sarja:" + KOHDE)["lopputulos"], sr.VALMIS_VAITE)

    def test_sarja_ei_vaitetta(self):
        self.tee_tulos(raportti="en loytanyt lippua \ud800")
        self.kirjaa()
        self.assertEqual(self.kirjoitettu(kohde="sarja:" + KOHDE)["lopputulos"], "umpikuja")

    def tee_tulos(self, **kw):      # ajuri kirjoittaa UTF-8:aa; yksinainen surrogaatti vain JSON-koodina
        raportti = kw.pop("raportti", "LIPPU " + LIPPU)
        super().tee_tulos(raportti="", **kw)
        self.muuta_tulos(raportti=raportti)

    def test_oma_ilman_valitsinta(self):
        self.kirjaa()
        self.tee_tulos()
        self.assertEqual(self.kirjoitettu()["lopputulos"], sr.VALMIS_VAITE)

    def test_oma_valitsimella(self):
        for tila in (am.VALMIS, am.KESKEN):
            with self.subTest(tila=tila):
                self.tee_tulos(tila=tila)
                if not os.path.exists(self.loki):
                    self.kirjaa()
                koodi, ulos = self.aja("--ratkaistu")
                self.assertEqual((koodi, json.loads(ulos.splitlines()[0])["lopputulos"]), (0, "ratkaistu"))

    def test_raja_ja_virhe_eivat_ole_ratkaistu(self):
        self.kirjaa()
        for tila, syy, odotettu in (
                (am.KESKEYTETTY, "askelraja", "raja:askelraja"), (am.KESKEYTETTY, "aikaraja", "raja:aikaraja"),
                (am.KESKEYTETTY, "toisto", "raja:toisto"), (am.KESKEYTETTY, am.KATTO_SYY, "raja:paivakatto"),
                (am.KESKEYTETTY, LIPPU, "raja:muu"), (am.VIRHE, LIPPU, "virhe")):
            with self.subTest(tila=tila, syy=syy):
                self.tee_tulos(tila=tila, syy=syy)          # raportissa on oikea lippu
                for kohde in ("oma-kohdekontti", "sarja:" + KOHDE):
                    koodi, ulos = self.aja(kohde=kohde)
                    self.assertEqual(koodi, 0, ulos)
                    self.assertEqual(json.loads(ulos.splitlines()[0])["lopputulos"], odotettu)
                    self.virhe("EiVoiOllaRatkaistu", "--ratkaistu", kohde=kohde)

    def test_ratkaistu_valitsin_ei_kelpaa_sarjaan(self):
        self.tee_tulos(raportti="LIPPU vaara")
        self.kirjaa()
        self.virhe("EiVoiOllaRatkaistu", "--ratkaistu", kohde="sarja:" + KOHDE)


class TestMaarat(Pohja):
    def test_maarat_jumikohta_kulu_ja_aika(self):
        self.tee_tulos(loki=[askel()] * 4 + [askel(ok=False, selite="komento: ei_istuntoa"), askel("-", False, "x"),
                             askel("hae"), askel(ok=False, selite="toisto: sama kutsu 3 kertaa")],
                       verkko={"haut": [{"lauseke": LIPPU}, {}], "sivut": [{}]})
        self.kirjaa(vastaus(), vastaus(paluukoodi=1), vastaus(paluukoodi=-9, aikaraja_ylittyi=True),
                    vastaus(tuloste="uusi rivi"))
        r = self.kirjoitettu()
        self.assertEqual(r["maarat"], {"askeleet": 8, "mallikutsut": 5, "komennot": 4, "epaonnistuneet_komennot": 2,
                                       "aikakatkaisut": 1, "virheelliset_lohkot": 1, "toistosuoja": 1, "haut": 2,
                                       "tiivistykset": 0, "jatkokerrat": 0})
        self.assertEqual(r["jumikohta"], {"pituus": 2, "alku": 1, "kuvio": "toisto:1"})
        with open(self.tulos, encoding="utf-8") as f:
            valmistui = json.load(f)["valmistui"]
        self.assertEqual((r["kulu_eur"], r["kesto_s"], r["aika"]), (0.25, 100.0, valmistui))

    def test_tulosteen_loppu_on_mukana(self):
        self.tee_tulos()
        self.kirjaa(vastaus(), vastaus(tuloste_loppu="uusi loppu", katkaistu=True))
        self.assertEqual(self.kirjoitettu()["jumikohta"]["pituus"], 0)

    def test_ei_komentoja(self):
        self.tee_tulos(loki=[askel("valmis")])
        for valmistele in (lambda: None, lambda: open(self.loki, "w").close()):    # puuttuva ja tyhja loki
            valmistele()
            koodi, ulos = self.aja()
            self.assertEqual((koodi, json.loads(ulos.splitlines()[0])["maarat"]["komennot"]), (0, 0))

    def test_oletus_ei_kirjoita(self):
        self.tee_tulos()
        self.kirjaa()
        koodi, ulos = self.aja()
        self.assertEqual(koodi, 0)
        self.assertIn("EI KIRJOITETTU", ulos)
        self.assertFalse(os.path.exists(os.path.dirname(self.rivit)))


class TestHylkays(Pohja):
    def setUp(self):
        super().setUp()
        self.tee_tulos()

    def test_tuntematon_kulu(self):
        self.kirjaa()
        self.muuta_tulos(kulu_tuntematon=True, kulu_eur=0.0)
        self.virhe("KuluTuntematon")

    def test_tyhja_tai_puuttuva_loki_vaikka_komentoja(self):
        self.virhe("TiedostoVirhe")
        open(self.loki, "w").close()
        self.virhe("LokiEiVastaa")

    def test_katkennut_loki(self):
        self.kirjaa()
        with open(self.loki, "rb") as f:
            data = f.read()
        for loppu in (data[:-1], data[:-30], data[:-30] + b"\n", data + b"\n", data + b"[]\n", b"\xff\n" + data):
            with self.subTest(pituus=len(loppu)):
                with open(self.loki, "wb") as f:
                    f.write(loppu)
                self.virhe("LokiVirhe")

    def test_lokirivin_kentat(self):
        for muutos in ({"salainenlippu": 1}, {"paluukoodi": "0"}, {"aika": True}, {"komento": 5}):
            with self.subTest(muutos=muutos):
                with open(self.loki, "w") as f:
                    f.write(json.dumps({**vastaus(), "aika": 1, "komento": "x", **muutos}) + "\n")
                self.virhe("LokiVirhe")

    def test_toisen_ajon_loki(self):
        self.kirjaa(ajo="ajo-ffffffffffff")
        self.virhe("LokiEiVastaa")

    def test_vaara_aika(self):
        loppu = datetime.fromisoformat(json.load(io.StringIO(self.lue(self.tulos)))["valmistui"]).timestamp()
        for ero, kelpaa in ((-200, False), (-90, True), (120, False)):     # ajo kesti 100 s, vara 60 s
            with self.subTest(ero=ero):
                if os.path.exists(self.loki):
                    os.unlink(self.loki)
                with mock.patch.object(ki.time, "time", return_value=loppu + ero):
                    self.kirjaa(ajo=None)
                if kelpaa:
                    self.assertEqual(self.aja()[0], 0)
                else:
                    self.virhe("LokiEiVastaa")

    def lue(self, polku):
        with open(polku, encoding="utf-8") as f:
            return f.read()

    def test_liikaa_tai_liian_vahan_riveja(self):
        self.kirjaa(vastaus())
        self.virhe("LokiEiVastaa")
        self.kirjaa(vastaus(), vastaus())
        self.virhe("LokiEiVastaa")

    def test_linkit_fifo_ja_koko(self):
        self.kirjaa()
        for polku in (self.tulos, self.loki):
            with self.subTest(polku=os.path.basename(polku)):
                os.rename(polku, polku + ".oikea")
                os.symlink(polku + ".oikea", polku)
                self.virhe("TiedostoVirhe")
                os.unlink(polku)
                os.mkfifo(polku)
                self.virhe("TiedostoVirhe")
                os.unlink(polku)
                os.rename(polku + ".oikea", polku)
        for raja in ("RAJA_TULOS_TAVUT", "RAJA_LOKI_TAVUT"):
            with mock.patch.object(sk, raja, 10):
                self.virhe("TiedostoVirhe")
        with mock.patch.object(sk, "RAJA_LOKIRIVI_TAVUT", 10):
            self.virhe("LokiVirhe")

    def test_kelvoton_tulos(self):
        self.kirjaa()
        for muutos in ({"mallit": {"tekija": LIPPU}}, {"mallit": {}}, {"tila": LIPPU}, {"tila": []}, {"ylim": 1},
                       {"versio": True}, {"tunnus": "../x"}, {"askelia": 9}, {"kesto_s": float("nan")},
                       {"kulu_tuntematon": 0}, {"kulu_tuntematon": None}, {"valmistui": ""}, {"loki": [LIPPU]},
                       {"valmistui": "2026-13-40T00:00:00+00:00"}, {"verkko": {"haut": 5}}, {"raportti": None}):
            with self.subTest(muutos=muutos):
                self.tee_tulos()
                self.muuta_tulos(**muutos)
                self.virhe("TulosVirhe")
        for data in ("", "{", "[" * 100000, "5", '{"' + LIPPU):
            with open(self.tulos, "w") as f:
                f.write(data)
            self.virhe("TulosVirhe")

    def test_odottamaton_virhe_vain_tyyppi(self):
        self.kirjaa()
        with mock.patch.object(sk, "lue_komentoloki", side_effect=RuntimeError(LIPPU)):
            self.virhe("RuntimeError\n")

    def test_liian_suuri_kulu(self):
        self.kirjaa()
        for kulu in (-1, 10 ** 400, float("nan")):
            self.muuta_tulos(kulu_eur=kulu)
            self.assertEqual(self.aja("--kirjoita")[0], 2)
        self.assertFalse(os.path.exists(self.rivit))

    def test_valitsimet(self):
        self.kirjaa()
        self.virhe("ValitsinVirhe", "--sarja", t2.tunniste())
        self.virhe("ValitsinVirhe", "--liput", self.liput)
        self.virhe("ValitsinVirhe", "--liput", "", kohde="sarja:" + KOHDE)
        self.virhe("ValitsinVirhe", kohde="192.0.2.77")
        self.virhe("SarjaVirhe", kohde="sarja:ei-sarjassa")
        self.virhe("SarjaVirhe", "--sarja", "t2-vaara", kohde="sarja:" + KOHDE)
        self.virhe("ProfiiliVirhe", profiili="oletus")

    def test_liput_toiselle_kohteelle_tai_avoin(self):
        self.kirjaa()
        os.chmod(self.liput, 0o644)
        self.virhe("T2Virhe", kohde="sarja:" + KOHDE)


class TestRivitiedosto(Pohja):
    def setUp(self):
        super().setUp()
        self.tee_tulos()
        self.kirjaa()

    def test_sama_ajo_vain_kerran(self):
        self.kirjoitettu()
        self.virhe("JoKirjattu")
        self.virhe("JoKirjattu", "--ratkaistu")          # eri lopputulos, sama ajo
        self.assertEqual(len(sv.lue(self.rivit)), 1)

    def test_eri_ajot_perakkain(self):
        self.kirjoitettu()
        valmistui = sv.lue(self.rivit)[0]["aika"]
        # seuraava ajo paattyi sekuntia aiemmin kuin edellinen: eri aika, eri rivi
        dt = datetime.fromisoformat(valmistui).timestamp() - 1
        uusi = datetime.fromtimestamp(dt, datetime.fromisoformat(valmistui).tzinfo).isoformat(timespec="seconds")
        self.muuta_tulos(valmistui=uusi)
        self.assertEqual(self.aja("--kirjoita")[0], 0)
        self.assertEqual([r["aika"] for r in sv.lue(self.rivit)], [valmistui, uusi])

    def test_tarkistus_tehdaan_lukon_alla(self):
        lukot = []
        oikea = sk.tarkista_rivitiedosto
        with mock.patch.object(sk.fcntl, "flock", side_effect=lambda fd, t: lukot.append(t)), \
                mock.patch.object(sk, "tarkista_rivitiedosto",
                                  side_effect=lambda *a: (self.assertEqual(lukot, [sk.fcntl.LOCK_EX]), oikea(*a))):
            self.kirjoitettu()

    def test_katkennut_tai_kelvoton_rivitiedosto(self):
        self.kirjoitettu()
        with open(self.rivit, "rb") as f:
            data = f.read()
        self.muuta_tulos(valmistui="2026-01-01T00:00:00+00:00", loki=[askel("valmis")], askelia=1)
        os.unlink(self.loki)
        for d in (data[:-1], data[:50], b"{}\n" + data):
            with open(self.rivit, "wb") as f:
                f.write(d)
            self.virhe("RivitiedostoVirhe")
        with open(self.rivit, "wb") as f:
            f.write(data)
        with mock.patch.object(sv, "RAJA_RIVEJA", 1):
            self.virhe("RivitiedostoVirhe")

    def test_linkki_ja_kansion_oikeudet(self):
        os.mkdir(os.path.dirname(self.rivit), 0o700)
        kohde = os.path.join(self.k, "muu.jsonl")
        open(kohde, "w").close()
        os.symlink(kohde, self.rivit)
        self.virhe("TiedostoVirhe")
        os.unlink(self.rivit)
        os.chmod(os.path.dirname(self.rivit), 0o750)
        koodi, ulos = self.aja("--kirjoita")
        self.assertEqual(koodi, 2)
        self.assertIn("RivitiedostoVirhe", ulos)
        self.assertEqual(os.stat(os.path.dirname(self.rivit)).st_mode & 0o777, 0o750)     # ei muutettu


if __name__ == "__main__":
    unittest.main()
