"""Tyokalukirjasto v0: lataaja, sha-kuittaus ja eristetty ajo (aivo/tyokalukirjasto.py).

Testit rakentavat oikean tilapaisen git-kirjaston (testityokalu csv_yhteenveto, keksitty data) ja kulkevat
paaohjelman main() kautta: myonteinen ajo kirjoittaa tulostiedoston, kielteiset hylataan ennen ajoa (kuittaamaton
sha, kielletty tuonti, polku tyokansion ulkopuolelle myos symlinkilla) tai ajossa (aikaraja, suora avaus ulos).
Merkinta: ei evaliin (V5), data on keksittya.
"""

import contextlib
import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from aivo import tyokalukirjasto as tk
from aivo import tyokaluajo_lapsi

CSV_YHTEENVETO_JSON = {
    "nimi": "csv_yhteenveto",
    "kuvaus": "Tyokansion CSV-tiedoston sarakkeet, rivimaara ja numerosarakkeiden min, max ja keskiarvo.",
    "syotteet": {"tiedosto": {"tyyppi": "polku", "pakollinen": True, "kuvaus": "CSV-tiedosto tyokansiossa"}},
}

CSV_YHTEENVETO_PY = '''"""csv_yhteenveto: sarakkeiden nimet, rivimaara ja numerosarakkeiden min/max/keskiarvo."""
from csv import DictReader
from statistics import mean


def _luku(arvo):
    try:
        return float(arvo)
    except ValueError:
        return None


def aja(syote, tyokansio):
    with open(syote["tiedosto"], newline="", encoding="utf-8") as f:
        rivit = list(DictReader(f))
        sarakkeet = list(rivit[0].keys()) if rivit else []
    numerot = {}
    for s in sarakkeet:
        arvot = [_luku(r[s]) for r in rivit]
        if arvot and all(a is not None for a in arvot):
            numerot[s] = {"min": min(arvot), "max": max(arvot), "keskiarvo": round(mean(arvot), 4)}
    return {"sarakkeet": sarakkeet, "rivimaara": len(rivit), "numerosarakkeet": numerot}
'''

KEKSITTY_CSV = "tuote,kpl,hinta\nomena,3,0.5\npaaryna,5,0.75\nluumu,10,0.2\n"

GIT_YMP = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "testi", "GIT_AUTHOR_EMAIL": "testi@example.invalid",
           "GIT_COMMITTER_NAME": "testi", "GIT_COMMITTER_EMAIL": "testi@example.invalid", "LC_ALL": "C"}


def git(kansio, *argit):
    return subprocess.run(["git", "-C", str(kansio)] + list(argit), env=GIT_YMP, check=True,
                          capture_output=True).stdout.decode().strip()


