"""Komentoistunto kontin 122 puolella: komentovalittajan (aivo/komentovalittaja.py, ajokontti) asiakas. Vain stdlib.

Pohja: suunnitelma claude-jono/suunnitelmat/aivo-rakennus-3-kehitys.md, kohta 6 (R2). Agentin tyokalu `komento`
(aivo/agentti/tyokalut.py) kutsuu tata istuntoa; tyokalumoduuli itse ei avaa yhteyksia.

Rajapinta (komentovalittajan koodista, ei muistista):
  POST /aloita {}                       -> {"nollaustunniste": "..."}
  POST /komento {komento, aikaraja_s}   -> {paluukoodi, kesto_ms, tavuja, sha256, tuloste, tuloste_loppu,
                                            ohitettu_tavuja, katkaistu, aikaraja_ylittyi}
  Virhe: HTTP-tila ja runko {"virhe": koodi}.

Saannot:
  * Osoite ja tunnustiedoston polku annetaan parametreina. Tunnus luetaan jokaisella kutsulla tiedostosta (0600, ei
    linkki, oma tiedosto), eika sita tulosteta, kirjata eika palauteta virheissa.
  * Yhteys vain annettuun osoitteeseen ja polkuihin /aloita ja /komento. Valityspalvelimia ei kayteta eika
    uudelleenohjauksia seurata.
  * Aikaraja koskee koko pyyntoa (yhteys, otsakkeet, runko ja virhevastauksen runko), ei yksittaista socket-lukua:
    _Vahti katkaisee yhteyden maaraajan kohdalla, ja virhe on MAARAAIKA_KOODI. Vain isantanimen DNS-haku jaa
    kayttojarjestelman oman rajan varaan (IP-osoitteella hakua ei ole).
  * Vastaus on vihamielista dataa: enintaan TULOSTE_MAX_TAVUA + KEHYS_MAX_TAVUA tavua, JSON-olio, kenttien tyypit ja
    rajat tarkistetaan, ja teksti puhdistetaan (tyokalut.puhdista) ennen mallille antamista.
  * Mallille annetaan enintaan MALLILLE_ALKU + MALLILLE_LOPPU merkkia tulostetta. Pidemmasta tulee alku, rivi
    "[katkaistu: N tavua; koko tuloste lokissa]" (N = tulosteen koko tavuina valittajan mukaan) ja loppu.
    Vastaanotettu tuloste kirjoitetaan kokonaan tulostelokiin, jos loki on annettu.
  * Komentoja ei suodateta (A1222). Turva tulee ajokontin eristyksesta.
  * Virheet nostetaan KomentoVirhe-poikkeuksena, jonka viesti on lyhyt koodi (ei vastauksen sisaltoa eika tunnusta).
"""
import http.client
import json
import os
import re
import socket
import stat
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from aivo.agentti.tyokalut import puhdista
from aivo.tyokalutarve import AJO_RE

KOMENTO_MAX_MERKKIA = 4000           # sama kuin komentovalittajassa (testi tarkistaa)
AIKARAJA_MIN_S = 1
AIKARAJA_MAX_S = 600
TULOSTE_MAX_TAVUA = 1024 * 1024      # 1 MiB, sama kuin komentovalittajassa
KEHYS_MAX_TAVUA = 4096               # JSON-kehys tulosteen ymparilla, sama kuin komentovalittajassa
VASTAUS_MAX_TAVUA = TULOSTE_MAX_TAVUA + KEHYS_MAX_TAVUA
VIRHE_MAX_TAVUA = 4096               # virhevastauksen runko
AIKARAJA_VARA_S = 30                 # valittajan ryhman lopetus ja luku (2 + 2 s) seka verkko
ALOITA_AIKARAJA_S = 30
MALLILLE_ALKU = 12_000               # merkkia
MALLILLE_LOPPU = 4_000               # merkkia
# Koko pyynnon maaraaika ylittyi. Eri asia kuin vastauksen kentta aikaraja_ylittyi (komento ylitti oman rajansa).
# Muoto 'yhteysvirhe (Nimi)' kuuluu koodeihin, jotka tyokalut.KOMENTOKOODI_RE paastaa mallille.
MAARAAIKA_KOODI = "yhteysvirhe (MaaraaikaError)"
POLUT = ("/aloita", "/komento")
TUNNISTE_RE = re.compile(r"[A-Za-z0-9_-]{32,128}")
SHA256_RE = re.compile(r"[0-9a-f]{64}")
VIRHEKOODI_RE = re.compile(r"[a-z_]{1,40}")
AVAIN_RE = re.compile(r"[\x21-\x7e]{16,300}")
KOHDE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")  # lyhyt tunniste tai IPv4-osoite, ei vapaata tekstia
KOKONAISLUKU_MAX = 2 ** 53


