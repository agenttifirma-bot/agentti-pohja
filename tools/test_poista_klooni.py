import contextlib
import io
import os
import subprocess
import tempfile
import unittest

from tools import poista_klooni as pk


def git(k, *args):
    p = subprocess.run(["git", "-C", k, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false", *args], capture_output=True, text=True)
    if p.returncode != 0:
        raise AssertionError(p.stdout + p.stderr)


class PoistaKlooniTesti(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.juuri = os.path.join(os.path.realpath(self._tmp.name), "tyo")
        self.origin = os.path.join(os.path.realpath(self._tmp.name), "origin.git")
        os.makedirs(self.juuri)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.origin], check=True)
        self.k = os.path.join(self.juuri, "repo")
        subprocess.run(["git", "init", "-q", "-b", "main", self.k], check=True)
        git(self.k, "remote", "add", "origin", self.origin)
        with open(os.path.join(self.k, "a.txt"), "w") as f:
            f.write("a\n")
        git(self.k, "add", "a.txt")
        git(self.k, "commit", "-q", "-m", "alku")
        git(self.k, "push", "-q", "origin", "main")

    def tarkista(self, polku=None):
        return pk.tarkista(polku or self.k, self.juuri)

    def aja(self, *args):
        ulos = io.StringIO()
        with contextlib.redirect_stdout(ulos):
            rc = pk.main(["--juuri", self.juuri, *args])
        return rc, ulos.getvalue()

    def test_puhdas_sallitaan(self):
        self.assertEqual(self.tarkista(), [])

    def test_kuiva_ajo_ei_poista(self):
        rc, ulos = self.aja(self.k)
        self.assertEqual(rc, 0)
        self.assertIn("KUIVA-AJO", ulos)
        self.assertTrue(os.path.isdir(self.k))

    def test_poista_poistaa_puhtaan(self):
        rc, ulos = self.aja("--poista", self.k)
        self.assertEqual(rc, 0)
        self.assertIn("POISTETTU", ulos)
        self.assertFalse(os.path.exists(self.k))

    def test_pushaamaton_commit_kieltaa(self):
        git(self.k, "checkout", "-q", "-b", "yo/x")
        with open(os.path.join(self.k, "b.txt"), "w") as f:
            f.write("b\n")
        git(self.k, "add", "b.txt")
        git(self.k, "commit", "-q", "-m", "pushaamaton")
        rc, ulos = self.aja("--poista", self.k)
        self.assertEqual(rc, 2)
        self.assertIn("pushaamaton", ulos)
        self.assertTrue(os.path.isdir(self.k))

    def test_pushattu_haara_sallitaan(self):
        git(self.k, "checkout", "-q", "-b", "yo/x")
        git(self.k, "push", "-q", "origin", "yo/x")
        self.assertEqual(self.tarkista(), [])

    def test_muutos_ja_seuraamaton_kieltaa(self):
        with open(os.path.join(self.k, "a.txt"), "a") as f:
            f.write("muutos\n")
        self.assertTrue(any("muutosta" in s for s in self.tarkista()))
        git(self.k, "checkout", "--", "a.txt")
        with open(os.path.join(self.k, "uusi.txt"), "w") as f:
            f.write("x\n")
        self.assertTrue(any("muutosta" in s for s in self.tarkista()))

    def test_stash_kieltaa(self):
        with open(os.path.join(self.k, "a.txt"), "a") as f:
            f.write("muutos\n")
        git(self.k, "stash", "-q")
        self.assertTrue(any("stash" in s for s in self.tarkista()))

    def test_juuren_ulkopuolinen_kieltaa(self):
        self.assertTrue(self.tarkista(self.origin))
        self.assertTrue(self.tarkista(self.juuri))
        self.assertTrue(self.tarkista(self.juuri + "-sisar/repo"))

    def test_symlink_kieltaa(self):
        linkki = os.path.join(self.juuri, "linkki")
        os.symlink(self.k, linkki)
        self.assertTrue(any("symlinkki" in s for s in self.tarkista(linkki)))
        rc, _ = self.aja("--poista", linkki)
        self.assertEqual(rc, 2)
        self.assertTrue(os.path.isdir(self.k))

    def test_symlinkattu_ylahakemisto_kieltaa(self):
        os.makedirs(os.path.join(self.juuri, "oikea"))
        os.symlink(os.path.join(self.juuri, "oikea"), os.path.join(self.juuri, "ryhma"))
        self.assertTrue(any("symlinkki" in s for s in self.tarkista(os.path.join(self.juuri, "ryhma", "x"))))

    def test_ei_gitti_kieltaa(self):
        d = os.path.join(self.juuri, "tavallinen")
        os.makedirs(d)
        self.assertTrue(any("git-klooni" in s for s in self.tarkista(d)))

    def test_kloonin_alihakemisto_kieltaa(self):
        d = os.path.join(self.k, "ali")
        os.makedirs(d)
        self.assertTrue(self.tarkista(d))

    def test_olematon_polku_kieltaa(self):
        self.assertTrue(self.tarkista(os.path.join(self.juuri, "ei-ole")))


if __name__ == "__main__":
    unittest.main()
