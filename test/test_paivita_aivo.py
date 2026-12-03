"""isanta/paivita-aivo.sh: hiekkalaatikko. Lahde on paikallinen git-repo (origin), koodihakemisto sen klooni, systemctl ja
runuser ovat tynkia (PATH). Ei verkkoa, ei oikeaa systemd:ta, ei rootia. Data on keksittya. Vain Linux (bash, git, flock)."""
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

JUURI = Path(__file__).resolve().parent.parent
SKRIPTI = JUURI / "isanta" / "paivita-aivo.sh"
LINUX = sys.platform.startswith("linux") and shutil.which("bash") and shutil.which("git") and shutil.which("flock")
EPA = "EP" + chr(0xC4) + "ONNISTUI"
SALAINEN = "keksittyarvo123"

# Tynka-systemctl: tila SIM-hakemiston tiedostoista. Kirjaa restartit. restart-vika-X: restart epaonnistuu aina,
# restart-vika1-X: vain ensimmaisella kerralla.
SYSTEMCTL = r'''#!/usr/bin/env bash
echo "$*" >> "$SIM/systemctl.log"
case "$1" in
  show)
    p=$3; u=${5:-}
    case "$p" in
      LoadState) cat "$SIM/loadstate-$u" 2>/dev/null || echo loaded ;;
      User) cat "$SIM/user-$u" 2>/dev/null || echo aivo ;;
      Environment) echo "AIVO_YKSITYINEN_DATA=/srv/@SAL@ AIVO_OPENROUTER_MALLIT=@SAL@ MUU=x" ;;
      EnvironmentFiles) echo "/etc/aivo/@SAL@.env (ignore_errors=no)" ;;
      ExecStart) echo "{ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 -m aivo.chat --tausta-jono /var/@SAL@ --portti=8780 ; ignore_errors=no }" ;;
    esac ;;
  is-active) cat "$SIM/active-$2" 2>/dev/null || { [ "$2" = aivo-agentit ] && echo inactive || echo active; } ;;
  restart)
    echo "$2" >> "$SIM/restart.log"
    [ -f "$SIM/restart-vika-$2" ] && exit 1
    [ -f "$SIM/restart-vika1-$2" ] && { rm -f "$SIM/restart-vika1-$2"; exit 1; }
    exit 0 ;;
esac
exit 0
'''
# Tynka-runuser: kirjaa kutsun ja ajaa komennon ilman kayttajan vaihtoa.
RUNUSER = r'''#!/usr/bin/env bash
echo "$*" >> "$SIM/runuser.log"
[ "$1" = "-u" ] && shift 2 && [ "$1" = "--" ] && shift
exec "$@"
'''
# Keksitty aivo.tarkista_asennus: tulos riippuu kloonin tiedostosta aivo/TILA (commitkohtainen) ja SIM/vika_aina-tiedostosta.
TARKISTA = r'''import pathlib, sys
SIM = pathlib.Path("@SIM@")
with open(SIM / "tarkistus.log", "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
tila = (pathlib.Path(__file__).parent / "TILA").read_text().strip()
rc = 0
print("OK   commit: " + sys.argv[1][:12])
print("OK   syvenna aivo-chat: jono /var/@SAL@, kayttaja aivo")
if tila == "kaatuu":
    raise ImportError("keksitty")
if (SIM / "vika_aina").exists():
    print("VIKA syvenna aivo-chat: chatilla ei ole /var/x-asetusta")
    rc = 1
if tila == "vika":
    print("VIKA terve /terve: HTTP 500")
    rc = 1
sys.exit(rc)
'''
KOEKIRJAUS = r'''import pathlib, sys
with open(pathlib.Path("@SIM@") / "koekirjaus.log", "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
print("OK       asennus: commit")
sys.exit(int((pathlib.Path("@SIM@") / "koekirjaus-rc").read_text()) if (pathlib.Path("@SIM@") / "koekirjaus-rc").exists() else 0)
'''
# Keksitty #505:n koekirjaus: lisaksi agentit_aliprosessina, joka kirjaa ymparistonsa nimet ja argumentit ja tulostaa
# SIM/agentit-ulos-tiedoston rivit (oletus: OK ja kulukirjanpito OHITETTU). Paluuarvo SIM/agentit-rc-tiedostosta.
KOEKIRJAUS_505 = r'''import os, pathlib, sys
SIM = pathlib.Path("@SIM@")


def agentit_aliprosessina():
    with open(SIM / "agentit.log", "a") as f:
        f.write("argv=%s env=%s\n" % (" ".join(sys.argv[1:]), ",".join(sorted(os.environ))))
    ulos = SIM / "agentit-ulos"
    print(ulos.read_text() if ulos.exists() else
          "OK       agentit: tarkista\nOHITETTU agentit: kulukirjanpito vain palvelun liitoksilla", end="")
    return int((SIM / "agentit-rc").read_text()) if (SIM / "agentit-rc").exists() else 0


if __name__ == "__main__":
    with open(SIM / "koekirjaus.log", "a") as f:
        f.write(" ".join(sys.argv[1:]) + "\n")
    print("OK       asennus: commit")
    print("OHITETTU agentit: eri kayttaja kuin agenttipalvelulla")
    sys.exit(int((SIM / "koekirjaus-rc").read_text()) if (SIM / "koekirjaus-rc").exists() else 0)
'''
def _agentti_kayttaja():
    """Olemassa oleva ei-root-kayttaja (getent); tynka-runuser ei vaihda kayttajaa.

    Rootina ajettaessa oma kayttaja olisi root, jonka paivita-aivo.sh ohittaa oikein ("ei ajeta rootina"),
    joten silloin kaytetaan kayttajaa nobody. Jos sitakaan ei ole, palautetaan None ja testit ohitetaan.
    """
    if os.getuid() != 0:
        return pwd.getpwuid(os.getuid()).pw_name
    try:
        return pwd.getpwnam("nobody").pw_name
    except KeyError:
        return None


