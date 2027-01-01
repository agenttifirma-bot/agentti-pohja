"""Kauppatiimin terveystiedosto: tilan paattely, vuotosuoja ja vienti kaistalta 1 docs-repoon."""
import contextlib
import io
import os
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from agentti import kauppa_terveys as kt
from claudejono import ajuri
from claudejono.test_ajuri import Pohja

VUOTO = "VUOTOTESTI"


def luo_kanta(hak, salkku, paatokset, kutsut):
    """paatokset = [(paiva, ehdotus, hylatty)], kutsut = [paiva, ...]; sama skeema kuin kauppatiimin salkku.py ja paiva.py."""
    p = Path(hak) / f"salkku_{salkku}.db"
    p.unlink(missing_ok=True)
    with closing(sqlite3.connect(p)) as c, c:
        c.execute("CREATE TABLE paatokset (paiva TEXT PRIMARY KEY, ehdotus TEXT, rajaukset TEXT, hylatty TEXT)")
        c.execute("CREATE TABLE llm_kutsut (paiva TEXT, rooli TEXT, malli TEXT, tokens_in INTEGER, tokens_out INTEGER)")
        c.executemany("INSERT INTO paatokset VALUES (?,?,?,?)", [(a, b, VUOTO + "-rajaus", h) for a, b, h in paatokset])
        c.executemany("INSERT INTO llm_kutsut VALUES (?,?,?,?,?)", [(k, VUOTO + "-rooli", VUOTO + "-malli", 987654, 876543) for k in kutsut])


def luo_data(hak, aika="2026-12-31T06:17:09+02:00", paatokset=(("2026-12-29", "{}", None),), kutsut=("2026-12-29",) * 2):
    Path(hak).mkdir(exist_ok=True)
    for s in kt.SALKUT:
        luo_kanta(hak, s, paatokset, kutsut)
    (Path(hak) / "PAIVITETTY").write_text(aika + "\n")


