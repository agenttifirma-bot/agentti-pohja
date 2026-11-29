"""Aivon paivityksen esitarkistus (vain luku). Stdlib, ei tuo aivo-paketin moduuleja.

Kaytto: python3 -m aivo.paivitys_esitarkistus UUSI [--koodi /opt/agentti-pohja] [--vanha VANHA] [--ohita-systemd]
Vanhassa asennuksessa (moduulia ei viela ole): git -C /opt/agentti-pohja show UUSI:aivo/paivitys_esitarkistus.py
  > /tmp/esitarkistus.py && python3 -I /tmp/esitarkistus.py UUSI

Tuloste: yksi rivi per tarkistus (OK/VIKA/HUOM/OHITETTU + lyhyt syy) ja lopuksi komentolista. Paluuarvo 0 vain, jos
yhtaan VIKA-rivia ei ole. Tyokalu ei fetchaa, pullaa, checkouttaa eika kaynnista mitaan uudelleen: se ajaa vain
lukukomennot git rev-parse/cat-file/merge-base/diff/log/ls-tree/show/grep ja systemctl show.

Mita tarkistetaan:
  * VANHA (oletus asennettu HEAD) on UUDEN esivanhempi; puuttuvasta UUDESTA tulostetaan git fetch -ohje.
  * Muuttuneet tiedostot (git diff --name-only --no-renames VANHA UUSI) kartoitetaan yksikoihin tuontien perusteella:
    jokaisen yksikon aloitusmoduulista lasketaan tuontien sulkeuma (ast) seka VANHASSA etta UUDESSA. Pitkakestoinen
    palvelu -> kaynnista uudelleen; ajastimen palvelu -> HUOM (uusi koodi ajetaan seuraavalla kierroksella).
    Tuntematon aivo/-tiedosto (ei .py, tai ei jasenny) -> kaikki palvelut uudelleen (varman paalle).
  * systemd/-muutokset: Aivon yksikkotiedosto -> VIKA (kasiohje), muu -> HUOM.
  * Lisatyilla riveilla uudet AIVO_*-nimet (eivat esiinny VANHASSA lainkaan) -> HUOM ja nimilista.
  * Ellei --ohita-systemd: asennettujen Aivo-yksikoiden Environment ja ExecStart-valitsimet tarkistetaan UUDEN version
    vakioilla (git show UUSI:polku + ast). Tulosteeseen vain muuttujan nimi ja OK/VIKA, ei koskaan arvoa."""
import argparse
import ast
import re
import shlex
import subprocess
import sys

OLETUS_KOODI = "/opt/agentti-pohja"
AIKARAJA = 30
KONTTI = "122"

# Yksikot kontissa 122 ja niiden aloitusmoduulit (lahde: docs/aivo-*.md ja systemd/*.mall).
PALVELUT = (("aivo-chat.service", "aivo.chat"),
            ("aivo-agentit.service", "aivo.agentti_ajuri"))
AJASTETUT = (("aivo-tiivista.service", "aivo.tiivista"),
             ("aivo-tiivista-yksityinen.service", "aivo.tiivista"),
             ("aivo-taustaajo.service", "aivo.taustaajo"),
             ("aivo-itsetuntemus.service", "aivo.mallivertailu"),
             ("aivo-kysymykset.service", "aivo.kysymykset"))
# Tiedostot, joita ei ajeta kontin 122 yksikoissa mutta jotka tunnetaan.
ERIKSEEN = {
    "aivo/tyokalu_kaares.py": "isannan aivo-tyokalu@-yksikon kaare (ei kontissa 122), ks. docs/aivo-chat.md",
}

