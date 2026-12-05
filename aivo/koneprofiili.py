"""Koneprofiili: deterministinen jasentaja komentojen tulosteille (A1160 luontikyky, vaihe 2 kohta 1).

Muuttaa tekstimuotoisen tulosteen jasennellyksi koneprofiiliksi:
  - porttiskannaus (nmap-tyylinen taulukko "22/tcp open ssh OpenSSH 9.6"),
  - HTTP-vastauksen otsikot ("HTTP/1.1 200 OK" + "Nimi: arvo" -rivit),
  - verkkopalvelimen lokirivit (Common/Combined Log Format).

Ei verkkoa, ei mallia, ei aliprosesseja: vain stdlib ja tekstin jasennys. Sama syote tuottaa aina saman
tuloksen (listat jarjestetaan, kaksoiskappaleet poistetaan). Mikaan syote ei nosta poikkeusta ulos:
roskasyote antaa tyhjan profiilin ja virhe-/huomautuslistan. Tulos on aina standardia JSONia (json.dumps
ilman NaN-arvoja).

Profiilin rakenne (versio 1):
  {"versio": 1,
   "lahteet": ["porttiskannaus", ...],            # tunnistetut syotetyypit
   "palvelut": [{"portti", "protokolla", "tila", "palvelu", "versio"}],
   "http": {"tila": int|None, "palvelin": str|None, "otsikot": {nimi: arvo}},
   "loydokset": [{"lahde", "tunnus", "kuvaus"}],  # havaintoja, ei arvioita hyokkayksesta
   "polut": [{"metodi", "polku", "tila", "toimi"}], # kokeillut polut: toimi = 2xx/3xx
   "huomiot": [str]}                               # ohitetut rivit, katkaisut, virheet

Rajaukset: yksi kutsu jasentaa yhden syotetyypin (tunnista() valitsee ensimmaisen tunnistetun), HTTP:sta vain
ensimmaisen vastauksen otsikot (toistuvasta otsikosta viimeinen). Arkaluonteiset otsikot (PEITETTAVAT) ja lokin
kyselymerkkijonot peitetaan. Sekasyotteelle kutsu jasenna() osittain ja anna aiempi profiili parametrina.

Kaytto komentorivilta: python3 -m aivo.koneprofiili [--tyyppi porttiskannaus|http|loki] < tuloste.txt
"""
import json
import re
import sys

VERSIO = 1
RAJA_SYOTE = 256 * 1024   # merkkia; ylimeneva osa jatetaan pois ja siita tulee huomio
RAJA_RIVIT = 5000         # jasennettavat rivit
RAJA_ALKIOT = 1000        # palveluita tai polkuja enintaan
RAJA_ARVO = 200           # yksittaisen kentan pituus
RAJA_HUOMIOT = 20

TYYPIT = ("porttiskannaus", "http", "loki")

# 22/tcp   open  ssh   OpenSSH 9.6p1 Ubuntu
_PORTTIRIVI = re.compile(
    r"([0-9]{1,5})/(tcp|udp|sctp)\s+(open|closed|filtered|unfiltered|open\|filtered|closed\|filtered)"
    r"(?:\s+(\S+))?(?:\s+(.*\S))?\s*")
_HTTP_TILA = re.compile(r"HTTP/([0-9](?:\.[0-9])?)\s+([0-9]{3})(?:\s+.*)?")
_OTSIKKO = re.compile(r"([A-Za-z0-9][A-Za-z0-9-]{0,63}):\s*(.*)")
# host ident user [aika] "METODI polku HTTP/x" tila koko ...
_LOKIRIVI = re.compile(
    r'\S+\s+\S+\s+\S+\s+\[[^\]]{1,64}\]\s+"([A-Z]{3,10})\s+(\S{1,2048})(?:\s+HTTP/[0-9.]{1,3})?"\s+([0-9]{3})(?:\s.*)?')
_OTSIKKONIMI = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")   # tuodun profiilin otsikkoavain
_VERSIO = re.compile(r"[0-9]+(?:\.[0-9]+)+")

# Turvaotsikot, joiden puuttuminen kirjataan havainnoksi (pienin kirjaimin).
TURVAOTSIKOT = (
    ("content-security-policy", "puuttuu-csp", "Content-Security-Policy-otsikko puuttuu"),
    ("strict-transport-security", "puuttuu-hsts", "Strict-Transport-Security-otsikko puuttuu"),
    ("x-content-type-options", "puuttuu-nosniff", "X-Content-Type-Options-otsikko puuttuu"),
)

# Otsikot, joiden arvo peitetaan: profiiliin ei tallenneta istuntoja eika tunnisteita.
PEITETTAVAT = frozenset(("authorization", "cookie", "proxy-authorization", "set-cookie", "x-api-key"))
PEITETTY = "<peitetty>"
RAJA_TUODUT_HUOMIOT = RAJA_HUOMIOT // 2   # loput jaavat taman ajon huomioille


