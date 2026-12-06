"""Tyokalutarve: komentokuvioiden normalisointi ja tyokaluehdokkaiden tunnistus (Aivo R8, osa 1).

Suunnitelma aivo-rakennus-3-kehitys.md par. 1: tarpeen tunnistus on koodia, ei mallin arvio.

  * kuvio(komento) jasentaa komennon shlexilla ja jakaa sen putken kohdalta. Jokaisesta vaiheesta jaa
    ohjelman nimi (basename) ja valitsimet ilman arvoja. Lyhyesta valitsimesta jaa vain ensimmainen
    kirjain (-sV -> -s, -pSalasana -> -p, -20 -> -N), koska kiinni kirjoitettua arvoa ei voi erottaa
    yhdistetyista valitsimista. Pitkasta valitsimesta jaa nimi ennen =-merkkia, ja vain jos nimi on
    pienia kirjaimia ja viivoja (--top-ports=100 -> --top-ports; --pass2 pudotetaan). Argumentit,
    osoitteet, polut ja uudelleenohjausten kohteet poistetaan. Kelvoton syote palauttaa None eika nosta
    poikkeusta. None myos, jos komennossa on muu ohjausoperaattori kuin putki (; && || & rivinvaihto),
    komentokorvaus ($( tai `) tai kaareohjelma (KAAREET, esim. sudo), jonka varsinaista ohjelmaa ei
    jasenneta viela.
  * ehdokkaat(rivit, nyt) etsii kuviot, joissa ensimmaisen komennon perassa on grep-, awk- tai sed-vaihe ja
    jotka esiintyvat ikkunan sisalla vahintaan kohteita_min eri kohteessa. Tulokseen tulee vain kuvio,
    maarat ja ajoviitteet (ajotunnus tai rivin indeksi). Kohteita, argumentteja tai tulosteita ei palauteta.
  * kirjoita(polku, ehdokkaat) kirjoittaa JSONL-tiedoston oikeuksin 0600 (valiaikaistiedosto + os.replace).

Ei verkkoa, ei mallikutsuja, vain stdlib. Ei kytketty agenttisilmukkaan (kytkenta omana PR:naan).
Rajattu pois tasta osasta: suunnitelman toinen laukaisin (sama jumikohta 3 ajossa, vaatii osan 2) ja
tiedoston tyokaluehdotukset.jsonl kirjoitus CLI:sta (CLI vain tulostaa; kirjoita() on valmiina).

Syoterivin kenttien nimet ovat vakioina alla (KENTTA_*). Rivit kirjoittaa
aivo.komentoistunto.Tulosteloki (R2), jonka aika on kokonaisluku (UTC epoch, sekunteja). Muunnos tehdaan
yhdessa paikassa, funktiossa rivin_kentat(), ja test_komentoloki_sopimus.py estaa muotojen erkanemisen.
"""
import argparse
import json
import os
import re
import shlex
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Syoterivin kentat (komentoistunto.Tulosteloki; katso rivin_kentat).
KENTTA_KOMENTO = "komento"
KENTTA_KOHDE = "kohde"
KENTTA_AIKA = "aika"
KENTTA_AJO = "ajo"  # valinnainen ajotunnus; puuttuessa viitteena on rivin indeksi

# Tulostietueen kentat (tyokaluehdotukset.jsonl).
ULOS_KUVIO = "kuvio"
ULOS_KOHTEITA = "kohteita"
ULOS_OSUMIA = "osumia"
ULOS_VIITTEET = "viitteet"

TIEDOSTONIMI = "tyokaluehdotukset.jsonl"
IKKUNA_PV = 30
KOHTEITA_MIN = 3
KASITTELIJAT = frozenset(("grep", "egrep", "fgrep", "awk", "gawk", "mawk", "sed"))
KAAREET = frozenset(("sudo", "doas", "env", "timeout", "nice", "nohup", "time", "stdbuf", "xargs",
                     "watch", "proxychains", "proxychains4", "unbuffer", "exec", "command", "builtin"))
