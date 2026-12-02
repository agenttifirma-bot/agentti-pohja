"""Aivon paivityksen esitarkistus (vain luku). Stdlib, ei tuo asennetun aivo-paketin moduuleja.

Kaytto: python3 -m aivo.paivitys_esitarkistus UUSI [--koodi /opt/agentti-pohja] [--vanha VANHA] [--kontti 122]
        [--ohita-systemd] [--toiminto NIMI ...]
Vanhassa asennuksessa (moduulia ei viela ole): git -C /opt/agentti-pohja show UUSI:aivo/paivitys_esitarkistus.py
  > /tmp/esitarkistus.py && python3 -I /tmp/esitarkistus.py UUSI

Tuloste: yksi rivi per tarkistus (OK/VIKA/HUOM/OHITETTU + lyhyt syy) ja lopuksi komentolista. Paluuarvo 0 vain, jos
yhtaan VIKA-rivia ei ole. Tyokalu ei fetchaa, pullaa, checkouttaa, kirjoita eika kaynnista mitaan uudelleen. Se ajaa
vain lukukomennot git rev-parse/merge-base/rev-list/log/diff/ls-tree/show/grep ja systemctl show, lukee
EnvironmentFile-tiedostoista AIVO_-rivit ja ajaa UUDEN version tarkistusfunktiot erillisessa python3 -I -prosessissa
(rootina ajettaessa kayttajana nobody).

Mita tarkistetaan:
  * VANHA (oletus asennettu HEAD) on UUDEN esivanhempi; puuttuvasta UUDESTA tulostetaan git fetch -ohje.
  * Muuttuneet tiedostot (git diff --name-only --no-renames VANHA UUSI) kartoitetaan yksikoihin tuontien perusteella:
    jokaisen yksikon aloitusmoduulista lasketaan tuontien sulkeuma (ast) seka VANHASSA etta UUDESSA. Pitkakestoinen
    palvelu -> kaynnista uudelleen; ajastimen palvelu -> HUOM (uusi koodi ajetaan seuraavalla kierroksella).
    Tuntematon aivo/-tiedosto (ei .py, tai ei jasenny) -> kaikki palvelut uudelleen (varman paalle).
  * systemd/-muutokset: Aivon yksikkotiedosto -> VIKA (kasiohje), muu -> HUOM.
  * Lisatyilla riveilla uudet AIVO_*-nimet (eivat esiinny VANHASSA lainkaan) -> HUOM ja nimilista.
  * Ellei --ohita-systemd: asennettujen Aivo-yksikoiden asetukset (Environment, EnvironmentFile-tiedostojen AIVO_-rivit
    ja chatin ExecStart-valitsimet) tarkistetaan UUDEN version omilla funktioilla (esim. yksityinen_or.tarkista_mallit,
    tarkista_muisti_max, yhdistelma.jasenna_roolit, chat.tarkista_itsetarkistus). Saantoja ei kopioida tahan
    tiedostoon: lahteet haetaan komennolla git show UUSI:polku ja ajetaan lapsiprosessissa, joka palauttaa vain OK tai
    poikkeuksen tyypin. Chatin ExecStart jasennetaan UUDEN chat.py:n argparse-maarittelyn mukaan (ast): boolean-valitsin
    ei syo seuraavaa argumenttia, tuntematon valitsin ja choices-arvon ulkopuolinen arvo ovat VIKA.
  * Toimintojen kayttovalmius (TOIMINNOT): onko kunkin toiminnon tarvitsema asetusrivi asetettu. Puute on HUOM.
  Tulosteeseen vain muuttujan tai valitsimen nimi ja OK/VIKA/HUOM, ei koskaan arvoa."""
import argparse
import ast
import functools
import json
import os
import re
import shlex
import subprocess
import sys
from collections import namedtuple

OLETUS_KOODI = "/opt/agentti-pohja"
OLETUS_KONTTI = "122"
AIKARAJA = 30
CHAT = "aivo-chat.service"
TAUSTA = "aivo-taustaajo.service"
AGENTIT = "aivo-agentit.service"

# Yksikot kontissa 122 ja niiden aloitusmoduulit (lahde: docs/aivo-*.md ja systemd/*.mall).
PALVELUT = ((CHAT, "aivo.chat"),
            (AGENTIT, "aivo.agentti_ajuri"))
AJASTETUT = (("aivo-tiivista.service", "aivo.tiivista"),
             ("aivo-tiivista-yksityinen.service", "aivo.tiivista"),
             (TAUSTA, "aivo.taustaajo"),
             ("aivo-itsetuntemus.service", "aivo.mallivertailu"),
             ("aivo-kysymykset.service", "aivo.kysymykset"))
# Tiedostot, joita ei ajeta kontin 122 yksikoissa mutta jotka tunnetaan.
ERIKSEEN = {
    "aivo/tyokalu_kaares.py": "isannan aivo-tyokalu@-yksikon kaare (ei kontissa 122), ks. docs/aivo-chat.md",
}

