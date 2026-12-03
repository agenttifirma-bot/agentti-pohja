"""Tyokalutilaus: kiintea lomake, kylla-kuittaus ja Gitea-issue (suunnitelma tyokalutilaus.md, osa 1).

Turvarajat (koodi on laki):
  * Lomakkeessa on tasmalleen kentat KENTAT, muoto "## <kentta>" omalla rivillaan ja arvo seuraavilla riveilla.
    Puuttuva, tyhja, toistuva tai ylimaarainen kentta hylataan; vapaata tekstia ei sallita kenttien ulkopuolella.
  * Tarkistin hylkaa URLit, IP-osoitteet, tailnet-nimet, sahkopostit, puhelinnumerot, henkilotunnukset, IBANit,
    avaimet (vartijan mekaaninen tarkistus) seka numerosarjat: vahintaan SARJA_MIN perakkaista numeroa ilman
    erotinta. Paivamaarat ja desimaaliluvut (2026-01-15, 12.50) menevat lapi. Lisaksi hylataan maininnat
    KIELLETYT_SANAT_RE (issue ei kerro, mista tilaus tuli).
  * Kuittaus kulkee luovutus.hyvaksy-polun kautta (sama "kylla <sha8>" -vahvistus, vartija ja loki). Issuen avaus on
    sen julkaisufunktio, joten ilman kuittausta mitaan ei lahde. Sha lasketaan koko lahetettavasta tekstista
    (otsikko + runko), ja issuen runkoon lisataan rivi "tilaus-sha: <sha>".
  * Issue avataan vain repoon KOHDE_REPO. Gitean osoite luetaan tiedostosta (ei koodissa), eika uudelleenohjausta
    seurata. Tunnus luetaan vain palvelussa (palvele), joka ajetaan omana unix-kayttajanaan socketin takana;
    chat-palvelu ei nae tunnusta. Tunnustiedosto hylataan, jos se ei ole palvelun kayttajan oma tai jos muilla on
    siihen oikeuksia. Tunnusta eika vastauksen sisaltoa tulosteta; virheista vain tyyppi ja HTTP-tila.
  * Palvelu tarkistaa issuen (sha ja lomake) uudelleen ennen lahetysta. Jono voi tehda saman (tarkista_issue)."""
import argparse
import json
import os
import re
import socket
import stat
import sys
import urllib.error
import urllib.request

from aivo import luovutus, vartija, yksityinen
from aivo.yksityinen import YksityinenVirhe

KENTAT = ("nimi", "tarkoitus", "syote", "tuloste", "esimerkit", "rajat")
RAJAT = {"tarkoitus": 300, "syote": 300, "tuloste": 300, "esimerkit": 1000}
NIMI_RE = re.compile(r"[a-z0-9_]{1,40}")
AIKARAJAT_S = (10, 30, 60, 120)
KOKORAJAT_KT = (64, 256, 1024)
RAJAT_RE = re.compile(r"verkoton; aikaraja (\d{1,3}) s; kokoraja (\d{1,4}) kt")
ESIMERKIT_MAX = 3
SARJA_MIN = 6
SARJA_RE = re.compile(r"\d{%d,}" % SARJA_MIN)
URL_RE = re.compile(r"(?i)(?<![a-z0-9])[a-z][a-z0-9+.-]{0,20}://|(?<![\w.-])www\.")
KIELLETYT_SANAT_RE = re.compile(r"(?i)aivo|tony|keskustel")
OHJAUSMERKKI_RE = re.compile(r"[\x00-\x09\x0b-\x1f\x7f\u2028\u2029]")
OTSIKKO_ALKU = "Tilaus: "
SHA_RIVI_RE = re.compile(r"(?s)(.*\n)\ntilaus-sha: ([0-9a-f]{64})\n?")
LOMAKE_YLARAJA = 4_000            # merkkia; kenttien rajat ovat tiukemmat, tama estaa vain jattisyotteen

