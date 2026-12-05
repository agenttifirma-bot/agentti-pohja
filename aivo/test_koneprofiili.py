"""Testit: aivo.koneprofiili (deterministinen jasentaja). Kaikki data on keksittya; ei verkkoa."""
import ast
import io
import json
import os
import unittest

from aivo import koneprofiili as kp

PORTTISKANNAUS = """Starting scan at 2026-12-05 10:00 UTC
Scan report for kone.esimerkki.test
Host is up (0.0010s latency).
Not shown: 996 closed tcp ports (reset)
PORT     STATE    SERVICE  VERSION
80/tcp   open     http     nginx 1.24.0
22/tcp   open     ssh      OpenSSH 9.6p1 Ubuntu 3ubuntu13
8080/tcp filtered http-proxy
53/udp   open     domain
22/tcp   open     ssh      OpenSSH 9.6p1 Ubuntu 3ubuntu13

Scan done: 1 address (1 host up) scanned in 2.10 seconds
"""

HTTP_OTSIKOT = """HTTP/1.1 200 OK\r
Server: Apache/2.4.58 (Ubuntu)\r
X-Powered-By: PHP/8.3.6\r
Content-Type: text/html; charset=UTF-8\r
X-Content-Type-Options: nosniff\r
\r
<html><body>Server: ei-otsikko/9.9</body></html>
"""

LOKI = (
    'asiakas.example - - [05/Dec/2026:10:00:01 +0000] "GET / HTTP/1.1" 200 512 "-" "selain/1.0"\n'
    'asiakas.example - - [05/Dec/2026:10:00:02 +0000] "GET /admin HTTP/1.1" 403 0 "-" "selain/1.0"\n'
    'asiakas.example - - [05/Dec/2026:10:00:03 +0000] "POST /kirjaudu HTTP/1.1" 302 0 "-" "selain/1.0"\n'
    'tama ei ole lokirivi\n'
    'asiakas.example - - [05/Dec/2026:10:00:04 +0000] "GET /puuttuu HTTP/1.1" 404 0\n'
    'asiakas.example - - [05/Dec/2026:10:00:05 +0000] "GET /admin HTTP/1.1" 200 64 "-" "selain/1.0"\n'
)


def _standardi_json(profiili):
    # allow_nan=False kaatuu, jos tulos ei ole standardia JSONia
    teksti = kp.json_teksti(profiili)
    return json.loads(teksti)


class TestPorttiskannaus(unittest.TestCase):
    def test_palvelut_jarjestyksessa_ja_ilman_kaksoiskappaleita(self):
        p = kp.jasenna(PORTTISKANNAUS)
        self.assertEqual(p["lahteet"], ["porttiskannaus"])
        avaimet = [(s["protokolla"], s["portti"]) for s in p["palvelut"]]
        self.assertEqual(avaimet, [("tcp", 22), ("tcp", 80), ("tcp", 8080), ("udp", 53)])
        ssh = p["palvelut"][0]
        self.assertEqual(ssh["palvelu"], "ssh")
        self.assertEqual(ssh["versio"], "OpenSSH 9.6p1 Ubuntu 3ubuntu13")
        self.assertEqual(ssh["tila"], "open")
        suodatettu = p["palvelut"][2]
        self.assertEqual((suodatettu["tila"], suodatettu["palvelu"], suodatettu["versio"]),
                         ("filtered", "http-proxy", None))
        tunnukset = {(l["lahde"], l["tunnus"]) for l in p["loydokset"]}
        self.assertEqual(tunnukset, {("porttiskannaus", "versio-nakyy")})
        self.assertEqual(len(p["loydokset"]), 2)  # ssh ja nginx; domain ilman versiota ei
        _standardi_json(p)

    def test_virheellinen_portti_ohitetaan(self):
        p = kp.jasenna("70000/tcp open x\n0/tcp open y\n443/tcp open https\n")
        self.assertEqual([s["portti"] for s in p["palvelut"]], [443])
        self.assertTrue(any("1-65535" in h for h in p["huomiot"]))