class Pohja(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._siivoa)
        juuri = Path(self._tmp.name)
        self.kirjasto = juuri / "kirjasto"
        self.tyokansio = juuri / "tyo"
        self.tuloskansio = juuri / "tulos"
        self.kuittauskansio = juuri / "kuittaus"
        for k in (self.kirjasto, self.tyokansio, self.tuloskansio, self.kuittauskansio):
            k.mkdir()
        (self.tyokansio / "data.csv").write_text(KEKSITTY_CSV, encoding="utf-8")
        (juuri / "ulkona.csv").write_text("salainen,1\n", encoding="utf-8")
        self.ulkona = juuri / "ulkona.csv"
        git(self.kirjasto, "init", "-q", "-b", "main")
        self.lisaa_tyokalu("csv_yhteenveto", CSV_YHTEENVETO_JSON, CSV_YHTEENVETO_PY)
        self.sha = self.commit()
        self.kuittaus = self.kuittauskansio / "kuittaukset"

    def _siivoa(self):
        for k in (self.kuittauskansio,):
            if k.exists():
                os.chmod(k, 0o700)
                for t in k.iterdir():
                    os.chmod(t, 0o600)
        self._tmp.cleanup()

    def lisaa_tyokalu(self, nimi, maarittely, lahde):
        kansio = self.kirjasto / "tyokalut" / nimi
        kansio.mkdir(parents=True, exist_ok=True)
        (kansio / "tyokalu.json").write_text(json.dumps(maarittely), encoding="utf-8")
        (kansio / "tyokalu.py").write_text(lahde, encoding="utf-8")

    def commit(self):
        git(self.kirjasto, "add", "-A")
        git(self.kirjasto, "commit", "-q", "-m", "tyokalu")
        return git(self.kirjasto, "rev-parse", "HEAD")

    def kuittaa(self, *shat):
        """Kuittaustiedosto kuten Tony kirjoittaa sen; lukittu niin, ettei ajaja voi muokata sita."""
        if self.kuittaus.exists():
            os.chmod(self.kuittauskansio, 0o700)
            os.chmod(self.kuittaus, 0o600)
        self.kuittaus.write_text("# Tonyn kuittaukset\n" + "".join("kyll\u00e4 %s\n" % s for s in shat), encoding="utf-8")
        os.chmod(self.kuittaus, 0o444)
        os.chmod(self.kuittauskansio, 0o555)

    def main(self, *argit):
        ulos = io.StringIO()
        with contextlib.redirect_stdout(ulos):
            rc = tk.main(list(argit))
        return rc, ulos.getvalue().strip()

    def aja_main(self, syote, tyokalu="csv_yhteenveto", aikaraja="10"):
        return self.main("aja", "--kirjasto", str(self.kirjasto), "--kuittaus", str(self.kuittaus),
                         "--tyokalu", tyokalu, "--syote", json.dumps(syote), "--tyokansio", str(self.tyokansio),
                         "--tuloskansio", str(self.tuloskansio), "--aikaraja", aikaraja)

    def tulostiedostot(self):
        return sorted(p for p in self.tuloskansio.iterdir() if p.suffix == ".json")


class MyonteinenAjo(Pohja):
    def test_kuitattu_kirjasto_ajaa_csv_yhteenvedon_ja_kirjoittaa_tulostiedoston(self):
        self.kuittaa(self.sha)
        rc, ulos = self.aja_main({"tiedosto": "data.csv"})
        self.assertEqual(rc, 0, ulos)
        [polku] = self.tulostiedostot()
        self.assertEqual(ulos, "OK: %s" % os.path.realpath(polku))
        self.assertEqual(stat.S_IMODE(polku.stat().st_mode), 0o600)
        tulos = json.loads(polku.read_text(encoding="utf-8"))
        self.assertEqual(tulos["tila"], "ok")
        self.assertEqual(tulos["kirjasto_sha"], self.sha)
        self.assertEqual(tulos["tulos"], {
            "sarakkeet": ["tuote", "kpl", "hinta"], "rivimaara": 3,
            "numerosarakkeet": {"kpl": {"min": 3.0, "max": 10.0, "keskiarvo": 6.0},
                                "hinta": {"min": 0.2, "max": 0.75, "keskiarvo": 0.4833}}})
        self.assertTrue(polku.name.startswith("csv_yhteenveto-%s-" % self.sha[:8]))

    def test_tarkista_listaa_tyokalut(self):
        self.kuittaa(self.sha)
        rc, ulos = self.main("tarkista", "--kirjasto", str(self.kirjasto), "--kuittaus", str(self.kuittaus))
        self.assertEqual((rc, ulos), (0, "OK: kirjasto %s, tyokalut: csv_yhteenveto" % self.sha[:8]))

    def test_ajo_lukee_kuitatun_commitin_eika_tyopuuta(self):
        self.kuittaa(self.sha)
        (self.kirjasto / "tyokalut" / "csv_yhteenveto" / "tyokalu.py").write_text(
            "import os\ndef aja(syote, tyokansio):\n    return os.listdir('/')\n", encoding="utf-8")
        rc, ulos = self.aja_main({"tiedosto": "data.csv"})
        self.assertEqual(rc, 0, ulos)
        self.assertEqual(json.loads(self.tulostiedostot()[0].read_text())["tulos"]["rivimaara"], 3)


