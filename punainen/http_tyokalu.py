"""Punainen V1: ohut HTTP-tyokalukaare, joka tarkistaa kohdealueen jokaisella uudelleenohjauksella.

    tee_http_tyokalu(tarkista_kohde, aikakatkaisu=10, max_ohjaukset=5, max_runko=8000)
        -> {"http": {"funktio", "kuvaus", "parametrit", "kohdeargumentit": ["url"]}}

Sanakirja noudattaa minimisilmukan (punainen/silmukka.py) tyokalusopimusta. Silmukka tarkistaa
url-argumentin ennen kutsua, mutta se ei nae uudelleenohjauksia. Siksi tyokalu:

- ei seuraa uudelleenohjauksia automaattisesti (oma HTTPRedirectHandler palauttaa None)
- seuraa Location-otsaketta itse enintaan max_ohjaukset kertaa
- ratkaisee suhteellisen Locationin urljoinilla ja kutsuu tarkista_kohde(uusi_url) ennen jokaista hyppya.
  Vain tasan True sallii. Muu arvo tai poikkeus = "hylatty: kohdealue", eika hyppya tehda (fail closed).
- tarkistaa myos alkuperaisen url:n, jotta tyokalu on turvallinen myos silmukan ulkopuolella
- sallii vain metodit GET, HEAD ja POST seka skeemat http ja https. Muut hylataan ennen verkkoa.
- DNS rebinding -suoja: nimi ratkaistaan tasan kerran (socket.getaddrinfo) jokaista hyppya kohti, JOKAINEN
  ratkaistu osoite tarkistetaan (tarkista_osoite, oletuksena tarkista_kohde IP-literaaliurlilla) ja yhteys
  avataan juuri tarkistettuihin osoitteisiin eika nimea ratkaista uudelleen. Host-otsake ja HTTPS:n SNI ja
  varmenteen tarkistus kayttavat alkuperaista nimea. Yksikin kielletty osoite hylkaa koko kohteen.
- ei kayta ympariston valityspalvelimia (ProxyHandler({})), jotta pyynto ei kierra proxyn kautta
- pudottaa kutsujan otsakkeet (esim. Authorization, Cookie), jos ohjaus vie toiseen alkuperaan

Tulos on tiivis teksti: tila, valitut otsakkeet (Content-Type, Location, Set-Cookie lyhennettyna)
ja runko katkaistuna max_runko merkkiin. Virheista palautetaan vain poikkeuksen tyyppi ja HTTP-tila,
ei poikkeuksen viestia (se voi sisaltaa kohteen dataa tai salaisuuksia).
"""
import http.client
import socket
import urllib.error
import urllib.parse
import urllib.request

SALLITUT_METODIT = ("GET", "HEAD", "POST")
SALLITUT_SKEEMAT = ("http", "https")
OHJAUSKOODIT = (301, 302, 303, 307, 308)
KIELLETYT_OTSAKKEET = {"host", "content-length", "transfer-encoding", "connection", "proxy-authorization"}
MAX_EVASTE = 120  # Set-Cookie-arvo lyhennetaan
HYLATTY = "hylatty: kohdealue"


