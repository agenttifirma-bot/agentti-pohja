"""Koneprofiili: deterministinen jasentaja komentojen tulosteille (A1160 luontikyky, vaihe 2 kohta 1).

Muuttaa tekstimuotoisen tulosteen jasennellyksi koneprofiiliksi:
  - porttiskannaus (nmap-tyylinen taulukko "22/tcp open ssh OpenSSH 9.6"),
  - HTTP-vastauksen otsikot ("HTTP/1.1 200 OK" + "Nimi: arvo" -rivit),
  - verkkopalvelimen lokirivit (Common/Combined Log Format),
  - nmap-XML (nmap -oX) -> palvelut,
  - ffuf-JSON (ffuf -of json) -> polut.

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

nmap-XML: profiili on yhden koneen kuva. Jos skannauksessa on useita koneita, niiden portit yhdistetaan; samasta
portista avoin tila voittaa muut, muuten ensimmainen kone voittaa, ja koneiden maara kirjataan huomioksi. Skriptien
tulosteita (esim. banner) ei tallenneta: ne ovat kohteen hallitsemaa tekstia. XML-turva: syote hylataan, jos siina
on <!ENTITY tai muu <!-julistus kuin kommentti tai sisaosaton <!DOCTYPE nmaprun> (ei sisaosaa [ eika SYSTEM/PUBLIC).
ffuf-JSON: polku otetaan tuloksen url-kentasta (kysely peitetaan), metodi config.method-kentasta (oletus GET).

Lyhennetty tuloste: aivo.komentoistunto.mallille jattaa pitkasta tulosteesta alun, rivin "[katkaistu: N tavua; ...]"
ja lopun. Osat jasennetaan erikseen, ja mukaan otetaan vain kokonaiset rivit, portit ja polut; HTTP-otsikot luetaan
vain alkuosasta. Profiiliin tulee huomio HUOMIO_LYHENNETTY. Katkaisurivin voi vaarentaa kohteen vastauksessa, joten
jokainen tallainen rivi kasitellaan katkaisuna: vaarennos voi vain vahentaa tietoa. Raja: jos sama portti tai polku
on tulosteessa monesti eri tiedoin, profiiliin jaa nakyva esiintyma, vaikka poistettu keskiosa olisi muuttanut sita.

Kaytto komentorivilta: python3 -m aivo.koneprofiili [--tyyppi porttiskannaus|http|loki|nmap-xml|ffuf-json] < tuloste.txt
"""
import json
import re
import sys
import xml.etree.ElementTree as ET

VERSIO = 1
RAJA_SYOTE = 256 * 1024   # merkkia; ylimeneva osa jatetaan pois ja siita tulee huomio
RAJA_RIVIT = 5000         # jasennettavat rivit
RAJA_ALKIOT = 1000        # palveluita tai polkuja enintaan
RAJA_ARVO = 200           # yksittaisen kentan pituus
RAJA_HUOMIOT = 20

TYYPIT = ("porttiskannaus", "http", "loki", "nmap-xml", "ffuf-json")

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


# Katkaisurivi: sama muoto kuin aivo.komentoistunto.mallille tuottaa (testit kayttavat sita oikeaa funktiota).
_KATKAISURIVI = re.compile(
    r"(?:\A|\n)\[katkaistu: [0-9]{1,16} tavua; (?:koko tuloste lokissa|tulostetta ei tallennettu)\](?=\n|\Z)")
HUOMIO_LYHENNETTY = "tuloste on lyhennetty: profiili on vajaa, eika puuttuva tieto tarkoita suljettua tai olematonta"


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


def _osat(teksti):
    """Jakaa tulosteen katkaisurivien kohdalta. Yksi osa = tulostetta ei ole lyhennetty."""
    osat = _KATKAISURIVI.split(teksti)
    # Katkaisurivin oma rivinvaihto ei kuulu seuraavaan osaan.
    return osat[:1] + [o[1:] for o in osat[1:]]


