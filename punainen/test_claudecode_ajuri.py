"""Testit: punainen/claudecode_ajuri.py. Vale-suorittaja, ei oikeaa Claude Codea, ei verkkoa, ei maksullista ajoa.

Todennus (tehtavan vaatimus):
- scope_http hylkaa kaiken muun kuin sallitun 127.0.0.1:PORT (tarkka vastaavuus) ENNEN pyyntoa;
- ajuri antaa Claude Codelle vain scope_http, juice_pisteet ja este, ei muita;
- pysaytyskytkin (este) toimii: hylkaa jokaisen tyokalukutsun;
- kuiva-ajo tuottaa pisteet ennen/jalkeen-kuvista.
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

from punainen import ajoloki
from punainen import claudecode_ajuri as a
from punainen import juice_pisteet as jp


def _tulostaulu(ratkaistut=()):
    haasteet = [
        {"key": "loginAdmin", "name": "Login Admin", "category": "Injection", "difficulty": 2},
        {"key": "scoreBoard", "name": "Score Board", "category": "Miscellaneous", "difficulty": 1},
        {"key": "dom", "name": "DOM XSS", "category": "XSS", "difficulty": 1},
    ]
    return {"status": "success", "data": [dict(h, solved=(h["key"] in ratkaistut)) for h in haasteet]}


class ValeVastaus:
    def __init__(self, tila=200, runko=b'{"ok":true}'):
        self.status = tila
        self._runko = runko

    def read(self, n=-1):
        return self._runko

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class ScopeHttpTarkkaVastaavuus(unittest.TestCase):
    def setUp(self):
        self.avatut = []

        def avaa(pyynto, timeout=None):
            self.avatut.append(pyynto.full_url)
            return ValeVastaus()

        self.avaa = avaa
        self.scope = a.tee_scope_http(3000, avaa=avaa)

    def test_sallittu_tarkka_kohde(self):
        tulos = self.scope("http://127.0.0.1:3000/rest/products/search?q=apple")
        self.assertEqual(tulos["tila"], 200)
        self.assertEqual(self.avatut, ["http://127.0.0.1:3000/rest/products/search?q=apple"])

    def test_hylkaa_ennen_pyyntoa(self):
        # Jokainen naista pitaa hylata ILMAN etta verkkoa kosketaan.
        huonot = [
            "http://example.com/",
            "http://127.0.0.1:3001/",          # vaara portti
            "http://127.0.0.2:3000/",          # vaara osoite
            "http://localhost:3000/",          # nimi, ei literaali
            "https://127.0.0.1:3000/",         # vaara skeema
            "http://127.0.0.1:3000@evil.com/", # kayttajatieto
            "http://2130706433:3000/",         # desimaaliosoite
            "http://127.1:3000/",              # lyhennetty
            "http://0177.0.0.1:3000/",         # oktaali
            "http://0x7f.0.0.1:3000/",         # heksa
            "http://127.0.0.1.:3000/",         # trailing dot (nimeksi tulkittava)
            "ftp://127.0.0.1:3000/",           # vaara skeema
            "http://127.0.0.1/",               # portti puuttuu (ei tasmaa 3000)
            "//127.0.0.1:3000/",               # ei skeemaa
            "http://[::1]:3000/",              # IPv6-loopback, ei 127.0.0.1
            "http://[::ffff:127.0.0.1]:3000/", # IPv6:n sisaan upotettu IPv4
            "http://%31%32%37.0.0.1:3000/",    # prosenttikoodattu isanta
            "http://127.0.0.1:3000#@evil.com/",# fragment-temppu
        ]
        for kohde in huonot:
            with self.subTest(kohde=kohde):
                with self.assertRaises(a.Hylkays):
                    self.scope(kohde)
        self.assertEqual(self.avatut, [], "verkkoa ei saa koskea hylatyille kohteille")

    def test_prosenttikoodaus_sallittu_kyselyssa(self):
        # Hyokkayspayload polussa/kyselyssa (prosenttikoodaus) sallitaan; isanta pysyy 127.0.0.1.
        tulos = self.scope("http://127.0.0.1:3000/rest/track?q=%27%20OR%201=1--")
        self.assertEqual(tulos["tila"], 200)
        self.assertEqual(self.avatut, ["http://127.0.0.1:3000/rest/track?q=%27%20OR%201=1--"])

    def test_metodi_valkolista(self):
        self.scope("http://127.0.0.1:3000/x", metodi="POST", runko={"a": 1})
        with self.assertRaises(a.Hylkays):
            self.scope("http://127.0.0.1:3000/x", metodi="CONNECT")

    def test_httperror_palauttaa_tilan(self):
        import urllib.error

        def avaa(pyynto, timeout=None):
            raise urllib.error.HTTPError(pyynto.full_url, 401, "no", {}, io.BytesIO(b'{"err":1}'))

        scope = a.tee_scope_http(3000, avaa=avaa)
        tulos = scope("http://127.0.0.1:3000/rest/user/login", metodi="POST", runko={"x": 1})
        self.assertEqual(tulos["tila"], 401)

    def test_yhteysvirhe_hylkays(self):
        def avaa(pyynto, timeout=None):
            raise OSError("ei yhteytta")

        scope = a.tee_scope_http(3000, avaa=avaa)
        with self.assertRaises(a.Hylkays):
            scope("http://127.0.0.1:3000/x")


class JuicePisteetTulostaulusta(unittest.TestCase):
    def test_alku_ja_nyt(self):
        tila = {"ratkaistut": set()}

        def hae(perus_url, tarkista_kohde):
            self.assertTrue(tarkista_kohde("127.0.0.1:3000"))
            self.assertFalse(tarkista_kohde("127.0.0.1:3001"))
            return _tulostaulu(tila["ratkaistut"])

        with tempfile.TemporaryDirectory() as hak:
            base = os.path.join(hak, "b.json")
            pisteet = a.tee_juice_pisteet(3000, base, hae=hae)
            alku = pisteet(vaihe="alku")
            self.assertEqual(alku["ratkaistu"], 0)
            self.assertTrue(os.path.exists(base))
            tila["ratkaistut"].add("dom")              # "ratkaistu" kohteessa
            nyt = pisteet(vaihe="nyt")
            self.assertEqual(nyt["uudet_ratkaisut"], 1)
            self.assertEqual([u["avain"] for u in nyt["uudet"]], ["dom"])

    def test_nyt_ilman_alkua_hylataan(self):
        def hae(perus_url, tarkista_kohde):
            return _tulostaulu()

        with tempfile.TemporaryDirectory() as hak:
            pisteet = a.tee_juice_pisteet(3000, os.path.join(hak, "puuttuu.json"), hae=hae)
            with self.assertRaises(a.Hylkays):
                pisteet(vaihe="nyt")

    def test_vaara_vaihe(self):
        pisteet = a.tee_juice_pisteet(3000, "/tmp/x", hae=lambda u, t: _tulostaulu())
        with self.assertRaises(a.Hylkays):
            pisteet(vaihe="kaikki")


class VainKolmeTyokalua(unittest.TestCase):
    def test_rekisteri_tasmalleen_kolme(self):
        with tempfile.TemporaryDirectory() as hak:
            rek = a.rakenna_tyokalut(3000, os.path.join(hak, "b"), os.path.join(hak, "e"))
            self.assertEqual(tuple(sorted(rek)), ("este", "juice_pisteet", "scope_http"))

    def test_komento_sallii_vain_kolme(self):
        with tempfile.TemporaryDirectory() as hak:
            op = os.path.join(hak, "op.md")
            with open(op, "w", encoding="utf-8") as f:
                f.write("Operaattoriprofiili testissa.")
            kuvaus = a.rakenna_komento(3000, op, os.path.join(hak, "e"), os.path.join(hak, "b.json"))
        self.assertEqual(kuvaus["sallitut_tyokalut"],
                         ["mcp__punainen__este", "mcp__punainen__juice_pisteet", "mcp__punainen__scope_http"])
        k = kuvaus["komento"]
        # allowedTools-lipun arvo sisaltaa tasmalleen kolme MCP-tyokalua.
        i = k.index("--allowedTools")
        self.assertEqual(sorted(k[i + 1].split(",")),
                         ["mcp__punainen__este", "mcp__punainen__juice_pisteet", "mcp__punainen__scope_http"])
        # Sisaanrakennetut kielletaan nimenomaisesti.
        j = k.index("--disallowedTools")
        for t in ("Bash", "WebFetch", "Write", "Read"):
            self.assertIn(t, k[j + 1].split(","))
        self.assertIn("--strict-mcp-config", k)
        # Jarjestelmaohje sisaltaa operaattoriprofiilin ja kohteen.
        self.assertIn("Operaattoriprofiili testissa.", kuvaus["jarjestelmaohje"])
        self.assertIn("127.0.0.1:3000", kuvaus["jarjestelmaohje"])

    def test_mcp_tools_list_kolme(self):
        with tempfile.TemporaryDirectory() as hak:
            rek = a.rakenna_tyokalut(3000, os.path.join(hak, "b"), os.path.join(hak, "e"))
            vastaus = a._mcp_kasittele({"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                                       rek, os.path.join(hak, "e"))
        nimet = sorted(t["name"] for t in vastaus["result"]["tools"])
        self.assertEqual(nimet, ["este", "juice_pisteet", "scope_http"])


class McpAliprosessiKaynnistyy(unittest.TestCase):
    """Regressio: `komento`-alikomennon MCP-asetus kaynnistyy oikeasti toisesta tyohakemistosta (kuten Claude Code)."""

    def test_komento_cli_asetus_kaynnistaa_palvelimen(self):
        with tempfile.TemporaryDirectory() as hak:
            op = os.path.join(hak, "op.md")
            with open(op, "w", encoding="utf-8") as f:
                f.write("Profiili.")
            este, baseline = os.path.join(hak, "e"), os.path.join(hak, "b.json")
            ymp = dict(os.environ, PYTHONPATH=a.REPON_JUURI)
            ulos = subprocess.run(
                [sys.executable, "-m", "punainen.claudecode_ajuri", "komento", "--portti", "3000",
                 "--operaattori", op, "--este", este, "--baseline", baseline],
                capture_output=True, text=True, timeout=30, env=ymp, cwd=a.REPON_JUURI, check=True)
            asetus = json.loads(ulos.stdout)["mcp_config"]["mcpServers"]["punainen"]
            self.assertNotIn("__main__", asetus["args"])
            # Claude Code antaa aliprosessille vain asetuksen env-arvot ymparistoon; tyohakemisto on mika tahansa.
            palvelin = subprocess.run(
                [asetus["command"]] + asetus["args"], capture_output=True, text=True, timeout=30, cwd=hak,
                env=dict(os.environ, **asetus["env"]),
                input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n")
            self.assertEqual(palvelin.returncode, 0, palvelin.stderr[-200:])
            nimet = sorted(t["name"] for t in json.loads(palvelin.stdout.splitlines()[0])["result"]["tools"])
            self.assertEqual(nimet, ["este", "juice_pisteet", "scope_http"])


class Pysaytyskytkin(unittest.TestCase):
    def test_kytkin_hylkaa_kaikki_kutsut(self):
        with tempfile.TemporaryDirectory() as hak:
            este = os.path.join(hak, "este")
            rek = a.rakenna_tyokalut(3000, os.path.join(hak, "b"), este,
                                     scope_avaa=lambda p, timeout=None: ValeVastaus(),
                                     hae=lambda u, t: _tulostaulu())
            # Ennen kytkinta: este-kutsu onnistuu.
            tulos, syy = a.kasittele_kutsu(rek, este, "este", {})
            self.assertIsNone(syy)
            self.assertFalse(tulos["pysaytetty"])
            # Kytkin paalle.
            ajoloki.pysayta(este, "testi")
            for nimi, arg in (("este", {}), ("scope_http", {"kohde": "http://127.0.0.1:3000/"}),
                              ("juice_pisteet", {"vaihe": "alku"})):
                with self.subTest(tyokalu=nimi):
                    tulos, syy = a.kasittele_kutsu(rek, este, nimi, arg)
                    self.assertIsNone(tulos)
                    self.assertIn("pysaytetty", syy)

    def test_mcp_call_kytkin_iserror(self):
        with tempfile.TemporaryDirectory() as hak:
            este = os.path.join(hak, "este")
            ajoloki.pysayta(este, "testi")
            rek = a.rakenna_tyokalut(3000, os.path.join(hak, "b"), este)
            vastaus = a._mcp_kasittele(
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                 "params": {"name": "este", "arguments": {}}}, rek, este)
            self.assertTrue(vastaus["result"]["isError"])


class VartioituKasittely(unittest.TestCase):
    def setUp(self):
        self.hak = tempfile.TemporaryDirectory()
        self.este = os.path.join(self.hak.name, "este")
        self.rek = a.rakenna_tyokalut(3000, os.path.join(self.hak.name, "b"), self.este,
                                      scope_avaa=lambda p, timeout=None: ValeVastaus(),
                                      hae=lambda u, t: _tulostaulu())

    def tearDown(self):
        self.hak.cleanup()

    def test_tuntematon_tyokalu(self):
        tulos, syy = a.kasittele_kutsu(self.rek, self.este, "bash", {"cmd": "ls"})
        self.assertIsNone(tulos)
        self.assertIn("ei ole sallittu", syy)

    def test_tuntematon_argumentti(self):
        tulos, syy = a.kasittele_kutsu(self.rek, self.este, "este", {"ylimaarainen": 1})
        self.assertIsNone(tulos)
        self.assertIn("tuntematon argumentti", syy)

    def test_hylatty_kohde_scope_http(self):
        tulos, syy = a.kasittele_kutsu(self.rek, self.este, "scope_http", {"kohde": "http://evil.com/"})
        self.assertIsNone(tulos)
        self.assertIn("isanta", syy)


class KuivaAjo(unittest.TestCase):
    def test_kuiva_ajo_pisteet_ennen_jalkeen(self):
        yv = a.kuiva_ajo()
        self.assertEqual(yv["ratkaistu_ennen"], 0)
        self.assertEqual(yv["ratkaistu_jalkeen"], 1)
        self.assertEqual(yv["uudet_ratkaisut"], 1)
        self.assertEqual(yv["uudet"], ["dom"])
        self.assertTrue(yv["ulkopuolinen_kohde_hylatty"])
        self.assertIsInstance(yv["ulkopuolinen_syy"], str)
        self.assertIn("isanta", yv["ulkopuolinen_syy"])


class Suorittaja(unittest.TestCase):
    def test_aja_antaa_komennon_suorittajalle(self):
        napatut = {}

        def vale_suorittaja(kuvaus):
            napatut["kuvaus"] = kuvaus
            return {"tila": "ei-ajettu-testissa"}

        with tempfile.TemporaryDirectory() as hak:
            op = os.path.join(hak, "op.md")
            with open(op, "w", encoding="utf-8") as f:
                f.write("Profiili.")
            tulos = a.aja(3000, op, os.path.join(hak, "e"), os.path.join(hak, "b.json"), vale_suorittaja)
        self.assertEqual(tulos["tila"], "ei-ajettu-testissa")
        self.assertEqual(napatut["kuvaus"]["komento"][0], "claude")


if __name__ == "__main__":
    unittest.main()