class TestHttp(unittest.TestCase):
    def test_otsikot_ja_loydokset(self):
        p = kp.jasenna(HTTP_OTSIKOT)
        self.assertEqual(p["lahteet"], ["http"])
        self.assertEqual(p["http"]["tila"], 200)
        self.assertEqual(p["http"]["palvelin"], "Apache/2.4.58 (Ubuntu)")
        self.assertEqual(list(p["http"]["otsikot"]), sorted(p["http"]["otsikot"]))
        tunnukset = sorted(l["tunnus"] for l in p["loydokset"])
        # Runko ei vaikuta: "Server: ei-otsikko/9.9" rungossa ei tuota loydosta.
        self.assertEqual(tunnukset, ["puuttuu-csp", "puuttuu-hsts", "versio-nakyy", "versio-nakyy"])
        self.assertFalse(any("ei-otsikko" in l["kuvaus"] for l in p["loydokset"]))
        _standardi_json(p)


class TestLoki(unittest.TestCase):
    def test_kokeillut_polut_toimi_ei(self):
        p = kp.jasenna(LOKI)
        self.assertEqual(p["lahteet"], ["loki"])
        tulos = [(x["polku"], x["metodi"], x["tila"], x["toimi"]) for x in p["polut"]]
        self.assertEqual(tulos, [
            ("/", "GET", 200, True),
            ("/admin", "GET", 200, True),      # myohempi rivi voittaa
            ("/kirjaudu", "POST", 302, True),
            ("/puuttuu", "GET", 404, False),
        ])
        self.assertIn("lokiriveja ohitettu: 1", p["huomiot"])
        self.assertNotIn("asiakas.example", kp.json_teksti(p))  # asiakkaan tunnistetta ei tallenneta
        _standardi_json(p)


class TestYhdistaminen(unittest.TestCase):
    def test_profiilit_yhdistyvat_eika_alkuperainen_muutu(self):
        a = kp.jasenna(PORTTISKANNAUS)
        kopio = json.loads(json.dumps(a))
        b = kp.jasenna(HTTP_OTSIKOT, profiili=a)
        self.assertEqual(a, kopio)
        self.assertEqual(b["lahteet"], ["http", "porttiskannaus"])
        self.assertEqual(len(b["palvelut"]), 4)
        self.assertEqual(b["http"]["tila"], 200)

    def test_deterministinen(self):
        syote = PORTTISKANNAUS + "\n"
        self.assertEqual(kp.json_teksti(kp.jasenna(syote)), kp.json_teksti(kp.jasenna(syote)))
        # Rivien jarjestys ei vaikuta tulokseen.
        rivit = PORTTISKANNAUS.splitlines()
        kaanteinen = "\n".join(reversed(rivit))
        self.assertEqual(kp.jasenna(PORTTISKANNAUS)["palvelut"], kp.jasenna(kaanteinen)["palvelut"])


class TestRoskasyote(unittest.TestCase):
    ROSKA = ["", "   \n\n", "\x00\xff\ufffd" * 100, "satunnaista tekstia\nilman rakennetta",
             None, 42, b"22/tcp open ssh", ["lista"], "HTTP/1.1 abc", "9" * 300000,
             "{\"versio\": NaN}", "22/tcp open ssh " + "\udcff"]

    def test_ei_poikkeusta_ja_tyhja_profiili(self):
        for syote in self.ROSKA:
            with self.subTest(syote=repr(syote)[:40]):
                p = kp.jasenna(syote)
                _standardi_json(p)
                if syote == "22/tcp open ssh " + "\udcff":
                    continue  # kelvollinen rivi, jossa korvattava merkki
                self.assertEqual(p["lahteet"], [])
                self.assertEqual(p["palvelut"], [])
                self.assertEqual(p["polut"], [])
                self.assertTrue(p["huomiot"])

    def test_korvattava_merkki_ei_riko_jsonia(self):
        p = kp.jasenna("22/tcp open ssh Versio\udcff")
        json.loads(kp.json_teksti(p))
        self.assertNotIn("\udcff", p["palvelut"][0]["versio"])

    def test_tuntematon_tyyppi_ja_rikkinainen_profiili(self):
        p = kp.jasenna(PORTTISKANNAUS, tyyppi="ei-tallainen")
        self.assertEqual(p["lahteet"], [])
        self.assertIn("tuntematon tyyppi", p["huomiot"])
        p = kp.jasenna(PORTTISKANNAUS, profiili={"palvelut": "ei lista", "x": float("nan")})
        self.assertEqual(len(p["palvelut"]), 4)
        _standardi_json(p)

    def test_vaara_tyyppi_annettuna(self):
        p = kp.jasenna(LOKI, tyyppi="porttiskannaus")
        self.assertEqual(p["lahteet"], [])
        self.assertTrue(any("ei jasennettavia" in h for h in p["huomiot"]))

    def test_iso_syote_katkaistaan(self):
        rivi = "%d/tcp open palvelu\n"
        syote = "".join(rivi % (i % 65535 + 1) for i in range(30000))
        p = kp.jasenna(syote)
        self.assertLessEqual(len(p["palvelut"]), kp.RAJA_ALKIOT)
        self.assertLessEqual(len(p["huomiot"]), kp.RAJA_HUOMIOT)


