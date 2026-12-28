"""koesiivous.py: poistaa vanhat koe126-koeymparistot tyohakemistosta (Tonyn lupa 28.12.2026).

Syy: CT115:n levya siivottiin kasin 14.12., 22.12. ja 28.12.2026, koska rakenna.sh:n tekemia koeymparistoja
(noin 940 Mt kappale) ei poistanut mikaan.

Kaytto (EI rootina): python3 -m claudejono.koesiivous [--juuri HAKEMISTO] [--koti HAKEMISTO] [--lokirivi]
  Oletus on kuiva-ajo: listaa, mita poistettaisiin ja miksi muut ohitetaan. Mitaan ei muuteta.
  CLAUDEJONO_KOESIIVOUS=poista  poistaa oikeasti
  CLAUDEJONO_KOESIIVOUS=pois    ei tee mitaan
Ajuri (kaista 1) kutsuu tata enintaan kerran vuorokaudessa kayttajana CLAUDEJONO_KAYTTAJA.

Vain kansio, jossa on rakenna.sh:n merkkitiedosto koe126.tila, voi tulla poistetuksi. Muut ehdot: EHDOT-lista.
Ehdot tarkistetaan jarjestyksessa, ja ensimmainen tayttymaton ehto ohittaa kansion. Epaselva = ei poisteta.
Aika on max(mtime, ctime): cp -a tai touch -d ei saa tuoretta kansiota nayttamaan vanhalta.
Poisto: kansio siirretaan nimelle .koesiivous-<nimi>-<tunnus> samaan hakemistoon, prosessit ja sisalto tarkistetaan
uudelleen, ja vasta sitten poistetaan, merkkitiedosto viimeisena. Kesken jaanyt poisto loytyy siis seuraavalla ajolla.
Ei kata: symlinkkeja tyohakemiston ja kayttajan kodin ulkopuolella eika prosesseja, joita kayttaja ei nae.
Virheista tulostetaan vain tyypin nimi. Vain vakiokirjasto.
"""
import argparse
import os
import re
import shutil
import signal
import stat
import sys
import time
import uuid

from tools import poista_klooni as pk

MERKKI = "koe126.tila"          # sama kuin isanta/openclaw/koe126/rakenna.sh: MERKKI (testi vertaa)
SAILYTYS_S = 5 * 86400          # merkin luonnista
MUUTTUMATON_S = 24 * 3600       # yhtaan muutosta ei saa olla tana aikana
AIKARAJA_S = 300                # koko ajo; sen jalkeen uutta poistoa ei aloiteta
KOVA_RAJA_S = 540               # SIGALRM lopettaa prosessin myos kesken poiston; pienempi kuin ajurin KOESIIVOUS_AIKARAJA_S,
                                # koska ajurin aikakatkaisu lopettaa varmasti vain runuserin, ei sen lapsiprosessia
JUURI = pk.OLETUSJUURI
MOUNTINFO = "/proc/self/mountinfo"
KARANTEENI = ".koesiivous-"
_KAISTA = re.compile(r"^k[0-9]+$")
_POLKU = re.compile(r"^[A-Za-z0-9/._-]+$")   # sama merkisto kuin rakenna.sh:n --juuri
_TAUSTA = re.compile(r"^TAUSTA=([a-z]+)$", re.MULTILINE)


class Aikaraja(Exception):
    pass


def _aika(st):
    return max(st.st_mtime, st.st_ctime)


def _sisalla(polku, kansio):
    return polku == kansio or polku.startswith(kansio + os.sep)


class Tilanne:
    """Yhden ajon lahtotiedot: juuri, kello, symlinkit ja aikaraja."""

    def __init__(self, juuri, koti=None, nyt=None, aikaraja_s=AIKARAJA_S):
        self.juuri = os.path.abspath(juuri)
        self.koti = os.path.realpath(koti) if koti else None
        self.nyt = time.time() if nyt is None else nyt
        self.loppu = time.monotonic() + aikaraja_s
        self.kansiot = []       # kansiot, joissa on merkki
        self.linkit = []        # (symlinkin polku, kohteet)
        self.lukematta = []     # kansiot, joiden symlinkkeja ei voitu lukea

    def tarkista_aika(self):
        if time.monotonic() > self.loppu:
            raise Aikaraja()

    def skannaa(self):
        """Yksi lapikaynti: merkit juuren alta, symlinkit juuren ja kodin alta. Symlinkkeja ei seurata."""
        self._lapi(self.juuri, True)
        if self.koti and not _sisalla(self.koti, self.juuri):
            self._lapi(self.koti, False)
        self.kansiot.sort()

    def _lapi(self, alku, merkit):
        pino = [alku]
        while pino:
            self.tarkista_aika()
            hak = pino.pop()
            try:
                with os.scandir(hak) as it:
                    for e in it:
                        if merkit and e.name == MERKKI:
                            self.kansiot.append(hak)
                        if e.is_symlink():
                            self.linkit.append((e.path, _linkin_kohteet(e.path)))
                        elif e.is_dir(follow_symlinks=False):
                            pino.append(e.path)
            except FileNotFoundError:
                continue        # toinen kaista poisti kansion kesken lapikaynnin
            except OSError:
                if not _suljettu(hak):
                    self.lukematta.append(hak)


