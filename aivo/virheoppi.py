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

Rajapinta koneprofiiliin (tehtava 2026-12-05-01, ei viela mainissa): koneprofiili elaa samassa tyokansiossa
tiedostona `koneprofiili.json`. Tama moduuli ei lue eika muokkaa sita; se vain tallettaa virheet sen viereen.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional

TIEDOSTO = "virheet.jsonl"
RIVEJA_MAX = 200
KENTTA_MAX = 500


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


def _kirjoita_rivit(polku: Path, rivit: List[Virhe]) -> None:
    """Kirjoittaa koko tiedoston atomisesti (tilapaistiedosto samaan kansioon + os.replace). 0600."""
    kansio = polku.parent
    kansio.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(kansio), prefix=".virheet-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            for r in rivit:
                f.write(json.dumps(asdict(r), ensure_ascii=True, sort_keys=True) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, polku)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def lue(kansio, kohdetyyppi: Optional[str] = None) -> List[Virhe]:
    """Lukee kirjaukset jarjestyksessa. kohdetyyppi annettuna palautetaan vain sita lajia (ja lajittomat jaetaan
    pois). Rikkinaiset rivit ohitetaan hiljaa (loki voi olla osin keskeytynyt)."""
    polku = _polku(kansio)
    tulos: List[Virhe] = []
    try:
        teksti = polku.read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError):
        return tulos
    for rivi in teksti.splitlines():
        rivi = rivi.strip()
        if not rivi:
            continue
        try:
            d = json.loads(rivi)
        except (ValueError, TypeError):
            continue
        if not isinstance(d, dict) or "id" not in d:
            continue
        try:
            v = Virhe(
                id=int(d["id"]),
                aika=str(d.get("aika", "")),
                kohdetyyppi=d.get("kohdetyyppi"),
                komento=str(d.get("komento", "")),
                paluukoodi=d.get("paluukoodi"),
                syy=str(d.get("syy", "")),
                korjattu=bool(d.get("korjattu", False)),
                korjaus=str(d.get("korjaus", "")),
            )
        except (ValueError, TypeError):
            continue
        if kohdetyyppi is not None and v.kohdetyyppi != kohdetyyppi:
            continue
        tulos.append(v)
    return tulos


def kirjaa(kansio, komento, paluukoodi=None, syy="", kohdetyyppi=None,
           nyt: Callable[[], str] = _nyt_iso) -> int:
    """Kirjaa epaonnistuneen komennon tai askeleen. Palauttaa uuden kirjauksen id:n (korjausta varten).
    Karsii vanhimmat rivit, jos niita on yli RIVEJA_MAX."""
    polku = _polku(kansio)
    rivit = lue(kansio)
    uusi_id = (max((r.id for r in rivit), default=0)) + 1
    rivit.append(Virhe(
        id=uusi_id,
        aika=str(nyt()),
        kohdetyyppi=None if kohdetyyppi is None else str(kohdetyyppi),
        komento=_katkaise(komento),
        paluukoodi=None if paluukoodi is None else int(paluukoodi),
        syy=_katkaise(syy),
    ))
    if len(rivit) > RIVEJA_MAX:
        rivit = rivit[-RIVEJA_MAX:]
    _kirjoita_rivit(polku, rivit)
    return uusi_id


def merkitse_korjattu(kansio, tunniste: int, korjaus: str) -> bool:
    """Merkitsee aiemman kirjauksen (id=tunniste) korjatuksi ja tallettaa, mika korjasi sen. Palauttaa True,
    jos kirjaus loytyi. Koodin tekema paivitys (ei mallin); vanhoja riveja ei poisteta."""
    polku = _polku(kansio)
    rivit = lue(kansio)
    loytyi = False
    for r in rivit:
        if r.id == tunniste:
            r.korjattu = True
            r.korjaus = _katkaise(korjaus)
            loytyi = True
    if loytyi:
        _kirjoita_rivit(polku, rivit)
    return loytyi


def kehoteteksti(kansio, kohdetyyppi=None, maara: int = 20) -> str:
    """Rakentaa suunnittelijan kehotteeseen datalohkon aiemmista virheista (uusimmat `maara`). Tyhja merkkijono,
    jos kirjauksia ei ole. Teksti on tietoa, ei ohjeita: se kertoo, mika ei toiminut ja mika korjasi."""
    rivit = lue(kansio, kohdetyyppi=kohdetyyppi)
    if not rivit:
        return ""
    rivit = rivit[-maara:]
    osat = ["Aiemmat virheet (ala toista naita; korjaus suluissa kun tiedossa):"]
    for r in rivit:
        rc = "" if r.paluukoodi is None else (" rc=%d" % r.paluukoodi)
        laji = "" if not r.kohdetyyppi else ("[%s] " % r.kohdetyyppi)
        korj = (" -> korjattu: %s" % r.korjaus) if r.korjattu and r.korjaus else (
            " -> korjaus tuntematon" if r.korjattu else "")
        osat.append("- %skomento: %s%s: %s%s" % (laji, r.komento, rc, r.syy, korj))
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
    if a.komento == "kirjaa":
        uusi = kirjaa(a.kansio, a.komento_teksti, a.paluukoodi, a.syy, a.kohdetyyppi)
        print("kirjattu id=%d" % uusi)
        return 0
    teksti = kehoteteksti(a.kansio, kohdetyyppi=a.kohdetyyppi)
    print(teksti if teksti else "(ei kirjauksia)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