# Ymparistomuuttuja -> lapsiprosessin tarkistin (LAPSI-koodin TARKISTIMET). Chatin ExecStart-valitsin, joka voittaa
# muuttujan, luetaan UUDEN chat.py:n argparse-maarittelysta (default=os.environ.get("NIMI", ...)).
TARKISTETTAVAT = (
    ("AIVO_YKSITYINEN_MUISTI_MAX", "muisti_max"),
    ("AIVO_YKSITYINEN_PAATTELY_MAX", "paattely_max"),
    ("AIVO_LISAPALAT", "lisapalat"),
    ("AIVO_OPENROUTER_MALLIT", "mallit"),
    ("AIVO_OPENROUTER_MALLI", "malli"),
    ("AIVO_YKSITYINEN_ROOLIT", "roolit"),
    ("AIVO_YKSITYINEN_ITSETARKISTUS", "itsetarkistus"),
)
# Moduulit, joiden funktioita lapsiprosessi kutsuu. Lapselle annetaan naiden tuontien sulkeuma UUDESTA versiosta.
LAPSEN_MODUULIT = ("aivo.chat", "aivo.yksityinen_or", "aivo.yhdistelma", "aivo.luovutuspaketti")

# Kayttovalmius: yksikolla pitaa olla jokin vaihtoehdoista (nimi, chatin ExecStart-valitsin) asetettuna.
# ehto None: mika tahansa ei-tyhja arvo kelpaa. "openrouter": arvon pitaa olla tasmalleen openrouter (chatin argparse
# choices ja Tila vertaavat kirjainkoko huomioiden, ilman strip()-kutsua). "itsetarkistus": UUDEN chat.py:n
# tarkista_itsetarkistus(arvo) palauttaa True (se pienentaa ja siistii arvon itse). nimet=(): yksikko on asennettu.
# lahde = tiedosto, jossa koodi lukee rivin; nimen pitaa esiintya siina UUDESSA versiossa.
Vaatimus = namedtuple("Vaatimus", "yksikko nimet ehto lahde")

YKS_DATA = Vaatimus(CHAT, (("AIVO_YKSITYINEN_DATA", "--yksityinen-data"),), None, "aivo/chat.py")
OPENROUTER = Vaatimus(CHAT, (("AIVO_YKSITYINEN_TAUSTAPAA", "--yksityinen-taustapaa"),), "openrouter", "aivo/chat.py")
MALLIT = Vaatimus(CHAT, (("AIVO_OPENROUTER_MALLIT", "--openrouter-mallit"),
                         ("AIVO_OPENROUTER_MALLI", "--openrouter-malli")), None, "aivo/chat.py")
TULOS_REPO = Vaatimus(CHAT, (("AIVO_TULOS_REPO", "--tulos-repo"),), None, "aivo/chat.py")
TAUSTA_JONO = Vaatimus(CHAT, (("AIVO_TAUSTA_JONO", "--tausta-jono"),), None, "aivo/chat.py")
TAUSTA_ASENNETTU = Vaatimus(TAUSTA, (), None, "aivo/tarkista_asennus.py")
TAUSTA_MALLIT = Vaatimus(TAUSTA, (("AIVO_OPENROUTER_MALLIT", None), ("AIVO_OPENROUTER_MALLI", None)), None,
                         "aivo/taustaajo.py")

# toiminto -> (kuvaus, vaatimukset). Koottu koodista: chat.py Tila.__init__ ja main, taustaajo.main.
TOIMINNOT = (
    ("yksityinen-tila", "yksityinen tila", (YKS_DATA,)),
    ("openrouter", "OpenRouter-taustapaa ja mallivalinta", (YKS_DATA, OPENROUTER, MALLIT)),
    ("itsetarkistus", "itsetarkistus",
     (YKS_DATA, OPENROUTER, MALLIT,
      Vaatimus(CHAT, (("AIVO_YKSITYINEN_ITSETARKISTUS", "--yksityinen-itsetarkistus"),), "itsetarkistus",
               "aivo/chat.py"))),
    ("luovutus", "luovutus tyokalutilaan", (YKS_DATA,)),
    ("paluupolut", "luovutuspaketin paluu: Nayta tulos, Paketin tila, koontikehote", (YKS_DATA, TULOS_REPO)),
    ("syvenna", "Syvenna ja taustaajo",
     (YKS_DATA, OPENROUTER, MALLIT, TAUSTA_JONO, TAUSTA_ASENNETTU, TAUSTA_MALLIT)),
    ("syvenna-koonti", "Syvenna koonti",
     (YKS_DATA, OPENROUTER, MALLIT, TAUSTA_JONO, TAUSTA_ASENNETTU, TAUSTA_MALLIT, TULOS_REPO)),
    ("agenttitehtavat", "agenttitehtavat",
     (YKS_DATA, Vaatimus(CHAT, (("AIVO_AGENTIT", "--agentit"),), None, "aivo/chat.py"),
      Vaatimus(AGENTIT, (), None, "aivo/tarkista_asennus.py"))),
    ("verkkohaku", "verkkohaku",
     (YKS_DATA, Vaatimus(CHAT, (("AIVO_HAKU_JONO", "--haku-jono"),), None, "aivo/chat.py"),
      TAUSTA_ASENNETTU, Vaatimus(TAUSTA, (("AIVO_HAKU_OSOITE", None),), None, "aivo/taustaajo.py"))),
)

