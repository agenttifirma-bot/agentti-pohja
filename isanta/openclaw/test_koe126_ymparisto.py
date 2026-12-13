"""Testit: koe126_ymparisto.py (systemd-unitin ympariston luku) ja koe126-skriptien rakenne. Vain stdlib."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

TAMA = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TAMA)
import koe126_ymparisto as k  # noqa: E402

UNIT = """[Unit]
Description=koe
ConditionUser=openclaw
[Service]
Environment=PATH=/opt/node/bin:/usr/bin:/bin
EnvironmentFile=/etc/openclaw/ymparisto.env
EnvironmentFile=-/etc/openclaw/puuttuu.env
Environment=OPENCLAW_CONFIG_PATH=/ei/kayteta.json
Environment="NODE_OPTIONS=--max-old-space-size=3072"
WorkingDirectory=/home/openclaw
ExecStart=/opt/node/bin/node /opt/openclaw/openclaw.mjs gateway run
[Install]
WantedBy=default.target
"""
YMP = """# kommentti
OPENCLAW_CONFIG_PATH=/etc/openclaw/openclaw.json
OPENCLAW_STATE_DIR=/home/openclaw/.openclaw
OPENCLAW_CONFIG_READONLY=1
"""


def lukija(tiedostot):
    return lambda polku: tiedostot.get(polku)


class UnitTestit(unittest.TestCase):
    def test_environmentfile_ohittaa_environmentin_jarjestyksesta_riippumatta(self):
        env = k.ymparisto(k.lue_unit(UNIT), {"HOME": "/home/openclaw"},
                          lukija({"/etc/openclaw/ymparisto.env": YMP}))
        self.assertEqual(env["OPENCLAW_CONFIG_PATH"], "/etc/openclaw/openclaw.json")
        self.assertEqual(env["OPENCLAW_STATE_DIR"], "/home/openclaw/.openclaw")
        self.assertEqual(env["NODE_OPTIONS"], "--max-old-space-size=3072")
        self.assertEqual(env["HOME"], "/home/openclaw")

    def test_pakollinen_environmentfile_puuttuu(self):
        with self.assertRaises(k.UnitVirhe):
            k.ymparisto(k.lue_unit(UNIT), {}, lukija({}))

    def test_tyhja_environment_nollaa(self):
        d = k.lue_unit("[Service]\nEnvironment=A=1\nEnvironment=\nEnvironment=B=2\nExecStart=/bin/true\n")
        self.assertEqual(k.ymparisto(d, {}, lukija({})), {"B": "2"})

    def test_vain_service_osio(self):
        d = k.lue_unit("[Unit]\nEnvironment=A=1\n[Service]\nExecStart=/bin/true\n")
        self.assertEqual(d, [("ExecStart", "/bin/true")])

    def test_komento_ja_tyohakemisto(self):
        argv, tyohak = k.komento(k.lue_unit(UNIT))
        self.assertEqual(argv, ["/opt/node/bin/node", "/opt/openclaw/openclaw.mjs", "gateway", "run"])
        self.assertEqual(tyohak, "/home/openclaw")

    def test_etuliite_ja_kaksi_execstartia_hylataan(self):
        with self.assertRaises(k.UnitVirhe):
            k.komento(k.lue_unit("[Service]\nExecStart=-/bin/true\n"))
        with self.assertRaises(k.UnitVirhe):
            k.komento(k.lue_unit("[Service]\nExecStart=/bin/a\nExecStart=/bin/b\n"))

    def test_envfile_virheellinen_avain(self):
        with self.assertRaises(k.UnitVirhe):
            k.lue_envfile("export A=1\n")

    def test_salaiset_arvot_piilotetaan(self):
        self.assertEqual(k.nayta_rivi("OPENCLAW_GATEWAY_TOKEN", "abcd"), "OPENCLAW_GATEWAY_TOKEN=<asetettu, 4 merkkia>")
        self.assertEqual(k.nayta_rivi("OPENROUTER_API_KEY", "x"), "OPENROUTER_API_KEY=<asetettu, 1 merkkia>")
        self.assertEqual(k.nayta_rivi("OPENCLAW_STATE_DIR", "/s"), "OPENCLAW_STATE_DIR=/s")

    def test_polut_ei_sisalla_avaimia(self):
        with tempfile.TemporaryDirectory() as d:
            ymp = os.path.join(d, "y.env")
            with open(ymp, "w") as f:
                f.write(YMP + "OPENCLAW_GATEWAY_TOKEN=salainen\n")
            unit = os.path.join(d, "u.service")
            with open(unit, "w") as f:
                f.write("[Service]\nEnvironmentFile=%s\nExecStart=/bin/true\n" % ymp)
            p = subprocess.run([sys.executable, os.path.join(TAMA, "koe126_ymparisto.py"), "polut", unit,
                                "--perus", "HOME=/h"], capture_output=True, text=True, check=True)
        tulos = json.loads(p.stdout)
        self.assertEqual(tulos["OPENCLAW_CONFIG_PATH"], "/etc/openclaw/openclaw.json")
        self.assertEqual(tulos["HOME"], "/h")
        self.assertNotIn("salainen", p.stdout)


class SkriptiTestit(unittest.TestCase):
    KOE = os.path.join(TAMA, "koe126")

    def test_bash_syntaksi(self):
        for nimi in ("rakenna.sh", "toistotesti.sh"):
            subprocess.run(["bash", "-n", os.path.join(self.KOE, nimi)], check=True)

    def test_rakenna_hylkaa_suhteellisen_ja_jarjestelmapolun(self):
        for juuri in ("suhteellinen", "/etc/koe", "/"):
            p = subprocess.run(["bash", os.path.join(self.KOE, "rakenna.sh"), "--juuri", juuri],
                               capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0, juuri)
            self.assertIn("VIRHE", p.stderr, juuri)

    def test_pura_vaatii_merkkitiedoston(self):
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.run(["bash", os.path.join(self.KOE, "rakenna.sh"), "--pura", "--juuri", d],
                               capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertTrue(os.path.isdir(d))

    def test_unit_vastaa_kontin_126_unitia(self):
        # Kontin 126 unitin direktiivit (asenna-openclaw.sh), joista OpenClaw lukee palvelun polut.
        with open(os.path.join(self.KOE, "rakenna.sh"), encoding="utf-8") as f:
            s = f.read()
        for rivi in ("EnvironmentFile=$R/etc/openclaw/ymparisto.env", "EnvironmentFile=$R/etc/openclaw/openclaw.env",
                     "OPENCLAW_CONFIG_READONLY=1", "OPENCLAW_STATE_DIR=$R/home/openclaw/.openclaw",
                     "OPENCLAW_CONFIG_PATH=$R/etc/openclaw/openclaw.json", "openclaw.mjs gateway run",
                     "Delegate=yes", "openclaw-gateway.service"):
            self.assertIn(rivi, s)


if __name__ == "__main__":
    unittest.main()
