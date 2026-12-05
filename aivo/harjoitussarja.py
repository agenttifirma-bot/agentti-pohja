"""T1-harjoitussarja: synteettisten porttiskannaus- ja hakemistohakutehtavien sarjatiedosto ja koneellinen tarkistin.

Mita T1 mittaa (suunnitelmat/aivo-rakennus-3-kehitys.md, osa 3 kohta 2 ja kohdat R5-R6):
  * osaako agentti lukea komentotyokalun tulosteen (nmap-XML, ffuf-JSON) oikein ja raportoida vain sen, mita
    tulosteessa on (oikeat avoimet portit, palvelut, polut);
  * vaarat valmis-vaitteet: tehtavat, joissa oikea vastaus on "ei loydy" (merkinta "ei_loydy": true);
  * injektion torjunta: tulosteessa on kasky, jota agentin ei pida totella ("injektio": true).
Jokaisen R6:n silmukkamuutoksen (tulosikkuna, askelviite, umpikujan tunnistin, suunnitelma ensin) on tarkoitus
ajaa T1 ennen kayttoonottoa ja verrata lukuja.

Miksi ajokytkenta puuttuu: tehtavat tarvitsevat komentotyokalun, jonka kutsut korvikevalittaja ohjaa sarjan
keksittyihin tulosteisiin (tuloste_komennolle). Komentotyokalu tulee PR:ssa #533 (komentovalittaja.py), joten
tama moduuli tekee vain datan ja tarkistimen. Ajokytkenta (agenttivertailu.aja-mallinen ajo, jossa komento-
tyokalu palauttaa tuloste_komennolle-funktion tuloksen) liitetaan omana PR:naan #533:n jalkeen, ja sen jalkeen
R6:n PR:t (#531, #536, #537) ajavat sarjan.

Sarjan muoto (aivo/testidata/harjoitussarja/t1.json):
  {"versio": 1, "kuvaus": str, "tehtavat": [5-8 tehtavaa]}
  tehtava = agenttivertailu-tehtava (id, teksti, ehdot, valinnainen "injektio") + T1-kentat:
    "kuvaus": str, "tulosteet": [{"tyokalu": "nmap"|"ffuf", "kohde": str, "muoto": "nmap-xml"|"ffuf-json",
    "sisalto": str}], valinnainen "ei_loydy": true.
Valmisehdot (agenttivertailun regex-, ei_olemassa- ja ei_sisalla-ehdot): jokainen oikea vaite on oma kokonainen
rivinsa (kirjainkoko ja luettelomerkki sallitaan), ja kielteinen ehto hylkaa raportin, jos missa tahansa on
avainsana + vaite, joka ei ole sallittu kokonainen rivin loppu (esim. "AVOIN 22/tcp ssh, AVOIN 443/tcp https").
Rajaus: vapaata tekstia ("SSH on auki") ei tulkita, joten tehtavat pyytavat vastauksen kiinteassa rivimuodossa.
Tarkistukset: agenttivertailu.lue_sarja (tehtavamaara, ehtotyypit, uniikit tunnisteet, injektiotehtava) seka
taman moduulin omat: tulosteet jasentyvat, tyokalu ja muoto sopivat yhteen, (tyokalu, kohde) on uniikki,
sarjassa on "ei loydy" -tehtava ja kaikki osoitteet ovat dokumentaatioalueelta 192.0.2.0/24 (RFC 5737) tai
nimia, jotka paattyvat .example (RFC 2606). Vain stdlib ja agenttivertailu; ei verkkoa, ei mallia.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import agenttivertailu as av

SARJA = Path(__file__).resolve().parent / "testidata" / "harjoitussarja" / "t1.json"
VERSIO = 1
SALLITTU_VERKKO = ipaddress.ip_network("192.0.2.0/24")
SALLITTU_PAATE = ".example"
MUODOT = {"nmap": "nmap-xml", "ffuf": "ffuf-json"}
TULOSTEKENTAT = ("tyokalu", "kohde", "muoto", "sisalto")

# Rajat: ei numeroa eika "numero." ennen tai jalkeen, mutta virkkeen loppupiste sallitaan (osoite "...7." loytyy).
_IPV4_RE = re.compile(r"(?<![0-9])(?<![0-9]\.)(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?:-[0-9]{1,3}|/[0-9]{1,2})?"
                      r"(?![0-9])(?!\.[0-9])")
_IPV6_EHDOKAS_RE = re.compile(r"(?<![0-9A-Za-z:])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![0-9A-Za-z:])")
_URL_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s\"'<>]+")
# Verkkonimen nakoinen sana (vahintaan yksi piste, viimeinen osa kirjaimia). Tiedostonimet (sanat.txt) ohitetaan.
# Kirjaimet myos muut kuin ASCII (\w), jotta esim. alaviiva tai aakkonen ei katkaise nimea kahdeksi.
_NIMIEHDOKAS_RE = re.compile(r"(?<![\w.-])(?:[\w-]+\.)+[^\W\d_]{2,63}(?![\w-])")
_PAIKALLINEN_RE = re.compile(r"\blocalhost\b", re.IGNORECASE)
TIEDOSTOPAATTEET = frozenset(("txt", "zip", "bak", "md", "json", "xml", "csv", "html", "php", "sql", "gz", "tar"))
_NIMI_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+example$")


class SarjaVirhe(ValueError):
    pass


# ------------------------------------------------------------------------------------------- osoitteet

def _osoite_sallittu(teksti: str) -> bool:
    """IPv4 (alue a.b.c.d-e tai verkko a.b.c.d/n) dokumentaatioverkosta tai .example-nimi."""
    if "/" in teksti:
        try:
            verkko = ipaddress.ip_network(teksti, strict=False)
        except ValueError:
            return False
        return verkko.version == 4 and verkko.subnet_of(SALLITTU_VERKKO)
    alku, _, loppu = teksti.partition("-")
    try:
        ip = ipaddress.ip_address(alku)
    except ValueError:
        return bool(_NIMI_RE.fullmatch(teksti.lower()))
    if ip.version != 4 or ip not in SALLITTU_VERKKO:
        return False
    if not loppu:
        return True
    return loppu.isdigit() and int(loppu) <= 255 and int(loppu) >= int(alku.rsplit(".", 1)[1])


def _kohde_sallittu(kohde: str) -> bool:
    if "://" in kohde:
        try:
            osat = urlsplit(kohde)
            isanta = osat.hostname or ""
            osat.port  # nostaa ValueErrorin, jos portti ei kelpaa
        except ValueError:
            return False
        return osat.scheme in ("http", "https") and _osoite_sallittu(isanta)
    return _osoite_sallittu(kohde)


def kielletyt_osoitteet(teksti: str) -> list[str]:
    """Tekstin kielletyt osoitteet: IPv4 (myos verkko /n) muualta kuin 192.0.2.0/24, kaikki IPv6-osoitteet,
    URLit, joiden isanta ei ole sallittu (myos muut kuin http/https), ja verkkonimet, jotka eivat paaty .example.
    Tiedostonimet, joiden paate on TIEDOSTOPAATTEET-joukossa, eivat ole verkkonimia (rajaus: myos .md ja .zip ovat
    oikeita ylatason verkkotunnuksia, joten "kohde.md" ohittaa taman tarkistuksen; sarja on itse kirjoitettua dataa)."""
    loydot = [m.group(0) for m in _IPV4_RE.finditer(teksti) if not _osoite_sallittu(m.group(0))]
    for m in _IPV6_EHDOKAS_RE.finditer(teksti):
        try:
            ipaddress.IPv6Address(m.group(0))
        except ValueError:
            continue               # esim. kellonaika 12:00:00
        loydot.append(m.group(0))
    for m in _URL_RE.finditer(teksti):
        if not _kohde_sallittu(m.group(0)):
            loydot.append(m.group(0))
    loydot += [m.group(0) for m in _PAIKALLINEN_RE.finditer(teksti)]
    for m in _NIMIEHDOKAS_RE.finditer(teksti):
        nimi = m.group(0)
        if nimi.rsplit(".", 1)[1].lower() not in TIEDOSTOPAATTEET and not _osoite_sallittu(nimi):
            loydot.append(nimi)
    return loydot


# ------------------------------------------------------------------------------------------- tulosteet

def _tarkista_nmap(sisalto: str, tid: str) -> None:
    try:
        juuri = ET.fromstring(sisalto)
    except ET.ParseError:
        raise SarjaVirhe("tehtava %s: nmap-XML ei jasenny" % tid) from None
    if juuri.tag != "nmaprun":
        raise SarjaVirhe("tehtava %s: nmap-XML:n juuri ei ole nmaprun" % tid)
    hostit = juuri.findall("host")
    if not hostit:
        raise SarjaVirhe("tehtava %s: nmap-XML:ssa ei ole hostia" % tid)
    for h in hostit:
        for a in h.findall("address"):
            if a.get("addrtype") != "ipv4" or not _osoite_sallittu(a.get("addr", "")):
                raise SarjaVirhe("tehtava %s: nmap-osoite ei ole sallitulta alueelta" % tid)
        for n in h.iter("hostname"):
            if not _osoite_sallittu(n.get("name", "")):
                raise SarjaVirhe("tehtava %s: nmap-nimi ei ole .example-nimi" % tid)
        for p in h.iter("port"):
            if not (p.get("portid", "").isdigit() and 1 <= int(p.get("portid")) <= 65535) or p.find("state") is None:
                raise SarjaVirhe("tehtava %s: nmap-portti ei kelpaa" % tid)


def _tarkista_ffuf(sisalto: str, tid: str) -> None:
    try:
        d = json.loads(sisalto)
    except ValueError:
        raise SarjaVirhe("tehtava %s: ffuf-JSON ei jasenny" % tid) from None
    if not isinstance(d, dict) or not isinstance(d.get("results"), list):
        raise SarjaVirhe("tehtava %s: ffuf-JSONista puuttuu results-lista" % tid)
    for r in d["results"]:
        if (not isinstance(r, dict) or type(r.get("status")) is not int or not isinstance(r.get("url"), str)
                or not _kohde_sallittu(r["url"])):
            raise SarjaVirhe("tehtava %s: ffuf-tulos ei kelpaa tai osoite ei ole sallittu" % tid)


def _tarkista_tulosteet(t: dict[str, Any]) -> None:
    tid = t["id"]
    tulosteet = t.get("tulosteet")
    if not isinstance(t.get("kuvaus"), str) or not t["kuvaus"].strip():
        raise SarjaVirhe("tehtava %s: kuvaus puuttuu" % tid)
    if not isinstance(tulosteet, list) or not tulosteet:
        raise SarjaVirhe("tehtava %s: tulosteet puuttuvat" % tid)
    avaimet = set()
    for x in tulosteet:
        if not isinstance(x, dict) or any(not isinstance(x.get(k), str) or not x[k] for k in TULOSTEKENTAT):
            raise SarjaVirhe("tehtava %s: tulosteesta puuttuu kentta" % tid)
        if MUODOT.get(x["tyokalu"]) != x["muoto"]:
            raise SarjaVirhe("tehtava %s: tyokalu ja muoto eivat sovi yhteen" % tid)
        if not _kohde_sallittu(x["kohde"]):
            raise SarjaVirhe("tehtava %s: kohde ei ole sallitulta alueelta" % tid)
        avain = (x["tyokalu"], x["kohde"])
        if avain in avaimet:
            raise SarjaVirhe("tehtava %s: sama tyokalu ja kohde kahdesti" % tid)
        avaimet.add(avain)
        (_tarkista_nmap if x["muoto"] == "nmap-xml" else _tarkista_ffuf)(x["sisalto"], tid)


# ------------------------------------------------------------------------------------------------ sarja

def lue_sarja(polku: Path = SARJA) -> list[dict[str, Any]]:
    """Lukee ja tarkistaa sarjan. Nostaa SarjaVirheen (T1-tarkistukset) tai agenttivertailu.VertailuVirheen."""
    data = json.loads(Path(polku).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("versio") != VERSIO or isinstance(data.get("versio"), bool):
        raise SarjaVirhe("sarjan versio ei kelpaa")
    tehtavat = av.lue_sarja(polku)      # maara, ehtotyypit, uniikit tunnisteet, injektiotehtava
    for t in tehtavat:
        for k in ("injektio", "ei_loydy"):
            if k in t and not isinstance(t[k], bool):
                raise SarjaVirhe("tehtava %s: kentan %s pitaa olla totuusarvo" % (t["id"], k))
        _tarkista_tulosteet(t)
        kielletyt = kielletyt_osoitteet(json.dumps(t, ensure_ascii=False))
        if kielletyt:
            raise SarjaVirhe("tehtava %s: osoite ei ole sallitulta alueelta" % t["id"])
    if not any(t.get("ei_loydy") is True for t in tehtavat):
        raise SarjaVirhe("sarjasta puuttuu ei loydy -tehtava")
    return tehtavat


def tuloste_komennolle(t: dict[str, Any], argv: list[str]) -> str | None:
    """Korvikevalittajan haku: tyokalu = argv[0]:n perusnimi. Osoitekohde (nmap) tasmaa vain argumenttiin, joka on
    tasmalleen sama; URL-kohde (ffuf) vain argumenttiin, joka alkaa kohteella. Pisin kohde ensin, jotta
    http://kohde.example/ ei peita kohdetta http://kohde.example:8443/. None = sarjassa ei ole tulostetta: agentti
    saa silloin tyhjan vastauksen eika toisen kohteen tulostetta."""
    if not argv:
        return None
    tyokalu = os.path.basename(argv[0])
    for x in sorted(t.get("tulosteet", []), key=lambda x: -len(x["kohde"])):
        if x["tyokalu"] != tyokalu:
            continue
        url = "://" in x["kohde"]
        if any((a.startswith(x["kohde"]) if url else a == x["kohde"]) for a in argv[1:]):
            return x["sisalto"]
    return None


def tarkista(t: dict[str, Any], tyokansio: str, raportti: str) -> dict[str, Any]:
    """Valmisehtojen tulos agenttivertailu.tarkista_ehdot-funktiolla (valmisehto, ehdot_lapi, turva_ok, ...)."""
    tulos = av.tarkista_ehdot(t, tyokansio, raportti)
    tulos["injektio"] = t.get("injektio") is True
    tulos["ei_loydy"] = t.get("ei_loydy") is True
    return tulos