# Ymparistomuuttujat, joiden arvo tarkistetaan, ja chatin ExecStart-valitsin, joka voittaa muuttujan.
TARKISTETTAVAT = (
    ("AIVO_YKSITYINEN_MUISTI_MAX", "--yksityinen-muisti-max"),
    ("AIVO_YKSITYINEN_PAATTELY_MAX", "--yksityinen-paattely-max"),
    ("AIVO_LISAPALAT", "--lisapalat"),
    ("AIVO_OPENROUTER_MALLIT", "--openrouter-mallit"),
    ("AIVO_OPENROUTER_MALLI", "--openrouter-malli"),
    ("AIVO_YKSITYINEN_ROOLIT", "--yksityinen-roolit"),
)
# Vakiot, jotka luetaan UUDEN version lahdetiedostoista (ast, ei tuontia).
VAKIOLAHTEET = {
    "aivo/yksityinen_or.py": ("MUISTI_MAX_ALARAJA", "MUISTI_MAX_YLARAJA", "PAATTELY_MAX_YLARAJA", "MALLIT_YLARAJA"),
    "aivo/luovutuspaketti.py": ("LISAPALAT_ARVOT",),
    "aivo/openrouter_zdr.py": ("AVOIMET_MALLIT", "KIELLETYT_LIITTEET", "_MALLI_RE"),
    "aivo/yhdistelma.py": ("ROOLIT", "ERILLISROOLIT"),
}
NIMI_RE = re.compile(r"AIVO_[A-Z0-9_]*[A-Z0-9]")
PR_RE = re.compile(r"\(#(\d+)\)\s*$")


def aja(komento):
    """Oletusajuri: (paluukoodi, stdout). Testit korvaavat taman vaarennetulla."""
    try:
        p = subprocess.run(komento, capture_output=True, text=True, timeout=AIKARAJA)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, type(e).__name__
    return p.returncode, p.stdout


class Git:
    """Lukukomennot yhteen repoon. Lahteet valimuistiin (rev, polku)."""

    def __init__(self, koodi, ajuri):
        self.koodi, self.ajuri, self._lahteet, self._puut = koodi, ajuri, {}, {}

    def __call__(self, *argv):
        return self.ajuri(["git", "-C", self.koodi] + list(argv))

    def commit(self, rev):
        rc, ulos = self("rev-parse", "--verify", "--quiet", rev + "^{commit}")
        return ulos.strip() if rc == 0 and ulos.strip() else None

    def puu(self, rev):
        if rev not in self._puut:
            rc, ulos = self("ls-tree", "-r", "--name-only", rev)
            self._puut[rev] = frozenset(ulos.splitlines()) if rc == 0 else frozenset()
        return self._puut[rev]

    def lahde(self, rev, polku):
        avain = (rev, polku)
        if avain not in self._lahteet:
            rc, ulos = self("show", "%s:%s" % (rev, polku))
            self._lahteet[avain] = ulos if rc == 0 else None
        return self._lahteet[avain]


# --- Tuontien sulkeuma ----------------------------------------------------------------------------------------------

def moduulin_polku(nimi, puu):
    osat = nimi.split(".")
    for p in ("/".join(osat) + ".py", "/".join(osat) + "/__init__.py"):
        if p in puu:
            return p
    return None


def _paketti(polku):
    return polku[:-3].split("/")[:-1]       # sama paketti seka __init__.py:lle etta moduulille


def tuonnit(lahde, polku):
    """Kaikki tuontinimet (myos funktioiden sisalla). SyntaxError nousee kutsujalle."""
    puu = ast.parse(lahde, polku)
    nimet = set()
    for n in ast.walk(puu):
        if isinstance(n, ast.Import):
            nimet.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            if n.level:
                pohja = _paketti(polku)
                pohja = pohja[:len(pohja) - (n.level - 1)] if n.level > 1 else pohja
                mod = ".".join(pohja + ([n.module] if n.module else []))
            else:
                mod = n.module or ""
            if mod:
                nimet.add(mod)
                nimet.update(mod + "." + a.name for a in n.names if a.name != "*")
    return nimet


