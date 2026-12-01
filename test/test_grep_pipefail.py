"""grep -q putken oikealla puolella kaantaa tuloksen pipefailin kanssa.

grep -q lopettaa ensimmaiseen osumaan. Jos vasen puoli kirjoittaa viela, se saa SIGPIPEn (141), ja
pipefail-tilassa koko putki palauttaa virheen, vaikka osuma loytyi. Siksi pipefail-skripteissa
syote annetaan grepille here-stringina (grep -q ... <<< "$muuttuja").

Testi ei aja pct:ta eika rclonea: se lukee skriptit tekstina ja ajaa pienen bash-esimerkin."""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

JUURI = Path(__file__).resolve().parent.parent
SKRIPTIT = (
    "hiekkalaatikko/aja-kokeilu.sh",
    "isanta/palautustesti-gcrypt.sh",
    "isanta/varmuuskopio-drive.sh",
)
# "| grep -q", "| grep -qx", "| grep -qE" jne. (myos rivin jatko seuraavalla rivilla)
PUTKI_GREP_Q = re.compile(r"\|\s*grep\s+-[A-Za-z]*q")

# Iso tuloste (yli putken puskurin), jossa ensimmainen rivi osuu: grep -q lopettaa heti.
VANHA = 'set -o pipefail; if seq 1 500000 | grep -qx 1; then echo osui; else echo ei; fi'
UUSI = 'set -o pipefail; s="$(seq 1 500000)"; if grep -qx 1 <<<"$s"; then echo osui; else echo ei; fi'


def aja_bash(skripti):
    return subprocess.run(["bash", "-c", skripti], capture_output=True, text=True, timeout=60).stdout.strip()


class TestGrepPipefail(unittest.TestCase):
    def test_skripteissa_ei_grep_q_putkea(self):
        for nimi in SKRIPTIT:
            teksti = (JUURI / nimi).read_text(encoding="utf-8")
            self.assertIn("pipefail", teksti, nimi)
            osumat = [
                f"{nimi}:{nro}: {rivi.strip()}"
                for nro, rivi in enumerate(teksti.splitlines(), 1)
                if not rivi.lstrip().startswith("#") and PUTKI_GREP_Q.search(rivi)
            ]
            self.assertEqual(osumat, [], "| grep -q pipefail-skriptissa")

    @unittest.skipUnless(shutil.which("bash") and shutil.which("seq"), "bash ja seq vaaditaan")
    def test_esimerkki_vanha_tapa_kaantyy_uusi_ei(self):
        # Vanha tapa: osuma loytyy, mutta seq saa SIGPIPEn ja putki palauttaa 141 -> "ei".
        self.assertEqual(aja_bash(VANHA), "ei")
        # Uusi tapa: tuloste ensin muuttujaan, grep here-stringilla -> "osui".
        self.assertEqual(aja_bash(UUSI), "osui")

    @unittest.skipUnless(shutil.which("bash") and shutil.which("seq"), "bash ja seq vaaditaan")
    def test_esimerkki_kielteinen_ehto(self):
        # "! putki | grep -q" (vapaan CT-ID:n haku): vanhalla tavalla kaytossa oleva ID nayttaisi vapaalta.
        vanha = 'set -o pipefail; if ! seq 1 500000 | grep -qx 1; then echo vapaa; else echo kaytossa; fi'
        uusi = 'set -o pipefail; s="$(seq 1 500000)"; if ! grep -qx 1 <<<"$s"; then echo vapaa; else echo kaytossa; fi'
        self.assertEqual(aja_bash(vanha), "vapaa")
        self.assertEqual(aja_bash(uusi), "kaytossa")


if __name__ == "__main__":
    unittest.main()