KOHDE_REPO = "tony/tyokalukirjasto"
OLETUS_TUNNUS = "/etc/aivo-tilaaja/gitea-tunnus"       # vain aivo-tilaaja lukee (0600)
OLETUS_OSOITE = "/etc/aivo-tilaaja/gitea-osoite"       # https://<nimi>.<tailnet>.ts.net
OLETUS_SOCKET = "/run/aivo-tilaaja.sock"
OLETUS_TILAUKSET = "/var/lib/aivo-yksityinen/tilaukset"
TUNNUS_RE = re.compile(r"[A-Za-z0-9_]{20,128}")
PYYNTO_YLARAJA = 16_000           # tavua socketin yli
VASTAUS_YLARAJA = 4_000
AIKARAJA_S = 30


class GiteaVirhe(YksityinenVirhe):
    """Gitea vastasi muulla kuin 201:lla. tila: HTTP-tila (int) tai None."""
    def __init__(self, tila):
        self.tila = tila if isinstance(tila, int) else None
        super().__init__("Gitea vastasi HTTP %s" % (self.tila if self.tila is not None else "?"))


class TilausVirhe(YksityinenVirhe):
    """Lomake tai issue ei kelpaa. syyt: lyhyet kuvaukset ilman lomakkeen sisaltoa."""
    def __init__(self, syyt):
        self.syyt = list(syyt)
        super().__init__("tilaus ei kelpaa: " + "; ".join(self.syyt))


# --- Lomake -----------------------------------------------------------------------------------------

def jasenna_lomake(teksti):
    """"## kentta" -otsikoilla jaettu teksti -> {kentta: arvo}. Hylkaa tekstin ennen ensimmaista otsikkoa,
    tuntemattomat ja toistuvat kentat. Ei tarkista arvoja (tarkista_lomake)."""
    if not isinstance(teksti, str) or not teksti.strip():
        raise TilausVirhe(["lomake puuttuu"])
    if len(teksti) > LOMAKE_YLARAJA:
        raise TilausVirhe(["lomake on liian pitk\u00e4 (%d merkki\u00e4, raja %d)" % (len(teksti), LOMAKE_YLARAJA)])
    teksti = teksti.replace("\r\n", "\n")
    lomake, nykyinen, syyt = {}, None, []
    for rivi in teksti.split("\n"):
        if rivi.startswith("##"):
            nimi = rivi[2:].strip()
            if nimi not in KENTAT:
                syyt.append("ylim\u00e4\u00e4r\u00e4inen kentt\u00e4")
                nykyinen = None
                continue
            if nimi in lomake:
                syyt.append("kentt\u00e4 %s toistuu" % nimi)
            nykyinen = nimi
            lomake[nimi] = []
        elif nykyinen is not None:
            lomake[nykyinen].append(rivi)
        elif rivi.strip():
            syyt.append("teksti\u00e4 kenttien ulkopuolella")
    if syyt:
        raise TilausVirhe(sorted(set(syyt)))
    return {k: "\n".join(v).strip() for k, v in lomake.items()}


def _esimerkit_kelpaavat(arvo):
    tunnisteet = []
    for rivi in arvo.split("\n"):
        r = rivi.strip().lower()
        if r.startswith(("syote:", "sy\u00f6te:")):
            tunnisteet.append("s")
        elif r.startswith("tuloste:"):
            tunnisteet.append("t")
        elif not tunnisteet:
            return False                     # ensimmainen rivi ei ala syotteella
    parit = len(tunnisteet) // 2
    return 1 <= parit <= ESIMERKIT_MAX and tunnisteet == ["s", "t"] * parit