NIMI_RE = re.compile(r"AIVO_[A-Z0-9_]*[A-Z0-9]")
PR_RE = re.compile(r"\(#(\d+)\)\s*$")
TIEDOSTO_RE = re.compile(r"(?:EnvironmentFiles=)?(\S+)\s+\(ignore_errors=(yes|no)\)")
ARGV_RE = re.compile(r"argv\[\]=([^;]*)")
RIVI_AIVO_RE = re.compile(r"(AIVO_[A-Z0-9_]+)\s*=(.*)")
KONTTI_RE = re.compile(r"[0-9]{1,9}")

# Lapsiprosessin koodi. Syote stdinissa (JSON): {"lahteet": {polku: lahde}, "tarkistukset": [[avain, tarkistin, arvo,
# konteksti]]}. aivo-paketti ladataan vain annetuista lahteista (ei asennetusta koodista). Tuloste: JSON {avain: [tila,
# lisa]}, jossa tila on OK (lisa = palautettiinko True) tai VIKA (lisa = poikkeuksen tyyppi). Arvoja ei tulosteta.
LAPSI = r'''
import importlib.abc, importlib.util, json, sys
_syote = json.load(sys.stdin)
_LAHTEET = _syote["lahteet"]


class _Lataaja(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, nimi, polku=None, kohde=None):
        if nimi != "aivo" and not nimi.startswith("aivo."):
            return None
        p = nimi.replace(".", "/")
        if p + "/__init__.py" in _LAHTEET:
            return importlib.util.spec_from_loader(nimi, self, origin=p + "/__init__.py", is_package=True)
        if p + ".py" in _LAHTEET:
            return importlib.util.spec_from_loader(nimi, self, origin=p + ".py")
        raise ModuleNotFoundError(nimi)

    def create_module(self, spec):
        return None

    def exec_module(self, moduuli):
        moduuli.__file__ = moduuli.__spec__.origin
        exec(compile(_LAHTEET[moduuli.__spec__.origin], moduuli.__spec__.origin, "exec"), moduuli.__dict__)


sys.meta_path.insert(0, _Lataaja())
try:
    from aivo import chat, luovutuspaketti, yhdistelma, yksityinen_or
except BaseException as e:
    sys.stdout.write(json.dumps({"_lataus": ["VIKA", type(e).__name__]}))
    sys.exit(0)


def _yksi_malli(arvo, konteksti):
    if len(yksityinen_or.tarkista_mallit(arvo)) != 1:
        raise ValueError
    return None


def _lisapalat(arvo, konteksti):
    if arvo not in luovutuspaketti.LISAPALAT_ARVOT:     # sama ehto kuin chat.Tila.__init__
        raise ValueError
    return None


TARKISTIMET = {
    "muisti_max": lambda a, k: yksityinen_or.tarkista_muisti_max(a) and None,
    "paattely_max": lambda a, k: yksityinen_or.tarkista_paattely_max(a) and None,
    "mallit": lambda a, k: yksityinen_or.tarkista_mallit(a) and None,
    "malli": _yksi_malli,
    "roolit": lambda a, k: yhdistelma.jasenna_roolit(a, yksityinen_or.tarkista_mallit(k)) and None,
    "lisapalat": _lisapalat,
    "itsetarkistus": lambda a, k: chat.tarkista_itsetarkistus(a),
}
_tulos = {}
for _avain, _tarkistin, _arvo, _konteksti in _syote["tarkistukset"]:
    try:
        _tulos[_avain] = ["OK", TARKISTIMET[_tarkistin](_arvo, _konteksti) is True]
    except BaseException as e:
        _tulos[_avain] = ["VIKA", type(e).__name__]
sys.stdout.write(json.dumps(_tulos))
'''


# LukuVirheen syyt kiintealla tekstilla. Tulosteeseen menee vain taman taulukon teksti, ei poikkeuksen
# viestia (poikkeustekstivartija test/test_aivo_poikkeusteksti.py): polkuja, nimia tai arvoja ei nayteta.
LUKUSYYT = {
    "execstart": "ExecStart-rivia ei voitu jasentaa",
    "show:Environment": "systemctl show -p Environment epaonnistui",
    "show:EnvironmentFiles": "systemctl show -p EnvironmentFiles epaonnistui",
    "show:ExecStart": "systemctl show -p ExecStart epaonnistui",
    "environment": "Environment ei jasenny (lainausmerkit)",
    "jatkorivi": "EnvironmentFilen AIVO_-rivi jatkuu seuraavalle riville (ei tuettu)",
    "tiedostot": "EnvironmentFiles-rivia ei voitu jasentaa",
    "puuttuu": "pakollinen EnvironmentFile puuttuu (systemctl show -p EnvironmentFiles)",
    "oikeus": "EnvironmentFilea ei voitu lukea: PermissionError (aja rootina)",
    "luku": "EnvironmentFilea ei voitu lukea: OSError (aja rootina)",
}
LUKUSYY_TUNTEMATON = "asetuksia ei voitu lukea"


