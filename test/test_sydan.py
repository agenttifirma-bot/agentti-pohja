import unittest
from unittest import mock

from agentti import rajat, sydan


class Vastaus:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class PingTesti(unittest.TestCase):
    def test_ei_osoitetta_palauttaa_false_eika_hae_verkkoa(self):
        with mock.patch("urllib.request.urlopen") as u:
            self.assertFalse(sydan.ping({}))
            self.assertFalse(sydan.ping({"SYDAN_URL": ""}))
        u.assert_not_called()

    def test_ei_http_skeema_hylataan(self):
        hae = mock.Mock(return_value=True)
        for osoite in ("file:///etc/passwd", "ftp://x/y", "javascript:1", "kuma.example/push"):
            self.assertFalse(sydan.ping({"SYDAN_URL": osoite}, hae=hae), osoite)
        hae.assert_not_called()

    def test_hae_saa_osoitteen_ja_tulos_muutetaan_boolean(self):
        hae = mock.Mock(return_value="ok")
        self.assertIs(sydan.ping({"SYDAN_URL": "https://kuma.example/push/a"}, hae=hae), True)
        hae.assert_called_once_with("https://kuma.example/push/a")
        self.assertIs(sydan.ping({"SYDAN_URL": "http://x/y"}, hae=lambda o: None), False)

    def test_hae_poikkeus_palauttaa_false(self):
        def rikki(osoite):
            raise OSError("verkko alhaalla")

        self.assertFalse(sydan.ping({"SYDAN_URL": "https://x/y"}, hae=rikki))

    def test_urlopen_2xx_on_true_muut_false(self):
        env = {"SYDAN_URL": "https://kuma.example/push/a"}
        for status, odotettu in ((200, True), (204, True), (299, True), (199, False),
                                 (300, False), (404, False), (500, False)):
            with mock.patch("urllib.request.urlopen", return_value=Vastaus(status)) as u:
                self.assertIs(sydan.ping(env), odotettu, status)
            u.assert_called_once_with(env["SYDAN_URL"], timeout=rajat.SYDAN_AIKAKATKAISU)

    def test_urlopen_poikkeus_palauttaa_false(self):
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError):
            self.assertFalse(sydan.ping({"SYDAN_URL": "https://x/y"}))


if __name__ == "__main__":
    unittest.main()
