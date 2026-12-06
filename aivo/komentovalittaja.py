#!/usr/bin/env python3
"""Komentovalittaja (ajokontti): Aivon ainoa reitti ajaa komentoja eristetyssa ajokontissa. Vain stdlib.

Pohja: suunnitelma claude-jono/suunnitelmat/aivo-oppimistiimi-rakennus.md, kohdat 1 ("Nollaus") ja 2
("Komentovalittaja", "Tulosteen rajaus"), vaihe 2. Rakenne hakuvalittajan mallilla (isanta/hakukontti/hakuvalittaja.py),
mutta tiedosto on itsenainen, koska ajokonttiin asennetaan vain tama tiedosto.

Rajapinta (vain kontille 122, jaettu avain otsakkeessa Authorization: Bearer, runko JSON):
  Kuuntelee vain asetetussa osoitteessa (--kuuntele IP:PORTTI, ei 0.0.0.0 eika ::) ja sulkee yhteydet muista kuin
  sallituista osoitteista (--salli) ennen pyynnon lukemista. Palomuuri on ensimmainen raja, tama toinen.
  POST /aloita {}                          -> {nollaustunniste}
  POST /komento {komento, aikaraja_s}      -> {paluukoodi, kesto_ms, tavuja, sha256, tuloste, tuloste_loppu,
                                               ohitettu_tavuja, katkaistu, aikaraja_ylittyi}

Turvaperiaatteet:
- Komentoja EI suodateta (A1222). Turva tulee eristyksesta: ajokontti, oma silta, nft-taulu ja nollaus.
- Valittaja toimii kayttajana `valittaja`. Komento ajetaan eri kayttajana (--kayttaja, esim. `harjoitus`), jolla ei ole
  sudo-oikeutta. Kayttaja ei saa olla root eika valittajan oma kayttaja (muuten komento voisi lukea avaimen).
  Palvelu tarvitsee kyvyt CAP_SETUID, CAP_SETGID (kayttajanvaihto) ja CAP_KILL (toisen kayttajan ryhman lopetus),
  systemd: AmbientCapabilities. Vaihto tehdaan setprivilla, joka tyhjentaa komennolta kaikki kyvyt (myos ambient)
  ja asettaa no_new_privs-lipun. --tarkista todentaa taman ajamalla oikean komennon harjoituskayttajana.
- Jokainen komento ajetaan omassa istunnossaan ja prosessiryhmassaan (setsid). Aikarajan (1-600 s) ylittyessa koko ryhma
  lopetetaan signaalilla SIGKILL. Jos lopetus epaonnistuu, valittaja ei aja uusia komentoja ennen uudelleenkaynnistysta. Myos normaalin paattymisen jalkeen ryhman jaljelle jaaneet prosessit lopetetaan, jotta
  taustalle jatetty prosessi ei jaa pitamaan putkea auki. Prosessi, joka irrottautuu omaan istuntoonsa, jaa eloon;
  sen poistaa nollaus (pct rollback).
- Tuloste (stdout ja stderr yhdessa) luetaan kokonaan, mutta vastaukseen otetaan enintaan TULOSTE_MAX_TAVUA. Jos
  tuloste on pidempi, palautetaan alku (3/4) kentassa `tuloste` ja loppu (1/4) kentassa `tuloste_loppu`.
  `tavuja` ja `sha256` lasketaan koko tulosteesta. Vastaus on enintaan TULOSTE_MAX_TAVUA + KEHYS_MAX_TAVUA tavua,
  myos silloin, kun JSON-koodaus kasvattaa tekstia (ohjausmerkit, korvausmerkit).
- Kertakayttoinen nollaustunniste: isannan nollausskripti kirjoittaa uuden tunnisteen ajokonttiin (--nollaustunniste)
  ja konttiin 122. /aloita palauttaa tunnisteen vain, jos sita ei ole viela kaytetty, ja merkitsee sen kaytetyksi
  (--tila-hakemistoon). /komento toimii vain aloitetussa istunnossa, jonka tunniste on yha voimassa. Kontti 122 tarkistaa
  luokalla Nollauskirjanpito, etta valittajan ilmoittama tunniste on sama kuin sen oma ja kayttamaton, ja merkitsee sen
  kaytetyksi. Nain palauttamattomassa kontissa ei voi aloittaa uutta ajoa.
- Avaintiedosto ja tunnistetiedosto avataan O_NOFOLLOW-lipulla, ja niiden oikeuksien pitaa olla 0600 (tai tiukemmat).
- Lokiin (journald, stderr) yksi JSON-rivi pyyntoa kohden: toiminto, tila, virhe, kesto_ms, tavuja, paluukoodi.
  Komentoa eika tulostetta kirjata (koko loki on kontissa 122, A1222).

Rajat ovat koodin vakioita. Konstruktorin arvot saavat vain pienentaa niita.
"""
import argparse
import fcntl
import hashlib
import hmac
import ipaddress
import json
import os
import pwd
import re
import selectors
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# --- Koodin rajat (asetus saa vain pienentaa) ---
KOMENTO_MAX_MERKKIA = 4000
AIKARAJA_MIN_S = 1
AIKARAJA_MAX_S = 600
TULOSTE_MAX_TAVUA = 1024 * 1024  # 1 MiB
KEHYS_MAX_TAVUA = 4096  # JSON-kehys tulosteen ymparilla
PYYNTO_MAX_TAVUA = 32 * 1024  # 4 000 merkkia JSON-koodattuna mahtuu
LUKU_PALA = 64 * 1024
LOPETUS_ODOTUS_S = 2.0  # ryhman lopetuksen jalkeen putkea luetaan enintaan nain kauan
SAMANAIKAISIA_MAX = 1
AVAIN_MIN_PITUUS = 32
TIEDOSTO_MAX_TAVUA = 4096
TUNNISTE_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
KUORI = ("/bin/bash", "--noprofile", "--norc", "-c")
SETPRIV = "/usr/bin/setpriv"  # util-linux
ENV = "/usr/bin/env"  # coreutils (-C vaatii 8.28+)
POLKU = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
KAYTETTY_NIMI = "nollaustunniste.kaytetty"