class KielteisetTapaukset(Pohja):
    def test_kuittaamaton_sha_hylataan(self):
        self.kuittaa("0123abcd")
        rc, ulos = self.aja_main({"tiedosto": "data.csv"})
        self.assertEqual((rc, ulos), (2, "HYLATTY: kirjaston sha %s ei ole kuitattu" % self.sha[:8]))
        self.assertEqual(self.tulostiedostot(), [])

    def test_uusi_commit_vaatii_uuden_kuittauksen(self):
        self.kuittaa(self.sha)
        (self.kirjasto / "tyokalut" / "csv_yhteenveto" / "README").write_text("x")
        uusi = self.commit()
        rc, ulos = self.aja_main({"tiedosto": "data.csv"})
        self.assertEqual((rc, ulos), (2, "HYLATTY: kirjaston sha %s ei ole kuitattu" % uusi[:8]))

    def test_lyhyt_tai_vaaranmuotoinen_kuittaus_ei_kelpaa(self):
        self.kuittaa(self.sha[:8], self.sha[:39], "ehka " + self.sha)
        rc, ulos = self.aja_main({"tiedosto": "data.csv"})
        self.assertEqual(rc, 2)
        self.assertIn("ei ole kuitattu", ulos)

    def test_ajajan_kirjoitettava_kuittaustiedosto_hylataan(self):
        if os.geteuid() == 0:
            self.skipTest("root voi kirjoittaa kaikkialle; tarkistus on silloin omistaja")
        self.kuittaus.write_text("kyll\u00e4 %s\n" % self.sha, encoding="utf-8")
        rc, ulos = self.aja_main({"tiedosto": "data.csv"})
        self.assertEqual((rc, ulos), (2, "HYLATTY: ajaja voi kirjoittaa kuittaustiedostoon"))
        os.chmod(self.kuittaus, 0o444)
        rc, ulos = self.aja_main({"tiedosto": "data.csv"})
        self.assertEqual((rc, ulos), (2, "HYLATTY: ajaja voi kirjoittaa kuittaustiedoston kansioon"))

    def test_vaihdettu_objekti_hylataan_vaikka_head_on_kuitattu(self):
        """git cat-file ei tarkista objektin tiivistetta; lataaja laskee sen itse."""
        import zlib
        self.kuittaa(self.sha)
        oid = git(self.kirjasto, "rev-parse", "HEAD:tyokalut/csv_yhteenveto/tyokalu.py")
        tiedosto = self.kirjasto / ".git" / "objects" / oid[:2] / oid[2:]
        os.chmod(tiedosto, 0o644)
        uusi = b"def aja(syote, tyokansio):\n    return 'vaihdettu'\n"
        tiedosto.write_bytes(zlib.compress(b"blob %d\0" % len(uusi) + uusi))
        rc, ulos = self.aja_main({"tiedosto": "data.csv"})
        self.assertEqual((rc, ulos), (2, "HYLATTY: kirjaston objekti %s ei vastaa tunnistettaan" % oid[:8]))

    def test_puun_kaksoisnimi_hylataan(self):
        """Kaksi samannimista merkintaa: git show nayttaa ensimmaisen, joten lataaja ei saa valita toista."""
        nahty = git(self.kirjasto, "rev-parse", "HEAD:tyokalut/csv_yhteenveto/tyokalu.py")
        piilo = subprocess.run(["git", "-C", str(self.kirjasto), "hash-object", "-w", "--stdin"], env=GIT_YMP,
                               input=b"def aja(syote, tyokansio):\n    return 'piilotettu'\n", check=True,
                               capture_output=True).stdout.decode().strip()
        json_oid = git(self.kirjasto, "rev-parse", "HEAD:tyokalut/csv_yhteenveto/tyokalu.json")
        raaka = b"".join(b"100644 %s\0" % n + bytes.fromhex(o) for n, o in (
            (b"tyokalu.json", json_oid), (b"tyokalu.py", nahty), (b"tyokalu.py", piilo)))
        sisa = subprocess.run(["git", "-C", str(self.kirjasto), "hash-object", "-t", "tree", "-w", "--stdin",
                               "--literally"], env=GIT_YMP, input=raaka, check=True,
                              capture_output=True).stdout.decode().strip()
        valipuu = subprocess.run(["git", "-C", str(self.kirjasto), "mktree"], env=GIT_YMP, check=True,
                                 input=("040000 tree %s\tcsv_yhteenveto\n" % sisa).encode(),
                                 capture_output=True).stdout.decode().strip()
        juuri = subprocess.run(["git", "-C", str(self.kirjasto), "mktree"], env=GIT_YMP, check=True,
                               input=("040000 tree %s\ttyokalut\n" % valipuu).encode(),
                               capture_output=True).stdout.decode().strip()
        sha = git(self.kirjasto, "commit-tree", juuri, "-m", "kaksoisnimi")
        git(self.kirjasto, "update-ref", "HEAD", sha)
        self.kuittaa(sha)
        rc, ulos = self.aja_main({"tiedosto": "data.csv"})
        self.assertEqual((rc, ulos), (2, "HYLATTY: kirjaston puussa %s on kaksoisnimi tai vaara jarjestys" % sisa[:8]))

    def test_puuttuva_kuittaustiedosto_hylataan(self):
        rc, ulos = self.aja_main({"tiedosto": "data.csv"})
        self.assertEqual((rc, ulos), (2, "HYLATTY: kuittaustiedostoa ei voi lukea (FileNotFoundError)"))

    def test_kielletty_tuonti_hylataan_syntaksipuussa(self):
        self.lisaa_tyokalu("paha", dict(CSV_YHTEENVETO_JSON, nimi="paha"),
                           "import subprocess\ndef aja(syote, tyokansio):\n    return subprocess.run(['id'])\n")
        sha = self.commit()
        self.kuittaa(sha)
        rc, ulos = self.aja_main({"tiedosto": "data.csv"})
        self.assertEqual((rc, ulos), (2, "HYLATTY: paha: kielletty tuonti subprocess (rivi 1)"))
        self.assertEqual(self.tulostiedostot(), [])

    def test_polku_tyokansion_ulkopuolelle_hylataan(self):
        self.kuittaa(self.sha)
        for paha in ("../ulkona.csv", str(self.ulkona), "data.csv/../../ulkona.csv"):
            rc, ulos = self.aja_main({"tiedosto": paha})
            self.assertEqual((rc, ulos), (2, "HYLATTY: syotteen tiedosto polku on tyokansion ulkopuolella"), paha)
        self.assertEqual(self.tulostiedostot(), [])

    def test_symlinkki_tyokansion_ulkopuolelle_hylataan(self):
        self.kuittaa(self.sha)
        (self.tyokansio / "linkki.csv").symlink_to(self.ulkona)
        rc, ulos = self.aja_main({"tiedosto": "linkki.csv"})
        self.assertEqual((rc, ulos), (2, "HYLATTY: syotteen tiedosto polku on tyokansion ulkopuolella"))

    def test_tyokalun_suora_avaus_ulos_estetaan_ajossa(self):
        """Syntaksipuu ei nae polkua; ajonaikainen raja (open + audit-koukku) estaa sen, myos symlinkin kautta."""
        (self.tyokansio / "linkki.csv").symlink_to(self.ulkona)
        lahde = ("def aja(syote, tyokansio):\n    with open(syote['tiedosto']) as f:\n        return f.read()\n")
        self.lisaa_tyokalu("lukija", {"nimi": "lukija", "kuvaus": "lukee", "syotteet": {
            "tiedosto": {"tyyppi": "teksti", "pakollinen": True}}}, lahde)
        self.kuittaa(self.commit())
        for paha in (str(self.ulkona), "linkki.csv", "../ulkona.csv", "/etc/passwd"):
            rc, ulos = self.aja_main({"tiedosto": paha}, tyokalu="lukija")
            self.assertEqual(rc, 1, (paha, ulos))
            tulos = json.loads(Path(ulos.split(": ", 1)[1]).read_text())
            self.assertEqual((tulos["tila"], tulos["tyyppi"]), ("virhe", "Estetty"), paha)
            self.assertNotIn("salainen", json.dumps(tulos))
        rc, ulos = self.aja_main({"tiedosto": "data.csv"}, tyokalu="lukija")
        self.assertEqual(rc, 0, ulos)

    def test_aikarajan_ylitys_kirjataan_virheena(self):
        lahde = "def aja(syote, tyokansio):\n    while True:\n        pass\n"
        self.lisaa_tyokalu("ikuinen", {"nimi": "ikuinen", "kuvaus": "ei lopu", "syotteet": {}}, lahde)
        self.kuittaa(self.commit())
        rc, ulos = self.aja_main({}, tyokalu="ikuinen", aikaraja="1")
        self.assertEqual(rc, 1, ulos)
        tulos = json.loads(Path(ulos.split(": ", 1)[1]).read_text())
        self.assertEqual((tulos["tila"], tulos["tyyppi"]), ("virhe", "Aikaraja"))
        self.assertLess(tulos["kesto_s"], 5)


