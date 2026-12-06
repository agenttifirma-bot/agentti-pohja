"""Sopimustesti: komentoistunto.Tulosteloki kirjoittaa rivit, jotka tyokalutarve lukee (Aivo R2 ja R8).

Rivit kirjoitetaan oikealla Tulosteloki-luokalla, jotta muodot eivat erkane. Data on keksittya (192.0.2.0/24)."""
import io
import json
import os
import stat
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from unittest import mock

from aivo import komentoistunto as ki
from aivo import tyokalutarve as tt

PUTKI = "nmap -sV 192.0.2.%d | grep open"
KUVIO = "nmap -s | grep"


def vastaus(**muut):
    """Valittajan vastaus oikean tarkistuksen lapi, kuten Komentoistunto.aja antaa sen lokille."""
    d = {"paluukoodi": 0, "kesto_ms": 5, "tavuja": 3, "sha256": "0" * 64, "tuloste": "abc", "tuloste_loppu": "",
         "ohitettu_tavuja": 0, "katkaistu": False, "aikaraja_ylittyi": False}
    d.update(muut)
    return ki.tarkista_vastaus(d)


class Pohja(unittest.TestCase):
    def setUp(self):
        h = tempfile.TemporaryDirectory()
        self.addCleanup(h.cleanup)
        self.polku = os.path.join(h.name, "tulosteet.jsonl")

    def kolme_kohdetta(self):
        for n in (1, 2, 3):
            ki.Tulosteloki(self.polku, ajo="ajo-%d" % n, kohde="kohde-%d" % n).kirjaa(PUTKI % n, vastaus())


class TestSopimus(Pohja):
    def test_kaikki_rivit_hyvaksytaan(self):
        ennen = int(time.time())
        self.kolme_kohdetta()
        kentat = [tt.rivin_kentat(r) for r in tt.lue(self.polku)]
        self.assertEqual([k is not None for k in kentat], [True] * 3, "hyvaksytty %d/3" % sum(map(bool, kentat)))
        for n, (komento, kohde, aika, ajo) in enumerate(kentat, 1):
            self.assertEqual((komento, kohde, ajo), (PUTKI % n, "kohde-%d" % n, "ajo-%d" % n))
            epoch = aika.replace(tzinfo=timezone.utc).timestamp()
            self.assertTrue(ennen <= epoch <= time.time())

    def test_kolme_kohdetta_tuottaa_ehdokkaan(self):
        self.kolme_kohdetta()
        self.assertEqual(tt.ehdokkaat(tt.lue(self.polku), datetime.now(timezone.utc)), [
            {tt.ULOS_KUVIO: KUVIO, tt.ULOS_KOHTEITA: 3, tt.ULOS_OSUMIA: 3,
             tt.ULOS_VIITTEET: ["ajo-1", "ajo-2", "ajo-3"]}])

    def test_paaohjelma_lukee_lokin(self):
        self.kolme_kohdetta()
        ulos = io.StringIO()
        with redirect_stdout(ulos):
            self.assertEqual(tt.main([self.polku]), 0)
        self.assertIn("3 kohdetta, 3 osumaa: " + KUVIO, ulos.getvalue())

    def test_sama_kohde_ei_riita(self):
        loki = ki.Tulosteloki(self.polku, kohde="kohde-1")
        for n in (1, 2, 3):
            loki.kirjaa(PUTKI % n, vastaus())
        self.assertEqual(tt.ehdokkaat(tt.lue(self.polku), datetime.now(timezone.utc)), [])

    def test_vanha_loki_ikkunan_ulkopuolella(self):
        with mock.patch.object(ki.time, "time", return_value=time.time() - 31 * 86400):
            self.kolme_kohdetta()
        self.assertTrue(all(tt.rivin_kentat(r) for r in tt.lue(self.polku)))
        self.assertEqual(tt.ehdokkaat(tt.lue(self.polku), datetime.now(timezone.utc)), [])


class TestTulosteloki(Pohja):
    def test_ilman_tunnisteita_rivi_on_ennallaan(self):
        ki.Tulosteloki(self.polku).kirjaa("id", vastaus())
        rivi = tt.lue(self.polku)[0]
        self.assertEqual(set(rivi), {"aika", "komento"} | set(vastaus()))
        self.assertIs(type(rivi["aika"]), int)
        self.assertIsNone(tt.rivin_kentat(rivi))  # kohdetta ei keksita

    def test_oikeudet_sailyvat(self):
        self.kolme_kohdetta()
        self.assertEqual(stat.S_IMODE(os.stat(self.polku).st_mode), 0o600)

    def test_kelvoton_tunniste_hylataan(self):
        for arvo in ("", " ", "kaksi sanaa", "rivi\n", "\u00e4", "a" * 81, "../x", "-x", 5, True, b"a"):
            for nimi in ("ajo", "kohde"):
                with self.subTest(nimi=nimi, arvo=arvo), self.assertRaises(ValueError) as cm:
                    ki.Tulosteloki(self.polku, **{nimi: arvo})
                self.assertEqual(str(cm.exception), nimi + " ei kelpaa")
        with self.assertRaises(ValueError):
            ki.Tulosteloki(self.polku, ajo="192.0.2.1")  # AJO_RE: ei osoitteita
        self.assertFalse(os.path.exists(self.polku))

    def test_kohde_saa_olla_osoite(self):
        ki.Tulosteloki(self.polku, kohde="192.0.2.1").kirjaa("id", vastaus())
        self.assertEqual(tt.rivin_kentat(tt.lue(self.polku)[0])[1], "192.0.2.1")

    def test_vastaus_ei_korvaa_lokin_kenttia(self):
        v = dict(vastaus(), ajo="vaara", kohde="vaara", aika=0, komento="vaara")
        ki.Tulosteloki(self.polku, ajo="ajo-1", kohde="kohde-1").kirjaa("id", v)
        self.assertEqual(tt.rivin_kentat(tt.lue(self.polku)[0])[::3] + (tt.lue(self.polku)[0]["kohde"],),
                         ("id", "ajo-1", "kohde-1"))


class TestEpoch(unittest.TestCase):
    def aika(self, arvo):
        k = tt.rivin_kentat(json.loads(json.dumps({"komento": "id", "kohde": "x", "aika": arvo})))
        return k and k[2]

    def test_kokonaisluku_on_utc(self):
        self.assertEqual(self.aika(1796083200), datetime(2026, 12, 1))
        self.assertEqual(self.aika("2026-12-01T00:00:00Z"), datetime(2026, 12, 1))

    def test_rajat(self):
        self.assertEqual(self.aika(tt.EPOCH_MIN), datetime(2020, 1, 1))
        self.assertEqual(self.aika(tt.EPOCH_MAX), datetime(2100, 1, 1))
        for arvo in (tt.EPOCH_MIN - 1, tt.EPOCH_MAX + 1, 0, -1, True, False, 1796083200.5, 1796083200000, 10 ** 30,
                     None, "1796083200"):
            with self.subTest(arvo=arvo):
                self.assertIsNone(self.aika(arvo))


if __name__ == "__main__":
    unittest.main()