class KomentoVirhe(Exception):
    """Odotettu virhe. Viesti on lyhyt koodi (esim. 'ei_istuntoa'), ei komennon, tulosteen eika tunnuksen sisaltoa."""


def tarkista_osoite(osoite):
    """Valittajan osoite: http://isanta:portti ilman polkua, kyselya, kayttajatietoja tai fragmenttia."""
    if not isinstance(osoite, str) or not osoite or len(osoite) > 200:
        raise KomentoVirhe("osoite_ei_kelpaa")
    if any(ord(c) < 33 or ord(c) == 127 for c in osoite):
        raise KomentoVirhe("osoite_ei_kelpaa")
    try:
        u = urllib.parse.urlsplit(osoite)
        portti = u.port
    except ValueError:
        raise KomentoVirhe("osoite_ei_kelpaa") from None
    if (u.scheme != "http" or not u.hostname or portti is None or u.username is not None or u.password is not None
            or u.path not in ("", "/") or u.query or u.fragment):
        raise KomentoVirhe("osoite_ei_kelpaa")
    return "http://%s:%d" % (u.hostname if ":" not in u.hostname else "[%s]" % u.hostname, portti)


def lue_tunnus(polku):
    """Jaettu tunnus: kutsujan oma tavallinen tiedosto, oikeudet enintaan 0600, ei linkki. Ei palauteta virheissa."""
    try:
        fd = os.open(str(polku), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as e:
        raise KomentoVirhe("tunnus_puuttuu (%s)" % type(e).__name__) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) & 0o077:
            raise KomentoVirhe("tunnuksen_oikeudet")
        raaka = os.read(fd, 4096)
    finally:
        os.close(fd)
    tunnus = raaka.decode("ascii", errors="replace").strip()
    if not AVAIN_RE.fullmatch(tunnus):
        raise KomentoVirhe("tunnus_ei_kelpaa")
    return tunnus


def tarkista_komento(komento):
    if not isinstance(komento, str) or not komento.strip():
        raise KomentoVirhe("komento_puuttuu")
    if len(komento) > KOMENTO_MAX_MERKKIA:
        raise KomentoVirhe("komento_liian_pitka")
    if "\x00" in komento:
        raise KomentoVirhe("komento_ei_kelpaa")
    return komento


def tarkista_aikaraja(arvo):
    if isinstance(arvo, bool) or not isinstance(arvo, int) or not AIKARAJA_MIN_S <= arvo <= AIKARAJA_MAX_S:
        raise KomentoVirhe("aikaraja_ei_kelpaa")
    return arvo


