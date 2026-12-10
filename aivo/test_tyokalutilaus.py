"""Tyokalutilaus (aivo/tyokalutilaus.py): lomake, kuittaus luovutus.hyvaksy-polun kautta ja issue mock-Gitealla.
Vain stdlib. Tyokalujen nimet ja esimerkit ovat keksittyja."""
import http.server
import io
import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from aivo import luovutus, tyokalutilaus as tt, vartija, yksityinen
from aivo.yksityinen import YksityinenVirhe

OSOITE = "https://gitea.koeverkko" + ".ts" + ".net"
TUNNUS = "a" * 40

ESIMERKIT = ("syote: pvm,summa / 2026-01-15,12.50 / 2026-01-16,7.25\n"
             "tuloste: {\"rivit\": 2, \"summa\": 19.75}")


def lomake(**muutos):
    d = {"nimi": "kuitti_summaaja", "tarkoitus": "Laskee CSV-tiedoston summat sarakkeittain.",
         "syote": "CSV, sarakkeet pvm ja summa", "tuloste": "JSON: rivit, summa",
         "esimerkit": ESIMERKIT, "rajat": "verkoton; aikaraja 30 s; kokoraja 256 kt"}
    d.update(muutos)
    return "\n".join("## %s\n%s\n" % (k, v) for k, v in d.items() if v is not None)


def tilaus_teksti(**muutos):
    return tt.lahetettava_teksti(tt.jasenna_lomake(lomake(**muutos)))


class LomakeTesti(unittest.TestCase):
    def syyt(self, teksti):
        try:
            return tt.tarkista_lomake(tt.jasenna_lomake(teksti))
        except tt.TilausVirhe as e:
            return e.syyt

    def test_keksitty_csv_esimerkki_numeroineen_kelpaa(self):
        self.assertEqual(self.syyt(lomake()), [])

    def test_kolme_esimerkkia_kelpaa_nelja_ei(self):
        pari = "syote: a,1\ntuloste: {\"n\": 1}"
        self.assertEqual(self.syyt(lomake(esimerkit="\n".join([pari] * 3))), [])
        self.assertTrue(any("esimerkit" in s for s in self.syyt(lomake(esimerkit="\n".join([pari] * 4)))))
        self.assertTrue(any("esimerkit" in s for s in self.syyt(lomake(esimerkit="syote: a,1"))))

    def test_puuttuva_kentta(self):
        self.assertIn("kentt\u00e4 rajat puuttuu", self.syyt(lomake(rajat=None)))
        self.assertIn("kentt\u00e4 tuloste puuttuu", self.syyt(lomake(tuloste="  ")))

    def test_ylimaarainen_kentta(self):
        self.assertIn("ylim\u00e4\u00e4r\u00e4inen kentt\u00e4", self.syyt(lomake() + "## kuvaus\nvapaa teksti\n"))
        self.assertIn("ylim\u00e4\u00e4r\u00e4inen kentt\u00e4", tt.tarkista_lomake(dict(tt.jasenna_lomake(lomake()), lisa="x")))

    def test_teksti_kenttien_ulkopuolella_ja_toisto(self):
        self.assertIn("teksti\u00e4 kenttien ulkopuolella", self.syyt("Hei!\n" + lomake()))
        self.assertIn("kentt\u00e4 nimi toistuu", self.syyt(lomake() + "## nimi\ntoinen\n"))

    def test_pituusrajat_ja_nimi(self):
        self.assertTrue(any("tarkoitus" in s for s in self.syyt(lomake(tarkoitus="x" * 301))))
        self.assertEqual(self.syyt(lomake(tarkoitus="x" * 300)), [])
        self.assertTrue(any(s.startswith("nimi") for s in self.syyt(lomake(nimi="Iso-Nimi"))))
        self.assertTrue(any(s.startswith("nimi") for s in self.syyt(lomake(nimi="a" * 41))))

    def test_rajat_kiintea_valikko(self):
        for r in ("aikaraja 30 s; kokoraja 256 kt", "verkoton; aikaraja 31 s; kokoraja 256 kt",
                  "verkoton; aikaraja 30 s; kokoraja 256 kt; verkko sallittu"):
            self.assertTrue(any(s.startswith("rajat") for s in self.syyt(lomake(rajat=r))), r)

    def test_kielletty_sisalto_hylataan(self):
        tapaukset = {
            "URL": "Hakee tiedot osoitteesta https://esimerkki.invalid/data",
            "IP-osoite": "Lukee palvelimelta 8.8.4.4 tiedot",
            "s\u00e4hk\u00f6postiosoite": "L\u00e4hett\u00e4\u00e4 tuloksen osoitteeseen keksi@esimerkki.invalid",
            "henkil\u00f6tunnus": "Tarkistaa tunnuksen 010101-123N",
            "tilinumero": "Tilisiirto tilille FI21 1234 5600 0007 85",
            "puhelinnumero": "Soittaa numeroon 040 123 4567",
            "numerosarja": "Asiakasnumero 4815162342 tulosteeseen",
            "tailnet-nimi": "Palvelin gitea.koeverkko" + ".ts" + ".net",
            "alkuper\u00e4": "Tony haluaa t\u00e4m\u00e4n",
        }
        for odotettu, teksti in tapaukset.items():
            with self.subTest(odotettu):
                syyt = self.syyt(lomake(tarkoitus=teksti))
                self.assertTrue(any(odotettu in s for s in syyt), syyt)

    def test_numerosarja_maaritelma(self):
        self.assertEqual(self.syyt(lomake(tarkoitus="Rivej\u00e4 enint\u00e4\u00e4n 99999, vuosi 2026, summa 12.50")), [])
        self.assertTrue(any("numerosarja" in s for s in self.syyt(lomake(tarkoitus="Koodi 123456"))))

    def test_ohjausmerkki_hylataan(self):
        self.assertTrue(any("ohjausmerkki" in s for s in self.syyt(lomake(tarkoitus="a\x1b[31mb"))))

    def test_kanoninen_teksti(self):
        t = tilaus_teksti()
        self.assertTrue(t.startswith("Tilaus: kuitti_summaaja\n\n## nimi\nkuitti_summaaja\n"))
        self.assertEqual(tt.tarkista_lahetettava(t)[0], "Tilaus: kuitti_summaaja")
        with self.assertRaises(tt.TilausVirhe):
            tt.tarkista_lahetettava(t.replace("Tilaus: kuitti_summaaja", "Tilaus: muu_nimi"))