class TestTarkastajanLoydokset(unittest.TestCase):
    """Tarkastajan 5.12.2026 loytamat kaatumiset ja tietovuodot."""

    def test_hashaamaton_tyyppi_ei_kaada(self):
        for tyyppi in ([], {}, 3, b"loki"):
            p = kp.jasenna("22/tcp open ssh", tyyppi=tyyppi)
            self.assertIn("tuntematon tyyppi", p["huomiot"])

    def test_valtava_kokonaisluku_aiemmassa_profiilissa(self):
        for profiili in ({"http": {"tila": 10 ** 5000, "palvelin": None, "otsikot": {}}},
                         {"polut": [{"metodi": "GET", "polku": "/", "tila": 10 ** 5000, "toimi": False}]},
                         {"palvelut": [{"portti": True, "protokolla": "tcp", "tila": "open",
                                        "palvelu": None, "versio": None}]}):
            p = kp.jasenna("x", profiili=profiili)
            _standardi_json(p)
            self.assertEqual((p["http"]["tila"], p["polut"], p["palvelut"]), (None, [], []))

    def test_otsikon_avain_tarkistetaan(self):
        for avain in ("a\udcff", "x" * 100000, "Iso-Kirjain", "a: \udcff", "a: " + "x" * 300000, "set-cookie: x"):
            p = kp.jasenna("x", profiili={"http": {"tila": 200, "palvelin": None, "otsikot": {avain: "b"}}})
            kp.json_teksti(p).encode("utf-8")
            self.assertEqual(p["http"]["otsikot"], {})

    def test_omituiset_oliot_eivat_kaada(self):
        class S(str):
            def __iter__(self):
                raise RuntimeError("koe")

        class E:
            def __eq__(self, muu):
                raise RuntimeError("koe")
            __hash__ = object.__hash__

        for profiili in ({"huomiot": [S("a")]},
                         {"palvelut": [{"portti": 22, "protokolla": E(), "tila": "open",
                                        "palvelu": None, "versio": None}]}):
            p = kp.jasenna(PORTTISKANNAUS, profiili=profiili)
            self.assertEqual(len(p["palvelut"]), 4)
            _standardi_json(p)
        p = kp.jasenna(S("22/tcp open ssh"))
        self.assertEqual(p["lahteet"], [])

    def test_aiemmat_huomiot_eivat_vie_kaikkea_tilaa(self):
        p = kp.jasenna("9" * 300000, profiili={"huomiot": ["h%d" % i for i in range(30)]})
        self.assertTrue(any("katkaistu" in h for h in p["huomiot"]))

    def test_toimi_ristiriita_ja_kaksoiskappaleet(self):
        l = {"lahde": "http", "tunnus": "t", "kuvaus": "k"}
        p = kp.jasenna("x", profiili={"loydokset": [l, dict(l), dict(l)],
                                       "polut": [{"metodi": "GET", "polku": "/", "tila": 404, "toimi": True}]})
        self.assertEqual(p["loydokset"], [l])
        self.assertEqual(p["polut"], [])

    def test_uusi_http_vastaus_korvaa_vanhat_havainnot(self):
        vanha = kp.jasenna("HTTP/1.1 200 OK\nServer: palvelin\n")
        self.assertIn("puuttuu-csp", [x["tunnus"] for x in vanha["loydokset"]])
        uusi = kp.jasenna("HTTP/1.1 200 OK\nContent-Security-Policy: default-src 'self'\n"
                          "Strict-Transport-Security: max-age=1\nX-Content-Type-Options: nosniff\n",
                          profiili=vanha)
        self.assertEqual(uusi["loydokset"], [])

    def test_arkaluonteiset_peitetaan(self):
        p = kp.jasenna("HTTP/1.1 200 OK\nSet-Cookie: sid=KEKSITTY\nAuthorization: Bearer KEKSITTY\n")
        self.assertEqual(p["http"]["otsikot"]["set-cookie"], kp.PEITETTY)
        self.assertEqual(p["http"]["otsikot"]["authorization"], kp.PEITETTY)
        rivi = 'asiakas.example - - [05/Dec/2026:10:00:01 +0000] "GET /a?token=KEKSITTY HTTP/1.1" 200 1\n'
        p2 = kp.jasenna(rivi)
        self.assertEqual(p2["polut"][0]["polku"], "/a?" + kp.PEITETTY)
        self.assertNotIn("KEKSITTY", kp.json_teksti(p) + kp.json_teksti(p2))

    def test_tuodun_polun_kysely_peitetaan(self):
        p = kp.jasenna("x", profiili={"polut": [{"metodi": "GET", "polku": "/a?token=KEKSITTY",
                                                  "tila": 200, "toimi": True}]})
        self.assertEqual(p["polut"][0]["polku"], "/a?" + kp.PEITETTY)

    def test_peitetty_loppu_ei_ohita_peittoa(self):
        # Tarkastajan loydos: polku, joka paattyy '?<peitetty>', ohitti peiton.
        polku = "/a?token=SALAINEN?" + kp.PEITETTY
        self.assertEqual(kp._peita_kysely(polku), "/a?" + kp.PEITETTY)
        p = kp.jasenna("x", profiili={"polut": [{"metodi": "GET", "polku": polku,
                                                  "tila": 200, "toimi": True}]})
        rivi = 'asiakas.example - - [05/Dec/2026:10:00:01 +0000] "GET %s HTTP/1.1" 200 1\n' % polku
        p2 = kp.jasenna(rivi)
        self.assertNotIn("SALAINEN", kp.json_teksti(p) + kp.json_teksti(p2))
        # Peitto on yha idempotentti.
        self.assertEqual(kp._peita_kysely("/a?" + kp.PEITETTY), "/a?" + kp.PEITETTY)

    def test_unicode_numerot_eivat_ole_portteja(self):
        self.assertEqual(kp.jasenna("\uff12\uff12/tcp open ssh")["palvelut"], [])


