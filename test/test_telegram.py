import io
import json
import unittest
import urllib.parse
from unittest import mock

from agentti import rajat, telegram

ENV = {"TELEGRAM_BOT_TOKEN": "tok123", "TELEGRAM_CHAT_ID": "42"}


class Vastaus:
    def __init__(self, runko):
        self.runko = runko

    def __enter__(self):
        return io.BytesIO(self.runko)

    def __exit__(self, *a):
        return False


class LahetaTesti(unittest.TestCase):
    def test_puuttuva_token_tai_chat_palauttaa_false_ilman_verkkoa(self):
        hae = mock.Mock(return_value=True)
        for env in ({}, {"TELEGRAM_BOT_TOKEN": "t"}, {"TELEGRAM_CHAT_ID": "1"},
                    {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "1"},
                    {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": ""}):
            self.assertFalse(telegram.laheta("moi", env, hae=hae), env)
        hae.assert_not_called()

    def test_hae_saa_tokenin_chatin_ja_tekstin_env_sta(self):
        hae = mock.Mock(return_value=1)
        self.assertIs(telegram.laheta("moi", ENV, hae=hae), True)
        hae.assert_called_once_with("tok123", "42", "moi")

    def test_teksti_katkaistaan_rajaan(self):
        hae = mock.Mock(return_value=True)
        telegram.laheta("x" * (rajat.TELEGRAM_MAX_MERKKEJA + 500), ENV, hae=hae)
        self.assertEqual(len(hae.call_args[0][2]), rajat.TELEGRAM_MAX_MERKKEJA)

    def test_hae_false_ja_poikkeus_palauttavat_false(self):
        self.assertFalse(telegram.laheta("a", ENV, hae=lambda *a: False))

        def rikki(*a):
            raise RuntimeError("tok123 vuoti")

        self.assertFalse(telegram.laheta("a", ENV, hae=rikki))

    def test_urlopen_ok_true_on_true(self):
        with mock.patch("urllib.request.urlopen", return_value=Vastaus(b'{"ok": true}')) as u:
            self.assertIs(telegram.laheta("hei & moi", ENV), True)
        osoite = u.call_args[0][0]
        self.assertEqual(osoite, "https://api.telegram.org/bottok123/sendMessage")
        self.assertEqual(u.call_args[1]["timeout"], rajat.TELEGRAM_AIKAKATKAISU)
        lahetetty = urllib.parse.parse_qs(u.call_args[1]["data"].decode())
        self.assertEqual(lahetetty, {"chat_id": ["42"], "text": ["hei & moi"]})

    def test_urlopen_ok_muu_kuin_true_on_false(self):
        for runko in (b'{"ok": false}', b'{"ok": "true"}', b'{"ok": 1}', b"{}"):
            with mock.patch("urllib.request.urlopen", return_value=Vastaus(runko)):
                self.assertIs(telegram.laheta("a", ENV), False, runko)

    def test_virheelliset_vastaukset_ja_verkkovirhe_palauttavat_false(self):
        with mock.patch("urllib.request.urlopen", return_value=Vastaus(b"ei json")):
            self.assertFalse(telegram.laheta("a", ENV))
        with mock.patch("urllib.request.urlopen", side_effect=OSError):
            self.assertFalse(telegram.laheta("a", ENV))

    def test_ei_tulosta_tokenia(self):
        ulos = io.StringIO()
        with mock.patch("sys.stdout", ulos), mock.patch("sys.stderr", ulos), \
                mock.patch("urllib.request.urlopen", side_effect=OSError("tok123")):
            telegram.laheta("a", ENV)
        self.assertNotIn("tok123", ulos.getvalue())


if __name__ == "__main__":
    unittest.main()
