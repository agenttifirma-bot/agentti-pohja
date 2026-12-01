"""Tyokalukirjasto v0: lataaja, sha-kuittaus ja eristetty ajo (suunnitelma aivo-agenttipaja-yhdistaminen.md,
Ensimmainen pala; saannot S1-S4 ja S10). Tama moduuli ei tuo yksityisen tilan moduuleja eika viittaa sen polkuihin
(test_alue_erottelu.RakenneTesti).

Kirjaston muoto (osa 3 kayttaa samaa; kirjasto on git-repo):

    tyokalut/<nimi>/tyokalu.json   {"nimi": "<nimi>", "kuvaus": "...", "syotteet": {<kentta>: {...}}}
    tyokalut/<nimi>/tyokalu.py     def aja(syote, tyokansio) -> JSON-kelpoinen arvo

  * <nimi>: ^[a-z][a-z0-9_]{0,39}$ ja sama kuin kansion nimi.
  * syotteet: kentan kuvaus {"tyyppi": "polku" | "teksti" | "luku", "pakollinen": true/false, "kuvaus": "..."}.
    Tyyppi "polku" on suhteellinen polku tyokansion sisalla; lataaja tarkistaa sen realpathilla ennen ajoa.
    Muita kenttia syotteessa ei hyvaksyta. Maarittely ei voi pyytaa oikeuksia (S2): oikeudet tulevat yksikosta.
  * tyokalu.py saa tuoda vain SALLITUT_TUONNIT-nimet (from csv import DictReader) seka kokonaisina
    KOKONAISET_MODUULIT (import math). Kielletty: os, sys, subprocess, socket ja muut tuonnit, moduulioliot,
    eval/exec/compile/__import__/getattr/globals/..., match-lause, alaviivalla alkavat attribuutit ja __-nimet.
    open() on sallittu vain tyokansion sisalle (tarkistus ajossa realpathilla, myos symlinkit).

Kulku:
  1. lataa(kirjasto, kuittaus): kirjaston HEAD-sha (git rev-parse) pitaa loytya kuittaustiedostosta (S4), muuten
     Hylatty. Kuittaustiedosto: rivit "kylla <sha>" (myos a-umlautilla), sha koko 40 heksamerkkia (lyhyeen etuliitteeseen
     osuvan commitin voi laskea). Tony kirjoittaa tiedoston; ajaja ei saa pystya kirjoittamaan tiedostoon eika sen
     kansioon (muuten Hylatty). Tiedostot luetaan kuitatusta commitista (git cat-file), ei tyopuusta, ja jokaisen
     objektin (commit, puut, tiedostot) SHA-1 lasketaan itse: vaihdettu objekti hylataan, vaikka HEAD on ennallaan.
  2. Jokaiselle tyokalulle maarittelyn ja syntaksipuun tarkistus (S3, apuraja). Yksikin virhe hylkaa koko latauksen.
  3. aja(...): erillinen prosessi `python3 -I -S aivo/tyokaluajo_lapsi.py`, tyhja ymparisto, cwd = tyokansio,
     aikaraja. Tulos kirjoitetaan JSON-tiedostoon tuloskansioon (0600). Tuloskansio ei saa olla tyokansion sisalla.
  Lokiin kirjataan vain tyokalun nimi, tila ja virheen tyyppi (V2).

Varsinainen raja on systemd-yksikko (S1: oma kayttaja, PrivateNetwork=yes), ks. systemd/aivo-tyokalu-ajo.service.mall.
Yksikkoa ei asenneta tassa PR:ssa.

Kaytto:
  python3 -m aivo.tyokalukirjasto tarkista [--kirjasto P] [--kuittaus P]
  python3 -m aivo.tyokalukirjasto aja --tyokalu NIMI (--syote JSON | --syote-tiedosto P) --tyokansio P
      --tuloskansio P [--kirjasto P] [--kuittaus P] [--aikaraja S]
Paluuarvo: 0 ok, 1 tyokalun ajo epaonnistui (tulostiedosto kirjoitetaan), 2 hylatty (ei ajoa).
"""

import argparse
import ast
import hashlib
import json
import logging
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass

from aivo import tyokaluajo_lapsi

OLETUS_KIRJASTO = "/var/lib/aivo-tyokalukirjasto"      # rootin klooni, ajaja lukee (S4)
OLETUS_KUITTAUS = "/etc/aivo-tyokalu/kuittaukset"      # rootin tiedosto, Tony kirjoittaa (S4)
OLETUS_AIKARAJA = 10
MAX_AIKARAJA = 120
MAX_LAHDE = 200 * 1024
MAX_MAARITTELY = 32 * 1024
MAX_TULOS = 8 * 1024 * 1024

