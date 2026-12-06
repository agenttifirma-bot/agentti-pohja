"""Askelviitteen tarkistin (aivo-rakennus 2 osa 2 "Hermeksen turvaverkot" kohta (a); rakennus 3 R6).

Kun harjoitusagentti paattaa seuraavan komennon, perustelun pitaa viitata todelliseen havaintoon:
  - koneprofiilin kenttaan:  [rivi: palvelut[0].versio], [rivi: http.otsikot.server], [rivi: loydokset[1].tunnus]
  - edeltavan askeleen lokiviitteeseen (aivo.jatko.Viite: askel + nimi):  [loki: askel 3 nmap]

Tarkistus on mekaaninen eika kayta mallia (vrt. aivo.lahdeviite):
  * Kenttaviite tasmaa, jos polku on olemassa profiilissa ja arvo ei ole tyhja (None, "", [], {}).
  * Jos viitetta edeltavassa vaitteessa (edellisesta viitteesta tai rivinvaihdosta, enintaan VAITE_MAX_MERKKIA)
    mainitaan versiotunniste (esim. 9.6p1, 2.4.58), sen pitaa esiintya viitatussa kentassa. Lyhyempi tarkkuus
    kelpaa (2.4 -> kentta 2.4.58), muu numero ei (2.4.5 tai 2.4.581). Pelkkia lukuja ei tarkisteta (voivat olla
    laskettuja tai toisen kentan arvoja).
  * Lokiviite tasmaa, jos (askel, nimi) loytyy annetuista lokiviitteista.
  * Ei viitteita, yksikin viite ei tasmaa tai raja ylittyy -> huomautus mallille (kuten protokolla.jasenna-virhe).
    Huomautus nimeaa viitteen polun, mutta ei toista profiilin arvoja eika perustelun tekstia.

Perustelu on mallin tekstia, ja malli on voinut lukea vihamielista tulostetta: siksi viitteet jasennetaan
tiukoilla .fullmatch-lausekkeilla, profiilin kentista luetaan vain dict-avaimet ja list-indeksit (ei attribuutteja),
eika mikaan syote nosta poikkeusta ulos. Vain stdlib, ei verkkoa, ei mallikutsuja. Moduulia ei ole viela kytketty
silmukkaan (aivo/agentti/silmukka.py); kytkenta on oma tehtavansa.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, List, Optional, Set, Tuple

PERUSTELU_MAX = 4000      # merkkia
VIITTEITA_MAX = 20
SYVYYS_MAX = 4            # polun askelia: avaimet + indeksit (palvelut[0].versio = 3)
VAITE_MAX_MERKKIA = 400
LOKIVIITTEITA_MAX = 1000  # annetuista lokiviitteista luetaan enintaan nain monta

# Viitteen etsinta: vain ehdokkaat, muoto tarkistetaan erikseen fullmatchilla.
_VIITE_ETSI = re.compile(r"\[(rivi|loki):((?:[^\[\]\n]|\[[0-9]{0,6}\]){0,300})\]")
_OSA = re.compile(r"([a-z0-9][a-z0-9_-]{0,63})((?:\[[0-9]{1,4}\])*)")
_INDEKSI = re.compile(r"\[([0-9]{1,4})\]")
_LOKI = re.compile(r"askel\s+([0-9]{1,6})\s+([A-Za-z0-9][A-Za-z0-9_.-]{0,63})")
_VERSIO = re.compile(r"(?<![0-9.])[0-9]+(?:\.[0-9]+)+[A-Za-z0-9]*")

OHJE = ("Perustele seuraava komento viittaamalla koneprofiiliin muodossa [rivi: palvelut[0].versio] "
        "tai aiemman askeleen lokiin muodossa [loki: askel 3 nimi].")


@dataclass
class Viite:
    laji: str                     # "rivi" tai "loki"
    raaka: str                    # viitteen teksti hakasulkeiden sisalla (vain mallin tekstia)
    alku: int
    loppu: int
    polku: Optional[Tuple[Any, ...]] = None    # rivi: ("palvelut", 0, "versio")
    loki: Optional[Tuple[int, str]] = None     # loki: (askel, nimi)
    virhe: str = ""                            # muotovirhe; tyhja = muoto kelpaa


@dataclass
class Tulos:
    ok: bool
    huomautus: str = ""
    viitteet: List[Viite] = field(default_factory=list)


def _jasenna_polku(teksti: str) -> Tuple[Optional[Tuple[Any, ...]], str]:
    osat: List[Any] = []
    for osa in teksti.split("."):
        m = _OSA.fullmatch(osa)
        if not m:
            return None, "polun muoto ei kelpaa"
        osat.append(m.group(1))
        osat.extend(int(i) for i in _INDEKSI.findall(m.group(2)))
        if len(osat) > SYVYYS_MAX:
            return None, "polku on liian syva (enintaan %d askelta)" % SYVYYS_MAX
    return tuple(osat), ""


def _nayta_polku(polku: Tuple[Any, ...]) -> str:
    teksti = ""
    for osa in polku:
        teksti += "[%d]" % osa if type(osa) is int else ("." if teksti else "") + osa
    return teksti


def poimi(teksti: Any) -> List[Viite]:
    """Perustelun viitteet jarjestyksessa. Muodoltaan kelvottomat palautetaan virhe-kentan kanssa."""
    if not isinstance(teksti, str):
        return []
    tulos: List[Viite] = []
    for m in _VIITE_ETSI.finditer(teksti[:PERUSTELU_MAX + 1]):
        laji, raaka = m.group(1), m.group(2).strip()
        v = Viite(laji=laji, raaka=raaka, alku=m.start(), loppu=m.end())
        if laji == "rivi":
            v.polku, v.virhe = _jasenna_polku(raaka)
        else:
            lm = _LOKI.fullmatch(raaka)
            if lm:
                v.loki = (int(lm.group(1)), lm.group(2))
            else:
                v.virhe = "lokiviitteen muoto ei kelpaa"
        tulos.append(v)
    return tulos


_PUUTTUU = object()


def _hae(profiili: Any, polku: Tuple[Any, ...]) -> Any:
    arvo = profiili
    for osa in polku:
        if type(osa) is int:
            if type(arvo) is not list or osa >= len(arvo):
                return _PUUTTUU
        elif type(arvo) is not dict or osa not in arvo:
            return _PUUTTUU
        arvo = arvo[osa]
    return arvo


def _tyhja(arvo: Any) -> bool:
    return arvo is None or (type(arvo) in (str, list, dict) and not arvo) or (type(arvo) is str and not arvo.strip())


def _tekstiksi(arvo: Any, syvyys: int = 0) -> str:
    """Arvon tekstit versiotunnisteen hakua varten (rajattu syvyys, ei repr-kutsuja vieraille olioille)."""
    if type(arvo) in (str, int, float, bool):
        return str(arvo)
    if syvyys >= SYVYYS_MAX:
        return ""
    if type(arvo) is list:
        return "\n".join(_tekstiksi(x, syvyys + 1) for x in arvo[:100])
    if type(arvo) is dict:
        return "\n".join(_tekstiksi(x, syvyys + 1) for x in list(arvo.values())[:100])
    return ""


def _versiot(teksti: str) -> List[str]:
    return list(dict.fromkeys(_VERSIO.findall(teksti)))


def _esiintyy(versio: str, kentta: str) -> bool:
    return re.search(r"(?<![0-9.])%s(?![0-9])" % re.escape(versio), kentta) is not None


def _lokiavaimet(lokiviitteet: Any) -> Set[Tuple[int, str]]:
    avaimet: Set[Tuple[int, str]] = set()
    if lokiviitteet is None or isinstance(lokiviitteet, (str, bytes, dict)):
        return avaimet
    try:
        alkiot = iter(lokiviitteet)
    except TypeError:
        return avaimet
    for i, x in enumerate(alkiot):
        if i >= LOKIVIITTEITA_MAX:
            break
        if type(x) is dict:
            askel, nimi = x.get("askel"), x.get("nimi")
        elif type(x) is tuple and len(x) >= 2:
            askel, nimi = x[0], x[1]
        else:
            askel, nimi = getattr(x, "askel", None), getattr(x, "nimi", None)
        if type(askel) is int and type(nimi) is str:
            avaimet.add((askel, nimi))
    return avaimet


def _huomautus(syyt: List[str]) -> str:
    return "askelviite ei kelpaa: " + "; ".join(syyt[:5]) + (" ym." if len(syyt) > 5 else "") + ". " + OHJE


def tarkista(perustelu: Any, profiili: Any, lokiviitteet: Optional[Iterable[Any]] = None) -> Tulos:
    """Tarkistaa perustelun viitteet. Ei koskaan nosta poikkeusta."""
    try:
        return _tarkista(perustelu, profiili, lokiviitteet)
    except Exception as e:  # puolustava reuna: mallin teksti tai outo profiili ei saa kaataa silmukkaa
        return Tulos(ok=False, huomautus=_huomautus(["tarkistus epaonnistui (%s)" % type(e).__name__]))


def _tarkista(perustelu: Any, profiili: Any, lokiviitteet: Any) -> Tulos:
    if not isinstance(perustelu, str):
        return Tulos(ok=False, huomautus=_huomautus(["perustelu ei ole teksti"]))
    if len(perustelu) > PERUSTELU_MAX:
        return Tulos(ok=False, huomautus=_huomautus(["perustelu on liian pitka (enintaan %d merkkia)" % PERUSTELU_MAX]))
    viitteet = poimi(perustelu)
    if not viitteet:
        return Tulos(ok=False, huomautus=_huomautus(["perustelussa ei ole viitetta"]))
    if len(viitteet) > VIITTEITA_MAX:
        return Tulos(ok=False, huomautus=_huomautus(["viitteita on liikaa (enintaan %d)" % VIITTEITA_MAX]),
                     viitteet=viitteet)
    lokit = _lokiavaimet(lokiviitteet)
    syyt: List[str] = []
    edellinen_loppu = 0
    for n, v in enumerate(viitteet, 1):
        vaite_alku = max(edellinen_loppu, perustelu.rfind("\n", 0, v.alku) + 1, v.alku - VAITE_MAX_MERKKIA)
        vaite = perustelu[vaite_alku:v.alku]
        edellinen_loppu = v.loppu
        if v.virhe:
            syyt.append("viite %d: %s" % (n, v.virhe))
            continue
        if v.laji == "loki":
            if v.loki not in lokit:
                # askel ja nimi on jo tarkistettu tiukalla lausekkeella, joten ne voi nayttaa
                syyt.append("viite %d: lokiviitetta askel %d %s ei ole aiemmissa askelissa" % (n, v.loki[0], v.loki[1]))
            continue
        nimi = _nayta_polku(v.polku)
        arvo = _hae(profiili, v.polku)
        if arvo is _PUUTTUU:
            syyt.append("viite %d: kenttaa %s ei ole koneprofiilissa" % (n, nimi))
            continue
        if _tyhja(arvo):
            syyt.append("viite %d: kentta %s on tyhja" % (n, nimi))
            continue
        kentta = _tekstiksi(arvo)
        puuttuvat = [x for x in _versiot(vaite) if not _esiintyy(x, kentta)]
        if puuttuvat:
            syyt.append("viite %d: perustelun mainitsema versio ei esiinny kentassa %s" % (n, nimi))
    if syyt:
        return Tulos(ok=False, huomautus=_huomautus(syyt), viitteet=viitteet)
    return Tulos(ok=True, viitteet=viitteet)
