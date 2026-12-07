"""Virheista oppiminen (aivo-rakennus 2/3, osa 6, A1215c): epaonnistunut komento tai askel kirjataan
jasenneltyna koneprofiilin viereen, ja suunnittelija lukee kirjauksen seuraavalla kerralla, jotta sama
virhe ei toistu.

Kirjaus on koodia, ei mallin vastuulla. Malli voi lukea kirjaukset kehotteesta, mutta ei poista riveja:
tama moduuli ei tarjoa mallille poistoa, ja saaton (rivien enimmaismaara) hoitaa koodi deterministisesti.

Tiedosto: `<kansio>/virheet.jsonl`, yksi JSON-tietue rivia kohden (append-only kayton nakokulmasta; koodi
voi paivittaa korjauskentan ja karsia vanhimmat rivit). Tiedosto on yksityista, tarkoitettu kontti 122:een,
EI GitHubiin. Kirjoitus on atominen (tilapaistiedosto + os.replace), tiedosto 0600 ja kansio 0700.

Tietueen kentat:
  id          juokseva kokonaisluku (1..), yksiloi kirjauksen korjausta varten
  aika        ISO-aikaleima (UTC); kello injektoidaan, joten testit ovat deterministisia
  kohdetyyppi kohteen laji (esim. "web", "verkko"), jotta eri ajot samaa lajia vastaan jakavat opin; tai None
  komento     mika komento tai askel ei toiminut (katkaistu KENTTA_MAX merkkiin)
  paluukoodi  komennon paluukoodi tai None
  syy         lyhyt syy (katkaistu KENTTA_MAX merkkiin)
  korjattu    bool: korjasiko myohempi askel taman
  korjaus     mika korjasi (tyhja, ellei korjattu)

Rajat: enintaan RIVEJA_MAX uusinta rivia sailytetaan (vanhimmat karsitaan). Jokainen tekstikentta
katkaistaan KENTTA_MAX merkkiin. Tallennus kayttaa ensure_ascii=True, joten tiedosto pysyy ASCII-muodossa
(loki, CLAUDE.md). Moduuli ei tee verkko-, malli- eika aliprosessikutsuja (vain stdlib).

Tiedoston sisalto on vierasta dataa (kohteen tulosteita, kasin muokattuja tai katkenneita riveja):
  * Vain puuttuva tiedosto tarkoittaa tyhjaa. Muu lukuvirhe (oikeudet, ei tavallinen tiedosto, yli TIEDOSTO_MAX)
    nostaa Lukuvirheen, jolloin kirjaa ja merkitse_korjattu eivat korvaa tiedostoa. Vain kehoteteksti palauttaa
    silloin tyhjan, koska ajo saa alkaa ilman oppeja.
  * Tulkitsematon rivi ohitetaan luettaessa, mutta se sailyy tavulleen tiedostossa uudelleenkirjoituksen yli:
    yksi rikkinainen tavu voi olla korjattavissa kasin, eika kirjaus saa havittaa sita. Tulkitsemattomia
    riveja sailytetaan uusimmasta alkaen enintaan RIKKI_MAX tavua, jotta tiedosto ei kasva rajatta.
  * Kehotteessa jokainen tiedostosta tuleva teksti on yhdella rivilla (yksi_rivi).

Rajapinta koneprofiiliin (tehtava 2026-12-05-01, ei viela mainissa): koneprofiili elaa samassa tyokansiossa
tiedostona `koneprofiili.json`. Tama moduuli ei lue eika muokkaa sita; se vain tallettaa virheet sen viereen.
"""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional, Union

TIEDOSTO = "virheet.jsonl"
RIVEJA_MAX = 200
KENTTA_MAX = 500
TIEDOSTO_MAX = 8 * 1024 * 1024   # tavua; RIVEJA_MAX taytta rivia pahimmillaan (12 tavua/merkki) mahtuu
RIKKI_MAX = 256 * 1024           # tavua tulkitsemattomia riveja, jotka sailytetaan uudelleenkirjoituksessa
ID_MAX = 10 ** 9
_KOODI_MAX = 2 ** 63
_NAKYVIKSI = frozenset(("Cc", "Cf", "Zl", "Zp", "Cs"))   # sama joukko kuin aivo.kirjastosilta (testi tarkistaa)