KOMENTO_MAX = 4000          # merkkia; pidempi komento ohitetaan
VAIHEET_MAX = 16
EPOCH_MIN = 1577836800      # 2020-01-01 UTC; aikaisempi kokonaislukuaika hylataan
EPOCH_MAX = 4102444800      # 2100-01-01 UTC; hylkaa myos millisekunnit
VIITTEET_MAX = 20           # ajoviitteita per ehdokas
IKKUNA_PV_MAX = 3660
LUKU_RAJA = 20 * 1024 * 1024  # tavua, CLI:n syotetiedosto

OHJELMA_RE = re.compile(r"[A-Za-z_][A-Za-z0-9._+-]{0,63}")  # kirjain alussa: ei IP-osoitetta
AJO_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,79}")  # ei pisteita eika kaksoispisteita: ei osoitteita
PITKA_RE = re.compile(r"--[a-z][a-z-]{0,30}")
LYHYT_RE = re.compile(r"-[A-Za-z]")
NUMERO_RE = re.compile(r"-\d+")
YMPARISTO_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")

OPERAATTORIMERKIT = "();<>|&"
PEITE = "\ue000"  # yksityisen kayton merkki; ei hyvaksyta ohjelman nimessa eika valitsimessa
PUTKI = frozenset(("|", "|&"))
UUDELLEENOHJAUS = frozenset((">", ">>", "<", ">&", "<&", "&>", "&>>", ">|", "<>", "<<", "<<<"))


def _peita(komento):
    """Korvaa lainausmerkkien sisalla tai kenoviivan jalkeen olevat operaattorimerkit merkilla PEITE.

    shlex poistaa lainausmerkit, jolloin "grep '|'" nayttaisi putkelta. Argumentit poistetaan joka
    tapauksessa, joten korvaus ei muuta kuviota."""
    ulos = []
    tila = None  # None, "'" tai '"'
    i = 0
    while i < len(komento):
        c = komento[i]
        if c == "\\" and tila != "'" and i + 1 < len(komento):
            n = komento[i + 1]
            ulos.append(c + (PEITE if n in OPERAATTORIMERKIT else n))
            i += 2
            continue
        if tila is None:
            if c in "'\"":
                tila = c
            ulos.append(c)
        else:
            if c == tila:
                tila = None
                ulos.append(c)
            else:
                ulos.append(PEITE if c in OPERAATTORIMERKIT else c)
        i += 1
    return "".join(ulos)


