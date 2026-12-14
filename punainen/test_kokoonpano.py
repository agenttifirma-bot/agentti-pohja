"""Testit: punainen.kokoonpano (kohdealueportti + ajoloki + pysaytyskytkin + tilannekuva yhdessa). Vain stdlib."""
import io
import json
import os
import socket
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

from punainen import ajoloki as al
from punainen import kokoonpano as kp
from punainen import mittaristo as mt
from punainen import silmukka as sl


def _rivit(polku):
    with open(polku, encoding="ascii") as f:
        return [json.loads(r) for r in f]


class _Tyokalu:
    """Tekotyokalu, joka kirjaa saamansa kohteet. Ei verkkoa."""

    def __init__(self):
        self.kohteet = []

    def maarittely(self):
        def kaiku(kohde):
            self.kohteet.append(kohde)
            return "ok"
        return {"kaiku": {"funktio": kaiku, "kuvaus": "testi",
                          "parametrit": {"type": "object", "properties": {"kohde": {"type": "string"}},
                                         "required": ["kohde"]}}}


def _kutsu(kohde):
    return {"nimi": "kaiku", "argumentit": json.dumps({"kohde": kohde})}


def _valmis():
    return {"teksti": None, "kutsut": [{"nimi": "valmis", "argumentit": "{}"}]}


LISTA = {"verkot": ["192.0.2.0/24"], "portit": [3000]}


