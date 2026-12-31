"""docs-ulos: pudotettu tiedosto sailyy ajurin tilakansiossa (tulos 2026-12-30-05: nelja tiedostoa poistettiin paatteen takia)."""
import errno
import hashlib
import io
import json
import os
import stat
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from claudejono import ajuri
from claudejono.test_ajuri import Pohja as AjuriPohja

TEHTAVA = "2026-11-03-05-porttipatteri-rakennus.md"      # paiva ennen uudempia tehtavaportteja, kuten test_ajuri
PAKETTI = "2026-11-03-05-porttipatteri-rakennus.tar"
KANSIO = "claude-jono/skriptit/porttipatteri-3012/"
# Samat nelja nimea, jotka putosivat 30.12.2026. Sisallossa on tavuja, jotka tekstikasittely muuttaisi.
PUDONNEET = {KANSIO + "haasteet-oletus.tsv": b"a\tb\r\n", KANSIO + "koonti.py": b"print('x')\n\x00\xff",
             KANSIO + "porttipatteri.sh": b"#!/bin/sh\nexit 0", KANSIO + "test_porttipatteri.py": "# \u00e4\u00f6\n".encode()}


def tiivisteet(tiedostot):
    return {nimi: hashlib.sha256(data).hexdigest() for nimi, data in tiedostot.items()}


def paketin_tiivisteet(polku):
    with tarfile.open(polku) as tf:
        return tiivisteet({m.name[2:]: tf.extractfile(m).read() for m in tf.getmembers() if m.isreg()})