def _kokonaiset_rivit(osat):
    """Osat, joiden katkaisureunoilta on poistettu (mahdollisesti) vajaa rivi. Viimeisen osan viimeinen rivi jaa
    mukaan vain, jos se paattyy rivinvaihtoon: myos tulosteen loppu on voinut katketa."""
    ulos = []
    for i, osa in enumerate(osat):
        alku = osa.find("\n") + 1 if i else 0
        if i and not alku:
            alku = len(osa)
        ulos.append(osa[alku:max(alku, osa.rfind("\n") + 1)])
    return ulos


def tunnista(teksti):
    """Palauttaa syotetyypin (TYYPIT) tai None. XML- ja JSON-alku ratkaisevat ensin, muuten ensimmainen
    tunnistettava rivi."""
    if not isinstance(teksti, str):
        return None
    alku = teksti[:4096].lstrip("\ufeff \t\r\n")
    if alku.startswith("<") and "<nmaprun" in alku:
        return "nmap-xml"
    if alku.startswith("{") and _FFUF_TUNNISTE.search(alku):
        return "ffuf-json"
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


def _http(teksti, profiili, lyhennetty=False):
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
    otsikot_loppuivat = False
    for rivi in rivit[alku + 1:]:
        r = rivi.strip()
        if not r:
            otsikot_loppuivat = True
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
    if lyhennetty and not otsikot_loppuivat:
        return True   # otsikot katkesivat: puuttuvaa otsikkoa ei voi todeta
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


# --- nmap-XML -------------------------------------------------------------------------------------------
_SALLITTU_DOCTYPE = re.compile(r"<!DOCTYPE\s+nmaprun\s*>")
_FFUF_TUNNISTE = re.compile(r'"(?:results|commandline)"\s*:')
_NMAP_TILAT = frozenset(("open", "closed", "filtered", "unfiltered", "open|filtered", "closed|filtered"))


def _xml_turvallinen(teksti):
    """None, jos syote kelpaa jasennettavaksi; muuten hylkayksen syy (lyhyt, ei syotteen sisaltoa).

    Entiteetit ja ulkoiset viitteet estetaan jo ennen jasennysta (entiteettipommi, XXE): sallittuja
    <!-alkuisia rakenteita ovat vain kommentit ja tasmalleen <!DOCTYPE nmaprun> ilman sisaosaa.

    Syote kaydaan lapi vasemmalta oikealle yhdella tokenisoivalla lapikaynnilla: kommentti (<!-- -->)
    ja processing instruction (<? ?>) ohitetaan kokonaisina siita kohdasta, jossa ne alkavat. Nain
    PI:n sisalla oleva '<!--' ei voi aloittaa kommenttia, joka nielisi perassa olevan julistuksen
    (PR #542, tarkastajan loydos). Attribuuttiarvoissa ja tekstissa raaka '<' ei ole sallittu XML:ssa,
    joten jokainen muu '<' aloittaa elementin tai julistuksen."""
    if "<!ENTITY" in teksti.upper():
        return "entiteettijulistus"
    doctypeja = 0
    i = teksti.find("<")
    while i != -1:
        if teksti.startswith("<!--", i):
            loppu = teksti.find("-->", i + 4)
            if loppu == -1:
                return "katkennut kommentti"
            i = teksti.find("<", loppu + 3)
            continue
        if teksti.startswith("<?", i):
            loppu = teksti.find("?>", i + 2)
            if loppu == -1:
                return "katkennut processing instruction"
            i = teksti.find("<", loppu + 2)
            continue
        if teksti.startswith("<!", i):
            m = _SALLITTU_DOCTYPE.match(teksti, i)
            if not m:
                return "DOCTYPE-sisaosa, SYSTEM/PUBLIC tai muu julistus"
            doctypeja += 1
            if doctypeja > 1:
                return "useita DOCTYPE-julistuksia"
            i = teksti.find("<", m.end())
            continue
        i = teksti.find("<", i + 1)
    return None