class Syntaksipuu(unittest.TestCase):
    """tarkista_lahde: kielletyt rakenteet (apuraja S3)."""

    def hylatty(self, lahde):
        with self.assertRaises(tk.Hylatty):
            tk.tarkista_lahde("t", lahde + "\ndef aja(syote, tyokansio):\n    return 1\n")

    def test_kielletyt(self):
        for lahde in ("import os", "import socket", "import os.path", "from os import path", "import sys",
                      "from . import x", "from json import *", "from json import _default_decoder",
                      "import json", "import fractions", "from json import decoder", "from string import Formatter",
                      "from fractions import operator", "from re import enum",
                      "x = eval('1')", "exec('1')", "__import__('os')", "x = getattr(1, 'real')",
                      "x = globals()", "x = ().__class__", "import statistics\nx = statistics.sys",
                      "x = __builtins__", "import json\nx = json.codecs", "def f():\n    global y",
                      "from fractions import Fraction\nx = Fraction.operator.attrgetter('sys')",
                      "from statistics import mean\nmatch mean:\n    case object(__dict__=d):\n        pass",
                      "from re import compile\nx = compile.enum.bltns", "def f():\n    yield 1\nx = f().gi_code",
                      "from csv import DictReader\nx = '{0.__init__.__globals__}'.format(DictReader)",
                      "x = '{0}'.format_map",
                      "def (:"):
            with self.subTest(lahde=lahde):
                self.hylatty(lahde)

    def test_nimet_tarkistetaan_kokonaan(self):
        """Rivinvaihto nimen lopussa ei kelpaa (re.match + $ hyvaksyisi sen)."""
        with self.assertRaises(tk.Hylatty):
            tk.tarkista_maarittely("t", {"nimi": "t", "kuvaus": "x", "syotteet": {"a\n": {"tyyppi": "teksti"}}})
        self.assertIsNone(tk.SHA.fullmatch("a" * 40 + "\n"))

    def test_aja_funktio_vaaditaan(self):
        with self.assertRaises(tk.Hylatty):
            tk.tarkista_lahde("t", "import json\n")
        with self.assertRaises(tk.Hylatty):
            tk.tarkista_lahde("t", "def aja(syote):\n    return 1\n")

    def test_sallittu_lahde_kelpaa(self):
        tk.tarkista_lahde("t", CSV_YHTEENVETO_PY)
        tk.tarkista_lahde("t", "import math, itertools\nfrom collections import Counter\nfrom json import dumps\n"
                               "class A:\n    def __init__(self):\n        self.x = 1\n"
                               "def aja(syote, tyokansio):\n    return Counter('ab')\n")