def _tokenit(komento):
    lex = shlex.shlex(_peita(komento), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    return list(lex)


def _valitsin(token):
    """Valitsin ilman arvoa, tai None jos token ei ole valitsin."""
    if token.startswith("--"):
        nimi = token.split("=", 1)[0]
        return nimi if PITKA_RE.fullmatch(nimi) else None
    if token.startswith("-") and len(token) > 1:
        if NUMERO_RE.fullmatch(token):
            return "-N"
        m = LYHYT_RE.match(token)
        return m.group(0) if m else None
    return None


def _vaihe(tokenit):
    """Yhden putken vaiheen kuvio 'ohjelma -a --b' tai None."""
    i = 0
    while i < len(tokenit) and YMPARISTO_RE.match(tokenit[i]):
        i += 1  # VAR=arvo ennen ohjelmaa
    if i >= len(tokenit):
        return None
    ohjelma = tokenit[i].rsplit("/", 1)[-1]
    if not OHJELMA_RE.fullmatch(ohjelma) or ohjelma in KAAREET:
        return None
    valitsimet = set()
    ohita = False
    loppu = False
    for t in tokenit[i + 1:]:
        if ohita:
            ohita = False
            continue
        if t in UUDELLEENOHJAUS:
            ohita = True  # kohde (polku tai kahva) poistetaan
            continue
        if loppu:
            continue
        if t == "--":
            loppu = True
            continue
        v = _valitsin(t)
        if v:
            valitsimet.add(v)
    if ohita:
        return None  # uudelleenohjaus ilman kohdetta
    return " ".join([ohjelma] + sorted(valitsimet))


def kuvio(komento):
    """Normalisoi komennon kuvioksi 'ohjelma -v | grep | awk'. Kelvoton syote -> None."""
    if not isinstance(komento, str) or not komento.strip() or len(komento) > KOMENTO_MAX:
        return None
    if any(m in komento for m in ("\n", "\r", "`", "$(")):
        return None  # useampi komento tai komentokorvaus
    try:
        tokenit = _tokenit(komento)
    except ValueError:
        return None
    vaiheet = [[]]
    for t in tokenit:
        if t in PUTKI:
            vaiheet.append([])
        elif t in UUDELLEENOHJAUS or not set(t) <= set(OPERAATTORIMERKIT):
            vaiheet[-1].append(t)
        else:
            return None  # ; && || & ( ) tai muu ohjausoperaattori
    if len(vaiheet) > VAIHEET_MAX:
        return None
    osat = []
    for v in vaiheet:
        k = _vaihe(v)
        if k is None:
            return None
        osat.append(k)
    return " | ".join(osat)


def on_kasittelyputki(k):
    """Onko kuviossa grep-, awk- tai sed-vaihe ensimmaisen komennon perassa."""
    if not k:
        return False
    vaiheet = k.split(" | ")
    return any(v.split(" ", 1)[0] in KASITTELIJAT for v in vaiheet[1:])


def _aika(arvo):
    """ISO-aika UTC-aikana ilman aikavyohyketta. Naiivi aika tulkitaan UTC:ksi. Virhe -> None."""
    if not isinstance(arvo, str) or len(arvo) > 40:
        return None
    s = arvo.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"  # fromisoformat ei hyvaksy Z:aa ennen 3.11:ta
    try:
        d = datetime.fromisoformat(s)
        if d.tzinfo is not None:
            d = d.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        return None
    return d


def rivin_kentat(rivi):
    """Ainoa kohta, joka tuntee syoterivin muodon: (komento, kohde, aika, ajo) tai None."""
    if not isinstance(rivi, dict):
        return None
    komento = rivi.get(KENTTA_KOMENTO)
    kohde = rivi.get(KENTTA_KOHDE)
    aika = rivi.get(KENTTA_AIKA)
    if type(aika) is int and EPOCH_MIN <= aika <= EPOCH_MAX:  # ei bool; Tulostelokin UTC epoch
        aika = datetime.fromtimestamp(aika, timezone.utc).isoformat()
    aika = _aika(aika)
    if not isinstance(komento, str) or not isinstance(kohde, str) or not kohde.strip() or aika is None:
        return None
    ajo = rivi.get(KENTTA_AJO)
    if not (isinstance(ajo, str) and AJO_RE.fullmatch(ajo)) or ajo == kohde.strip():
        ajo = None
    return komento, kohde.strip(), aika, ajo


def ehdokkaat(rivit, nyt, ikkuna_pv=IKKUNA_PV, kohteita_min=KOHTEITA_MIN):
    """Tyokaluehdokkaat lajiteltuna (kohteita, osumia) laskevasti, sitten kuvion mukaan.

    nyt on datetime tai ISO-merkkijono. Ikkuna on [nyt - ikkuna_pv, nyt]; tulevaisuuden rivit eivat laske.
    Kelvoton rivi ohitetaan. Viitteena on ajotunnus (kentta KENTTA_AJO) tai rivin indeksi."""
    if isinstance(nyt, datetime):
        nyt = nyt.isoformat()
    nyt_d = _aika(nyt)
    if nyt_d is None:
        raise ValueError("nyt ei ole ISO-aika")
    if type(ikkuna_pv) is not int or not 1 <= ikkuna_pv <= IKKUNA_PV_MAX:
        raise ValueError("ikkuna_pv")
    if type(kohteita_min) is not int or kohteita_min < 1:
        raise ValueError("kohteita_min")
    try:
        alku = nyt_d - timedelta(days=ikkuna_pv)
    except OverflowError:
        raise ValueError("nyt liian aikaisin") from None
    kertyma = {}
    for i, rivi in enumerate(rivit):
        kentat = rivin_kentat(rivi)
        if kentat is None:
            continue
        komento, kohde, aika, ajo = kentat
        if not (alku <= aika <= nyt_d):
            continue
        k = kuvio(komento)
        if not on_kasittelyputki(k):
            continue
        e = kertyma.setdefault(k, {"kohteet": set(), "osumia": 0, "viitteet": []})
        e["kohteet"].add(kohde)
        e["osumia"] += 1
        viite = ajo if ajo is not None else i
        if viite not in e["viitteet"] and len(e["viitteet"]) < VIITTEET_MAX:
            e["viitteet"].append(viite)
    tulos = [{ULOS_KUVIO: k, ULOS_KOHTEITA: len(e["kohteet"]), ULOS_OSUMIA: e["osumia"],
              ULOS_VIITTEET: e["viitteet"]}
             for k, e in kertyma.items() if len(e["kohteet"]) >= kohteita_min]
    tulos.sort(key=lambda d: (-d[ULOS_KOHTEITA], -d[ULOS_OSUMIA], d[ULOS_KUVIO]))
    return tulos


def kirjoita(polku, ehdokkaat_lista):
    """Kirjoittaa ehdokkaat JSONL-tiedostoon oikeuksin 0600 (atominen korvaus, ei linkkien seuraamista)."""
    polku = Path(polku)
    teksti = "".join(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n" for e in ehdokkaat_lista)
    tmp = polku.with_name("." + polku.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)  # vanha valiaikaistiedosto voi olla eri oikeuksilla
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            fd = None
            f.write(teksti)
            f.flush()
            os.fsync(f.fileno())
    finally:
        if fd is not None:
            os.close(fd)
    os.replace(tmp, polku)


def lue(polku):
    """Lukee JSONL-tiedoston. Kelvoton rivi -> None (indeksi sailyy viitteita varten)."""
    polku = Path(polku)
    if polku.stat().st_size > LUKU_RAJA:
        raise ValueError("syotetiedosto liian suuri")
    rivit = []
    with open(polku, encoding="utf-8", errors="replace") as f:
        for rivi in f:
            try:
                rivit.append(json.loads(rivi))
            except (ValueError, RecursionError):
                rivit.append(None)
    return rivit


def muotoile(lista):
    rivit = ["ehdokkaita: %d" % len(lista)]
    for e in lista:
        rivit.append("%d kohdetta, %d osumaa: %s  (viitteet: %s)" % (
            e[ULOS_KOHTEITA], e[ULOS_OSUMIA], e[ULOS_KUVIO], ", ".join(str(v) for v in e[ULOS_VIITTEET])))
    return "\n".join(rivit)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m aivo.tyokalutarve",
                                description="Tulostaa toistuvat komentoputket tyokaluehdokkaina.")
    p.add_argument("jsonl", help="komentoloki (JSONL: %s, %s, %s)" % (KENTTA_KOMENTO, KENTTA_KOHDE, KENTTA_AIKA))
    p.add_argument("--nyt", help="ISO-aika (oletus: nyt, UTC)")
    p.add_argument("--ikkuna-pv", type=int, default=IKKUNA_PV)
    p.add_argument("--kohteita-min", type=int, default=KOHTEITA_MIN)
    a = p.parse_args(argv)
    nyt = a.nyt if a.nyt else datetime.now(timezone.utc)
    try:
        lista = ehdokkaat(lue(a.jsonl), nyt, a.ikkuna_pv, a.kohteita_min)
    except (OSError, ValueError) as e:
        print("virhe: %s" % type(e).__name__, file=sys.stderr)
        return 2
    print(muotoile(lista))
    return 0


if __name__ == "__main__":
    sys.exit(main())