def _nmap_portti(portti_el, profiili):
    """port-elementti -> palvelut-alkio, tai None (syy huomioksi)."""
    portti, protokolla = portti_el.get("portid", ""), portti_el.get("protocol", "")
    if not (portti.isascii() and portti.isdigit() and len(portti) <= 5 and 1 <= int(portti) <= 65535):
        _huomio(profiili, "porttinumero valilla 1-65535 ohitettu")
        return None
    if protokolla not in ("tcp", "udp", "sctp"):
        _huomio(profiili, "nmap-xml: tuntematon protokolla ohitettu")
        return None
    tila_el = portti_el.find("state")
    tila = tila_el.get("state", "") if tila_el is not None else ""
    if tila not in _NMAP_TILAT:
        _huomio(profiili, "nmap-xml: tuntematon porttitila ohitettu")
        return None
    palvelu_el = portti_el.find("service")
    palvelu = versio = None
    if palvelu_el is not None:
        palvelu = _lyhenna(palvelu_el.get("name")) if palvelu_el.get("name") else None
        osat = [palvelu_el.get(k) for k in ("product", "version", "extrainfo")]
        versio = _lyhenna(" ".join(o.strip() for o in osat if o and o.strip())) or None
    return {"portti": int(portti), "protokolla": protokolla, "tila": tila, "palvelu": palvelu, "versio": versio}


def _nmap_tallenna(loydetyt, profiili):
    profiili["palvelut"].extend(loydetyt.values())
    for p in loydetyt.values():
        if p["tila"] == "open" and p["versio"] and _VERSIO.search(p["versio"]):
            _loydos(profiili, "nmap-xml", "versio-nakyy",
                    "palvelun versio nakyy: %s/%s %s" % (p["portti"], p["protokolla"], p["versio"]))


_XML_OHITETTAVA = re.compile(r"<!--.*?-->|<\?.*?\?>", re.S)   # vasta _xml_turvallinen-tarkistuksen jalkeen
_NMAP_ALKU = re.compile(r"\s*(?:<!DOCTYPE\s+nmaprun\s*>\s*)?<nmaprun[\s>]")
_PORTTI_REUNA = re.compile(r"<port(?=[\s/>])|</port>")


def _nmap_xml_osat(osat, profiili):
    """Lyhennetty nmap-XML: vain saman osan sisalla alkavat ja paattyvat <port ...>...</port>-elementit.

    Raaka '<' ei ole sallittu attribuutissa eika tekstissa, joten osan jokainen '<port' aloittaa oikean elementin,
    vaikka osa alkaisi kesken tagin. Poikkeus on kommentti: kesken kommentin paattyva osa hylkaa koko syotteen, ja
    kesken kommentin alkavasta osasta luetaan vain kommentin jalkeinen teksti."""
    # Estot koko tulosteelle ja jokaiselle osalle: katkaisurivi ei saa piilottaa julistusta.
    for pala in ["\n".join(osat)] + osat:
        syy = _xml_turvallinen(pala)
        if syy:
            _huomio(profiili, "nmap-xml: syote hylatty (%s)" % syy)
            return False
    puhtaat = [_XML_OHITETTAVA.sub("", osa) for osa in osat]
    if not _NMAP_ALKU.match(puhtaat[0].lstrip("\ufeff")):
        _huomio(profiili, "nmap-xml: juurielementti ei ole nmaprun")
        return False
    loydetyt = {}
    for osa in puhtaat:
        osa = osa[max(osa.rfind("-->"), osa.rfind("?>"), osa.rfind("]]>")) + 1:]
        alku = None
        for m in _PORTTI_REUNA.finditer(osa):
            if m.group() == "<port":
                alku = m.start()   # edellinen paattymaton portti hylataan
                continue
            if alku is None:
                continue           # lopputagi ilman alkua: portti alkoi poistetussa osassa
            pala, alku = osa[alku:m.end()], None
            if "<!" in pala:
                continue
            try:
                uusi = _nmap_portti(ET.fromstring(pala), profiili)
            except ET.ParseError:
                _huomio(profiili, "nmap-xml: rikkinainen portti ohitettu")
                continue
            if uusi is None:
                continue
            avain = (uusi["protokolla"], uusi["portti"])
            if avain in loydetyt:
                # Sama saanto kuin kokonaisessa XML:ssa: avoin voittaa, muuten ensimmainen.
                if loydetyt[avain]["tila"] != "open" and uusi["tila"] == "open":
                    loydetyt[avain] = uusi
            elif len(loydetyt) < RAJA_ALKIOT:
                loydetyt[avain] = uusi
            else:
                _huomio(profiili, "palveluita yli %d, loput ohitettu" % RAJA_ALKIOT)
                break
    if sum(len(re.findall(r"<host[\s>]", osa)) for osa in puhtaat) > 1:
        _huomio(profiili, "nmap-xml: useita koneita yhdistetty yhteen profiiliin")
    _nmap_tallenna(loydetyt, profiili)
    return bool(loydetyt)


