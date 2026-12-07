"""isanta/tyokalukirjasto/kayttoonotto.sh: oikea lataaja ja oikea git, korvikkeina systemctl, runuser, useradd, install."""
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

JUURI = Path(__file__).resolve().parent.parent
SKRIPTI = JUURI / "isanta" / "tyokalukirjasto" / "kayttoonotto.sh"
sys.path.insert(0, str(JUURI / "isanta" / "tyokalukirjasto"))
import eristyskoe  # noqa: E402

# systemctl start ajaa oikean lataajan; koeyksikon paluuarvo on KOE_RC. Kuten systemd: muu kuin oneshot palaa heti arvolla 0,
# kesken olevalla kokeella ei ole paattymisaikaa. KOE_NAYTA korvaa show-rivin (avain=arvo).
SYSTEMCTL = r'''#!/usr/bin/env bash
echo "$*" >> "$TK_JUURI/systemctl.log"
A=$TK_JUURI/var/lib/aivo-tyokaluajo
U=$TK_JUURI/run/systemd/system/aivo-tyokalu-koe.service
if [ "$1 ${!#}" = "show aivo-tyokalu-koe.service" ]; then
  tyyppi=$(sed -n 's/^Type=//p' "$U"); koodi=1; aika=12345; tulos=success; rc=${KOE_RC:-0}
  [ "$rc" = 0 ] || tulos=exit-code
  [ "$tyyppi" = oneshot ] || { koodi=0; aika=0; tulos=success; rc=0; }
  printf '%s\n' "Type=$tyyppi" "Result=$tulos" "ExecMainCode=$koodi" "ExecMainStatus=$rc" "ExecMainExitTimestampMonotonic=$aika" \
    | { if [ -n "${KOE_NAYTA:-}" ]; then sed "s/^${KOE_NAYTA%%=*}=.*/$KOE_NAYTA/"; else cat; fi; }
  exit "${SHOW_RC:-0}"
fi
case "$1 $2" in
  "start aivo-tyokalu-koe.service") grep -q '^ExecStart=.*eristyskoe.py$' "$U" || exit 9
      grep -qx 'RemainAfterExit=yes' "$U" || exit 9
      grep -qx 'Type=oneshot' "$U" || exit 0
      exit "${KOE_RC:-0}" ;;
  "start aivo-tyokalu-ajo.service") K=$TK_JUURI/kuittaus-ro
      chmod 0755 "$K"; rm -f "$K/kuittaukset"; cp "$TK_JUURI/etc/aivo-tyokalu/kuittaukset" "$K/"; chmod 0444 "$K/kuittaukset"; chmod 0555 "$K"
      cd "$TK_KOODI" && python3 -m aivo.tyokalukirjasto aja --tyokalu csv_yhteenveto \
      --syote-tiedosto "$A/syote.json" --tyokansio "$A/tyo" --tuloskansio "$A/tulos" \
      --kirjasto "$TK_JUURI/var/lib/aivo-tyokalukirjasto" --kuittaus "$TK_JUURI/kuittaus-ro/kuittaukset" >/dev/null 2>&1
      rc=$?; echo $rc > "$TK_JUURI/rc"; [ $rc = 0 ] ;;
  "show -p") cat "$TK_JUURI/rc" ;;
esac
'''
# runuser -u K -- env -i PATH=.. PYTHON..=1 KOMENTO...; kuittaus kopioidaan kansioon, johon ajaja ei voi kirjoittaa.
RUNUSER = r'''#!/usr/bin/env bash
shift 3
args=(); K=$TK_JUURI/kuittaus-ro
for a in "$@"; do
  case "$a" in "$TK_JUURI"/etc/aivo-tyokalu/*)
    chmod 0755 "$K" 2>/dev/null; rm -f "$K/kuittaukset"; mkdir -p "$K"; cp "$a" "$K/kuittaukset"; chmod 0444 "$K/kuittaukset"; chmod 0555 "$K"
    a=$K/kuittaukset ;;
  /usr/bin/python3) a=python3 ;;
  PATH=*) a="PATH=$PATH" ;; esac
  args+=("$a")
done
exec "${args[@]}"
'''
TYOKALU = '''from csv import DictReader
from statistics import mean

def aja(syote, tyokansio):
    with open(syote["tiedosto"], newline="", encoding="utf-8") as f:
        r = list(DictReader(f))
    luvut = [float(x["pisteet"]) for x in r if x["pisteet"]]
    return {"sarakkeet": list(r[0].keys()), "rivimaara": len(r), "numerosarakkeet": {"pisteet": {
        "min": min(luvut), "max": max(luvut), "keskiarvo": mean(luvut), "tyhjia": len(r) - len(luvut)}}}
'''
# pct listsnapshot 122
LISTA = ("`-> vanha                       2026-12-01 10:00:00     ennen-kuvauksessa\n"
         " `-> ennen-x                    2026-12-07 08:00:00     no-description\n"
         "  `-> current                                            You are here!\n")
