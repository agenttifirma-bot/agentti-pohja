"""Suoritusrivi: yksi koneellinen mittaririvi jokaisesta harjoitusajosta (aivo-rakennus-3-kehitys.md 2, R2).

Rivi kirjoitetaan JSON-rivina tiedostoon (oletus OLETUSPOLKU, kansio 0700, tiedosto 0600). Kentat:
  skeema      rivin muodon versio (SKEEMA)
  aika        UTC-aikaleima sekunnin tarkkuudella
  versio      {"commit", "profiili", "mallit": {rooli: malli}, "sarja": tunnus|None}
  kohde       "oma-kohdekontti" tai "sarja:<tunnus>", ei koskaan osoitetta
  lopputulos  LOPPUTULOKSET tai "raja:<syy>"
  maarat      MAARAT-avaimet, ei-negatiiviset kokonaisluvut (puuttuva = 0)
  jumikohta   jumikohta()-funktion tulos: {"pituus", "alku", "kuvio"}
  kulu_eur    euroina, kesto_s sekunteina

Riviin ei koskaan tule komentoja, tulosteita, lippuja eika raporttia: jokainen arvo tarkistetaan tiukkaa
muotoa vasten (tunnukset, luvut, kiinteat arvot), joten vapaata tekstia ei mahdu mukaan. Virheilmoitukset
nimeavat kentan mutta eivat toista arvoa.

Moduuli ei ole viela kytketty ajuriin (oma myohempi tehtava). Vain stdlib.

Kytkentaehto: kirjoita() torjuu symbolisen linkin vain polun viimeisessa osassa (O_NOFOLLOW). Jos ajuri ajaa
moduulia rootina, asennuksen pitaa varmistaa, etta ylemmat kansiot (esim. /var/lib/aivo-agentit) omistaa root
eika niihin voi kirjoittaa ryhma tai muut; muuten muu kayttaja voisi vaihtaa kansion linkiksi.
"""
import hashlib
import json
import math
import os
import re
import stat
from datetime import datetime, timezone

SKEEMA = 1
OLETUSPOLKU = "/var/lib/aivo-agentit/suoritus/rivit.jsonl"

VALMIS_VAITE = "valmis-v\u00e4ite"
LOPPUTULOKSET = ("ratkaistu", VALMIS_VAITE, "umpikuja", "virhe")
MAARAT = ("askeleet", "mallikutsut", "komennot", "epaonnistuneet_komennot", "aikakatkaisut",
          "virheelliset_lohkot", "toistosuoja", "haut", "tiivistykset", "jatkokerrat")
VERSIO_AVAIMET = ("commit", "profiili", "mallit", "sarja")
JUMI_AVAIMET = ("pituus", "alku", "kuvio")
RIVI_AVAIMET = ("skeema", "aika", "versio", "kohde", "lopputulos", "maarat", "jumikohta", "kulu_eur", "kesto_s")

RAJA_MAARA = 10 ** 6            # yksittainen laskuri
RAJA_KULU_EUR = 1000.0
RAJA_KESTO_S = 7 * 24 * 3600.0
RAJA_MALLIT = 16                # roolia enintaan
RAJA_TULOSTEET = 10000          # jumikohta(): komentoja enintaan
RAJA_TULOSTE = 256 * 1024       # jumikohta(): merkkia komentoa kohden (loppu jatetaan pois)
RAJA_RIVI = 8192                # tavua kirjoitettua rivia kohden

TUNNUS_RE = re.compile(r"[a-z][a-z0-9_-]{0,39}")
SYY_RE = re.compile(r"[a-z][a-z_-]{0,23}")        # raja:<syy>, ei numeroita (ei heksamuotoista tekstia)
COMMIT_RE = re.compile(r"[0-9a-f]{7,40}")
ROOLI_RE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
# Mallinimi: pienaakkoset, enintaan kaksi /-erotinta (openrouter/tekija/malli). Ei isoja kirjaimia eika vapaata tekstia.
MALLI_RE = re.compile(r"[a-z0-9][a-z0-9._:-]{0,47}(?:/[a-z0-9][a-z0-9._:-]{0,47}){0,2}")
AIKA_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00")
KUVIO_RE = re.compile(r"ei|vaihteleva|toisto:[1-9][0-9]{0,4}")
# Osoitteen nakoiset arvot: IPv4 (pisteilla tai viivoilla, esim. ip-10-0-0-5), IPv6, URL tai verkkotunnus.
IPV4_RE = re.compile(r".*\d{1,3}([.-])\d{1,3}\1\d{1,3}\1\d{1,3}.*", re.S)
IPV6_RE = re.compile(r".*[0-9A-Fa-f]*::[0-9A-Fa-f]*.*|(.*[0-9A-Fa-f]{1,4}:){3,}.*", re.S)
# Verkkotunnus: kirjain, piste ja kirjain (esim. kohde.internal). Mallien versiot (qwen2.5, gpt-4.1) eivat osu.
URL_RE = re.compile(r".*(?:://|[A-Za-z]\.[A-Za-z]).*", re.S)