class LukuVirhe(Exception):
    """Asetuksia ei voitu lukea. koodi on LUKUSYYT-avain; tulosteeseen menee vain LUKUSYYT[koodi]."""

    def __init__(self, koodi):
        super().__init__(koodi)
        self.koodi = koodi if koodi in LUKUSYYT else None


def lukusyy(koodi):
    """LukuVirheen koodi -> kiintea teksti LUKUSYYT-taulukosta."""
    return LUKUSYYT.get(koodi, LUKUSYY_TUNTEMATON)


def aja(komento):
    """Oletusajuri: (paluukoodi, stdout). Testit korvaavat taman vaarennetulla."""
    try:
        p = subprocess.run(komento, capture_output=True, text=True, timeout=AIKARAJA)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, type(e).__name__
    return p.returncode, p.stdout


def aja_lapsi(syote):
    """Oletus: LAPSI-koodi erillisessa prosessissa (python3 -I, rootina kayttajana nobody). (paluukoodi, stdout).
    stderr hylataan, koska jaljitys voisi sisaltaa arvoja."""
    komento = [sys.executable or "python3", "-I", "-c", LAPSI]
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        komento = ["runuser", "-u", "nobody", "--"] + komento
    try:
        p = subprocess.run(komento, input=syote, capture_output=True, text=True, timeout=AIKARAJA * 2)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, type(e).__name__
    return p.returncode, p.stdout


def lue_aivo_rivit(polku):
    """Oletuslukija: EnvironmentFile-tiedoston AIVO_-alkuiset rivit. Muita riveja ei sailyteta: tiedosto luetaan rivi
    kerrallaan, ja vain AIVO_-rivit palautetaan."""
    with open(polku, encoding="utf-8", errors="replace") as f:
        return [rivi for rivi in f if rivi.lstrip().startswith("AIVO_")]


class Git:
    """Lukukomennot yhteen repoon. Lahteet valimuistiin (rev, polku)."""

    def __init__(self, koodi, ajuri):
        self.koodi, self.ajuri, self._lahteet, self._puut, self._tuonnit = koodi, ajuri, {}, {}, {}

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

    def tuonnit(self, rev, polku):
        """tuonnit() valimuistista (sama tiedosto jasennetaan kerran). ValueError, jos lahde puuttuu tai ei jasenny."""
        avain = (rev, polku)
        if avain not in self._tuonnit:
            lahde = self.lahde(rev, polku)
            try:
                self._tuonnit[avain] = tuonnit(lahde, polku) if lahde is not None else None
            except (SyntaxError, ValueError):
                self._tuonnit[avain] = None
        if self._tuonnit[avain] is None:
            raise ValueError(polku)
        return self._tuonnit[avain]


# --- Tuontien sulkeuma ----------------------------------------------------------------------------------------------

def moduulin_polku(nimi, puu):
    osat = nimi.split(".")
    for p in ("/".join(osat) + ".py", "/".join(osat) + "/__init__.py"):
        if p in puu:
            return p
    return None


def _paketti(polku):
    return polku[:-3].split("/")[:-1]       # sama paketti seka __init__.py:lle etta moduulille


@functools.lru_cache(maxsize=None)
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
    return frozenset(nimet)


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
            try:
                jono.extend(git.tuonnit(rev, p))
            except ValueError:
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


# --- UUDEN chat.py:n argparse-maarittely (ast, ei tuontia) ----------------------------------------------------------

Valitsin = namedtuple("Valitsin", "ottaa_arvon valinnat ymparisto")
ARVOTTOMAT_TOIMINNOT = ("store_true", "store_false", "store_const", "append_const", "count", "help", "version")


def _merkkijono(n):
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None


def _ymparistonimi(n):
    """default=os.environ.get("NIMI", ...) tai os.environ.get("NIMI") == "1" -> NIMI."""
    for k in ast.walk(n):
        if isinstance(k, ast.Call) and getattr(k.func, "attr", None) == "get" and k.args \
                and "environ" in ast.dump(k.func):
            nimi = _merkkijono(k.args[0])
            if nimi:
                return nimi
    return None