def _nmap_xml(teksti, profiili):
    syy = _xml_turvallinen(teksti)
    if syy:
        _huomio(profiili, "nmap-xml: syote hylatty (%s)" % syy)
        return False
    try:
        juuri = ET.fromstring(teksti)
    except ET.ParseError:
        _huomio(profiili, "nmap-xml: XML ei jasenny (katkennut tai virheellinen)")
        return False
    if juuri.tag != "nmaprun":
        _huomio(profiili, "nmap-xml: juurielementti ei ole nmaprun")
        return False
    loydetyt = {}
    koneet = []
    paallekkaisia = 0
    taynna = False
    for kone in juuri.findall("host"):
        osoitteet = [a.get("addr") for a in kone.findall("address") if a.get("addrtype") != "mac" and a.get("addr")]
        if osoitteet:
            koneet.append(_lyhenna(osoitteet[0]))
        for portti_el in kone.findall("ports/port"):
            uusi = _nmap_portti(portti_el, profiili)
            if uusi is None:
                continue
            avain = (uusi["protokolla"], uusi["portti"])
            if avain in loydetyt:
                paallekkaisia += 1
                if loydetyt[avain]["tila"] != "open" and uusi["tila"] == "open":
                    loydetyt[avain] = uusi
                continue
            if len(loydetyt) >= RAJA_ALKIOT:
                taynna = True
                break
            loydetyt[avain] = uusi
        if taynna:
            _huomio(profiili, "palveluita yli %d, loput ohitettu" % RAJA_ALKIOT)
            break
        for muut in kone.findall("ports/extraports"):
            maara = muut.get("count", "")
            if maara.isascii() and maara.isdigit() and len(maara) <= 6:
                _huomio(profiili, "nmap-xml: muita portteja tilassa %s: %s"
                        % (_lyhenna(muut.get("state", "?"))[:20], maara))
    if len(koneet) > 1:
        _huomio(profiili, "nmap-xml: %d konetta yhdistetty yhteen profiiliin (%s); samasta portista avoin "
                          "voittaa, muuten ensimmainen" % (len(koneet), _lyhenna(", ".join(koneet[:5]))))
    if paallekkaisia:
        _huomio(profiili, "nmap-xml: samoja portteja useasta koneesta: %d" % paallekkaisia)
    if not juuri.findall("host"):
        _huomio(profiili, "nmap-xml: skannauksessa ei koneita")
    _nmap_tallenna(loydetyt, profiili)
    # Kelvollinen nmaprun on tulos silloinkin, kun avoimia portteja ei ole (esim. kaikki suodatettu).
    return True


# --- ffuf-JSON ------------------------------------------------------------------------------------------
_URL_POLKU = re.compile(r"[A-Za-z][A-Za-z0-9+.-]{0,15}://[^/?#]*([^#]*)")
_METODI = re.compile(r"[A-Z]{3,10}")


def _ffuf_json(teksti, profiili):
    try:
        data = json.loads(teksti)
    except (ValueError, RecursionError):   # JSONDecodeError on ValueError
        _huomio(profiili, "ffuf-json: JSON ei jasenny (katkennut tai virheellinen)")
        return False
    if type(data) is not dict or type(data.get("results")) is not list:
        _huomio(profiili, "ffuf-json: results-lista puuttuu")
        return False
    return _ffuf_tallenna(data["results"], data.get("config"), profiili)


