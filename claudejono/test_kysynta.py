"""Kysyntaportin testit: Kayttaja-rivi, aiheen varastoraja, varastokansio ja kytkenta itsesuunnitteluun."""
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from claudejono import ajuri, kysynta
from claudejono.test_ajuri import Pohja

TANAAN = date(2026, 12, 28)
OK = "# T\nTavoite: yllapito\nKayttaja: Tony | 2026-12-30\n"


def tee_tehtavat(repo, nimet):
    hak = Path(repo) / "claude-jono" / "tehtavat"
    hak.mkdir(parents=True, exist_ok=True)
    for n in nimet:
        (hak / n).write_text("x\n", encoding="utf-8")


class Aihe(unittest.TestCase):
    def test_tunnettu_aihe_nimesta(self):
        self.assertEqual(kysynta.aihe("varjo-ctf-29-koodaukset-keskitaso"), "varjo-ctf")
        self.assertEqual(kysynta.aihe("varjo-ctf-29-ristitarkistus"), "varjo-ctf")
        self.assertEqual(kysynta.aihe("aanikirja-50-faktantarkastus"), "aanikirja-faktantarkastus")
        self.assertEqual(kysynta.aihe("pr-590-a29e477"), "pr")
        self.assertEqual(kysynta.aihe("123"), "123")


class KayttajaRivi(unittest.TestCase):
    def test_tunnettu_kelvollinen(self):
        tulos, syy = kysynta.kayttaja(OK, TANAAN)
        self.assertIsNone(syy)
        self.assertEqual(tulos, ("Tony", date(2026, 12, 30)))

    def test_tunnettu_aakkoset_ja_korostus(self):
        tulos, syy = kysynta.kayttaja("**K\u00e4ytt\u00e4j\u00e4:** pilvi-Claude (aamukatsaus) | 2026-12-28", TANAAN)
        self.assertIsNone(syy)
        self.assertEqual(tulos[1], TANAAN)

    def test_virhe_rivi_puuttuu(self):
        self.assertIn("puuttuu", kysynta.kayttaja("# T\nHyoty: joku lukee", TANAAN)[1])

    def test_virhe_ilman_paivaa(self):
        self.assertIn("puuttuu", kysynta.kayttaja("Kayttaja: Tony", TANAAN)[1])

    def test_virhe_epamaarainen_kayttaja(self):
        for kuka in ("joku", "Kaikki", "TBD"):
            self.assertIn("epamaarainen", kysynta.kayttaja(f"Kayttaja: {kuka} | 2026-12-30", TANAAN)[1])

    def test_virhe_mennyt_ja_liian_kaukana(self):
        self.assertIn("mennyt", kysynta.kayttaja("Kayttaja: Tony | 2026-12-27", TANAAN)[1])
        self.assertIn("yli 14", kysynta.kayttaja("Kayttaja: Tony | 2027-01-12", TANAAN)[1])
        self.assertIsNone(kysynta.kayttaja("Kayttaja: Tony | 2027-01-11", TANAAN)[1])

    def test_virhe_mahdoton_paiva(self):
        self.assertIn("ei ole paivamaara", kysynta.kayttaja("Kayttaja: Tony | 2026-13-45", TANAAN)[1])