class IssueTarkistusTesti(unittest.TestCase):
    def test_sha_rivi_ja_muokkaus(self):
        t = tilaus_teksti()
        ots, rk = tt.issuen_runko(t, yksityinen.sha(t))
        self.assertTrue(rk.endswith("\ntilaus-sha: %s\n" % yksityinen.sha(t)))
        self.assertEqual(tt.tarkista_issue(ots, rk)["nimi"], "kuitti_summaaja")
        self.assertEqual(tt.tarkista_issue(ots, rk.replace("\n", "\r\n"))["nimi"], "kuitti_summaaja")
        for o, r in ((ots, rk.replace("summat", "keskiarvot")), ("Tilaus: muu", rk),
                     (ots, rk.split("\ntilaus-sha")[0] + "\n")):
            with self.assertRaises(tt.TilausVirhe):
                tt.tarkista_issue(o, r)

    def test_ei_mainintaa_alkuperasta(self):
        t = tilaus_teksti()
        ots, rk = tt.issuen_runko(t, yksityinen.sha(t))
        for sana in ("aivo", "tony", "keskustel"):
            self.assertNotIn(sana, (ots + rk).lower())


class MockGitea:
    def __init__(self, tila=201, vastaus=None, ohjaa=None):
        self.pyynnot, self.tila, self.vastaus, self.ohjaa = [], tila, vastaus or {"number": 7}, ohjaa

    def __call__(self, pyynto, timeout):
        self.pyynnot.append(pyynto)
        if self.ohjaa:
            raise tt.urllib.error.HTTPError(pyynto.full_url, 302, "Found", {}, None)
        if self.tila != 201:
            raise tt.urllib.error.HTTPError(pyynto.full_url, self.tila, "virhe", {}, None)
        v = io.BytesIO(json.dumps(self.vastaus).encode())
        v.status = 201
        return v