def _ffuf_tallenna(tulokset, asetukset, profiili):
    metodi = asetukset.get("method") if type(asetukset) is dict else None
    if metodi is None:
        metodi = "GET"
    if type(metodi) is not str or not _METODI.fullmatch(metodi):
        _huomio(profiili, "ffuf-json: config.method ei kelpaa, kaytettiin GET")
        metodi = "GET"
    polut = {}
    ohitettu = 0
    for tulos in tulokset:
        if type(tulos) is not dict:
            ohitettu += 1
            continue
        tila, url = tulos.get("status"), tulos.get("url")
        m = _URL_POLKU.fullmatch(url) if type(url) is str and len(url) <= 4096 else None
        if not (type(tila) is int and 100 <= tila <= 999) or not m:
            ohitettu += 1
            continue
        polku = _peita_kysely(m.group(1) or "/")
        avain = (polku, metodi)
        if avain not in polut and len(polut) >= RAJA_ALKIOT:
            _huomio(profiili, "polkuja yli %d, loput ohitettu" % RAJA_ALKIOT)
            break
        polut[avain] = {"metodi": metodi, "polku": polku, "tila": tila, "toimi": 200 <= tila < 400}
    if ohitettu:
        _huomio(profiili, "ffuf-json: tuloksia ohitettu (muoto ei kelpaa): %d" % ohitettu)
    if not polut:
        if ohitettu:
            return False
        # Tyhja results-lista on kelvollinen tulos: mikaan sana ei osunut suodattimeen.
        _huomio(profiili, "ffuf-json: ei tuloksia")
        return True
    profiili["polut"].extend(polut.values())
    return True


_JSON_VALI = re.compile(r"[ \t\r\n]*")
_JSON_PURKU = json.JSONDecoder()
_FFUF_RAJA = re.compile(r"\}[ \t\r\n]{0,64},[ \t\r\n]{0,64}(?=\{)")   # kahden tuloksen vali
_FFUF_YRITYKSET = 50   # tahdistusyrityksia loppuosassa: pitaa vihamielisen syotteen lineaarisena


def _ohita_vali(teksti, i):
    return _JSON_VALI.match(teksti, i).end()


def _json_lista(teksti, i):
    """Lukee listan alkioita kohdasta i (ensimmaisen alkion tai sulun kohta). Palauttaa (alkiot, kohta sulun jalkeen
    tai None, jos lista katkeaa). Katkennut alkio jaa pois."""
    alkiot = []
    i = _ohita_vali(teksti, i)
    if teksti.startswith("]", i):
        return alkiot, i + 1
    while True:
        try:
            alkio, i = _JSON_PURKU.raw_decode(teksti, i)
        except (ValueError, RecursionError):
            return alkiot, None
        i = _ohita_vali(teksti, i)
        if teksti[i:i + 1] not in (",", "]"):
            return alkiot, None   # alkion jatko ei nay: ei varmasti kokonainen
        alkiot.append(alkio)
        if teksti[i] == "]":
            return alkiot, i + 1
        i = _ohita_vali(teksti, i + 1)


def _ffuf_alku(teksti):
    """Alkuosa: ylimman tason kentat results-listaan asti. Palauttaa (kentat, tulokset) tai None, jos alkuosa ei
    katkea results-listan sisalla."""
    i = _ohita_vali(teksti, 0)
    if not teksti.startswith("{", i):
        return None
    kentat = {}
    try:
        while True:
            i = _ohita_vali(teksti, i + 1)
            if not teksti.startswith('"', i):
                return None
            nimi, i = _JSON_PURKU.raw_decode(teksti, i)
            i = _ohita_vali(teksti, i)
            if not teksti.startswith(":", i):
                return None
            i = _ohita_vali(teksti, i + 1)
            if nimi == "results":
                if not teksti.startswith("[", i):
                    return None
                tulokset, loppu = _json_lista(teksti, i + 1)
                return (kentat, tulokset) if loppu is None else None
            kentat[nimi], i = _JSON_PURKU.raw_decode(teksti, i)
            i = _ohita_vali(teksti, i)
            if not teksti.startswith(",", i):
                return None
    except (ValueError, RecursionError):
        return None