def tarkista_lomake(lomake):
    """Palauttaa listan syita (tyhja = kelpaa). Syyt eivat lainaa lomakkeen sisaltoa."""
    if not isinstance(lomake, dict):
        return ["lomake puuttuu"]
    syyt = []
    for k in lomake:
        if k not in KENTAT:
            syyt.append("ylim\u00e4\u00e4r\u00e4inen kentt\u00e4")
    for k in KENTAT:
        v = lomake.get(k)
        if not isinstance(v, str) or not v.strip():
            syyt.append("kentt\u00e4 %s puuttuu" % k)
            continue
        if OHJAUSMERKKI_RE.search(v):
            syyt.append("kent\u00e4ss\u00e4 %s on ohjausmerkki" % k)
        if k in RAJAT and len(v) > RAJAT[k]:
            syyt.append("kentt\u00e4 %s on liian pitk\u00e4 (%d merkki\u00e4, raja %d)" % (k, len(v), RAJAT[k]))
    if syyt:
        return sorted(set(syyt))
    if not NIMI_RE.fullmatch(lomake["nimi"]):
        syyt.append("nimi: vain a-z, 0-9 ja _, enint\u00e4\u00e4n 40 merkki\u00e4")
    m = RAJAT_RE.fullmatch(lomake["rajat"])
    if not m or int(m.group(1)) not in AIKARAJAT_S or int(m.group(2)) not in KOKORAJAT_KT:
        syyt.append("rajat: muoto 'verkoton; aikaraja N s; kokoraja N kt' (aikaraja %s, kokoraja %s)" % (
            "/".join(map(str, AIKARAJAT_S)), "/".join(map(str, KOKORAJAT_KT))))
    if not _esimerkit_kelpaavat(lomake["esimerkit"]):
        syyt.append("esimerkit: 1\u2013%d paria, kukin rivit 'syote:' ja 'tuloste:'" % ESIMERKIT_MAX)
    kaikki = "\n".join(lomake[k] for k in KENTAT)
    if URL_RE.search(kaikki):
        syyt.append("URL")
    for t in vartija.mekaaniset_tyypit(kaikki):
        syyt.append(t)
    if SARJA_RE.search(kaikki):
        syyt.append("numerosarja (v\u00e4hint\u00e4\u00e4n %d per\u00e4kk\u00e4ist\u00e4 numeroa)" % SARJA_MIN)
    if KIELLETYT_SANAT_RE.search(kaikki):
        syyt.append("viittaus tilauksen alkuper\u00e4\u00e4n")
    return syyt


def runko(lomake):
    """Kanoninen lomaketeksti (issuen runko ilman sha-rivia)."""
    return "\n".join("## %s\n%s\n" % (k, lomake[k]) for k in KENTAT)


def otsikko(lomake):
    return OTSIKKO_ALKU + lomake["nimi"]


def lahetettava_teksti(lomake):
    """Teksti, jonka sha kuitataan: otsikko, tyhja rivi ja runko."""
    return otsikko(lomake) + "\n\n" + runko(lomake)


def tarkista_lahetettava(teksti):
    """Kuitattavan tekstin tarkistus: (otsikko, runko, lomake). Tekstin pitaa olla kanonisessa muodossa."""
    if not isinstance(teksti, str) or "\n\n" not in teksti:
        raise TilausVirhe(["tilauksen teksti ei ole lomakemuodossa"])
    ots, rk = teksti.split("\n\n", 1)
    lomake = jasenna_lomake(rk)
    syyt = tarkista_lomake(lomake)
    if syyt:
        raise TilausVirhe(syyt)
    if ots != otsikko(lomake) or rk != runko(lomake):
        raise TilausVirhe(["tilauksen teksti ei ole kanonisessa muodossa"])
    return ots, rk, lomake


def issuen_runko(teksti, sha):
    """Kuitatusta tekstista issuen otsikko ja runko (runko + rivi tilaus-sha)."""
    ots, rk, _ = tarkista_lahetettava(teksti)
    if yksityinen.sha(teksti) != sha:
        raise TilausVirhe(["sha ei t\u00e4sm\u00e4\u00e4"])
    return ots, rk + "\ntilaus-sha: " + sha + "\n"