def chat_valitsimet(lahde):
    """UUDEN chat.py:n add_argument-kutsut -> {valitsin: Valitsin}. ValueError, jos maarittelya ei voi lukea."""
    try:
        puu = ast.parse(lahde)
    except (SyntaxError, ValueError, TypeError) as e:
        raise ValueError(type(e).__name__)
    tulos = {}
    for n in ast.walk(puu):
        if not (isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "add_argument"):
            continue
        nimet = [_merkkijono(a) for a in n.args]
        nimet = [s for s in nimet if s and s.startswith("-")]
        if not nimet:
            continue
        kw = {k.arg: k.value for k in n.keywords if k.arg}
        toiminto = _merkkijono(kw["action"]) if "action" in kw else "store"
        if toiminto is None:
            raise ValueError("action ei ole literaali")
        valinnat = None
        if "choices" in kw:
            try:
                valinnat = tuple(ast.literal_eval(kw["choices"]))
            except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError) as e:
                raise ValueError(type(e).__name__)
        nargs = kw.get("nargs")
        ottaa = toiminto not in ARVOTTOMAT_TOIMINNOT and not (isinstance(nargs, ast.Constant) and nargs.value == 0)
        v = Valitsin(ottaa, valinnat, _ymparistonimi(kw["default"]) if "default" in kw else None)
        for s in nimet:
            tulos[s] = v
    if not tulos:
        raise ValueError("add_argument-kutsuja ei loytynyt")
    return tulos


def _ratkaise(nimi, tunnetut):
    """argparse: tarkka nimi tai yksiselitteinen etuliite (allow_abbrev). None = tuntematon tai moniselitteinen."""
    if nimi in tunnetut:
        return nimi
    osumat = [t for t in tunnetut if t.startswith("--") and t.startswith(nimi)] if nimi.startswith("--") else []
    return osumat[0] if len(osumat) == 1 else None


def chat_argv(exec_start):
    """systemctl show -p ExecStart --value -> [argv-lista per ExecStart-rivi]. LukuVirhe, jos lainaus on rikki."""
    tulos = []
    for m in ARGV_RE.finditer(exec_start or ""):
        try:
            tulos.append(shlex.split(m.group(1)))
        except ValueError:
            raise LukuVirhe("execstart")
    return tulos


def valitsimet(argvt, tunnetut):
    """ExecStartin argv-listat -> ({valitsin: arvo}, [virheet ilman arvoja]). Jasennys kuten UUDEN chatin argparse:
    --x arvo ja --x=arvo; arvoton valitsin (store_true jne.) ei syo seuraavaa argumenttia; viimeinen voittaa.
    Argumentit luetaan aivo.chat-moduulin (tai chat.py:n) jalkeen."""
    arvot, virheet = {}, []
    for argv in argvt:
        alku = next((i + 1 for i, a in enumerate(argv) if a == "aivo.chat" or a.endswith("/chat.py")), 0)
        i = alku
        while i < len(argv):
            a = argv[i]
            i += 1
            if a == "--":
                break
            if not a.startswith("-") or a == "-":
                continue
            nimi, on, arvo = a.partition("=")
            oikea = _ratkaise(nimi, tunnetut)
            if oikea is None:
                virheet.append("tuntematon valitsin %s" % nimi)
                continue
            if not tunnetut[oikea].ottaa_arvon:
                if on:
                    virheet.append("valitsin %s ei ota arvoa" % oikea)
                    continue
                arvot[oikea] = True
                continue
            if not on:
                if i >= len(argv) or (argv[i].startswith("-") and not re.fullmatch(r"-\d+(\.\d+)?", argv[i])):
                    virheet.append("valitsimelta %s puuttuu arvo" % oikea)
                    continue
                arvo = argv[i]
                i += 1
            arvot[oikea] = arvo
    return arvot, virheet


# --- Yksikoiden asetukset -------------------------------------------------------------------------------------------

def _show(yksikko, ominaisuus, ajuri):
    rc, ulos = ajuri(["systemctl", "show", "-p", ominaisuus, "--value", yksikko])
    return ulos.strip() if rc == 0 else None


def _show_pakko(yksikko, ominaisuus, ajuri):
    ulos = _show(yksikko, ominaisuus, ajuri)
    if ulos is None:
        raise LukuVirhe("show:" + ominaisuus)
    return ulos


def _poista_lainaus(arvo):
    if len(arvo) >= 2 and arvo[0] == arvo[-1] and arvo[0] in "\"'":
        return arvo[1:-1]
    return arvo


def jasenna_environment(teksti):
    """systemctl show -p Environment --value -> {nimi: arvo}, vain AIVO_-alkuiset. LukuVirhe, jos lainaus on rikki."""
    try:
        osat = shlex.split(teksti or "")
    except ValueError:
        raise LukuVirhe("environment")
    tulos = {}
    for osa in osat:
        nimi, sep, arvo = osa.partition("=")
        if sep and nimi.startswith("AIVO_"):
            tulos[nimi] = arvo
    return tulos


def jasenna_aivo_rivit(rivit):
    """EnvironmentFile-muodon AIVO_-rivit -> {nimi: arvo}. Muut rivit ohitetaan tallentamatta. Kenoviivaan paattyva
    (jatkuva) AIVO_-rivi -> LukuVirhe, koska sen arvoa ei voi tulkita varmasti."""
    tulos = {}
    for rivi in rivit:
        rivi = rivi.strip()
        if not rivi.startswith("AIVO_"):
            continue
        m = RIVI_AIVO_RE.fullmatch(rivi)
        if not m:
            continue
        if m.group(2).endswith("\\"):
            raise LukuVirhe("jatkorivi")
        tulos[m.group(1)] = _poista_lainaus(m.group(2).strip())
    return tulos