# Moduulista saa tuoda vain luetellut nimet (from X import n). Moduulioliota ei saa, koska sen attribuuteista
# paasee muihin moduuleihin (fractions.operator.attrgetter, statistics.sys, re.enum.bltns). Kokonaisena saa tuoda
# vain moduulit, joiden attribuutit eivat ole moduuleja. Sama lista on lapsessa (tyokaluajo_lapsi.py).
SALLITUT_TUONNIT = tyokaluajo_lapsi.SALLITUT_TUONNIT
KOKONAISET_MODUULIT = tyokaluajo_lapsi.KOKONAISET_MODUULIT
KIELLETYT_NIMET = frozenset(("eval", "exec", "compile", "__import__", "globals", "locals", "vars", "getattr",
                             "setattr", "delattr", "breakpoint", "input", "help", "exit", "quit", "memoryview",
                             "__builtins__", "__loader__", "__spec__"))
KIELLETYT_ATTRIBUUTIT = frozenset(("os", "sys", "modules", "builtins", "codecs", "io", "gc", "inspect", "importlib",
                                   "f_globals", "f_locals", "f_back", "f_builtins", "gi_frame", "cr_frame", "ag_frame",
                                   "tb_frame", "tb_next", "func_globals", "subprocess", "socket", "gi_code", "cr_code",
                                   "ag_code", "f_code", "gi_yieldfrom", "cr_await", "ag_await", "operator", "enum",
                                   "bltns", "format", "format_map"))   # str.format lukee __-attribuutteja
NIMI = re.compile(r"[a-z][a-z0-9_]{0,39}")
SHA = re.compile(r"[0-9a-f]{40}")
TYYPPI = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,60}")
SYOTETYYPIT = ("polku", "teksti", "luku")
LAPSI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tyokaluajo_lapsi.py")

loki = logging.getLogger("aivo.tyokalukirjasto")


class Hylatty(Exception):
    """Lataus tai ajo hylattiin ennen tyokalun koodin ajoa. Viesti on lataajan oma (ei tyokalun dataa)."""


@dataclass(frozen=True)
class Tyokalu:
    nimi: str
    kuvaus: str
    syotteet: dict
    lahde: str
    sha: str


@dataclass(frozen=True)
class Kirjasto:
    sha: str
    tyokalut: dict


# --- kuittaus (S4) ---

def _ajaja_voi_kirjoittaa(polku, st):
    if os.geteuid() == 0:
        return st.st_uid != 0 or bool(st.st_mode & (stat.S_IWGRP | stat.S_IWOTH))
    return os.access(polku, os.W_OK) or bool(st.st_mode & (stat.S_IWGRP | stat.S_IWOTH))


def lue_kuittaukset(polku):
    """Palauttaa kuitattujen sha-etuliitteiden joukon. Hylatty, jos tiedostoa ei ole tai ajaja voisi muokata sita."""
    try:
        st = os.lstat(polku)
        kansio_st = os.stat(os.path.dirname(os.path.abspath(polku)))
    except OSError as e:
        raise Hylatty("kuittaustiedostoa ei voi lukea (%s)" % type(e).__name__) from None
    if not stat.S_ISREG(st.st_mode):
        raise Hylatty("kuittaustiedosto ei ole tavallinen tiedosto")
    if _ajaja_voi_kirjoittaa(polku, st):
        raise Hylatty("ajaja voi kirjoittaa kuittaustiedostoon")
    if _ajaja_voi_kirjoittaa(os.path.dirname(os.path.abspath(polku)), kansio_st):
        raise Hylatty("ajaja voi kirjoittaa kuittaustiedoston kansioon")
    try:
        with open(polku, encoding="utf-8") as f:
            rivit = f.read(64 * 1024).splitlines()
    except (OSError, UnicodeDecodeError) as e:
        raise Hylatty("kuittaustiedostoa ei voi lukea (%s)" % type(e).__name__) from None
    kuitatut = set()
    for rivi in rivit:
        osat = rivi.split()
        if len(osat) == 2 and osat[0].lower() in ("kylla", "kyll\u00e4") and SHA.fullmatch(osat[1].lower()):
            kuitatut.add(osat[1].lower())
    return kuitatut