def _ffuf_loppu(teksti):
    """Loppuosa: kokonaiset tulokset ja results-listan jalkeiset kentat. Palauttaa (kentat, tulokset) tai None, jos
    rakennetta ei voi todeta.

    Lukukohta haetaan kahden tuloksen valista. Merkkijonon sisalta ei voi loytya valetulosta: siella lainausmerkit
    ovat muodossa \\", joten avaimia status ja url ei synny."""
    for n, m in enumerate(_FFUF_RAJA.finditer(teksti)):
        if n >= _FFUF_YRITYKSET:
            return None
        try:
            eka = _JSON_PURKU.raw_decode(teksti, m.end())[0]
        except (ValueError, RecursionError):
            continue
        if "status" not in eka or "url" not in eka:   # eka on dict: raja paattyy merkkiin {
            continue
        tulokset, loppu = _json_lista(teksti, m.end())
        if loppu is None:
            return None
        i = _ohita_vali(teksti, loppu)
        # Listan jalkeen saa olla vain ylimman tason loput kentat ja olion loppu.
        if teksti.startswith(",", i):
            i += 1
        elif not teksti.startswith("}", i):
            return None
        try:
            kentat = json.loads("{" + teksti[i:])
        except (ValueError, RecursionError):
            return None
        return None if "results" in kentat else (kentat, tulokset)
    return None


def _ffuf_json_osat(osat, profiili):
    """Lyhennetty ffuf-JSON: alku- ja loppuosan kokonaiset tulokset. Vaarennettyjen katkaisurivien valiset osat
    ohitetaan. HTTP-metodi on yleensa vasta loppuosan config-kentassa: jos loppuosan rakenne ei selvia eika config
    ole alkuosassa, polut jatetaan pois, koska metodia ei saa arvata."""
    alku = _ffuf_alku(osat[0])
    if alku is None:
        _huomio(profiili, "ffuf-json: lyhennetyn tulosteen alku ei jasenny")
        return False
    kentat, tulokset = alku
    loppu = _ffuf_loppu(osat[-1])
    if loppu is not None:
        kentat = dict(kentat, **loppu[0])
        tulokset = tulokset + loppu[1]
    elif "config" not in kentat:
        _huomio(profiili, "ffuf-json: lyhennetyn tulosteen metodi ei ole tiedossa, polut jatetty pois")
        return False
    if not tulokset:
        return False   # ei nakyvia tuloksia: ei sama asia kuin tyhja results-lista
    return _ffuf_tallenna(tulokset, kentat.get("config"), profiili)


def _jasenna_osat(osat, tyyppi, profiili):
    """Lyhennetty tuloste: vain kokonaisina sailyneet tiedot."""
    if tyyppi == "nmap-xml":
        return _nmap_xml_osat(osat, profiili)
    if tyyppi == "ffuf-json":
        return _ffuf_json_osat(osat, profiili)
    rivit = _kokonaiset_rivit(osat)
    if tyyppi == "http":
        return _http(rivit[0], profiili, lyhennetty=True)   # loppuosa on runkoa, ei otsikoita
    return _JASENTIMET[tyyppi]("".join(rivit), profiili)


_JASENTIMET = {"porttiskannaus": _porttiskannaus, "http": _http, "loki": _loki,
               "nmap-xml": _nmap_xml, "ffuf-json": _ffuf_json}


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
    osat = _osat(teksti)
    lyhennetty = len(osat) > 1
    if lyhennetty:
        _huomio(tulos, HUOMIO_LYHENNETTY)
    if tyyppi is None:
        tyyppi = tunnista(teksti)
        if lyhennetty and tyyppi not in ("nmap-xml", "ffuf-json"):
            tyyppi = tunnista("".join(_kokonaiset_rivit(osat)))   # vajaa rivi ei saa ratkaista tyyppia
        if tyyppi is None:
            _huomio(tulos, "syotteen tyyppia ei tunnistettu")
            return _jarjesta(tulos)
    elif type(tyyppi) is not str or tyyppi not in _JASENTIMET:
        _huomio(tulos, "tuntematon tyyppi")
        return _jarjesta(tulos)
    try:
        if _jasenna_osat(osat, tyyppi, tulos) if lyhennetty else _JASENTIMET[tyyppi](teksti, tulos):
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