def ymparistotiedostot(teksti):
    """systemctl show -p EnvironmentFiles --value -> [(polku, valinnainen)]."""
    tulos = []
    for rivi in (teksti or "").splitlines():
        rivi = rivi.strip()
        if not rivi:
            continue
        m = TIEDOSTO_RE.fullmatch(rivi)
        if not m:
            raise LukuVirhe("tiedostot")
        tulos.append((m.group(1), m.group(2) == "yes"))
    return tulos


def lue_yksikko(yksikko, ajuri, lukija):
    """{"env": {AIVO_-nimi: arvo}, "argv": [[...]]}; EnvironmentFile voittaa Environment-rivin kuten systemd.
    Arvot vain muistissa. LukuVirhe ilman arvoja."""
    env = jasenna_environment(_show_pakko(yksikko, "Environment", ajuri))
    for polku, valinnainen in ymparistotiedostot(_show_pakko(yksikko, "EnvironmentFiles", ajuri)):
        try:
            rivit = lukija(polku)
        except FileNotFoundError:
            if valinnainen:
                continue
            raise LukuVirhe("puuttuu")
        except PermissionError:
            raise LukuVirhe("oikeus")
        except OSError:
            raise LukuVirhe("luku")
        env.update(jasenna_aivo_rivit(rivit))
    return {"env": env, "argv": chat_argv(_show_pakko(yksikko, "ExecStart", ajuri))}


def lukijat(git, uusi, aloitus):
    """AIVO_*-nimet, jotka esiintyvat aloitusmoduulin sulkeuman lahteissa UUDESSA versiossa."""
    polut, _ = sulkeuma(git, uusi, aloitus)
    nimet = set()
    for p in polut:
        nimet.update(NIMI_RE.findall(git.lahde(uusi, p) or ""))
    return nimet


def lapsen_lahteet(git, uusi):
    polut = set()
    for m in LAPSEN_MODUULIT:
        polut |= sulkeuma(git, uusi, m)[0]
    return {p: git.lahde(uusi, p) for p in sorted(polut) if git.lahde(uusi, p) is not None}


def aja_tarkistimet(git, uusi, tarkistukset, lapsi):
    """{avain: (tila, lisa)}. Jos lapsi kaatuu tai tuloste ei jasenny, jokainen tarkistus on VIKA."""
    if not tarkistukset:
        return {}
    syote = json.dumps({"lahteet": lapsen_lahteet(git, uusi), "tarkistukset": tarkistukset})
    rc, ulos = lapsi(syote)
    try:
        tulos = json.loads(ulos) if rc == 0 else None
    except ValueError:
        tulos = None
    if not isinstance(tulos, dict):
        syy = "lapsiprosessi epaonnistui (koodi %s)" % rc
        return {t[0]: ("VIKA", syy) for t in tarkistukset}
    if "_lataus" in tulos:
        syy = "uuden version moduulit eivat lataudu (%s)" % tulos["_lataus"][1]
        return {t[0]: ("VIKA", syy) for t in tarkistukset}
    return {t[0]: tuple(tulos.get(t[0], ("VIKA", "tulos puuttuu"))) for t in tarkistukset}


def _tehokas(asetukset, nimi, valitsin):
    """Chatissa ExecStart-valitsin voittaa ymparistomuuttujan (argparse default). (arvo, kuvaus) tai (None, None)."""
    if valitsin and valitsin in asetukset["val"]:
        return asetukset["val"][valitsin], "ExecStart " + valitsin
    if nimi in asetukset["env"]:
        return asetukset["env"][nimi], nimi
    return None, None


def _ehto_tayttyy(v, arvo, itsetarkistus_paalla):
    if arvo is None or arvo is True or not str(arvo).strip():
        return False
    if v.ehto == "openrouter":
        return arvo == "openrouter"
    if v.ehto == "itsetarkistus":
        return itsetarkistus_paalla
    return True


def _kuvaa(v):
    vaadittu = {"openrouter": "=openrouter", "itsetarkistus": "=paalla"}.get(v.ehto, "")
    return "%s (%s)" % (" tai ".join(n + vaadittu for n, _ in v.nimet), v.yksikko)