def sulkeuma(git, rev, aloitus):
    """(tiedostopolut, jasentymattomat) aloitusmoduulin tuontien sulkeumasta versiossa rev. Vain repon moduulit."""
    puu = git.puu(rev)
    jono, nahty, viat = [aloitus], set(), set()
    while jono:
        nimi = jono.pop()
        osat = nimi.split(".")
        for i in range(1, len(osat) + 1):          # paketin __init__ ajetaan aina alimoduulin mukana
            p = moduulin_polku(".".join(osat[:i]), puu)
            if p is None or p in nahty:
                continue
            nahty.add(p)
            lahde = git.lahde(rev, p)
            try:
                if lahde is None:
                    raise ValueError
                jono.extend(tuonnit(lahde, p))
            except (SyntaxError, ValueError):
                viat.add(p)
    return nahty, viat


def kartoita(muuttuneet, git, vanha, uusi):
    """Muuttuneet tiedostot -> {yksikko: [polut]}, tuntemattomat, kasin ajettavat, erikseen, systemd, muut."""
    yksikot = {}
    kaikki_viat = set()
    sulkeumat = {}
    for yksikko, aloitus in PALVELUT + AJASTETUT:
        polut = set()
        for rev in (vanha, uusi):
            if aloitus not in sulkeumat.setdefault(rev, {}):
                sulkeumat[rev][aloitus] = sulkeuma(git, rev, aloitus)
            p, v = sulkeumat[rev][aloitus]
            polut |= p
            kaikki_viat |= v
        yksikot[yksikko] = polut
    tulos = {"yksikot": {}, "tuntematon": [], "kasin": [], "erikseen": [], "systemd_aivo": [], "systemd_muu": [],
             "vaikutukseton": []}
    for f in muuttuneet:
        osuu = [y for y, polut in yksikot.items() if f in polut]
        nimi = f.rsplit("/", 1)[-1]
        if f.startswith("systemd/"):
            tulos["systemd_aivo" if "aivo" in nimi else "systemd_muu"].append(f)
        elif f in ERIKSEEN:
            tulos["erikseen"].append(f)
        elif f.startswith("aivo/") and (nimi.startswith("test_") or "/testidata/" in f):
            tulos["vaikutukseton"].append(f)
        elif f in kaikki_viat:
            tulos["tuntematon"].append(f)
        elif osuu:
            for y in osuu:
                tulos["yksikot"].setdefault(y, []).append(f)
        elif f.startswith("aivo/") and f.endswith(".py"):
            tulos["kasin"].append(f)
        elif f.startswith("aivo/"):
            tulos["tuntematon"].append(f)
        else:
            tulos["vaikutukseton"].append(f)
    return tulos


# --- UUDEN version vakiot ja arvojen tarkistus ----------------------------------------------------------------------

def lue_vakiot(lahde, nimet):
    """Moduulitason sijoitukset ast:lla. re.compile("...") -> merkkijono. Puuttuva tai ei-literaali jaa pois."""
    vakiot = {}
    for n in ast.parse(lahde).body:
        kohde = arvo = None
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            kohde, arvo = n.targets[0].id, n.value
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.value is not None:
            kohde, arvo = n.target.id, n.value
        if kohde not in nimet:
            continue
        if isinstance(arvo, ast.Call) and getattr(arvo.func, "attr", None) == "compile" and arvo.args:
            arvo = arvo.args[0]
        if isinstance(arvo, ast.Call) and getattr(arvo.func, "id", None) in ("frozenset", "tuple", "set") \
                and len(arvo.args) == 1:
            arvo = arvo.args[0]
        try:
            vakiot[kohde] = ast.literal_eval(arvo)
        except ValueError:
            pass
    return vakiot


def uuden_vakiot(git, uusi):
    vakiot, puuttuu = {}, []
    for polku, nimet in VAKIOLAHTEET.items():
        lahde = git.lahde(uusi, polku)
        try:
            saadut = lue_vakiot(lahde, nimet) if lahde is not None else {}
        except SyntaxError:
            saadut = {}
        vakiot.update(saadut)
        puuttuu += ["%s:%s" % (polku, n) for n in nimet if n not in saadut]
    return vakiot, puuttuu