def tarkista_issue(ots, issue_runko):
    """Issuen tarkistus vastaanottajalle (palvelu ja jono): sha-rivi, sha koko tekstista ja lomake uudelleen.
    Palauttaa lomakkeen. Gitean mahdollinen \\r\\n normalisoidaan."""
    if not isinstance(ots, str) or not isinstance(issue_runko, str):
        raise TilausVirhe(["issue puuttuu"])
    m = SHA_RIVI_RE.fullmatch(issue_runko.replace("\r\n", "\n"))
    if not m:
        raise TilausVirhe(["tilaus-sha-rivi puuttuu"])
    teksti = ots + "\n\n" + m.group(1)
    if yksityinen.sha(teksti) != m.group(2):
        raise TilausVirhe(["sha ei t\u00e4sm\u00e4\u00e4"])
    return tarkista_lahetettava(teksti)[2]


# --- Ehdotus ja kuittaus (luovutus.hyvaksy-polku) ----------------------------------------------------

def luo_tilaus(hakemisto, lomaketeksti):
    """Tarkistaa lomakkeen ja tallentaa kuitattavan tekstin ehdotukseksi (ei laheta mitaan).
    Palauttaa {tunnus, sha8, teksti}; Tony kuittaa: "kylla <sha8>"."""
    lomake = jasenna_lomake(lomaketeksti)
    syyt = tarkista_lomake(lomake)
    if syyt:
        raise TilausVirhe(syyt)
    teksti = lahetettava_teksti(lomake)
    tunnus = luovutus.tallenna_ehdotus(hakemisto, teksti, "tilaus")
    return {"tunnus": tunnus, "sha8": yksityinen.sha(teksti)[:8], "teksti": teksti}


def issue_julkaisu(tunnus, lahetys):
    """luovutus.hyvaksy:n julkaisufunktio: lukee tarkisteen kanssa kirjoitetun tekstin ja avaa issuen.
    lahetys(otsikko, runko) -> issuen numero."""
    def julkaise(kirjasto, _kohde, viesti=None):
        s = luovutus.lue_saapunut(kirjasto, tunnus)
        ots, rk = issuen_runko(s["teksti"], s["sha"])
        tarkista_issue(ots, rk)
        numero = lahetys(ots, rk)
        if not isinstance(numero, int) or isinstance(numero, bool) or numero < 1:
            raise YksityinenVirhe("issuen numero puuttuu vastauksesta")
        return "issue #%d" % numero
    return julkaise


def hyvaksy_tilaus(hakemisto, tunnus, vahvistus, lahtevat, lahetys, tarkistus=None, lisavahvistus=None,
                   nyt=luovutus._nyt):
    """Kuittaus: luovutus.hyvaksy (vahvistus "kylla <sha8>", vartija, loki) issuen avauksella julkaisuna.
    lahtevat: tilausten oma paikallinen kansio (ei kirjasto-repo); sinne jaa lahetetty teksti tarkisteineen.
    Teksti tarkistetaan lomakkeena ennen kuittausta, joten muokattu ehdotus ei lahde."""
    tarkista_lahetettava(luovutus.lue_ehdotus(hakemisto, tunnus)["teksti"])
    return luovutus.hyvaksy(hakemisto, tunnus, vahvistus, lahtevat, julkaise=issue_julkaisu(tunnus, lahetys),
                            nyt=nyt, tarkistus=tarkistus, lisavahvistus=lisavahvistus)


# --- Socket (chat-palvelu -> aivo-tilaaja) -----------------------------------------------------------

def socket_lahetys(polku=OLETUS_SOCKET, aikaraja=AIKARAJA_S):
    """lahetys-funktio, joka vie issuen tilauspalvelulle unix-socketin yli. Tunnus ei kulje tassa."""
    def laheta(ots, rk):
        pyynto = json.dumps({"otsikko": ots, "runko": rk}, ensure_ascii=False).encode("utf-8")
        if len(pyynto) > PYYNTO_YLARAJA:
            raise YksityinenVirhe("tilaus on liian suuri l\u00e4hetett\u00e4v\u00e4ksi")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(aikaraja)
                s.connect(polku)
                s.sendall(pyynto)
                s.shutdown(socket.SHUT_WR)
                osat, koko = [], 0
                while koko <= VASTAUS_YLARAJA:
                    b = s.recv(1024)
                    if not b:
                        break
                    osat.append(b)
                    koko += len(b)
            d = json.loads(b"".join(osat)[:VASTAUS_YLARAJA].decode("utf-8"))
        except (OSError, ValueError) as e:
            raise YksityinenVirhe("tilauspalvelu ei vastannut (%s)" % type(e).__name__)
        if not isinstance(d, dict) or "numero" not in d:
            virhe = d.get("virhe") if isinstance(d, dict) else None
            raise YksityinenVirhe("issuen avaus ep\u00e4onnistui (%s)" % (str(virhe)[:80] if virhe else "tuntematon"))
        return d["numero"]
    return laheta


