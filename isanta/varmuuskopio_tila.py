#!/usr/bin/env python3
"""Yon varmuuskopion tila isannalta raporttiin (Proxmox-isannalla, root, cron klo 4.50).

Tuotannon Drive-siirto on isannan oma cron-rivi (/etc/cron.d/rclone-backup, kohde gcrypt:), ei varmuuskopio-drive.sh. Siksi
tama skripti ei muuta siirtoa vaan tarkistaa lopputuloksen:
  1) onko jokaisella kontilla ja VM:lla valmis vzdump-arkisto viimeisimman yon ajalta (alkanut klo YON_ALKU jalkeen),
  2) onko sama arkisto samankokoisena Drivessa (rclone lsjson, vain luku),
  3) kuinka taynna varmuuskopiolevy on (None, jos levya ei ole liitetty).
Tulos viedaan konttiin 115 (pct push), josta yojonon peilaus (agentti/peilaus.py) vie sen docs-repoon. Suunta on isanta -> kontti:
kontti ei saa mitaan uusia oikeuksia. Tiedostossa ei ole salaisuuksia, IP-osoitteita eika polkuja. rclonen tulostetta ei nayteta.

Kaytto: varmuuskopio_tila.py          kirjoittaa tilan konttiin
        varmuuskopio_tila.py --kuiva  tulostaa tilan, ei vie mitaan
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

LEVY = "/mnt/varmuuskopiot"
PVE = "/etc/pve"
REMOTE = "gcrypt:"
KONTTI = "115"
KOHDE = "/var/lib/yojono/varmuuskopio-tila.json"
YON_ALKU = 2  # vzdump alkaa 2.30; klo 2.00 vanhemmat arkistot (myos eilisen kasin otetut) eivat kelpaa taman yon kopioksi
NIMI_RE = re.compile(r"^vzdump-(?:lxc|qemu)-(\d+)-(\d{4}_\d\d_\d\d-\d\d_\d\d_\d\d)\.(?:tar|vma)(?:\.(?:zst|gz|lzo))?$")


def odotetut(pve):
    """Isannan kaikki kontit ja VM:t (vzdump-tyo kattaa kaikki)."""
    return sorted({int(p.stem) for d in ("lxc", "qemu-server") for p in (Path(pve) / d).glob("*.conf") if p.stem.isdigit()})


def yon_alku(nyt):
    """Viimeisin paikallinen klo YON_ALKU ennen hetkea nyt."""
    t = time.localtime(nyt)
    alku = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, YON_ALKU, 0, 0, 0, 0, -1))
    return alku if alku <= nyt else time.mktime((t.tm_year, t.tm_mon, t.tm_mday - 1, YON_ALKU, 0, 0, 0, 0, -1))


def yon_arkistot(dump, nyt):
    """{ct: (nimi, koko)}: uusin valmis arkisto. Vzdump antaa lopullisen nimen vasta onnistuttuaan (kesken: .dat/.tmp)."""
    tulos, raja = {}, yon_alku(nyt)
    for p in sorted(Path(dump).iterdir(), key=lambda x: x.name):
        m = NIMI_RE.match(p.name)
        if not m or not p.is_file():
            continue
        try:
            alku = time.mktime(time.strptime(m.group(2), "%Y_%m_%d-%H_%M_%S"))
        except ValueError:
            continue
        koko = p.stat().st_size
        if koko > 0 and raja <= alku <= nyt:
            tulos[int(m.group(1))] = (p.name, koko)
    return tulos


def drive_tila(arkistot, remote, suorita=subprocess.run):
    """Vertaa yon arkistoja Driven listaukseen (nimi ja koko). Ei paljasta rclonen virhetekstia."""
    tyhja = {"tulos": "ei tietoa", "siirretty": None, "puuttuvat": []}
    if not arkistot:
        return tyhja
    try:
        # Ennen omaa listausta: muuten oma rclone nayttaisi kaynnissa olevalta siirrolta.
        kaynnissa = suorita(["pgrep", "-x", "rclone"], capture_output=True, text=True, timeout=10).returncode == 0
        r = suorita(["rclone", "lsjson", "-R", "--files-only", "--no-modtime", "--no-mimetype", remote],
                    capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            return tyhja
        eta = {(x["Name"], x["Size"]) for x in json.loads(r.stdout)}
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        return tyhja
    puuttuvat = sorted(ct for ct, a in arkistot.items() if a not in eta)
    tulos = "ok" if not puuttuvat else ("kesken" if kaynnissa else "puutteita")
    return {"tulos": tulos, "siirretty": len(arkistot) - len(puuttuvat), "puuttuvat": puuttuvat}


def levyn_kaytto(levy):
    """Kayttoaste prosentteina kuten df. None, jos levya ei ole liitetty (muuten luku olisi isannan juurilevyn)."""
    if not os.path.ismount(levy):
        return None
    s = os.statvfs(levy)
    kaytetty = s.f_blocks - s.f_bfree
    yhteensa = kaytetty + s.f_bavail
    return round(100 * kaytetty / yhteensa) if yhteensa else None


def keraa(levy=LEVY, pve=PVE, remote=REMOTE, nyt=None, suorita=subprocess.run, kaytto=levyn_kaytto):
    nyt = time.time() if nyt is None else nyt
    kaikki = odotetut(pve)
    if not kaikki:
        raise RuntimeError("konttilista on tyhja")
    dump = Path(levy) / "dump"
    arkistot = yon_arkistot(dump, nyt) if dump.is_dir() else {}
    arkistot = {ct: a for ct, a in arkistot.items() if ct in kaikki}
    return {
        "versio": 1,
        "aika": int(nyt),
        "kontteja": len(kaikki),
        "onnistuneet": len(arkistot),
        "epaonnistuneet": [ct for ct in kaikki if ct not in arkistot],
        "drive": drive_tila(arkistot, remote, suorita),
        "levy_prosentti": kaytto(levy),
    }


def vie(tila, kontti=KONTTI, kohde=KOHDE, suorita=subprocess.run):
    with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
        json.dump(tila, f)
        f.flush()
        r = suorita(["pct", "push", kontti, f.name, kohde, "--perms", "0644"], capture_output=True, text=True, timeout=60)
    return r.returncode == 0


def main(argv=None, **korvaa):
    p = argparse.ArgumentParser(description="Yon varmuuskopion tila raporttiin")
    p.add_argument("--kuiva", action="store_true", help="tulosta tila, ala vie konttiin")
    p.add_argument("--remote", default=REMOTE, help="rclone-kohde, oletus " + REMOTE)
    a = p.parse_args(argv)
    try:
        tila = keraa(remote=a.remote, **korvaa)
        if a.kuiva:
            print(json.dumps(tila, indent=2))
            return 0
        ok = vie(tila, suorita=korvaa.get("suorita", subprocess.run))
    except (OSError, RuntimeError, subprocess.SubprocessError) as e:
        print("varmuuskopio_tila: %s" % type(e).__name__, file=sys.stderr)
        return 1
    if not ok:
        print("varmuuskopio_tila: pct push epaonnistui", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    # Cronin oletus-PATH on /usr/bin:/bin, mutta pct on hakemistossa /usr/sbin.
    os.environ["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    sys.exit(main())