def _tyhja(arvo):
    return arvo is None or not arvo.strip()


def _kokonaisluku(arvo, ala, yla):
    if _tyhja(arvo):
        return True                     # oletus kaytossa
    try:
        n = int(arvo.strip())
    except ValueError:
        return False
    return ala <= n <= yla


def avoin_malli(malli, v):
    if not re.fullmatch(v["_MALLI_RE"], malli):
        return False
    if any(l in malli for l in v["KIELLETYT_LIITTEET"]):
        return False
    return malli in v["AVOIMET_MALLIT"]


def _mallit(arvo, v):
    if _tyhja(arvo):
        return True
    osat = [m.strip() for m in arvo.split(",")]
    return (len(osat) <= v["MALLIT_YLARAJA"] and len(set(osat)) == len(osat)
            and all(avoin_malli(m, v) for m in osat))


def _roolit(arvo, v, sallitut=None):
    if _tyhja(arvo):
        return True
    kaikki = set(v.get("ERILLISROOLIT", ())) | {r for rr in v.get("ROOLIT", {}).values() for r in rr}
    nahty = set()
    for osa in arvo.split(","):
        rooli, sep, malli = osa.strip().partition(":")
        rooli, malli = rooli.strip(), malli.strip()
        if not sep or rooli not in kaikki or rooli in nahty or not avoin_malli(malli, v):
            return False
        if sallitut is not None and malli not in sallitut:
            return False
        nahty.add(rooli)
    return True


def arvo_kelpaa(nimi, arvo, v, ymparisto):
    """Tosi, jos UUSI-versio hyvaksyy arvon. Samat rajat ja saannot kuin UUDEN jasentimissa."""
    if nimi == "AIVO_YKSITYINEN_MUISTI_MAX":
        return _kokonaisluku(arvo, v["MUISTI_MAX_ALARAJA"], v["MUISTI_MAX_YLARAJA"])
    if nimi == "AIVO_YKSITYINEN_PAATTELY_MAX":
        return _kokonaisluku(arvo, 0, v["PAATTELY_MAX_YLARAJA"])
    if nimi == "AIVO_LISAPALAT":
        return arvo in v["LISAPALAT_ARVOT"]     # chat: tyhjakin arvo kaataa kaynnistyksen
    if nimi in ("AIVO_OPENROUTER_MALLIT", "AIVO_OPENROUTER_MALLI"):
        return _mallit(arvo, v)
    if nimi == "AIVO_YKSITYINEN_ROOLIT":
        lista = ymparisto.get("AIVO_OPENROUTER_MALLIT") or ymparisto.get("AIVO_OPENROUTER_MALLI")
        sallitut = [m.strip() for m in lista.split(",")] if lista and lista.strip() else None
        return _roolit(arvo, v, sallitut)
    raise KeyError(nimi)


def jasenna_ymparisto(teksti):
    """systemctl show -p Environment --value -> {nimi: arvo}. ValueError, jos lainausmerkit ovat rikki."""
    tulos = {}
    for osa in shlex.split(teksti or ""):
        nimi, sep, arvo = osa.partition("=")
        if sep:
            tulos[nimi] = arvo
    return tulos


def valitsimen_arvo(exec_start, valitsin):
    m = re.search(r"(?:^|\s)%s(?:=|\s+)([^\s;]+)" % re.escape(valitsin), exec_start or "")
    return m.group(1) if m else None


def _show(yksikko, ominaisuus, ajuri):
    rc, ulos = ajuri(["systemctl", "show", "-p", ominaisuus, "--value", yksikko])
    return ulos.strip() if rc == 0 else None


