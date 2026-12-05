"""Testit isanta/aivo-harjoitus/*.sh: syntaksi, kuiva-ajo, pakolliset parametrit ja tilan valinta.

Turvallisuus: testi ei koskaan anna valitsinta --aja. Lisaksi skriptit ajetaan PATHilla, josta
isannan hallintakomennot (pct, nft, ip, sysctl, ifup...) on piilotettu. Silloin yhteiset.sh ei
tunnista Proxmox-isantaa (PCT_ON tyhja), vain luku -tarkistukset ohitetaan nakyvasti ja aja()
vain tulostaa komennot. Lokit menevat valiaikaiseen kansioon (AIVO_KONTIT_DIR).
Esimerkkiparametrit: tulokset 2026-12-05-06, -08 ja -09 (docs-repo claude-jono/tulokset/).
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KANSIO = Path(__file__).resolve().parent.parent / "isanta" / "aivo-harjoitus"

# Skriptit kayttavat Linux-tyokaluja (flock, mktemp, bash 4): muualla ohitetaan.
LINUX = sys.platform.startswith("linux") and all(shutil.which(x) for x in ("bash", "flock", "tee"))

# Naita ei saa loytya testin PATHista: niiden puuttuminen pitaa skriptit kuivina ja sivuvaikutuksettomina.
PIILOTETUT = {
    "pct", "qm", "pvesm", "pveam", "pvesh", "pvecm", "nft", "iptables", "ip6tables",
    "ip", "sysctl", "ifup", "ifdown", "ifreload", "modprobe", "systemctl",
}

# Esimerkkiparametrit luetaan luo-ajoverkko.sh:n alun Kaytto-kommentista (samat arvot kuin
# tuloksissa 06 ja 08). Nain testi todistaa, etta dokumentoitu esimerkki toimii, eika
# sisaverkon osoitteita kopioida .py-tiedostoon (test_repo.test_ei_salaisuuksia_repossa).
def _kaytto_esimerkki(nimi="luo-ajoverkko.sh"):
    teksti = (KANSIO / nimi).read_text(encoding="utf-8")
    kaytto = teksti.split("# Kaytto", 1)[1].split("\n# *_IP", 1)[0]
    arvot = dict(re.findall(r"\b([A-Z_]+)=(\S+)", kaytto))
    arvot["VALITTAJA_PORTTI"] = "8895"  # kommentissa <portti>; tuloksen 08 arvo
    return arvot


def _osoite(cidr):
    return cidr.split("/", 1)[0]


VERKKO = _kaytto_esimerkki()
# Tulos 09: konttien ja isannan osoitteet samasta esimerkista, muut dokumentointiosoitteita
# (192.0.2.0/24 ja 198.51.100.0/24, RFC 5737).
ESTO = {
    "AJO_CT": "124", "KOHDE_CT": "125", "AJO_IP": VERKKO["AJO_IP"], "KOHDE_IP": VERKKO["KOHDE_IP"],
    "VALITTAJA_PORTTI": "8765", "KIELLETTY_122": _osoite(VERKKO["OHJAUS_IP"]), "REITITIN": "192.0.2.1",
    "TAILNET": "192.0.2.100", "HAKUKONTTI": "192.0.2.120", "ISANTA": VERKKO["AJO_GW"],
    "INTERNET_IP": "198.51.100.1", "ESTO_PORTIT": "22",
}

# nimi -> (argumentit, ymparisto, pakolliset ymparistomuuttujat)
SKRIPTIT = {
    "luo-ajoverkko.sh": ([], VERKKO, list(VERKKO)),
    "peru-ajoverkko.sh": ([], {}, []),
    "luo-ajokontti.sh": (["--ajo", "124"], VERKKO, ["AJOSILTA", "AJO_IP", "AJO_GW"]),
    "luo-kohdekontti.sh": (["--kohde", "125"], VERKKO, ["KOHDESILTA", "KOHDE_IP", "KOHDE_GW"]),
    "puhdas.sh": (["--ajo", "124", "--kohde", "125"], VERKKO, ["AJOSILTA", "KOHDESILTA"]),
    "nollaa.sh": (["--ajo", "124", "--kohde", "125"], VERKKO,
                  ["AJOSILTA", "KOHDESILTA", "AJO_IP", "AJO_GW", "KOHDE_IP", "KOHDE_GW"]),
    "peru-kontit.sh": (["--ajo", "124", "--kohde", "125"], {}, []),
    "estotestit.sh": ([], ESTO, ["AJO_CT", "KOHDE_CT", "AJO_IP", "KOHDE_IP", "VALITTAJA_PORTTI",
                                 "KIELLETTY_122", "REITITIN", "TAILNET", "HAKUKONTTI", "ISANTA"]),
}
KIRJASTO = "yhteiset.sh"  # ladataan muista skripteista, ei ajeta itsenaisesti

# Pakollinen komentoriviparametri: puuttuessaan ajon pitaa kaatua.
# Arvo: lista (argumentit, odotettu virheteksti).
PAKOLLISET_ARGUMENTIT = {
    "luo-ajokontti.sh": [([], "CT-numero")],
    "luo-kohdekontti.sh": [([], "CT-numero")],
    "puhdas.sh": [(["--kohde", "125"], "CT-numero"), (["--ajo", "124"], "CT-numero")],
    "nollaa.sh": [(["--ajo", "124"], "CT-numero"), (["--kohde", "125"], "CT-numero")],
    "peru-kontit.sh": [([], "anna --ajo")],
}


def _rajattu_path(kohde: Path) -> str:
    """Kokoaa kansioon symbolilinkit PATHin ohjelmiin, paitsi PIILOTETUT."""
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d or not os.path.isdir(d):
            continue
        for nimi in os.listdir(d):
            if nimi in PIILOTETUT or (kohde / nimi).exists():
                continue
            p = os.path.join(d, nimi)
            if os.path.isfile(p) and os.access(p, os.X_OK):
                (kohde / nimi).symlink_to(p)
    return str(kohde)


@unittest.skipUnless(LINUX, "vaatii Linuxin, bashin ja flockin")
class AivoHarjoitusSkriptit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._bin = tempfile.TemporaryDirectory()
        cls.path = _rajattu_path(Path(cls._bin.name))
        cls.bash = shutil.which("bash", path=cls.path)

    @classmethod
    def tearDownClass(cls):
        cls._bin.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.kontit = Path(self.tmp.name) / "aivo-kontit"

    def aja(self, nimi, argumentit, ymparisto):
        self.assertNotIn("--aja", argumentit, "testi ei saa koskaan ajaa --aja-tilaa")
        env = {"PATH": self.path, "HOME": self.tmp.name, "LANG": "C", "LC_ALL": "C",
               "AIVO_KONTIT_DIR": str(self.kontit)}
        env.update(ymparisto)
        return subprocess.run([self.bash, str(KANSIO / nimi), *argumentit], env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)

    def test_kaikki_yhdeksan_skriptia_ja_suoritusoikeus(self):
        loydetyt = sorted(p.name for p in KANSIO.glob("*.sh"))
        self.assertEqual(loydetyt, sorted([*SKRIPTIT, KIRJASTO]))
        for nimi in loydetyt:
            with self.subTest(nimi=nimi):
                self.assertTrue(os.access(KANSIO / nimi, os.X_OK), "suoritusoikeus puuttuu")

    def test_bash_n(self):
        for nimi in [*SKRIPTIT, KIRJASTO]:
            with self.subTest(nimi=nimi):
                r = subprocess.run([self.bash, "-n", str(KANSIO / nimi)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_testin_path_ei_sisalla_isannan_komentoja(self):
        for nimi in PIILOTETUT:
            self.assertIsNone(shutil.which(nimi, path=self.path), nimi)

    def test_kuiva_esimerkkiparametreilla(self):
        for nimi, (argumentit, ymparisto, _) in SKRIPTIT.items():
            with self.subTest(nimi=nimi):
                r = self.aja(nimi, [*argumentit, "--kuiva"], ymparisto)
                tuloste = r.stdout + r.stderr
                self.assertEqual(r.returncode, 0, tuloste[-2000:])
                self.assertIn("KUIVA", tuloste)
                # aja() tulostaa oikeassa ajossa "+ komento"; kuivana aina "KUIVA + komento".
                self.assertIsNone(re.search(r"^\+ ", tuloste, re.M), "kuiva-ajo ajoi komennon")
                lokit = list((self.kontit / "loki").glob(nimi[:-3] + ".*.txt"))
                self.assertEqual(len(lokit), 1, "loki ei syntynyt valiaikaiseen kansioon")

    def test_kirjasto_ei_aja_mitaan(self):
        r = self.aja(KIRJASTO, [], {})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout + r.stderr, "")
        self.assertFalse(self.kontit.exists())

    def test_pakollinen_ymparistomuuttuja_puuttuu(self):
        for nimi, (argumentit, ymparisto, pakolliset) in SKRIPTIT.items():
            for m in pakolliset:
                with self.subTest(nimi=nimi, puuttuu=m):
                    env = {k: v for k, v in ymparisto.items() if k != m}
                    r = self.aja(nimi, [*argumentit, "--kuiva"], env)
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn(m, r.stdout + r.stderr)

    def test_pakollinen_argumentti_puuttuu(self):
        for nimi, tapaukset in PAKOLLISET_ARGUMENTIT.items():
            for argumentit, viesti in tapaukset:
                with self.subTest(nimi=nimi, argumentit=argumentit):
                    r = self.aja(nimi, [*argumentit, "--kuiva"], SKRIPTIT[nimi][1])
                    self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
                    self.assertIn(viesti, r.stdout + r.stderr)

    def test_ilman_tilan_valintaa_kaatuu(self):
        for nimi, (argumentit, ymparisto, _) in SKRIPTIT.items():
            with self.subTest(nimi=nimi):
                r = self.aja(nimi, argumentit, ymparisto)
                self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("--kuiva", r.stdout + r.stderr)
                self.assertNotIn("KUIVA +", r.stdout + r.stderr)

    def test_nimipalvelin_vain_nft_saannon_sallima(self):
        # luo-ajoverkko.sh:n asennusikkuna sallii nimipalvelun vain osoitteeseen 9.9.9.9:53.
        # Muu NIMIPALVELIN rikkoisi apt-get updaten hiljaa, joten skripti kieltaytyy ennen mitaan muuta.
        ymparisto = dict(SKRIPTIT["luo-ajokontti.sh"][1], NIMIPALVELIN="198.51.100.53")
        r = self.aja("luo-ajokontti.sh", ["--ajo", "124", "--kuiva"], ymparisto)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("NIMIPALVELIN", r.stdout + r.stderr)
        self.assertNotIn("KUIVA +", r.stdout + r.stderr)

    def test_tuntematon_valitsin_kaatuu(self):
        for nimi, (argumentit, ymparisto, _) in SKRIPTIT.items():
            with self.subTest(nimi=nimi):
                r = self.aja(nimi, [*argumentit, "--tuntematon", "--kuiva"], ymparisto)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("tuntematon", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
