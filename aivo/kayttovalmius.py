"""Aivon kayttovalmius asetusriveista (vain luku). Stdlib, ei tuo muita aivo-paketin moduuleja.

Kaytto: python3 -m aivo.kayttovalmius [TOIMINTO ...]
Ilman argumentteja tarkistetaan kaikki TOIMINNOT-taulukon toiminnot; nimilla vain annetut (esim. paluupolut syvenna).

Kustakin yksikosta luetaan systemctl show -p LoadState/Environment/EnvironmentFiles/ExecStart --value seka
EnvironmentFiles-riveilla nimetyt tiedostot. Tiedostoista otetaan talteen vain AIVO_-alkuiset rivit; muita riveja ei
jasenneta. ExecStartin valitsin (esim. --tausta-jono) voittaa ymparistomuuttujan samoin kuin argparse, ja
EnvironmentFile voittaa Environment-rivin samoin kuin systemd.

Tuloste: yksi rivi per toiminto, "valmis" tai "puuttuu: <rivin nimi> (<yksikko>)". Arvoja ei koskaan tulosteta, ei
edes osittain: tulosteessa on vain rivin nimi, yksikon nimi ja koodin vaatima arvo (esim. =openrouter).
Paluuarvo: 0 = kaikki tarkistetut toiminnot valmiina, 1 = jotain puuttuu, 2 = asetuksia ei voitu lukea
(esim. EnvironmentFile ilman lukuoikeutta: aja rootina).

Tyokalu ei kaynnista, muuta eika luo mitaan: se ajaa vain systemctl show -komentoja ja lukee EnvironmentFile-tiedostot."""
import argparse
import re
import shlex
import subprocess
import sys
from collections import namedtuple

AIKARAJA = 10
CHAT = "aivo-chat.service"
TAUSTA = "aivo-taustaajo.service"
AGENTIT = "aivo-agentit.service"

# Yksi vaatimus: yksikolla pitaa olla jokin vaihtoehdoista (nimi, ExecStart-valitsin) asetettuna. sallitut=None:
# mika tahansa ei-tyhja arvo kelpaa; muuten arvon pitaa olla joukossa. nimet=() tarkoittaa: yksikko on asennettu.
# lahde = tiedosto, jossa koodi lukee rivin (testi varmistaa, etta nimi ja valitsin esiintyvat siella yha).
Vaatimus = namedtuple("Vaatimus", "yksikko nimet sallitut lahde")