# --- Tilauspalvelu (aivo-tilaaja): tunnus ja Gitea-kutsu ---------------------------------------------

def lue_tunnus(polku):
    """Lukee tunnuksen. Hylkaa linkin, toisen kayttajan tiedoston ja tiedoston, johon ryhmalla tai muilla on oikeuksia."""
    try:
        fd = os.open(polku, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as e:
        raise YksityinenVirhe("tunnustiedostoa ei voi avata (%s)" % type(e).__name__)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) & 0o077:
            raise YksityinenVirhe("tunnustiedoston omistaja tai oikeudet eiv\u00e4t kelpaa (vaaditaan oma, 0600)")
        raaka = os.read(fd, 512)
    finally:
        os.close(fd)
    try:
        tunnus = raaka.decode("ascii").strip()
    except UnicodeDecodeError:
        tunnus = ""
    if not TUNNUS_RE.fullmatch(tunnus):
        raise YksityinenVirhe("tunnustiedoston sis\u00e4lt\u00f6 ei kelpaa")
    return tunnus


def lue_osoite(polku):
    """Gitean osoite tiedostosta samalla saannolla kuin jonon PR-tyokalussa (vain https ja tailnet-nimi)."""
    from agentti import pr_kutsu
    try:
        return pr_kutsu.lue_gitea_osoite(polku)
    except pr_kutsu.PrVirhe:
        raise YksityinenVirhe("Gitean osoitetiedostoa ei voi lukea tai osoite ei kelpaa")