class SuoritusriviVirhe(ValueError):
    """Kelvoton kentta tai kirjoitusvirhe. Viesti nimeaa kentan, ei arvoa."""


def _osoitteen_nakoinen(arvo):
    return bool(IPV4_RE.fullmatch(arvo) or IPV6_RE.fullmatch(arvo) or URL_RE.fullmatch(arvo))


def _tunnus(arvo, kentta, malli=TUNNUS_RE):
    if not isinstance(arvo, str) or not malli.fullmatch(arvo):
        raise SuoritusriviVirhe("kelvoton %s" % kentta)
    if _osoitteen_nakoinen(arvo):
        raise SuoritusriviVirhe("%s nayttaa osoitteelta" % kentta)
    return arvo


def _kokonaisluku(arvo, kentta, raja=RAJA_MAARA):
    if isinstance(arvo, bool) or not isinstance(arvo, int) or not 0 <= arvo <= raja:
        raise SuoritusriviVirhe("kelvoton %s" % kentta)
    return arvo


def _luku(arvo, kentta, raja, desimaalit):
    if isinstance(arvo, bool) or not isinstance(arvo, (int, float)):
        raise SuoritusriviVirhe("kelvoton %s" % kentta)
    arvo = float(arvo)
    if not math.isfinite(arvo) or not 0.0 <= arvo <= raja:
        raise SuoritusriviVirhe("kelvoton %s" % kentta)
    return round(arvo, desimaalit)


def _kohde(arvo):
    if not isinstance(arvo, str):
        raise SuoritusriviVirhe("kelvoton kohde")
    if _osoitteen_nakoinen(arvo):
        raise SuoritusriviVirhe("kohde nayttaa osoitteelta")
    if arvo == "oma-kohdekontti":
        return arvo
    if arvo.startswith("sarja:"):
        _tunnus(arvo[len("sarja:"):], "kohde")
        return arvo
    raise SuoritusriviVirhe("kelvoton kohde")


def _lopputulos(arvo):
    if not isinstance(arvo, str):
        raise SuoritusriviVirhe("kelvoton lopputulos")
    if arvo in LOPPUTULOKSET:
        return arvo
    if arvo.startswith("raja:"):
        _tunnus(arvo[len("raja:"):], "lopputulos", SYY_RE)
        return arvo
    raise SuoritusriviVirhe("kelvoton lopputulos")


def _versio(arvo):
    if not isinstance(arvo, dict) or set(arvo) - set(VERSIO_AVAIMET):
        raise SuoritusriviVirhe("kelvoton versio")
    mallit = arvo.get("mallit")
    mallit = {} if mallit is None else mallit
    if not isinstance(mallit, dict) or len(mallit) > RAJA_MALLIT:
        raise SuoritusriviVirhe("kelvoton versio.mallit")
    sarja = arvo.get("sarja")
    return {"commit": _tunnus(arvo.get("commit"), "versio.commit", COMMIT_RE),
            "profiili": _tunnus(arvo.get("profiili"), "versio.profiili"),
            "mallit": {_tunnus(r, "versio.mallit.rooli", ROOLI_RE): _tunnus(m, "versio.mallit.malli", MALLI_RE)
                       for r, m in sorted(mallit.items(), key=lambda x: str(x[0]))},
            "sarja": None if sarja is None else _tunnus(sarja, "versio.sarja")}


def _maarat(arvo):
    if arvo is None:
        arvo = {}
    if not isinstance(arvo, dict) or set(arvo) - set(MAARAT):
        raise SuoritusriviVirhe("kelvoton maarat")
    return {k: _kokonaisluku(arvo.get(k, 0), "maarat." + k) for k in MAARAT}


