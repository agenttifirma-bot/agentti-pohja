"""Kaista 1 vie paikallisen Telegram-lokin docs-repoon (claude-jono/halytykset/telegram-ct115.md) nykyisella julkaise()-polulla."""
import subprocess
from unittest import mock

from agentti import tg_kirjaus
from claudejono import ajuri
from claudejono.test_ajuri import Pohja


def origin_log(pohja):
    r = subprocess.run(["git", "--git-dir", str(pohja.origin), "log", "--format=%s", "main"],
                       capture_output=True, text=True, check=True)
    return r.stdout.splitlines()


class TelegramVienti(Pohja):
    def setUp(self):
        super().setUp()
        self.loki = self.tmp / "telegram-loki.jsonl"

    def test_polku_on_sallittu_docs_polku(self):
        self.assertTrue(ajuri.sallittu_polku(tg_kirjaus.DOCS_POLKU))

    def test_vie_ja_ei_toista_ilman_muutosta(self):
        tg_kirjaus.kirjaa("HALYTYS testi 203.0.113.5", "claudejono", polku=self.loki)
        self.assertTrue(ajuri.vie_telegram_kirjaus(self.repo, self.loki))
        self.assertEqual(origin_log(self)[0], "claude-jono: Telegram-viestit")
        md = (self.repo / tg_kirjaus.DOCS_POLKU).read_text(encoding="utf-8")
        self.assertIn("HALYTYS testi [ip-poistettu]", md)
        self.assertFalse(ajuri.vie_telegram_kirjaus(self.repo, self.loki))
        self.assertEqual(len(origin_log(self)), 2)

    def test_ei_lokia_ei_committia(self):
        self.assertFalse(ajuri.vie_telegram_kirjaus(self.repo, self.loki))
        self.assertEqual(origin_log(self), ["alku"])

    def test_julkaisuvirhe_ei_nosta_ja_tyopuu_jaa_puhtaaksi(self):
        tg_kirjaus.kirjaa("moi", "x", polku=self.loki)
        with mock.patch.object(ajuri, "julkaise", side_effect=ajuri.JonoVirhe("x")), mock.patch("sys.stderr"):
            self.assertFalse(ajuri.vie_telegram_kirjaus(self.repo, self.loki))
        tila = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain"], capture_output=True, text=True).stdout
        self.assertEqual(tila, "")