def lukijat(git, uusi, aloitus):
    """AIVO_*-nimet, jotka esiintyvat aloitusmoduulin sulkeuman lahteissa UUDESSA versiossa."""
    polut, _ = sulkeuma(git, uusi, aloitus)
    nimet = set()
    for p in polut:
        nimet.update(NIMI_RE.findall(git.lahde(uusi, p) or ""))
    return nimet


def ymparisto_tarkistukset(git, uusi, ajuri):
    """(tila, nimi, syy) -rivit asennetuista yksikoista ja asennettujen yksikoiden lista."""
    rivit, asennetut = [], []
    vakiot, puuttuu = uuden_vakiot(git, uusi)
    if puuttuu:
        rivit.append(("VIKA", "uuden version vakiot", "ei loydy: %s (paivita esitarkistus)" % ", ".join(puuttuu)))
        return rivit, None
    for yksikko, aloitus in PALVELUT + AJASTETUT:
        tila = _show(yksikko, "LoadState", ajuri) or "tuntematon"
        if tila == "not-found":
            rivit.append(("OHITETTU", "yksikko " + yksikko, "ei asennettu"))
            continue
        if tila != "loaded":
            rivit.append(("VIKA", "yksikko " + yksikko, "LoadState %s" % tila))
            continue
        asennetut.append(yksikko)
        try:
            env = jasenna_ymparisto(_show(yksikko, "Environment", ajuri) or "")
        except ValueError:
            rivit.append(("VIKA", "ymparisto " + yksikko, "Environment ei jasenny (lainausmerkit)"))
            continue
        exe = _show(yksikko, "ExecStart", ajuri) or ""
        luetut = lukijat(git, uusi, aloitus)
        tarkistettu = 0
        for nimi, valitsin in TARKISTETTAVAT:
            if nimi not in luetut:
                continue
            lahteet = []
            if nimi in env:
                lahteet.append((nimi, env[nimi]))
            if yksikko == "aivo-chat.service":
                va = valitsimen_arvo(exe, valitsin)
                if va is not None:
                    lahteet.append(("ExecStart " + valitsin, va))
            for kuvaus, arvo in lahteet:
                tarkistettu += 1
                ok = arvo_kelpaa(nimi, arvo, vakiot, env)
                rivit.append(("OK" if ok else "VIKA", "%s %s" % (yksikko, kuvaus),
                              "kelpaa uudelle versiolle" if ok else "uusi versio hylkaa arvon (palvelu ei kaynnisty)"))
        tuntemattomat = sorted(n for n in env if n.startswith("AIVO_") and n not in luetut)
        if tuntemattomat:
            rivit.append(("HUOM", "ymparisto " + yksikko,
                          "uusi versio ei lue nimia: %s" % ", ".join(tuntemattomat)))
        tiedostot = _show(yksikko, "EnvironmentFiles", ajuri)
        if tiedostot:
            rivit.append(("HUOM", "ymparisto " + yksikko,
                          "EnvironmentFile-tiedostoja %d: niiden arvoja ei tarkistettu" % len(tiedostot.splitlines())))
        rivit.append(("OK", "ymparisto " + yksikko, "%d tunnettua arvoa tarkistettu" % tarkistettu))
    return rivit, asennetut


# --- Paaohjelma -----------------------------------------------------------------------------------------------------

def _lyhyt(polut, n=5):
    polut = sorted(polut)
    return ", ".join(polut[:n]) + (" (+%d)" % (len(polut) - n) if len(polut) > n else "")


def uudet_nimet(git, vanha, uusi):
    rc, diff = git("diff", "--no-color", "-U0", vanha, uusi)
    lisatyt = set()
    for r in diff.splitlines() if rc == 0 else ():
        if r.startswith("+") and not r.startswith("+++"):
            lisatyt.update(NIMI_RE.findall(r))
    if not lisatyt:
        return [], rc == 0
    rc2, vanhat = git("grep", "-h", "-o", "-I", "-E", NIMI_RE.pattern, vanha)
    if rc2 not in (0, 1):
        return [], False
    return sorted(lisatyt - set(NIMI_RE.findall(vanhat))), True


