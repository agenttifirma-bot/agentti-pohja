#!/usr/bin/env python3
"""Hakusovitin (OpenClaw-kontti CT126): SearXNG-muotoinen haku hakukontin hakuvalittajan kautta. Vain stdlib.

OpenClaw'n SearXNG-lisaosa lahettaa GET /search?q=...&format=json (valinnaisesti categories ja language) ilman
tunnistusotsaketta. Sovitin kuuntelee vain kontin silmukkaosoitetta (127.0.0.1) ja muuntaa pyynnon hakuvalittajan
muotoon:
  GET /search?q=LAUSEKE&format=json[&language=KIELI]
    -> POST http://HAKUKONTTI:8891/haku {lauseke, reitti: "tor", tunnus: "oc-<satunnainen>"[, kieli: KIELI]}
       otsakkeella Authorization: Bearer <avain tiedostosta>
    -> {query, number_of_results, results: [{title, url, content, engine}], unresponsive_engines: [[m, "esto"]]}

Turvaperiaatteet (suunnitelma openclaw-yksityinen-verkkohaku.md kohta 2, Tonyn paatos A1284):
- Kuuntelee vain 127.0.0.1:aa (muut osoitteet hylataan kaynnistyksessa). Asiakkaan osoitteen pitaa olla silmukka.
- Avain luetaan tiedostosta (oletus /etc/hakusovitin/avain, 0640 root:hakusovitin). OpenClaw'n kayttaja ei voi
  lukea sita, joten avain ei ole Gatewayn prosessissa. Avainta ei tulosteta eika kirjata.
- Hakuvalittajan osoite on IP-literaali yksityisessa verkossa (http, ei nimia, ei julkisia osoitteita): Bearer-avain
  kulkee ilman TLS:aa vain isannan sisalla.
- Lokiin vain toiminto, tila, virhekoodi, kesto ja tulosten maara. Ei lauseketta, ei URL:ia, ei tunnusta.
- Rajat ovat koodin vakioita: lauseke enintaan 300 merkkia, pyynnon rivi enintaan 4 kt, vastaus enintaan 256 kt,
  aikaraja 50 s (valittajan 30 s + Torin heratys 15 s + vara), enintaan 4 samanaikaista hakua.
- Uudelleenohjauksia ei seurata (http.client suoraan).

Kaytto:
  hakusovitin.py --valittaja http://IP:8891 [--kuuntele 127.0.0.1:8899] [--avain /etc/hakusovitin/avain]
  hakusovitin.py --valittaja ... --tarkista     kaynnistystarkistus (avain ja osoitteet), ei verkkoa
Ohje: docs/openclaw-haku.md.
"""
import argparse
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
import unicodedata
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# --- Koodin rajat ---
LAUSEKE_MAX = 300           # sama kuin hakuvalittajan raja
PYYNTORIVI_MAX = 4096
VASTAUS_MAX_TAVUA = 256 * 1024
AIKARAJA_S = 50.0
SAMANAIKAISIA_MAX = 4
AVAIN_MIN_PITUUS = 32
TIEDOSTO_MAX_TAVUA = 4096
TULOKSIA_MAX = 10
KENTTA_MAX = 2048
MOOTTORI_MAX = 40
OLETUS_KUUNTELE = "127.0.0.1:8899"
OLETUS_AVAIN = "/etc/hakusovitin/avain"

# --- /sivu (verkkotila vaihe 1): yhden sivun luku valittajan kautta, osoite erikseen sallittava ---
SIVU_URL_MAX = 2048                 # sovittimen oma raja; valittaja tekee lopullisen tarkistuksen (tarkista_url)
OLETUS_SALLITUT = "/etc/hakusovitin/sivu-sallitut"   # root:hakusovitin 0640; rivit "<voimassa_epoch> <url>"
OLETUS_PYYNNOT = "/var/lib/hakusovitin/sivu-pyynnot"  # hakusovitin kirjoittaa (paras yritys); isanta lukee
SALLITUT_MAX_TAVUA = 256 * 1024
PYYNNOT_MAX_TAVUA = 256 * 1024
PYYNNOT_RIVEJA_MAX = 200
SIVU_TEKSTI_MAX = 30000             # sama kuin valittajan siivotun tekstin raja

