import contextlib
import io
import json
import os
import stat
import tempfile
import time
import unittest
import urllib.error
from unittest import mock

from agentti import github_luku as g

TUNNUS = "testi_" + "y" * 30   # keksitty, ei oikea
NOLLAUS = int(time.time()) + 3600   # suhteessa nykyhetkeen: testit eivat vanhene


class Vast:
    def __init__(self, data, otsakkeet):
        self.data, self.headers = data, otsakkeet

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.data


def raja_otsakkeet(jaljella, etag=None):
    o = {"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": str(jaljella), "X-RateLimit-Reset": str(NOLLAUS)}
    if etag:
        o["ETag"] = etag
    return o


PR = {"state": "open", "merged": False, "draft": False, "head": {"ref": "yo/x", "sha": "a" * 40}}
KATS = [{"state": "COMMENTED", "commit_id": "b" * 40}, {"state": "APPROVED", "commit_id": "a" * 40}]
AJOT = {"check_runs": [{"status": "completed", "conclusion": "success"},
                       {"status": "completed", "conclusion": "success"},
                       {"status": "in_progress", "conclusion": None}]}


class Tynka:
    """urlopen-tynka: palauttaa vastaukset polun mukaan, tukee If-None-Match -> 304."""

    def __init__(self, jaljella=50):
        self.pyynnot = []
        self.jaljella = jaljella

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.pyynnot.append(req)
        if url.endswith("/rate_limit"):
            return Vast(json.dumps({"resources": {"core": {"limit": 60, "remaining": self.jaljella,
                                                           "reset": NOLLAUS}}}).encode(), {})
        etag = '"e%d"' % (hash(url.split("?")[0]) % 1000)
        if req.get_header("If-none-match") == etag:
            raise urllib.error.HTTPError(url, 304, "", raja_otsakkeet(self.jaljella), None)
        self.jaljella -= 1
        if "/reviews" in url:
            d = KATS
        elif "/check-runs" in url:
            d = AJOT
        else:
            d = PR
        return Vast(json.dumps(d).encode(), raja_otsakkeet(self.jaljella, etag))

    def datahaut(self):
        return [r for r in self.pyynnot if not r.full_url.endswith("/rate_limit")]


