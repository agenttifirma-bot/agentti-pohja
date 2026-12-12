#!/usr/bin/env python3
"""poista_klooni.py: poistaa tyokloonin vain, jos siina ei ole pushaamatonta tyota.

Kaytto: python3 tools/poista_klooni.py [--juuri HAKEMISTO] [--poista] POLKU
Oletus on kuiva-ajo: tulostaa, poistettaisiinko ja miksi. Poisto vain valitsimella --poista.
Paluukoodi: 0 = poisto sallittu (kuiva-ajo) tai tehty, 2 = kieltaytyminen tai virhe.
Tarkistukset: ei muutoksia eika ohitettuja tiedostoja, ei stashia, ei linkitettyja worktreeita,
ja jokainen paikallinen ref (haarat, tagit, HEAD), reflogin commit seka jokaisen alimoduulin
(.git/modules) ref ja reflog on etapaassa. Etapaan tila luetaan komennolla git ls-remote
(vain luku, ei fetchia eika pushia); jos sita ei saada, kieltaydytaan.
Luottamus: kloonin omaa konfiguraatiota ei suoriteta. Ennen git-kutsuja .git/config (ja alimoduulien
configit) luetaan git config --file -komennolla ja kielletaan, jos siina on avain sallitun listan
ulkopuolelta (esim. core.fsmonitor, core.sshCommand, protocol.*, diff.external, include.path);
etapaan osoitteen pitaa olla https tai ssh. Lisaksi git-kutsuissa ohitetaan vaarat asetukset -c:lla.
Poisto: hakemisto siirretaan ensin karanteeniin samaan hakemistoon, tarkistetaan uudelleen,
varmistetaan ettei kukaan muu prosessi kayta sita ja ettei sisalto muutu, ja poistetaan vasta
sitten; jos jokin nayttaa muutosta, hakemisto palautetaan. Jaannosriski: kirjoitus alle
millisekunnin ikkunassa viimeisen sormenjaljen ja rmtree:n valilla ei ole estettavissa ilman
kayttojarjestelman lukitusta.
Virheista tulostetaan vain tyypin nimi.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import uuid

OLETUSJUURI = "/opt/agentscope/tyo"
SALLITUT_PROTOKOLLAT = ("https", "ssh")


# Vain nama git-konfiguraation avaimet kelpaavat kloonin omassa configissa; muut voivat ajaa komentoja.
_SALLITUT_AVAIMET = re.compile(
    r"^(core\.(repositoryformatversion|filemode|bare|logallrefupdates|ignorecase|precomposeunicode|symlinks|worktree)"
    r"|remote\.[A-Za-z0-9_][A-Za-z0-9_.-]*\.(url|fetch|tagopt|pushurl)"
    r"|branch\.[^\s]+\.(remote|merge|rebase|vscode-merge-base|description)"
    r"|submodule\.[^\s]+\.(url|active|update|branch)"
    r"|user\.(name|email))$")
_NIMI = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")

# Ohitukset git-kutsuihin: kloonin config ei saa kaynnistaa mitaan. Komentoriviasetus voittaa repon configin.
_TURVA_ASETUKSET = (
    "core.fsmonitor=false", "core.untrackedCache=false", "core.hooksPath=/dev/null",
    "core.sshCommand=ssh", "core.gitProxy=", "core.askPass=", "core.pager=cat",
    "diff.external=", "protocol.allow=never", "protocol.ext.allow=never",
    "protocol.file.allow=never", "protocol.https.allow=always", "protocol.ssh.allow=always",
    "transfer.fsckObjects=false", "uploadpack.packObjectsHook=", "gc.auto=0", "maintenance.auto=false",
)


def _asetukset(sallitut):
    a = []
    for k in _TURVA_ASETUKSET:
        a += ["-c", k]
    for pr in sallitut:  # testit voivat sallia file-protokollan; tuotannossa vain https ja ssh
        a += ["-c", "protocol.%s.allow=always" % pr]
    return a


def _git(polku, *args, syote=None, aikaraja=60, gitdir=None):
    """Ajaa lukevan git-komennon; palauttaa (paluukoodi, stdout). Aikakatkaisu = (1, "").

    Kloonin omaan configiin ei luoteta: ks. _asetukset ja _config_syyt. gitdir = alimoduulin git-hakemisto.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_ASKPASS"] = "true"
    env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
    env["GIT_ALLOW_PROTOCOL"] = ":".join(SALLITUT_PROTOKOLLAT)
    kohde = ["--git-dir", gitdir] if gitdir else ["-C", polku]
    try:
        p = subprocess.run(["git", *kohde, *_asetukset(SALLITUT_PROTOKOLLAT), *args], capture_output=True,
                           text=True, env=env, input=syote, timeout=aikaraja)
    except subprocess.TimeoutExpired:
        return 1, ""
    return p.returncode, p.stdout