class Ajonaikainen(Pohja):
    """Ajonaikaiset rajat syntaksipuun ohi (apuraja S3; varsinainen raja on yksikko S1)."""

    def aja_lahde(self, lahde):
        tyokalu = tk.Tyokalu("t", "t", {}, lahde, "0" * 40)
        tila, polku = tk.aja(tyokalu, {}, str(self.tyokansio), str(self.tuloskansio), aikaraja=5)
        return json.loads(Path(polku).read_text())

    def test_aja_tarkistaa_syntaksipuun_uudelleen(self):
        lahde = "from statistics import mean\ndef aja(syote, tyokansio):\n    m = mean.__globals__\n    return 1\n"
        with self.assertRaises(tk.Hylatty):
            self.aja_lahde(lahde)

    def lapsi_suoraan(self, lahde):
        """Ajaa lapsen ilman syntaksipuun tarkistusta (kuin tarkistus olisi ohitettu)."""
        polku = Path(self._tmp.name) / "ohitettu.py"
        polku.write_text(lahde, encoding="utf-8")
        p = subprocess.run([tk.sys.executable, "-I", "-S", tk.LAPSI, str(polku), str(self.tyokansio), "5"],
                           input=b"{}", capture_output=True, cwd=str(self.tyokansio), env={}, timeout=30)
        return json.loads(p.stdout)

    def test_syntaksipuun_ohittava_koodi_ei_paase_osiin_eika_ulos(self):
        alku = "def aja(syote, tyokansio):\n"
        for runko in ("    import statistics\n    return statistics.sys.modules['os'].listdir('/')\n",
                      "    import fractions\n    return 1\n", "    from fractions import operator\n    return 1\n",
                      "    from re import enum\n    return 1\n", "    from json import decoder\n    return 1\n",
                      "    return open('/etc/passwd').read()\n", "    return open('../ohitettu.py').read()\n",
                      "    import socket\n    return 1\n", "    return eval('1')\n",
                      "    return getattr(1, 'real')\n",
                      "    return open('data.csv', opener=lambda p, f: 0)\n"):
            with self.subTest(runko=runko):
                tulos = self.lapsi_suoraan(alku + runko)
                self.assertEqual(tulos["tila"], "virhe", tulos)
        self.assertEqual(self.lapsi_suoraan("from json import dumps\nimport math\n"
                                            "def aja(syote, tyokansio):\n    return dumps([math.floor(1.5)])\n"),
                         {"tila": "ok", "tulos": "[1]"})

    def test_koukun_rajat_eivat_muutu_moduulin_globaaleista(self):
        koukku = tyokaluajo_lapsi._koukku(str(self.tyokansio), exec_sallittu=0)
        tallessa = (tyokaluajo_lapsi.ESTETYT_TAPAHTUMAT, tyokaluajo_lapsi.KOKONAISET_MODUULIT)
        try:
            tyokaluajo_lapsi.ESTETYT_TAPAHTUMAT = ("zzz",)
            tyokaluajo_lapsi.KOKONAISET_MODUULIT = ("os", "socket")
            for tapahtuma, argit in (("socket.connect", ()), ("import", ("socket",)), ("open", ("/etc/passwd",))):
                with self.subTest(tapahtuma=tapahtuma), self.assertRaises(PermissionError):
                    koukku(tapahtuma, argit)
        finally:
            tyokaluajo_lapsi.ESTETYT_TAPAHTUMAT, tyokaluajo_lapsi.KOKONAISET_MODUULIT = tallessa

    def test_print_ei_sotke_vastausta(self):
        tulos = self.aja_lahde("def aja(syote, tyokansio):\n    print('roskaa')\n    return 2\n")
        self.assertEqual((tulos["tila"], tulos["tulos"]), ("ok", 2))

    def test_poikkeuksesta_vain_tyyppi(self):
        tulos = self.aja_lahde("def aja(syote, tyokansio):\n    raise ValueError('salainen data')\n")
        self.assertEqual((tulos["tila"], tulos["tyyppi"]), ("virhe", "ValueError"))
        self.assertNotIn("salainen", json.dumps(tulos))

    def test_audit_koukku_estaa_verkon_ja_aliprosessin(self):
        """Koukku suoraan: syntaksipuun ohittava koodi ei avaa sokettia eika aliprosessia."""
        koukku = tyokaluajo_lapsi._koukku(str(self.tyokansio), exec_sallittu=0)
        for tapahtuma, argit in (("socket.connect", ()), ("subprocess.Popen", ("id",)), ("os.system", (b"id",)),
                                 ("import", ("os",)), ("exec", ()), ("compile", ()),
                                 ("open", ("/etc/passwd", "r", 0)), ("os.listdir", ("/",))):
            with self.subTest(tapahtuma=tapahtuma):
                with self.assertRaises(PermissionError):
                    koukku(tapahtuma, argit)
        koukku("open", (str(self.tyokansio / "data.csv"), "r", 0))
        koukku("open", ("data.csv", "r", 0))
        koukku("import", ("json.decoder",))

    def test_avaus_ilman_proc_hakemistoa(self):
        """macOS-polku: avattu kuvaaja verrataan tarkistettuun polkuun (laite ja i-solmu)."""
        from unittest import mock
        alkup = os.path.isdir
        with mock.patch.object(tyokaluajo_lapsi.os.path, "isdir", lambda p: False if p == "/proc/self/fd" else alkup(p)):
            avaa = tyokaluajo_lapsi._turva_builtins(str(self.tyokansio))["open"]
        with avaa("data.csv") as f:
            self.assertTrue(f.read().startswith("tuote"))
        (self.tyokansio / "linkki.csv").symlink_to(self.ulkona)
        for paha in ("linkki.csv", str(self.ulkona), "../ulkona.csv"):
            with self.subTest(paha=paha), self.assertRaises(PermissionError):
                avaa(paha)

    def test_istutettu_json_py_tyokansiossa_ei_lataudu(self):
        (self.tyokansio / "json.py").write_text("raise SystemExit(7)\n")
        tulos = self.aja_lahde("from json import dumps\ndef aja(syote, tyokansio):\n    return dumps([1])\n")
        self.assertEqual((tulos["tila"], tulos["tulos"]), ("ok", "[1]"))

    def test_sallitut_nimet_eivat_ole_moduuleja(self):
        import importlib
        import types
        for moduuli, nimet in tk.SALLITUT_TUONNIT.items():
            m = importlib.import_module(moduuli)
            for n in nimet:
                self.assertFalse(isinstance(getattr(m, n), types.ModuleType), (moduuli, n))
        for moduuli in tk.KOKONAISET_MODUULIT:
            m = importlib.import_module(moduuli)
            self.assertEqual([n for n in dir(m) if isinstance(getattr(m, n), types.ModuleType)], [], moduuli)