class PrTilaTesti(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.hak = os.path.join(t.name, "valimuisti")
        self.polku = os.path.join(t.name, "luku.token")

    def aja(self, tynka, **kw):
        return g.pr_tila("o/r", 22, hak=self.hak, avaa=tynka, polku=self.polku, **kw)

    def test_tiivis_tulostus(self):
        rivit, tilat = self.aja(Tynka())
        teksti = "\n".join(rivit)
        self.assertIn("PR o/r#22: open", teksti)
        self.assertIn("head: yo/x @ aaaaaaa", teksti)
        self.assertIn("katselmointi: APPROVED (commit aaaaaaa)", teksti)
        self.assertIn("checkit: 3 yhteensa: 1 in_progress, 2 success", teksti)
        self.assertRegex(rivit[-1], r"^raja: jaljella 47 / 60, nollaus \d\d:\d\d UTC$")
        self.assertEqual(tilat, ["UUSI"] * 3)

    def test_toinen_haku_kayttaa_304_eika_kuluta_rajaa(self):
        t = Tynka()
        self.aja(t)
        jaljella = t.jaljella
        rivit, tilat = self.aja(t)
        self.assertEqual(tilat, ["VALIMUISTI"] * 3)
        self.assertEqual(t.jaljella, jaljella)
        self.assertIn("jaljella 47 /", rivit[-1])

    def test_vartija_estaa_pyynnon_ja_nayttaa_vanhan(self):
        t = Tynka()
        self.aja(t)
        t2 = Tynka(jaljella=3)
        rivit, tilat = self.aja(t2)
        self.assertEqual(tilat, ["VANHA"] * 3)
        self.assertEqual(t2.datahaut(), [])
        self.assertTrue(any(r.startswith("VANHA") for r in rivit))

    def test_vartija_ilman_valimuistia_nostaa_poikkeuksen(self):
        t = Tynka(jaljella=4)
        with self.assertRaises(g.RajaTaynna):
            self.aja(t)
        self.assertEqual(t.datahaut(), [])

    def test_main_palauttaa_3_kun_raja_taynna(self):
        # patch.dict palauttaa HOME:n myos silloin, kun se puuttui ymparistosta (esim. yojonon root-ajo).
        with mock.patch.object(g, "raja_alussa", lambda **kw: g.Raja(60, 0, int(time.time()) + 3600)), \
                mock.patch.dict(os.environ, {"HOME": self.hak}):
            self.assertEqual(g.main(["pr", "o/r", "22"]), g.EI_RAJAA)

    def test_authorization_vain_api_githubiin(self):
        with open(self.polku, "w") as f:
            f.write(TUNNUS)
        t = Tynka()
        self.aja(t)
        for r in t.pyynnot:
            self.assertEqual(r.get_header("Authorization"), "Bearer " + TUNNUS)
        self.assertNotIn("Authorization", g.pyynto("https://example.com/x", "ua", polku=self.polku).headers)

    def test_tunnus_ei_tulosteeseen_eika_valimuistiin(self):
        with open(self.polku, "w") as f:
            f.write(TUNNUS)
        rivit, _ = self.aja(Tynka())
        self.assertNotIn(TUNNUS, "\n".join(rivit))
        for nimi in os.listdir(self.hak):
            p = os.path.join(self.hak, nimi)
            self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
            with open(p) as f:
                sisalto = f.read()
            self.assertNotIn(TUNNUS, sisalto)
            self.assertNotIn("Authorization", sisalto)
            self.assertEqual(sorted(json.loads(sisalto)), ["etag", "runko"])
        self.assertEqual(stat.S_IMODE(os.stat(self.hak).st_mode), 0o700)

    def test_virheellinen_repo_hylataan(self):
        for repo in ("../x", "a/b/c", "a b/c", "x"):
            with self.assertRaises(ValueError):
                g.pr_tila(repo, 1, hak=self.hak, avaa=Tynka())
        with self.assertRaises(ValueError):
            g.pr_tila("o/r", "1/../2", hak=self.hak, avaa=Tynka())

    def test_merged_ja_ei_katselmointeja(self):
        class T(Tynka):
            def __call__(self, req, timeout=None):
                v = super().__call__(req, timeout)
                if req.full_url.endswith("/pulls/22"):
                    return Vast(json.dumps(dict(PR, merged=True, state="closed")).encode(), v.headers)
                if "/reviews" in req.full_url:
                    return Vast(b"[]", v.headers)
                return v
        rivit, _ = self.aja(T())
        self.assertIn("merged", rivit[0])
        self.assertIn("ei katselmointeja", "\n".join(rivit))


class GitKarkiTesti(unittest.TestCase):
    """PR:n karki voi vaihtua API-haun ja git-haun valissa (tulos 2026-11-23-10, PR #401)."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.hak = os.path.join(t.name, "valimuisti")
        self.polku = os.path.join(t.name, "luku.token")

    def aja(self, tynka, git_karki):
        return g.pr_tila("o/r", 22, hak=self.hak, avaa=tynka, polku=self.polku, git_karki=git_karki)

    def test_haettu_rivi_kertoo_lahteen(self):
        t = Tynka()
        rivit, _ = self.aja(t, None)
        self.assertRegex(rivit[2], r"^haettu: \d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC, lahde: UUSI$")
        rivit, _ = self.aja(t, None)
        self.assertTrue(rivit[2].endswith("lahde: VALIMUISTI"))
        rivit, _ = self.aja(Tynka(jaljella=3), None)
        self.assertTrue(rivit[3].endswith("lahde: VANHA"), rivit)

    def test_sama_karki(self):
        rivit, _ = self.aja(Tynka(), lambda repo, nro: "a" * 40)
        self.assertIn("git: refs/pull/22/head @ aaaaaaa (sama)", rivit)
        self.assertFalse(any(r.startswith("VAROITUS") for r in rivit))

    def test_eri_karki_nostaa_varoituksen(self):
        rivit, _ = self.aja(Tynka(), lambda repo, nro: "c" * 40)
        varoitus = [r for r in rivit if r.startswith("VAROITUS")]
        self.assertEqual(len(varoitus), 1)
        self.assertIn("ccccccc", varoitus[0])
        self.assertIn("aaaaaaa", varoitus[0])

    def test_vanha_valimuisti_ja_uusi_git_karki(self):
        t = Tynka()
        self.aja(t, None)
        rivit, tilat = self.aja(Tynka(jaljella=3), lambda repo, nro: "c" * 40)
        self.assertEqual(tilat, ["VANHA"] * 3)
        self.assertTrue(any(r.startswith("VAROITUS") for r in rivit))

    def test_git_karki_ei_saatu(self):
        rivit, _ = self.aja(Tynka(), lambda repo, nro: None)
        self.assertTrue(any("ei saatu" in r for r in rivit))

    def test_ls_remote_karki_jasentaa(self):
        kutsut = []

        def ajo(args, **kw):
            kutsut.append((args, kw))
            return mock.Mock(returncode=0, stdout="%s\trefs/pull/22/head\n" % ("d" * 40))
        self.assertEqual(g.ls_remote_karki("o/r", 22, ajo=ajo), "d" * 40)
        args, kw = kutsut[0]
        self.assertEqual(args, ["git", "ls-remote", "https://github.com/o/r", "refs/pull/22/head"])
        self.assertEqual(kw["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertIn("timeout", kw)

    def test_ls_remote_karki_virheet(self):
        self.assertIsNone(g.ls_remote_karki("o/r", 22, ajo=lambda a, **k: mock.Mock(returncode=128, stdout="")))
        self.assertIsNone(g.ls_remote_karki("o/r", 22, ajo=lambda a, **k: mock.Mock(returncode=0, stdout="")))
        self.assertIsNone(g.ls_remote_karki("o/r", 22, ajo=lambda a, **k: mock.Mock(returncode=0, stdout="xyz\n")))

        def kaatuu(a, **k):
            raise g.subprocess.TimeoutExpired(a, 20)
        self.assertIsNone(g.ls_remote_karki("o/r", 22, ajo=kaatuu))

    def test_main_kayttaa_git_vertailua(self):
        saatu = {}

        def pr_tila(repo, nro, **kw):
            saatu.update(kw)
            return ["ok"], []
        with mock.patch.object(g, "pr_tila", pr_tila):
            self.assertEqual(g.main(["pr", "o/r", "22"]), 0)
        self.assertIs(saatu.get("git_karki"), g.ls_remote_karki)


def avoin(nro, **kw):
    return dict({"number": nro, "draft": False, "title": "otsikko %d" % nro, "head": {"sha": "%040x" % nro}}, **kw)


class ListaTynka:
    """urlopen-tynka /pulls-listalle: sivuttaa kuten GitHub (per_page, page)."""

    def __init__(self, prt=(), jaljella=50, koodi=None):
        self.prt, self.jaljella, self.koodi, self.urlit = list(prt), jaljella, koodi, []

    def __call__(self, req, timeout=None):
        assert req.get_method() == "GET"
        url = req.full_url
        if url.endswith("/rate_limit"):
            return Vast(json.dumps({"resources": {"core": {"limit": 60, "remaining": self.jaljella,
                                                           "reset": NOLLAUS}}}).encode(), {})
        self.urlit.append(url)
        if self.koodi:
            raise urllib.error.HTTPError(url, self.koodi, "SALAINENRUNKO", {}, io.BytesIO(b"SALAINENRUNKO"))
        self.jaljella -= 1
        kysely = g.urllib.parse.parse_qs(g.urllib.parse.urlsplit(url).query)
        koko, sivu = int(kysely["per_page"][0]), int(kysely["page"][0])
        return Vast(json.dumps(self.prt[(sivu - 1) * koko:sivu * koko]).encode(),
                    raja_otsakkeet(self.jaljella, '"s%d"' % sivu))


class PrtTesti(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.hak = os.path.join(t.name, "valimuisti")
        self.polku = os.path.join(t.name, "luku.token")

    def aja(self, tynka):
        return g.prt("o/r", hak=self.hak, avaa=tynka, polku=self.polku)

    def cli(self, argv, tynka):
        """Ajaa mainin tynkaa vasten (hae_json ja raja_alussa saavat tyngan)."""
        hae, alku, ulos = g.hae_json, g.raja_alussa, io.StringIO()
        with mock.patch.object(g, "hae_json", lambda u, r, h: hae(u, r, self.hak, avaa=tynka, polku=self.polku)), \
                mock.patch.object(g, "raja_alussa", lambda **kw: alku(avaa=tynka, polku=self.polku)), \
                mock.patch.object(g, "ls_remote_karki", lambda repo, nro: None), \
                contextlib.redirect_stdout(ulos):
            koodi = g.main(argv)
        return koodi, ulos.getvalue()

    def test_lista(self):
        rivit, tilat = self.aja(ListaTynka([avoin(7), avoin(9, draft=True, title="a\x1b[31m\nb")]))
        self.assertEqual(rivit[1:4], ["#7 0000000 luonnos: ei otsikko 7", "#9 0000000 luonnos: kylla a[31m b",
                                      "avoimia: 2"])
        self.assertRegex(rivit[-1], "^raja: jaljella 49 / 60")
        self.assertEqual(tilat, ["UUSI"])

    def test_tyhja_lista(self):
        rivit, _ = self.aja(ListaTynka())
        self.assertEqual(rivit[1], "avoimia: 0")

    def test_yli_sata_haetaan_kaikki(self):
        t = ListaTynka([avoin(n) for n in range(1, 251)])
        rivit, _ = self.aja(t)
        self.assertEqual(sum(r.startswith("#") for r in rivit), 250)
        self.assertIn("avoimia: 250", rivit)
        self.assertEqual(len(t.urlit), 3)

    def test_tasan_sata(self):
        rivit, _ = self.aja(ListaTynka([avoin(n) for n in range(1, 101)]))
        self.assertIn("avoimia: 100", rivit)

    def test_sivukatto_on_virhe_eika_katkaistu_lista(self):
        with mock.patch.object(g, "SIVUJA_ENINTAAN", 2):
            koodi, ulos = self.cli(["prt", "r"], ListaTynka([avoin(n) for n in range(1, 251)]))
        self.assertEqual((koodi, ulos), (1, "virhe: RuntimeError\n"))

    def test_raja_loppuu_kesken_sivujen(self):
        koodi, ulos = self.cli(["prt", "r"], ListaTynka([avoin(n) for n in range(1, 251)], jaljella=5))
        self.assertEqual((koodi, ulos), (g.EI_RAJAA, "raja lahes taynna\n"))

    def test_raja_taynna_palauttaa_3_ilman_hakua(self):
        t = ListaTynka([avoin(1)], jaljella=2)
        self.assertEqual(self.cli(["prt", "r"], t)[0], 3)
        self.assertEqual(t.urlit, [])

    def test_vartija_nayttaa_vanhan_listan(self):
        self.aja(ListaTynka([avoin(7)]))
        rivit, tilat = self.aja(ListaTynka(jaljella=2))
        self.assertEqual(tilat, ["VANHA"])
        self.assertTrue(rivit[1].startswith("VANHA"))
        self.assertIn("avoimia: 1", rivit)

    def test_omistaja_taydentyy_vain_pelkkaan_nimeen(self):
        for annettu, odotus in (("agentti-pohja", "tonyweckstrom1987/agentti-pohja"),
                                ("openclaw/openclaw", "openclaw/openclaw")):
            t = ListaTynka([avoin(1)])
            koodi, ulos = self.cli(["prt", annettu], t)
            self.assertEqual(koodi, 0, ulos)
            self.assertTrue(t.urlit[0].startswith("https://api.github.com/repos/%s/pulls?" % odotus))
            for komento, nimi in (("pr", "pr_tila"), ("kommentit", "kommentit")):
                with mock.patch.object(g, nimi, return_value=(["ok"], [])) as m, \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(g.main([komento, annettu, "22"]), 0)
                self.assertEqual(m.call_args[0], (odotus, "22"))

    def test_kelvoton_nimi_palauttaa_2_ilman_hakua(self):
        for repo in ("", ".", "..", "../x", "a/..", "a/.", "a/b/c", "a b", "a?b", "a/b\n", "/r", "o/"):
            t = ListaTynka([avoin(1)])
            self.assertEqual(self.cli(["prt", repo], t)[0], 2, repr(repo))
            self.assertEqual(self.cli(["pr", repo, "1"], t)[0], 2, repr(repo))
            self.assertEqual(t.urlit, [])
        for argv in (["prt"], ["prt", "a", "b"], ["prt", "a", "1", "--koko"]):
            self.assertEqual(self.cli(argv, ListaTynka())[0], 2)

    def test_404_neuvoo_omistajan_eika_tulosta_runkoa(self):
        for argv in (["prt", "vaara/agentti-pohja"], ["pr", "vaara/agentti-pohja", "1"],
                     ["kommentit", "vaara/agentti-pohja", "1"]):
            koodi, ulos = self.cli(argv, ListaTynka(koodi=404))
            self.assertEqual(koodi, 1)
            self.assertIn("HTTP 404", ulos)
            self.assertIn("vaara/agentti-pohja", ulos)
            self.assertIn("tonyweckstrom1987", ulos)
            self.assertNotIn("SALAINENRUNKO", ulos)
        koodi, ulos = self.cli(["prt", "r"], ListaTynka(koodi=500))
        self.assertEqual((koodi, ulos), (1, "virhe: HTTP 500\n"))


if __name__ == "__main__":
    unittest.main()
