"""Keskustelun poisto chat-sivun listasta (A1154): keskustelu ja siita muistiin tehdyt tiivistelmat pois.

Tony poistaa yhden keskustelun kerrallaan tietoisesti (vahvistus sivulla ja palvelimella). Poisto vie
  (a) keskustelun tiedostot <data>/<kid>.jsonl ja <kid>.meta.json,
  (b) kaikki tiivistelmat, joiden keskustelu on kid (myos Tonyn korjaamat), niiden rivit indeksi/indeksi.json:sta,
      poistettujen lokin (tiivistelmat/poistetut.jsonl) rivit seka FTS-hakuindeksin palat (indeksi rakennetaan
      uudelleen jaljelle jaaneista tiivistelmista, aivo/haku.py),
  (c) tiivistyksen tilatiedoston (indeksi/tiivista-tila.json) yrityskerrat, joiden avain alkaa "kid:".

Puuttuva osa (ei tiivistelmia, ei indeksia, ei tilatiedostoa) ei kaada poistoa. Poikkeus (fail-closed, #511
tarkastus): jos tiivistelmakansio on olemassa mutta sen indeksikansiota ei loydy turvallisesti (kansion nimi ei ole
`tiivistelmat`, `indeksi` puuttuu tai on linkki), mitaan ei poisteta ja kutsuja saa PoistoVirheen. Muuten
tiivistelmat poistuisivat ilman lukkoa ja FTS-indeksiin jaisi poistettua tekstia. Muisti poistetaan ensin ja keskustelu
viimeisena: jos jokin vaihe epaonnistuu, keskustelu jaa listaan ja poiston voi yrittaa uudelleen.

Poisto pitaa tiivistyksen lukkoa (indeksi/tiivista.lukko, sama flock kuin aivo/tiivista_*.py), joten kaynnissa oleva
tiivistys ei voi kirjoittaa poistettavasta keskustelusta uutta tiivistelmaa poiston aikana tai jalkeen. Lokiin
kirjataan vain poistettujen tiivistelmien maara: ei sisaltoa eika keskustelun tunnistetta.

Moduuli on tilaneutraali: se saa keskustelukansion ja tiivistelmakansion polkuina, eika tunne alueiden oletuspolkuja.
"""
import fcntl
import json
import os
import sys
import time
from pathlib import Path

from aivo import haku, tiivistelma
from aivo.alue import Alue, AlueVirhe, tarkista_hakemisto

TILA_TIEDOSTO = "tiivista-tila.json"         # sama nimi kuin aivo/tiivista_yksityinen.py ja tiivista_tyokalu.py
INDEKSI_TIEDOSTO = "indeksi.json"
LUKKO_TIEDOSTO = "tiivista.lukko"
LUKKO_ODOTUS_S = 3.0                         # kaynnissa oleva tiivistys: odotetaan hetki, sitten "kiireinen"


class PoistoVirhe(Exception):
    """Odotettu virhe; viesti ei sisalla keskustelun sisaltoa eika polkuja."""


class Kiireinen(PoistoVirhe):
    """Tiivistys on kaynnissa (lukko varattu): mitaan ei poistettu."""


def tiivistelmakansio(keskustelukansio, asetettu=None):
    """Tiivistelmakansio: chatin asetus, tai jos sita ei ole, alueen rakenteen mukainen sisarkansio
    (<juuri>/chat -> <juuri>/tiivistelmat). Muuten None (ei arvata)."""
    if asetettu:
        return Path(os.path.abspath(asetettu))
    k = Path(os.path.abspath(keskustelukansio))
    return k.parent / "tiivistelmat" if k.name == "chat" else None


def _indeksikansio(tiiv):
    """Indeksi on tiivistelmakansion sisarkansio `indeksi` (kuten haku.hae_kansiosta). Vain jos kansion nimi on
    `tiivistelmat` ja indeksikansio on oikea kansio (ei linkki); muuten None."""
    if tiiv is None or tiiv.name != "tiivistelmat":
        return None
    i = tiiv.parent / "indeksi"
    return i if (i.is_dir() and not i.is_symlink()) else None


def _kuuluu(tunnus, kid):
    m = tiivistelma.TUNNUS_RE.fullmatch(tunnus) if isinstance(tunnus, str) else None
    return bool(m) and m.group(1) == kid


def _poista_tiivistelmat(tiiv, kid):
    if tiiv is None or not os.path.lexists(tiiv):
        return 0
    if tiiv.is_symlink() or not tiiv.is_dir():
        raise PoistoVirhe("tiivistelmakansio on linkki tai ei kansio")
    n = 0
    try:
        for tunnus in tiivistelma.luettele(tiiv):
            if _kuuluu(tunnus, kid):
                os.unlink(tiiv / (tunnus + ".json"))   # myos Tonyn korjaukset: koko keskustelu poistetaan tietoisesti
                n += 1
    except tiivistelma.TiivistelmaVirhe as e:
        raise PoistoVirhe("tiivistelmia ei voi lukea (%s)" % type(e).__name__)
    loki = tiiv / tiivistelma.POISTETUT
    if loki.is_file() and not loki.is_symlink():
        rivit = loki.read_text(encoding="utf-8").splitlines()
        jaljelle = []
        for r in rivit:
            try:
                d = json.loads(r)
                pois = d.get("keskustelu") == kid or _kuuluu(d.get("tunnus"), kid)
            except (ValueError, AttributeError):
                pois = False                            # rikkinainen rivi sailyy: sen tulkinta kuuluu tiivistykselle
            if not pois:
                jaljelle.append(r)
        if len(jaljelle) != len(rivit):
            tiivistelma._kirjoita_600(loki, "".join(x + "\n" for x in jaljelle))
    return n