class Varastoraja(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())

    def test_tunnettu_ikkuna_laskee_vain_seitseman_paivaa_ja_saman_aiheen(self):
        tee_tehtavat(self.repo, ["2026-12-21-01-auto-varjo-ctf-1-a.md",     # 8 pv sitten: ei mukana
                                 "2026-12-22-01-auto-varjo-ctf-2-a.md", "2026-12-28-02-auto-varjo-ctf-3-ristitarkistus.md",
                                 "2026-12-28-03-auto-varjo-verrokki-v7.md", "2026-12-28-04-varjo-ctf-kasin.md"])
        self.assertEqual(kysynta.aiheen_maara(self.repo, "varjo-ctf", TANAAN), 2)

    def test_raja_tayttyy(self):
        tee_tehtavat(self.repo, [f"2026-12-28-{i:02d}-auto-aanikirja-{i}-faktantarkastus.md" for i in range(1, 9)])
        syy = kysynta.tarkista(self.repo, "aanikirja-9-faktantarkastus", OK, TANAAN)
        self.assertIn("varastoraja", syy)
        self.assertIn("aanikirja-faktantarkastus", syy)
        self.assertIsNone(kysynta.tarkista(self.repo, "openclaw-paivitys", OK, TANAAN))

    def test_saman_eran_ehdotukset_lasketaan(self):
        tee_tehtavat(self.repo, [f"2026-12-28-{i:02d}-auto-openclaw-paivitys-{i}.md" for i in range(1, 8)])
        self.assertIsNone(kysynta.tarkista(self.repo, "openclaw-paivitys-8", OK, TANAAN))
        self.assertIn("varastoraja", kysynta.tarkista(self.repo, "openclaw-paivitys-9", OK, TANAAN, {"openclaw-paivitys": 1}))

    def test_pr_korjaukset_eivat_kuulu_rajaan(self):
        tee_tehtavat(self.repo, [f"2026-12-28-{i:02d}-auto-pr-{600 + i}-abc1234.md" for i in range(1, 12)])
        self.assertIsNone(kysynta.tarkista(self.repo, "pr-650-def5678", OK, TANAAN))

    def test_tunnettu_ctf_varasto_taynna_vaikka_aiheraja_ei(self):
        hak = self.repo / "claude-jono" / "varjo" / "ehdotetut"
        hak.mkdir(parents=True)
        for i in range(5):
            (hak / f"ctf-{30 + i}.md").write_text("x")
            (hak / f"ratkaisut-ctf-{30 + i}.txt").write_text("x")   # ei lasketa
        self.assertIn("varasto taynna", kysynta.tarkista(self.repo, "varjo-ctf-40-rsa", OK, TANAAN))
        (hak / "ctf-34.md").unlink()
        self.assertIsNone(kysynta.tarkista(self.repo, "varjo-ctf-40-rsa", OK, TANAAN))

    def test_nimen_vaihto_ei_ohita_tunnettua_varastoa(self):
        hak = self.repo / "claude-jono" / "varjo" / "ehdotetut"
        hak.mkdir(parents=True)
        for i in range(5):
            (hak / f"ctf-{30 + i}.md").write_text("x")
        teksti = OK + "Tee uusi haaste kansioon claude-jono/varjo/ehdotetut/.\n"
        self.assertIn("varasto taynna", kysynta.tarkista(self.repo, "varjo-haaste-rsa", teksti, TANAAN))

    def test_varasto_rivi(self):
        hak = self.repo / "claude-jono" / "luonnokset"
        hak.mkdir(parents=True)
        for i in range(5):
            (hak / f"l{i}.md").write_text("x")
        self.assertIn("varasto taynna", kysynta.tarkista(self.repo, "linkedin-luonnos", OK + "Varasto: claude-jono/luonnokset\n", TANAAN))
        self.assertIsNone(kysynta.tarkista(self.repo, "linkedin-luonnos", OK + "Varasto: claude-jono/ei-ole\n", TANAAN))

    def test_virhe_varasto_polku_ulos_reposta(self):
        for polku in ("../../etc", "/etc"):
            self.assertIn("ei kelpaa", kysynta.tarkista(self.repo, "x-y", OK + f"Varasto: {polku}\n", TANAAN))

    def test_virhe_kayttaja_tarkistetaan_ensin(self):
        self.assertIn("Kayttaja-rivi", kysynta.tarkista(self.repo, "x-y", "# T\nTavoite: yllapito\n", TANAAN))