class AjoTesti(AjuriPohja):
    """Koko ajo aja()-funktion kautta: oikea tar, oikea git-repo ja tuloksen huomautus."""

    def aja_ulos(self, tiedostot, linkit=()):
        self.lisaa_tehtava(TEHTAVA)

        def f(kom, **kw):
            ulos = Path(kw["cwd"]) / ajuri.DOCS_ULOS
            for nimi, data in tiedostot.items():
                (ulos / nimi).parent.mkdir(parents=True, exist_ok=True)
                (ulos / nimi).write_bytes(data)
            for nimi, kohde in linkit:
                (ulos / nimi).parent.mkdir(parents=True, exist_ok=True)
                (ulos / nimi).symlink_to(kohde)
            self.ulos = ulos
            return subprocess.CompletedProcess(kom, 0, json.dumps(
                {"subtype": "success", "result": "Tehty.\n\nTodennettu k\u00e4yt\u00f6ss\u00e4: testit l\u00e4pi"}), "")
        self.viesti = ajuri.aja(self.repo, self.tmp, env={"CLAUDEJONO_ITSESUUNNITTELU": "0"}, suorita=f)
        self.assertFalse(self.ulos.exists())
        return (self.repo / ajuri.JONO / "tulokset" / TEHTAVA).read_text(encoding="utf-8")

    @property
    def kansio(self):
        return self.tmp / "docs-ulos-sailytys"

    def test_virhe_pudonneet_sailyvat_tavulleen_ja_tulos_kertoo_paikan(self):
        tulos = self.aja_ulos(dict(PUDONNEET, **{KANSIO + "LUEMINUT.md": b"ohje\n"}))
        paketti = self.kansio / PAKETTI
        self.assertTrue(paketti.is_file(), "pudotetut tiedostot katosivat")
        saatu = paketin_tiivisteet(paketti)
        for nimi, tiiviste in tiivisteet(PUDONNEET).items():
            self.assertEqual(saatu[nimi], tiiviste, nimi)
        self.assertIn(f"`{paketti}`", tulos)
        self.assertNotIn("poistettiin", tulos)
        self.assertIn("- Tila: KESKEN", tulos)
        # Docs-repoon menee vain sallittu tiedosto, eika pakettia committoida.
        self.assertEqual([p.name for p in (self.repo / KANSIO).iterdir()], ["LUEMINUT.md"])
        seuratut = subprocess.run(["git", "-C", str(self.repo), "ls-files"], capture_output=True, text=True, check=True).stdout
        self.assertNotIn(".tar", seuratut)

    def test_virhe_huomautus_ei_nimea_konetta(self):
        # PR #663:n tarkastus: kovakoodattu konenimi on vaara heti, kun ajuri siirretaan. Polku kertoo paikan.
        for paketti in (Path("/var/lib/claude-jono") / ajuri.DOCS_SAILYTYS / PAKETTI, None):
            huom = ajuri.docs_ohitus_huom([(KANSIO + "koonti.py", "polku tai paate ei sallittu")], paketti)
            self.assertNotRegex(huom, r"(?i)\bCT[ -]?\d+")
            if paketti:
                self.assertIn(f"on tallessa: `{paketti}`", huom)

    def test_virhe_yli_20_tiedostoa_sailyy(self):
        tiedostot = {f"claude-jono/muistiot/m{i:02d}.md": b"%d" % i for i in range(ajuri.DOCS_MAX_TIEDOSTOJA + 1)}
        tulos = self.aja_ulos(tiedostot)
        self.assertEqual(paketin_tiivisteet(self.kansio / PAKETTI), tiivisteet(tiedostot))
        self.assertIn(PAKETTI, tulos)
        self.assertFalse((self.repo / "claude-jono/muistiot").exists())

    def test_symlinkin_kohdetta_ei_lueta(self):
        salainen = self.tmp / "salainen.txt"
        salainen.write_bytes(b"EI-SAA-NAKYA")
        self.aja_ulos({}, linkit=[("claude-jono/linkki.md", salainen)])
        with tarfile.open(self.kansio / PAKETTI) as tf:
            self.assertTrue(tf.getmember("./claude-jono/linkki.md").issym())
        self.assertNotIn(b"EI-SAA-NAKYA", (self.kansio / PAKETTI).read_bytes())

    def test_tavallinen_ajo_ei_jata_mitaan(self):
        tulos = self.aja_ulos({"claude-jono/muistiot/m.md": b"muistio\n"})
        self.assertIn("- Tila: VALMIS", tulos)
        self.assertFalse(self.kansio.exists())

    def test_pelkka_hylatty_virheloki_ei_sailyta(self):
        self.aja_ulos({"claude-jono/virheloki.md": "## 8.11.2026 \u2013 x\n- Mit\u00e4: vain tama\n".encode()})
        self.assertIn("virheloki hyl\u00e4tty", self.viesti)
        self.assertFalse(self.kansio.exists())

    def test_tayden_levyn_virhe_ei_kaada_ajoa_ja_huomautus_on_tosi(self):
        with mock.patch.object(ajuri.os, "replace", side_effect=OSError(errno.ENOSPC, "taynna")):
            tulos = self.aja_ulos(PUDONNEET)
        self.assertIn("poistettiin", tulos)
        self.assertNotIn(PAKETTI, tulos)
        self.assertIn("- Tila: KESKEN", tulos)
        self.assertEqual(list(self.kansio.iterdir()), [])      # keskenerainen tiedosto ei jaa levylle

    def test_sailytyspaikka_tukossa_ei_kaada_ajoa(self):
        self.kansio.write_text("tiedosto kansion tilalla")
        self.assertIn("poistettiin", self.aja_ulos(PUDONNEET))


class PoimintaTesti(unittest.TestCase):
    def poimi(self, vastaus):
        saadut = []
        with tempfile.TemporaryDirectory() as d:
            kaista = Path(d) / "k"
            ajuri.valmistele_docs_ulos(kaista, {})
            ohitetut = []
            ajuri.poimi_docs_ulos(kaista, Path(d) / "repo", {}, suorita=lambda *a, **k: vastaus, ohitetut=ohitetut, sailyta=saadut.append)
            self.assertFalse((kaista / ajuri.DOCS_ULOS).exists())
        self.assertTrue(ohitetut)
        return saadut

    def test_liian_suuri_virta_ei_sailyteta(self):
        raja = ajuri.DOCS_MAX_TIEDOSTOJA * ajuri.DOCS_MAX_TAVUA * 2
        self.assertEqual(self.poimi(SimpleNamespace(returncode=0, stdout=b"x" * (raja + 1))), [])

    def test_lukuvirhe_ja_rikkinainen_virta_ei_sailyteta(self):
        self.assertEqual(self.poimi(SimpleNamespace(returncode=2, stdout=b"osa")), [])
        self.assertEqual(self.poimi(SimpleNamespace(returncode=0, stdout=b"ei tar")), [])

    def test_iso_tiedosto_virran_rajoissa_sailyy(self):
        b = io.BytesIO()
        with tarfile.open(fileobj=b, mode="w") as tf:
            ti = tarfile.TarInfo("./claude-jono/iso.md")
            ti.size = ajuri.DOCS_MAX_TAVUA + 1
            tf.addfile(ti, io.BytesIO(b"x" * ti.size))
        self.assertEqual(self.poimi(SimpleNamespace(returncode=0, stdout=b.getvalue())), [b.getvalue()])