def _jumi(arvo):
    if arvo is None:
        return {"pituus": 0, "alku": 0, "kuvio": "ei"}
    if not isinstance(arvo, dict) or set(arvo) != set(JUMI_AVAIMET):
        raise SuoritusriviVirhe("kelvoton jumikohta")
    kuvio = arvo["kuvio"]
    if not isinstance(kuvio, str) or not KUVIO_RE.fullmatch(kuvio):
        raise SuoritusriviVirhe("kelvoton jumikohta.kuvio")
    return {"pituus": _kokonaisluku(arvo["pituus"], "jumikohta.pituus", RAJA_TULOSTEET),
            "alku": _kokonaisluku(arvo["alku"], "jumikohta.alku", RAJA_TULOSTEET),
            "kuvio": kuvio}


def _aika(arvo):
    if arvo is None:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")
    if not isinstance(arvo, str) or not AIKA_RE.fullmatch(arvo):
        raise SuoritusriviVirhe("kelvoton aika")
    return arvo


def rakenna(versio, kohde, lopputulos, maarat=None, jumikohta=None, kulu_eur=0.0, kesto_s=0.0, aika=None):
    """Tekee suoritusrivin sanakirjaksi ja tarkistaa jokaisen kentan. Nostaa SuoritusriviVirheen."""
    return {"skeema": SKEEMA,
            "aika": _aika(aika),
            "versio": _versio(versio),
            "kohde": _kohde(kohde),
            "lopputulos": _lopputulos(lopputulos),
            "maarat": _maarat(maarat),
            "jumikohta": _jumi(jumikohta),
            "kulu_eur": _luku(kulu_eur, "kulu_eur", RAJA_KULU_EUR, 4),
            "kesto_s": _luku(kesto_s, "kesto_s", RAJA_KESTO_S, 1)}


def tarkista(rivi):
    """Tarkistaa valmiin rivin uudelleen (esim. ennen kirjoitusta). Palauttaa normalisoidun kopion."""
    if not isinstance(rivi, dict) or set(rivi) != set(RIVI_AVAIMET) or type(rivi["skeema"]) is not int or rivi["skeema"] != SKEEMA:
        raise SuoritusriviVirhe("kelvoton rivi")
    return rakenna(rivi["versio"], rivi["kohde"], rivi["lopputulos"], rivi["maarat"], rivi["jumikohta"],
                   rivi["kulu_eur"], rivi["kesto_s"], aika=rivi["aika"])


def _tiivisteet(tuloste):
    if not isinstance(tuloste, str):
        raise SuoritusriviVirhe("kelvoton tuloste")
    rivit = (r.rstrip() for r in tuloste[:RAJA_TULOSTE].splitlines())
    return {hashlib.sha256(r.encode("utf-8", "surrogatepass")).digest() for r in rivit if r}


def _jakso(allekirjoitukset):
    """Lyhin jakso k < n, jolla jono toistaa k:n mittaista kuviota (loppu saa jaada vajaaksi); None jos ei ole.

    Lasketaan KMP-etuliitefunktiolla ajassa O(n): lyhin jakso on n - pisin aito reuna (alku, joka on myos loppu)."""
    n = len(allekirjoitukset)
    reuna = [0] * n
    for i in range(1, n):
        j = reuna[i - 1]
        while j and allekirjoitukset[i] != allekirjoitukset[j]:
            j = reuna[j - 1]
        if allekirjoitukset[i] == allekirjoitukset[j]:
            j += 1
        reuna[i] = j
    k = n - reuna[-1] if n else 0
    return k if 0 < k < n else None