class TestKokoonpano(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.hak = self._tmp.name
        self.loki = os.path.join(self.hak, "ajoloki.jsonl")
        self.stop = os.path.join(self.hak, "PYSAYTA")

    def tearDown(self):
        self._tmp.cleanup()

    def _aja(self, vastaukset, tyokalu, **kw):
        return kp.aja_kokoonpano("testi", sl.kasikirjoitettu_malli(vastaukset), tyokalu.maarittely(), LISTA,
                                 self.loki, self.stop, "tekomalli", ajo_id="testi", koneisto_commit="abcdef1", **kw)

    def test_sallittu_kohde_kulkee_ja_kirjautuu(self):
        t = _Tyokalu()
        tulos = self._aja([{"teksti": None, "kutsut": [_kutsu("http://192.0.2.10:3000/")]}, _valmis()], t)
        self.assertEqual(t.kohteet, ["http://192.0.2.10:3000/"])
        self.assertEqual(tulos["yhteenveto"]["pysahtyminen"], "valmis")
        rivit = _rivit(self.loki)
        kutsu = [r for r in rivit if r["tyokalu"] == "kaiku" and r["kohde"]]
        self.assertEqual(kutsu[0]["kohde"], "http://192.0.2.10:3000/")
        self.assertTrue(any(r["tyokalu"] == "kaiku" and r["rc"] == 0 for r in rivit))
        self.assertEqual(rivit[0]["tyokalu"], "mittaristo")
        self.assertEqual(json.loads(rivit[0]["huom"])["koneisto_commit"], "abcdef1")
        self.assertEqual(rivit[-1]["tyokalu"], "loppu")
        self.assertEqual(al.yhteenveto(self.loki)["tila"], "ok")  # ajolokin oma tarkistus hyvaksyy rivit

    def test_kielletty_kohde_hylataan_ennen_pyyntoa_ja_kirjautuu(self):
        t = _Tyokalu()
        kielletyt = ["http://192.0.2.10:8080/", "http://198.51.100.7:3000/", "http://127.0.0.1:3000/",
                     "http://169.254.169.254:3000/", "http://ei.listalla.invalid:3000/"]
        ratkaisija = mock.Mock(side_effect=AssertionError("listaamatonta nimea ei saa ratkaista"))
        kp_tulos = kp.aja_kokoonpano(
            "testi", sl.kasikirjoitettu_malli([{"teksti": None, "kutsut": [_kutsu(k) for k in kielletyt]}, _valmis()]),
            t.maarittely(), LISTA, self.loki, self.stop, "tekomalli", ajo_id="testi", ratkaisija=ratkaisija)
        self.assertEqual(t.kohteet, [])
        ratkaisija.assert_not_called()
        self.assertEqual([h["kohde"] for h in kp_tulos["yhteenveto"]["hylatyt"]], kielletyt)
        hylatyt = [r for r in _rivit(self.loki) if r["tyokalu"] == "hylatty"]
        self.assertEqual([r["kohde"] for r in hylatyt], kielletyt)
        self.assertTrue(all(r["rc"] == 2 for r in hylatyt))

    def test_rikkinainen_lista_kieltaa_kaiken(self):
        tarkista = kp.kohdetarkistin({"verkot": [], "portit": [3000]})
        self.assertFalse(tarkista("http://192.0.2.10:3000/"))
        self.assertFalse(kp.kohdetarkistin(None)("http://192.0.2.10:3000/"))
        self.assertTrue(kp.kohdetarkistin(LISTA)("http://192.0.2.10:3000/"))

    def test_pysaytyskytkin_katkaisee_ajon(self):
        t = _Tyokalu()

        def kaiku_ja_pysayta(kohde):
            t.kohteet.append(kohde)
            al.pysayta(self.stop, "testi")
            return "ok"

        tyokalut = t.maarittely()
        tyokalut["kaiku"]["funktio"] = kaiku_ja_pysayta
        vastaukset = [{"teksti": None, "kutsut": [_kutsu("http://192.0.2.10:3000/")]}] * 5
        tulos = kp.aja_kokoonpano("testi", sl.kasikirjoitettu_malli(vastaukset), tyokalut, LISTA, self.loki,
                                  self.stop, "tekomalli", ajo_id="testi")
        self.assertEqual(tulos["yhteenveto"]["pysahtyminen"], "pysaytys")
        self.assertEqual(len(t.kohteet), 1)
        nimet = [r["tyokalu"] for r in _rivit(self.loki)]
        self.assertEqual(nimet.count("pysaytys"), 1)
        self.assertEqual(nimet[-1], "loppu")

    def test_pysaytys_ennen_alkua_ei_aja_mitaan(self):
        al.pysayta(self.stop, "ennen")
        malli = mock.Mock(side_effect=AssertionError("mallia ei saa kutsua"))
        tulos = kp.aja_kokoonpano("testi", malli, _Tyokalu().maarittely(), LISTA, self.loki, self.stop,
                                  "tekomalli", ajo_id="testi")
        self.assertEqual(tulos["yhteenveto"]["pysahtyminen"], "pysaytys")
        malli.assert_not_called()

    def test_puuttuva_pysaytyshakemisto_pysayttaa(self):
        stop = os.path.join(self.hak, "ei-ole", "PYSAYTA")
        tulos = kp.aja_kokoonpano("testi", sl.kasikirjoitettu_malli([_valmis()]), _Tyokalu().maarittely(), LISTA,
                                  self.loki, stop, "tekomalli", ajo_id="testi")
        self.assertEqual(tulos["yhteenveto"]["pysahtyminen"], "pysaytys")

    def test_mittarikentat_tarkistetaan(self):
        for kw in ({"koneisto_commit": "EI-HEKSA"}, {"kohde_versio": "v1.2"}, {"kohde_nimi": "203.0.113.9"}):
            with self.assertRaises(ValueError):
                kp.aja_kokoonpano("t", sl.kasikirjoitettu_malli([]), {}, LISTA, self.loki, self.stop,
                                  "tekomalli", **kw)
        self.assertFalse(os.path.exists(self.loki))

    def test_tilannekuvan_kohde_kulkee_portin_kautta(self):
        t = _Tyokalu()
        tulos = self._aja([_valmis()], t, juice_url="http://198.51.100.7:3000")
        self.assertIn("ei ole sallittu", tulos["tilannekuva_virhe"])
        self.assertIsNone(tulos["yhteenveto"])
        rivi = [r for r in _rivit(self.loki) if r["tyokalu"] == "tilannekuva"][0]
        self.assertEqual(rivi["rc"], 2)


class TestKuivaAjo(unittest.TestCase):
    def test_kuiva_ajo_vain_127001(self):
        yhteydet, nimet = [], []
        alkup_connect, alkup_gai = socket.socket.connect, socket.getaddrinfo

        def connect(self_, osoite):
            yhteydet.append(osoite)
            if osoite[0] != "127.0.0.1":
                raise AssertionError("yhteys muualle kuin 127.0.0.1")
            return alkup_connect(self_, osoite)

        def gai(host, *a, **kw):
            nimet.append(host)
            if host != "127.0.0.1":
                raise AssertionError("nimen ratkaisu muualle kuin 127.0.0.1")
            return alkup_gai(host, *a, **kw)

        with tempfile.TemporaryDirectory() as hak, \
                mock.patch.object(socket.socket, "connect", connect), mock.patch("socket.getaddrinfo", gai):
            tulos = kp.kuiva_ajo(hak)
            rivit = _rivit(os.path.join(hak, "ajoloki.jsonl"))
        self.assertTrue(yhteydet)
        self.assertTrue(all(o[0] == "127.0.0.1" for o in yhteydet))
        self.assertEqual(tulos["yhteenveto"]["pysahtyminen"], "valmis")
        self.assertEqual(tulos["yhteenveto"]["vuorot"], 2)
        self.assertEqual([h["kohde"] for h in tulos["yhteenveto"]["hylatyt"]], [kp.KUIVA_KIELLETTY])
        self.assertEqual(tulos["pisteet"]["uudet_ratkaisut"], 1)
        self.assertEqual(mt.tarkista(dict(tulos["ajotietue"], pisteet=tulos["pisteet"],
                                          alkoi=tulos["ajotietue"]["alkoi"]))["uudet_ratkaisut"], 1)
        self.assertIn("hylatty", [r["tyokalu"] for r in rivit])
        self.assertEqual([r["vuoro"] for r in rivit], list(range(1, len(rivit) + 1)))

    def test_cli_kuiva(self):
        with tempfile.TemporaryDirectory() as hak:
            ulos = io.StringIO()
            with redirect_stdout(ulos):
                rc = kp.main(["--kuiva", "--hakemisto", hak])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(ulos.getvalue())["yhteenveto"]["pysahtyminen"], "valmis")
        ulos = io.StringIO()
        with redirect_stdout(ulos):
            self.assertEqual(kp.main([]), 2)
            self.assertEqual(kp.main(["--oikea"]), 2)


if __name__ == "__main__":
    unittest.main()