class _EiOhjauksia(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


class _Vahti:
    """Yhden pyynnon maaraaika. Ajastin sulkee yhteyden molemmat suunnat maaraajan kohdalla, jolloin kesken oleva
    luku tai kirjoitus paattyy, vaikka vastapuoli lahettaisi tavun kerrallaan. Poistuttaessa ajastin perutaan."""

    def __init__(self, aikaraja_s):
        self.loppu = time.monotonic() + aikaraja_s
        self._lukko = threading.Lock()
        self._sock = None
        self._lauennut = False
        self._ajastin = None

    def __enter__(self):
        self._ajastin = threading.Timer(max(0.0, self.loppu - time.monotonic()), self._laukea)
        self._ajastin.daemon = True
        self._ajastin.start()
        return self

    def __exit__(self, *a):
        self._ajastin.cancel()
        self._ajastin.join()
        self._sock = None
        return False

    def _laukea(self):
        with self._lukko:
            self._lauennut = True
            if self._sock is not None:
                try:
                    self._sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass  # yhteys on jo suljettu

    def ylittyi(self):
        return self._lauennut or time.monotonic() >= self.loppu

    def yhdista(self, isanta, portti):
        """TCP-yhteys maaraajan sisalla (kaikki isannan osoitteet yhteensa). Yhteys jaa vahdin valvontaan."""
        virhe = None
        for *_, osoite in socket.getaddrinfo(isanta, portti, 0, socket.SOCK_STREAM):
            jaljella = self.loppu - time.monotonic()
            if jaljella <= 0:
                raise TimeoutError
            try:
                sock = socket.create_connection(osoite[:2], timeout=jaljella)
            except OSError as e:
                virhe = e
                continue
            with self._lukko:
                self._sock = sock
                if not self._lauennut:
                    return sock
            sock.close()
            raise TimeoutError
        raise virhe or OSError()


class _VahdittuHTTP(urllib.request.HTTPHandler):
    """http-yhteydet vahdin kautta. HTTPHandlerin muu toiminta ennallaan."""

    def __init__(self, vahti):
        super().__init__()

        class Yhteys(http.client.HTTPConnection):
            def connect(self):
                self.sock = vahti.yhdista(self.host, self.port)
                self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        self._yhteys = Yhteys

    def http_open(self, req):
        return self.do_open(self._yhteys, req)


def _avaaja(vahti):
    # Ei valityspalvelimia (ymparistomuuttujat ohitetaan) eika uudelleenohjauksia.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _EiOhjauksia(), _VahdittuHTTP(vahti)).open


def _luonnollinen(d, nimi):
    arvo = d.get(nimi)
    if isinstance(arvo, bool) or not isinstance(arvo, int) or not 0 <= arvo <= KOKONAISLUKU_MAX:
        raise KomentoVirhe("vastaus_ei_kelpaa")
    return arvo


def tarkista_vastaus(d):
    """Valittajan /komento-vastaus -> uusi sanakirja tunnetuista kentista. Vaara tyyppi tai raja -> KomentoVirhe."""
    if not isinstance(d, dict):
        raise KomentoVirhe("vastaus_ei_kelpaa")
    paluukoodi = d.get("paluukoodi")
    if isinstance(paluukoodi, bool) or not isinstance(paluukoodi, int) or not -255 <= paluukoodi <= 255:
        raise KomentoVirhe("vastaus_ei_kelpaa")
    tuloste, loppu = d.get("tuloste"), d.get("tuloste_loppu")
    if not isinstance(tuloste, str) or not isinstance(loppu, str):
        raise KomentoVirhe("vastaus_ei_kelpaa")
    sha = d.get("sha256")
    if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha):
        raise KomentoVirhe("vastaus_ei_kelpaa")
    katkaistu, ylittyi = d.get("katkaistu"), d.get("aikaraja_ylittyi")
    if not isinstance(katkaistu, bool) or not isinstance(ylittyi, bool):
        raise KomentoVirhe("vastaus_ei_kelpaa")
    return {
        "paluukoodi": paluukoodi,
        "kesto_ms": _luonnollinen(d, "kesto_ms"),
        "tavuja": _luonnollinen(d, "tavuja"),
        "sha256": sha,
        "tuloste": tuloste,
        "tuloste_loppu": loppu,
        "ohitettu_tavuja": _luonnollinen(d, "ohitettu_tavuja"),
        "katkaistu": katkaistu,
        "aikaraja_ylittyi": ylittyi,
    }