# Hakukieli normalisoidussa muodossa (fi, fi-FI, all). Kelvoton kieli ohitetaan, jolloin SearXNG kayttaa oletustaan.
KIELI_RE = re.compile(r"(?:all|[a-z]{2,3}(?:-[A-Z]{2})?)")

# Hakuvalittajan virhekoodit, jotka valitetaan kutsujalle sellaisinaan (ei sisaltoa). Muut -> "valittaja_virhe".
TUNNETUT_KOODIT = {
    "lauseke_puuttuu", "lauseke_liian_pitka", "lauseke_ohjausmerkki", "lauseke_estetty", "kiireinen",
    "reitti_poikki", "aikaraja", "searxng_virhe", "searxng_vastaus_liian_suuri", "tunnistus", "tunnus_ei_kelpaa",
    "kieli_ei_kelpaa",
}

# Hakuvalittajan /sivu-virhekoodit, jotka valitetaan kutsujalle sellaisinaan. Muut -> "valittaja_virhe".
SIVU_TUNNETUT = {
    "url_ei_kelpaa", "vain_https", "url_ei_sallittu", "portti_ei_sallittu", "osoite_ei_sallittu", "url_estetty",
    "sivu_ei_saatavilla", "aikaraja", "reitti_poikki", "kiireinen", "tunnistus", "tunnus_ei_kelpaa",
    "reitti_ei_kelpaa", "vastaus_liian_suuri",
}


class Virhe(Exception):
    """Hallittu virhe: koodi palautetaan kutsujalle ja kirjataan lokiin. Ei sisaltoa."""

    def __init__(self, koodi, http_tila=502):
        super().__init__(koodi)
        self.koodi = koodi
        self.http_tila = http_tila


# --- Asetukset ---

