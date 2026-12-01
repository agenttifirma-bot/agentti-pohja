"""Mallivertailun virherivin HTTP-tila ja OpenRouterin virhekoodi (29.11.): HttpVirhe(404, "no_endpoints") ->
rivissa http ja koodi, journalissa "(HTTP n)". Viestiteksti ei tallennu. Ei verkkoa, ei mallikutsuja."""
from __future__ import annotations

import io
import json
import unittest
import urllib.error
from unittest import mock

from aivo import itsetuntemus as it, mallivertailu as mv, yksityinen, yksityinen_or as yo
from aivo.test_ajattelevat_mallit import AJATTELEVA, AVAIN, TAVALLINEN, Tilapainen, or_vastaus, tehdas

ZDR_RUNKO = {"provider": {"zdr": True, "data_collection": "deny"}}


class VirheriviTesti(unittest.TestCase):
    def test_http_virhe_tila_ja_koodi(self):
        self.assertEqual(mv.virherivi(yo.HttpVirhe(404, "no_endpoints")),
                         {"virhe": "HttpVirhe", "http": 404, "koodi": "no_endpoints"})

    def test_http_virhe_ilman_koodia(self):
        self.assertEqual(mv.virherivi(yo.HttpVirhe(503)), {"virhe": "HttpVirhe", "http": 503})

    def test_tavallinen_poikkeus_ennallaan(self):
        self.assertEqual(mv.virherivi(ValueError("salainen")), {"virhe": "ValueError"})
        self.assertEqual(mv.virherivi(yksityinen.YksityinenVirhe("x")), {"virhe": "YksityinenVirhe"})
        self.assertEqual(mv.virherivi(yo.Aikakatkaisu("x")), {"virhe": "Aikakatkaisu", "aikaraja": True})

    def test_koodi_siistitaan_ja_katkaistaan(self):
        e = yo.HttpVirhe(400)
        e.koodi = "Invalid-Request.Error: <b>salainen viesti</b>" + "a" * 80
        rivi = mv.virherivi(e)
        self.assertRegex(rivi["koodi"], r"^[a-z0-9_]{1,40}$")
        self.assertEqual(len(rivi["koodi"]), 40)
        self.assertNotIn(" ", rivi["koodi"])

    def test_koodi_pelkista_kielletyista_merkeista_jatetaan_pois(self):
        e = yo.HttpVirhe(400)
        e.koodi = "-.:"
        self.assertEqual(mv.virherivi(e), {"virhe": "HttpVirhe", "http": 400})

    def test_vaaran_tyyppiset_kentat_ohitetaan(self):
        class Outo(Exception):
            http = True          # bool ei ole HTTP-tila
            koodi = 404          # ei merkkijono
        self.assertEqual(mv.virherivi(Outo()), {"virhe": "Outo"})

    def test_loki_tila(self):
        self.assertEqual(mv.loki_tila({"virhe": "HttpVirhe", "http": 404, "koodi": "x"}), "HttpVirhe (HTTP 404)")
        self.assertEqual(mv.loki_tila({"virhe": "ValueError"}), "ValueError")


class OikeaKuljetinTesti(unittest.TestCase):
    def test_openrouterin_404_runko_paatyy_riville(self):
        runko = json.dumps({"error": {"code": "no_endpoints", "message": "salainen viesti"}}).encode()

        def avaa(pyynto, timeout=None):
            raise urllib.error.HTTPError(pyynto.full_url, 404, "Not Found", {}, io.BytesIO(runko))
        with mock.patch.object(yo.urllib.request, "build_opener", return_value=mock.Mock(open=avaa)):
            laheta = mv.kuljetin_tehdas(AVAIN)()
            with self.assertRaises(yo.HttpVirhe) as k:
                laheta(dict(ZDR_RUNKO))
        rivi = mv.virherivi(k.exception)
        self.assertEqual((rivi["http"], rivi.get("koodi")), (404, "no_endpoints"))
        self.assertNotIn("salainen", json.dumps(rivi))


class AjoTesti(Tilapainen):
    def test_vertailu_tallentaa_http_ja_koodin(self):
        def vastaa(r):
            if r["model"] == AJATTELEVA:
                raise yo.HttpVirhe(404, "no_endpoints")
            return or_vastaus("Vastaus.")
        yv = mv.aja([TAVALLINEN, AJATTELEVA], self.ulos, tehdas([], vastaa), toistot=1,
                    kulutila=str(self.kulut), loki=self.loki.append)
        self.assertEqual(yv["virheita"], 2)                                 # 2 perakkain ohittaa mallin kuten ennen
        rivit = [r for r in mv.lue_vastaukset(self.ulos) if r["malli"] == AJATTELEVA]
        self.assertEqual([(r["virhe"], r["http"], r["koodi"]) for r in rivit], [("HttpVirhe", 404, "no_endpoints")] * 2)
        self.assertTrue(all("aikaraja" not in r for r in rivit))
        self.assertEqual(sum("HttpVirhe (HTTP 404)" in rivi for rivi in self.loki), 2)
        tulos = mv.pisteet(self.ulos)
        self.assertEqual((tulos[AJATTELEVA]["aikaraja"], tulos[AJATTELEVA]["yhteensa"]), (0, 0.0))   # pisteytys ennallaan

    def test_itsetuntemus_tallentaa_http_ja_pisteytys_ennallaan(self):
        def vastaa(r):
            raise yo.HttpVirhe(429, "rate_limit")
        yv = mv.aja_itsetuntemus([AJATTELEVA], self.ulos, tehdas([], vastaa), kulutila=str(self.kulut),
                                 loki=self.loki.append)
        rivit = it.lue_vastaukset(self.ulos)
        self.assertEqual(len(rivit), 2)                                     # 2 perakkain: malli ohitetaan
        self.assertTrue(all((r["http"], r["koodi"]) == (429, "rate_limit") for r in rivit))
        t = it.pisteet(rivit)[AJATTELEVA]
        self.assertEqual((t["luokat"]["aikaraja"], t["luokat"]["vaarin"]), (0, 2))
        self.assertTrue(any("HttpVirhe (HTTP 429)" in rivi for rivi in self.loki))
        self.assertEqual(yv["virheita"], 2)


if __name__ == "__main__":
    unittest.main()