class Suunnittelussa(Pohja):
    """Kytkenta ajuriin: portti koskee vain ALKAA-paivan jalkeisia kierroksia ja kirjaa pudotuksen."""
    NYT = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)

    def aja_suunnittelu(self, vastaus, nyt=None):
        def f(kom, **kw):
            return subprocess.CompletedProcess(kom, 0, json.dumps({"subtype": "success", "result": json.dumps(vastaus)}), "")
        virhe = io.StringIO()
        with contextlib.redirect_stderr(virhe):
            v = ajuri.suunnittele(self.repo, self.tmp, {}, f, nyt=nyt or self.NYT)
        return v, virhe.getvalue()

    def test_ilman_kayttajarivia_pudotetaan(self):
        v, virhe = self.aja_suunnittelu({"tehtavat": [{"nimi": "a", "sisalto": "# A\nTavoite: yllapito"},
                                                      {"nimi": "b", "sisalto": OK}], "tonylle": ""})
        self.assertIn("auto-b.md", v)
        self.assertNotIn("auto-a.md", v)
        self.assertIn("'a': kysyntaportti: Kayttaja-rivi puuttuu", virhe)

    def test_ennen_alkupaivaa_portti_ei_koske(self):
        v, virhe = self.aja_suunnittelu({"tehtavat": [{"nimi": "a", "sisalto": "# A\nTavoite: yllapito"}], "tonylle": ""},
                                        nyt=datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc))
        self.assertIn("auto-a.md", v)
        self.assertNotIn("kysyntaportti", virhe)

    def test_ctf_varasto_taynna_pudottaa_ja_jono_jaa_tyhjaksi(self):
        hak = self.repo / "claude-jono" / "varjo" / "ehdotetut"
        hak.mkdir(parents=True)
        for i in range(21):
            (hak / f"ctf-{18 + i}.md").write_text("x")
        v, virhe = self.aja_suunnittelu({"tehtavat": [{"nimi": "varjo-ctf-40-rsa", "sisalto": OK},
                                                      {"nimi": "varjo-ctf-40-ristitarkistus", "sisalto": OK}], "tonylle": ""})
        self.assertEqual(v, "jono tyhja (ei uusia tehtavia)")
        self.assertEqual(virhe.count("varasto taynna"), 2)
        self.assertIn("sisaltaa 21 odottavaa", virhe)

    def test_ei_tyota_on_sallittu_vastaus(self):
        v, _ = self.aja_suunnittelu({"tehtavat": [], "tonylle": "", "ei_tyota": "Varasto t\u00e4ynn\u00e4,\nei avoimia PR:i\u00e4"})
        self.assertTrue(v.startswith("jono lepaa (ei hyodyllista tyota: Varasto t\u00e4ynn\u00e4,?ei avoimia"), v)
        self.assertTrue(v.startswith("jono"))   # elonmerkki kulkee kuten tyhjalla jonolla
        self.assertNotIn("\n", v)

    def test_tyhja_lista_ilman_perustelua_kuten_ennen(self):
        v, _ = self.aja_suunnittelu({"tehtavat": [], "tonylle": ""})
        self.assertEqual(v, "jono tyhja (ei uusia tehtavia)")

    def test_ei_tyota_ei_ohita_tehtavia(self):
        v, _ = self.aja_suunnittelu({"tehtavat": [{"nimi": "b", "sisalto": OK}], "tonylle": "", "ei_tyota": "x"})
        self.assertIn("auto-b.md", v)

    def test_suunnitteluohje_kertoo_portin_saannot(self):
        ohje = ajuri.SUUNNITTELU.read_text(encoding="utf-8")
        self.assertIn("Kayttaja: <kuka> | <YYYY-MM-DD>", ohje)
        self.assertIn(f"enintaan {kysynta.AIHE_MAX_7PV} itse keksittya tehtavaa {kysynta.AIHE_IKKUNA_PV} paivassa", ohje)
        self.assertIn(f"enintaan {kysynta.KAYTTO_PAIVIA_MAX} paivan paassa", ohje)
        self.assertIn(f"odottaa jo {kysynta.VARASTO_MAX}", ohje)
        self.assertIn('"ei_tyota"', ohje)


if __name__ == "__main__":
    unittest.main()