class SailytysTesti(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tila = Path(d.name)
        self.kansio = self.tila / "docs-ulos-sailytys"

    def sailyta(self, i, data=b"x"):
        polku = ajuri.sailyta_docs_ulos(self.tila, f"2026-12-30-{i:02d}-t.md", data)
        os.utime(polku, (1000 + i, 1000 + i))
        return polku

    def test_11_paketti_poistaa_vanhimman_eika_vieraita(self):
        self.sailyta(1)
        vieraat = ["muistio.txt", "varmuus.tar", "2026-12-30-01-t.tar.gz"]
        for nimi in vieraat:
            (self.kansio / nimi).write_text("vieras")
            os.utime(self.kansio / nimi, (1, 1))
        (self.kansio / "2026-01-01-01-kansio.tar").mkdir()
        (self.kansio / "2026-01-01-02-linkki.tar").symlink_to(self.kansio / "muistio.txt")
        for i in range(2, 12):
            self.sailyta(i)
        self.assertEqual(sorted(p.name for p in self.kansio.iterdir()),
                         sorted(vieraat + ["2026-01-01-01-kansio.tar", "2026-01-01-02-linkki.tar"]
                                + [f"2026-12-30-{i:02d}-t.tar" for i in range(2, 12)]))

    def test_uusin_sailyy_vaikka_kello_olisi_siirtynyt(self):
        for i in range(1, 11):
            os.utime(self.sailyta(i), (9_999_999_999, 9_999_999_999))
        self.assertTrue(self.sailyta(11).is_file())
        self.assertEqual(len(list(self.kansio.iterdir())), ajuri.DOCS_SAILYTYS_MAX)

    def test_siivouksen_virhe_ei_kumoa_tallennusta(self):
        for i in range(1, 11):
            self.sailyta(i)
        with mock.patch.object(ajuri, "_siivoa_sailytys", side_effect=PermissionError()):
            self.assertTrue(ajuri.sailyta_docs_ulos(self.tila, "2026-12-30-11-t.md", b"x").is_file())

    def test_kesken_jaanyt_tallennus_siivotaan(self):
        self.sailyta(1)
        (self.kansio / "2026-12-30-02-t.tar.osa").write_bytes(b"puolikas")
        (self.kansio / "vieras.osa").write_bytes(b"vieras")
        self.sailyta(3)
        self.assertEqual(sorted(p.name for p in self.kansio.iterdir()), ["2026-12-30-01-t.tar", "2026-12-30-03-t.tar", "vieras.osa"])

    def test_oikeudet_agentin_ryhma_saa_lukea_muut_eivat(self):
        kayttaja = ajuri.pwd.getpwuid(os.getuid()).pw_name
        polku = ajuri.sailyta_docs_ulos(self.tila, "2026-12-30-01-t.md", b"x", kayttaja)
        self.assertEqual(stat.S_IMODE(polku.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(self.kansio.stat().st_mode), 0o750)
        self.assertEqual(polku.stat().st_gid, ajuri.pwd.getpwnam(kayttaja).pw_gid)

    def test_sama_tehtava_uudelleen_korvaa_paketin(self):
        self.sailyta(1, b"vanha")
        self.assertEqual(self.sailyta(1, b"uusi").read_bytes(), b"uusi")
        self.assertEqual(len(list(self.kansio.iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
