#!/usr/bin/env python3
"""poista_klooni.py: poistaa tyokloonin vain, jos siina ei ole pushaamatonta tyota.

Kaytto: python3 tools/poista_klooni.py [--juuri HAKEMISTO] [--poista] POLKU
Oletus on kuiva-ajo: tulostaa, poistettaisiinko ja miksi. Poisto vain valitsimella --poista.
Paluukoodi: 0 = poisto sallittu (kuiva-ajo) tai tehty, 2 = kieltaytyminen tai virhe.
Tarkistukset: ei muutoksia eika ohitettuja tiedostoja, ei stashia, ei linkitettyja worktreeita,
ja jokainen paikallinen ref (haarat, tagit, HEAD) on etapaassa. Etapaan tila luetaan komennolla
git ls-remote (vain luku, ei fetchia eika pushia); jos sita ei saada, kieltaydytaan.
Poisto: hakemisto siirretaan ensin karanteeniin samaan hakemistoon, tarkistetaan uudelleen ja
poistetaan vasta sitten; jos uusi tarkistus kieltaa, hakemisto palautetaan.
Virheista tulostetaan vain tyypin nimi.
"""
import argparse
import os
import shutil
import subprocess
import sys
import uuid

OLETUSJUURI = "/opt/agentscope/tyo"


def _git(polku, *args, syote=None, aikaraja=60):
    """Ajaa lukevan git-komennon; palauttaa (paluukoodi, stdout). Aikakatkaisu = (1, "")."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        p = subprocess.run(["git", "-C", polku, *args], capture_output=True, text=True, env=env,
                           input=syote, timeout=aikaraja)
    except subprocess.TimeoutExpired:
        return 1, ""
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
    rc, ulos = _git(polku, "status", "--porcelain", "--ignored")
    if rc != 0:
        syyt.append("git status epaonnistui")
    else:
        rivit = ulos.splitlines()
        ohitetut = [r[3:] for r in rivit if r.startswith("!! ")]
        muut = [r for r in rivit if r.strip() and not r.startswith("!! ")]
        if muut:
            syyt.append("tyopuussa on %d muutosta tai seuraamatonta tiedostoa" % len(muut))
        if ohitetut:
            syyt.append("hakemistossa on %d ohitettua (.gitignore) tiedostoa tai hakemistoa, esim. %s"
                        % (len(ohitetut), ", ".join(ohitetut[:3])))
    rc, ulos = _git(polku, "stash", "list")
    if rc != 0:
        syyt.append("git stash list epaonnistui")
    elif ulos.strip():
        syyt.append("stash ei ole tyhja (%d merkintaa)" % len(ulos.strip().splitlines()))
    rc, ulos = _git(polku, "worktree", "list", "--porcelain")
    if rc != 0:
        syyt.append("git worktree list epaonnistui")
    else:
        muut_wt = [r[len("worktree "):] for r in ulos.splitlines() if r.startswith("worktree ")
                   and os.path.realpath(r[len("worktree "):]) != os.path.realpath(polku)]
        if muut_wt:
            syyt.append("linkitettyja worktreeita on %d: %s" % (len(muut_wt), ", ".join(muut_wt[:3])))
    syyt.extend(_etapaan_syyt(polku))
    return syyt


def _etapaan_syyt(polku):
    """Syyt, joiden vuoksi paikallinen ref ei ole varmasti etapaassa. Ei turvaudu seurantarefeihin."""
    rc, ulos = _git(polku, "remote")
    etapaat = ulos.split()
    if rc != 0:
        return ["git remote epaonnistui"]
    if not etapaat:
        return ["etapaata ei ole: pushattuja committeja ei voi varmistaa"]
    etasha = set()
    for e in etapaat:
        rc, ulos = _git(polku, "ls-remote", "--refs", e, aikaraja=30)
        if rc != 0:
            return ["etapaan tilaa ei saatu (git ls-remote %s epaonnistui)" % e]
        for rivi in ulos.splitlines():
            osat = rivi.split()
            if osat:
                etasha.add(osat[0])
    rc, ulos = _git(polku, "for-each-ref", "--format=%(refname) %(objectname)")
    if rc != 0:
        return ["git for-each-ref epaonnistui"]
    paikalliset = ["HEAD"]
    for rivi in ulos.splitlines():
        nimi, _, sha = rivi.partition(" ")
        if sha and not nimi.startswith("refs/remotes/"):
            paikalliset.append(sha)
    # Vain paikalliset ref:t (ei seurantarefeja); --ignore-missing ohittaa etapaan sha:t, joita ei ole paikallisesti.
    syote = "\n".join(paikalliset + ["--not"] + sorted(etasha)) + "\n"
    rc, ulos = _git(polku, "rev-list", "--ignore-missing", "--stdin", syote=syote)
    if rc != 0:
        return ["git rev-list epaonnistui"]
    if ulos.strip():
        rivit = ulos.split()
        return ["%d commitia, jota ei ole etapaassa (haara, tagi, HEAD tai muu ref): %s"
                % (len(rivit), ", ".join(r[:7] for r in rivit[:3]))]
    return []


def _poista_karanteenin_kautta(polku, juuri):
    """Siirtaa hakemiston karanteeniin, tarkistaa uudelleen ja poistaa. Palauttaa (paluukoodi, viesti)."""
    kar = os.path.join(os.path.dirname(polku), ".karanteeni-%s-%s" % (os.path.basename(polku), uuid.uuid4().hex[:8]))
    try:
        os.rename(polku, kar)
    except Exception as e:  # vain tyypin nimi
        return 2, "VIRHE: karanteeniin siirto epaonnistui (%s), mitaan ei poistettu" % type(e).__name__
    try:
        syyt = tarkista(kar, juuri)
    except Exception as e:
        syyt = ["uusi tarkistus epaonnistui (%s)" % type(e).__name__]
    if syyt:
        try:
            if os.path.lexists(polku):
                raise FileExistsError
            os.rename(kar, polku)
        except Exception:
            return 2, "KIELTAYDYN: %s; palautus epaonnistui, hakemisto on tallessa polussa %s" % ("; ".join(syyt), kar)
        return 2, "KIELTAYDYN: %s muuttui tarkistuksen jalkeen, palautettu: %s" % (polku, "; ".join(syyt))
    try:
        shutil.rmtree(kar)
    except Exception as e:
        return 2, "VIRHE: %s (poisto kesken, jaannos polussa %s)" % (type(e).__name__, kar)
    return 0, "POISTETTU: %s" % polku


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
        print("KUIVA-AJO: %s voitaisiin poistaa (ei muutoksia, ei ohitettuja tiedostoja, ei stashia, ei worktreeita, kaikki refit etapaassa)." % polku)
        print("Poisto: lisaa --poista.")
        return 0
    rc, viesti = _poista_karanteenin_kautta(polku, os.path.abspath(a.juuri))
    print(viesti)
    return rc


if __name__ == "__main__":
    sys.exit(main())