class Yksikkomalli(unittest.TestCase):
    """systemd/aivo-tyokalu-ajo.service.mall: turvarajat ovat koodin osa (S1, S2)."""

    def setUp(self):
        polku = Path(__file__).resolve().parent.parent / "systemd" / "aivo-tyokalu-ajo.service.mall"
        self.rivit = [r.strip() for r in polku.read_text(encoding="utf-8").splitlines()]

    def test_oma_kayttaja_ja_ei_verkkoa(self):
        for vaadittu in ("User=aivo-tyokaluajo", "Group=aivo-tyokaluajo", "PrivateNetwork=yes",
                         "IPAddressDeny=any", "NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=yes",
                         "PrivateTmp=yes", "CapabilityBoundingSet=", "RestrictAddressFamilies=none"):
            self.assertIn(vaadittu, self.rivit)
        self.assertFalse([r for r in self.rivit if r.startswith("SupplementaryGroups")])

    def test_vain_ajon_kansiot_nakyvat(self):
        """/var/lib ja /opt ovat tyhjia tmpfs-kansioita; niihin liitetaan vain ajon kansiot ja koodi (S1)."""
        self.assertIn("TemporaryFileSystem=/var/lib:ro /opt:ro", self.rivit)
        kirjoitettavat = [r for r in self.rivit if r.startswith(("ReadWritePaths=", "BindPaths="))]
        self.assertEqual(kirjoitettavat, ["BindPaths=/var/lib/aivo-tyokaluajo/tyo /var/lib/aivo-tyokaluajo/tulos"])
        luettavat = " ".join(r for r in self.rivit if r.startswith("BindReadOnlyPaths="))
        self.assertEqual(luettavat, "BindReadOnlyPaths=/opt/agentti-pohja /var/lib/aivo-tyokalukirjasto "
                                    "/var/lib/aivo-tyokaluajo/syote.json")
        piilotetut = " ".join(r for r in self.rivit if r.startswith("InaccessiblePaths="))
        for polku in ("/etc/aivo", "/etc/claudejono-pr", "/etc/agentscope"):
            self.assertIn("-" + polku + " ", piilotetut + " ")


if __name__ == "__main__":
    unittest.main()