def mallille(v, lokissa=False):
    """Tarkistettu vastaus -> mallille annettava teksti (puhdistettu, enintaan MALLILLE_ALKU + MALLILLE_LOPPU merkkia
    tulostetta seka otsake- ja katkaisurivi)."""
    # CRLF on tavallinen rivinvaihto (esim. HTTP-otsikot). Yksinainen CR jaa nakyviin tekstina \x0d, jotta silla ei voi
    # piilottaa tekstia. Muutos koskee vain mallin tekstia: tulosteloki saa alkuperaisen tulosteen.
    alku = puhdista(v["tuloste"].replace("\r\n", "\n"))
    loppu = puhdista(v["tuloste_loppu"].replace("\r\n", "\n"))
    if v["katkaistu"] or loppu or len(alku) > MALLILLE_ALKU + MALLILLE_LOPPU:
        if loppu:
            hanta = loppu[-MALLILLE_LOPPU:]
        else:
            hanta = alku[MALLILLE_ALKU:][-MALLILLE_LOPPU:]
        rivi = "[katkaistu: %d tavua; %s]" % (v["tavuja"], "koko tuloste lokissa" if lokissa
                                               else "tulostetta ei tallennettu")
        teksti = alku[:MALLILLE_ALKU] + "\n" + rivi + "\n" + hanta
    else:
        teksti = alku
    otsake = "paluukoodi=%d kesto_ms=%d tavuja=%d%s" % (
        v["paluukoodi"], v["kesto_ms"], v["tavuja"], " aikaraja_ylittyi" if v["aikaraja_ylittyi"] else "")
    return otsake + "\n" + teksti


