"""docs-ulos: ohjauspolut eivat ole agentin kirjoitettavissa, eika repoon committoitu linkki vie kirjoitusta repon ulkopuolelle."""
import os
import tempfile
import unittest
from pathlib import Path

from claudejono import ajuri


class Ohjauspolut(unittest.TestCase):
    def test_virhe_ohjauspolku_ei_kelpaa(self):
        for p in ("claude-jono/varjo/tehtavat/uusi.md", "claude-jono/varjo/tulokset.txt",
                  "claude-jono/yllapito/tehtavat/lue-jotain.md", "claude-jono/yllapito/muutokset/x/muutos.json",
                  "claude-jono/yllapito/muutokset/jatka.txt", "claude-jono/yllapito/jatka.txt",
                  "claude-jono/laatu/pyynto.txt", "claude-jono/laatu/vastaus.txt",
                  "claude-jono/pohdinta-vastaukset.md", "claude-jono/faktat.md",
                  "claude-jono/valitavoitteet.md", "claude-jono/palaute.md",
                  "claude-jono/valvonta/kuitatut.txt", "claude-jono/valvonta/halytykset.txt",
                  "claude-jono/valvonta/halytyspeili-asennettu.txt", "claude-jono/valvonta/tila.json",
                  "claude-jono/fable/LUEMINUT.md"):
            self.assertFalse(ajuri.vapaa_docs_polku(p), p)
            self.assertFalse(ajuri.sallittu_polku(p), p)

    def test_tunnettu_tavalliset_polut_kelpaavat_yha(self):
        for p in ("claude-jono/suunnitelmat/x.md", "claude-jono/varjo/ehdotetut/ctf-40.md", "claude-jono/varjo/tarkistukset/a.md",
                  "claude-jono/yllapito/2026-12-22-lista.csv", "claude-jono/laatu/vertailu.md", "claude-jono/tulostaulu.md",
                  "claude-jono/to-haku/seuranta.md", "claude-jono/skriptit/x/ohje.sh.txt", "koulu/a.md",
                  "claude-jono/fable/82-raportti.md", "claude-jono/valvontaraportti.md"):
            self.assertTrue(ajuri.vapaa_docs_polku(p), p)

    def test_ohjauspolut_ovat_jonon_alla(self):
        for p in ajuri.OHJAUSPOLUT:
            self.assertTrue(p.startswith(ajuri.JONO + "/"), p)


class LinkkiRepossa(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        self.repo = self.t / "docs"
        self.ulkona = self.t / "ulkona"
        self.kaista = self.t / "kaista"
        (self.repo / "claude-jono").mkdir(parents=True)
        self.ulkona.mkdir()

    def kirjoita(self, suht, teksti="x"):
        p = self.kaista / ajuri.DOCS_ULOS / suht
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(teksti, encoding="utf-8")

    def poimi(self):
        ohitetut = []
        kopioidut = ajuri.poimi_docs_ulos(self.kaista, self.repo, {}, ohitetut=ohitetut)
        return [str(k.relative_to(self.repo)) for k in kopioidut], ohitetut

    def test_virhe_hakemistolinkki_repossa_ei_vie_ulos(self):
        os.symlink(self.ulkona, self.repo / "claude-jono" / "linkki")
        self.kirjoita("claude-jono/linkki/a.md")
        self.kirjoita("claude-jono/linkki/ali/b.md")
        kopioidut, ohitetut = self.poimi()
        self.assertEqual(kopioidut, [])
        self.assertEqual(os.listdir(self.ulkona), [])          # ei tiedostoa eika mkdir:n luomaa alihakemistoa
        self.assertEqual(sorted(p for p, _ in ohitetut), ["claude-jono/linkki/a.md", "claude-jono/linkki/ali/b.md"])

    def test_virhe_tiedostolinkki_kohteena(self):
        (self.ulkona / "salainen.md").write_text("alkuperainen", encoding="utf-8")
        os.symlink(self.ulkona / "salainen.md", self.repo / "claude-jono" / "a.md")
        self.kirjoita("claude-jono/a.md", "uusi")
        kopioidut, ohitetut = self.poimi()
        self.assertEqual(kopioidut, [])
        self.assertEqual((self.ulkona / "salainen.md").read_text(encoding="utf-8"), "alkuperainen")
        self.assertEqual(ohitetut, [("claude-jono/a.md", "kohde on symlinkki")])

    def test_tunnettu_tavallinen_kirjoitus_toimii(self):
        self.kirjoita("claude-jono/suunnitelmat/uusi/a.md", "sisalto")
        kopioidut, ohitetut = self.poimi()
        self.assertEqual(kopioidut, ["claude-jono/suunnitelmat/uusi/a.md"])
        self.assertEqual(ohitetut, [])
        self.assertEqual((self.repo / "claude-jono/suunnitelmat/uusi/a.md").read_text(encoding="utf-8"), "sisalto")

    def test_ohjauspolku_ohitetaan_ja_kerrotaan(self):
        self.kirjoita("claude-jono/varjo/tehtavat/uusi.md")
        self.kirjoita("claude-jono/faktat.md")
        kopioidut, ohitetut = self.poimi()
        self.assertEqual(kopioidut, [])
        self.assertEqual(sorted(p for p, _ in ohitetut), ["claude-jono/faktat.md", "claude-jono/varjo/tehtavat/uusi.md"])
        self.assertFalse((self.repo / "claude-jono/faktat.md").exists())


if __name__ == "__main__":
    unittest.main()