def valmius_rivit(valitut, asetukset, virheet, itsetarkistus_paalla, git, uusi):
    rivit = []
    for nimi, kuvaus, vaatimukset in TOIMINNOT:
        if valitut and nimi not in valitut:
            continue
        puutteet, vanhentuneet = [], []
        for v in vaatimukset:
            loytyvat = set(NIMI_RE.findall(git.lahde(uusi, v.lahde) or ""))
            vanhentuneet += [n for n, _ in v.nimet if n not in loytyvat and n not in vanhentuneet]
            if v.yksikko in virheet:
                p = "asetuksia ei voitu lukea (%s)" % v.yksikko
            elif asetukset.get(v.yksikko) is None:
                p = "yksikko %s ei ole asennettu" % v.yksikko
            elif not v.nimet:
                p = None
            else:
                arvot = [_tehokas(asetukset[v.yksikko], n, s)[0] for n, s in v.nimet]
                if any(_ehto_tayttyy(v, a, itsetarkistus_paalla) for a in arvot):
                    p = None
                else:
                    p = _kuvaa(v) + (" (rivi on, arvo tyhja tai ei kelpaa)" if any(a is not None for a in arvot)
                                     else "")
            if p and p not in puutteet:
                puutteet.append(p)
        if vanhentuneet:
            rivit.append(("VIKA", "valmius " + nimi, "uusi versio ei lue nimia %s (paivita TOIMINNOT)"
                          % ", ".join(vanhentuneet)))
        elif any(p.startswith("asetuksia ei voitu") for p in puutteet):
            rivit.append(("VIKA", "valmius " + nimi, "; ".join(puutteet)))
        elif puutteet:
            rivit.append(("HUOM", "valmius " + nimi, "puuttuu: " + "; ".join(puutteet)))
        else:
            rivit.append(("OK", "valmius " + nimi, "valmis (" + kuvaus + ")"))
    return rivit


def ymparisto_tarkistukset(git, uusi, ajuri, lukija, lapsi, valitut=()):
    """(tila, nimi, syy) -rivit asennetuista yksikoista ja asennettujen yksikoiden lista."""
    rivit, asennetut, asetukset, virheet = [], [], {}, {}
    try:
        tunnetut = chat_valitsimet(git.lahde(uusi, "aivo/chat.py") or "")
    except ValueError:
        rivit.append(("VIKA", "uuden chat.py:n valitsimet", "argparse-maarittelya ei voitu lukea"))
        return rivit, None
    env_valitsin = {v.ymparisto: s for s, v in tunnetut.items() if v.ymparisto and s.startswith("--")}
    tarkistukset, kuvaukset = [], {}

    for yksikko, aloitus in PALVELUT + AJASTETUT:
        tila = _show(yksikko, "LoadState", ajuri) or "tuntematon"
        if tila == "not-found":
            rivit.append(("OHITETTU", "yksikko " + yksikko, "ei asennettu"))
            asetukset[yksikko] = None
            continue
        if tila != "loaded":
            rivit.append(("VIKA", "yksikko " + yksikko, "LoadState %s" % tila))
            virheet[yksikko] = tila
            continue
        asennetut.append(yksikko)
        try:
            a = lue_yksikko(yksikko, ajuri, lukija)
        except LukuVirhe as e:
            syy = lukusyy(e.koodi)
            rivit.append(("VIKA", "ymparisto " + yksikko, syy))
            virheet[yksikko] = syy
            continue
        a["val"] = {}
        if yksikko == CHAT:
            a["val"], vv = valitsimet(a["argv"], tunnetut)
            for virhe in vv:
                rivit.append(("VIKA", "%s ExecStart" % yksikko, virhe + " (uusi versio ei kaynnisty)"))
            for s, arvo in sorted(a["val"].items()):
                valinnat = tunnetut[s].valinnat
                if valinnat is not None and arvo not in valinnat:
                    rivit.append(("VIKA", "%s ExecStart %s" % (yksikko, s), "arvo ei ole sallittu valinta"))
            for nimi, s in sorted(env_valitsin.items()):
                valinnat = tunnetut[s].valinnat
                if valinnat is not None and s not in a["val"] and nimi in a["env"] and a["env"][nimi] not in valinnat:
                    rivit.append(("VIKA", "%s %s" % (yksikko, nimi), "arvo ei ole sallittu valinta (%s)" % s))
        asetukset[yksikko] = a
        luetut = lukijat(git, uusi, aloitus)
        tarkistettu = 0
        mallit = _tehokas(a, "AIVO_OPENROUTER_MALLIT", env_valitsin.get("AIVO_OPENROUTER_MALLIT")
                          if yksikko == CHAT else None)[0]
        malli = _tehokas(a, "AIVO_OPENROUTER_MALLI", env_valitsin.get("AIVO_OPENROUTER_MALLI")
                         if yksikko == CHAT else None)[0]
        lista = mallit if mallit else malli          # sama valinta kuin chat.Tila: lista voittaa yhden mallin
        for nimi, tarkistin in TARKISTETTAVAT:
            if nimi not in luetut:
                continue                              # lukematon nimi: HUOM-rivi alempana
            arvo, kuvaus = _tehokas(a, nimi, env_valitsin.get(nimi) if yksikko == CHAT else None)
            if arvo is None or (tarkistin in ("mallit", "malli") and arvo == ""):
                continue                              # chat: tyhja mallimuuttuja ei ole kaytossa (lista or malli)
            avain = "%s|%s" % (yksikko, nimi)
            tarkistukset.append([avain, tarkistin, arvo, lista])
            kuvaukset[avain] = "%s %s" % (yksikko, kuvaus)
            tarkistettu += 1
        if yksikko == CHAT:
            taustapaa = _tehokas(a, "AIVO_YKSITYINEN_TAUSTAPAA", env_valitsin.get("AIVO_YKSITYINEN_TAUSTAPAA"))[0]
            data = _tehokas(a, "AIVO_YKSITYINEN_DATA", env_valitsin.get("AIVO_YKSITYINEN_DATA"))[0]
            if taustapaa == "openrouter" and data and not lista:
                avain = "%s|mallilista" % yksikko
                tarkistukset.append([avain, "mallit", None, None])
                kuvaukset[avain] = "%s mallilista (taustapaa ilman mallimuuttujaa)" % yksikko
        tuntemattomat = sorted(n for n in a["env"] if n not in luetut)
        if tuntemattomat:
            rivit.append(("HUOM", "ymparisto " + yksikko, "uusi versio ei lue nimia: %s" % ", ".join(tuntemattomat)))
        rivit.append(("OK", "ymparisto " + yksikko, "%d tunnettua arvoa lahetetty tarkistukseen" % tarkistettu))

    tulokset = aja_tarkistimet(git, uusi, tarkistukset, lapsi)
    for avain, kuvaus in kuvaukset.items():
        tila, lisa = tulokset[avain]
        rivit.append(("OK", kuvaus, "kelpaa uudelle versiolle") if tila == "OK" else
                     ("VIKA", kuvaus, "uusi versio hylkaa arvon (%s; palvelu ei kaynnisty)" % lisa))
    paalla = tulokset.get("%s|AIVO_YKSITYINEN_ITSETARKISTUS" % CHAT) == ("OK", True)
    rivit += valmius_rivit(set(valitut), asetukset, virheet, paalla, git, uusi)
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