class Tulosteloki:
    """Vastaanotettujen tulosteiden JSONL-loki kontissa 122 (tiedosto 0600, ei linkki). Ei tunnusta lokiin.

    `ajo` (ajotunnus, tyokalutarve.AJO_RE) ja `kohde` (KOHDE_RE) kirjoitetaan riville, jos ne on annettu. Rivien
    lukija on aivo.tyokalutarve, joka ohittaa rivit ilman kohdetta (test_komentoloki_sopimus). Kelvoton arvo nostaa
    ValueErrorin jo luonnissa, ei kesken ajon."""

    def __init__(self, polku, ajo=None, kohde=None):
        for nimi, arvo, muoto in (("ajo", ajo, AJO_RE), ("kohde", kohde, KOHDE_RE)):
            if arvo is not None and not (isinstance(arvo, str) and muoto.fullmatch(arvo)):
                raise ValueError(nimi + " ei kelpaa")
        self.polku = str(polku)
        self.tunnisteet = {n: a for n, a in (("ajo", ajo), ("kohde", kohde)) if a is not None}

    def kirjaa(self, komento, v):
        rivi = json.dumps({**v, "aika": int(time.time()), "komento": komento, **self.tunnisteet},
                          ensure_ascii=True) + "\n"
        fd = os.open(self.polku, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            if stat.S_IMODE(os.fstat(fd).st_mode) & 0o077:
                raise KomentoVirhe("tulosteloki_oikeudet")
            data = rivi.encode("ascii")
            while data:
                data = data[os.write(fd, data):]
        finally:
            os.close(fd)


class Komentoistunto:
    """Yhden ajon komennot ajokontin valittajan kautta. `osoite` = http://isanta:portti, `tunnus_tiedosto` = jaetun
    tunnuksen polku. `loki` = Tulosteloki tai None. `avaa` vain testeille (urlopen-yhteensopiva;
    vahti ei paase sen yhteyteen kasiksi, joten maaraaika tarkistetaan silloin vasta kutsun jalkeen)."""

    def __init__(self, osoite, tunnus_tiedosto, loki=None, avaa=None):
        self.pohja = tarkista_osoite(osoite)
        self.tunnus_tiedosto = tunnus_tiedosto
        self.loki = loki
        self.avaa = avaa
        self.nollaustunniste = None

    def _laheta(self, polku, runko, aikaraja_s):
        if polku not in POLUT:
            raise KomentoVirhe("polku_ei_sallittu")
        data = json.dumps(runko, ensure_ascii=True).encode("ascii")
        pyynto = urllib.request.Request(self.pohja + polku, data=data, method="POST", headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + lue_tunnus(self.tunnus_tiedosto)})
        vahti = _Vahti(float(aikaraja_s))
        try:
            with vahti:
                avaa = self.avaa or _avaaja(vahti)
                try:
                    with avaa(pyynto, timeout=float(aikaraja_s)) as v:
                        raaka = v.read(VASTAUS_MAX_TAVUA + 1)
                except urllib.error.HTTPError as e:
                    koodi = "http_%d" % e.code
                    try:
                        d = json.loads(e.read(VIRHE_MAX_TAVUA).decode("utf-8"))
                        if (isinstance(d, dict) and isinstance(d.get("virhe"), str)
                                and VIRHEKOODI_RE.fullmatch(d["virhe"])):
                            koodi = d["virhe"]
                    except (ValueError, OSError, UnicodeDecodeError, RecursionError, http.client.HTTPException):
                        pass
                    finally:
                        e.close()
                    raise KomentoVirhe(MAARAAIKA_KOODI if vahti.ylittyi() else koodi) from None
                # Vahdin katkaisema runko nayttaa lyhyelta vastaukselta, joten tarkistus ennen jasennysta.
                if vahti.ylittyi():
                    raise KomentoVirhe(MAARAAIKA_KOODI)
        except KomentoVirhe:
            raise
        except Exception as e:  # URLError, OSError, HTTPException, aikaraja: vain tyypin nimi
            koodi = MAARAAIKA_KOODI if vahti.ylittyi() else "yhteysvirhe (%s)" % type(e).__name__
            raise KomentoVirhe(koodi) from None
        if len(raaka) > VASTAUS_MAX_TAVUA:
            raise KomentoVirhe("vastaus_liian_suuri")
        try:
            d = json.loads(raaka.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise KomentoVirhe("vastaus_ei_kelpaa") from None
        if not isinstance(d, dict):
            raise KomentoVirhe("vastaus_ei_kelpaa")
        return d

    def aloita(self, hyvaksyja=None):
        """Aloittaa istunnon (/aloita). `hyvaksyja(tunniste)` = esim. komentovalittaja.Nollauskirjanpito.hyvaksy:
        se tarkistaa, etta tunniste on kontin 122 oma ja kayttamaton. Palauttaa tunnisteen."""
        d = self._laheta("/aloita", {}, ALOITA_AIKARAJA_S)
        tunniste = d.get("nollaustunniste")
        if not isinstance(tunniste, str) or not TUNNISTE_RE.fullmatch(tunniste):
            raise KomentoVirhe("vastaus_ei_kelpaa")
        if hyvaksyja is not None:
            hyvaksyja(tunniste)
        self.nollaustunniste = tunniste
        return tunniste

    def aja(self, komento, aikaraja_s):
        """Ajaa komennon. Palauttaa tarkistetun vastauksen sanakirjana (tuloste puhdistamatta) ja kentan `lokissa`."""
        tarkista_komento(komento)
        tarkista_aikaraja(aikaraja_s)
        if self.nollaustunniste is None:
            raise KomentoVirhe("ei_aloitettu")
        d = self._laheta("/komento", {"komento": komento, "aikaraja_s": aikaraja_s}, aikaraja_s + AIKARAJA_VARA_S)
        v = tarkista_vastaus(d)
        lokissa = False
        if self.loki is not None:
            try:
                self.loki.kirjaa(komento, v)
                lokissa = True
            except (KomentoVirhe, OSError):
                pass  # komento on jo ajettu: tuloste annetaan, mutta katkaisurivi ei vaita sita lokissa olevaksi
        v["lokissa"] = lokissa
        return v

    def komento(self, komento, aikaraja_s):
        """Ajaa komennon ja palauttaa mallille annettavan tekstin."""
        v = self.aja(komento, aikaraja_s)
        return mallille(v, lokissa=v["lokissa"])