def _suljettu(hak):
    """Kansio, jonka oikeudet ovat 000 (systemd:n inaccessible/dir): kukaan tavallinen kayttaja ei kayta sen linkkeja."""
    try:
        return stat.S_IMODE(os.lstat(hak).st_mode) == 0
    except OSError:
        return False


def _linkin_kohteet(linkki):
    """Seka linkin oma kohde etta ketjun loppu: ketju voi kulkea koeympariston kautta ulos."""
    try:
        oma = os.path.normpath(os.path.join(os.path.realpath(os.path.dirname(linkki)), os.readlink(linkki)))
        return {oma, os.path.realpath(linkki)}
    except OSError:
        return set()            # linkki katosi lapikaynnin aikana


# --- Ehdot: funktio(polku, tilanne) -> syy ohittaa tai None ---

def ehto_polku(polku, t):
    if polku == t.juuri or not _sisalla(polku, t.juuri) or os.path.normpath(polku) != polku:
        return "polku ei ole tyohakemiston alla"
    if not _POLKU.match(polku):
        return "polussa on merkkeja, joita rakenna.sh ei hyvaksy"
    return None


def ehto_kaistan_juuri(polku, t):
    if os.path.dirname(polku) == t.juuri and _KAISTA.match(os.path.basename(polku)):
        return "kaistan juuri"
    return None


def ehto_symlinkki(polku, t):
    return "polussa on symlinkki" if os.path.realpath(polku) != polku else None


def ehto_merkki(polku, t):
    """rakenna.sh --pura vaatii tavallisen tiedoston; lisaksi sisallon pitaa olla rakenna.sh:n kirjoittama."""
    m = os.path.join(polku, MERKKI)
    try:
        if not stat.S_ISREG(os.lstat(m).st_mode):
            return "merkki ei ole tavallinen tiedosto"
        with open(m, encoding="ascii", errors="replace") as f:
            tausta = _TAUSTA.search(f.read(4096))
    except OSError:
        return "merkkia ei ole"
    if not tausta:
        return "merkin sisalto ei ole rakenna.sh:n"
    if tausta.group(1) != "jono":
        return "tausta on %s: pura kasin (rakenna.sh --pura)" % tausta.group(1)
    return None


def ehto_omistaja(polku, t):
    omat = {os.lstat(p).st_uid for p in (polku, os.path.join(polku, MERKKI)) if os.path.lexists(p)}
    return None if omat <= {os.geteuid()} else "kansion tai merkin omistaa toinen kayttaja"


def ehto_sailytys(polku, t):
    try:
        ika = t.nyt - _aika(os.lstat(os.path.join(polku, MERKKI)))
    except OSError:
        return "merkin aikaa ei saatu"
    return None if ika >= SAILYTYS_S else "sailytysaika kesken (%.1f / %d vrk)" % (ika / 86400, SAILYTYS_S // 86400)


def ehto_liitospiste(polku, t):
    try:
        with open(MOUNTINFO, encoding="utf-8", errors="surrogateescape") as f:
            rivit = f.read().splitlines()
    except OSError:
        return "liitospisteita ei voitu lukea"
    for r in rivit:
        osat = r.split(" ")
        kohta = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), osat[4]) if len(osat) > 4 else ""
        if _sisalla(kohta, polku):
            return "kansio on liitospiste tai sisaltaa sellaisen"
    return None


