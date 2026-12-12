#!/usr/bin/env python3
"""poista_klooni.py: poistaa tyokloonin vain, jos siina ei ole pushaamatonta tyota.

Kaytto: python3 tools/poista_klooni.py [--juuri HAKEMISTO] [--poista] POLKU
Oletus on kuiva-ajo: tulostaa, poistettaisiinko ja miksi. Poisto vain valitsimella --poista.
Paluukoodi: 0 = poisto sallittu (kuiva-ajo) tai tehty, 2 = kieltaytyminen tai virhe.
Ei verkkokutsuja eika pushia: git-komennot ovat vain lukevia paikallisia komentoja.
Virheista tulostetaan vain tyypin nimi.
"""
import argparse
import os
import shutil
import subprocess
import sys

OLETUSJUURI = "/opt/agentscope/tyo"


def _git(polku, *args):
    """Ajaa lukevan git-komennon; palauttaa (paluukoodi, stdout)."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    p = subprocess.run(["git", "-C", polku, *args], capture_output=True, text=True, env=env)
    return p.returncode, p.stdout


def _symlinkit(polku, juuri):
    """Palauttaa juuren (ja sen ylahakemistojen) alapuolisten polun osien joukosta symlinkit."""
    loydot = []
    osat = os.path.relpath(polku, juuri).split(os.sep)
    nyt = juuri
    for osa in osat:
        nyt = os.path.join(nyt, osa)
        if os.path.islink(nyt):
            loydot.append(nyt)
    if os.path.islink(juuri):
        loydot.append(juuri)
    return loydot


def tarkista(polku, juuri=OLETUSJUURI):
    """Palauttaa syylistan; tyhja lista = poisto sallittu."""
    syyt = []
    polku = os.path.abspath(polku)
    juuri = os.path.abspath(juuri)
    if polku == juuri or not polku.startswith(juuri.rstrip(os.sep) + os.sep):
        return ["polku ei ole sallitun juuren (%s) alla" % juuri]
    sl = _symlinkit(polku, juuri)
    if sl:
        return ["polussa on symlinkki: %s" % ", ".join(sl)]
    if not os.path.isdir(polku):
        return ["polku ei ole hakemisto"]
    if not os.path.isdir(os.path.join(polku, ".git")):
        return ["hakemisto ei ole git-klooni (.git-hakemistoa ei ole)"]
    rc, ulos = _git(polku, "rev-parse", "--show-toplevel")
    if rc != 0 or os.path.realpath(ulos.strip()) != os.path.realpath(polku):
        return ["hakemisto ei ole git-kloonin juuri"]
    rc, ulos = _git(polku, "status", "--porcelain")
    if rc != 0:
        syyt.append("git status epaonnistui")
    elif ulos.strip():
        n = len(ulos.strip().splitlines())
        syyt.append("tyopuussa on %d muutosta tai seuraamatonta tiedostoa" % n)
    rc, ulos = _git(polku, "stash", "list")
    if rc != 0:
        syyt.append("git stash list epaonnistui")
    elif ulos.strip():
        syyt.append("stash ei ole tyhja (%d merkintaa)" % len(ulos.strip().splitlines()))
    rc, ulos = _git(polku, "log", "--branches", "HEAD", "--not", "--remotes", "--format=%h %s")
    if rc != 0:
        syyt.append("git log epaonnistui")
    elif ulos.strip():
        rivit = ulos.strip().splitlines()
        syyt.append("%d commitia, jota ei ole millaan etahaaralla: %s" % (len(rivit), "; ".join(rivit[:3])))
    return syyt


def main(argv=None):
    ap = argparse.ArgumentParser(description="Poistaa tyokloonin vain, jos pushaamatonta tyota ei ole.")
    ap.add_argument("polku")
    ap.add_argument("--juuri", default=OLETUSJUURI, help="sallittu juurihakemisto (oletus %s)" % OLETUSJUURI)
    ap.add_argument("--poista", action="store_true", help="poista oikeasti (oletus: kuiva-ajo)")
    a = ap.parse_args(argv)
    try:
        syyt = tarkista(a.polku, a.juuri)
    except Exception as e:  # vain tyypin nimi
        print("VIRHE: %s" % type(e).__name__)
        return 2
    if syyt:
        print("KIELTAYDYN: %s" % os.path.abspath(a.polku))
        for s in syyt:
            print("  - %s" % s)
        return 2
    polku = os.path.abspath(a.polku)
    if not a.poista:
        print("KUIVA-AJO: %s voitaisiin poistaa (ei muutoksia, ei stashia, kaikki commitit etahaaroilla)." % polku)
        print("Poisto: lisaa --poista.")
        return 0
    try:
        shutil.rmtree(polku)
    except Exception as e:
        print("VIRHE: %s" % type(e).__name__)
        return 2
    print("POISTETTU: %s" % polku)
    return 0


if __name__ == "__main__":
    sys.exit(main())