def on_kuitattu(sha, kuitatut):
    """Vain koko 40 merkin sha kelpaa: 8 merkin etuliitteeseen osuvan commitin voi laskea (32 bittia)."""
    return sha in kuitatut


# --- git (luku kuitatusta commitista) ---

def _git(kirjasto, *argit, syote=None):
    komento = ["git", "-c", "safe.directory=" + os.path.realpath(kirjasto), "-c", "core.fsmonitor=",
               "-c", "core.hooksPath=/dev/null", "-C", kirjasto] + list(argit)
    ymp = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "HOME": "/nonexistent", "LC_ALL": "C",
           "GIT_TERMINAL_PROMPT": "0"}
    try:
        p = subprocess.run(komento, input=syote, capture_output=True, env=ymp, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Hylatty("git ei toimi (%s)" % type(e).__name__) from None
    if p.returncode != 0:
        raise Hylatty("git %s epaonnistui (paluuarvo %d)" % (argit[0], p.returncode))
    return p.stdout


def kirjaston_sha(kirjasto):
    sha = _git(kirjasto, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii", "replace").strip()
    if not SHA.fullmatch(sha):
        raise Hylatty("kirjaston HEAD-sha ei kelpaa")
    return sha


def _objekti(kirjasto, tyyppi, oid, raja=MAX_LAHDE + MAX_MAARITTELY):
    """Lukee objektin ja tarkistaa, etta sen SHA-1 vastaa tunnistetta (git cat-file ei tarkista sita itse)."""
    data = _git(kirjasto, "cat-file", tyyppi, oid)
    if hashlib.sha1(b"%s %d\0" % (tyyppi.encode("ascii"), len(data)) + data).hexdigest() != oid:
        raise Hylatty("kirjaston objekti %s ei vastaa tunnistettaan" % oid[:8])
    if len(data) > raja:
        raise Hylatty("kirjaston objekti %s on liian suuri" % oid[:8])
    return data


def _commitin_puu(kirjasto, sha):
    otsake = _objekti(kirjasto, "commit", sha).split(b"\n", 1)[0]
    m = re.fullmatch(rb"tree ([0-9a-f]{40})", otsake)
    if not m:
        raise Hylatty("kirjaston commit ei kelpaa")
    return m.group(1).decode("ascii")


def _puu(kirjasto, oid):
    """Palauttaa {nimi: (tila, oid)} tarkistetusta puuobjektista."""
    data = _objekti(kirjasto, "tree", oid)
    tulos, i, edellinen = {}, 0, None
    try:
        while i < len(data):
            vali = data.index(b" ", i)
            nolla = data.index(b"\0", vali)
            tila = data[i:vali].decode("ascii")
            raaka = data[vali + 1:nolla]
            if len(data) < nolla + 21:
                raise ValueError
            # git jarjestaa puun nimet (kansiot kuin nimen perassa olisi /). Kaksoisnimi tai vaara jarjestys
            # tarkoittaisi, etta git show ja lataaja nayttaisivat eri tiedoston samalla shalla.
            avain = raaka + (b"/" if tila == "40000" else b"")
            nimi = raaka.decode("utf-8")
            if nimi in tulos or (edellinen is not None and avain <= edellinen):
                raise Hylatty("kirjaston puussa %s on kaksoisnimi tai vaara jarjestys" % oid[:8])
            edellinen = avain
            tulos[nimi] = (tila, data[nolla + 1:nolla + 21].hex())
            i = nolla + 21
    except (ValueError, UnicodeDecodeError):
        raise Hylatty("kirjaston puu %s ei kelpaa" % oid[:8]) from None
    return tulos


def _blob(kirjasto, oid, nimi, raja):
    data = _objekti(kirjasto, "blob", oid)
    if len(data) > raja:
        raise Hylatty("%s on liian suuri" % nimi)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise Hylatty("%s ei ole UTF-8:aa" % nimi) from None


# --- maarittely ja syntaksipuu (S3) ---

def tarkista_maarittely(nimi, data):
    if not isinstance(data, dict) or set(data) - {"nimi", "kuvaus", "syotteet"}:
        raise Hylatty("%s: tyokalu.json: vain kentat nimi, kuvaus ja syotteet" % nimi)
    if data.get("nimi") != nimi:
        raise Hylatty("%s: tyokalu.json: nimi ei vastaa kansiota" % nimi)
    if not isinstance(data.get("kuvaus"), str) or not data["kuvaus"].strip():
        raise Hylatty("%s: tyokalu.json: kuvaus puuttuu" % nimi)
    syotteet = data.get("syotteet")
    if not isinstance(syotteet, dict):
        raise Hylatty("%s: tyokalu.json: syotteet ei ole olio" % nimi)
    for kentta, kuvaus in syotteet.items():
        if not NIMI.fullmatch(str(kentta)) or not isinstance(kuvaus, dict):
            raise Hylatty("%s: tyokalu.json: syotteen nimi tai kuvaus ei kelpaa" % nimi)
        if set(kuvaus) - {"tyyppi", "pakollinen", "kuvaus"} or kuvaus.get("tyyppi") not in SYOTETYYPIT:
            raise Hylatty("%s: tyokalu.json: syotteen %s tyyppi ei kelpaa" % (nimi, kentta))
        if not isinstance(kuvaus.get("pakollinen", False), bool):
            raise Hylatty("%s: tyokalu.json: pakollinen ei ole totuusarvo" % nimi)
    return data


def tarkista_lahde(nimi, lahde):
    """Syntaksipuun tarkistus. Palauttaa None tai heittaa Hylatty. Apuraja, ei eristys (S3)."""
    try:
        puu = ast.parse(lahde, filename=nimi + "/tyokalu.py")
    except (SyntaxError, ValueError):
        raise Hylatty("%s: syntaksivirhe" % nimi) from None
    for solmu in ast.walk(puu):
        if isinstance(solmu, ast.Import):
            for a in solmu.names:
                if a.name not in KOKONAISET_MODUULIT:
                    raise Hylatty("%s: kielletty tuonti %s (rivi %d)" % (nimi, a.name, solmu.lineno))
        elif isinstance(solmu, ast.ImportFrom):
            moduuli = solmu.module or ""
            if solmu.level != 0 or (moduuli not in SALLITUT_TUONNIT and moduuli not in KOKONAISET_MODUULIT):
                raise Hylatty("%s: kielletty tuonti %s (rivi %d)" % (nimi, moduuli or ".", solmu.lineno))
            for a in solmu.names:
                if a.name == "*" or a.name.startswith("_") or (
                        moduuli in SALLITUT_TUONNIT and a.name not in SALLITUT_TUONNIT[moduuli]):
                    raise Hylatty("%s: kielletty tuonti %s.%s (rivi %d)" % (nimi, moduuli, a.name, solmu.lineno))
        elif type(solmu).__name__ in ("Match", "MatchClass", "MatchAs", "MatchMapping"):
            raise Hylatty("%s: match-lause ei ole sallittu (rivi %d)" % (nimi, solmu.lineno))
        elif isinstance(solmu, ast.Name):
            if solmu.id in KIELLETYT_NIMET or solmu.id.startswith("__"):
                raise Hylatty("%s: kielletty nimi %s (rivi %d)" % (nimi, solmu.id, solmu.lineno))
        elif isinstance(solmu, ast.Attribute):
            if solmu.attr.startswith("_") or solmu.attr in KIELLETYT_ATTRIBUUTIT:
                raise Hylatty("%s: kielletty attribuutti .%s (rivi %d)" % (nimi, solmu.attr, solmu.lineno))
        elif isinstance(solmu, (ast.Global, ast.Nonlocal)):
            raise Hylatty("%s: global/nonlocal ei ole sallittu (rivi %d)" % (nimi, solmu.lineno))
    ajot = [s for s in puu.body if isinstance(s, ast.FunctionDef) and s.name == "aja"]
    if len(ajot) != 1 or len(ajot[0].args.args) != 2 or ajot[0].args.vararg or ajot[0].args.kwarg:
        raise Hylatty("%s: tyokalu.py:ssa pitaa olla yksi funktio aja(syote, tyokansio)" % nimi)


# --- lataaja ---

def lataa(kirjasto=OLETUS_KIRJASTO, kuittaus=OLETUS_KUITTAUS):
    """Lataa kuitatun kirjaston. Heittaa Hylatty, jos sha ei ole kuitattu tai jokin tyokalu ei lapaise tarkistusta."""
    kuitatut = lue_kuittaukset(kuittaus)
    sha = kirjaston_sha(kirjasto)
    if not on_kuitattu(sha, kuitatut):
        raise Hylatty("kirjaston sha %s ei ole kuitattu" % sha[:8])
    juuri = _puu(kirjasto, _commitin_puu(kirjasto, sha))
    if juuri.get("tyokalut", ("", ""))[0] != "40000":
        raise Hylatty("kirjastossa ei ole kansiota tyokalut/")
    tyokalut = {}
    for nimi, (tila, oid) in sorted(_puu(kirjasto, juuri["tyokalut"][1]).items()):
        if tila != "40000" or not NIMI.fullmatch(nimi):
            raise Hylatty("tyokalut/: kelvoton merkinta")
        sisalto = _puu(kirjasto, oid)
        for tiedosto in ("tyokalu.json", "tyokalu.py"):
            if sisalto.get(tiedosto, ("", ""))[0] not in ("100644", "100755"):
                raise Hylatty("%s: %s puuttuu tai ei ole tavallinen tiedosto" % (nimi, tiedosto))
        try:
            maarittely = json.loads(_blob(kirjasto, sisalto["tyokalu.json"][1], nimi + "/tyokalu.json",
                                          MAX_MAARITTELY))
        except ValueError:
            raise Hylatty("%s: tyokalu.json ei ole JSONia" % nimi) from None
        tarkista_maarittely(nimi, maarittely)
        lahde = _blob(kirjasto, sisalto["tyokalu.py"][1], nimi + "/tyokalu.py", MAX_LAHDE)
        tarkista_lahde(nimi, lahde)
        tyokalut[nimi] = Tyokalu(nimi, maarittely["kuvaus"], maarittely["syotteet"], lahde, sha)
    if not tyokalut:
        raise Hylatty("kirjastossa ei ole tyokaluja")
    return Kirjasto(sha, tyokalut)


# --- ajo ---

def _sisalla(polku, kansio):
    return polku == kansio or polku.startswith(kansio + os.sep)


def tarkista_syote(tyokalu, syote, tyokansio):
    """Palauttaa normalisoidun syotteen. Polut tarkistetaan realpathilla tyokansion sisaan (myos symlinkit)."""
    if not isinstance(syote, dict):
        raise Hylatty("syote ei ole olio")
    ylimaaraiset = set(syote) - set(tyokalu.syotteet)
    if ylimaaraiset:
        raise Hylatty("tuntematon syotekentta")
    tulos = {}
    for kentta, kuvaus in tyokalu.syotteet.items():
        if kentta not in syote:
            if kuvaus.get("pakollinen", False):
                raise Hylatty("pakollinen syote %s puuttuu" % kentta)
            continue
        arvo = syote[kentta]
        tyyppi = kuvaus["tyyppi"]
        if tyyppi == "luku":
            if isinstance(arvo, bool) or not isinstance(arvo, (int, float)):
                raise Hylatty("syote %s ei ole luku" % kentta)
        elif not isinstance(arvo, str) or "\0" in arvo:
            raise Hylatty("syote %s ei ole teksti" % kentta)
        elif tyyppi == "polku":
            oikea = os.path.realpath(os.path.join(tyokansio, arvo))
            if not _sisalla(oikea, tyokansio):
                raise Hylatty("syotteen %s polku on tyokansion ulkopuolella" % kentta)
            arvo = os.path.relpath(oikea, tyokansio)
        tulos[kentta] = arvo
    return tulos


def _kirjoita_tulos(tuloskansio, nimi, sha, sisalto):
    tunnus = "%s-%s-%s-%s" % (nimi, sha[:8], time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()), secrets.token_hex(3))
    polku = os.path.join(tuloskansio, tunnus + ".json")
    fd, tmp = tempfile.mkstemp(dir=tuloskansio, prefix=".kesken-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(sisalto, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, polku)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return polku


def aja(tyokalu, syote, tyokansio, tuloskansio, aikaraja=OLETUS_AIKARAJA):
    """Ajaa tyokalun erillisessa prosessissa. Palauttaa (tila, tulostiedoston polku). Heittaa Hylatty ennen ajoa."""
    if not isinstance(aikaraja, int) or not 1 <= aikaraja <= MAX_AIKARAJA:
        raise Hylatty("aikaraja ei kelpaa")
    tyokansio = os.path.realpath(tyokansio)
    tuloskansio = os.path.realpath(tuloskansio)
    if not os.path.isdir(tyokansio) or not os.path.isdir(tuloskansio):
        raise Hylatty("tyokansio tai tuloskansio puuttuu")
    if _sisalla(tuloskansio, tyokansio) or _sisalla(tyokansio, tuloskansio):
        raise Hylatty("tuloskansio ja tyokansio eivat saa olla sisakkain")
    syote = tarkista_syote(tyokalu, syote, tyokansio)
    tarkista_lahde(tyokalu.nimi, tyokalu.lahde)          # uudelleen juuri ennen ajoa (S3: jokaisella latauksella)

    with tempfile.TemporaryDirectory(prefix="tyokaluajo-") as valiaikainen:
        lahde = os.path.join(valiaikainen, "tyokalu.py")
        with open(lahde, "w", encoding="utf-8") as f:
            f.write(tyokalu.lahde)
        ulos_polku = os.path.join(valiaikainen, "ulos.json")
        alku = time.monotonic()
        try:
            with open(ulos_polku, "wb") as ulos:
                p = subprocess.run([sys.executable, "-I", "-S", LAPSI, lahde, tyokansio, str(aikaraja)],
                                   input=json.dumps(syote).encode("utf-8"), stdout=ulos,
                                   stderr=subprocess.DEVNULL, cwd=tyokansio, env={}, timeout=aikaraja,
                                   close_fds=True, check=False)
            rc = p.returncode
        except subprocess.TimeoutExpired:
            rc = None
        kesto = round(time.monotonic() - alku, 3)
        vastaus = None
        if rc is not None and os.path.getsize(ulos_polku) <= MAX_TULOS:
            try:
                with open(ulos_polku, encoding="utf-8") as f:
                    vastaus = json.load(f)
            except (ValueError, UnicodeDecodeError):
                vastaus = None

    sisalto = {"tyokalu": tyokalu.nimi, "kirjasto_sha": tyokalu.sha, "kesto_s": kesto}
    if rc is None:
        sisalto.update(tila="virhe", tyyppi="Aikaraja")
    elif not isinstance(vastaus, dict) or vastaus.get("tila") not in ("ok", "virhe"):
        sisalto.update(tila="virhe", tyyppi="EiTulosta")
    elif vastaus["tila"] == "ok":
        sisalto.update(tila="ok", tulos=vastaus.get("tulos"))
    else:
        tyyppi = vastaus.get("tyyppi")
        sisalto.update(tila="virhe", tyyppi=tyyppi if isinstance(tyyppi, str) and TYYPPI.fullmatch(tyyppi) else "tuntematon")
    polku = _kirjoita_tulos(tuloskansio, tyokalu.nimi, tyokalu.sha, sisalto)
    loki.info("tyokalu=%s tila=%s tyyppi=%s", tyokalu.nimi, sisalto["tila"], sisalto.get("tyyppi", "-"))
    return sisalto["tila"], polku


# --- komentorivi ---

def _jasennin():
    p = argparse.ArgumentParser(prog="python3 -m aivo.tyokalukirjasto", description="Tyokalukirjaston lataaja ja ajo.")
    ali = p.add_subparsers(dest="komento", required=True)
    for nimi in ("tarkista", "aja"):
        a = ali.add_parser(nimi)
        a.add_argument("--kirjasto", default=OLETUS_KIRJASTO)
        a.add_argument("--kuittaus", default=OLETUS_KUITTAUS)
        if nimi == "aja":
            a.add_argument("--tyokalu", required=True)
            s = a.add_mutually_exclusive_group(required=True)
            s.add_argument("--syote")
            s.add_argument("--syote-tiedosto")
            a.add_argument("--tyokansio", required=True)
            a.add_argument("--tuloskansio", required=True)
            a.add_argument("--aikaraja", type=int, default=OLETUS_AIKARAJA)
    return p


def main(argv=None):
    argit = _jasennin().parse_args(argv)
    try:
        kirjasto = lataa(argit.kirjasto, argit.kuittaus)
        if argit.komento == "tarkista":
            print("OK: kirjasto %s, tyokalut: %s" % (kirjasto.sha[:8], ", ".join(sorted(kirjasto.tyokalut))))
            return 0
        tyokalu = kirjasto.tyokalut.get(argit.tyokalu)
        if tyokalu is None:
            raise Hylatty("tyokalua ei ole kirjastossa")
        try:
            if argit.syote is not None:
                syote = json.loads(argit.syote)
            else:
                with open(argit.syote_tiedosto, encoding="utf-8") as f:
                    syote = json.load(f)
        except (OSError, ValueError) as e:
            raise Hylatty("syotetta ei voi lukea (%s)" % type(e).__name__) from None
        tila, polku = aja(tyokalu, syote, argit.tyokansio, argit.tuloskansio, argit.aikaraja)
    except Hylatty as e:
        print("HYLATTY: %s" % e)
        return 2
    print("%s: %s" % ("OK" if tila == "ok" else "VIRHE", polku))
    return 0 if tila == "ok" else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    sys.exit(main())