def ehto_muuttumaton(polku, t):
    def lukuvirhe(e):
        raise e
    try:
        uusin = _aika(os.lstat(polku))
        for hak, alit, tiedostot in os.walk(polku, followlinks=False, onerror=lukuvirhe):
            for n in alit + tiedostot:
                uusin = max(uusin, _aika(os.lstat(os.path.join(hak, n))))
    except OSError as e:
        return "sisaltoa ei voitu lukea (%s)" % type(e).__name__
    return None if t.nyt - uusin >= MUUTTUMATON_S else "muutoksia alle 24 tunnin sisalla"


def ehto_linkki_muualta(polku, t):
    if t.lukematta:
        return "symlinkkeja ei voitu lukea %d kansiosta" % len(t.lukematta)
    for linkki, kohteet in t.linkit:
        if not _sisalla(linkki, polku) and any(_sisalla(k, polku) for k in kohteet):
            return "symlinkki muualta osoittaa sisaan: %s" % linkki
    return None


def ehto_prosessi(polku, t):
    return prosessi_kayttaa([polku])


def ehto_git(polku, t):
    """Jokaisen git-kopion pitaa lapaista poista_klooni.tarkista. Paljas repo ja linkitetty tyopuu ovat epaselvia."""
    for hak, alit, tiedostot in os.walk(polku, followlinks=False):
        if ".git" in tiedostot or os.path.islink(os.path.join(hak, ".git")):
            return "git-tyopuu, jonka repo on muualla: %s" % os.path.relpath(hak, polku)
        if "HEAD" in tiedostot and "objects" in alit and "refs" in alit and os.path.basename(hak) != ".git":
            return "paljas git-repo: %s" % os.path.relpath(hak, polku)
        if ".git" in alit:
            t.tarkista_aika()
            syyt = pk.tarkista(hak, t.juuri)
            if syyt:
                return "git-kopio %s: %s" % (os.path.relpath(hak, polku), syyt[0])
            alit.remove(".git")
    return None


# Halvat ehdot ensin; git viimeisena, koska se kysyy etapaan tilan verkosta.
EHDOT = (ehto_polku, ehto_kaistan_juuri, ehto_symlinkki, ehto_merkki, ehto_omistaja, ehto_sailytys, ehto_liitospiste,
         ehto_muuttumaton, ehto_linkki_muualta, ehto_prosessi, ehto_git)


def prosessi_kayttaa(polut):
    """Syy, jos nakyva prosessi kayttaa jotakin polkua: tyohakemisto, ohjelma, avoin tiedosto, muistikartta,
    komentorivi tai ymparisto. Muiden kayttajien prosesseista nakyy vain komentorivi."""
    kaava = re.compile(b"(?:" + b"|".join(re.escape(os.fsencode(p)) for p in polut) + rb")(?![A-Za-z0-9._-])")
    try:
        pidit = [p for p in os.listdir("/proc") if p.isdigit() and int(p) != os.getpid()]
    except OSError:
        pidit = []
    if not pidit:
        return "prosesseja ei voitu lukea"
    for pid in pidit:
        base = "/proc/" + pid
        linkit = [base + "/cwd", base + "/root", base + "/exe"]
        try:
            linkit += [base + "/fd/" + f for f in os.listdir(base + "/fd")]
        except OSError:
            pass
        for l in linkit:
            try:
                kohde = os.readlink(l)
            except OSError:
                continue
            if any(_sisalla(kohde, p) for p in polut):
                return "prosessi %s kayttaa kansiota" % pid
        for nimi in ("cmdline", "environ", "maps"):
            try:
                with open(base + "/" + nimi, "rb") as f:
                    data = f.read()
            except OSError:
                continue
            if kaava.search(data):
                return "prosessi %s kayttaa kansiota" % pid
    return None


def tarkista(polku, t):
    """Syy ohittaa kansio, tai None = saa poistaa."""
    for ehto in EHDOT:
        syy = ehto(polku, t)
        if syy:
            return syy
    return None


def _koko(polku):
    """Vahintaan vapautuva tila tavuina (kovat linkit jatetaan pois, koska tila voi jaada kayttoon muualla)."""
    summa = 0
    for hak, alit, tiedostot in os.walk(polku, followlinks=False):
        for n in alit + tiedostot:
            st = os.lstat(os.path.join(hak, n))
            if stat.S_ISDIR(st.st_mode) or st.st_nlink == 1:
                summa += st.st_blocks * 512
    return summa


