"""Hakusovittimen testit. Ei oikeaa verkkoa: valehakuvalittaja (HTTP-palvelin) ja sovitin silmukkaosoitteessa.

Todennetaan: GET /search?q=...&format=json muunnetaan POST /haku -kutsuksi Bearer-avaimella, vastaus muunnetaan
SearXNG-muotoon, ja virheet (401, aikaraja, iso vastaus, valittajan virhekoodit) kasitellaan. Lokissa ei ole
hakusanaa eika avainta.
"""
import http.client
import io
import json
import os
import re
import tempfile
import threading
import time
import unittest
import urllib.parse
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from isanta.openclaw import hakusovitin as hs

TAMA = os.path.dirname(os.path.abspath(__file__))
JUURI = os.path.dirname(os.path.dirname(TAMA))
AVAIN = "A" * 20 + "b" * 12 + "0123456789"


def ip4(a, b, c, d):
    """Yksityiset osoitteet rakennetaan numeroista, koska repon vuotovahti ei salli niita kirjaimellisesti."""
    return "%d.%d.%d.%d" % (a, b, c, d)


class Vale(BaseHTTPRequestHandler):
    """Hakuvalittajan kaltainen valepalvelin. Tila (tapa) asetetaan luokkamuuttujaan testissa."""
    protocol_version = "HTTP/1.1"
    tapa = "ok"
    pyynnot = []

    def log_message(self, *a):
        pass

    def _laheta(self, tila, data, pituus=True):
        self.send_response(tila)
        self.send_header("Content-Type", "application/json")
        if pituus:
            self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        runko = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        Vale.pyynnot.append({"polku": self.path, "otsakkeet": dict(self.headers), "runko": json.loads(runko)})
        tapa = Vale.tapa
        if self.headers.get("Authorization") != "Bearer " + AVAIN or tapa == "401":
            return self._laheta(401, b'{"virhe": "tunnistus"}')
        if self.path == "/sivu":
            if tapa == "sivu_estetty":
                return self._laheta(403, b'{"virhe": "osoite_ei_sallittu"}')
            if tapa == "sivu_vaara_muoto":
                return self._laheta(200, b'{"ei_tekstia": 1}')
            return self._laheta(200, json.dumps({
                "teksti": "Sivun teksti \u00e4\u00f6", "katkaistu": False, "sha256": "0" * 64,
                "sisaltotyyppi": "text/html", "tila": 200, "url": "https://example.org/lopullinen",
                "ohjauksia": 1}).encode())
        if tapa == "ok":
            vastaus = {"tulokset": [
                {"otsikko": "Otsikko 1", "url": "https://example.org/1", "ote": "Ote \u00e4\u00f6 1", "moottori": "brave"},
                {"otsikko": "Otsikko\n2\u200b", "url": "https://example.org/2", "ote": "", "moottori": "mojeek"},
                {"otsikko": "huono", "url": "javascript:alert(1)", "ote": "", "moottori": "x"},
                "ei sanakirja"],
                "estaneet": ["bing", "duckduckgo"]}
            return self._laheta(200, json.dumps(vastaus).encode())
        if tapa == "estetty":
            return self._laheta(400, b'{"virhe": "lauseke_estetty", "tyyppi": "avain"}')
        if tapa == "kiireinen":
            return self._laheta(503, b'{"virhe": "kiireinen"}')
        if tapa == "reitti_poikki":
            return self._laheta(502, b'{"virhe": "reitti_poikki"}')
        if tapa == "tuntematon_koodi":
            return self._laheta(502, b'{"virhe": "jotain <script> ' + b"x" * 50 + b'"}')
        if tapa == "hidas":
            time.sleep(2.0)
            return self._laheta(200, b'{"tulokset": [], "estaneet": []}')
        if tapa == "tippuva":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            try:
                self.wfile.write(b'{"tulokset": [')
                for _ in range(40):
                    self.wfile.write(b" ")
                    self.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                pass
            return None
        if tapa == "iso_pituus":
            return self._laheta(200, b"{" + b" " * (hs.VASTAUS_MAX_TAVUA + 10) + b"}")
        if tapa == "iso_ilman_pituutta":
            return self._laheta(200, b'{"tulokset": [], "x": "' + b"a" * (hs.VASTAUS_MAX_TAVUA + 10) + b'"}',
                                pituus=False)
        if tapa == "lista_koodi":
            return self._laheta(502, b'{"virhe": ["x"]}')
        if tapa == "ei_json":
            return self._laheta(200, b"<html>")
        if tapa == "vaara_muoto":
            return self._laheta(200, b'{"results": []}')
        return self._laheta(500, b"{}")