def _siivoa_indeksi(indeksi, kid):
    p = indeksi / INDEKSI_TIEDOSTO
    if not p.is_file() or p.is_symlink():
        return
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        rivit = d["tiivistelmat"]
        if not isinstance(rivit, list):
            raise TypeError
    except (ValueError, KeyError, TypeError) as e:
        raise PoistoVirhe("tiivistelmien indeksia ei voi lukea (%s)" % type(e).__name__)
    uudet = [r for r in rivit if not (isinstance(r, dict) and _kuuluu(r.get("tunnus"), kid))]
    if len(uudet) != len(rivit):
        d["tiivistelmat"] = uudet
        tiivistelma._kirjoita_600(p, json.dumps(d, ensure_ascii=False, indent=1) + "\n")


def _siivoa_tila(indeksi, kid):
    p = indeksi / TILA_TIEDOSTO
    if not p.is_file() or p.is_symlink():
        return
    try:
        t = json.loads(p.read_text(encoding="utf-8"))
        yritykset = t["yritykset"]
        if not isinstance(yritykset, dict):
            raise TypeError
    except (ValueError, KeyError, TypeError) as e:
        raise PoistoVirhe("tiivistyksen tilaa ei voi lukea (%s)" % type(e).__name__)
    pois = [k for k in yritykset if isinstance(k, str) and k.startswith(kid + ":")]
    if pois:
        for k in pois:
            del yritykset[k]
        tiivistelma._kirjoita_600(p, json.dumps(t, ensure_ascii=False, indent=1) + "\n")


def _rakenna_haku(tiiv, indeksi):
    """FTS-indeksi rakennetaan uudelleen jaljelle jaaneista tiivistelmista (uusi tiedosto ja os.replace: poistettujen
    palojen tekstia ei jaa vanhan tiedoston vapaille sivuille). Puuttuvaa indeksia ei luoda."""
    if not os.path.lexists(indeksi / haku.INDEKSI_NIMI):
        return
    try:
        haku.rakenna(Alue("poisto", tiiv.parent, haku.KAYTETYT_ALIKANSIOT))
    except (haku.HakuVirhe, AlueVirhe) as e:
        raise PoistoVirhe("hakuindeksin rakennus epaonnistui (%s)" % type(e).__name__)


def _lukitse(indeksi, odotus, kello=time.monotonic, nuku=time.sleep):
    try:
        tarkista_hakemisto(indeksi, luo=False, korjaa=False)
    except AlueVirhe as e:
        raise PoistoVirhe("indeksikansio ei kelpaa (%s)" % type(e).__name__)
    fd = os.open(indeksi / LUKKO_TIEDOSTO, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    raja = kello() + odotus
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            if kello() >= raja:
                os.close(fd)
                raise Kiireinen("tiivistys on kaynnissa")
            nuku(0.2)


def kirjaa(tiivistelmia):
    """Journaliin vain poistettujen tiivistelmien maara (ei tunnistetta eika sisaltoa)."""
    print("keskustelun poisto: %d tiivistelmaa" % tiivistelmia, file=sys.stderr, flush=True)


def poista(keskustelut, kid, tiivistelmat=None, odotus=None):
    """Poistaa keskustelun ja sen muistin. `keskustelut` on chat.Keskustelut (tunnisteen tarkistus ja kirjoituslukko).
    Palauttaa poistettujen tiivistelmien maaran. Tunniste tarkistetaan ennen mitaan (ChatVirhe kutsujalle)."""
    polku = keskustelut._polku(kid)
    meta = keskustelut._meta_polku(kid)
    tiiv = tiivistelmakansio(keskustelut.data, tiivistelmat)
    indeksi = _indeksikansio(tiiv)
    if tiiv is not None and os.path.lexists(tiiv):
        # Muistia on: poisto vaatii lukon ja indeksien siivouksen. Ilman niita ei poisteta mitaan (fail-closed).
        if tiiv.is_symlink() or not tiiv.is_dir():
            raise PoistoVirhe("tiivistelmakansio on linkki tai ei kansio")
        if indeksi is None:
            raise PoistoVirhe("tiivistelmien indeksikansiota ei loydy turvallisesti")
    odotus = LUKKO_ODOTUS_S if odotus is None else odotus
    fd = _lukitse(indeksi, odotus) if indeksi is not None else None
    try:
        n = _poista_tiivistelmat(tiiv, kid)
        if indeksi is not None:
            _siivoa_indeksi(indeksi, kid)
            _siivoa_tila(indeksi, kid)
            _rakenna_haku(tiiv, indeksi)
        with keskustelut._lukko:                    # ei samanaikaista lisaa()-kirjoitusta
            for p in (meta, polku):
                try:
                    os.unlink(p)
                except FileNotFoundError:
                    pass
    finally:
        if fd is not None:
            os.close(fd)
    kirjaa(n)
    return n