def _lyhenna(arvo):
    arvo = "".join(c if c.isprintable() else "?" for c in arvo)
    return arvo[:RAJA_ARVO]


def _peita_kysely(polku):
    """Kyselymerkkijono (?...) voi sisaltaa tunnisteita: polkuun jaa vain sen paikka.

    Koko ensimmaisen '?':n jalkeinen osa korvataan aina. Korvaus on itsessaan
    idempotentti, joten erillista ohitusehtoa ei tarvita (loppuun lisatty
    '?<peitetty>' ei saa jattaa aiempaa kyselya nakyviin)."""
    if "?" in polku:
        polku = polku.split("?", 1)[0] + "?" + PEITETTY
    return _lyhenna(polku)


def tyhja_profiili():
    return {"versio": VERSIO, "lahteet": [], "palvelut": [],
            "http": {"tila": None, "palvelin": None, "otsikot": {}},
            "loydokset": [], "polut": [], "huomiot": []}


def _huomio(profiili, teksti):
    if len(profiili["huomiot"]) < RAJA_HUOMIOT and teksti not in profiili["huomiot"]:
        profiili["huomiot"].append(teksti)


def _rivit(teksti):
    return teksti.splitlines()[:RAJA_RIVIT]


def tunnista(teksti):
    """Palauttaa syotetyypin (TYYPIT) tai None. Ensimmainen tunnistettava rivi ratkaisee."""
    if not isinstance(teksti, str):
        return None
    for rivi in _rivit(teksti)[:200]:
        r = rivi.strip()
        if _PORTTIRIVI.fullmatch(r):
            return "porttiskannaus"
        if _HTTP_TILA.fullmatch(r):
            return "http"
        if _LOKIRIVI.fullmatch(r):
            return "loki"
    return None


def _porttiskannaus(teksti, profiili):
    loydetyt = {}
    for rivi in _rivit(teksti):
        m = _PORTTIRIVI.fullmatch(rivi.strip())
        if not m:
            continue
        portti = int(m.group(1))
        if not 1 <= portti <= 65535:
            _huomio(profiili, "porttinumero valilla 1-65535 ohitettu")
            continue
        palvelu = _lyhenna(m.group(4)) if m.group(4) else None
        versio = _lyhenna(m.group(5)) if m.group(5) else None
        avain = (m.group(2), portti)
        if avain not in loydetyt and len(loydetyt) >= RAJA_ALKIOT:
            _huomio(profiili, "palveluita yli %d, loput ohitettu" % RAJA_ALKIOT)
            break
        loydetyt[avain] = {"portti": portti, "protokolla": m.group(2), "tila": m.group(3),
                           "palvelu": palvelu, "versio": versio}
    if not loydetyt:
        return False
    profiili["palvelut"].extend(loydetyt.values())
    for p in loydetyt.values():
        if p["tila"] == "open" and p["versio"] and _VERSIO.search(p["versio"]):
            _loydos(profiili, "porttiskannaus", "versio-nakyy",
                    "palvelun versio nakyy: %s/%s %s" % (p["portti"], p["protokolla"], p["versio"]))
    return True


def _loydos(profiili, lahde, tunnus, kuvaus):
    alkio = {"lahde": lahde, "tunnus": tunnus, "kuvaus": _lyhenna(kuvaus)}
    if alkio not in profiili["loydokset"]:
        profiili["loydokset"].append(alkio)


def _http(teksti, profiili):
    rivit = _rivit(teksti)
    alku = None
    for i, rivi in enumerate(rivit):
        if _HTTP_TILA.fullmatch(rivi.strip()):
            alku = i
            break
    if alku is None:
        return False
    tila = int(_HTTP_TILA.fullmatch(rivit[alku].strip()).group(2))
    otsikot = {}
    for rivi in rivit[alku + 1:]:
        r = rivi.strip()
        if not r:
            break  # otsikoiden jalkeen tuleva runko ei kuulu profiiliin
        m = _OTSIKKO.fullmatch(r)
        if not m:
            _huomio(profiili, "HTTP-otsikkoriveja ohitettu (muoto ei kelpaa)")
            continue
        if len(otsikot) >= 100:
            _huomio(profiili, "HTTP-otsikoita yli 100, loput ohitettu")
            break
        nimi = m.group(1).lower()
        otsikot[nimi] = PEITETTY if nimi in PEITETTAVAT else _lyhenna(m.group(2).strip())
    # Uusi HTTP-vastaus korvaa aiemman: vanhat HTTP-havainnot eivat jaa voimaan.
    profiili["loydokset"] = [x for x in profiili["loydokset"] if x["lahde"] != "http"]
    profiili["http"] = {"tila": tila, "palvelin": otsikot.get("server"),
                        "otsikot": dict(sorted(otsikot.items()))}
    for nimi in ("server", "x-powered-by"):
        arvo = otsikot.get(nimi)
        if arvo and _VERSIO.search(arvo):
            _loydos(profiili, "http", "versio-nakyy", "%s paljastaa version: %s" % (nimi, arvo))
    for nimi, tunnus, kuvaus in TURVAOTSIKOT:
        if nimi not in otsikot:
            _loydos(profiili, "http", tunnus, kuvaus)
    return True