def esitarkistus(uusi_arg, koodi, vanha_arg, ohita_systemd, ajuri, kontti=OLETUS_KONTTI, lukija=lue_aivo_rivit,
                 lapsi=aja_lapsi, toiminnot=()):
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
        rivit, asennetut = ymparisto_tarkistukset(git, uusi, ajuri, lukija, lapsi, toiminnot)
        yield from rivit
        kayttaja = _show(CHAT, "User", ajuri) or kayttaja

    lyhyt = uusi[:7]
    komennot = ["# isannalla (Proxmox): pct snapshot %s ennen-%s && pct listsnapshot %s" % (kontti, lyhyt, kontti),
                "git -C %s checkout --detach %s" % (koodi, lyhyt)]
    for yksikko, _ in PALVELUT:
        if yksikko in kaynnista and (asennetut is None or yksikko in asennetut):
            nimi = yksikko[:-len(".service")]
            jos = "  # jos asennettu" if asennetut is None else ""
            komennot.append("systemctl restart %s && systemctl is-active %s%s" % (nimi, nimi, jos))
    komennot.append("cd %s && runuser -u %s -- python3 -m aivo.tarkista_asennus %s; echo \"paluu=$?\""
                    % (koodi, kayttaja, lyhyt))
    yield "KOMENNOT", komennot, None


def _kontti(arvo):
    if not KONTTI_RE.fullmatch(arvo or ""):
        raise argparse.ArgumentTypeError("kontin numero (esim. 122)")
    return arvo


def main(argv=None, ajuri=aja, tulosta=print, lukija=lue_aivo_rivit, lapsi=aja_lapsi):
    nimet = [t[0] for t in TOIMINNOT]
    ap = argparse.ArgumentParser(prog="aivo.paivitys_esitarkistus", description=__doc__.split("\n")[0],
                                 epilog="toiminnot: " + "; ".join("%s = %s" % (t[0], t[1]) for t in TOIMINNOT))
    ap.add_argument("uusi", help="commit, johon paivitetaan (koko tai vahintaan 7 merkkia)")
    ap.add_argument("--koodi", default=OLETUS_KOODI, help="agentti-pohjan klooni (oletus %(default)s)")
    ap.add_argument("--vanha", help="nykyinen commit (oletus: --koodi-kloonin HEAD)")
    ap.add_argument("--kontti", type=_kontti, default=OLETUS_KONTTI,
                    help="kontin numero snapshot-komentoon (oletus %(default)s)")
    ap.add_argument("--ohita-systemd", action="store_true", help="ala lue yksikoiden asetuksia (esim. CT115:lla)")
    ap.add_argument("--toiminto", action="append", default=[], choices=nimet, metavar="TOIMINTO",
                    help="kayttovalmius vain naille toiminnoille (toistettava; oletus kaikki)")
    a = ap.parse_args(argv)
    vikoja = 0
    for tila, nimi, syy in esitarkistus(a.uusi, a.koodi, a.vanha, a.ohita_systemd, ajuri, kontti=a.kontti,
                                        lukija=lukija, lapsi=lapsi, toiminnot=a.toiminto):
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
