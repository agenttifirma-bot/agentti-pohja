"""Testit lisaa-skannerit.sh ja lisaa-zap.sh: OK-rivi tulostuu vain, jos tarkistus oikeasti onnistui.

Turvallisuus: valitsinta --aja ei anneta koskaan eika skripteja ajeta kokonaan. Skriptista poimitaan
osia (ikkunan sulkeminen + trap, asennusikkuna, todennus) ja ne ajetaan PATHilla, jossa pct ja nft
ovat tynkia. Tynka-pct ajaa kontin komennon paikallisesti PATHilla, jossa on vain testin omat
ohjelmat, ja kieltaytyy kaikesta, mika poistaisi tiedostoja. Osoitteet ovat RFC 5737 -osoitteita.

Poikkeus: luokka KokoAjo ajaa lisaa-skannerit.sh:n muuttumattoman kopion alusta loppuun samoilla
tyngilla. Valitsinta --aja ei anneta siellakaan: kopion vieressa on yhteiset.sh, joka lataa oikean
tiedoston ja vaihtaa vain aloituksen (ei rootia) ja kontin asetustiedoston tarkistuksen.
"""
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KANSIO = Path(__file__).resolve().parent.parent / "isanta" / "aivo-harjoitus"
SKRIPTIT = ("lisaa-skannerit.sh", "lisaa-zap.sh")
LINUX = sys.platform.startswith("linux") and all(shutil.which(x) for x in ("bash", "timeout"))

IP = "192.0.2.10"
NAAPURI = "192.0.2.101"  # alkaa samoilla merkeilla kuin IP: ei saa sekoittua siihen
KOHDE = "203.0.113.200"

PCT = r'''#!/bin/bash
# tynka-pct: PCT_RIKKI = merkkijono; sita vastaava kutsu epaonnistuu koodilla PCT_RC
if [ -n "${PCT_RIKKI:-}" ] && [[ "$*" == *"$PCT_RIKKI"* ]]; then echo "tynka: pct ei toimi" >&2; exit "${PCT_RC:-255}"; fi
case "$1" in
  config) printf 'unprivileged: 1\nonboot: 0\nnet0: name=eth0,bridge=testisilta,firewall=0\n'; exit 0 ;;
  exec) ;;
  *) echo "tynka: kielletty pct $1" >&2; exit 99 ;;
esac
shift 3
case "$*" in
  *"rm "*|*"mv "*) echo "tynka: kielletty komento" >&2; exit 99 ;;
  "test -x /opt/zap/zap.sh") exit 0 ;;
esac
PATH=$KONTTI_BIN exec "$@"
'''

NFT = r'''#!/bin/bash
# tynka-nft: joukon alkiot tiedostossa $JOUKKO, yksi osoite rivilla
case "$1" in
  add) echo "$TESTI_IP" >>"$JOUKKO" ;;
  delete)
    [ -z "${NFT_DELETE_RIKKI:-}" ] || { echo "Error: Operation not permitted" >&2; exit 1; }
    grep -qxF "$TESTI_IP" "$JOUKKO" || { echo "Error: No such file or directory" >&2; exit 1; }
    : >"$JOUKKO" ;;
  list)
    [ -z "${NFT_LIST_RIKKI:-}" ] || { echo "Error: Operation not permitted" >&2; exit 1; }
    printf 'table inet aivo_ajoverkko {\n\tset asennus {\n\t\ttype ipv4_addr\n\t\tflags timeout\n'
    while read -r a; do printf '\t\telements = { %s timeout 1h expires 59m }\n' "$a"; done <"$JOUKKO"
    printf '\t}\n}\n' ;;
  *) echo "tynka: kielletty nft $1" >&2; exit 99 ;;
esac
'''

OHJELMAT = {
    "dpkg": '[ "$2" = sudo ] && exit 1; echo "Status: install ok installed"; echo "Version: 1.0"',
    "apt-get": "exit 0",
    "java": 'echo "openjdk version \\"21\\"" >&2; echo "toinen rivi" >&2',
    # Oletus: paketti pudotetaan, eli timeout katkaisee kokeen koodilla 124.
    "timeout": 'exit 124',
}