class Lukuvirhe(OSError):
    """Tiedosto on olemassa, mutta sita ei voi lukea. Sita ei silloin saa myoskaan korvata."""


def _nyt_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class Virhe:
    id: int
    aika: str
    kohdetyyppi: Optional[str]
    komento: str
    paluukoodi: Optional[int]
    syy: str
    korjattu: bool = False
    korjaus: str = ""


def _polku(kansio) -> Path:
    return Path(kansio) / TIEDOSTO


def _katkaise(teksti) -> str:
    s = "" if teksti is None else str(teksti)
    return s[:KENTTA_MAX]


def yksi_rivi(teksti: str, raja: int) -> str:
    """Teksti yhtena rivina: rivinvaihdot, muut ohjaus- ja muotoilumerkit, Unicoden rivinerottimet ja parittomat
    sijaismerkit nakyviksi (\\x0a, \\u2028). Enintaan `raja` merkkia; nakyvaksi tehtya merkkia ei katkaista.

    Sama saanto kuin kirjastosilta.puhdista, jota ei tuoda, koska se toisi tyokalujen ajomoduulin.
    agentti.tyokalut.puhdista ei riita: se sailyttaa rivinvaihdon ja merkit U+2028 ja U+2029."""
    ulos, pituus = [], 0
    for c in teksti:
        if unicodedata.category(c) in _NAKYVIKSI:
            o = ord(c)
            c = "\\x%02x" % o if o < 0x100 else "\\u%04x" % o if o < 0x10000 else "\\U%08x" % o
        pituus += len(c)
        if pituus > raja:
            break
        ulos.append(c)
    return "".join(ulos)