class _EiUudelleenohjausta(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _avaa_oletus(pyynto, timeout):
    return urllib.request.build_opener(_EiUudelleenohjausta).open(pyynto, timeout=timeout)


def issue_osoite(osoite):
    return "%s/api/v1/repos/%s/issues" % (osoite.rstrip("/"), KOHDE_REPO)


def avaa_issue(osoite, tunnus, ots, rk, avaa=_avaa_oletus):
    """POST /api/v1/repos/<KOHDE_REPO>/issues. Palauttaa issuen numeron. Virheessa vain tyyppi tai HTTP-tila."""
    tarkista_issue(ots, rk)
    data = json.dumps({"title": ots, "body": rk}, ensure_ascii=False).encode("utf-8")
    pyynto = urllib.request.Request(issue_osoite(osoite), data=data, method="POST", headers={
        "Accept": "application/json", "Content-Type": "application/json", "User-Agent": "aivo-tilaaja"})
    pyynto.add_unredirected_header("Authorization", "token " + tunnus)
    tila, d = None, None
    try:
        with avaa(pyynto, AIKARAJA_S) as v:
            tila = getattr(v, "status", None)
            if tila == 201:
                d = json.loads(v.read(VASTAUS_YLARAJA * 16).decode("utf-8"))
    except urllib.error.HTTPError as e:
        tila = e.code if isinstance(e.code, int) else None
    except (OSError, ValueError) as e:
        raise YksityinenVirhe("Gitea-kutsu ep\u00e4onnistui (%s)" % type(e).__name__)
    if tila != 201:
        raise GiteaVirhe(tila)
    numero = d.get("number") if isinstance(d, dict) else None
    if not isinstance(numero, int) or isinstance(numero, bool) or numero < 1:
        raise YksityinenVirhe("Gitean vastauksessa ei ole issuen numeroa")
    return numero


def palvele(sisaan, ulos, tunnus_polku=OLETUS_TUNNUS, osoite_polku=OLETUS_OSOITE, avaa=_avaa_oletus):
    """Yksi pyynto socketista (systemd Accept=yes): JSON {otsikko, runko} -> {numero} tai {virhe}. Paluukoodi.
    Virheesta kerrotaan vain vaihe, poikkeuksen tyyppi ja Gitean HTTP-tila (GiteaVirhe.tila), ei viestia."""
    vaihe = "pyynt\u00f6"
    try:
        raaka = sisaan.read(PYYNTO_YLARAJA + 1)
        if len(raaka) > PYYNTO_YLARAJA:
            raise YksityinenVirhe("pyynt\u00f6 on liian suuri")
        try:
            d = json.loads(raaka.decode("utf-8"))
        except ValueError:
            raise YksityinenVirhe("pyynt\u00f6 ei ole JSONia")
        if not isinstance(d, dict) or set(d) != {"otsikko", "runko"}:
            raise YksityinenVirhe("pyynn\u00f6n kent\u00e4t eiv\u00e4t kelpaa")
        vaihe = "tarkistus"
        tarkista_issue(d["otsikko"], d["runko"])
        vaihe = "osoite"
        osoite = lue_osoite(osoite_polku)
        vaihe = "tunnus"
        tunnus = lue_tunnus(tunnus_polku)
        vaihe = "gitea"
        numero = avaa_issue(osoite, tunnus, d["otsikko"], d["runko"], avaa=avaa)
        vastaus, koodi = {"numero": numero}, 0
    except TilausVirhe as e:
        vastaus, koodi = {"virhe": "tilaus ei kelpaa"}, 2
        print("tilaus hyl\u00e4tty: %d syyt\u00e4" % len(e.syyt), file=sys.stderr)
    except Exception as e:
        tila = getattr(e, "tila", None) if isinstance(e, GiteaVirhe) else None
        selite = type(e).__name__ + ("" if not isinstance(tila, int) else " HTTP " + str(int(tila)))
        vastaus, koodi = {"virhe": "%s (%s)" % (vaihe, selite)}, 1
        print("tilauspalvelu: vaihe %s, %s" % (vaihe, selite), file=sys.stderr)
    ulos.write(json.dumps(vastaus, ensure_ascii=False).encode("utf-8"))
    ulos.flush()
    return koodi


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m aivo.tyokalutilaus")
    ali = p.add_subparsers(dest="komento", required=True)
    t = ali.add_parser("tarkista", help="tarkista lomaketiedosto (ei l\u00e4het\u00e4 mit\u00e4\u00e4n)")
    t.add_argument("lomake")
    v = ali.add_parser("palvele", help="yksi pyynt\u00f6 stdinist\u00e4 (systemd-socket, k\u00e4ytt\u00e4j\u00e4 aivo-tilaaja)")
    v.add_argument("--tunnus", default=os.environ.get("AIVO_TILAAJA_TUNNUS", OLETUS_TUNNUS))
    v.add_argument("--osoite", default=os.environ.get("AIVO_TILAAJA_OSOITE", OLETUS_OSOITE))
    a = p.parse_args(argv)
    if a.komento == "tarkista":
        try:
            with open(a.lomake, encoding="utf-8") as f:
                lomake = jasenna_lomake(f.read())
        except OSError as e:
            print("lomaketta ei voi lukea (%s)" % type(e).__name__, file=sys.stderr)
            return 1
        except TilausVirhe as e:
            print("\n".join(e.syyt), file=sys.stderr)
            return 2
        syyt = tarkista_lomake(lomake)
        if syyt:
            print("\n".join(syyt), file=sys.stderr)
            return 2
        teksti = lahetettava_teksti(lomake)
        print("kelpaa; kuittaus: kyll\u00e4 %s" % yksityinen.sha(teksti)[:8])
        return 0
    return palvele(sys.stdin.buffer, sys.stdout.buffer, a.tunnus, a.osoite)


if __name__ == "__main__":
    sys.exit(main())