def poista(polku, ennen):
    """Siirto syrjaan, uusi tarkistus ja poisto. ennen = sormenjalki ennen ehtojen tarkistusta.
    Palauttaa None = poistettu, muuten syy."""
    ylla, nimi = os.path.split(polku)
    kar = polku
    if not nimi.startswith(KARANTEENI):
        kar = os.path.join(ylla, "%s%s-%s" % (KARANTEENI, nimi, uuid.uuid4().hex[:8]))
        try:
            os.rename(polku, kar)
        except OSError as e:
            return "siirto epaonnistui (%s)" % type(e).__name__
    try:
        syy = prosessi_kayttaa([polku, kar])
        if not syy and pk._sormenjalki(kar) != ennen:
            syy = "sisalto muuttui tarkistuksen aikana"
    except Exception as e:      # vain tyypin nimi
        syy = "uusi tarkistus epaonnistui (%s)" % type(e).__name__
    if syy:
        if kar != polku:
            try:
                if os.path.lexists(polku):
                    raise FileExistsError
                os.rename(kar, polku)
            except OSError:
                return "%s; palautus epaonnistui, kansio on nimella %s" % (syy, os.path.basename(kar))
        return syy
    try:
        with os.scandir(kar) as it:
            sisalto = [e for e in it if e.name != MERKKI]
        for e in sisalto:
            if e.is_dir(follow_symlinks=False):
                shutil.rmtree(e.path)
            else:
                os.unlink(e.path)
        os.unlink(os.path.join(kar, MERKKI))    # viimeisena: kesken jaanyt poisto loytyy seuraavalla ajolla
        os.rmdir(kar)
    except OSError as e:
        return "poisto jai kesken (%s), jaannos on nimella %s" % (type(e).__name__, os.path.basename(kar))
    return None


def siivoa(t, poistetaan=False, kerro=lambda rivi: None):
    """Palauttaa (poistettu, ohitettu, tavut). Kuiva-ajossa poistettu = poistettaisiin."""
    poistettu = ohitettu = tavut = 0
    t.skannaa()
    for polku in t.kansiot:
        koko = 0
        try:
            t.tarkista_aika()
            ennen = pk._sormenjalki(polku) if poistetaan else None
            syy = tarkista(polku, t)
            if not syy:
                koko = _koko(polku)
                syy = poista(polku, ennen) if poistetaan else None
        except Aikaraja:
            syy = "aikaraja"
        except Exception as e:  # yksi kansio ei keskeyta muita; vain tyypin nimi
            syy = "tarkistus epaonnistui (%s)" % type(e).__name__
        if syy:
            ohitettu += 1
            kerro("OHITETTU %s: %s" % (polku, syy))
        else:
            poistettu += 1
            tavut += koko
            kerro("%s %s (%d Mt)" % ("POISTETTU" if poistetaan else "POISTETTAISIIN", polku, koko // 2**20))
    return poistettu, ohitettu, tavut


def lokirivi(poistettu, ohitettu, tavut, poistetaan):
    if poistetaan:
        return "koesiivous: poistettu %d, ohitettu %d, vapautettu %d Mt" % (poistettu, ohitettu, tavut // 2**20)
    return "koesiivous (kuiva-ajo): poistettaisiin %d, ohitettu %d, vapautuisi %d Mt" % (poistettu, ohitettu, tavut // 2**20)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="claudejono.koesiivous", description="Vanhojen koeymparistojen siivous (oletus: kuiva-ajo)")
    ap.add_argument("--juuri", default=JUURI)
    ap.add_argument("--koti", default=os.path.expanduser("~"), help="myos taman hakemiston symlinkit luetaan")
    ap.add_argument("--lokirivi", action="store_true", help="tulosta vain yhteenvetorivi")
    a = ap.parse_args(argv)
    tila = os.environ.get("CLAUDEJONO_KOESIIVOUS", "")
    if tila == "pois":
        print("koesiivous: pois paalta")
        return 0
    if os.geteuid() == 0:
        print("koesiivous: ei ajeta rootina")
        return 2
    poistetaan = tila == "poista"
    signal.alarm(KOVA_RAJA_S)
    try:
        luvut = siivoa(Tilanne(a.juuri, a.koti), poistetaan, (lambda r: None) if a.lokirivi else print)
    except Exception as e:      # vain tyypin nimi
        print("koesiivous: keskeytyi (%s)" % type(e).__name__)
        return 1
    finally:
        signal.alarm(0)
    print(lokirivi(*luvut, poistetaan))
    return 0


if __name__ == "__main__":
    sys.exit(main())
