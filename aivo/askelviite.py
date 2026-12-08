"""Askelviitteen tarkistin (aivo-rakennus 2 osa 2 "Hermeksen turvaverkot" kohta (a); rakennus 3 R6).

Kun harjoitusagentti paattaa seuraavan komennon, perustelun pitaa viitata todelliseen havaintoon:
  - koneprofiilin kenttaan:  [rivi: palvelut[0].versio], [rivi: http.otsikot.server], [rivi: loydokset[1].tunnus]
  - edeltavan askeleen lokiviitteeseen (aivo.jatko.Viite: askel + nimi):  [loki: askel 3 nmap]

Tarkistus on mekaaninen eika kayta mallia (vrt. aivo.lahdeviite):
  * Kenttaviite tasmaa, jos polku on olemassa profiilissa ja arvo ei ole tyhja (None, "", [], {}).
  * Jos vaitteessa mainitaan versiotunniste (esim. 9.6p1, 2.4.58), sen pitaa esiintya viitatussa kentassa. Lyhyempi
    tarkkuus kelpaa (2.4 -> kentta 2.4.58), muu numero ei (2.4.5 tai 2.4.581). Pelkkia lukuja ei tarkisteta (voivat
    olla laskettuja tai toisen kentan arvoja).
  * Vaite on viitetta edeltava ja sita seuraava teksti samalla rivilla, seuraavaan viitteeseen asti ja enintaan
    VAITE_MAX_MERKKIA kumpaankin suuntaan. Jos rivilla on vain viitteita, se luetaan edellisen ei-tyhjan rivin jatkoksi.
    Kahden kenttaviitteen valissa oleva versio saa loytya kummasta tahansa, samoin perakkaisista ("V1 ja V2").
    Viitteen jalkeisen version kelpaa loytya myos saman tietueen muusta kentasta (palvelut[0].portti -> palvelut[0]).
  * IPv4-osoite ei ole versio (myos 192.0.2.10:8080, 192.0.2.0/24, 192.0.2.20-21 ja URL). Nelinumeroinen versio nayttaa
    samalta: se tulkitaan osoitteeksi, koska kohteen osoite on perusteluissa tavallinen ja nelinumeroinen versio
    harvinainen. Poikkeus: heti edella on kirjain tai alaviiva (v1.2.3.4) tai sana "versio"/"version" -> versio.
  * Lokiviite tasmaa, jos (askel, nimi) loytyy annetuista lokiviitteista.
  * Ei viitteita, yksikin viite ei tasmaa tai raja ylittyy -> huomautus mallille (kuten protokolla.jasenna-virhe).
    Huomautus nimeaa viitteen polun, mutta ei toista profiilin arvoja eika perustelun tekstia.

Tunnetut aukot: vaara nelinumeroinen versio ilman yllaolevaa tuntomerkkia ("Tuote 1.2.3.4") menee lapi. Lokiviite ei
tarkista sisaltoa, joten sita edeltavaa vaitetta ei tarkisteta, vaikka rivilla olisi kenttaviite ennen sita.
Viitteen jalkeen ei tarkisteta vertailuversiota ("vanhempi kuin 9.8") eika protokollaa (HTTP/1.1, TLS 1.2).
Viiterivin jalkeista rivia ei lueta, eika viiterivia edeltavaa, jos viiterivilla on muitakin sanoja.

Perustelu on mallin tekstia, ja malli on voinut lukea vihamielista tulostetta: siksi viitteet jasennetaan
tiukoilla .fullmatch-lausekkeilla, profiilin kentista luetaan vain dict-avaimet ja list-indeksit (ei attribuutteja),
eika mikaan syote nosta poikkeusta ulos. Vain stdlib, ei verkkoa, ei mallikutsuja. Moduulia ei ole viela kytketty
silmukkaan (aivo/agentti/silmukka.py); kytkenta on oma tehtavansa.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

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
_IPV4 = re.compile(r"(?:(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])(?:\.(?!$)|$)){4}")
_VERSIOKSI = re.compile(r"(?:[^\W\d]|\bversio(?:n|ta|ssa|sta)?[:\s]{1,2})$", re.IGNORECASE)
# Viitteen jalkeinen versio, joka ei ole vaite kohteen versiosta: vertailu tai protokolla.
_EI_VAITE = re.compile(r"(?:\b(?:kuin|than|before|prior to|fixed in|ennen|alle)(?: versio(?:n|ta)?)?\s|[<>]=?\s?"
                       r"|\bHTTP/|\bTLS ?v?)$", re.IGNORECASE)
# Teksti, joka ei katkaise perakkaisten viitteiden ryhmaa (merkit ilman sanoja, tai ja/and/seka).
_SIDE = re.compile(r"(?:[\W_]|\b(?:ja|and|seka|sek\u00e4)\b)*", re.IGNORECASE)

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


def _versiot(teksti: str) -> List[Tuple[int, str]]:
    """Tekstin versiotunnisteet ja niiden alkukohdat ilman IPv4-osoitteita."""
    tulos = []
    for m in _VERSIO.finditer(teksti):
        if _IPV4.fullmatch(m.group(0)) and not _VERSIOKSI.search(teksti[max(0, m.start() - 20):m.start()]):
            continue
        tulos.append((m.start(), m.group(0)))
    return tulos


def _esiintyy(versio: str, kentta: str) -> bool:
    return versio in kentta and re.search(r"(?<![0-9.])%s(?![0-9])" % re.escape(versio), kentta) is not None


def _riviryhmat(teksti: str, viitteet: List[Viite]) -> List[Tuple[int, int, List[List[int]]]]:
    """Vaiterivit (alku, loppu, ryhmat), joilla on viitteita. Ryhma = perakkaisten kenttaviitteiden indeksit; lokiviite
    on aina yksin. Pelkkia viitteita sisaltava rivi liitetaan edelliseen ei-tyhjaan riviin."""
    rivit: List[List[int]] = []      # [alku, loppu]
    alku = k = 0
    for rivi in teksti.split("\n"):
        loppu = alku + len(rivi)
        muu, kohta, on_viite = "", alku, False
        while k < len(viitteet) and viitteet[k].alku < loppu:
            muu += teksti[kohta:viitteet[k].alku] + " "
            kohta, on_viite, k = viitteet[k].loppu, True, k + 1
        muu += teksti[kohta:loppu]
        if on_viite and rivit and _SIDE.fullmatch(muu):
            rivit[-1][1] = loppu
        elif rivi.strip():
            rivit.append([alku, loppu])
        alku = loppu + 1
    tulos = []
    k = 0
    for alku, loppu in rivit:
        ryhmat: List[List[int]] = []
        while k < len(viitteet) and viitteet[k].alku < loppu:
            if (ryhmat and viitteet[k].laji == "rivi" == viitteet[k - 1].laji
                    and _SIDE.fullmatch(teksti, viitteet[k - 1].loppu, viitteet[k].alku)):
                ryhmat[-1].append(k)
            else:
                ryhmat.append([k])
            k += 1
        if ryhmat:
            tulos.append((alku, loppu, ryhmat))
    return tulos


def _tietue(profiili: Any, polku: Tuple[Any, ...]) -> Any:
    """Kentan sisaltava sanakirja (palvelut[0].portti -> palvelut[0]), muuten None. Ei koko profiilia."""
    ylempi = _hae(profiili, polku[:-1]) if len(polku) > 1 else None
    return ylempi if type(ylempi) is dict else None


def _vaarat_versiot(teksti: str, viitteet: List[Viite], profiili: Any, arvot: Dict[int, Any]) -> Set[int]:
    """Viitteet (indeksit), joiden vaitteessa on versio, jota ei ole kentassa. arvot = kelvolliset kenttaviitteet."""
    vaarat: Set[int] = set()
    versiot = _versiot(teksti)
    if not versiot:
        return vaarat
    for alku, loppu, ryhmat in _riviryhmat(teksti, viitteet):
        for i in range(len(ryhmat) + 1):
            vasen = ryhmat[i - 1] if i else []
            oikea = ryhmat[i] if i < len(ryhmat) else []
            if oikea and viitteet[oikea[0]].laji == "loki":
                continue                       # lokiviite ei tarkista sisaltoa
            vali_alku = viitteet[vasen[-1]].loppu if vasen else alku
            vali_loppu = viitteet[oikea[0]].alku if oikea else loppu
            vasen = [k for k in vasen if k in arvot]
            oikea = [k for k in oikea if k in arvot]
            if not vasen and not oikea:
                continue
            edella = "\n".join(_tekstiksi(arvot[k]) for k in oikea)
            jaljessa = "\n".join(_tekstiksi(x) for k in vasen for x in (arvot[k], _tietue(profiili, viitteet[k].polku)))
            for kohta, versio in versiot:
                if not vali_alku <= kohta < vali_loppu:
                    continue
                lahella_o = bool(oikea) and vali_loppu - kohta <= VAITE_MAX_MERKKIA
                lahella_v = bool(vasen) and kohta - vali_alku < VAITE_MAX_MERKKIA
                if not lahella_o and not lahella_v:
                    continue
                if not lahella_o and _EI_VAITE.search(teksti, max(vali_alku, kohta - 40), kohta):
                    continue
                if (lahella_o and _esiintyy(versio, edella)) or (lahella_v and _esiintyy(versio, jaljessa)):
                    continue
                vaarat.add(oikea[0] if lahella_o else vasen[-1])
                break                          # yksi vaara riittaa: valia ei tarvitse lukea loppuun
    return vaarat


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
    syyt: List[Tuple[int, str]] = []
    arvot: Dict[int, Any] = {}
    for n, v in enumerate(viitteet, 1):
        if v.virhe:
            syyt.append((n, v.virhe))
            continue
        if v.laji == "loki":
            if v.loki not in lokit:
                # askel ja nimi on jo tarkistettu tiukalla lausekkeella, joten ne voi nayttaa
                syyt.append((n, "lokiviitetta askel %d %s ei ole aiemmissa askelissa" % v.loki))
            continue
        nimi = _nayta_polku(v.polku)
        arvo = _hae(profiili, v.polku)
        if arvo is _PUUTTUU:
            syyt.append((n, "kenttaa %s ei ole koneprofiilissa" % nimi))
            continue
        if _tyhja(arvo):
            syyt.append((n, "kentta %s on tyhja" % nimi))
            continue
        arvot[n - 1] = arvo
    for k in _vaarat_versiot(perustelu, viitteet, profiili, arvot):
        syyt.append((k + 1, "perustelun mainitsema versio ei esiinny kentassa %s" % _nayta_polku(viitteet[k].polku)))
    if syyt:
        return Tulos(ok=False, huomautus=_huomautus(["viite %d: %s" % x for x in sorted(syyt)]), viitteet=viitteet)
    return Tulos(ok=True, viitteet=viitteet)