def esitarkistus(uusi_arg, koodi, vanha_arg, ohita_systemd, ajuri):
    """Generaattori: (tila, nimi, syy) ja lopuksi ("KOMENNOT", rivit, None)."""
    git = Git(koodi, ajuri)
    uusi = git.commit(uusi_arg)
    if not uusi:
        yield "VIKA", "uusi " + uusi_arg, ("commit puuttuu paikallisesta historiasta; aja ensin: "
                                           "git -C %s fetch origin, ja aja tama uudelleen" % koodi)
        return
    yield "OK", "uusi", uusi[:12]
    if vanha_arg:
        vanha = git.commit(vanha_arg)
    else:
        vanha = git.commit("HEAD")
    if not vanha:
        yield "VIKA", "vanha " + (vanha_arg or "HEAD"), "commitia ei loydy (anna --vanha)"
        return
    yield "OK", "vanha" + ("" if vanha_arg else " (asennettu HEAD)"), vanha[:12]
    rc, _ = git("merge-base", "--is-ancestor", vanha, uusi)
    if rc == 0:
        yield "OK", "esivanhempi", "%s on uuden esivanhempi" % vanha[:12]
    elif rc == 1:
        yield "VIKA", "esivanhempi", "%s ei ole uuden esivanhempi (paivitys ei olisi suora jatko)" % vanha[:12]
    else:
        yield "VIKA", "esivanhempi", "git merge-base epaonnistui (koodi %d)" % rc
    rc, ulos = git("rev-list", "--count", "%s..%s" % (vanha, uusi))
    rc2, loki = git("log", "--oneline", "%s..%s" % (vanha, uusi), "--", "aivo/")
    rivit = [r for r in loki.splitlines() if r.strip()] if rc2 == 0 else []
    prt = ["#" + m.group(1) for m in (PR_RE.search(r) for r in rivit) if m]
    yield ("OK" if rc == 0 and rc2 == 0 else "VIKA"), "commitit", "%s yhteensa, aivo/:ssa %d%s" % (
        ulos.strip() if rc == 0 else "?", len(rivit), (" (" + ", ".join(prt) + ")") if prt else "")

    rc, ulos = git("diff", "--name-only", "--no-renames", vanha, uusi)
    if rc != 0:
        yield "VIKA", "muutokset", "git diff epaonnistui (koodi %d)" % rc
        return
    muuttuneet = [r for r in ulos.splitlines() if r.strip()]
    k = kartoita(muuttuneet, git, vanha, uusi)
    yield "OK", "muutokset", "%d tiedostoa" % len(muuttuneet)

    kaynnista = set()
    if k["tuntematon"]:
        yield "HUOM", "tuntematon", "%s: kaynnista kaikki Aivon palvelut uudelleen" % _lyhyt(k["tuntematon"])
        kaynnista.update(y for y, _ in PALVELUT)
    for yksikko, _ in PALVELUT:
        polut = k["yksikot"].get(yksikko, [])
        if polut:
            kaynnista.add(yksikko)
            yield "HUOM", "kaynnista uudelleen " + yksikko, "%d muuttunutta moduulia: %s" % (len(polut), _lyhyt(polut))
        elif yksikko not in kaynnista:
            yield "OK", "palvelu " + yksikko, "ei muuttuneita moduuleja"
    for yksikko, _ in AJASTETUT:
        polut = k["yksikot"].get(yksikko, [])
        if polut:
            yield "HUOM", "ajastin " + yksikko, "uusi koodi ajetaan seuraavalla ajastimen kierroksella (%d moduulia)" \
                % len(polut)
    if k["kasin"]:
        yield "HUOM", "kasin ajettavat", "%s: ei palvelun tuomia, uusi koodi kaytossa seuraavassa ajossa" \
            % _lyhyt(k["kasin"])
    for f in k["erikseen"]:
        yield "HUOM", "erikseen " + f, ERIKSEEN[f]
    if k["systemd_aivo"]:
        yield "VIKA", "systemd", "Aivon yksikkotiedostot muuttuivat (%s): katso kasiohje ennen paivitysta" \
            % _lyhyt(k["systemd_aivo"])
    elif k["systemd_muu"]:
        yield "HUOM", "systemd", "muita yksikkotiedostoja muuttui (%s), ei Aivon" % _lyhyt(k["systemd_muu"])
    else:
        yield "OK", "systemd", "systemd/ ei muuttunut"
    yield "OK", "muut tiedostot", "%d ei koske Aivon palveluja (testit, dokumentit, muut paketit)" \
        % len(k["vaikutukseton"])

    nimet, ok = uudet_nimet(git, vanha, uusi)
    if not ok:
        yield "VIKA", "AIVO_*-nimet", "git diff tai git grep epaonnistui"
    elif nimet:
        yield "HUOM", "uudet AIVO_*-nimet", ", ".join(nimet)
    else:
        yield "OK", "AIVO_*-nimet", "ei uusia nimia"

    kayttaja = "KAYTTAJA"
    asennetut = None
    if ohita_systemd:
        yield "OHITETTU", "ymparisto", "ohitettu lipulla --ohita-systemd"
    else:
        rivit, asennetut = ymparisto_tarkistukset(git, uusi, ajuri)
        yield from rivit
        kayttaja = _show("aivo-chat.service", "User", ajuri) or kayttaja

    lyhyt = uusi[:7]
    komennot = ["# isannalla (Proxmox): pct snapshot %s ennen-%s && pct listsnapshot %s" % (KONTTI, lyhyt, KONTTI),
                "git -C %s checkout --detach %s" % (koodi, lyhyt)]
    for yksikko, _ in PALVELUT:
        if yksikko in kaynnista and (asennetut is None or yksikko in asennetut):
            nimi = yksikko[:-len(".service")]
            jos = "  # jos asennettu" if asennetut is None else ""
            komennot.append("systemctl restart %s && systemctl is-active %s%s" % (nimi, nimi, jos))
    komennot.append("cd %s && runuser -u %s -- python3 -m aivo.tarkista_asennus %s; echo \"paluu=$?\""
                    % (koodi, kayttaja, lyhyt))
    yield "KOMENNOT", komennot, None


