"""Hakukieli paasta paahan: OpenClaw'n GET /search -> hakusovitin -> hakuvalittaja -> SearXNG (valepalvelin).

Taustaa (docs claude-jono/suunnitelmat/openclaw-haku-kieli.md): OpenClaw'n SearXNG-lisaosa lahettaa parametrin
language, jos malli tai asetus webSearch.language antaa sen. Ennen korjausta sovitin pudotti sen, joten SearXNG kaytti
aina oletusta default_lang "en" (Bing saa silloin vain setlang=en ilman maata). Testi nayttaa, mitka parametrit
paatyvat SearXNG:lle. Ei oikeaa verkkoa, ei Toria: vale-SOCKS, vale-Tor ja vale-SearXNG hakuvalittajan testeista.
"""
import http.client
import io
import json
import threading
import unittest
import urllib.parse

from isanta.hakukontti import hakuvalittaja as hv
from isanta.hakukontti.test_hakuvalittaja import AVAIN, TUNNUS, Pohja, Web
from isanta.openclaw import hakusovitin as hs


class PaastaPaahan(Pohja):
    """Pohja kaynnistaa oikean hakuvalittajan valepalvelimia vasten; taman paalle kaynnistetaan oikea sovitin."""

    def setUp(self):
        super().setUp()
        self.sovitin_loki = io.StringIO()
        portti = self.palvelin.server_address[1]
        self.sovitin = hs.Sovitin(AVAIN, ("127.0.0.1", portti), aikaraja=20.0, kirjoitin=self.sovitin_loki)
        self.sovitin_palvelin = hs.Palvelin(("127.0.0.1", 0), hs.tee_kasittelija(self.sovitin))
        threading.Thread(target=self.sovitin_palvelin.serve_forever, kwargs={"poll_interval": 0.05},
                         daemon=True).start()

    def tearDown(self):
        self.sovitin_palvelin.shutdown()
        self.sovitin_palvelin.server_close()
        super().tearDown()

    def openclaw_haku(self, **param):
        """Kuten OpenClaw 2026.12.5:n searxng-client.ts: q, format=json ja valinnaiset categories ja language."""
        kysely = urllib.parse.urlencode(dict({"q": "zorblaxin kvanttikissa", "format": "json"}, **param))
        c = http.client.HTTPConnection("127.0.0.1", self.sovitin_palvelin.server_address[1], timeout=20)
        try:
            c.request("GET", "/search?" + kysely, headers={"Accept": "application/json"})
            v = c.getresponse()
            return v.status, json.loads(v.read() or b"{}")
        finally:
            c.close()

    def searxng_parametrit(self):
        haut = [p for p in Web.pyynnot if p["polku"].startswith("/search?")]
        self.assertEqual(len(haut), 1, "SearXNG:lle piti menna tasan yksi haku")
        return urllib.parse.parse_qs(urllib.parse.urlsplit(haut[0]["polku"]).query)

    def test_kieli_valittyy_searxngille(self):
        tila, runko = self.openclaw_haku(language="fi-FI", categories="general")
        self.assertEqual(tila, 200, runko)
        p = self.searxng_parametrit()
        print("\nSearXNG:lle paatyneet parametrit (language=fi-FI):", sorted(p))
        self.assertEqual(p.get("language"), ["fi-FI"], "SearXNG sai vain %s" % sorted(p))
        self.assertEqual(p["format"], ["json"])
        self.assertNotIn("categories", p)   # kategoriat ohitetaan edelleen

    def test_kielen_kirjainkoko_normalisoidaan(self):
        self.assertEqual(self.openclaw_haku(language="EN-gb")[0], 200)
        self.assertEqual(self.searxng_parametrit().get("language"), ["en-GB"])

    def test_ilman_kielta_ei_language_parametria(self):
        self.assertEqual(self.openclaw_haku()[0], 200)
        p = self.searxng_parametrit()
        print("\nSearXNG:lle paatyneet parametrit (ei kielta):", sorted(p))
        self.assertEqual(sorted(p), ["format", "q"])   # SearXNG kayttaa asetuksen default_lang-arvoa

    def test_kelvoton_kieli_ohitetaan_haku_onnistuu(self):
        for kieli in ("Finnish", "fi_FI", "fi-FI-x", "a" * 40, "auto", "fi&engines=bing"):
            Web.pyynnot = []
            self.assertEqual(self.openclaw_haku(language=kieli)[0], 200, kieli)
            self.assertNotIn("language", self.searxng_parametrit(), kieli)
            self.assertNotIn("engines", self.searxng_parametrit(), kieli)

    def test_lokeissa_ei_hakusanaa_eika_kielta(self):
        self.assertEqual(self.openclaw_haku(language="fi-FI")[0], 200)
        for loki in (self.loki.getvalue(), self.sovitin_loki.getvalue()):
            self.assertNotIn("zorblaxin", loki)
            self.assertNotIn("fi-FI", loki)


class ValittajanKieli(Pohja):
    def test_valittaja_hylkaa_kelvottoman_kielen(self):
        for kieli in ("Finnish", "fi_FI", "", 5, ["fi"], "fi-FI;q=1", "auto", "fi\n", "en-GB\n"):
            tila, runko = self.kutsu("/haku", {"lauseke": "testi", "tunnus": TUNNUS, "kieli": kieli})
            self.assertEqual((tila, runko.get("virhe")), (400, "kieli_ei_kelpaa"), repr(kieli))
        self.assertEqual(Web.pyynnot, [])

    def test_valittaja_valittaa_kielen(self):
        tila, _ = self.kutsu("/haku", {"lauseke": "testi", "tunnus": TUNNUS, "kieli": "sv-FI"})
        self.assertEqual(tila, 200)
        haku = [p for p in Web.pyynnot if p["polku"].startswith("/search?")][0]
        self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(haku["polku"]).query)["language"], ["sv-FI"])


class Yksikot(unittest.TestCase):
    def test_sovittimen_kielen_normalisointi(self):
        self.assertEqual(hs.normalisoi_kieli("fi"), "fi")
        self.assertEqual(hs.normalisoi_kieli(" FI-fi "), "fi-FI")
        self.assertEqual(hs.normalisoi_kieli("all"), "all")
        for huono in (None, "", "Finnish", "fi_FI", "fi-FIN", "auto", "x", "fi-\u00df", "\u212a\u212a"):
            self.assertIsNone(hs.normalisoi_kieli(huono), repr(huono))

    def test_valittajan_tarkistus(self):
        self.assertIsNone(hv.tarkista_kieli(None))
        self.assertEqual(hv.tarkista_kieli("en-GB"), "en-GB")
        with self.assertRaises(hv.Virhe):
            hv.tarkista_kieli("en-gb")   # valittaja vaatii normalisoidun muodon


if __name__ == "__main__":
    unittest.main()