MAARITTELY = '{"nimi": "csv_yhteenveto", "kuvaus": "k", "syotteet": {"tiedosto": {"tyyppi": "polku", "pakollinen": true}}}'


@unittest.skipUnless(sys.platform.startswith("linux"), "vain Linux (kontti 122)")
@unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "korvikkeet olettavat tavallisen kayttajan")
class Kayttoonotto(unittest.TestCase):
    def setUp(self):
        self.t = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(self.siivoa)
        self.j = self.t / "juuri"
        for k in ("var/lib", "etc", "run"):
            (self.j / k).mkdir(parents=True)
        bin_ = self.t / "bin"
        bin_.mkdir()
        install = ('#!/usr/bin/env bash\na=()\nwhile [ $# -gt 0 ]; do case "$1" in -o|-g) shift ;; *) a+=("$1") ;; esac; shift; done\n'
                   'PATH=/usr/bin:/bin exec install "${a[@]}"\n')
        for nimi, sisalto in (("systemctl", SYSTEMCTL), ("runuser", RUNUSER), ("install", install),
                              ("useradd", '#!/bin/sh\necho "$@" > "$TK_JUURI/useradd.log"\n')):
            (bin_ / nimi).write_text(sisalto)
            (bin_ / nimi).chmod(0o755)
        self.ymp = dict(os.environ, PATH="%s:%s" % (bin_, os.environ["PATH"]), TK_JUURI=str(self.j), TK_KOODI=str(JUURI))
        self.repo = self.t / "repo"
        (self.repo / "tyokalut/csv_yhteenveto").mkdir(parents=True)
        (self.repo / "tyokalut/csv_yhteenveto/tyokalu.py").write_text(TYOKALU)
        (self.repo / "tyokalut/csv_yhteenveto/tyokalu.json").write_text(MAARITTELY)
        self.git("init", "-q", "-b", "main")
        self.git("add", ".")
        self.git("-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-q", "-m", "x")
        self.sha = self.git("rev-parse", "HEAD").strip()
        self.bundle = str(self.t / "k.bundle")
        self.git("bundle", "create", "-q", self.bundle, "main")

    def siivoa(self):
        for juuri, _, _ in os.walk(self.t):
            os.chmod(juuri, 0o755)
        subprocess.run(["rm", "-rf", str(self.t)], check=False)

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.repo), *a], check=True, capture_output=True, text=True).stdout

    def aja(self, *a, syote="", **ymp):
        p = subprocess.run(["bash", str(SKRIPTI), *a], input=syote, capture_output=True, text=True, env=dict(self.ymp, **ymp))
        return p.returncode, p.stdout + p.stderr

    def asenna(self):
        rc, ulos = self.aja("asenna", self.bundle, self.sha, "--snapshot-otettu", "ennen-x", syote=LISTA)
        self.assertEqual(rc, 0, ulos)

    def kuittaa(self):
        rc, ulos = self.aja("kuittaa", self.sha, syote="kyll\u00e4 %s\n" % self.sha[:8])
        self.assertEqual(rc, 0, ulos)

    @property
    def kuittaukset(self):
        return self.j / "etc/aivo-tyokalu/kuittaukset"

    def test_kuivaharjoitus_ei_muuta(self):
        rc, ulos = self.aja()
        self.assertEqual(rc, 0, ulos)
        self.assertEqual(sorted(p.name for p in self.j.rglob("*")), ["etc", "lib", "run", "var"])

    def test_koko_polku(self):
        self.asenna()
        self.assertEqual(self.kuittaukset.read_text(), "")
        k = self.j / "var/lib/aivo-tyokalukirjasto"
        self.assertFalse(any(p.lstat().st_mode & (stat.S_IWGRP | stat.S_IWOTH) for p in [k, *k.rglob("*")]))
        self.assertEqual((self.j / "etc/systemd/system/aivo-tyokalu-ajo.service").read_bytes(),
                         (JUURI / "systemd/aivo-tyokalu-ajo.service.mall").read_bytes())
        rc, ulos = self.aja("savutesti")                  # kuittaamatta
        self.assertEqual(rc, 1, ulos)
        self.assertIn("ei ole kuitattu", ulos)
        self.kuittaa()
        self.assertEqual(self.kuittaukset.read_text(), "kylla %s\n" % self.sha)
        rc, ulos = self.aja("savutesti")
        self.assertEqual(rc, 0, ulos)
        self.assertIn("savutesti 5/5", ulos)
        a = self.j / "var/lib/aivo-tyokaluajo"
        self.assertEqual((a / "syote.json").read_text(), "{}\n")
        self.assertEqual(list((a / "tyo").iterdir()), [])
        self.assertFalse((self.j / "run/systemd/system/aivo-tyokalu-koe.service").exists())
        rc, ulos = self.aja("peruuta")
        self.assertEqual(rc, 0, ulos)
        self.assertFalse(self.kuittaukset.exists())
        self.assertEqual(self.aja("savutesti")[0], 2)

    def test_eristysvuoto_kaataa_savutestin(self):
        self.asenna()
        self.kuittaa()
        rc, ulos = self.aja("savutesti", KOE_RC="1")
        self.assertEqual(rc, 1, ulos)
        self.assertIn("eristys EI pida", ulos)
        rc, ulos = self.aja("asenna", self.bundle, self.sha, "--snapshot-otettu", "ennen-x", syote=LISTA, KOE_RC="1")
        self.assertEqual(rc, 1, ulos)                      # jo ennen kuittausta
        self.assertNotIn("start aivo-tyokalu-ajo.service", (self.j / "systemctl.log").read_text())

    def test_ei_oneshot_yksikko_hylataan(self):
        self.asenna()
        self.kuittaa()
        y = self.j / "etc/systemd/system/aivo-tyokalu-ajo.service"
        for tyyppi in ("simple", "exec"):                  # start palauttaa 0, vaikka koe vuotaisi
            y.write_text((JUURI / "systemd/aivo-tyokalu-ajo.service.mall").read_text().replace("Type=oneshot", "Type=" + tyyppi))
            rc, ulos = self.aja("savutesti", KOE_RC="1")
            self.assertEqual(rc, 1, ulos)
            self.assertIn("odotettu Type=oneshot", ulos)
            self.assertFalse((self.j / "run/systemd/system/aivo-tyokalu-koe.service").exists())

    def test_kokeen_oma_lopputulos_ratkaisee_vaikka_start_onnistuu(self):
        self.asenna()
        self.kuittaa()
        for rivi in ("ExecMainStatus=1", "Result=exit-code", "ExecMainCode=2", "ExecMainCode=0",
                     "ExecMainExitTimestampMonotonic=0", "ExecMainExitTimestampMonotonic="):
            with self.subTest(rivi):
                rc, ulos = self.aja("savutesti", KOE_NAYTA=rivi)
                self.assertEqual(rc, 1, ulos)
                self.assertIn("eristys EI pida", ulos)
                self.assertNotIn("eristys pitaa", ulos)
        rc, ulos = self.aja("savutesti", SHOW_RC="1")
        self.assertEqual(rc, 1, ulos)
        self.assertIn("eristys EI pida", ulos)

    def test_koeyksikko_pysaytetaan_ennen_ja_jalkeen(self):
        self.asenna()
        loki = [r for r in (self.j / "systemctl.log").read_text().splitlines() if "koe" in r]
        self.assertEqual([r.split()[0] for r in loki], ["stop", "start", "show", "stop"])

    def test_puuttuva_snapshot_pysayttaa_ennen_muutoksia(self):
        # tyhja = pct epaonnistui; osanimi, kuvauksen sana, paivays ja "current" eivat ole snapshotin nimia
        for nimi, lista in (("ennen-x", ""), ("ennen-y", LISTA), ("ennen", LISTA), ("ennen-kuvauksessa", LISTA),
                            ("current", LISTA), ("ennen-x", "ennen-x\n")):
            with self.subTest(nimi=nimi):
                rc, ulos = self.aja("asenna", self.bundle, self.sha, "--snapshot-otettu", nimi, syote=lista)
                self.assertEqual(rc, 2, ulos)
                self.assertIn("ei ole listassa", ulos)
                self.assertEqual(sorted(p.name for p in self.j.rglob("*")), ["etc", "lib", "run", "var"])

    def test_vaara_sha_ja_puuttuva_snapshot_eivat_muuta_mitaan(self):
        for a in (("f" * 40, "--snapshot-otettu", "ennen-x"), (self.sha,), (self.sha[:8], "--snapshot-otettu", "ennen-x")):
            rc, ulos = self.aja("asenna", self.bundle, *a, syote=LISTA)
            self.assertEqual(rc, 2, ulos)
            self.assertEqual(list((self.j / "var/lib").iterdir()), [])

    def test_kuittaus_vain_oikealla_vastauksella(self):
        self.asenna()
        for v in ("", "kylla\n", "ei\n", "kylla 00000000\n"):
            self.assertEqual(self.aja("kuittaa", self.sha, syote=v)[0], 2)
        self.assertEqual(self.aja("kuittaa", "f" * 40, syote="kylla ffffffff\n")[0], 2)
        self.assertEqual(self.kuittaukset.read_text(), "")

    def test_uudelleenasennus_sailyttaa_kuittauksen_ja_vanhan_kloonin(self):
        self.asenna()
        self.kuittaa()
        self.asenna()
        self.assertIn(self.sha, self.kuittaukset.read_text())
        self.assertEqual(len(list((self.j / "var/lib").glob("aivo-tyokalukirjasto.vanha-*"))), 1)

    def test_eristyskoe_huomaa_puuttuvan_eristyksen(self):
        v = eristyskoe.vuodot()                            # testiprosessi ei ole eristetty
        self.assertIn("socket-AF_INET", v)
        self.assertIn("nakyy-var-lib", v)
        if not os.statvfs("/usr").f_flag & os.ST_RDONLY:
            self.assertIn("ei-vain-luku-usr", v)


if __name__ == "__main__":
    unittest.main()