class Terveys(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.hak = Path(t.name) / "kauppa"
        luo_data(self.hak)

    def md(self):
        return kt.renderoi(*kt.lue(self.hak, odota=lambda s: None))

    def assertVika(self, *syyt):
        md = self.md()
        self.assertTrue(md.startswith("TILA: VIKA"), md)
        self.assertEqual([r[2:] for r in md.splitlines() if r.startswith("- ")], list(syyt))
        return md

    def test_terve_paiva_kahden_paivan_viiveella(self):
        md = self.md()
        self.assertEqual(md.splitlines()[0], "TILA: OK (voimassa 1.1.2027 klo 12.17 asti)")
        self.assertIn("| flash | 29.12.2026 | 2 | 1 | ei | ei |", md)
        self.assertIn("| pro | 29.12.2026 | 2 | 1 | ei | ei |", md)

    def test_nolla_kutsua_vaikka_paatos_on(self):
        """5.-13.12.2026: paatos kirjattiin ilman kutsuja. Edellinen terve paiva ei saa peittaa vikaa."""
        luo_kanta(self.hak, "pro", [("2026-12-28", "{}", None), ("2026-12-29", "null", "x")], ["2026-12-28"] * 2)
        md = self.assertVika("pro: ei yht\u00e4\u00e4n LLM-kutsua", "pro: ehdotus on null")
        self.assertIn("| pro | 29.12.2026 | 0 | 1 | kyll\u00e4 | kyll\u00e4 |", md)

    def test_kutsut_mutta_paatos_puuttuu(self):
        luo_kanta(self.hak, "flash", [("2026-12-28", "{}", None)], ["2026-12-28", "2026-12-29"])
        md = self.assertVika("flash: p\u00e4\u00e4t\u00f6s puuttuu")
        self.assertIn("| flash | 29.12.2026 | 1 | 0 | \u2013 | \u2013 |", md)

    def test_null_ehdotus_json_ja_sql(self):
        for ehdotus in ("null", None, " NULL ", ""):
            with self.subTest(ehdotus=ehdotus):
                luo_kanta(self.hak, "flash", [("2026-12-29", ehdotus, None)], ["2026-12-29"] * 2)
                self.assertVika("flash: ehdotus on null")

    def test_puuttuva_ja_rikkinainen_kanta(self):
        (self.hak / "salkku_flash.db").unlink()
        (self.hak / "salkku_pro.db").write_text(VUOTO * 200)
        md = self.assertVika("flash: kantaa ei voi lukea (OperationalError)", "pro: kantaa ei voi lukea (DatabaseError)")
        self.assertNotIn(VUOTO, md)
        self.assertFalse((self.hak / "salkku_flash.db").exists())

    def test_mahdoton_paiva_on_vika(self):
        luo_kanta(self.hak, "pro", [("2026-99-99", "{}", None)], [])
        self.assertVika("pro: kantaa ei voi lukea (ValueError)")

    def test_tyhja_hylkays_ei_ole_hylkays(self):
        luo_kanta(self.hak, "pro", [("2026-12-29", "{}", "")], ["2026-12-29"])
        self.assertIn("| pro | 29.12.2026 | 1 | 1 | ei | ei |", self.md())

    def test_ika_lasketaan_utc_paivasta(self):
        luo_data(self.hak, aika="2027-01-01T01:00:00+02:00")   # UTC 31.12. klo 23
        self.assertTrue(self.md().startswith("TILA: OK"))

    def test_kanta_avataan_vain_luku_tilassa(self):
        with mock.patch.object(kt.sqlite3, "connect", side_effect=sqlite3.OperationalError) as m:
            kt.lue_salkku(self.hak / "salkku_pro.db")
        self.assertTrue(m.call_args.args[0].endswith("salkku_pro.db?mode=ro&immutable=1"))

    def test_tyhja_kanta(self):
        luo_kanta(self.hak, "flash", [], [])
        self.assertVika("flash: ei datap\u00e4ivi\u00e4")

    def test_vanha_data_ja_tuleva_paiva(self):
        luo_data(self.hak, aika="2027-01-01T06:17:09+02:00")
        self.assertVika(*[f"{s}: data on vanhentunut (3 p\u00e4iv\u00e4\u00e4 kopiota vanhempi, terveess\u00e4 kopiossa enint\u00e4\u00e4n 2)" for s in kt.SALKUT])
        luo_data(self.hak, aika="2026-12-28T06:17:09+02:00")
        self.assertVika(*[f"{s}: datap\u00e4iv\u00e4 on kopion aikaa uudempi" for s in kt.SALKUT])

    def test_yhden_paivan_viive_on_terve(self):
        luo_data(self.hak, aika="2026-12-30T10:47:00+02:00")
        self.assertTrue(self.md().startswith("TILA: OK"))

    def test_aikaleima_puuttuu_tai_rikki(self):
        for sisalto in (None, "", VUOTO, "2026-12-31T06:17:09", "9999-12-31T23:00:00+00:00",
                        "0001-01-01T00:00:00+02:00"):
            with self.subTest(sisalto=sisalto):
                p = self.hak / "PAIVITETTY"
                p.unlink(missing_ok=True) if sisalto is None else p.write_text(sisalto)
                md = self.assertVika("kopion aikaleima puuttuu tai on virheellinen")
                self.assertTrue(md.startswith("TILA: VIKA\n"))
                self.assertNotIn(VUOTO, md)

    def test_kopion_vaihto_kesken_luvun_luetaan_uudelleen(self):
        vanha, uusi = (kt.datetime.fromisoformat(a) for a in ("2026-12-30T06:17:09+02:00", "2026-12-31T06:17:09+02:00"))
        with mock.patch.object(kt, "lue_kopioaika", side_effect=[vanha, uusi, uusi, uusi]) as m:
            aika, _salkut = kt.lue(self.hak, odota=lambda s: None)
        self.assertEqual((aika, m.call_count), (uusi, 4))

    def test_vuoto(self):
        """Tunnistettava teksti joka tekstikentassa, myos paivana: mikaan ei paady tulosteeseen."""
        for s in kt.SALKUT:
            luo_kanta(self.hak, s, [("2026-12-29", '{"' + VUOTO + '-ehdotus": 0.03}', VUOTO + "-syy"), (VUOTO + "-paiva", "{}", None)],
                      ["2026-12-29", "2026-12-29", VUOTO + "-paiva"])
        md = self.md()
        self.assertTrue(md.startswith("TILA: OK"))
        self.assertIn("| flash | 29.12.2026 | 2 | 1 | ei | kyll\u00e4 |", md)
        for ei in (VUOTO, "0.03", "987654", "876543"):
            self.assertNotIn(ei, md)

    def test_ei_kirjoita_datakansioon(self):
        ennen = {p.name: p.read_bytes() for p in self.hak.iterdir()}
        self.md()
        self.assertEqual({p.name: p.read_bytes() for p in self.hak.iterdir()}, ennen)

    def test_kuiva_ajo(self):
        ulos = io.StringIO()
        with contextlib.redirect_stdout(ulos):
            self.assertEqual(kt.main([str(self.hak)]), 0)
        self.assertEqual(ulos.getvalue(), self.md())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(kt.main([]), 2)


class NullSyy(unittest.TestCase):
    """A1453: null-ehdotus ei ole vika, kun paivan syy on kriitikko_hylkasi tai en_tieda."""
    SKEEMA = "CREATE TABLE paatos_syy (paiva TEXT PRIMARY KEY, syy TEXT NOT NULL)"   # sama kuin kauppatiimin paiva.py
    setUp, md, assertVika = Terveys.setUp, Terveys.md, Terveys.assertVika

    def kanta(self, syyt, kutsut=("2026-12-29",) * 2, skeema=SKEEMA):
        """syyt = [(paiva, syy), ...]; skeema None = vanha kanta ilman taulua."""
        for s in kt.SALKUT:
            luo_kanta(self.hak, s, [("2026-12-29", "null", "ehdotus ei ole sanakirja")], kutsut)
            if skeema:
                with closing(sqlite3.connect(self.hak / f"salkku_{s}.db")) as c, c:
                    c.execute(skeema)
                    if skeema == self.SKEEMA:
                        c.executemany("INSERT INTO paatos_syy VALUES (?,?)", syyt)

    def test_sallittu_syy_on_ok(self):
        for syy in ("kriitikko_hylkasi", "en_tieda"):
            with self.subTest(syy=syy):
                self.kanta([("2026-12-29", syy)])
                md = self.md()
                self.assertTrue(md.startswith("TILA: OK"), md)
                for s in kt.SALKUT:
                    self.assertIn(f"| {s} | 29.12.2026 | 2 | 1 | kyll\u00e4 | kyll\u00e4 |", md)

    def test_muu_tai_puuttuva_syy_on_vika(self):
        tapaukset = {"llm_virhe": [("2026-12-29", "llm_virhe")], "vastausvirhe": [("2026-12-29", "vastausvirhe")],
                     "tyhja": [("2026-12-29", "")], "ei rivia": [], "toinen paiva": [("2026-12-28", "en_tieda")]}
        for nimi, syyt in tapaukset.items():
            with self.subTest(nimi):
                self.kanta(syyt)
                self.assertVika("flash: ehdotus on null", "pro: ehdotus on null")

    def test_salkut_arvioidaan_erikseen(self):
        self.kanta([("2026-12-29", "en_tieda")])
        with closing(sqlite3.connect(self.hak / "salkku_pro.db")) as c, c:
            c.execute("UPDATE paatos_syy SET syy='llm_virhe'")
        self.assertVika("pro: ehdotus on null")

    def test_vanha_tai_vaara_skeema_ei_ole_lukuvirhe(self):
        for skeema in (None, "CREATE TABLE paatos_syy (vaara_sarake TEXT)"):
            with self.subTest(skeema=skeema):
                self.kanta([], skeema=skeema)
                self.assertVika("flash: ehdotus on null", "pro: ehdotus on null")

    def test_nolla_kutsua_on_vika_sallitullakin_syylla(self):
        for syy in ("kriitikko_hylkasi", "en_tieda"):
            with self.subTest(syy=syy):
                self.kanta([("2026-12-29", syy)], kutsut=())
                self.assertVika("flash: ei yht\u00e4\u00e4n LLM-kutsua", "pro: ei yht\u00e4\u00e4n LLM-kutsua")

    def test_syyn_teksti_ei_vuoda(self):
        self.kanta([("2026-12-29", VUOTO + "-syy")])
        self.assertNotIn(VUOTO, self.assertVika("flash: ehdotus on null", "pro: ehdotus on null"))


class Vienti(Pohja):
    def setUp(self):
        super().setUp()
        self.hak = Path(self.repo).parent / "kauppa"

    def loki(self):
        return subprocess.run(["git", "--git-dir", str(self.origin), "log", "--format=%s", "main"],
                              capture_output=True, text=True, check=True).stdout.splitlines()

    def tyopuu(self):
        return subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain"], capture_output=True, text=True, check=True).stdout

    def test_polku_on_sallittu(self):
        self.assertTrue(ajuri.sallittu_polku(kt.DOCS_POLKU))

    def test_sama_data_kahdesti_yksi_commit(self):
        luo_data(self.hak)
        self.assertTrue(ajuri.vie_kauppa_terveys(self.repo))
        with mock.patch.object(ajuri, "julkaise") as m:   # muuttumaton sisalto ei edes yrita julkaisua
            self.assertFalse(ajuri.vie_kauppa_terveys(self.repo))
        m.assert_not_called()
        self.assertEqual(self.loki(), ["claude-jono: kauppatiimin terveys", "alku"])

    def test_virhe_git_addin_jalkeen_siivoaa_indeksin(self):
        def kaadu(repo, polut, viesti):
            ajuri.git(repo, "add", "--", *map(str, polut))
            raise ajuri.JonoVirhe("x")
        luo_data(self.hak)
        for kierros in range(2):
            with mock.patch.object(ajuri, "julkaise", side_effect=kaadu), mock.patch("sys.stderr"):
                self.assertFalse(ajuri.vie_kauppa_terveys(self.repo))
            self.assertEqual(self.tyopuu(), "")
            if not kierros:
                self.assertTrue(ajuri.vie_kauppa_terveys(self.repo))
                luo_data(self.hak, aika="2027-01-01T06:17:09+02:00")

    def test_purku_ei_salli_poistoa_eika_muuta_laatutiedostoa(self):
        self.assertTrue(ajuri._purettava_muutos("M", kt.DOCS_POLKU))
        self.assertFalse(ajuri._purettava_muutos("D", kt.DOCS_POLKU))
        self.assertFalse(ajuri._purettava_muutos("M", "claude-jono/laatu/muu.md"))

    def test_ei_dataa_ei_committia_mutta_katoaminen_on_vika(self):
        self.assertFalse(ajuri.vie_kauppa_terveys(self.repo))
        self.assertEqual(self.loki(), ["alku"])
        luo_data(self.hak)
        self.assertTrue(ajuri.vie_kauppa_terveys(self.repo))
        self.hak.rename(self.hak.with_name("pois"))
        with mock.patch.object(kt.time, "sleep"):
            self.assertTrue(ajuri.vie_kauppa_terveys(self.repo))
        self.assertTrue((self.repo / kt.DOCS_POLKU).read_text(encoding="utf-8").startswith("TILA: VIKA\n"))

    def test_julkaisuvirhe_ei_nosta_ja_tyopuu_jaa_puhtaaksi(self):
        """Seka uusi etta jo julkaistu tiedosto palautetaan."""
        luo_data(self.hak)
        for kierros in ("uusi", "muutettu"):
            with self.subTest(kierros), mock.patch.object(ajuri, "julkaise", side_effect=ajuri.JonoVirhe("x")), mock.patch("sys.stderr"):
                self.assertFalse(ajuri.vie_kauppa_terveys(self.repo))
            self.assertEqual(self.tyopuu(), "")
            if kierros == "uusi":
                self.assertTrue(ajuri.vie_kauppa_terveys(self.repo))
                luo_data(self.hak, aika="2027-01-01T06:17:09+02:00")

    def test_lukuvirhe_ei_nosta(self):
        luo_data(self.hak)
        with mock.patch.object(kt, "renderoi", side_effect=RuntimeError(VUOTO)), \
                contextlib.redirect_stderr(io.StringIO()) as virhe:
            self.assertFalse(ajuri.vie_kauppa_terveys(self.repo))
        self.assertIn("RuntimeError", virhe.getvalue())
        self.assertNotIn(VUOTO, virhe.getvalue())
        self.assertEqual(self.tyopuu(), "")

    def test_main_vie_vain_kaistalta_1(self):
        luo_data(self.hak)
        for kaista, commitit in ((2, 1), (1, 2)):
            with mock.patch.dict(os.environ, {"CLAUDEJONO_REPO": str(self.repo), "CLAUDEJONO_TYOHAK": str(self.tmp)}), \
                    mock.patch.object(ajuri, "aja", return_value="valmis"), mock.patch.object(ajuri, "tarkista_kaista"), \
                    mock.patch.object(ajuri, "varjoarvioija", return_value=None), \
                    mock.patch.object(ajuri, "vie_telegram_kirjaus"), mock.patch.object(ajuri, "siivoa_koeymparistot"), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ajuri.main(["ajo", "--kaista", str(kaista)]), 0)
            self.assertEqual(len(self.loki()), commitit)


if __name__ == "__main__":
    unittest.main()