def _loki(teksti, profiili):
    polut = {}
    ohitettu = 0
    for rivi in _rivit(teksti):
        if not rivi.strip():
            continue
        m = _LOKIRIVI.fullmatch(rivi.strip())
        if not m:
            ohitettu += 1
            continue
        metodi, polku, tila = m.group(1), _peita_kysely(m.group(2)), int(m.group(3))
        avain = (polku, metodi)
        if avain not in polut and len(polut) >= RAJA_ALKIOT:
            _huomio(profiili, "polkuja yli %d, loput ohitettu" % RAJA_ALKIOT)
            break
        # Viimeisin tila voittaa: lokin myohempi rivi kertoo nykytilan.
        polut[avain] = {"metodi": metodi, "polku": polku, "tila": tila, "toimi": 200 <= tila < 400}
    if ohitettu:
        _huomio(profiili, "lokiriveja ohitettu: %d" % ohitettu)
    if not polut:
        return False
    profiili["polut"].extend(polut.values())
    return True


_JASENTIMET = {"porttiskannaus": _porttiskannaus, "http": _http, "loki": _loki}


def _jarjesta(profiili):
    palvelut = {(p["protokolla"], p["portti"]): p for p in profiili["palvelut"]}
    profiili["palvelut"] = [palvelut[k] for k in sorted(palvelut)]
    polut = {(p["polku"], p["metodi"]): p for p in profiili["polut"]}
    profiili["polut"] = [polut[k] for k in sorted(polut)]
    loydokset = {(x["lahde"], x["tunnus"], x["kuvaus"]): x for x in profiili["loydokset"]}
    profiili["loydokset"] = [loydokset[k] for k in sorted(loydokset)]
    profiili["lahteet"] = sorted(set(profiili["lahteet"]))
    return profiili


def _on_str(arvo):
    return type(arvo) is str


def _teksti_tai_none(arvo):
    return arvo is None or type(arvo) is str


def _kelpaa(alkio, kentat):
    """kentat: {nimi: tarkistusfunktio}. Alkion pitaa olla dict, jossa tasmalleen nama kentat."""
    return type(alkio) is dict and len(alkio) == len(kentat) and all(
        type(k) is str and k in kentat for k in alkio) and all(f(alkio[k]) for k, f in kentat.items())


def _on_int(arvo):
    return type(arvo) is int


def _http_tila(arvo):
    return _on_int(arvo) and 100 <= arvo <= 999


_PALVELU = {"portti": lambda v: _on_int(v) and 1 <= v <= 65535,
            "protokolla": lambda v: _on_str(v) and v in ("tcp", "udp", "sctp"),
            "tila": _on_str, "palvelu": _teksti_tai_none, "versio": _teksti_tai_none}
_POLKU = {"metodi": _on_str, "polku": _on_str, "tila": _http_tila, "toimi": lambda v: type(v) is bool}
_LOYDOS = {"lahde": _on_str, "tunnus": _on_str, "kuvaus": _on_str}


