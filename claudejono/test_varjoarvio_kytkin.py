"""Aivon varjoarvio on oletuksena pois: ajuri ei tee Opus-kutsua jokaisesta tehtavasta, kun Aivo on tauolla."""
import inspect
import unittest
from unittest import mock

from claudejono import ajuri


class Kytkin(unittest.TestCase):
    def test_tunnettu_oletus_pois(self):
        self.assertIsNone(ajuri.varjoarvioija({}))
        self.assertIsNone(ajuri.varjoarvioija({"CLAUDEJONO_AIVO_VARJOARVIO": "0"}))
        self.assertIsNone(ajuri.varjoarvioija({"CLAUDEJONO_AIVO_VARJOARVIO": "true"}))

    def test_tunnettu_paalle_arvolla_1(self):
        self.assertTrue(callable(ajuri.varjoarvioija({"CLAUDEJONO_AIVO_VARJOARVIO": "1"})))

    def test_ymparisto_oletuksena_os_environ(self):
        with mock.patch.dict("os.environ", {"CLAUDEJONO_AIVO_VARJOARVIO": "1"}):
            self.assertTrue(callable(ajuri.varjoarvioija()))
        with mock.patch.dict("os.environ", clear=True):
            self.assertIsNone(ajuri.varjoarvioija())

    def test_paaohjelma_kayttaa_kytkinta(self):
        koodi = inspect.getsource(ajuri.main)
        self.assertIn("aivo_arvioija=varjoarvioija()", koodi)
        self.assertNotIn("aivo_arvioija=aivo_arvioija()", koodi)

    def test_ilman_arvioijaa_ei_kutsuta_mallia(self):
        from claudejono import aivo_arvio
        self.assertFalse(aivo_arvio.arvioi_varjossa("/ei/ole", "/ei/ole/t.md", ajuri.varjoarvioija({})))


if __name__ == "__main__":
    unittest.main()