class Virhe(Exception):
    """Hallittu virhe: koodi palautetaan kutsujalle ja kirjataan lokiin. Ei sisaltoa."""

    def __init__(self, koodi, http_tila=400, **lisa):
        super().__init__(koodi)
        self.koodi = koodi
        self.http_tila = http_tila
        self.lisa = lisa


# --- Tiedostot ---

def lue_tiedosto(polku, maksimi=TIEDOSTO_MAX_TAVUA, vaadi_0600=True):
    """Lukee pienen tiedoston liputuksin O_RDONLY|O_NOFOLLOW|O_CLOEXEC. Ryhman tai muiden oikeudet -> ValueError."""
    fd = os.open(polku, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        tila = os.fstat(fd)
        if not stat.S_ISREG(tila.st_mode):
            raise ValueError("ei tavallinen tiedosto")
        if vaadi_0600 and tila.st_mode & 0o077:
            raise ValueError("oikeudet liian vapaat")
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
    if len(avain) < AVAIN_MIN_PITUUS or any(c.isspace() for c in avain):
        raise ValueError("avain ei kelpaa")
    return avain


def lue_tunniste(polku):
    """Nollaustunniste tiedostosta. Puuttuva tai kelvoton -> Virhe (ei sisaltoa)."""
    try:
        tunniste = lue_tiedosto(polku).decode("ascii").strip()
    except FileNotFoundError:
        raise Virhe("nollaus_puuttuu", 503)
    except (OSError, ValueError):
        raise Virhe("nollaus_ei_kelpaa", 503)
    if not TUNNISTE_RE.fullmatch(tunniste):
        raise Virhe("nollaus_ei_kelpaa", 503)
    return tunniste


def _tiiviste(teksti):
    return hashlib.sha256(teksti.encode("ascii")).hexdigest()


def _merkitse_kaytetyksi(polku, tunniste):
    """Kirjoittaa kaytetyn tunnisteen tiivisteen tiedostoon (0600, ei symlinkkia). Palauttaa False, jos jo kaytetty."""
    fd = os.open(polku, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        data = b""
        while True:
            pala = os.pread(fd, LUKU_PALA, len(data))
            if not pala:
                break
            data += pala
        tiiviste = _tiiviste(tunniste)
        if tiiviste in data.decode("ascii", "replace").split():
            return False
        os.write(fd, (tiiviste + "\n").encode("ascii"))
        os.fsync(fd)
        return True
    finally:
        os.close(fd)


class Nollauskirjanpito:
    """Kontin 122 puoli: hyvaksyy valittajan ilmoittaman tunnisteen vain, jos se on sama kuin oma ja kayttamaton.

    oma_polku: isannan nollausskriptin kirjoittama tunniste (0600). kaytetyt_polku: kaytettyjen tunnisteiden tiivisteet.
    """

    def __init__(self, oma_polku, kaytetyt_polku):
        self.oma_polku = oma_polku
        self.kaytetyt_polku = kaytetyt_polku

    def hyvaksy(self, ilmoitettu):
        oma = lue_tunniste(self.oma_polku)
        if not isinstance(ilmoitettu, str) or not TUNNISTE_RE.fullmatch(ilmoitettu):
            raise Virhe("tunniste_ei_kelpaa", 409)
        if not hmac.compare_digest(ilmoitettu.encode("ascii"), oma.encode("ascii")):
            raise Virhe("tunniste_ei_tasmaa", 409)
        if not _merkitse_kaytetyksi(self.kaytetyt_polku, oma):
            raise Virhe("tunniste_kaytetty", 409)
        return True


# --- Prosessin kaynnistys (injektoitava testeja varten) ---

def ymparisto(koti, kayttaja):
    return {"PATH": POLKU, "HOME": koti, "USER": kayttaja, "LOGNAME": kayttaja, "LANG": "C.UTF-8", "TERM": "dumb"}


def setpriv_argv(uid, gid):
    """Kayttajanvaihto setprivilla: uid/gid, ei lisaryhmia, kaikki periytyvat ja ambient-kyvyt pois, no_new_privs.

    Popenin user/group-liput eivat riita: valittajan ambient-kyvyt (CAP_SETUID, CAP_SETGID, CAP_KILL) sailyisivat
    execve:ssa nollasta poikkeavan uid:n vaihdossa, ja komento paasisi rootiksi. Ilman ambient- ja periytyvia kykyja
    execve tyhjentaa kyvyt, ja no_new_privs estaa setuid-ohjelmat ja tiedostokyvyt (sudo, su).
    """
    return [SETPRIV, "--reuid=%d" % uid, "--regid=%d" % gid, "--clear-groups", "--inh-caps=-all",
            "--ambient-caps=-all", "--no-new-privs", "--"]


def tee_kaynnistaja(kayttaja):
    """Tuotannon kaynnistaja: komento ajetaan kayttajana `kayttaja` ilman lisaryhmia ja kykyja taman kotihakemistossa.

    Root ja valittajan oma kayttaja hylataan. Palauttaa funktion (argv, **liput) -> Popen.
    """
    tiedot = pwd.getpwnam(kayttaja)
    if tiedot.pw_uid == 0 or tiedot.pw_uid == os.geteuid():
        raise ValueError("kayttaja ei kelpaa")
    uid, gid, koti = tiedot.pw_uid, tiedot.pw_gid, tiedot.pw_dir
    env = ymparisto(koti, kayttaja)
    # Kotihakemistoon siirrytaan vasta kayttajanvaihdon jalkeen (env -C), koska koti voi olla 0700.
    etuliite = setpriv_argv(uid, gid) + [ENV, "-C", koti, "--"]

    def kaynnista(argv, **liput):
        return subprocess.Popen(etuliite + list(argv), cwd="/", env=env, umask=0o077, **liput)

    kaynnista.uid = uid
    kaynnista.gid = gid
    return kaynnista


def lopeta_ryhma(pgid, signaali=signal.SIGKILL):
    """Lahettaa signaalin koko ryhmalle. Tyhja ryhma ohitetaan; muu virhe (esim. EPERM ilman CAP_KILL) nousee."""
    try:
        os.killpg(pgid, signaali)
    except ProcessLookupError:
        pass


def _paattynyt(proc):
    """True, jos prosessi on paattynyt. Ei korjaa prosessia (WNOWAIT), joten pgid pysyy varattuna ryhman lopetukseen asti."""
    if proc.returncode is not None:
        return True
    if hasattr(os, "waitid") and hasattr(os, "WNOWAIT"):
        try:
            return os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
        except ChildProcessError:
            pass
    return proc.poll() is not None


def tarkista_kyvyt(status, odotettu_uid, odotettu_gid=None):
    """/proc/self/status-teksti komennon kayttajana -> ValueError, jos kykyja on, uid on vaara tai no_new_privs puuttuu."""
    kentat = {}
    for rivi in status.splitlines():
        avain, _, arvo = rivi.partition(":")
        kentat[avain.strip()] = arvo.split()
    for nimi in ("CapInh", "CapPrm", "CapEff", "CapAmb"):
        if not kentat.get(nimi) or int(kentat[nimi][0], 16) != 0:
            raise ValueError("kyvyt eivat ole tyhjat: %s" % nimi)
    if kentat.get("NoNewPrivs") != ["1"]:
        raise ValueError("no_new_privs puuttuu")
    if [int(x) for x in kentat.get("Uid", [])] != [odotettu_uid] * 4:
        raise ValueError("uid ei tasmaa")
    if odotettu_gid is not None:
        if [int(x) for x in kentat.get("Gid", [])] != [odotettu_gid] * 4:
            raise ValueError("gid ei tasmaa")
        if kentat.get("Groups", []) not in ([], [str(odotettu_gid)]):
            raise ValueError("lisaryhmia")
    return True


# --- Valittaja ---

def tarkista_komento(komento):
    if not isinstance(komento, str) or not komento.strip():
        raise Virhe("komento_puuttuu", 400)
    if len(komento) > KOMENTO_MAX_MERKKIA:
        raise Virhe("komento_liian_pitka", 400)
    if "\x00" in komento:
        raise Virhe("komento_ei_kelpaa", 400)
    return komento


def tarkista_aikaraja(arvo, maksimi=AIKARAJA_MAX_S):
    if isinstance(arvo, bool) or not isinstance(arvo, int):
        raise Virhe("aikaraja_ei_kelpaa", 400)
    if not AIKARAJA_MIN_S <= arvo <= maksimi:
        raise Virhe("aikaraja_ei_kelpaa", 400)
    return arvo


def _koodattu(teksti):
    return len(json.dumps(teksti, ensure_ascii=False).encode("utf-8"))


def rajaa_tuloste(raaka, maksimi=TULOSTE_MAX_TAVUA, lopusta=False):
    """Raakatavut -> (teksti, katkaistu). Teksti mahtuu JSON-koodattuna (ensure_ascii=False) enintaan `maksimi` tavuun.

    Pisin mahtuva alku (tai `lopusta`: loppu) haetaan puolitushaulla, joten ohjaus- ja korvausmerkit eivat tyhjenna tulostetta.
    """
    katkaistu = len(raaka) > maksimi
    raaka = raaka[-maksimi:] if lopusta else raaka[:maksimi]
    teksti = raaka.decode("utf-8", "replace") if raaka else ""

    def osa(n):
        return teksti[len(teksti) - n:] if lopusta else teksti[:n]

    if _koodattu(teksti) <= maksimi:
        return teksti, katkaistu
    ala, yla = 0, len(teksti)  # osa(ala) mahtuu, osa(yla) ei
    while yla - ala > 1:
        keski = (ala + yla) // 2
        if _koodattu(osa(keski)) <= maksimi:
            ala = keski
        else:
            yla = keski
    return osa(ala), True


class Valittaja:
    def __init__(self, avain, kaynnista, nollaus_polku, tila_hakemisto, lopeta=lopeta_ryhma, loki=None,
                 tuloste_max=TULOSTE_MAX_TAVUA, aikaraja_max=AIKARAJA_MAX_S, kello=time.monotonic):
        if not isinstance(avain, str) or len(avain) < AVAIN_MIN_PITUUS:
            raise ValueError("avain ei kelpaa")
        self._avain = avain.encode("ascii")
        self.kaynnista = kaynnista
        self.lopeta = lopeta
        self.nollaus_polku = nollaus_polku
        self.kaytetty_polku = os.path.join(tila_hakemisto, KAYTETTY_NIMI)
        self.loki = loki if loki is not None else sys.stderr
        self.tuloste_max = min(int(tuloste_max), TULOSTE_MAX_TAVUA)
        self.hanta_max = self.tuloste_max // 4  # yli rajan menevasta tulosteesta palautetaan alku (3/4) ja loppu (1/4)
        self.aikaraja_max = min(int(aikaraja_max), AIKARAJA_MAX_S)
        self.kello = kello
        self._istunto = None  # aloitetun istunnon tunnisteen tiiviste
        self._rikki = False  # ryhman lopetus epaonnistui: uusia komentoja ei ajeta ennen uudelleenkaynnistysta
        self._lukko = threading.Lock()
        self._lokilukko = threading.Lock()
        self.vapaat = threading.BoundedSemaphore(SAMANAIKAISIA_MAX)

    def tunnistus_ok(self, otsake):
        if not otsake or not otsake.startswith("Bearer "):
            return False
        try:
            annettu = otsake[7:].strip().encode("ascii")
        except UnicodeEncodeError:
            return False
        return hmac.compare_digest(annettu, self._avain)

    def kirjaa(self, **kentat):
        rivi = json.dumps(kentat, ensure_ascii=True, sort_keys=True)
        with self._lokilukko:
            self.loki.write(rivi + "\n")
            self.loki.flush()

    # /aloita
    def aloita(self, pyynto=None):
        tunniste = lue_tunniste(self.nollaus_polku)
        with self._lukko:
            try:
                uusi = _merkitse_kaytetyksi(self.kaytetty_polku, tunniste)
            except OSError:
                raise Virhe("tila_ei_kirjoitettavissa", 503)
            if not uusi:
                raise Virhe("tunniste_kaytetty", 409)
            self._istunto = _tiiviste(tunniste)
        return {"nollaustunniste": tunniste}

    def _istunto_voimassa(self):
        with self._lukko:
            istunto = self._istunto
        if istunto is None:
            raise Virhe("ei_istuntoa", 409)
        try:
            nykyinen = _tiiviste(lue_tunniste(self.nollaus_polku))
        except Virhe:
            raise Virhe("ei_istuntoa", 409)
        if not hmac.compare_digest(istunto, nykyinen):
            raise Virhe("ei_istuntoa", 409)

    # /komento
    def komento(self, pyynto):
        komento = tarkista_komento(pyynto.get("komento"))
        aikaraja = tarkista_aikaraja(pyynto.get("aikaraja_s"), self.aikaraja_max)
        self._istunto_voimassa()
        return self.aja(komento, aikaraja)

    def aja(self, komento, aikaraja):
        """Ajaa komennon omassa prosessiryhmassaan. Palauttaa vastauksen sanakirjana."""
        if self._rikki:
            raise Virhe("lopetus_epaonnistui", 503)
        alku = self.kello()
        takaraja = alku + aikaraja
        try:
            proc = self.kaynnista(list(KUORI) + [komento], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
        except OSError:
            raise Virhe("kaynnistys_epaonnistui", 500)
        pgid = proc.pid  # setsid: prosessi on ryhmansa johtaja
        fd = proc.stdout.fileno()
        tiiviste = hashlib.sha256()
        talteen = bytearray()  # alku, enintaan tuloste_max tavua
        hanta = bytearray()  # sen jalkeen tulleen loppu, enintaan hanta_max tavua (trimmataan erissa)
        tavuja = 0
        aikaraja_ylittyi = False
        lopetettu = [False]
        lopetus_virhe = [False]
        luku_takaraja = None  # kun ryhma on lopetettu, putkea luetaan enintaan LOPETUS_ODOTUS_S

        def lopeta():
            if lopetettu[0]:
                return
            lopetettu[0] = True
            try:
                self.lopeta(pgid, signal.SIGKILL)
            except PermissionError:
                # macOS/BSD antaa EPERM, kun ryhmassa on jaljella vain zombi (korjaamaton johtaja). Korjataan
                # paattynyt johtaja ja yritetaan uudelleen: tyhja ryhma -> ohitetaan, elava vieras ryhma -> virhe.
                if not _paattynyt(proc):
                    lopetus_virhe[0] = True
                    return
                proc.wait()
                try:
                    self.lopeta(pgid, signal.SIGKILL)
                except OSError:
                    lopetus_virhe[0] = True
            except OSError:  # ryhma jai eloon
                lopetus_virhe[0] = True

        valitsin = selectors.DefaultSelector()
        valitsin.register(fd, selectors.EVENT_READ)
        try:
            while True:
                nyt = self.kello()
                if not lopetettu[0] and nyt >= takaraja:
                    aikaraja_ylittyi = True
                    lopeta()
                    luku_takaraja = nyt + LOPETUS_ODOTUS_S
                if not lopetettu[0] and _paattynyt(proc):
                    lopeta()  # paaprosessi paattyi: ryhman jaljelle jaaneet (taustaprosessit) lopetetaan
                    luku_takaraja = nyt + LOPETUS_ODOTUS_S
                if luku_takaraja is not None and nyt >= luku_takaraja:
                    break  # istunnostaan irronnut prosessi pitaa putkea auki: lopetetaan luku
                raja = (luku_takaraja if luku_takaraja is not None else takaraja) - nyt
                if not valitsin.select(max(0.0, min(raja, 0.2))):
                    continue
                pala = os.read(fd, LUKU_PALA)
                if not pala:
                    # Putki suljettu, mutta prosessi voi jatkaa: odotetaan paattymista aikarajaan asti.
                    while not lopetettu[0] and not _paattynyt(proc):
                        if self.kello() >= takaraja:
                            aikaraja_ylittyi = True
                            break
                        time.sleep(0.05)
                    lopeta()
                    break
                tavuja += len(pala)
                tiiviste.update(pala)
                vapaa = self.tuloste_max - len(talteen)
                if vapaa > 0:
                    talteen += pala[:vapaa]
                    pala = pala[vapaa:]
                if pala:
                    hanta += pala
                    if len(hanta) > 2 * self.hanta_max:
                        del hanta[:len(hanta) - self.hanta_max]
        finally:
            valitsin.close()
            proc.stdout.close()
            lopeta()
            try:
                proc.wait(timeout=LOPETUS_ODOTUS_S)
            except subprocess.TimeoutExpired:
                lopetus_virhe[0] = True
                try:
                    proc.kill()
                    proc.wait(timeout=LOPETUS_ODOTUS_S)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        if lopetus_virhe[0]:
            self._rikki = True
            raise Virhe("lopetus_epaonnistui", 500)
        if tavuja <= self.tuloste_max:
            teksti, katkaistu = rajaa_tuloste(bytes(talteen), self.tuloste_max)
            loppu, ohitettu = "", 0
        else:
            alku_max = self.tuloste_max - self.hanta_max
            loppu_raaka = bytes((talteen[alku_max:] + hanta)[-self.hanta_max:])
            teksti, _ = rajaa_tuloste(bytes(talteen[:alku_max]), alku_max)
            loppu, _ = rajaa_tuloste(loppu_raaka, self.hanta_max, lopusta=True)
            ohitettu = tavuja - alku_max - len(loppu_raaka)
            katkaistu = True
        return {
            "paluukoodi": proc.returncode,
            "kesto_ms": int((self.kello() - alku) * 1000),
            "tavuja": tavuja,
            "sha256": tiiviste.hexdigest(),
            "tuloste": teksti,
            "tuloste_loppu": loppu,
            "ohitettu_tavuja": ohitettu,
            "katkaistu": katkaistu,
            "aikaraja_ylittyi": aikaraja_ylittyi,
        }


def tee_kasittelija(valittaja):
    class Kasittelija(BaseHTTPRequestHandler):
        server_version = "komentovalittaja"
        sys_version = ""
        protocol_version = "HTTP/1.1"
        timeout = 10  # hidas lahettaja ei pida yhteytta auki

        def log_message(self, *args):  # ei oletuspaasylokia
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
            except OSError:  # asiakas katkaisi yhteyden: ei tracebackia
                pass

        def _ei_sallittu(self):
            self._laheta(405, {"virhe": "metodi_ei_sallittu"})

        do_GET = do_PUT = do_DELETE = do_PATCH = do_HEAD = _ei_sallittu

        def do_POST(self):
            alku = time.monotonic()
            toiminto = {"/aloita": "aloita", "/komento": "komento"}.get(self.path)
            tila, virhe, tavuja, paluukoodi = 200, None, 0, None
            try:
                if toiminto is None:
                    raise Virhe("tuntematon_polku", 404)
                if not valittaja.tunnistus_ok(self.headers.get("Authorization")):
                    raise Virhe("tunnistus", 401)
                pituus = self.headers.get("Content-Length", "")
                if not pituus.isdigit():
                    raise Virhe("pituus_puuttuu", 411)
                if int(pituus) > PYYNTO_MAX_TAVUA:
                    raise Virhe("pyynto_liian_suuri", 413)
                if (self.headers.get_content_type() or "") != "application/json":
                    raise Virhe("vain_json", 415)
                try:
                    pyynto = json.loads(self.rfile.read(int(pituus)).decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    raise Virhe("json_ei_kelpaa", 400)
                if not isinstance(pyynto, dict):
                    raise Virhe("json_ei_kelpaa", 400)
                if not valittaja.vapaat.acquire(blocking=False):
                    raise Virhe("kiireinen", 503)
                try:
                    if toiminto == "aloita":
                        runko = valittaja.aloita(pyynto)
                    else:
                        runko = valittaja.komento(pyynto)
                        tavuja, paluukoodi = runko["tavuja"], runko["paluukoodi"]
                finally:
                    valittaja.vapaat.release()
            except Virhe as v:
                tila, virhe = v.http_tila, v.koodi
                runko = {"virhe": v.koodi}
                runko.update(v.lisa)
            except Exception as e:  # odottamaton: vain tyypin nimi
                tila, virhe = 500, "sisainen:" + type(e).__name__
                runko = {"virhe": "sisainen"}
            valittaja.kirjaa(toiminto=toiminto or "tuntematon", tila=tila, virhe=virhe, paluukoodi=paluukoodi,
                             kesto_ms=int((time.monotonic() - alku) * 1000), tavuja=tavuja)
            self._laheta(tila, runko)

    return Kasittelija


# --- Osoitteet ja palvelin (hakuvalittajan mallilla) ---

def _ip(teksti):
    """IP-literaali ilman jokerimerkkia ja monilahetysta. Nimia ei hyvaksyta (ei nimipalvelua)."""
    ip = ipaddress.ip_address(teksti)
    if ip.is_unspecified or ip.is_multicast:
        raise ValueError("osoite ei kelpaa")
    return ip


def kuunteluosoite(teksti):
    """--kuuntele IP:PORTTI -> (ip, portti). 0.0.0.0, :: ja nimet hylataan."""
    if not isinstance(teksti, str) or not teksti:
        raise ValueError("kuunteluosoite puuttuu")
    isanta, _, portti = teksti.rpartition(":")
    portti = int(portti)
    if not 0 < portti < 65536:
        raise ValueError("portti ei kelpaa")
    return _ip(isanta.strip("[]")).compressed, portti


def sallitut_osoitteet(teksti):
    """--salli A[,B...] -> frozenset normalisoituja IP-osoitteita. Tyhja lista, verkot ja nimet hylataan."""
    if not isinstance(teksti, str):
        raise ValueError("sallitut puuttuvat")
    osat = [o.strip() for o in teksti.split(",") if o.strip()]
    if not osat:
        raise ValueError("sallitut puuttuvat")
    return frozenset(_ip(o).compressed for o in osat)


def asiakkaan_osoite(osoite):
    try:
        ip = ipaddress.ip_address(str(osoite).split("%", 1)[0])
    except ValueError:
        return None
    mapattu = getattr(ip, "ipv4_mapped", None)
    return (mapattu or ip).compressed


class Palvelin(ThreadingHTTPServer):
    """HTTP-palvelin, joka kuuntelee vain yhdessa osoitteessa ja palvelee vain sallittuja asiakasosoitteita."""
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, osoite, kasittelija, sallitut, kirjaa=None):
        isanta, portti = osoite
        ip = _ip(isanta)
        if not sallitut:
            raise ValueError("sallitut puuttuvat")
        self.sallitut = frozenset(_ip(o).compressed for o in sallitut)
        self._kirjaa = kirjaa
        if ip.version == 6:
            self.address_family = socket.AF_INET6
        super().__init__((ip.compressed, portti), kasittelija)

    def verify_request(self, request, client_address):
        if asiakkaan_osoite(client_address[0]) in self.sallitut:
            return True
        rivi = dict(toiminto="hylatty_osoite", tila=0, virhe="osoite_ei_sallittu", paluukoodi=None, kesto_ms=0, tavuja=0)
        if self._kirjaa is not None:
            self._kirjaa(**rivi)  # ei asiakkaan osoitetta lokiin
        else:
            sys.stderr.write(json.dumps(rivi, sort_keys=True) + "\n")
        return False

    def handle_error(self, request, client_address):
        tyyppi = type(sys.exc_info()[1]).__name__
        sys.stderr.write(json.dumps({"toiminto": "kasittelyvirhe", "virhe": tyyppi}) + "\n")


def kaynnistystarkistus(args, tuloste=None):
    """Tarkistaa osoitteet, avaimen (0600), kayttajan, komennon kyvyt (ajamalla), ryhman lopetuksen ja tilahakemiston.

    Ei vaadi nollaustunnistetta. Ajetaan samana kayttajana ja samoin kyvyin kuin palvelu (ExecStartPre)."""
    tuloste = tuloste if tuloste is not None else sys.stdout
    vaihe = "osoitteet"
    try:
        kuunteluosoite(args.kuuntele)
        sallitut_osoitteet(args.salli)
        vaihe = "avain"
        lue_avain(args.avain)
        vaihe = "kayttaja"
        kaynnista = tee_kaynnistaja(args.kayttaja)
        vaihe = "kyvyt"
        proc = kaynnista(["/bin/cat", "/proc/self/status"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, close_fds=True)
        status, _ = proc.communicate(timeout=10)
        tarkista_kyvyt(status.decode("ascii", "replace"), kaynnista.uid, kaynnista.gid)
        vaihe = "ryhman_lopetus"
        # Odotetaan rivi kuorelta: silloin lapsi toimii jo harjoituskayttajana (ei enaa setpriv valittajan uid:lla),
        # joten koe todentaa oikeasti CAP_KILL-kyvyn.
        proc = kaynnista(list(KUORI) + ["echo valmis; exec sleep 60"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
        try:
            if proc.stdout.readline() != b"valmis\n":
                raise ValueError("koekomento ei kaynnistynyt")
            lopeta_ryhma(proc.pid, signal.SIGKILL)
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
            raise
        vaihe = "tila"
        if not os.path.isdir(args.tila) or not os.access(args.tila, os.W_OK):
            raise ValueError("tilahakemisto ei kirjoitettavissa")
    except Exception as e:
        tuloste.write("TARKISTUS: VIRHE %s %s\n" % (vaihe, type(e).__name__))
        return 1
    tuloste.write("TARKISTUS: OK\n")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Komentovalittaja (ajokontti)")
    ap.add_argument("--kuuntele", help="pakollinen: kontin oma sisaverkon osoite ja portti (IP:PORTTI), ei 0.0.0.0")
    ap.add_argument("--salli", help="pakollinen: sallitut asiakasosoitteet pilkuin eroteltuna (kontti 122)")
    ap.add_argument("--avain", default="/etc/aivo-komento/avain")
    ap.add_argument("--kayttaja", default="harjoitus", help="kayttaja, jona komennot ajetaan (ei root)")
    ap.add_argument("--nollaustunniste", default="/var/lib/aivo-komento/nollaustunniste")
    ap.add_argument("--tila", default="/var/lib/aivo-komento", help="hakemisto kaytetyn tunnisteen merkinnalle")
    ap.add_argument("--tarkista", action="store_true", help="kaynnistystarkistus")
    args = ap.parse_args(argv)
    if args.tarkista:
        return kaynnistystarkistus(args)
    try:
        avain = lue_avain(args.avain)
        osoite = kuunteluosoite(args.kuuntele)
        sallitut = sallitut_osoitteet(args.salli)
        valittaja = Valittaja(avain, tee_kaynnistaja(args.kayttaja), args.nollaustunniste, args.tila)
        palvelin = Palvelin(osoite, tee_kasittelija(valittaja), sallitut, kirjaa=valittaja.kirjaa)
    except Exception as e:
        sys.stderr.write("komentovalittaja: kaynnistys epaonnistui: %s\n" % type(e).__name__)
        return 1
    valittaja.kirjaa(toiminto="kaynnistys", tila=0, virhe=None, paluukoodi=None, kesto_ms=0, tavuja=0)
    try:
        palvelin.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        palvelin.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