def _tuo_profiili(profiili, tulos):
    """Kopioi aiemmasta profiilista vain rakenteeltaan kelvolliset kentat (syva kopio, ei viittauksia).

    Tuntemattomat avaimet ja vaarantyyppiset alkiot jatetaan pois, jotta tulos pysyy standardina JSONina.
    """
    if type(profiili) is not dict:
        _huomio(tulos, "aiempi profiili ei kelpaa, aloitettiin tyhjasta")
        return
    pois = 0
    for avain, kentat in (("palvelut", _PALVELU), ("polut", _POLKU), ("loydokset", _LOYDOS)):
        arvo = profiili.get(avain)
        if type(arvo) is not list:
            continue
        for alkio in arvo[:RAJA_ALKIOT]:
            if _kelpaa(alkio, kentat) and (avain != "polut" or alkio["toimi"] == (200 <= alkio["tila"] < 400)):
                uusi = {k: _lyhenna(v) if type(v) is str else v for k, v in alkio.items()}
                if avain == "polut":
                    uusi["polku"] = _peita_kysely(alkio["polku"])
                tulos[avain].append(uusi)
            else:
                pois += 1
    lahteet = profiili.get("lahteet")
    if isinstance(lahteet, list):
        tulos["lahteet"] = [x for x in lahteet if type(x) is str and x in TYYPIT]
    http = profiili.get("http")
    if type(http) is dict:
        tila, palvelin, otsikot = http.get("tila"), http.get("palvelin"), http.get("otsikot")
        if (tila is None or _http_tila(tila)) and _teksti_tai_none(palvelin) and type(otsikot) is dict \
                and len(otsikot) <= 100 and all(type(k) is str and type(v) is str for k, v in otsikot.items()) \
                and all(_OTSIKKONIMI.fullmatch(k) for k in otsikot):
            tulos["http"] = {"tila": tila, "palvelin": None if palvelin is None else _lyhenna(palvelin),
                             "otsikot": {k: PEITETTY if k in PEITETTAVAT else _lyhenna(v)
                                         for k, v in sorted(otsikot.items())}}
        else:
            pois += 1
    huomiot = profiili.get("huomiot")
    if type(huomiot) is list:
        for h in huomiot:
            if len(tulos["huomiot"]) >= RAJA_TUODUT_HUOMIOT:
                break
            if type(h) is str:
                _huomio(tulos, _lyhenna(h))
    if pois:
        _huomio(tulos, "aiemmasta profiilista ohitettu kelvottomia alkioita: %d" % pois)


def jasenna(teksti, tyyppi=None, profiili=None):
    """Jasentaa tulosteen profiiliksi. Ei koskaan nosta poikkeusta.

    tyyppi: TYYPIT-arvo tai None (tunnistetaan). profiili: aiempi profiili, johon tulos yhdistetaan
    (esim. ensin porttiskannaus, sitten HTTP-otsikot samasta koneesta). Palauttaa uuden dictin.
    """
    tulos = tyhja_profiili()
    if profiili is not None:
        try:
            _tuo_profiili(profiili, tulos)
        except Exception as e:  # varmistus: kummallinen olio ei saa kaataa kutsujaa
            tulos = tyhja_profiili()
            _huomio(tulos, "aiempi profiili ei kelpaa (%s), aloitettiin tyhjasta" % type(e).__name__)
    if type(teksti) is not str:
        _huomio(tulos, "syote ei ole tekstia")
        return _jarjesta(tulos)
    if len(teksti) > RAJA_SYOTE:
        teksti = teksti[:RAJA_SYOTE]
        _huomio(tulos, "syote katkaistu %d merkkiin" % RAJA_SYOTE)
    if tyyppi is None:
        tyyppi = tunnista(teksti)
        if tyyppi is None:
            _huomio(tulos, "syotteen tyyppia ei tunnistettu")
            return _jarjesta(tulos)
    elif type(tyyppi) is not str or tyyppi not in _JASENTIMET:
        _huomio(tulos, "tuntematon tyyppi")
        return _jarjesta(tulos)
    try:
        if _JASENTIMET[tyyppi](teksti, tulos):
            tulos["lahteet"].append(tyyppi)
        else:
            _huomio(tulos, "%s: ei jasennettavia riveja" % tyyppi)
    except Exception as e:  # varmistus: jasentimen virhe ei saa kaataa kutsujaa
        _huomio(tulos, "%s: jasennys keskeytyi (%s)" % (tyyppi, type(e).__name__))
    return _jarjesta(tulos)


def json_teksti(profiili):
    """Standardi JSON: ei NaN/Infinity-arvoja, avaimet jarjestyksessa, sama syote -> samat tavut."""
    return json.dumps(profiili, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2)


def main(argv=None, syote=None, ulos=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    syote = sys.stdin if syote is None else syote
    ulos = sys.stdout if ulos is None else ulos
    tyyppi = None
    if argv[:1] == ["--tyyppi"] and len(argv) == 2 and argv[1] in TYYPIT:
        tyyppi = argv[1]
    elif argv:
        ulos.write("kaytto: python3 -m aivo.koneprofiili [--tyyppi %s] < tuloste\n" % "|".join(TYYPIT))
        return 2
    virhe = "ei tekstia"   # read() voi palauttaa None (esim. estamaton virta ilman dataa)
    try:
        teksti = syote.read(RAJA_SYOTE + 1)
    except (OSError, ValueError) as e:  # UnicodeDecodeError on ValueError
        teksti = None
        virhe = type(e).__name__
    profiili = jasenna(teksti, tyyppi)
    if teksti is None:
        profiili["huomiot"] = ["syotteen luku epaonnistui (%s)" % virhe]
    ulos.write(json_teksti(profiili) + "\n")
    return 0 if profiili["lahteet"] else 1


if __name__ == "__main__":
    sys.exit(main())