def _config_lue(tiedosto):
    """Lukee configin avain-arvo-pareina ilman, etta mikaan suoritetaan (--file, ei --includes)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    p = subprocess.run(["git", "config", "--file", tiedosto, "--no-includes", "-z", "--list"],
                       capture_output=True, text=True, env=env, timeout=30)
    if p.returncode != 0:
        raise ValueError("config")
    pari = []
    for r in p.stdout.split("\0"):
        if r:
            avain, _, arvo = r.partition("\n")
            pari.append((avain, arvo))
    return pari


def _osoite_sallittu(url):
    if "https" in SALLITUT_PROTOKOLLAT and url.startswith("https://"):
        return True
    if "ssh" in SALLITUT_PROTOKOLLAT and (url.startswith("ssh://") or re.match(r"^[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+:", url)):
        return True
    if "file" in SALLITUT_PROTOKOLLAT and (url.startswith("/") or url.startswith("file://")):
        return True
    return False


def _config_syyt(tiedosto, nimi):
    """Syyt, joiden vuoksi config ei ole turvallinen; tyhja = vain sallittuja avaimia ja osoitteita."""
    try:
        parit = _config_lue(tiedosto)
    except Exception as e:  # vain tyypin nimi
        return ["%s: configin luku epaonnistui (%s)" % (nimi, type(e).__name__)]
    syyt = []
    vieraat = sorted({a for a, _ in parit if not _SALLITUT_AVAIMET.match(a)})
    if vieraat:
        syyt.append("%s: ei-sallittu asetus (voisi ajaa komentoja): %s" % (nimi, ", ".join(vieraat[:3])))
    for a, v in parit:
        if re.match(r"^remote\..+\.(url|pushurl)$", a) and not _osoite_sallittu(v):
            syyt.append("%s: etapaan osoite ei ole sallittu (vain https/ssh): %s" % (nimi, a))
    return syyt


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
    syyt = _config_syyt(os.path.join(polku, ".git", "config"), "kloonin .git/config")
    syyt += _moduulien_config_syyt(polku)
    if os.path.exists(os.path.join(polku, ".git", "config.worktree")):
        syyt.append("kloonin config.worktree: ei-sallittu asetustiedosto")
    if syyt:
        return syyt  # kloonin konfiguraatioon ei luoteta: yhtaan git-komentoa ei ajeta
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
    for gd in _moduulien_gitdirit(polku):
        syyt.extend(_etapaan_syyt(polku, gitdir=gd, nimi="alimoduuli " + os.path.relpath(gd, os.path.join(polku, ".git", "modules"))))
    return syyt


def _moduulien_gitdirit(polku):
    """Alimoduulien git-hakemistot (.git/modules/**), mukaan lukien sisakkaiset. Ei seuraa symlinkkeja."""
    juuri = os.path.join(polku, ".git", "modules")
    tulos = []
    for hak, alit, _ in os.walk(juuri, followlinks=False):
        if os.path.isfile(os.path.join(hak, "HEAD")) and os.path.isdir(os.path.join(hak, "objects")):
            tulos.append(hak)
    return sorted(tulos)


def _moduulien_config_syyt(polku):
    syyt = []
    for gd in _moduulien_gitdirit(polku):
        nimi = "alimoduulin " + os.path.relpath(gd, os.path.join(polku, ".git", "modules"))
        syyt += _config_syyt(os.path.join(gd, "config"), nimi)
    return syyt


def _etapaan_syyt(polku, gitdir=None, nimi="kloonin"):
    """Syyt, joiden vuoksi paikallinen ref tai reflogin commit ei ole varmasti etapaassa.

    Ei turvaudu seurantarefeihin. gitdir = alimoduulin git-hakemisto (muuten polku on kloonin juuri).
    """
    rc, ulos = _git(polku, "remote", gitdir=gitdir)
    etapaat = ulos.split()
    if rc != 0:
        return ["%s: git remote epaonnistui" % nimi]
    if not etapaat:
        return ["%s: etapaata ei ole: pushattuja committeja ei voi varmistaa" % nimi]
    etasha = set()
    for e in etapaat:
        if not _NIMI.match(e):
            return ["%s: etapaan nimi ei kelpaa" % nimi]
        rc, ulos = _git(polku, "ls-remote", "--refs", e, aikaraja=30, gitdir=gitdir)
        if rc != 0:
            return ["%s: etapaan tilaa ei saatu (git ls-remote %s epaonnistui)" % (nimi, e)]
        for rivi in ulos.splitlines():
            osat = rivi.split()
            if osat:
                etasha.add(osat[0])
    rc, ulos = _git(polku, "for-each-ref", "--format=%(refname) %(objectname)", gitdir=gitdir)
    if rc != 0:
        return ["%s: git for-each-ref epaonnistui" % nimi]
    paikalliset = ["HEAD"]
    for rivi in ulos.splitlines():
        nimi_, _, sha = rivi.partition(" ")
        if sha and not nimi_.startswith("refs/remotes/"):
            paikalliset.append(sha)
    # Vain paikalliset ref:t (ei seurantarefeja); --ignore-missing ohittaa etapaan sha:t, joita ei ole paikallisesti.
    syote = "\n".join(paikalliset + ["--not"] + sorted(etasha)) + "\n"
    rc, ulos = _git(polku, "rev-list", "--ignore-missing", "--stdin", syote=syote, gitdir=gitdir)
    if rc != 0:
        return ["%s: git rev-list epaonnistui" % nimi]
    if ulos.strip():
        rivit = ulos.split()
        return ["%s: %d commitia, jota ei ole etapaassa (haara, tagi, HEAD tai muu ref): %s"
                % (nimi, len(rivit), ", ".join(r[:7] for r in rivit[:3]))]
    # Reflog: commitit, joihin mikaan ref ei enaa osoita (irrotettu HEAD, reset --hard, uudelleenpohjaus).
    # Seurantarefien reflogit otetaan mukaan, joten vanhentunut seurantaref ei kata puuttuvaa commitia.
    syote = "\n".join(["--reflog", "--not"] + sorted(etasha)) + "\n"
    rc, ulos = _git(polku, "rev-list", "--ignore-missing", "--stdin", syote=syote, gitdir=gitdir)
    if rc != 0:
        return ["%s: git rev-list --reflog epaonnistui" % nimi]
    if ulos.strip():
        rivit = ulos.split()
        return ["%s: reflogissa on %d commitia, jota ei ole etapaassa (esim. irrotettu HEAD tai reset --hard): %s"
                % (nimi, len(rivit), ", ".join(r[:7] for r in rivit[:3]))]
    return []


def _sormenjalki(polku):
    """Hakemistopuun sormenjalki (suhteellinen polku, tyyppi, koko, mtime_ns); ei seuraa symlinkkeja."""
    lista = []
    for hak, alit, tiedostot in os.walk(polku, followlinks=False):
        alit.sort()
        for n in sorted(alit + tiedostot):
            f = os.path.join(hak, n)
            try:
                st = os.lstat(f)
            except OSError:
                lista.append((os.path.relpath(f, polku), "puuttuu"))
                continue
            lista.append((os.path.relpath(f, polku), st.st_mode, st.st_size, st.st_mtime_ns))
    return lista


def _avoimet_viittaukset(kar):
    """Muiden prosessien cwd/juuri/avoimet tiedostot karanteenissa (/proc). Lukukelvottomat ohitetaan."""
    omat = os.getpid()
    kar = os.path.realpath(kar)
    loydot = []
    try:
        pidit = [p for p in os.listdir("/proc") if p.isdigit() and int(p) != omat]
    except OSError:
        return ["/proc ei luettavissa: avoimia viittauksia ei voitu tarkistaa"]
    for pid in pidit:
        base = "/proc/%s" % pid
        kohteet = [base + "/cwd", base + "/root"]
        try:
            kohteet += [os.path.join(base, "fd", f) for f in os.listdir(base + "/fd")]
        except OSError:
            pass
        for k in kohteet:
            try:
                t = os.readlink(k)
            except OSError:
                continue
            if t == kar or t.startswith(kar + os.sep):
                loydot.append(pid)
                break
    return loydot


def _poista_karanteenin_kautta(polku, juuri):
    """Siirtaa hakemiston karanteeniin, tarkistaa uudelleen ja poistaa. Palauttaa (paluukoodi, viesti)."""
    kar = os.path.join(os.path.dirname(polku), ".karanteeni-%s-%s" % (os.path.basename(polku), uuid.uuid4().hex[:8]))
    try:
        os.rename(polku, kar)
    except Exception as e:  # vain tyypin nimi
        return 2, "VIRHE: karanteeniin siirto epaonnistui (%s), mitaan ei poistettu" % type(e).__name__
    try:
        syyt = tarkista(kar, juuri)
        if not syyt:
            ennen = _sormenjalki(kar)  # tarkistuksen omat lukemiset on jo tehty
            muut = _avoimet_viittaukset(kar)
            if muut:
                syyt = ["karanteenia kayttaa toinen prosessi (pid %s)" % ", ".join(muut[:3])]
            elif _sormenjalki(kar) != ennen:
                syyt = ["sisalto muuttui uudelleentarkistuksen aikana"]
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
