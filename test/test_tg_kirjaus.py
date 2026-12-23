"""Telegram-kirjaus pilvi-Claudelle (Tony 22.12.2026): suodatus, rajat ja se, etta viesti lahtee vaikka kirjaus kaatuu."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from agentti import telegram, tg_kirjaus

AIKA = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)


class Pohja(unittest.TestCase):
    def setUp(self):
        self.hak = Path(tempfile.mkdtemp())
        self.loki = self.hak / "loki.jsonl"


class Suodatus(Pohja):
    def test_keksitty_viesti_paatyy_tiedostoon_suodatettuna(self):
        teksti = ("HALYTYS varmuuskopio epaonnistui 203.0.113.120 kone.tail1234." + "ts.net token=abc123 "
                  "\x07ohjausmerkki")
        self.assertTrue(tg_kirjaus.kirjaa(teksti, "claudejono", polku=self.loki, nyt=AIKA))
        kohde = tg_kirjaus.paivita_docs(self.hak, self.loki)
        self.assertEqual(kohde, self.hak / "claude-jono" / "halytykset" / "telegram-ct115.md")
        md = kohde.read_text(encoding="utf-8")
        self.assertIn("HALYTYS varmuuskopio epaonnistui", md)
        self.assertIn("[ip-poistettu]", md)
        self.assertIn("[nimi-poistettu]", md)
        self.assertNotIn("203.0.113.120", md)
        self.assertNotIn("abc123", md)
        self.assertNotIn("\x07", md)
        self.assertIn("claudejono [halytys]", md)

    def test_avaimen_muotoinen_korvaa_koko_tekstin(self):
        for avain in ("sk-" + "a" * 30, "ghp_" + "b" * 36, "123456789:" + "c" * 35):
            tg_kirjaus.kirjaa("jotain " + avain + " lisaa", "x", polku=self.loki)
        rivit = tg_kirjaus.lue(self.loki)
        self.assertEqual([r["teksti"] for r in rivit], [tg_kirjaus.POIS_AVAIN] * 3)
        self.assertNotIn("aaaa", self.loki.read_text())

    def test_lyhytkin_avain_arvo_ja_bot_osoite_poistetaan(self):
        for teksti, ei in (("Authorization: Bearer abcdef", "abcdef"), ("password=x1", "x1"),
                           ("url /bot123:ABC/sendMessage", "123:ABC")):
            self.assertNotIn(ei, tg_kirjaus.suodata(teksti))
        self.assertEqual(tg_kirjaus.suodata("token vanhenee huomenna"), "token vanhenee huomenna")

    def test_laajennettu_suodatus_keksityilla_arvoilla(self):
        """Tarkastaja 23.12.2026 kohta 4. Kaikki arvot ovat keksittyja."""
        tapaukset = [
            ("LITELLM_API_KEY=keksitty123 jatkuu", "keksitty123"),
            ("GITHUB_TOKEN: keksittyTok", "keksittyTok"),
            ("holvi.tunnus=tunnusX9", "tunnusX9"),
            ("AWS_SECRET = 'kaksi sanaa'", "kaksi sanaa"),
            ("DB_PASSWORD=hunter2", "hunter2"),
            ('{"db_password": "hunter2", "n": 1}', "hunter2"),
            ("{'api_key': 'abc-def'}", "abc-def"),
            ("klooni https://tony:Salasana1@git.example.org/repo epaonnistui", "Salasana1"),
            ("klooni https://tony:Salasana1@git.example.org/repo epaonnistui", "tony:"),
            ("viesti matti.meikalainen@example.com:lta", "matti.meikalainen"),
            ("soita +358 40 1234567", "1234567"),
            ("soita 040-1234567", "1234567"),
            ("soita 0401234567 heti", "0401234567"),
            ("hetu 131052-308T loppu", "131052-308T"),
            ("hetu 010199A123B", "010199A123B"),
            ("osoite 2001:db8::1 ja", "2001:db8"),
            ("linkki fe80::1%eth0 ja", "fe80::1"),
            ("pitka 2001:0db8:85a3:0000:0000:8a2e:0370:7334 osoite", "8a2e"),
        ]
        for teksti, ei in tapaukset:
            with self.subTest(teksti=teksti):
                self.assertNotIn(ei, tg_kirjaus.suodata(teksti))

    def test_uudet_avainmuodot_korvaavat_koko_tekstin(self):
        for avain in ("glpat-" + "a" * 20, "tskey-auth-" + "k1" * 10, "AKIA" + "ABCDEFGHIJKLMNOP",
                      "xoxb-" + "1234567890-abcdef", "AIza" + "B" * 35):
            with self.subTest(avain=avain[:6]):
                self.assertEqual(tg_kirjaus.suodata("virhe: " + avain + " hylatty"), tg_kirjaus.POIS_AVAIN)

    def test_tavallinen_teksti_sailyy(self):
        """Vastakokeet: suodatus ei saa syoda tavallisia viesteja."""
        for teksti in ("token vanhenee huomenna", "tokens: 1500", "monkey=banana", "keyboard: rikki",
                       "PR #636 avattu, main 5df75c0, 2026-12-23 klo 08:00:00",
                       "300 kutsua/pv, versio 2.0.9, tehtava 05-39", "Klass::metodi ja a::b",
                       "MAC aa:bb:cc:dd:ee:ff", "kello 12:30 ja 23.12.2026", "https://github.com/x/y/pull/636",
                       "tunnus ok, avain vaihdettu", "summa 0 e, 1234567 rivia", "Tunnusluvut kunnossa"):
            with self.subTest(teksti=teksti):
                self.assertEqual(tg_kirjaus.suodata(teksti), teksti)

    def test_laajennettu_suodatus_myos_kirjaa_ja_renderoi_polulla(self):
        tg_kirjaus.kirjaa("HALYTYS GITHUB_TOKEN=keksitty1 posti a.b@example.com +358401234567", "claudejono",
                          polku=self.loki, nyt=AIKA)
        md = tg_kirjaus.renderoi(tg_kirjaus.lue(self.loki))
        for ei in ("keksitty1", "a.b@example.com", "358401234567"):
            self.assertNotIn(ei, self.loki.read_text(encoding="utf-8"))
            self.assertNotIn(ei, md)
        self.assertIn("HALYTYS", md)

    def test_aivo_ja_openclaw_sisalto_ei_paady_lokiin(self):
        tg_kirjaus.kirjaa("Aivo vastasi: salainen ajatus", "claudejono", polku=self.loki)
        tg_kirjaus.kirjaa("openclaw-agentti kertoi jotain", "claudejono", polku=self.loki)
        self.assertNotIn("salainen", self.loki.read_text())
        self.assertNotIn("kertoi", self.loki.read_text())
        self.assertEqual({r["teksti"] for r in tg_kirjaus.lue(self.loki)}, {tg_kirjaus.POIS_YKSITYINEN})

    def test_aivo_ja_openclaw_lahettaja_ohitetaan_kokonaan(self):
        self.assertFalse(tg_kirjaus.kirjaa("moi", "aivo.agentit", polku=self.loki))
        self.assertFalse(tg_kirjaus.kirjaa("moi", "OpenClaw.yksityinen", polku=self.loki))
        self.assertFalse(self.loki.exists())

    def test_pituusraja_ja_lahettajan_nimi(self):
        tg_kirjaus.kirjaa("x" * 5000, "kissa koira/../$(rm)", polku=self.loki)
        r = tg_kirjaus.lue(self.loki)[0]
        self.assertEqual(len(r["teksti"]), tg_kirjaus.TEKSTI_MAX)
        self.assertNotIn(" ", r["lahettaja"])
        self.assertNotIn("$", r["lahettaja"])
        self.assertNotIn("/", r["lahettaja"])

    def test_renderointi_suodattaa_vanhankin_lokirivin(self):
        self.loki.write_text(json.dumps({"aika": "x", "lahettaja": "vanha", "luokka": "muu", "teksti": "ip 198.51.100.1"}) + "\n")
        self.assertIn("[ip-poistettu]", tg_kirjaus.renderoi(tg_kirjaus.lue(self.loki)))


class Luokat(unittest.TestCase):
    def test_luokittelu(self):
        self.assertEqual(tg_kirjaus.luokittele("HALYTYS: jono pysahtyi"), "halytys")
        self.assertEqual(tg_kirjaus.luokittele("[VIRHE] Deploy"), "halytys")
        self.assertEqual(tg_kirjaus.luokittele("PAATOS kylla?"), "halytys")
        self.assertEqual(tg_kirjaus.luokittele("Aamukooste 22.12.", "claudejono.aamukooste"), "kooste")
        self.assertEqual(tg_kirjaus.luokittele("claude-jono: valmis", "claudejono"), "muu")

    def test_oletuslahettaja(self):
        self.assertEqual(tg_kirjaus.oletuslahettaja("/opt/agentti-pohja/claudejono/aamukooste.py"), "claudejono.aamukooste")
        self.assertEqual(tg_kirjaus.oletuslahettaja("/opt/agentti-pohja/claudejono/__main__.py"), "claudejono")
        self.assertEqual(tg_kirjaus.oletuslahettaja("-c"), "-c")


class Rajat(Pohja):
    def test_uusin_ensin_ja_enintaan_sata(self):
        for i in range(130):
            tg_kirjaus.kirjaa(f"viesti {i}", "x", polku=self.loki, nyt=AIKA + timedelta(minutes=i))
        md = tg_kirjaus.renderoi(tg_kirjaus.lue(self.loki))
        self.assertEqual(md.count("\n## "), 100)
        self.assertLess(md.index("viesti 129"), md.index("viesti 128"))
        self.assertNotIn("viesti 29\n", md)

    def test_loki_lyhenee(self):
        for i in range(tg_kirjaus.LOKI_MAX_RIVEJA + 1):
            tg_kirjaus.kirjaa(f"v{i}", "x", polku=self.loki)
        rivit = tg_kirjaus.lue(self.loki)
        self.assertEqual(len(rivit), tg_kirjaus.LOKI_SAILYTA)
        self.assertEqual(rivit[-1]["teksti"], f"v{tg_kirjaus.LOKI_MAX_RIVEJA}")

    def test_paivita_docs_ei_kirjoita_ilman_muutosta(self):
        self.assertIsNone(tg_kirjaus.paivita_docs(self.hak, self.loki))   # ei lokia
        tg_kirjaus.kirjaa("a", "x", polku=self.loki)
        self.assertIsNotNone(tg_kirjaus.paivita_docs(self.hak, self.loki))
        self.assertIsNone(tg_kirjaus.paivita_docs(self.hak, self.loki))

    def test_kirjoitusvirhe_ei_nosta(self):
        with mock.patch("sys.stderr"):
            self.assertFalse(tg_kirjaus.kirjaa("a", "x", polku=self.hak / "ei" / "ole" / "loki.jsonl"))

    def test_testiajo_ei_kirjoita_oletuslokiin(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(tg_kirjaus.KIRJAUS_ENV, None)
            with mock.patch("builtins.open") as avaa:
                self.assertFalse(tg_kirjaus.kirjaa("a", "x"))
                avaa.assert_not_called()

    def test_pois_kytkin(self):
        with mock.patch.dict(os.environ, {tg_kirjaus.KIRJAUS_ENV: "pois"}):
            self.assertFalse(tg_kirjaus.kirjaa("a", "x"))


class LahetysEnsin(Pohja):
    """Viesti lahtee Telegramiin, vaikka kirjaus epaonnistuisi."""
    ENV = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}

    def test_agentti_telegram_lahtee_vaikka_kirjaus_kaatuu(self):
        hae = mock.Mock(return_value=True)
        with mock.patch.object(tg_kirjaus, "kirjaa", side_effect=RuntimeError("rikki")):
            self.assertTrue(telegram.laheta("HALYTYS x", self.ENV, hae=hae))
        hae.assert_called_once()

    def test_agentti_telegram_lahtee_vaikka_loki_ei_kirjoitettavissa(self):
        hae = mock.Mock(return_value=True)
        with mock.patch.dict(os.environ, {tg_kirjaus.KIRJAUS_ENV: str(self.hak / "ei" / "loki.jsonl")}), mock.patch("sys.stderr"):
            self.assertTrue(telegram.laheta("moi", self.ENV, hae=hae))
        hae.assert_called_once()

    def test_agentti_telegram_kirjaa_lahetyksen_jalkeen(self):
        jarjestys = []
        hae = mock.Mock(side_effect=lambda *a: jarjestys.append("laheta") or True)
        with mock.patch.dict(os.environ, {tg_kirjaus.KIRJAUS_ENV: str(self.loki)}), \
                mock.patch.object(tg_kirjaus, "kirjaa",
                                  side_effect=lambda *a, **k: jarjestys.append("kirjaa")):
            telegram.laheta("moi", self.ENV, hae=hae, lahettaja="agentti.ilmoita")
        self.assertEqual(jarjestys, ["laheta", "kirjaa"])

    def test_agentti_telegram_kirjaa_epaonnistuneen_merkinnalla(self):
        with mock.patch.dict(os.environ, {tg_kirjaus.KIRJAUS_ENV: str(self.loki)}):
            self.assertFalse(telegram.laheta("[VIRHE] x", self.ENV, hae=mock.Mock(return_value=False), lahettaja="agentti.ilmoita"))
        r = tg_kirjaus.lue(self.loki)[0]
        self.assertEqual((r["lahettaja"], r["luokka"], r["lahti"]), ("agentti.ilmoita", "halytys", False))
        self.assertIn("ep\u00e4onnistui", tg_kirjaus.renderoi([r]))

    def test_ilman_tunnuksia_ei_kirjata(self):
        with mock.patch.dict(os.environ, {tg_kirjaus.KIRJAUS_ENV: str(self.loki)}):
            self.assertFalse(telegram.laheta("moi", {}, hae=mock.Mock()))
        self.assertFalse(self.loki.exists())


class YojonoLahetys(Pohja):
    ENV = {"YOJONO_TELEGRAM_TOKEN": "t", "YOJONO_TELEGRAM_CHAT": "1"}

    def setUp(self):
        super().setUp()
        from yojono import ajuri
        self.ajuri = ajuri

    def _ok(self, u):
        u.return_value.__enter__.return_value.status = 200

    def test_lahtee_vaikka_kirjaus_kaatuu(self):
        with mock.patch("urllib.request.urlopen") as u, \
                mock.patch.object(tg_kirjaus, "kirjaa", side_effect=RuntimeError("rikki")):
            self._ok(u)
            self.assertIs(self.ajuri.laheta_telegram("HALYTYS x", env=self.ENV), True)
            u.assert_called_once()

    def test_kirjaa_lahetetyn_viestin(self):
        with mock.patch("urllib.request.urlopen") as u, mock.patch.dict(os.environ, {tg_kirjaus.KIRJAUS_ENV: str(self.loki)}):
            self._ok(u)
            self.assertTrue(self.ajuri.laheta_telegram("HALYTYS: jono pysahtyi", env=self.ENV))
        r = tg_kirjaus.lue(self.loki)[0]
        self.assertEqual((r["luokka"], r["lahti"], r["teksti"]), ("halytys", True, "HALYTYS: jono pysahtyi"))

    def test_koosteeseen_jaava_viesti_ei_kirjaudu(self):
        env = dict(self.ENV, CLAUDEJONO_ILMOITUKSET="kooste")
        with mock.patch("urllib.request.urlopen") as u, mock.patch.dict(os.environ, {tg_kirjaus.KIRJAUS_ENV: str(self.loki)}):
            self.assertFalse(self.ajuri.laheta_telegram("claude-jono: valmis", env=env))
            u.assert_not_called()
        self.assertFalse(self.loki.exists())


class KuivaAjo(unittest.TestCase):
    def test_kuiva_tulostaa_suodatetun_tiedoston(self):
        with mock.patch("sys.stdout") as ulos:
            self.assertEqual(tg_kirjaus.main(["kuiva", "HALYTYS levy 95 % 198.51.100.23"]), 0)
        tulos = "".join(c.args[0] for c in ulos.write.call_args_list)
        self.assertIn("HALYTYS levy 95 %", tulos)
        self.assertIn("[ip-poistettu]", tulos)
        self.assertNotIn("198.51.100.23", tulos)

    def test_vaarat_argumentit(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(tg_kirjaus.main([]), 2)


if __name__ == "__main__":
    unittest.main()