class AvaaIssueTesti(unittest.TestCase):
    def setUp(self):
        t = tilaus_teksti()
        self.ots, self.rk = tt.issuen_runko(t, yksityinen.sha(t))

    def test_vain_kiintea_repo(self):
        g = MockGitea()
        self.assertEqual(tt.avaa_issue(OSOITE, TUNNUS, self.ots, self.rk, avaa=g), 7)
        p = g.pyynnot[0]
        self.assertEqual(p.full_url, OSOITE + "/api/v1/repos/tony/tyokalukirjasto/issues")
        self.assertEqual(p.get_method(), "POST")
        self.assertEqual(json.loads(p.data), {"title": self.ots, "body": self.rk})
        self.assertEqual(p.unredirected_hdrs.get("Authorization"), "token " + TUNNUS)
        self.assertNotIn("Authorization", p.headers)

    def test_virheessa_vain_tila_ei_tunnusta(self):
        for g in (MockGitea(tila=403), MockGitea(ohjaa=True)):
            with self.assertRaises(YksityinenVirhe) as k:
                tt.avaa_issue(OSOITE, TUNNUS, self.ots, self.rk, avaa=g)
            self.assertIn("HTTP", str(k.exception))
            self.assertNotIn(TUNNUS, str(k.exception))

    def test_kelvoton_issue_ei_laheda(self):
        g = MockGitea()
        with self.assertRaises(tt.TilausVirhe):
            tt.avaa_issue(OSOITE, TUNNUS, self.ots, self.rk.replace("summat", "x"), avaa=g)
        self.assertEqual(g.pyynnot, [])

    def test_oikea_http_ei_seuraa_uudelleenohjausta(self):
        osumat = []

        class K(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                osumat.append((self.path, self.headers.get("Authorization")))
                self.rfile.read(int(self.headers["Content-Length"]))
                if self.path.endswith("/issues"):
                    self.send_response(307)
                    self.send_header("Location", "/muualle")
                    self.end_headers()
                else:
                    self.send_response(201)
                    self.end_headers()
                    self.wfile.write(b'{"number": 3}')

            def log_message(self, *a):
                pass
        palvelin = http.server.HTTPServer(("127.0.0.1", 0), K)
        threading.Thread(target=palvelin.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(palvelin.server_close)
        self.addCleanup(palvelin.shutdown)
        with self.assertRaises(YksityinenVirhe) as k:
            tt.avaa_issue("http://127.0.0.1:%d" % palvelin.server_port, TUNNUS, self.ots, self.rk)
        self.assertIn("HTTP 307", str(k.exception))
        self.assertEqual(osumat, [("/api/v1/repos/tony/tyokalukirjasto/issues", "token " + TUNNUS)])


class KuittausTesti(unittest.TestCase):
    """Kuittaus luovutus.hyvaksy-polun kautta: vahvistus, vartija, loki ja issue julkaisuna."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = Path(self.tmp.name) / "tilaukset"
        self.lahtevat = Path(self.tmp.name) / "lahteneet"
        self.lahetetyt = []

    def lahetys(self, ots, rk):
        self.lahetetyt.append((ots, rk))
        return 12

    def turvallinen(self, teksti, sha):
        return {"tulos": vartija.TULOS_TURVALLINEN, "syyt": []}

    def test_kylla_avaa_issuen_ja_kirjaa_lokin(self):
        t = tt.luo_tilaus(self.h, lomake())
        self.assertEqual(self.lahetetyt, [])
        tulos = tt.hyvaksy_tilaus(self.h, t["tunnus"], "kyll\u00e4 " + t["sha8"], self.lahtevat, self.lahetys,
                                  tarkistus=self.turvallinen)
        self.assertEqual(tulos, "issue #12")
        ots, rk = self.lahetetyt[0]
        self.assertEqual(ots, "Tilaus: kuitti_summaaja")
        self.assertEqual(yksityinen.sha(ots + "\n\n" + rk.split("\ntilaus-sha: ")[0]), rk.split("tilaus-sha: ")[1].strip())
        self.assertTrue(rk.endswith("tilaus-sha: %s\n" % yksityinen.sha(t["teksti"])))
        loki = luovutus.lue_loki(self.h)
        self.assertEqual(loki[0]["tulos"], "issue #12")
        self.assertEqual(loki[0]["teksti"], t["teksti"])
        with self.assertRaises(YksityinenVirhe):        # sama tilaus ei lahde toista kertaa
            tt.hyvaksy_tilaus(self.h, t["tunnus"], "kyll\u00e4 " + t["sha8"], self.lahtevat, self.lahetys,
                              tarkistus=self.turvallinen)
        self.assertEqual(len(self.lahetetyt), 1)

    def test_vaara_vahvistus_ei_laheta(self):
        t = tt.luo_tilaus(self.h, lomake())
        for v in ("kyll\u00e4 00000000", "kylla " + t["sha8"], "ok", None):
            with self.assertRaises(YksityinenVirhe):
                tt.hyvaksy_tilaus(self.h, t["tunnus"], v, self.lahtevat, self.lahetys, tarkistus=self.turvallinen)
        self.assertEqual(self.lahetetyt, [])

    def test_vartijan_esta_estaa_lahetyksen(self):
        t = tt.luo_tilaus(self.h, lomake())

        def esta(teksti, sha):
            return {"tulos": vartija.TULOS_ESTA, "syyt": ["nimi listalta"]}
        with self.assertRaises(luovutus.VartijaEsto):
            tt.hyvaksy_tilaus(self.h, t["tunnus"], "kyll\u00e4 " + t["sha8"], self.lahtevat, self.lahetys,
                              tarkistus=esta, lisavahvistus="tarkistin kohdat " + t["sha8"])
        self.assertEqual(self.lahetetyt, [])
        self.assertFalse((self.lahtevat / luovutus.SAAPUNEET / (t["tunnus"] + ".md")).exists())

    def test_vartijan_kysy_vaatii_lisavahvistuksen(self):
        t = tt.luo_tilaus(self.h, lomake())
        with self.assertRaises(luovutus.VartijaEsto):
            tt.hyvaksy_tilaus(self.h, t["tunnus"], "kyll\u00e4 " + t["sha8"], self.lahtevat, self.lahetys)
        self.assertEqual(self.lahetetyt, [])
        self.assertEqual(tt.hyvaksy_tilaus(self.h, t["tunnus"], "kyll\u00e4 " + t["sha8"], self.lahtevat, self.lahetys,
                                           lisavahvistus="tarkistin kohdat " + t["sha8"]), "issue #12")

    def test_muokattu_ehdotus_ei_lahde(self):
        t = tt.luo_tilaus(self.h, lomake())
        uusi = t["teksti"].replace("summat", "summat https://esimerkki.invalid")
        sha = luovutus.muokkaa_ehdotus(self.h, t["tunnus"], uusi)
        with self.assertRaises(tt.TilausVirhe):
            tt.hyvaksy_tilaus(self.h, t["tunnus"], "kyll\u00e4 " + sha[:8], self.lahtevat, self.lahetys,
                              tarkistus=self.turvallinen)
        self.assertEqual(self.lahetetyt, [])

    def test_kelvoton_lomake_ei_luo_ehdotusta(self):
        with self.assertRaises(tt.TilausVirhe):
            tt.luo_tilaus(self.h, lomake(nimi=None))
        self.assertEqual(luovutus.listaa_ehdotukset(self.h), [])

    def test_lahetyksen_virhe_jattaa_tilauksen_odottamaan(self):
        t = tt.luo_tilaus(self.h, lomake())

        def kaatuu(ots, rk):
            raise YksityinenVirhe("tilauspalvelu ei vastannut (ConnectionRefusedError)")
        with self.assertRaises(YksityinenVirhe):
            tt.hyvaksy_tilaus(self.h, t["tunnus"], "kyll\u00e4 " + t["sha8"], self.lahtevat, kaatuu,
                              tarkistus=self.turvallinen)
        self.assertEqual(luovutus.listaa_ehdotukset(self.h), [t["tunnus"]])
        self.assertEqual(tt.hyvaksy_tilaus(self.h, t["tunnus"], "kyll\u00e4 " + t["sha8"], self.lahtevat, self.lahetys,
                                           tarkistus=self.turvallinen), "issue #12")


class PalveluTesti(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.tunnus, self.osoite = d / "tunnus", d / "osoite"
        self.tunnus.write_text(TUNNUS + "\n")
        os.chmod(self.tunnus, 0o600)
        self.osoite.write_text(OSOITE + "\n")
        t = tilaus_teksti()
        self.ots, self.rk = tt.issuen_runko(t, yksityinen.sha(t))

    def aja(self, pyynto, gitea):
        ulos = io.BytesIO()
        koodi = tt.palvele(io.BytesIO(pyynto), ulos, str(self.tunnus), str(self.osoite), avaa=gitea)
        return koodi, json.loads(ulos.getvalue())

    def test_avaa_issuen(self):
        g = MockGitea()
        koodi, v = self.aja(json.dumps({"otsikko": self.ots, "runko": self.rk}).encode(), g)
        self.assertEqual((koodi, v), (0, {"numero": 7}))
        self.assertTrue(g.pyynnot[0].full_url.endswith("/repos/tony/tyokalukirjasto/issues"))

    def test_hylkaa_kelvottoman_ilman_kutsua(self):
        for pyynto in (b"ei jsonia", json.dumps({"otsikko": self.ots, "runko": self.rk, "repo": "muu/repo"}).encode(),
                       json.dumps({"otsikko": self.ots, "runko": self.rk.replace("summat", "x")}).encode()):
            g = MockGitea()
            koodi, v = self.aja(pyynto, g)
            self.assertNotEqual(koodi, 0)
            self.assertIn("virhe", v)
            self.assertEqual(g.pyynnot, [])

    def test_gitean_virhe_vain_vaihe_tyyppi_ja_tila(self):
        koodi, v = self.aja(json.dumps({"otsikko": self.ots, "runko": self.rk}).encode(), MockGitea(tila=404))
        self.assertEqual((koodi, v), (1, {"virhe": "gitea (GiteaVirhe HTTP 404)"}))

    def test_liian_avoin_tunnustiedosto_hylataan(self):
        os.chmod(self.tunnus, 0o640)
        g = MockGitea()
        koodi, v = self.aja(json.dumps({"otsikko": self.ots, "runko": self.rk}).encode(), g)
        self.assertEqual(koodi, 1)
        self.assertEqual(v["virhe"], "tunnus (YksityinenVirhe)")
        self.assertNotIn(TUNNUS, json.dumps(v))
        self.assertEqual(g.pyynnot, [])

    def test_socket_lahetys(self):
        polku = str(Path(self.tmp.name) / "s.sock")
        kuuntelija = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        kuuntelija.bind(polku)
        kuuntelija.listen(1)
        self.addCleanup(kuuntelija.close)
        g = MockGitea()

        def palvelin():
            yhteys, _ = kuuntelija.accept()
            with yhteys:
                f = yhteys.makefile("rwb")
                tt.palvele(f, f, str(self.tunnus), str(self.osoite), avaa=g)
                f.close()
        th = threading.Thread(target=palvelin, daemon=True)
        th.start()
        self.assertEqual(tt.socket_lahetys(polku, aikaraja=10)(self.ots, self.rk), 7)
        th.join(10)
        self.assertEqual(len(g.pyynnot), 1)


class KomentoriviTesti(unittest.TestCase):
    def test_tarkista(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "lomake.md"
            p.write_text(lomake(), encoding="utf-8")
            self.assertEqual(tt.main(["tarkista", str(p)]), 0)
            p.write_text(lomake(tarkoitus="Koodi 123456"), encoding="utf-8")
            self.assertEqual(tt.main(["tarkista", str(p)]), 2)


if __name__ == "__main__":
    unittest.main()