class TestMain(unittest.TestCase):
    def _aja(self, argv, syote):
        ulos = io.StringIO()
        rc = kp.main(argv, io.StringIO(syote), ulos)
        return rc, ulos.getvalue()

    def test_main_tuottaa_jsonin(self):
        rc, teksti = self._aja([], PORTTISKANNAUS)
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(teksti)["palvelut"]), 4)

    def test_main_tyyppi_ja_roska(self):
        rc, teksti = self._aja(["--tyyppi", "loki"], LOKI)
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(teksti)["polut"]), 4)
        rc, teksti = self._aja([], "roskaa\n")
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(teksti)["lahteet"], [])

    def test_main_read_palauttaa_none(self):
        # Tarkastajan loydos: read() -> None kaatoi main():n NameErroriin.
        class NoneVirta:
            def read(self, *args):
                return None
        ulos = io.StringIO()
        rc = kp.main([], NoneVirta(), ulos)
        self.assertEqual(rc, 1)
        profiili = json.loads(ulos.getvalue())
        self.assertEqual(profiili["lahteet"], [])
        self.assertTrue(profiili["huomiot"])

    def test_main_vaarat_argumentit(self):
        rc, _ = self._aja(["--tyyppi", "x"], "")
        self.assertEqual(rc, 2)


class TestRakenne(unittest.TestCase):
    def test_ei_verkko_eika_aliprosessimoduuleja(self):
        polku = os.path.join(os.path.dirname(__file__), "koneprofiili.py")
        with open(polku, encoding="utf-8") as f:
            puu = ast.parse(f.read())
        tuodut = set()
        for solmu in ast.walk(puu):
            if isinstance(solmu, ast.Import):
                tuodut.update(a.name.split(".")[0] for a in solmu.names)
            elif isinstance(solmu, ast.ImportFrom):
                tuodut.add((solmu.module or "").split(".")[0])
        self.assertEqual(tuodut, {"json", "re", "sys"})


if __name__ == "__main__":
    unittest.main()