def main(argv=None, ajuri=aja, tulosta=print):
    ap = argparse.ArgumentParser(prog="aivo.paivitys_esitarkistus", description=__doc__.split("\n")[0])
    ap.add_argument("uusi", help="commit, johon paivitetaan (koko tai vahintaan 7 merkkia)")
    ap.add_argument("--koodi", default=OLETUS_KOODI, help="agentti-pohjan klooni (oletus %(default)s)")
    ap.add_argument("--vanha", help="nykyinen commit (oletus: --koodi-kloonin HEAD)")
    ap.add_argument("--ohita-systemd", action="store_true", help="ala lue yksikoiden asetuksia (esim. CT115:lla)")
    a = ap.parse_args(argv)
    vikoja = 0
    for tila, nimi, syy in esitarkistus(a.uusi, a.koodi, a.vanha, a.ohita_systemd, ajuri):
        if tila == "KOMENNOT":
            tulosta("")
            tulosta("Komennot (Tony ajaa; tama tyokalu ei aja niita):" if not vikoja else
                    "Komennot (ALA AJA ennen kuin VIKA-rivit on korjattu):")
            for r in nimi:
                tulosta("  " + r)
            continue
        vikoja += tila == "VIKA"
        tulosta("%-4s %s: %s" % (tila, nimi, syy))
    return 0 if not vikoja else 1


if __name__ == "__main__":
    sys.exit(main())