def lue_tiedosto(polku, maksimi=TIEDOSTO_MAX_TAVUA):
    """Lukee pienen tiedoston liputuksin O_RDONLY|O_NOFOLLOW|O_CLOEXEC (sama funktio tarkistuksessa ja palvelussa)."""
    fd = os.open(polku, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        data = b""
        while len(data) <= maksimi:
            pala = os.read(fd, maksimi + 1 - len(data))
            if not pala:
                break
            data += pala
    finally:
        os.close(fd)
    if len(data) > maksimi:
        raise ValueError("tiedosto liian suuri")
    return data


def lue_avain(polku):
    avain = lue_tiedosto(polku).decode("ascii").strip()
    if len(avain) < AVAIN_MIN_PITUUS or any(c.isspace() or not c.isprintable() for c in avain):
        raise ValueError("avain ei kelpaa")
    return avain


def kuunteluosoite(teksti):
    """Vain silmukkaosoite 127.0.0.1 ja portti 1-65535."""
    if not isinstance(teksti, str):
        raise ValueError("kuunteluosoite puuttuu")
    isanta, _, portti = teksti.rpartition(":")
    if isanta != "127.0.0.1" or not portti.isdigit() or not 1 <= int(portti) <= 65535:
        raise ValueError("vain 127.0.0.1:PORTTI")
    return isanta, int(portti)


def valittajan_osoite(teksti):
    """http://IP:PORTTI, jossa IP on yksityinen IPv4-osoite (ei silmukka, ei nimi, ei julkinen). Palauttaa (ip, portti)."""
    if not isinstance(teksti, str):
        raise ValueError("valittajan osoite puuttuu")
    u = urllib.parse.urlsplit(teksti)
    if u.scheme != "http" or u.username or u.password or u.query or u.fragment or u.path not in ("", "/"):
        raise ValueError("vain http://IP:PORTTI")
    try:
        ip = ipaddress.IPv4Address(u.hostname or "")
        portti = u.port
    except ValueError:
        raise ValueError("vain IPv4-literaali ja portti") from None
    if portti is None or not 1 <= portti <= 65535:
        raise ValueError("portti puuttuu")
    if not ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        raise ValueError("osoitteen pitaa olla yksityinen sisaverkon osoite")
    return str(ip), portti


# --- Muunnos ---

def _teksti(arvo, maksimi=KENTTA_MAX):
    """Merkkijono ilman ohjausmerkkeja, enintaan maksimi merkkia."""
    if not isinstance(arvo, str):
        return ""
    puhdas = "".join(" " if unicodedata.category(m) in ("Cc", "Cf") else m for m in arvo)
    return " ".join(puhdas.split())[:maksimi]


def normalisoi_kieli(arvo):
    """OpenClaw'n language-arvo -> "fi", "fi-FI" tai "all". Kelvoton tai puuttuva -> None (ei valiteta)."""
    if not isinstance(arvo, str) or not arvo.isascii():
        return None
    kieli, _, maa = arvo.strip().partition("-")
    ehdokas = kieli.lower() + ("-" + maa.upper() if maa else "")
    return ehdokas if KIELI_RE.fullmatch(ehdokas) else None


def jasenna_kysely(polku, kieli_ulos=None):
    """Palauttaa lausekkeen polusta /search?q=...&format=json. Jos kieli_ulos on lista, siihen lisataan normalisoitu
    language-arvo (tai None). Muut parametrit (categories, pageno, ...) ohitetaan."""
    if len(polku) > PYYNTORIVI_MAX:
        raise Virhe("pyynto_liian_pitka", 414)
    u = urllib.parse.urlsplit(polku)
    if u.path.rstrip("/") != "/search":
        raise Virhe("tuntematon_polku", 404)
    try:
        q = urllib.parse.parse_qs(u.query, keep_blank_values=True, strict_parsing=False, errors="strict")
    except (UnicodeDecodeError, ValueError):
        raise Virhe("kysely_ei_kelpaa", 400)
    if q.get("format", ["json"]) != ["json"]:
        raise Virhe("vain_json", 400)
    lausekkeet = q.get("q", [])
    if len(lausekkeet) != 1 or not lausekkeet[0].strip():
        raise Virhe("lauseke_puuttuu", 400)
    lauseke = lausekkeet[0].strip()
    if len(lauseke) > LAUSEKE_MAX:
        raise Virhe("lauseke_liian_pitka", 400)
    if any(unicodedata.category(m) in ("Cc", "Cf") for m in lauseke):
        raise Virhe("lauseke_ohjausmerkki", 400)
    if kieli_ulos is not None:
        kielet = q.get("language", [])
        kieli_ulos.append(normalisoi_kieli(kielet[0]) if len(kielet) == 1 else None)
    return lauseke


def searxng_muotoon(lauseke, vastaus):
    """Hakuvalittajan vastaus -> SearXNG:n JSON-muoto, jota OpenClaw'n lisaosa lukee."""
    if not isinstance(vastaus, dict) or not isinstance(vastaus.get("tulokset"), list):
        raise Virhe("valittaja_virhe", 502)
    tulokset = []
    for t in vastaus["tulokset"]:
        if len(tulokset) >= TULOKSIA_MAX:
            break
        if not isinstance(t, dict):
            continue
        url = _teksti(t.get("url"))
        if not url.startswith(("https://", "http://")):
            continue
        tulokset.append({"title": _teksti(t.get("otsikko")), "url": url, "content": _teksti(t.get("ote")),
                         "engine": _teksti(t.get("moottori"), MOOTTORI_MAX)})
    estaneet = [[_teksti(m, MOOTTORI_MAX), "esto"] for m in (vastaus.get("estaneet") or [])[:50]
                if isinstance(m, str) and m]
    return {"query": lauseke, "number_of_results": len(tulokset), "results": tulokset,
            "unresponsive_engines": estaneet}


def jasenna_sivu(polku):
    """Palauttaa osoitteen polusta /sivu?url=...  Vain https-osoite, ei tunnistetietoja, enintaan SIVU_URL_MAX merkkia.
    Valittaja tekee lopullisen tarkistuksen (tarkista_url); tama on sovittimen kevyt esitarkistus."""
    if len(polku) > PYYNTORIVI_MAX:
        raise Virhe("pyynto_liian_pitka", 414)
    u = urllib.parse.urlsplit(polku)
    if u.path.rstrip("/") != "/sivu":
        raise Virhe("tuntematon_polku", 404)
    try:
        q = urllib.parse.parse_qs(u.query, keep_blank_values=True, strict_parsing=False, errors="strict")
    except (UnicodeDecodeError, ValueError):
        raise Virhe("kysely_ei_kelpaa", 400)
    urlit = q.get("url", [])
    if len(urlit) != 1 or not urlit[0].strip():
        raise Virhe("url_puuttuu", 400)
    url = urlit[0].strip()
    if len(url) > SIVU_URL_MAX:
        raise Virhe("url_liian_pitka", 400)
    if any(ord(m) <= 0x20 or ord(m) == 0x7F or unicodedata.category(m) in ("Cc", "Cf") for m in url):
        raise Virhe("url_ohjausmerkki", 400)
    if not url.lower().startswith("https://"):
        raise Virhe("vain_https", 403)
    # Esto jo sovittimessa: tunnistetiedot osoitteessa (user:pass@) eivat saa kulkea valittajalle.
    try:
        osat = urllib.parse.urlsplit(url)
    except ValueError:
        raise Virhe("url_ei_kelpaa", 400)
    if "@" in osat.netloc or osat.username is not None or osat.password is not None:
        raise Virhe("url_ei_sallittu", 403)
    return url


def sivu_muotoon(vastaus):
    """Hakuvalittajan /sivu-vastaus -> suppea muoto, jonka OpenClaw-lisaosa lukee. Vain tunnetut kentat, tekstille raja."""
    if not isinstance(vastaus, dict) or not isinstance(vastaus.get("teksti"), str):
        raise Virhe("valittaja_virhe", 502)
    teksti = vastaus["teksti"][:SIVU_TEKSTI_MAX]
    ulos = {"teksti": teksti, "merkkeja": len(teksti)}
    loppu_url = _teksti(vastaus.get("url"))
    if loppu_url.startswith("https://"):
        ulos["url"] = loppu_url
    for kentta in ("katkaistu",):
        if isinstance(vastaus.get(kentta), bool):
            ulos[kentta] = vastaus[kentta]
    for kentta in ("ohjauksia",):
        if isinstance(vastaus.get(kentta), int) and 0 <= vastaus[kentta] <= 10:
            ulos[kentta] = vastaus[kentta]
    tyyppi = _teksti(vastaus.get("sisaltotyyppi"), MOOTTORI_MAX)
    if tyyppi:
        ulos["sisaltotyyppi"] = tyyppi
    return ulos


# --- Hakuvalittajan kutsu ---

class Sovitin:
    def __init__(self, avain, valittaja, aikaraja=AIKARAJA_S, kirjoitin=None,
                 sallitut=OLETUS_SALLITUT, pyynnot=OLETUS_PYYNNOT):
        self._otsake = "Bearer " + avain
        self.ip, self.portti = valittaja
        self.aikaraja = min(float(aikaraja), AIKARAJA_S)
        self.vapaat = threading.BoundedSemaphore(SAMANAIKAISIA_MAX)
        self._kirjoitin = kirjoitin if kirjoitin is not None else sys.stderr
        self._lukko = threading.Lock()
        self.sallitut = sallitut      # salli-lista (vain luku); rivit "<voimassa_epoch> <url>"
        self.pyynnot = pyynnot        # odottavien osoitteiden loki (paras yritys)
        self._pyyntolukko = threading.Lock()

    def kirjaa(self, **kentat):
        """Yksi JSON-rivi journaliin. Kentissa ei koskaan ole lauseketta, URL:ia, tunnusta eika avainta."""
        sallitut = {k: kentat.get(k) for k in ("toiminto", "tila", "virhe", "kesto_ms", "tuloksia")}
        with self._lukko:
            self._kirjoitin.write(json.dumps(sallitut) + "\n")
            self._kirjoitin.flush()

    def _kutsu(self, polku, pyynto):
        """Lahettaa POST <polku> pyynnon valittajalle Bearer-avaimella; palauttaa (status, vastaus_dict).
        Kokonaisaikaraja: hidas tippuva vastaus ei pida yhteytta auki yli rajan (socket-aikaraja on lukukohtainen)."""
        runko = json.dumps(pyynto, ensure_ascii=False).encode("utf-8")
        laukesi = threading.Event()
        yhteys = http.client.HTTPConnection(self.ip, self.portti, timeout=self.aikaraja)
        ajastin = None
        try:
            yhteys.connect()
            ajastin = threading.Timer(self.aikaraja, _katkaise, (yhteys.sock, laukesi))
            ajastin.daemon = True
            ajastin.start()
            yhteys.request("POST", polku, body=runko, headers={
                "Authorization": self._otsake, "Content-Type": "application/json", "Accept": "application/json"})
            v = yhteys.getresponse()
            data = _lue(v)
        except Virhe:
            raise
        except socket.timeout:
            raise Virhe("aikaraja", 504)
        except (OSError, http.client.HTTPException):
            raise Virhe("aikaraja", 504) if laukesi.is_set() else Virhe("valittaja_ei_vastaa", 502)
        finally:
            if ajastin is not None:
                ajastin.cancel()
            yhteys.close()
        if laukesi.is_set():
            raise Virhe("aikaraja", 504)
        try:
            vastaus = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise Virhe("valittaja_virhe", 502)
        return v.status, vastaus

    def hae(self, lauseke, kieli=None):
        """Palauttaa SearXNG-muotoisen vastauksen tai nostaa Virhe-poikkeuksen."""
        pyynto = {"lauseke": lauseke, "reitti": "tor", "tunnus": "oc-" + secrets.token_hex(8)}
        if kieli:
            pyynto["kieli"] = kieli
        status, vastaus = self._kutsu("/haku", pyynto)
        if status != 200:
            koodi = vastaus.get("virhe") if isinstance(vastaus, dict) else None
            koodi = koodi if isinstance(koodi, str) and koodi in TUNNETUT_KOODIT else "valittaja_virhe"
            if status == 401:
                raise Virhe("tunnistus", 502)
            raise Virhe(koodi, status if status in (400, 503, 504) else 502)
        return searxng_muotoon(lauseke, vastaus)

    def hae_sivu(self, url):
        """Palauttaa sivun suppean muodon tai nostaa Virhe-poikkeuksen.
        Puolustus syvyyteen: varmistaa osoitteen sallinnan myos tassa, vaikka _kasittele_sivu tarkistaa sen jo
        (ja hoitaa odottaa_vahvistusta-haaran). Suora kutsu ei siis voi ohittaa sallintaa."""
        if not self.sivu_sallittu(url, int(time.time())):
            raise Virhe("ei_sallittu", 403)
        pyynto = {"url": url, "reitti": "tor", "tunnus": "oc-" + secrets.token_hex(8)}
        status, vastaus = self._kutsu("/sivu", pyynto)
        if status != 200:
            koodi = vastaus.get("virhe") if isinstance(vastaus, dict) else None
            koodi = koodi if isinstance(koodi, str) and koodi in SIVU_TUNNETUT else "valittaja_virhe"
            if status == 401:
                raise Virhe("tunnistus", 502)
            raise Virhe(koodi, status if status in (400, 403, 404, 502, 503, 504) else 502)
        return sivu_muotoon(vastaus)

    def sivu_sallittu(self, url, nyt):
        """True, jos osoite on salli-listassa tasmalleen ja voimassa (ei vanhentunut). Lista: rivit '<voimassa_epoch> <url>'."""
        try:
            data = lue_tiedosto(self.sallitut, maksimi=SALLITUT_MAX_TAVUA)
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            return False
        for rivi in data.decode("utf-8", "replace").splitlines():
            rivi = rivi.strip()
            if not rivi or rivi.startswith("#"):
                continue
            osat = rivi.split(" ", 1)
            if len(osat) != 2 or not osat[0].isdigit():
                continue
            if osat[1].strip() == url and int(osat[0]) >= nyt:
                return True
        return False

    def kirjaa_pyynto(self, url, nyt):
        """Lisaa odottavan osoitteen pyyntotiedostoon (paras yritys; ei nosta poikkeusta). Dedup viimeista vastaan,
        rajaa PYYNNOT_RIVEJA_MAX viimeiseen. Osoite ei koskaan mene journaliin (kirjaa()), vain tahan tiedostoon."""
        if not self.pyynnot:
            return
        with self._pyyntolukko:
            try:
                try:
                    vanha = lue_tiedosto(self.pyynnot, maksimi=PYYNNOT_MAX_TAVUA).decode("utf-8", "replace")
                except FileNotFoundError:
                    vanha = ""
                rivit = [r for r in vanha.splitlines() if r.strip()]
                if rivit and rivit[-1].split(" ", 1)[-1].strip() == url:
                    return  # sama osoite juuri kirjattu
                rivit.append("%d %s" % (nyt, url))
                rivit = rivit[-PYYNNOT_RIVEJA_MAX:]
                tmp = self.pyynnot + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write("\n".join(rivit) + "\n")
                os.replace(tmp, self.pyynnot)
            except OSError:
                return


def _katkaise(soketti, laukesi):
    laukesi.set()
    try:
        soketti.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _lue(v):
    pituus = v.getheader("Content-Length")
    if pituus is not None and (not pituus.isdigit() or int(pituus) > VASTAUS_MAX_TAVUA):
        raise Virhe("vastaus_liian_suuri", 502)
    data = b""
    while True:
        pala = v.read(65536)
        if not pala:
            return data
        data += pala
        if len(data) > VASTAUS_MAX_TAVUA:
            raise Virhe("vastaus_liian_suuri", 502)


# --- HTTP-palvelin (vain silmukka) ---

def tee_kasittelija(sovitin):
    class Kasittelija(BaseHTTPRequestHandler):
        server_version = "hakusovitin"
        sys_version = ""
        protocol_version = "HTTP/1.1"
        timeout = 10

        def log_message(self, *args):  # ei oletuspaasylokia (se sisaltaisi polun ja lausekkeen)
            pass

        def log_error(self, *args):    # ei http.serverin virherivia (se voi sisaltaa pyyntorivin)
            pass

        def _laheta(self, tila, runko):
            data = json.dumps(runko, ensure_ascii=False).encode("utf-8")
            self.close_connection = True
            try:
                self.send_response(tila)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                pass

        def _ei_sallittu(self):
            sovitin.kirjaa(toiminto="metodi", tila=405, virhe="metodi_ei_sallittu", kesto_ms=0, tuloksia=0)
            self._laheta(405, {"error": "metodi_ei_sallittu"})

        do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _ei_sallittu

        def do_GET(self):
            polku = urllib.parse.urlsplit(self.path).path.rstrip("/")
            if polku == "/sivu":
                self._kasittele_sivu()
            else:
                self._kasittele_haku()

        def _kasittele_haku(self):
            alku = time.monotonic()
            tila, virhe, tuloksia = 200, None, 0
            try:
                kieli = []
                lauseke = jasenna_kysely(self.path, kieli)
                if not sovitin.vapaat.acquire(blocking=False):
                    raise Virhe("kiireinen", 503)
                try:
                    runko = sovitin.hae(lauseke, kieli[0])
                finally:
                    sovitin.vapaat.release()
                tuloksia = len(runko["results"])
            except Virhe as v:
                tila, virhe = v.http_tila, v.koodi
                runko = {"error": v.koodi}
            except Exception as e:  # odottamaton: vain tyypin nimi
                tila, virhe = 500, "sisainen:" + type(e).__name__
                runko = {"error": "sisainen"}
            sovitin.kirjaa(toiminto="haku", tila=tila, virhe=virhe, kesto_ms=int((time.monotonic() - alku) * 1000),
                           tuloksia=tuloksia)
            self._laheta(tila, runko)

        def _kasittele_sivu(self):
            alku = time.monotonic()
            tila, virhe = 200, None
            try:
                url = jasenna_sivu(self.path)
                nyt = int(time.time())
                if not sovitin.sivu_sallittu(url, nyt):
                    sovitin.kirjaa_pyynto(url, nyt)   # koko osoite vain pyyntotiedostoon, ei journaliin
                    raise Virhe("odottaa_vahvistusta", 403)
                if not sovitin.vapaat.acquire(blocking=False):
                    raise Virhe("kiireinen", 503)
                try:
                    runko = sovitin.hae_sivu(url)
                finally:
                    sovitin.vapaat.release()
            except Virhe as v:
                tila, virhe = v.http_tila, v.koodi
                runko = {"error": v.koodi}
            except Exception as e:  # odottamaton: vain tyypin nimi
                tila, virhe = 500, "sisainen:" + type(e).__name__
                runko = {"error": "sisainen"}
            sovitin.kirjaa(toiminto="sivu", tila=tila, virhe=virhe, kesto_ms=int((time.monotonic() - alku) * 1000),
                           tuloksia=0)
            self._laheta(tila, runko)

    return Kasittelija


class Palvelin(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def verify_request(self, request, client_address):
        try:
            return ipaddress.ip_address(client_address[0]).is_loopback
        except (ValueError, IndexError, TypeError):
            return False

    def handle_error(self, request, client_address):
        tyyppi = type(sys.exc_info()[1]).__name__
        sys.stderr.write(json.dumps({"toiminto": "kasittelyvirhe", "virhe": tyyppi}) + "\n")


def kaynnistystarkistus(args, tuloste=None):
    tuloste = tuloste if tuloste is not None else sys.stdout
    vaihe = "osoitteet"
    try:
        kuunteluosoite(args.kuuntele)
        valittajan_osoite(args.valittaja)
        vaihe = "avain"
        lue_avain(args.avain)
    except Exception as e:
        tuloste.write("TARKISTUS: VIRHE %s %s\n" % (vaihe, type(e).__name__))
        return 1
    tuloste.write("TARKISTUS: OK\n")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Hakusovitin: SearXNG-muotoinen haku hakuvalittajan kautta")
    ap.add_argument("--valittaja", help="pakollinen: hakuvalittajan osoite http://IP:PORTTI (yksityinen IPv4)")
    ap.add_argument("--kuuntele", default=OLETUS_KUUNTELE, help="vain 127.0.0.1:PORTTI")
    ap.add_argument("--avain", default=OLETUS_AVAIN)
    ap.add_argument("--sallitut", default=OLETUS_SALLITUT,
                    help="/sivu-osoitteiden salli-lista (vain luku); rivit '<voimassa_epoch> <url>'")
    ap.add_argument("--pyynnot", default=OLETUS_PYYNNOT, help="/sivu-odottavien osoitteiden loki (paras yritys)")
    ap.add_argument("--tarkista", action="store_true", help="kaynnistystarkistus: osoitteet ja avain")
    args = ap.parse_args(argv)
    if args.tarkista:
        return kaynnistystarkistus(args)
    try:
        osoite = kuunteluosoite(args.kuuntele)
        valittaja = valittajan_osoite(args.valittaja)
        sovitin = Sovitin(lue_avain(args.avain), valittaja, sallitut=args.sallitut, pyynnot=args.pyynnot)
        palvelin = Palvelin(osoite, tee_kasittelija(sovitin))
    except Exception as e:
        sys.stderr.write("hakusovitin: kaynnistys epaonnistui: %s\n" % type(e).__name__)
        return 1
    sovitin.kirjaa(toiminto="kaynnistys", tila=0, virhe=None, kesto_ms=0, tuloksia=0)
    try:
        palvelin.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        palvelin.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