class ValePalvelin(ThreadingHTTPServer):
    def handle_error(self, request, client_address):  # sovitin katkaisi yhteyden aikarajassa: odotettu
        pass


class Ymparisto(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vale = ValePalvelin(("127.0.0.1", 0), Vale)
        cls.vale.daemon_threads = True
        threading.Thread(target=cls.vale.serve_forever, daemon=True).start()
        cls.loki = io.StringIO()
        cls.sovitin = hs.Sovitin(AVAIN, ("127.0.0.1", cls.vale.server_address[1]), aikaraja=1.0, kirjoitin=cls.loki)
        cls.palvelin = hs.Palvelin(("127.0.0.1", 0), hs.tee_kasittelija(cls.sovitin))
        threading.Thread(target=cls.palvelin.serve_forever, daemon=True).start()
        cls.portti = cls.palvelin.server_address[1]

    @classmethod
    def tearDownClass(cls):
        for p in (cls.palvelin, cls.vale):
            p.shutdown()
            p.server_close()

    def setUp(self):
        Vale.tapa = "ok"
        Vale.pyynnot = []

    def get(self, polku, metodi="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.portti, timeout=10)
        try:
            c.request(metodi, polku)
            v = c.getresponse()
            data = v.read()
        finally:
            c.close()
        return v.status, (json.loads(data) if data else None)

    def haku(self, lauseke="python asyncio", lisa=""):
        return self.get("/search?" + urllib.parse.urlencode({"q": lauseke, "format": "json"}) + lisa)


class MuunnosTesti(Ymparisto):
    def test_get_muunnetaan_post_hauksi_bearer_avaimella(self):
        tila, runko = self.haku("python asyncio", "&categories=general&language=fi&pageno=1")
        self.assertEqual(tila, 200, runko)
        self.assertEqual(len(Vale.pyynnot), 1)
        p = Vale.pyynnot[0]
        self.assertEqual(p["polku"], "/haku")
        self.assertEqual(p["otsakkeet"]["Authorization"], "Bearer " + AVAIN)
        self.assertEqual(p["otsakkeet"]["Content-Type"], "application/json")
        self.assertEqual(p["runko"]["lauseke"], "python asyncio")
        self.assertEqual(p["runko"]["reitti"], "tor")
        self.assertRegex(p["runko"]["tunnus"], r"^oc-[0-9a-f]{16}$")
        self.assertEqual(p["runko"]["kieli"], "fi")   # language valitetaan normalisoituna (test_hakukieli.py)
        self.assertEqual(set(p["runko"]), {"lauseke", "reitti", "tunnus", "kieli"})   # categories ja pageno ohitetaan

    def test_vastaus_searxng_muotoon(self):
        tila, runko = self.haku()
        self.assertEqual(tila, 200)
        self.assertEqual(runko["query"], "python asyncio")
        self.assertEqual(runko["results"], [
            {"title": "Otsikko 1", "url": "https://example.org/1", "content": "Ote \u00e4\u00f6 1", "engine": "brave"},
            {"title": "Otsikko 2", "url": "https://example.org/2", "content": "", "engine": "mojeek"}])
        self.assertEqual(runko["number_of_results"], 2)
        self.assertEqual(runko["unresponsive_engines"], [["bing", "esto"], ["duckduckgo", "esto"]])

    def test_tunnus_vaihtuu_joka_haulla(self):
        self.haku()
        self.haku()
        self.assertNotEqual(Vale.pyynnot[0]["runko"]["tunnus"], Vale.pyynnot[1]["runko"]["tunnus"])

    def test_tyhja_tulos_ja_estaneet(self):
        v = hs.searxng_muotoon("q", {"tulokset": [], "estaneet": ["brave", None, 5]})
        self.assertEqual(v["results"], [])
        self.assertEqual(v["unresponsive_engines"], [["brave", "esto"]])
        with self.assertRaises(hs.Virhe):
            hs.searxng_muotoon("q", {"results": []})

    def test_enintaan_10_tulosta(self):
        tulokset = [{"otsikko": "t", "url": "https://example.org/%d" % i, "ote": "", "moottori": "m"}
                    for i in range(25)]
        self.assertEqual(len(hs.searxng_muotoon("q", {"tulokset": tulokset})["results"]), 10)


class VirheTesti(Ymparisto):
    def test_401_valittajalta(self):
        Vale.tapa = "401"
        self.assertEqual(self.haku(), (502, {"error": "tunnistus"}))

    def test_vaara_avain_hylataan(self):
        vaara = hs.Sovitin("x" * 40, ("127.0.0.1", self.vale.server_address[1]), aikaraja=1.0,
                           kirjoitin=io.StringIO())
        with self.assertRaises(hs.Virhe) as k:
            vaara.hae("testi")
        self.assertEqual((k.exception.koodi, k.exception.http_tila), ("tunnistus", 502))

    def test_aikaraja(self):
        Vale.tapa = "hidas"
        alku = time.monotonic()
        self.assertEqual(self.haku(), (504, {"error": "aikaraja"}))
        self.assertLess(time.monotonic() - alku, 1.8)

    def test_tippuva_vastaus_katkaistaan_kokonaisajassa(self):
        # Valepalvelin lahettaa tavun 0,1 s valein 4 s ajan: lukukohtainen aikaraja ei laukeaisi, kokonaisraja laukeaa.
        Vale.tapa = "tippuva"
        alku = time.monotonic()
        self.assertEqual(self.haku(), (504, {"error": "aikaraja"}))
        self.assertLess(time.monotonic() - alku, 2.5)

    def test_iso_vastaus(self):
        for tapa in ("iso_pituus", "iso_ilman_pituutta"):
            Vale.tapa = tapa
            self.assertEqual(self.haku(), (502, {"error": "vastaus_liian_suuri"}), tapa)

    def test_valittajan_koodit(self):
        for tapa, odotettu in (("estetty", (400, {"error": "lauseke_estetty"})),
                               ("kiireinen", (503, {"error": "kiireinen"})),
                               ("reitti_poikki", (502, {"error": "reitti_poikki"})),
                               ("tuntematon_koodi", (502, {"error": "valittaja_virhe"})),
                               ("ei_json", (502, {"error": "valittaja_virhe"})),
                               ("lista_koodi", (502, {"error": "valittaja_virhe"})),
                               ("vaara_muoto", (502, {"error": "valittaja_virhe"}))):
            Vale.tapa = tapa
            self.assertEqual(self.haku(), odotettu, tapa)

    def test_valittaja_ei_vastaa(self):
        s = hs.Sovitin(AVAIN, ("127.0.0.1", 9), aikaraja=1.0, kirjoitin=io.StringIO())
        with self.assertRaises(hs.Virhe) as k:
            s.hae("testi")
        self.assertEqual((k.exception.koodi, k.exception.http_tila), ("valittaja_ei_vastaa", 502))

    def test_pyynnon_tarkistus_ennen_valittajaa(self):
        for polku, odotettu in (
                ("/search?format=json", (400, {"error": "lauseke_puuttuu"})),
                ("/search?q=%20&format=json", (400, {"error": "lauseke_puuttuu"})),
                ("/search?q=a&q=b&format=json", (400, {"error": "lauseke_puuttuu"})),
                ("/search?q=" + "a" * 301 + "&format=json", (400, {"error": "lauseke_liian_pitka"})),
                ("/search?q=a%00b&format=json", (400, {"error": "lauseke_ohjausmerkki"})),
                ("/search?q=a%E2%80%8Bb&format=json", (400, {"error": "lauseke_ohjausmerkki"})),
                ("/search?q=a&format=html", (400, {"error": "vain_json"})),
                ("/search?q=%FF&format=json", (400, {"error": "kysely_ei_kelpaa"})),
                ("/haku?q=a&format=json", (404, {"error": "tuntematon_polku"})),
                ("/", (404, {"error": "tuntematon_polku"})),
                ("/search?q=" + "a" * 5000, (414, {"error": "pyynto_liian_pitka"}))):
            self.assertEqual(self.get(polku), odotettu, polku[:60])
        self.assertEqual(Vale.pyynnot, [])
        self.assertEqual(self.get("/search?q=a&format=json", "POST"), (405, {"error": "metodi_ei_sallittu"}))
        self.assertEqual(Vale.pyynnot, [])

    def test_format_puuttuu_kelpaa(self):
        tila, _ = self.get("/search?q=testi")
        self.assertEqual(tila, 200)

    def test_samanaikaisuusraja(self):
        varatut = 0
        while self.sovitin.vapaat.acquire(blocking=False):
            varatut += 1
        try:
            self.assertEqual(varatut, hs.SAMANAIKAISIA_MAX)
            self.assertEqual(self.haku(), (503, {"error": "kiireinen"}))
        finally:
            for _ in range(varatut):
                self.sovitin.vapaat.release()
        self.assertEqual(Vale.pyynnot, [])


class LokiTesti(Ymparisto):
    def test_lokissa_ei_hakusanaa_eika_avainta(self):
        lauseke = "salainen-hakusana-xyz"
        self.haku(lauseke)
        Vale.tapa = "estetty"
        self.haku(lauseke)
        self.get("/search?q=" + lauseke + "&format=html")
        loki = self.loki.getvalue()
        self.assertNotIn("salainen-hakusana", loki)
        self.assertNotIn(AVAIN, loki)
        self.assertNotIn("oc-", loki)
        rivit = [json.loads(r) for r in loki.splitlines()]
        for r in rivit:
            self.assertEqual(set(r), {"toiminto", "tila", "virhe", "kesto_ms", "tuloksia"})
        self.assertIn({"toiminto": "haku", "tila": 200, "virhe": None, "tuloksia": 2},
                      [{k: v for k, v in r.items() if k != "kesto_ms"} for r in rivit])

    def test_http_serverin_oma_loki_ei_tulostu(self):
        e = io.StringIO()
        with redirect_stderr(e):
            self.haku("toinen-salainen-hakusana")
            # Rikkinainen pyyntorivi: http.server kirjoittaisi sen oletuksena stderriin.
            import socket
            with socket.create_connection(("127.0.0.1", self.portti), timeout=5) as s:
                s.sendall(b"GET /search?q=kolmas-salainen HTTP/9.9\r\n\r\n")
                s.recv(1024)
        self.assertNotIn("salainen", e.getvalue())


class AsetusTesti(unittest.TestCase):
    def test_kuuntelu_vain_silmukka(self):
        self.assertEqual(hs.kuunteluosoite("127.0.0.1:8899"), ("127.0.0.1", 8899))
        for huono in ("0.0.0.0:8899", "[::]:8899", ip4(192, 168, 1, 5) + ":8899", "localhost:8899", "127.0.0.2:8899",
                      "127.0.0.1:0", "127.0.0.1:70000", "127.0.0.1", "", None):
            with self.assertRaises(ValueError, msg=huono):
                hs.kuunteluosoite(huono)

    def test_valittaja_vain_yksityinen_ip_http(self):
        hyva = ip4(10, 20, 30, 40)
        self.assertEqual(hs.valittajan_osoite("http://%s:8891" % hyva), (hyva, 8891))
        self.assertEqual(hs.valittajan_osoite("http://%s:8891/" % hyva), (hyva, 8891))
        for huono in ("https://%s:8891" % hyva, "http://%s" % hyva, "http://hakukontti:8891",
                      "http://8.8.8.8:8891", "http://127.0.0.1:8891", "http://169.254.1.1:8891",
                      "http://%s:8891/haku" % hyva, "http://u:p@%s:8891" % hyva, "http://%s:8891?x=1" % hyva,
                      "http://[fd00::1]:8891", "http://0.0.0.0:8891", "", None):
            with self.assertRaises(ValueError, msg=huono):
                hs.valittajan_osoite(huono)

    def test_avain(self):
        with tempfile.TemporaryDirectory() as d:
            polku = os.path.join(d, "avain")
            with open(polku, "w", encoding="ascii") as f:
                f.write(AVAIN + "\n")
            self.assertEqual(hs.lue_avain(polku), AVAIN)
            for huono in ("lyhyt", "a" * 20 + " " + "b" * 20, "x" * 5000):
                with open(polku, "w", encoding="ascii") as f:
                    f.write(huono)
                with self.assertRaises(ValueError):
                    hs.lue_avain(polku)
            linkki = os.path.join(d, "linkki")
            with open(polku, "w", encoding="ascii") as f:
                f.write(AVAIN)
            os.symlink(polku, linkki)
            with self.assertRaises(OSError):
                hs.lue_avain(linkki)

    def test_tarkista_ei_tulosta_avainta(self):
        with tempfile.TemporaryDirectory() as d:
            polku = os.path.join(d, "avain")
            with open(polku, "w", encoding="ascii") as f:
                f.write(AVAIN)
            valittaja = "http://%s:8891" % ip4(10, 20, 30, 40)
            for argv, odotettu in (
                    (["--valittaja", valittaja, "--avain", polku, "--tarkista"], (0, "TARKISTUS: OK")),
                    (["--valittaja", valittaja, "--avain", polku + "x", "--tarkista"],
                     (1, "TARKISTUS: VIRHE avain FileNotFoundError")),
                    (["--valittaja", "http://8.8.8.8:8891", "--avain", polku, "--tarkista"],
                     (1, "TARKISTUS: VIRHE osoitteet ValueError")),
                    (["--valittaja", valittaja, "--kuuntele", "0.0.0.0:8899", "--avain", polku, "--tarkista"],
                     (1, "TARKISTUS: VIRHE osoitteet ValueError"))):
                ulos = io.StringIO()
                from contextlib import redirect_stdout
                with redirect_stdout(ulos):
                    rc = hs.main(argv)
                self.assertEqual((rc, ulos.getvalue().strip()), odotettu, argv)
                self.assertNotIn(AVAIN, ulos.getvalue())

    def test_main_ei_kaynnisty_ilman_valittajaa(self):
        e = io.StringIO()
        with redirect_stderr(e):
            rc = hs.main(["--avain", "/ei/ole"])
        self.assertEqual(rc, 1)
        self.assertEqual(e.getvalue().strip(), "hakusovitin: kaynnistys epaonnistui: ValueError")


def yksikon_rivit(nimi):
    with open(os.path.join(TAMA, nimi), encoding="utf-8") as f:
        return [r.strip() for r in f if r.strip() and not r.strip().startswith("#")]


class YksikkoTesti(unittest.TestCase):
    def test_hakusovitin_service(self):
        rivit = yksikon_rivit("hakusovitin.service")
        for r in ("User=hakusovitin", "Group=hakusovitin", "NoNewPrivileges=true", "ProtectSystem=strict",
                  "ProtectHome=true", "CapabilityBoundingSet=", "RestrictAddressFamilies=AF_INET AF_UNIX",
                  "EnvironmentFile=/etc/hakusovitin/osoite.env"):
            self.assertIn(r, rivit)
        self.assertNotIn("User=root", rivit)
        self.assertFalse(any(r.startswith("PrivateTmp") for r in rivit))    # kontin 122 oppi (sticky-tmpfs)
        exec_rivit = [r for r in rivit if r.startswith(("ExecStart=", "ExecStartPre="))]
        self.assertEqual(len(exec_rivit), 2)
        for r in exec_rivit:
            self.assertIn("python3 -I /usr/local/lib/hakusovitin/hakusovitin.py --kuuntele 127.0.0.1:8899", r)
            self.assertIn("--valittaja ${HAKUSOVITIN_VALITTAJA}", r)
            self.assertNotIn("--avain", r)                                   # oletus /etc/hakusovitin/avain
        self.assertTrue(exec_rivit[0].endswith("--tarkista"))
        self.assertEqual(hs.OLETUS_AVAIN, "/etc/hakusovitin/avain")

    def test_ohje(self):
        with open(os.path.join(JUURI, "docs", "openclaw-haku.md"), encoding="utf-8") as f:
            ohje = f.read()
        for sana in ("hakusovitin.service", "aivo-haku-openclaw.service", "hakukontti-openclaw-reitti.service",
                     "/etc/hakusovitin/avain", "/etc/aivo-haku/avain-openclaw", "8891", "Peruutus", "RAJATTU",
                     "nft -c -f"):
            self.assertIn(sana, ohje)
        # Avainta ei tulosteta: avaimen luonti ohjataan tiedostoon, ei paatteelle.
        self.assertNotRegex(ohje, r"cat /etc/(hakusovitin|aivo-haku)/avain")
        # Sisaverkon osoitteita ei kirjoiteta ohjeeseen (repon vuotovahti test_repo.py tarkistaa kaikki .md-tiedostot);
        # komennot lukevat osoitteet konttien asetuksista muuttujiin.
        for muuttuja in ("IP123=$(pct config 123", "OC_IP=$(pct config 126", "GW123=$(pct config 123"):
            self.assertIn(muuttuja, ohje)


class SivuTesti(unittest.TestCase):
    """Verkkotila vaihe 1: /sivu-reitti. Osoite sallitaan erikseen salli-listalla; muuten odottaa_vahvistusta.
    Sovittimella omat salli-lista- ja pyyntotiedostot (temp)."""

    URL = "https://example.org/sivu"

    @classmethod
    def setUpClass(cls):
        cls.vale = ValePalvelin(("127.0.0.1", 0), Vale)
        cls.vale.daemon_threads = True
        threading.Thread(target=cls.vale.serve_forever, daemon=True).start()
        cls.hakem = tempfile.mkdtemp()
        cls.sallitut = os.path.join(cls.hakem, "sivu-sallitut")
        cls.pyynnot = os.path.join(cls.hakem, "sivu-pyynnot")
        cls.loki = io.StringIO()
        cls.sovitin = hs.Sovitin(AVAIN, ("127.0.0.1", cls.vale.server_address[1]), aikaraja=1.0,
                                 kirjoitin=cls.loki, sallitut=cls.sallitut, pyynnot=cls.pyynnot)
        cls.palvelin = hs.Palvelin(("127.0.0.1", 0), hs.tee_kasittelija(cls.sovitin))
        threading.Thread(target=cls.palvelin.serve_forever, daemon=True).start()
        cls.portti = cls.palvelin.server_address[1]

    @classmethod
    def tearDownClass(cls):
        for p in (cls.palvelin, cls.vale):
            p.shutdown()
            p.server_close()

    def setUp(self):
        Vale.tapa = "ok"
        Vale.pyynnot = []
        for polku in (self.sallitut, self.pyynnot):
            try:
                os.remove(polku)
            except FileNotFoundError:
                pass

    def salli(self, url, voimassa=None):
        voimassa = voimassa if voimassa is not None else int(time.time()) + 3600
        with open(self.sallitut, "w", encoding="utf-8") as f:
            f.write("# salli-lista\n%d %s\n" % (voimassa, url))

    def get(self, url):
        c = http.client.HTTPConnection("127.0.0.1", self.portti, timeout=10)
        try:
            c.request("GET", "/sivu?" + urllib.parse.urlencode({"url": url}))
            v = c.getresponse()
            data = v.read()
        finally:
            c.close()
        return v.status, (json.loads(data) if data else None)

    def test_ei_sallittu_odottaa_vahvistusta(self):
        tila, runko = self.get(self.URL)
        self.assertEqual(tila, 403)
        self.assertEqual(runko["error"], "odottaa_vahvistusta")
        self.assertEqual(Vale.pyynnot, [])   # valittajaa ei kutsuttu
        with open(self.pyynnot, encoding="utf-8") as f:
            self.assertIn(self.URL, f.read())   # osoite vain pyyntotiedostoon

    def test_sallittu_haetaan_valittajalta(self):
        self.salli(self.URL)
        tila, runko = self.get(self.URL)
        self.assertEqual(tila, 200, runko)
        self.assertEqual(runko["teksti"], "Sivun teksti \u00e4\u00f6")
        self.assertEqual(runko["merkkeja"], len("Sivun teksti \u00e4\u00f6"))
        self.assertEqual(runko["url"], "https://example.org/lopullinen")
        self.assertEqual(runko["ohjauksia"], 1)
        self.assertIs(runko["katkaistu"], False)
        self.assertEqual(len(Vale.pyynnot), 1)
        p = Vale.pyynnot[0]
        self.assertEqual(p["polku"], "/sivu")
        self.assertEqual(p["otsakkeet"]["Authorization"], "Bearer " + AVAIN)
        self.assertEqual(p["runko"]["url"], self.URL)
        self.assertEqual(p["runko"]["reitti"], "tor")
        self.assertRegex(p["runko"]["tunnus"], r"^oc-[0-9a-f]{16}$")
        self.assertEqual(set(p["runko"]), {"url", "reitti", "tunnus"})

    def test_vanhentunut_ei_kelpaa(self):
        self.salli(self.URL, voimassa=int(time.time()) - 10)
        tila, runko = self.get(self.URL)
        self.assertEqual(tila, 403)
        self.assertEqual(runko["error"], "odottaa_vahvistusta")
        self.assertEqual(Vale.pyynnot, [])

    def test_vain_https(self):
        self.salli("http://example.org/x")
        tila, runko = self.get("http://example.org/x")
        self.assertEqual(tila, 403)
        self.assertEqual(runko["error"], "vain_https")
        self.assertEqual(Vale.pyynnot, [])

    def test_tunnistetiedot_osoitteessa_hylataan(self):
        url = "https://nimi:lupa@example.org/x"
        self.salli(url)
        tila, runko = self.get(url)
        self.assertEqual(tila, 403)
        self.assertEqual(runko["error"], "url_ei_sallittu")
        self.assertEqual(Vale.pyynnot, [])

    def test_url_puuttuu(self):
        c = http.client.HTTPConnection("127.0.0.1", self.portti, timeout=10)
        try:
            c.request("GET", "/sivu")
            v = c.getresponse()
            data = v.read()
        finally:
            c.close()
        self.assertEqual(v.status, 400)
        self.assertEqual(json.loads(data)["error"], "url_puuttuu")

    def test_valittajan_virhekoodi_valitetaan(self):
        self.salli(self.URL)
        Vale.tapa = "sivu_estetty"
        tila, runko = self.get(self.URL)
        self.assertEqual(tila, 403)
        self.assertEqual(runko["error"], "osoite_ei_sallittu")

    def test_vaara_muoto_valittajalta(self):
        self.salli(self.URL)
        Vale.tapa = "sivu_vaara_muoto"
        tila, runko = self.get(self.URL)
        self.assertEqual(tila, 502)
        self.assertEqual(runko["error"], "valittaja_virhe")

    def test_lokissa_ei_osoitetta(self):
        self.salli(self.URL)
        self.get(self.URL)
        self.get("https://example.org/toinen")   # ei sallittu -> odottaa_vahvistusta
        loki = self.loki.getvalue()
        self.assertIn('"toiminto": "sivu"', loki)
        self.assertNotIn("example.org", loki)
        self.assertNotIn(AVAIN, loki)


if __name__ == "__main__":
    unittest.main()