YKS_DATA = Vaatimus(CHAT, (("AIVO_YKSITYINEN_DATA", "--yksityinen-data"),), None, "aivo/chat.py")
OPENROUTER = Vaatimus(CHAT, (("AIVO_YKSITYINEN_TAUSTAPAA", "--yksityinen-taustapaa"),), ("openrouter",),
                      "aivo/chat.py")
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
      Vaatimus(CHAT, (("AIVO_YKSITYINEN_ITSETARKISTUS", "--yksityinen-itsetarkistus"),), ("paalla",),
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

TIEDOSTO_RE = re.compile(r"(?:EnvironmentFiles=)?(\S+)\s+\(ignore_errors=(yes|no)\)")
ARGV_RE = re.compile(r"argv\[\]=([^;]*)")


class LukuVirhe(Exception):
    """Asetuksia ei voitu lukea. Viesti ei sisalla arvoja."""


def aja(komento):
    """Oletusajuri: (paluukoodi, stdout). Testit korvaavat taman vaarennetulla."""
    try:
        p = subprocess.run(komento, capture_output=True, text=True, timeout=AIKARAJA)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, type(e).__name__
    return p.returncode, p.stdout


def lue_tiedosto(polku):
    """Oletuslukija: tiedoston teksti. Testit korvaavat taman."""
    with open(polku, encoding="utf-8", errors="replace") as f:
        return f.read()


def _show(yksikko, ominaisuus, ajuri):
    rc, ulos = ajuri(["systemctl", "show", "-p", ominaisuus, "--value", yksikko])
    if rc != 0:
        raise LukuVirhe("systemctl show -p %s %s epaonnistui (rc %s)" % (ominaisuus, yksikko, rc))
    return ulos


def _poista_lainaus(arvo):
    if len(arvo) >= 2 and arvo[0] == arvo[-1] and arvo[0] in "\"'":
        return arvo[1:-1]
    return arvo


def jasenna_environment(teksti):
    """systemctl show -p Environment --value: valilyonnein erotetut NIMI=arvo-parit (systemd lainaa valilyonnit).
    Palauttaa vain AIVO_-alkuiset."""
    try:
        osat = shlex.split(teksti)
    except ValueError:
        raise LukuVirhe("Environment-rivia ei voitu jasentaa (ValueError)")
    tulos = {}
    for osa in osat:
        nimi, on, arvo = osa.partition("=")
        if on and nimi.startswith("AIVO_"):
            tulos[nimi] = arvo
    return tulos


def jasenna_ymparistotiedosto(teksti):
    """EnvironmentFile-muoto: NIMI=arvo riveittain, #- ja ;-kommentit ohitetaan, arvon ymparoivat lainausmerkit
    poistetaan. Palauttaa vain AIVO_-alkuiset; muita riveja ei tallenneta."""
    tulos = {}
    for rivi in teksti.splitlines():
        rivi = rivi.strip()
        if not rivi.startswith("AIVO_"):
            continue
        nimi, on, arvo = rivi.partition("=")
        nimi = nimi.strip()
        if on and re.fullmatch(r"AIVO_[A-Z0-9_]+", nimi):
            tulos[nimi] = _poista_lainaus(arvo.strip())
    return tulos


def ymparistotiedostot(teksti):
    """systemctl show -p EnvironmentFiles --value -> [(polku, valinnainen)]."""
    tulos = []
    for rivi in teksti.splitlines():
        rivi = rivi.strip()
        if not rivi:
            continue
        m = TIEDOSTO_RE.fullmatch(rivi)
        if not m:
            raise LukuVirhe("EnvironmentFiles-rivia ei voitu jasentaa")
        tulos.append((m.group(1), m.group(2) == "yes"))
    return tulos


def valitsimet(exec_start):
    """ExecStartin argv -> {valitsin: arvo}. Muodot --x arvo ja --x=arvo. Viimeinen voittaa (argparse)."""
    tulos = {}
    for m in ARGV_RE.finditer(exec_start or ""):
        try:
            argv = shlex.split(m.group(1))
        except ValueError:
            raise LukuVirhe("ExecStart-rivia ei voitu jasentaa (ValueError)")
        for i, a in enumerate(argv):
            if not a.startswith("--"):
                continue
            nimi, on, arvo = a.partition("=")
            if on:
                tulos[nimi] = arvo
            elif i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                tulos[nimi] = argv[i + 1]
            else:
                tulos[nimi] = ""
    return tulos


def lue_yksikko(yksikko, ajuri, lukija):
    """None, jos yksikkoa ei ole asennettu; muuten (ymparisto, valitsimet). Arvot vain muistissa."""
    tila = _show(yksikko, "LoadState", ajuri).strip()
    if tila != "loaded":
        return None
    ymp = jasenna_environment(_show(yksikko, "Environment", ajuri))
    for polku, valinnainen in ymparistotiedostot(_show(yksikko, "EnvironmentFiles", ajuri)):
        try:
            teksti = lukija(polku)
        except FileNotFoundError:
            if valinnainen:
                continue
            raise LukuVirhe("EnvironmentFile %s puuttuu" % polku)
        except OSError as e:
            raise LukuVirhe("EnvironmentFile %s: %s" % (polku, type(e).__name__))
        ymp.update(jasenna_ymparistotiedosto(teksti))       # systemd: tiedosto voittaa Environment-rivin
    return ymp, valitsimet(_show(yksikko, "ExecStart", ajuri))


def _arvo(asetukset, nimi, valitsin):
    ymp, val = asetukset
    if valitsin and valitsin in val:
        return val[valitsin]
    return ymp.get(nimi)


def _kuvaa(v):
    nimet = " tai ".join(n + ("=" + "|".join(v.sallitut) if v.sallitut else "") for n, _ in v.nimet)
    return "%s (%s)" % (nimet, v.yksikko)


def tarkista_vaatimus(v, yksikot):
    """None = kunnossa, muuten puuttumisen kuvaus ilman arvoja."""
    asetukset = yksikot[v.yksikko]
    if asetukset is None:
        return "yksikko %s ei ole asennettu" % v.yksikko
    if not v.nimet:
        return None
    for nimi, valitsin in v.nimet:
        arvo = _arvo(asetukset, nimi, valitsin)
        if arvo is None or not arvo.strip():
            continue
        if v.sallitut is None or arvo.strip().lower() in v.sallitut:
            return None
    tyhja = any(_arvo(asetukset, n, s) is not None for n, s in v.nimet)
    return _kuvaa(v) + (" (rivi on, arvo tyhja tai ei kelpaa)" if tyhja else "")


def kayttovalmius(valitut, ajuri=aja, lukija=lue_tiedosto):
    """[(toiminto, kuvaus, [puutteet])] ja lukuvirheet {yksikko: syy}."""
    toiminnot = [t for t in TOIMINNOT if not valitut or t[0] in valitut]
    yksikot, virheet = {}, {}
    for _, _, vaatimukset in toiminnot:
        for v in vaatimukset:
            if v.yksikko in yksikot or v.yksikko in virheet:
                continue
            try:
                yksikot[v.yksikko] = lue_yksikko(v.yksikko, ajuri, lukija)
            except LukuVirhe as e:
                virheet[v.yksikko] = str(e)
    tulos = []
    for nimi, kuvaus, vaatimukset in toiminnot:
        puutteet = []
        for v in vaatimukset:
            if v.yksikko in virheet:
                kuvaus_v = "asetuksia ei voitu lukea (%s)" % v.yksikko
            else:
                kuvaus_v = tarkista_vaatimus(v, yksikot)
            if kuvaus_v and kuvaus_v not in puutteet:
                puutteet.append(kuvaus_v)
        tulos.append((nimi, kuvaus, puutteet))
    return tulos, virheet


def main(argv=None, ajuri=aja, lukija=lue_tiedosto, tulosta=print):
    nimet = [t[0] for t in TOIMINNOT]
    ap = argparse.ArgumentParser(prog="python3 -m aivo.kayttovalmius", description=__doc__.split("\n")[0],
                                 epilog="toiminnot: " + "; ".join("%s = %s" % (t[0], t[1]) for t in TOIMINNOT))
    ap.add_argument("toiminnot", nargs="*", metavar="TOIMINTO", help="tarkistettavat toiminnot (oletus kaikki)")
    a = ap.parse_args(argv)
    tuntemattomat = [t for t in a.toiminnot if t not in nimet]
    if tuntemattomat:
        tulosta("tuntematon toiminto: %s (sallitut: %s)" % (", ".join(tuntemattomat), ", ".join(nimet)))
        return 2
    tulos, virheet = kayttovalmius(set(a.toiminnot), ajuri, lukija)
    for yksikko, syy in sorted(virheet.items()):
        tulosta("VIKA %s: %s" % (yksikko, syy))
    for nimi, kuvaus, puutteet in tulos:
        if puutteet:
            tulosta("%-17s puuttuu: %s" % (nimi + ":", "; ".join(puutteet)))
        else:
            tulosta("%-17s valmis" % (nimi + ":"))
    if virheet:
        return 2
    return 1 if any(p for _, _, p in tulos) else 0


if __name__ == "__main__":
    sys.exit(main())