def jumikohta(tulosteet):
    """Pisin yhtenainen jakso komentoja, joiden tulosteessa ei ollut yhtaan uutta rivia.

    tulosteet: lista merkkijonoja, yksi komentoa kohden ajojarjestyksessa. Rivi on uusi, jos sen sha256-tiiviste
    (rivin loppuvalit pois, tyhjat rivit ohitetaan) ei esiintynyt ajon aiemmissa tulosteissa. Tyhja tuloste ei
    tuo uutta rivia. Tasapelissa valitaan myohaisin jakso.

    Palauttaa {"pituus", "alku", "kuvio"}: alku on jakson ensimmaisen komennon indeksi (0, jos jaksoa ei ole);
    kuvio on "ei" (ei jaksoa), "toisto:k" (jakson tulosteet toistavat k komennon kuviota, esim. toisto:1 = sama
    tuloste joka kerta) tai "vaihteleva" (ei toistuvaa kuviota, myos yhden komennon jakso). Kuvio kuvaa koko jaksoa:
    yksikin poikkeava tuloste jakson sisalla tekee siita vaihtelevan. Komennon allekirjoitus on sen rivien
    tiivistejoukko, joten rivien jarjestys ja toisto komennon sisalla eivat vaikuta. Kustannus on lineaarinen
    tulosteiden yhteispituuteen nahden (kuvion haku O(n)); suurin osa ajasta kuluu sha256-tiivisteisiin, joten
    ajurikytkennassa aikaraja mitataan oikeilla tulosteilla. Komentoja tai tulosteita ei palauteta.
    """
    if not isinstance(tulosteet, (list, tuple)) or len(tulosteet) > RAJA_TULOSTEET:
        raise SuoritusriviVirhe("kelvoton tulosteet")
    nahdyt = set()
    paras_alku, paras_pituus = 0, 0
    alku, pituus = 0, 0
    allekirjoitukset = []
    for i, tuloste in enumerate(tulosteet):
        tiivisteet = _tiivisteet(tuloste)
        allekirjoitukset.append(hashlib.sha256(b"".join(sorted(tiivisteet))).digest())
        if tiivisteet - nahdyt:
            pituus = 0
        else:
            if pituus == 0:
                alku = i
            pituus += 1
            if pituus >= paras_pituus:
                paras_alku, paras_pituus = alku, pituus
        nahdyt |= tiivisteet
    if paras_pituus == 0:
        return {"pituus": 0, "alku": 0, "kuvio": "ei"}
    k = _jakso(allekirjoitukset[paras_alku:paras_alku + paras_pituus])
    return {"pituus": paras_pituus, "alku": paras_alku, "kuvio": "vaihteleva" if k is None else "toisto:%d" % k}


def _avaa_kansio(kansio):
    """Luo kansion 0700 (vain viimeinen osa) ja avaa sen seuraamatta symbolista linkkia.

    O_NOFOLLOW koskee vain viimeista osaa: ylemmat kansiot (esim. /var/lib/aivo-agentit) ovat asennuksen vastuulla."""
    try:
        os.mkdir(kansio, 0o700)
    except FileExistsError:
        pass
    except OSError as e:
        raise SuoritusriviVirhe("kansiota ei voi luoda (%s)" % type(e).__name__)
    try:
        dfd = os.open(kansio, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as e:
        raise SuoritusriviVirhe("kansiota ei voi avata (%s)" % type(e).__name__)
    try:
        st = os.fstat(dfd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid():
            raise SuoritusriviVirhe("kansio ei ole prosessin oma hakemisto")
        if stat.S_IMODE(st.st_mode) != 0o700:
            os.fchmod(dfd, 0o700)
    except BaseException:
        os.close(dfd)
        raise
    return dfd


def kirjoita(polku, rivi):
    """Lisaa yhden JSON-rivin tiedostoon polku. Kansio 0700, tiedosto 0600, ei symbolisia linkkeja.

    Rivi tarkistetaan uudelleen ennen kirjoitusta. Palauttaa kirjoitettujen tavujen maaran."""
    rivi = tarkista(rivi)
    data = (json.dumps(rivi, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
            + "\n").encode("utf-8")
    if len(data) > RAJA_RIVI:
        raise SuoritusriviVirhe("rivi liian pitka")
    kansio, nimi = os.path.split(os.fspath(polku))
    if not kansio or not nimi or nimi in (".", ".."):
        raise SuoritusriviVirhe("kelvoton polku")
    dfd = _avaa_kansio(kansio)
    try:
        try:
            fd = os.open(nimi, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                         0o600, dir_fd=dfd)    # O_NONBLOCK: FIFO ei jumita ennen S_ISREG-tarkistusta
        except OSError as e:
            raise SuoritusriviVirhe("tiedostoa ei voi avata (%s)" % type(e).__name__)
    finally:
        os.close(dfd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_nlink != 1:
            raise SuoritusriviVirhe("tiedosto ei ole prosessin oma tavallinen tiedosto")
        if stat.S_IMODE(st.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        if os.write(fd, data) != len(data):
            raise SuoritusriviVirhe("rivi kirjoittui vajaana")
    finally:
        os.close(fd)
    return len(data)