def lue_tavut(polku, raja: int) -> Optional[bytes]:
    """Tavallisen tiedoston sisalto tai None, jos tiedostoa ei ole. Muu este (oikeudet, hakemisto, putki, yli
    `raja` tavua) nostaa Lukuvirheen. O_NONBLOCK: nimetty putki ei jumita lukijaa."""
    try:
        fd = os.open(polku, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise Lukuvirhe("avaus ei onnistu (%s)" % type(e).__name__) from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Lukuvirhe("ei tavallinen tiedosto")
        with os.fdopen(fd, "rb", closefd=False) as f:
            raaka = f.read(raja + 1)
    except Lukuvirhe:
        raise
    except OSError as e:
        raise Lukuvirhe("luku ei onnistu (%s)" % type(e).__name__) from None
    finally:
        os.close(fd)
    if len(raaka) > raja:
        raise Lukuvirhe("tiedosto on liian iso")
    return raaka


def _kirjoita_rivit(polku: Path, rivit: List[Union[Virhe, bytes]]) -> None:
    """Kirjoittaa koko tiedoston atomisesti (tilapaistiedosto samaan kansioon + os.replace). 0600.
    Tulkitsemattomat rivit (bytes) kirjoitetaan sellaisinaan omille paikoilleen."""
    kansio = polku.parent
    kansio.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(kansio), prefix=".virheet-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            for r in rivit:
                if isinstance(r, Virhe):
                    r = json.dumps(asdict(r), ensure_ascii=True, sort_keys=True).encode("ascii")
                f.write(r + b"\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, polku)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _teksti(d: dict, avain: str) -> str:
    arvo = d.get(avain, "")
    if type(arvo) is not str:
        raise ValueError(avain)
    return _katkaise(arvo)


def _tulkitse(rivi: bytes) -> Optional[Virhe]:
    """Yksi tiedoston rivi tietueeksi, tai None jos rivi on rikki. Ei nosta poikkeusta."""
    try:
        d = json.loads(rivi.decode("utf-8"))
        if type(d) is not dict:
            return None
        tid, koodi, laji, korjattu = d.get("id"), d.get("paluukoodi"), d.get("kohdetyyppi"), d.get("korjattu", False)
        if type(tid) is not int or not 1 <= tid <= ID_MAX or type(korjattu) is not bool:
            return None
        if koodi is not None and (type(koodi) is not int or abs(koodi) > _KOODI_MAX):
            return None
        return Virhe(id=tid, aika=_teksti(d, "aika"), kohdetyyppi=None if laji is None else _teksti(d, "kohdetyyppi"),
                     komento=_teksti(d, "komento"), paluukoodi=koodi, syy=_teksti(d, "syy"),
                     korjattu=korjattu, korjaus=_teksti(d, "korjaus"))
    except (ValueError, RecursionError):      # myos UnicodeDecodeError ja JSONDecodeError
        return None


def _lue_kaikki(kansio) -> List[Union[Virhe, bytes]]:
    """Tiedoston rivit jarjestyksessa: Virhe, tai tavut jos rivia ei voi tulkita. Voi nostaa Lukuvirheen."""
    tulos: List[Union[Virhe, bytes]] = []
    for rivi in (lue_tavut(_polku(kansio), TIEDOSTO_MAX) or b"").split(b"\n"):
        if rivi.strip():
            tulos.append(_tulkitse(rivi) or rivi)
    return tulos


def _karsi(rivit: List[Union[Virhe, bytes]]) -> List[Union[Virhe, bytes]]:
    """Sailyttaa uusimmat RIVEJA_MAX tietuetta ja uusimmat tulkitsemattomat rivit RIKKI_MAX tavuun asti.
    Rajat ovat erilliset, joten roskarivit eivat syrjayta oppeja."""
    ulos: List[Union[Virhe, bytes]] = []
    oppeja = tavuja = 0
    for r in reversed(rivit):
        if isinstance(r, Virhe):
            oppeja += 1
            if oppeja <= RIVEJA_MAX:
                ulos.append(r)
        else:
            tavuja += len(r) + 1
            if tavuja <= RIKKI_MAX:
                ulos.append(r)
    return ulos[::-1]


def lue(kansio, kohdetyyppi: Optional[str] = None) -> List[Virhe]:
    """Lukee kirjaukset jarjestyksessa. kohdetyyppi annettuna palautetaan vain sita lajia (ja lajittomat jaetaan
    pois). Rikkinaiset rivit ohitetaan hiljaa (loki voi olla osin keskeytynyt). Puuttuva tiedosto on tyhja lista;
    lukukelvoton tiedosto nostaa Lukuvirheen."""
    rivit = [r for r in _lue_kaikki(kansio) if isinstance(r, Virhe)]
    if kohdetyyppi is not None:
        laji = _katkaise(kohdetyyppi)
        rivit = [r for r in rivit if r.kohdetyyppi == laji]
    return rivit


def _uusi_id(rivit: List[Union[Virhe, bytes]]) -> int:
    kaytetyt = {r.id for r in rivit if isinstance(r, Virhe)}
    uusi = max(kaytetyt, default=0) + 1
    if uusi > ID_MAX:          # vieras rivi vei suurimman id:n: pienin vapaa, jotta uusi rivi on luettavissa
        uusi = next(i for i in range(1, len(kaytetyt) + 2) if i not in kaytetyt)
    return uusi


def kirjaa(kansio, komento, paluukoodi=None, syy="", kohdetyyppi=None,
           nyt: Callable[[], str] = _nyt_iso) -> int:
    """Kirjaa epaonnistuneen komennon tai askeleen. Palauttaa uuden kirjauksen id:n (korjausta varten).
    Karsii vanhimmat rivit, jos niita on yli RIVEJA_MAX. Nostaa Lukuvirheen eika kirjoita mitaan, jos aiempia
    kirjauksia ei voi lukea."""
    polku = _polku(kansio)
    rivit = _lue_kaikki(kansio)
    uusi_id = _uusi_id(rivit)
    rivit.append(Virhe(
        id=uusi_id,
        aika=str(nyt()),
        kohdetyyppi=None if kohdetyyppi is None else _katkaise(kohdetyyppi),
        komento=_katkaise(komento),
        paluukoodi=None if paluukoodi is None else int(paluukoodi),
        syy=_katkaise(syy),
    ))
    _kirjoita_rivit(polku, _karsi(rivit))
    return uusi_id


def merkitse_korjattu(kansio, tunniste: int, korjaus: str) -> bool:
    """Merkitsee aiemman kirjauksen (id=tunniste) korjatuksi ja tallettaa, mika korjasi sen. Palauttaa True,
    jos kirjaus loytyi. Koodin tekema paivitys (ei mallin); vanhoja riveja ei poisteta. Nostaa Lukuvirheen
    eika kirjoita mitaan, jos tiedostoa ei voi lukea."""
    polku = _polku(kansio)
    rivit = _lue_kaikki(kansio)
    loytyi = False
    for r in rivit:
        if isinstance(r, Virhe) and r.id == tunniste:
            r.korjattu = True
            r.korjaus = _katkaise(korjaus)
            loytyi = True
    if loytyi:
        _kirjoita_rivit(polku, rivit)
    return loytyi


def kehoteteksti(kansio, kohdetyyppi=None, maara: int = 20) -> str:
    """Rakentaa suunnittelijan kehotteeseen datalohkon aiemmista virheista (uusimmat `maara`). Tyhja merkkijono,
    jos kirjauksia ei ole. Teksti on tietoa, ei ohjeita: se kertoo, mika ei toiminut ja mika korjasi.
    Jokainen kirjaus on tasan yksi rivi. Lukukelvoton tiedosto on kehotteessa sama kuin tyhja."""
    try:
        rivit = lue(kansio, kohdetyyppi=kohdetyyppi)
    except Lukuvirhe:
        return ""
    if not rivit:
        return ""
    rivit = rivit[-maara:]
    def siisti(t):
        return yksi_rivi(t, KENTTA_MAX)
    osat = ["Aiemmat virheet (ala toista naita; korjaus suluissa kun tiedossa):"]
    for r in rivit:
        rc = "" if r.paluukoodi is None else (" rc=%d" % r.paluukoodi)
        laji = "" if not r.kohdetyyppi else ("[%s] " % siisti(r.kohdetyyppi))
        korj = (" -> korjattu: %s" % siisti(r.korjaus)) if r.korjattu and r.korjaus else (
            " -> korjaus tuntematon" if r.korjattu else "")
        osat.append("- %skomento: %s%s: %s%s" % (laji, siisti(r.komento), rc, siisti(r.syy), korj))
    return "\n".join(osat)


def main(argv=None) -> int:
    """Pieni komentorivikaytto osoittamaan kirjaus ja luku samassa ajossa (todennus, testit kayttavat tata).
    Alikomennot: kirjaa <kansio> <komento> <paluukoodi> <syy> [kohdetyyppi] | nayta <kansio> [kohdetyyppi]."""
    import argparse
    p = argparse.ArgumentParser(prog="aivo.virheoppi")
    ali = p.add_subparsers(dest="komento", required=True)
    k = ali.add_parser("kirjaa")
    k.add_argument("kansio")
    k.add_argument("komento_teksti")
    k.add_argument("paluukoodi", type=int)
    k.add_argument("syy")
    k.add_argument("kohdetyyppi", nargs="?", default=None)
    n = ali.add_parser("nayta")
    n.add_argument("kansio")
    n.add_argument("kohdetyyppi", nargs="?", default=None)
    a = p.parse_args(argv)
    try:
        if a.komento == "kirjaa":
            uusi = kirjaa(a.kansio, a.komento_teksti, a.paluukoodi, a.syy, a.kohdetyyppi)
            print("kirjattu id=%d" % uusi)
            return 0
        lue(a.kansio)          # nayta: kerro lukuvirhe (kehoteteksti palauttaisi vain tyhjan)
    except Lukuvirhe as e:
        print("virhe: virheoppeja ei voi lukea (%s)" % type(e).__name__, file=sys.stderr)
        return 1
    teksti = kehoteteksti(a.kansio, kohdetyyppi=a.kohdetyyppi)
    print(teksti if teksti else "(ei kirjauksia)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