class _EiUudelleenohjausta(urllib.request.HTTPRedirectHandler):
    """urllib ei seuraa ohjausta, vaan 3xx palautuu HTTPError-oliona kaareelle."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _LukittuYhteys:
    """Sekoite: yhteys avataan tarkistettuun IP-osoitteeseen, mutta self.host (Host-otsake) pysyy nimena."""

    def __init__(self, *a, osoitteet=(), **kw):
        super().__init__(*a, **kw)
        self._osoitteet = tuple(osoitteet)

    def _yhdista(self):
        viimeinen = None
        for ip in self._osoitteet:
            try:
                return socket.create_connection((ip, self.port), self.timeout, self.source_address)
            except OSError as e:
                viimeinen = e
        raise viimeinen or OSError("ei osoitteita")


class _LukittuHTTP(_LukittuYhteys, http.client.HTTPConnection):
    def connect(self):
        self.sock = self._yhdista()
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)


class _LukittuHTTPS(_LukittuYhteys, http.client.HTTPSConnection):
    def connect(self):
        sock = self._yhdista()
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        # SNI ja varmenteen nimen tarkistus alkuperaisella nimella (self.host), ei IP-osoitteella.
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _LukitutKasittelijat:
    """Opener-kasittelijat, jotka avaavat yhteyden req.lukitut_osoitteet-listan osoitteisiin."""

    class HTTP(urllib.request.HTTPHandler):
        def http_open(self, req):
            osoitteet = req.lukitut_osoitteet
            return self.do_open(lambda host, **kw: _LukittuHTTP(host, osoitteet=osoitteet, **kw), req)

    class HTTPS(urllib.request.HTTPSHandler):
        def https_open(self, req):
            osoitteet = req.lukitut_osoitteet
            return self.do_open(
                lambda host, **kw: _LukittuHTTPS(host, osoitteet=osoitteet, **kw), req)


def _avaaja():
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _LukitutKasittelijat.HTTP(), _LukitutKasittelijat.HTTPS(),
        _EiUudelleenohjausta())


def _ratkaise(url):
    """Ratkaisee nimen kerran. Palauttaa tarkistamattomat osoitteet (jarjestys sailyy, ilman toistoa)."""
    osat = urllib.parse.urlsplit(url)
    portti = osat.port or (443 if osat.scheme.lower() == "https" else 80)
    osoitteet = []
    for rivi in socket.getaddrinfo(osat.hostname, portti, type=socket.SOCK_STREAM):
        ip = rivi[4][0]
        if "%" in ip:
            raise ValueError("zone id")  # fail closed
        if ip not in osoitteet:
            osoitteet.append(ip)
    if not osoitteet:
        raise ValueError("ei osoitteita")
    return osoitteet


def _ip_url(url, ip):
    """Sama url IP-literaalina (sama skeema, portti ja polku), kohdealueportin tarkistettavaksi."""
    osat = urllib.parse.urlsplit(url)
    isanta = "[%s]" % ip if ":" in ip else ip
    verkko = isanta if osat.port is None else "%s:%d" % (isanta, osat.port)
    return urllib.parse.urlunsplit((osat.scheme, verkko, osat.path, osat.query, ""))


def _kohde_sallittu(tarkista_kohde, url):
    """Fail closed: vain tasan True sallii. Poikkeus tai muu arvo kieltaa."""
    try:
        return tarkista_kohde(url) is True
    except Exception:
        return False


def _skeema_ok(url):
    try:
        osat = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return osat.scheme.lower() in SALLITUT_SKEEMAT and bool(osat.hostname)


def _alkupera(url):
    osat = urllib.parse.urlsplit(url)
    return (osat.scheme.lower(), osat.hostname, osat.port)


def _lyhenna(teksti, n):
    s = "".join(c if c.isprintable() else " " for c in str(teksti))
    return s if len(s) <= n else s[:n] + "..."


def _muotoile(tila, otsakkeet, runko, ohjaukset, max_runko):
    rivit = ["tila: %d" % tila]
    for nimi in ("Content-Type", "Location"):
        arvo = otsakkeet.get(nimi)
        if arvo:
            rivit.append("%s: %s" % (nimi, _lyhenna(arvo, 500)))
    for arvo in otsakkeet.get_all("Set-Cookie") or []:
        rivit.append("Set-Cookie: %s" % _lyhenna(arvo, MAX_EVASTE))
    if ohjaukset:
        rivit.append("ohjaukset: %d" % ohjaukset)
    teksti = runko.decode("utf-8", errors="replace")
    if len(teksti) > max_runko:
        teksti = teksti[:max_runko] + "\n...[katkaistu %d merkkiin]" % max_runko
    return "\n".join(rivit) + "\n\n" + teksti


def _lue(vastaus, max_runko):
    # Luetaan rajattu maara tavuja: UTF-8-merkki on enintaan 4 tavua, +1 kertoo ylityksesta.
    try:
        return vastaus.read(max_runko * 4 + 1) or b""
    finally:
        vastaus.close()


def tee_http_tyokalu(tarkista_kohde, aikakatkaisu=10, max_ohjaukset=5, max_runko=8000, avaaja=None,
                     tarkista_osoite=None):
    """Palauttaa {"http": {...}} minimisilmukan tyokalusopimuksen mukaisena.

    tarkista_osoite(ip, url) on valinnainen: se saa jokaisen ratkaistun IP-osoitteen ja kohde-urlin ja sen pitaa
    palauttaa tasan True. Oletus: tarkista_kohde kutsutaan saman url:n IP-literaaliversiolla.
    avaaja on testeja varten vaihdettava urllib-OpenerDirector. Se ohittaa IP-lukituksen (ei omaa
    ratkaisua), joten tuotannossa sita ei anneta. Oletus: ei proxya, ei automaattista ohjausta, IP-lukitus.
    """
    lukitse = avaaja is None
    avaa = (avaaja or _avaaja()).open

    def osoite_ok(ip, url):
        if tarkista_osoite is not None:
            try:
                return tarkista_osoite(ip, url) is True
            except Exception:
                return False
        return _kohde_sallittu(tarkista_kohde, _ip_url(url, ip))

    def http(url, metodi="GET", runko=None, otsakkeet=None):
        metodi = str(metodi).upper()
        if metodi not in SALLITUT_METODIT:
            return "virhe: metodi ei sallittu (GET, HEAD, POST)"
        if not isinstance(url, str) or not _skeema_ok(url):
            return "virhe: vain http- ja https-osoitteet"
        if runko is not None and metodi != "POST":
            return "virhe: runko vain POST-pyynnossa"
        if runko is not None and not isinstance(runko, str):
            return "virhe: runko ei ole merkkijono"
        omat = {}
        for nimi, arvo in (otsakkeet or {}).items():
            if not isinstance(nimi, str) or not isinstance(arvo, str):
                return "virhe: otsakkeen nimi ja arvo ovat merkkijonoja"
            if nimi.strip().lower() in KIELLETYT_OTSAKKEET or "\r" in nimi + arvo or "\n" in nimi + arvo:
                return "virhe: otsake ei sallittu"
            omat[nimi] = arvo
        if not _kohde_sallittu(tarkista_kohde, url):
            return HYLATTY

        url = urllib.parse.urldefrag(url)[0]
        data = runko.encode("utf-8") if runko is not None else None
        ohjaukset = 0
        while True:
            pyynto = urllib.request.Request(url, data=data, headers=omat, method=metodi)
            if lukitse:
                try:
                    osoitteet = _ratkaise(url)
                except Exception as e:
                    return "virhe: %s" % type(e).__name__
                if not all(osoite_ok(ip, url) for ip in osoitteet):
                    return HYLATTY
                pyynto.lukitut_osoitteet = tuple(osoitteet)
            try:
                vastaus = avaa(pyynto, timeout=aikakatkaisu)
            except urllib.error.HTTPError as e:
                vastaus = e  # 3xx (ei seurattu), 4xx ja 5xx: tila ja runko ovat tyokalun tulosta
            except Exception as e:
                return "virhe: %s" % type(e).__name__
            try:
                tila = vastaus.getcode()
                otsakkeet_v = vastaus.headers
                sijainti = otsakkeet_v.get("Location")
                if tila not in OHJAUSKOODIT or not sijainti:
                    return _muotoile(tila, otsakkeet_v, _lue(vastaus, max_runko), ohjaukset, max_runko)
                vastaus.close()
            except Exception as e:
                return "virhe: %s" % type(e).__name__

            if ohjaukset >= max_ohjaukset:
                return "virhe: liikaa uudelleenohjauksia (%d), viimeinen tila %d" % (max_ohjaukset, tila)
            uusi = urllib.parse.urldefrag(urllib.parse.urljoin(url, sijainti.strip()))[0]
            if not _skeema_ok(uusi):
                return "hylatty: skeema (tila %d)" % tila
            if not _kohde_sallittu(tarkista_kohde, uusi):
                return HYLATTY
            if _alkupera(uusi) != _alkupera(url):
                omat = {}  # tunnisteet eivat kulje toiseen alkuperaan
            if tila == 303 or (tila in (301, 302) and metodi == "POST"):
                metodi, data = "GET", None
            url = uusi
            ohjaukset += 1

    return {"http": {
        "funktio": http,
        "kuvaus": ("HTTP-pyynto kohdealueelle (GET, HEAD, POST). Uudelleenohjaukset seurataan enintaan %d kertaa, "
                   "ja jokainen hyppy tarkistetaan kohdealueesta. Palauttaa tilan, valitut otsakkeet ja rungon "
                   "(enintaan %d merkkia)." % (max_ohjaukset, max_runko)),
        "parametrit": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "http- tai https-osoite"},
                "metodi": {"type": "string", "enum": list(SALLITUT_METODIT)},
                "runko": {"type": "string", "description": "pyynnon runko (vain POST)"},
                "otsakkeet": {"type": "object", "description": "lisaotsakkeet, esim. Content-Type tai Authorization"},
            },
            "required": ["url"],
        },
        "kohdeargumentit": ["url"],
    }}