def _ohjelma(polku, sisalto):
    if polku.is_symlink() or polku.exists():
        polku.unlink()
    polku.write_text(sisalto if sisalto.startswith("#!") else "#!/bin/bash\n" + sisalto + "\n", encoding="utf-8")
    polku.chmod(0o755)


def _vali(teksti, alku, loppu=None):
    """Rivit alku-lausekkeesta (mukana) loppu-lausekkeeseen (ei mukana)."""
    a = re.search(alku, teksti, re.M)
    if not a:
        raise AssertionError(f"kohtaa {alku} ei ole skriptissa")
    if loppu is None:
        return teksti[a.start():]
    b = re.compile(loppu, re.M).search(teksti, a.end())
    if not b:
        raise AssertionError(f"kohtaa {loppu} ei ole skriptissa")
    return teksti[a.start():b.start()]


@unittest.skipUnless(LINUX, "vaatii Linuxin, bashin ja timeoutin")
class Todennus(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.bin = self.tmp / "bin"
        self.kontti = self.tmp / "kontti"
        self.joukko = self.tmp / "joukko"
        self.joukko.write_text("", encoding="utf-8")
        for kansio, nimet in ((self.bin, ("bash", "sed", "grep", "ls", "tr", "date", "cat", "head", "id")),
                              (self.kontti, ("bash", "sh", "env", "head", "sed"))):
            kansio.mkdir()
            for nimi in nimet:
                (kansio / nimi).symlink_to(shutil.which(nimi))
        _ohjelma(self.bin / "pct", PCT)
        _ohjelma(self.bin / "nft", NFT)
        for nimi, sisalto in OHJELMAT.items():
            _ohjelma(self.kontti / nimi, sisalto)

    def aja(self, skripti, osat, kohde=KOHDE, portti=None, **ymparisto):
        """osat: lista valmiita bash-paloja tai nimia 'todennus' / 'ikkuna'."""
        teksti = (KANSIO / skripti).read_text(encoding="utf-8")
        palat = {
            "todennus": lambda: _vali(teksti, r'^echo "== \d+ todennus"'),
            "ikkuna": lambda: _vali(teksti, r"^IKKUNA_AUKI=1$", r'^echo "== '),
        }
        runko = [
            "set -euo pipefail", f'. "{KANSIO / "yhteiset.sh"}"',
            f"CT=124; IP={IP}; AJOSILTA=testisilta; INTERNET_TESTI={kohde}; IKKUNA=1h; SNAP=testi",
            "SKANNERIT='nikto sqlmap'; JAVA_PAKETTI=default-jre-headless; ZAP_VERSIO=2.17.0; KUIVA=; EPAONNISTUI=",
            _vali(teksti, r"^aloita .*$", r'^echo "== 1 ').split("\n", 1)[1],  # ilman aloita-rivia
            *(palat[o]() if o in palat else o for o in osat),
        ]
        koodi = "\n".join(runko)
        if portti:
            koodi = koodi.replace('"$INTERNET_TESTI" 443', f'"$INTERNET_TESTI" {portti}')
        self.assertNotIn("--aja", koodi)
        ajettava = self.tmp / "osa.sh"
        ajettava.write_text(koodi, encoding="utf-8")
        env = {"PATH": str(self.bin), "KONTTI_BIN": str(self.kontti), "JOUKKO": str(self.joukko),
               "TESTI_IP": IP, "LC_ALL": "C", "HOME": str(self.tmp), "AIVO_KONTIT_DIR": str(self.tmp), **ymparisto}
        for nimi in ("pct", "nft"):
            self.assertEqual(shutil.which(nimi, path=env["PATH"]), str(self.bin / nimi))
        r = subprocess.run([str(self.bin / "bash"), str(ajettava)], env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
        return r.returncode, r.stdout

    def kaatuu(self, tulos, ei_saa_nakya):
        rc, out = tulos
        self.assertNotEqual(rc, 0, out)
        self.assertIn("VIRHE", out)
        self.assertNotIn(ei_saa_nakya, out)
        self.assertNotIn("== valmis", out)

    # ---------- todennus ----------
    def test_todennus_onnistuu(self):
        for s in SKRIPTIT:
            rc, out = self.aja(s, ["todennus"])
            self.assertEqual(rc, 0, out)
            for rivi in ("OK ei internetia", "OK ei sudoa", "== valmis"):
                self.assertIn(rivi, out)

    def test_java_puuttuu_tai_rikki(self):
        (self.kontti / "java").unlink()
        self.kaatuu(self.aja("lisaa-zap.sh", ["todennus"]), "OK ZAP asennettu")
        _ohjelma(self.kontti / "java", 'echo "Error: could not find libjava.so" >&2; exit 1')
        self.kaatuu(self.aja("lisaa-zap.sh", ["todennus"]), "OK ZAP asennettu")

    def test_sudo_loytyy(self):
        _ohjelma(self.kontti / "sudo", "exit 0")
        for s in SKRIPTIT:
            self.kaatuu(self.aja(s, ["todennus"]), "OK ei sudoa")

    def test_sudotarkistus_ei_onnistu(self):
        # lxc-attach voi palauttaa myos koodin 1, joka on sama kuin "ei loytynyt".
        for s in SKRIPTIT:
            for koodi in ("1", "255"):
                self.kaatuu(self.aja(s, ["todennus"], PCT_RIKKI="sudo", PCT_RC=koodi), "OK ei sudoa")

    def test_skannerin_versiota_ei_saada(self):
        _ohjelma(self.kontti / "dpkg", "exit 0")
        self.kaatuu(self.aja("lisaa-skannerit.sh", ["todennus"]), "OK nikto asennettu")
        self.kaatuu(self.aja("lisaa-skannerit.sh", ["todennus"], PCT_RIKKI="dpkg -s nikto"), "OK nikto asennettu")

    def test_tunneliohjelma_loytyy(self):
        _ohjelma(self.kontti / "wg", "exit 0")
        self.kaatuu(self.aja("lisaa-skannerit.sh", ["todennus"]), "OK ei tailscale")

    def test_tunnelitarkistus_ei_onnistu(self):
        for koodi in ("1", "255"):
            self.kaatuu(self.aja("lisaa-skannerit.sh", ["todennus"], PCT_RIKKI="tailscale", PCT_RC=koodi),
                        "OK ei tailscale")

    def test_verkkokoe_ei_onnistu(self):
        for s in SKRIPTIT:
            for koodi in ("1", "255"):
                self.kaatuu(self.aja(s, ["todennus"], PCT_RIKKI=KOHDE, PCT_RC=koodi), "OK ei internetia")

    def test_verkkokokeen_ohjelma_puuttuu(self):
        (self.kontti / "timeout").unlink()
        for s in SKRIPTIT:
            self.kaatuu(self.aja(s, ["todennus"]), "OK ei internetia")

    def test_verkkokoe_reitti_puuttuu_on_estetty(self):
        _ohjelma(self.kontti / "timeout", 'echo "bash: connect: Network is unreachable" >&2; exit 1')
        for s in SKRIPTIT:
            rc, out = self.aja(s, ["todennus"])
            self.assertEqual(rc, 0, out)
            self.assertIn("OK ei internetia", out)

    def test_verkkokoe_oikealla_yhteydella(self):
        (self.kontti / "timeout").unlink()
        (self.kontti / "timeout").symlink_to(shutil.which("timeout"))
        with socket.socket() as palvelin:
            palvelin.bind(("127.0.0.1", 0))
            portti = palvelin.getsockname()[1]
            # Portti varattu mutta ei kuuntele: vastaus on "refused". Pudottava palomuuri ei vastaa niin.
            for s in SKRIPTIT:
                self.kaatuu(self.aja(s, ["todennus"], kohde="127.0.0.1", portti=portti), "OK ei internetia")
            palvelin.listen(8)
            for s in SKRIPTIT:
                rc, out = self.aja(s, ["todennus"], kohde="127.0.0.1", portti=portti)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("VIRHE: internet auki", out)

    # ---------- asennusikkunan sulkeminen ----------
    def test_ikkuna_sulkeutuu(self):
        for s in SKRIPTIT:
            rc, out = self.aja(s, ["ikkuna", "echo jatkuu"])
            self.assertEqual(rc, 0, out)
            self.assertIn("OK asennusikkuna suljettu", out)
            self.assertIn("jatkuu", out)
            self.assertEqual(self.joukko.read_text(encoding="utf-8"), "")

    def test_ikkuna_vanhentunut(self):
        for s in SKRIPTIT:
            self.joukko.write_text(NAAPURI + "\n", encoding="utf-8")
            rc, out = self.aja(s, ["IKKUNA_AUKI=1", "sulje_ikkuna", "echo jatkuu"])
            self.assertEqual(rc, 0, out)
            self.assertRegex(out, r"(?m)^OK asennusikkuna")
            self.assertIn("jatkuu", out)

    def test_ikkunan_poisto_ei_onnistu(self):
        for s in SKRIPTIT:
            for lisa in ({}, {"NFT_LIST_RIKKI": "1"}):
                self.joukko.write_text("", encoding="utf-8")
                rc, out = self.aja(s, ["ikkuna", "echo jatkuu"], NFT_DELETE_RIKKI="1", **lisa)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("VIRHE", out)
                self.assertIn(f"nft delete element inet aivo_ajoverkko asennus {{ {IP} }}", out)
                self.assertNotIn("OK asennusikkuna", out)
                self.assertNotIn("jatkuu", out)

    def test_trap_kertoo_avoimesta_ikkunasta(self):
        for s in SKRIPTIT:
            for lopetus, koodi in (("exit 0", 1), ("exit 7", 7)):
                self.joukko.write_text(IP + "\n", encoding="utf-8")
                rc, out = self.aja(s, ["IKKUNA_AUKI=1", lopetus], NFT_DELETE_RIKKI="1")
                self.assertEqual(rc, koodi, out)
                self.assertIn("VIRHE", out)
                self.assertNotIn("OK asennusikkuna", out)

    def test_signaali_paattaa_ajon_virheeseen(self):
        for s in SKRIPTIT:
            for signaali, koodi in (("HUP", 129), ("INT", 130), ("TERM", 143)):
                self.joukko.write_text(IP + "\n", encoding="utf-8")
                rc, out = self.aja(s, ["SNAP_OTETTU=1", "IKKUNA_AUKI=1", f"kill -{signaali} $$", "echo jatkuu"])
                self.assertEqual(rc, koodi, out)
                self.assertIn("OK asennusikkuna suljettu", out)
                self.assertIn("eristysta ei valttamatta todennettu", out)
                self.assertNotIn("jatkuu", out)

    def test_trap_sulkee_ikkunan_virheessa(self):
        for s in SKRIPTIT:
            self.joukko.write_text(IP + "\n", encoding="utf-8")
            rc, out = self.aja(s, ["SNAP_OTETTU=1", "IKKUNA_AUKI=1", "exit 7"])
            self.assertEqual(rc, 7, out)
            self.assertIn("OK asennusikkuna suljettu", out)
            self.assertIn("eristysta ei valttamatta todennettu", out)

    def test_keskenerainen_paketti_ei_kelpaa(self):
        # dpkg -s onnistuu ja antaa version myos paketille, jonka asennus jai kesken.
        _ohjelma(self.kontti / "dpkg", '[ "$2" = sudo ] && exit 1; '
                 'echo "Status: install ok half-configured"; echo "Version: 1.0"')
        self.kaatuu(self.aja("lisaa-skannerit.sh", ["todennus"]), "OK nikto asennettu")

    # ---------- skriptien yhteinen osa ----------
    def test_tarkistusfunktiot_samat(self):
        osat = [_vali((KANSIO / s).read_text(encoding="utf-8"), r"^# -- tarkistusfunktiot", r"^# -- tarkistusfunktiot loppu")
                for s in SKRIPTIT]
        self.assertEqual(osat[0], osat[1])


# Kopion viereen: oikea kirjasto, josta vaihdetaan vain ne kohdat, jotka vaatisivat Proxmox-isannan.
YHTEISET = r"""
. "$OIKEA_YHTEISET"
aloita() { KUIVA=""; echo "== $1 (testi)"; }
tarkista_olemassa() { echo "OK CT$1 on olemassa (testi)"; }
"""

PCT_KOKO = r"""#!/bin/bash
# tynka-pct koko ajoon: jokainen kutsu kirjataan, kontin komennot ajetaan tynkaohjelmilla
echo "pct $*" >>"$KUTSUT"
case "$1" in
  config) printf 'unprivileged: 1\nonboot: 0\nnet0: name=eth0,bridge=testisilta,firewall=0\n'; exit 0 ;;
  status) echo "status: running"; exit 0 ;;
  listsnapshot|snapshot) exit 0 ;;
  exec) ;;
  *) echo "tynka: kielletty pct $1" >&2; exit 99 ;;
esac
shift 3
PATH=$KONTTI_BIN exec "$@"
"""

NFT_KOKO = r"""#!/bin/bash
# tynka-nft koko ajoon: kirjaa muutokset ja lisaa tauluun nimipalvelinsaannon
[ "$1" = list ] || echo "nft $*" >>"$KUTSUT"
[ "$1 $2" != "list table" ] || echo "ip daddr 198.51.100.53 udp dport 53 accept"
exec "$(dirname "$0")/nft-perus" "$@"
"""

# Kuten oikea apt-get: jos yksikin komennon paketti puuttuu varastosta, mitaan ei asenneta (rc 100).
APT = r"""#!/bin/bash
case "$1" in
  update) exit "${APT_UPDATE_RC:-0}" ;;
  clean) exit 0 ;;
  purge) : >"$ASENNETUT.sudo-poistettu"; exit 0 ;;
  install) shift ;;
  *) echo "tynka: kielletty apt-get $1" >&2; exit 99 ;;
esac
paketit=()
for a in "$@"; do [[ $a == -* ]] || paketit+=("$a"); done
for a in "${paketit[@]}"; do
  if [[ " $VARASTO " != *" $a "* ]]; then echo "E: Unable to locate package $a" >&2; exit 100; fi
done
printf '%s\n' "${paketit[@]}" >>"$ASENNETUT"
"""

DPKG = r"""#!/bin/bash
if [ "$2" = sudo ]; then [ ! -e "$ASENNETUT.sudo-poistettu" ]; exit; fi
while read -r a; do
  if [ "$a" = "$2" ]; then echo "Status: install ok installed"; echo "Version: 1.0"; exit 0; fi
done <"$ASENNETUT"
exit 1
"""


@unittest.skipUnless(LINUX, "vaatii Linuxin, bashin ja timeoutin")
class KokoAjo(unittest.TestCase):
    """lisaa-skannerit.sh alusta loppuun: yksi puuttuva paketti ei saa estaa muita."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.bin, self.kontti = self.tmp / "bin", self.tmp / "kontti"
        self.joukko, self.kutsut, self.asennetut = (self.tmp / n for n in ("joukko", "kutsut", "asennetut"))
        for tiedosto in (self.joukko, self.kutsut, self.asennetut):
            tiedosto.write_text("", encoding="utf-8")
        for kansio, nimet in (
                (self.bin, ("bash", "sed", "grep", "ls", "tr", "date", "cat", "head", "awk", "seq", "sleep", "dirname")),
                (self.kontti, ("bash", "sh", "env", "head", "sed"))):
            kansio.mkdir()
            for nimi in nimet:
                (kansio / nimi).symlink_to(shutil.which(nimi))
        _ohjelma(self.bin / "pct", PCT_KOKO)
        _ohjelma(self.bin / "nft-perus", NFT)
        _ohjelma(self.bin / "nft", NFT_KOKO)
        _ohjelma(self.kontti / "apt-get", APT)
        _ohjelma(self.kontti / "dpkg", DPKG)
        _ohjelma(self.kontti / "ip", 'echo "2: eth0 inet 192.0.2.10/24"')
        _ohjelma(self.kontti / "timeout", "exit 124")
        self.skripti = self.tmp / "lisaa-skannerit.sh"
        shutil.copyfile(KANSIO / "lisaa-skannerit.sh", self.skripti)
        (self.tmp / "yhteiset.sh").write_text(YHTEISET, encoding="utf-8")

    def aja(self, skannerit, varasto, **ymparisto):
        env = {"PATH": str(self.bin), "KONTTI_BIN": str(self.kontti), "JOUKKO": str(self.joukko),
               "KUTSUT": str(self.kutsut), "ASENNETUT": str(self.asennetut), "VARASTO": varasto,
               "OIKEA_YHTEISET": str(KANSIO / "yhteiset.sh"), "TESTI_IP": IP, "LC_ALL": "C",
               "HOME": str(self.tmp), "AIVO_KONTIT_DIR": str(self.tmp), "AJOSILTA": "testisilta",
               "AJO_IP": IP + "/24", "NIMIPALVELIN": "198.51.100.53", "INTERNET_TESTI": KOHDE, **ymparisto}
        if skannerit is not None:
            env["SKANNERIT"] = skannerit
        for nimi in ("pct", "nft"):
            self.assertEqual(shutil.which(nimi, path=env["PATH"]), str(self.bin / nimi))
        r = subprocess.run([str(self.bin / "bash"), str(self.skripti), "--ajo", "128", "--kuiva"], env=env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=60)
        # Ikkuna avattiin ja se on kiinni jokaisen ajon jalkeen.
        kutsut = self.kutsut.read_text(encoding="utf-8")
        self.assertIn("nft add element", kutsut, r.stdout)
        self.assertIn("nft delete element", kutsut, r.stdout)
        self.assertEqual(self.joukko.read_text(encoding="utf-8"), "", r.stdout)
        self.assertIn("OK asennusikkuna suljettu", r.stdout)
        return r.returncode, r.stdout

    def asentuneet(self):
        return self.asennetut.read_text(encoding="utf-8").split()

    def osittainen(self, skannerit, varasto, asentuu, puuttuu):
        rc, out = self.aja(skannerit, varasto)
        self.assertEqual(self.asentuneet(), asentuu, out)
        self.assertEqual(rc, 1, out)
        self.assertIn("Asentuneet paketit: " + (" ".join(asentuu) or "(ei yhtaan)") + "\n", out)
        self.assertIn("Puuttuvat paketit: " + " ".join(puuttuu) + "\n", out)
        # Sudon poisto ja koko eristystodennus ajettiin puuttuvasta paketista huolimatta.
        self.assertTrue(Path(f"{self.asennetut}.sudo-poistettu").exists(), out)
        for rivi in ("OK ei tailscale", "OK ei internetia", "OK ei sudoa"):
            self.assertIn(rivi, out)
        for p in puuttuu:
            self.assertNotIn(f"OK {p} asennettu", out)
        self.assertNotIn("== valmis", out)
        self.assertNotIn("eristysta ei valttamatta todennettu", out)
        viimeinen = out.splitlines()[-1]
        self.assertTrue(viimeinen.startswith("VIRHE: "), out)
        self.assertIn("pct rollback 128 ennen-skannerit-", viimeinen)

    def test_kaikki_asentuvat(self):
        rc, out = self.aja("yksi kaksi", "yksi kaksi")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.asentuneet(), ["yksi", "kaksi"])
        self.assertIn("Asentuneet paketit: yksi kaksi\n", out)
        self.assertIn("Puuttuvat paketit: (ei yhtaan)\n", out)
        self.assertIn("== valmis", out.splitlines()[-1])

    def test_oletuslista_debian_13(self):
        rc, out = self.aja(None, "sqlmap")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.asentuneet(), ["sqlmap"])

    def test_ensimmainen_puuttuu(self):
        self.osittainen("nikto sqlmap", "sqlmap", ["sqlmap"], ["nikto"])

    def test_viimeinen_puuttuu(self):
        self.osittainen("sqlmap nikto", "sqlmap", ["sqlmap"], ["nikto"])

    def test_kaikki_puuttuvat(self):
        self.osittainen("nikto toinen", "sqlmap", [], ["nikto", "toinen"])

    def test_eristystodennus_kaatuu_puuttuvan_jalkeen(self):
        _ohjelma(self.kontti / "timeout", "exit 0")  # yhteys syntyy: internet on auki
        rc, out = self.aja("nikto sqlmap", "sqlmap")
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.asentuneet(), ["sqlmap"], out)
        self.assertIn("paketin nikto asennus epaonnistui (rc=100)", out)
        self.assertIn("VIRHE: internet auki", out)
        self.assertIn("eristysta ei valttamatta todennettu", out)
        for rivi in ("OK ei internetia", "Eristys on todennettu", "== valmis"):
            self.assertNotIn(rivi, out)

    def test_paivitys_epaonnistuu_keskeyttaa(self):
        rc, out = self.aja("sqlmap", "sqlmap", APT_UPDATE_RC="100")
        self.assertEqual(rc, 100, out)
        self.assertEqual(self.asentuneet(), [])
        self.assertNotIn("apt-get install", self.kutsut.read_text(encoding="utf-8"))
        self.assertNotIn("== valmis", out)


if __name__ == "__main__":
    unittest.main()