AGENTTI = _agentti_kayttaja()
EI_AGENTTIA = "rootina ajettaessa tarvitaan ei-root-kayttaja nobody, jota ei ole"
OHITUS_505 = "agenttiosa ohitettu (aivo.koekirjaus ilman agentit_aliprosessina, PR #505)"


def aja(*arg, cwd=None, env=None):
    return subprocess.run(arg, cwd=cwd, env=env, capture_output=True, text=True)


@unittest.skipUnless(LINUX, "vain Linux, bash, git ja flock")
class PaivitaAivoTesti(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="paivita-aivo-testi-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.sim = self.tmp / "sim"; (self.sim / "bin").mkdir(parents=True)
        for nimi, sisalto in (("systemctl", SYSTEMCTL.replace("@SAL@", SALAINEN)), ("runuser", RUNUSER)):
            (self.sim / "bin" / nimi).write_text(sisalto); (self.sim / "bin" / nimi).chmod(0o755)
        global TARKISTA
        TARKISTA = TARKISTA.replace("@SAL@", SALAINEN)
        self.origin = self.tmp / "origin"; self.origin.mkdir()
        self.git("init", "-q", "-b", "main", cwd=self.origin)
        self.v1 = self.commit({"aivo/__init__.py": "", "aivo/TILA": "ok\n", "aivo/chat.py": "V = 1\n",
                               "aivo/tarkista_asennus.py": TARKISTA.replace("@SIM@", str(self.sim))}, "aivo: v1")
        self.koodi = self.tmp / "opt" / "agentti-pohja"
        self.git("clone", "-q", str(self.origin), str(self.koodi), cwd=self.tmp)
        self.loki = self.tmp / "paivita-aivo.log"

    def git(self, *arg, cwd):
        p = aja("git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *arg, cwd=cwd)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def commit(self, tiedostot, viesti, repo=None):
        repo = repo or self.origin
        for polku, sisalto in tiedostot.items():
            (repo / polku).parent.mkdir(parents=True, exist_ok=True)
            (repo / polku).write_text(sisalto)
        self.git("add", "-A", cwd=repo)
        self.git("commit", "-q", "-m", viesti, cwd=repo)
        return self.git("rev-parse", "HEAD", cwd=repo)

    def v2(self, tila="ok", koekirjaus=True, k505=False):
        t = {"aivo/chat.py": "V = 2\n", "aivo/TILA": tila + "\n"}
        if koekirjaus:
            t["aivo/koekirjaus.py"] = (KOEKIRJAUS_505 if k505 else KOEKIRJAUS).replace("@SIM@", str(self.sim))
        return self.commit(t, "aivo: v2 (#999)")

    def ajo(self, *arg):
        env = dict(os.environ, SIM=str(self.sim), PATH="%s:%s" % (self.sim / "bin", os.environ.get("PATH", "")),
                   PAIVITA_AIVO_KOODI=str(self.koodi), PAIVITA_AIVO_LOKI=str(self.loki),
                   PAIVITA_AIVO_LUKKO=str(self.tmp / "lukko"), PAIVITA_AIVO_SALLI_EI_ROOT="1", PAIVITA_AIVO_ODOTA_S="0",
                   PAIVITA_AIVO_PYTHON=sys.executable)
        p = aja("bash", str(SKRIPTI), *arg, env=env)
        self.assertNotIn(SALAINEN, p.stdout + p.stderr)
        if self.loki.exists():
            self.assertNotIn(SALAINEN, self.loki.read_text())
        return p

    def head(self):
        return self.git("rev-parse", "HEAD", cwd=self.koodi)

    def lue(self, nimi):
        p = self.sim / nimi
        return p.read_text() if p.exists() else ""

    def loppurivi(self, p):
        return p.stdout.strip().splitlines()[-1]

    # ---- kuivaharjoitus ja esitarkistukset ---------------------------------------------------------------------
    def test_kuivaharjoitus_ei_muuta_mitaan(self):
        v2 = self.v2()
        p = self.ajo()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.head(), self.v1)
        self.assertEqual(self.lue("restart.log"), "")
        self.assertEqual(self.lue("koekirjaus.log"), "")
        self.assertEqual(self.loppurivi(p), "OK: kuivaharjoitus %s -> %s, mitaan ei muutettu" % (self.v1[:7], v2[:7]))
        self.assertIn("pct snapshot 122 ennen-%s" % v2[:7], p.stdout)
        self.assertIn("aivo: v2 (#999)", p.stdout)                       # log VANHA..UUSI -- aivo/
        self.assertIn("AIVO_OPENROUTER_MALLIT AIVO_YKSITYINEN_DATA", p.stdout)   # nimet, ei arvoja
        self.assertIn("EnvironmentFile-riveja 1 kpl", p.stdout)
        self.assertIn("--portti --tausta-jono", p.stdout)
        self.assertIn("tarkistus ennen (VANHA): paluu=0", p.stdout)
        self.assertIn("%s --koodi %s" % (self.v1, self.koodi), self.lue("tarkistus.log"))
        self.assertIn("-u aivo -- env -i", self.lue("runuser.log"))

    def test_likainen_puu_estaa(self):
        self.v2()
        (self.koodi / "aivo" / "chat.py").write_text("paikallinen muutos\n")
        p = self.ajo()
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertTrue(self.loppurivi(p).startswith(EPA + ": koodihakemistossa on paikallisia muutoksia"))
        self.assertEqual(self.head(), self.v1)
        self.assertNotEqual(aja("git", "-C", str(self.koodi), "rev-parse", "-q", "--verify", "FETCH_HEAD").returncode, 0)

    def test_ei_fast_forward_estaa(self):
        self.v2()
        oma = self.commit({"aivo/oma.py": "x = 1\n"}, "paikallinen commit", repo=self.koodi)
        p = self.ajo("--aja", "--snapshot-otettu", "ennen-x")
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertIn("vain fast-forward", self.loppurivi(p))
        self.assertEqual(self.head(), oma)
        self.assertEqual(self.lue("restart.log"), "")

    def test_aja_ilman_snapshotia_estaa(self):
        self.v2()
        p = self.ajo("--aja")
        self.assertEqual(p.returncode, 2)
        self.assertIn("--snapshot-otettu", self.loppurivi(p))
        self.assertEqual(self.head(), self.v1)
        self.assertEqual(self.lue("systemctl.log"), "")
        self.assertEqual(self.ajo("--aja", "--snapshot-otettu", "huono nimi;x").returncode, 2)

    def test_palvelukayttaja_puuttuu_estaa(self):
        self.v2()
        (self.sim / "user-aivo-chat").write_text("")
        p = self.ajo()
        self.assertEqual(p.returncode, 2)
        self.assertIn("User= puuttuu", self.loppurivi(p))

    def test_ajan_tasalla(self):
        p = self.ajo("--aja", "--snapshot-otettu", "ennen-x")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self.loppurivi(p), "OK: ajan tasalla %s, ei muutoksia" % self.v1[:7])
        self.assertEqual(self.lue("restart.log"), "")

    # ---- --aja ---------------------------------------------------------------------------------------------------
    def test_onnistuminen_agentit_ei_asennettu(self):
        v2 = self.v2()
        p = self.ajo("--aja", "--snapshot-otettu", "ennen-" + v2[:7])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.head(), v2)
        self.assertEqual(self.lue("restart.log"), "aivo-chat\n")
        self.assertIn("aivo-agentit ei ole aktiivinen: ohitetaan", p.stdout)
        self.assertIn(v2 + " --koodi", self.lue("tarkistus.log"))
        self.assertIn("--commit %s --koodi %s" % (v2, self.koodi), self.lue("koekirjaus.log"))
        self.assertEqual(self.loppurivi(p), "OK: %s -> %s, tarkistus paluu=0, koekirjaus paluu=0, %s"
                         % (self.v1[:7], v2[:7], OHITUS_505))
        self.assertIn("git -C %s checkout --detach %s && systemctl restart aivo-chat" % (self.koodi, self.v1[:7]), p.stdout)
        loki = self.loki.read_text()
        self.assertIn("snapshot (Tonyn ilmoittama): ennen-" + v2[:7], loki)
        self.assertIn("OK: %s -> %s" % (self.v1[:7], v2[:7]), loki)

    def test_onnistuminen_agentit_aktiivinen(self):
        v2 = self.v2()
        (self.sim / "active-aivo-agentit").write_text("active\n")
        p = self.ajo("--aja", "--snapshot-otettu", "ennen-" + v2[:7])
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertEqual(self.lue("restart.log"), "aivo-chat\naivo-agentit\n")
        self.assertIn("systemctl restart aivo-chat && systemctl restart aivo-agentit", p.stdout)

    def test_koekirjaus_puuttuu_ja_vika_ei_kaynnista_paluuta(self):
        v2 = self.v2(koekirjaus=False)
        p = self.ajo("--aja", "--snapshot-otettu", "s1")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("koekirjaus ohitettu (aivo.koekirjaus puuttuu), agenttiosa ohitettu (aivo.koekirjaus puuttuu)",
                      self.loppurivi(p))
        self.assertIn("HUOM: snapshotin nimessa ei ole", p.stdout)
        self.assertEqual(self.head(), v2)

    def test_koekirjauksen_vika_kirjataan_ilman_paluuta(self):
        v2 = self.v2()
        (self.sim / "koekirjaus-rc").write_text("1")
        p = self.ajo("--aja", "--snapshot-otettu", "s1")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertTrue(self.loppurivi(p).endswith("tarkistus paluu=0, koekirjaus paluu=1, " + OHITUS_505))
        self.assertEqual(self.head(), v2)

    def test_tarkistus_epaonnistuu_paluu_vanhaan(self):
        self.v2(tila="vika")
        p = self.ajo("--aja", "--snapshot-otettu", "s1")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(self.head(), self.v1)
        self.assertNotEqual(aja("git", "-C", str(self.koodi), "symbolic-ref", "-q", "HEAD").returncode, 0)   # detached
        self.assertEqual(self.lue("restart.log"), "aivo-chat\naivo-chat\n")
        self.assertEqual(self.loppurivi(p), "%s: tarkistus paluu=1; palautettu VANHAan %s" % (EPA, self.v1[:7]))
        self.assertIn("uudet VIKA: terve;", p.stdout)
        self.assertEqual(self.lue("koekirjaus.log"), "")

    def test_sama_vika_ennen_ja_jalkeen_ei_paluuta(self):
        v2 = self.v2()
        (self.sim / "vika_aina").write_text("1")
        p = self.ajo("--aja", "--snapshot-otettu", "s1")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertEqual(self.head(), v2)
        self.assertIn("VIKA: syvenna aivo-chat;", p.stdout)
        self.assertIn("samat viat kuin ennen", p.stdout)
        self.assertIn("tarkistus paluu=1", self.loppurivi(p))

    def test_uusi_vika_vanhan_lisaksi_paluu(self):
        self.v2(tila="vika")
        (self.sim / "vika_aina").write_text("1")
        p = self.ajo("--aja", "--snapshot-otettu", "s1")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertEqual(self.head(), self.v1)

    def test_uudelleenkaynnistys_epaonnistuu_paluu(self):
        self.v2()
        (self.sim / "restart-vika1-aivo-chat").write_text("1")
        p = self.ajo("--aja", "--snapshot-otettu", "s1")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertEqual(self.head(), self.v1)
        self.assertEqual(self.loppurivi(p), "%s: aivo-chat uudelleen; palautettu VANHAan %s" % (EPA, self.v1[:7]))
        self.assertEqual(self.lue("tarkistus.log").count("\n"), 1)        # vain tarkistus ennen

    def test_palvelu_ei_active_paluu(self):
        self.v2()
        (self.sim / "active-aivo-chat").write_text("failed\n")
        p = self.ajo("--aja", "--snapshot-otettu", "s1")
        self.assertEqual(p.returncode, 3, p.stdout)                       # myos paluun jalkeen failed -> 3
        self.assertEqual(self.head(), self.v1)
        self.assertIn("PALUU VANHAan %s EPAONNISTUI" % self.v1[:7], self.loppurivi(p))
        self.assertIn("peruutus koko kontille (isannalla): pct stop 122 && pct rollback 122 s1", p.stdout)

    def test_paluu_epaonnistuu_koodi_3(self):
        self.v2()
        (self.sim / "restart-vika-aivo-chat").write_text("1")
        p = self.ajo("--aja", "--snapshot-otettu", "s1")
        self.assertEqual(p.returncode, 3, p.stdout)
        self.assertTrue(self.loppurivi(p).startswith(EPA + ": aivo-chat uudelleen; PALUU VANHAan"))
        self.assertEqual(self.head(), self.v1)                            # koodi palautui, palvelu ei

    def test_tarkistus_kaatuu_ilman_vika_riveja_vaikka_vika_ennen(self):
        self.v2(tila="kaatuu")
        (self.sim / "vika_aina").write_text("1")
        p = self.ajo("--aja", "--snapshot-otettu", "s1")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertEqual(self.head(), self.v1)

    def test_tarkistuksen_syyt_eivat_tulostu(self):
        v2 = self.v2()
        p = self.ajo("--aja", "--snapshot-otettu", "s1")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("\nOK syvenna aivo-chat\n", p.stdout)               # vain tila ja nimi; arvo tarkistettu ajo():ssa

    def test_valitsinvirheet_antavat_loppurivin(self):
        self.v2()
        for arg in (("--snapshot-otettu", "--aja"), ("--tuntematon",), ("--aja", "--snapshot-otettu", "s1", "--tarkistus-arg")):
            p = self.ajo(*arg)
            self.assertEqual(p.returncode, 2, arg)
            self.assertTrue(self.loppurivi(p).startswith(EPA + ":"), arg)
        self.assertEqual(self.head(), self.v1)
        self.assertEqual(self.lue("restart.log"), "")

    def test_tarkistus_arg_valitetaan(self):
        v2 = self.v2()
        p = self.ajo("--aja", "--snapshot-otettu", "s1", "--tarkistus-arg", "--ohita-taustaajo")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("%s --koodi %s --ohita-taustaajo" % (v2, self.koodi), self.lue("tarkistus.log"))

    # ---- koekirjauksen agenttiosa aivo-agentit-palvelun kayttajana ------------------------------------------------
    @unittest.skipIf(AGENTTI is None, EI_AGENTTIA)
    def test_agenttiosa_palvelun_kayttajana_ei_rootina(self):
        v2 = self.v2(k505=True)
        (self.sim / "user-aivo-agentit").write_text(AGENTTI + "\n")
        p = self.ajo("--aja", "--snapshot-otettu", "s1")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(self.loppurivi(p).endswith(
            "koekirjaus paluu=0, agenttiosa paluu=0 (agentit: OK 1, VIKA 0, OHITETTU 1)"), self.loppurivi(p))
        runuser = self.lue("runuser.log").splitlines()
        chat = [r for r in runuser if "-m aivo.koekirjaus" in r]
        agentit = [r for r in runuser if "agentit_aliprosessina" in r]
        # Chatin kirjaus yha chatin kayttajana, agenttiosa agenttipalvelun kayttajana samalla puhtaalla ymparistolla.
        self.assertEqual(len(chat), 1, runuser)
        self.assertTrue(chat[0].startswith("-u aivo -- env -i HOME=/nonexistent "), chat[0])
        self.assertEqual(len(agentit), 1, runuser)
        self.assertTrue(agentit[0].startswith("-u %s -- env -i HOME=/nonexistent PATH=" % AGENTTI), agentit[0])
        self.assertIn("LC_ALL=C.UTF-8 timeout -k 5 60 %s -I -B -c " % sys.executable, agentit[0])
        self.assertTrue(agentit[0].endswith(" " + str(self.koodi)), agentit[0])
        self.assertFalse([r for r in runuser if r.startswith("-u root ")], runuser)
        # Jokainen Aivon python-ajo (tarkistus 2, koekirjaus 1, agenttiosa 1) kulki runuserin kautta: root ei aja koodia.
        ajot = sum(self.lue(n).count("\n") for n in ("tarkistus.log", "koekirjaus.log", "agentit.log"))
        self.assertEqual(ajot, 4)
        self.assertEqual(len([r for r in runuser if sys.executable in r]), 4, runuser)
        loki = self.lue("agentit.log")
        self.assertIn("argv=%s env=" % self.koodi, loki)
        self.assertNotIn("SIM", loki.split("env=", 1)[1])                    # env -i: rootin muuttujat eivat periydy
        # Info-rivi vastaa todellista komentoa; agentit-rivit nakyvat tulosteessa ja lokissa.
        self.assertIn("koekirjaus (agenttiosa): runuser -u %s -- timeout 60s %s -I -B -c" % (AGENTTI, sys.executable),
                      p.stdout)
        for rivi in ("OK       agentit: tarkista", "OHITETTU agentit: kulukirjanpito vain palvelun liitoksilla"):
            self.assertIn(rivi, p.stdout)
            self.assertIn(rivi, self.loki.read_text())
        self.assertEqual(self.head(), v2)

    def test_agenttiosa_ohitetaan_syineen_eika_rootina(self):
        tapaukset = (("root", None, "aivo-agentit ajetaan rootina, ei ajeta rootina"),
                     ("", None, "aivo-agentit: User= puuttuu, ei ajeta rootina"),
                     ("aivo", None, "sama kayttaja kuin aivo-chat, sisaltyy koekirjaukseen"),
                     ("ei-ole-tallaista-kayttajaa-x", None, "kayttajaa ei-ole-tallaista-kayttajaa-x ei ole"),
                     (AGENTTI or "nobody", "not-found", "aivo-agentit ei ole asennettu"))
        v2 = self.v2(k505=True)
        for kayttaja, load, syy in tapaukset:
            with self.subTest(syy=syy):
                self.git("checkout", "-q", "--detach", self.v1, cwd=self.koodi)
                for n in ("runuser.log", "agentit.log", "loadstate-aivo-agentit"):
                    (self.sim / n).unlink(missing_ok=True)
                (self.sim / "user-aivo-agentit").write_text(kayttaja + "\n")
                if load:
                    (self.sim / "loadstate-aivo-agentit").write_text(load + "\n")
                p = self.ajo("--aja", "--snapshot-otettu", "s1")
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
                self.assertEqual(self.head(), v2)
                self.assertTrue(self.loppurivi(p).endswith("koekirjaus paluu=0, agenttiosa ohitettu (%s)" % syy),
                                self.loppurivi(p))
                self.assertEqual(self.lue("agentit.log"), "")
                self.assertNotIn("-u root ", self.lue("runuser.log"))

    @unittest.skipIf(AGENTTI is None, EI_AGENTTIA)
    def test_agenttiosan_kaatuminen_ja_outo_tuloste_vika_ilman_tulostetta(self):
        self.v2(k505=True)
        (self.sim / "user-aivo-agentit").write_text(AGENTTI + "\n")
        (self.sim / "agentit-ulos").write_text("OK       agentit: tarkista\nsyy /etc/x=%s\n" % SALAINEN)
        (self.sim / "agentit-rc").write_text("3")
        p = self.ajo("--aja", "--snapshot-otettu", "s1")                   # ajo() tarkistaa, ettei arvo vuoda
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertTrue(self.loppurivi(p).endswith("agenttiosa paluu=3 (agentit: OK 1, VIKA 1, OHITETTU 0)"),
                        self.loppurivi(p))
        self.assertIn("VIKA     agentit: tulkitsematon rivi", p.stdout)


if __name__ == "__main__":
    unittest.main()
