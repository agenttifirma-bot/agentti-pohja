"""Jatko keskeytyksesta (aivo-rakennus 2/3, osa 7, A1217b): kun ajo osuu rajaan (askel-, aika- tai
kutsukiintio) tai muuten keskeytyy, Aivo ei aloita alusta vaan jatkaa talletetusta tilasta.

Minimitila, joka riittaa jatkamiseen (osa 7):
  1. koneprofiili        tyokansion `koneprofiili.json` (tehtava 2026-12-05-01; kohteen faktat)
  2. suunnitelma + vaihe  tyokansion `suunnitelma.md` (tehtava 2026-12-05-02) ja senhetkinen vaihe (tama moduuli)
  3. virheloki           tyokansion `virheet.jsonl` (aivo.virheoppi, osa 6)
  4. viimeisten askelten lokiviitteet  (tama moduuli, `viimeiset`)

Kohdat 1-3 ovat jo levylla muissa tiedostoissa; tama moduuli tallettaa kohdan jatkotietueen (`jatko.json`):
senhetkisen vaiheen numeron ja nimen, tehtyjen askelten maaran ja viimeiset lokiviitteet. Uusi ajo
kaynnistyy lataamalla nama kehotteeseen ja jatkamalla suunnitelman keskeneraisesta vaiheesta.

Tiedosto `<kansio>/jatko.json` kirjoitetaan atomisesti (tilapaistiedosto + os.replace), 0600. Tallennus
kayttaa ensure_ascii=True (tiedosto pysyy ASCII-muodossa). Tama moduuli ei tee verkko-, malli- eika
aliprosessikutsuja (vain stdlib) eika muuta koneprofiilia, suunnitelmaa tai virhelokia.

Tiedosto on vierasta dataa: mallin kirjoitustyokalu sallii .json-paatteen, joten malli voi kirjoittaa jatko.jsonin
itse. lataa hyvaksyy vain tietueen, jonka versio, tyypit, lukualueet, pituudet ja viitteiden maara kelpaavat;
kelvoton tietue on sama asia kuin puuttuva (ei korjailua eika osittaista lukua). Kehotteessa jokainen teksti on
yhdella rivilla. tallenna noudattaa samoja rajoja: pitkat tekstit katkaistaan, vaara lukualue nostaa ValueErrorin.

Rajapinta silmukkaan (aivo.agentti.silmukka): tallenna_tuloksesta ottaa silmukan Tulos-olion ja poimii siita
viimeiset lokiviitteet; pitaisiko_jatkaa(tulos) kertoo, osuiko ajo rajaan (Tulos.tila == RAJA). Moduuli ei
muuta silmukkaa, joten sen rakennetestit pysyvat ehjina.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional

from .virheoppi import Lukuvirhe, lue_tavut, yksi_rivi

TIEDOSTO = "jatko.json"
KONEPROFIILI = "koneprofiili.json"
SUUNNITELMA = "suunnitelma.md"
VIITTEITA_MAX = 6          # kuinka monta viimeista lokiviitetta sailytetaan (vrt. kontekstiraja: viimeiset askeleet)
SELITE_MAX = 200
VERSIO = 1
TIEDOSTO_MAX = 64 * 1024   # tavua; suurin tallenna-funktion kirjoittama tietue mahtuu (testi tarkistaa)
VAIHE_MAX = 999
ASKEL_MAX = 999999         # sama numeromaara kuin askelviitteen lokiviitteessa

# Silmukan rajatila. Pidetaan tassa vakiona, jotta moduuli ei pakota tuomaan silmukkaa (joka tuo tyokalut).
RAJA = "raja"


def _nyt_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class Viite:
    askel: int
    nimi: str
    selite: str


@dataclass
class Jatkotila:
    vaihe: int
    vaihe_nimi: str
    askelia: int
    aika: str
    viimeiset: List[Viite] = field(default_factory=list)


def _polku(kansio) -> Path:
    return Path(kansio) / TIEDOSTO


def _luku(arvo, suurin: int) -> int:
    if type(arvo) is not int or not 0 <= arvo <= suurin:
        raise ValueError("luku ei ole valilla 0-%d" % suurin)
    return arvo


def _teksti(arvo) -> str:
    if type(arvo) is not str or len(arvo) > SELITE_MAX:
        raise ValueError("teksti ei kelpaa")
    return arvo


def tallenna(kansio, vaihe: int, vaihe_nimi: str, askelia: int,
             viimeiset: Optional[List[Viite]] = None, nyt: Callable[[], str] = _nyt_iso) -> None:
    """Tallettaa jatkotietueen atomisesti. viimeiset katkaistaan VIITTEITA_MAX viimeiseen ja tekstit
    SELITE_MAX merkkiin. ValueError, jos vaihe tai askel ei ole sallitulla valilla (lataa hylkaisi tietueen)."""
    viimeiset = list(viimeiset or [])[-VIITTEITA_MAX:]
    tietue = {
        "versio": VERSIO,
        "vaihe": _luku(int(vaihe), VAIHE_MAX),
        "vaihe_nimi": str(vaihe_nimi)[:SELITE_MAX],
        "askelia": _luku(int(askelia), ASKEL_MAX),
        "aika": str(nyt())[:SELITE_MAX],
        "viimeiset": [
            {"askel": _luku(int(v.askel), ASKEL_MAX), "nimi": str(v.nimi)[:SELITE_MAX],
             "selite": str(v.selite)[:SELITE_MAX]}
            for v in viimeiset
        ],
    }
    polku = _polku(kansio)
    polku.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(polku.parent), prefix=".jatko-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            json.dump(tietue, f, ensure_ascii=True, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, polku)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _viitteet_tuloksesta(tulos) -> List[Viite]:
    """Poimii silmukan Tulos.loki:n viimeiset rivit Viite-olioiksi. Lokirivin kentat: askel, nimi, selite."""
    viitteet: List[Viite] = []
    for r in getattr(tulos, "loki", ()) or ():
        viitteet.append(Viite(
            askel=int(getattr(r, "askel", 0)),
            nimi=str(getattr(r, "nimi", "-")),
            selite=str(getattr(r, "selite", ""))[:SELITE_MAX],
        ))
    return viitteet[-VIITTEITA_MAX:]


def tallenna_tuloksesta(kansio, tulos, vaihe: int, vaihe_nimi: str,
                        nyt: Callable[[], str] = _nyt_iso) -> None:
    """Tallettaa jatkotietueen silmukan Tulos-oliosta: askelmaara ja viimeiset lokiviitteet siita, vaihe
    annetaan erikseen (silmukka ei tunne suunnitelman vaiheita)."""
    tallenna(kansio, vaihe, vaihe_nimi, int(getattr(tulos, "askelia", 0)),
             _viitteet_tuloksesta(tulos), nyt=nyt)


def pitaisiko_jatkaa(tulos) -> bool:
    """True, jos ajo osui rajaan (askel-, aika- tai toistoraja) eli se kannattaa jatkaa eika aloittaa alusta."""
    return getattr(tulos, "tila", None) == RAJA


def lataa(kansio) -> Optional[Jatkotila]:
    """Lukee jatkotietueen. Palauttaa None, jos tiedosto puuttuu, on rikki, liian iso tai ei noudata muotoa.
    Mikaan tiedoston sisalto ei nosta poikkeusta."""
    try:
        raaka = lue_tavut(_polku(kansio), TIEDOSTO_MAX)
        return None if raaka is None else _tulkitse(json.loads(raaka.decode("ascii")))
    except (Lukuvirhe, ValueError, RecursionError):    # ValueError: myos UnicodeDecodeError ja JSONDecodeError
        return None


def _tulkitse(d) -> Jatkotila:
    """Tarkistaa jasennetyn tietueen. ValueError, jos jokin ei kelpaa."""
    if type(d) is not dict or type(d.get("versio")) is not int or d["versio"] != VERSIO:
        raise ValueError("tuntematon muoto tai versio")
    viimeiset = d.get("viimeiset", [])
    if type(viimeiset) is not list or len(viimeiset) > VIITTEITA_MAX or any(type(v) is not dict for v in viimeiset):
        raise ValueError("viitteet eivat kelpaa")
    return Jatkotila(
        vaihe=_luku(d.get("vaihe"), VAIHE_MAX),
        vaihe_nimi=_teksti(d.get("vaihe_nimi", "")),
        askelia=_luku(d.get("askelia", 0), ASKEL_MAX),
        aika=_teksti(d.get("aika", "")),
        viimeiset=[Viite(askel=_luku(v.get("askel", 0), ASKEL_MAX), nimi=_teksti(v.get("nimi", "-")),
                         selite=_teksti(v.get("selite", ""))) for v in viimeiset],
    )


def jatkettavissa(kansio):
    """Kertoo, onko minimitila riittava jatkamiseen. Palauttaa (bool, syy). Ehdot: koneprofiili.json ja
    suunnitelma.md ovat olemassa ja jatko.json sisaltaa vaiheen. virheet.jsonl on valinnainen (voi puuttua,
    jos virheita ei ole sattunut)."""
    kansio = Path(kansio)
    if not (kansio / KONEPROFIILI).is_file():
        return False, "koneprofiili puuttuu"
    if not (kansio / SUUNNITELMA).is_file():
        return False, "suunnitelma puuttuu"
    if lataa(kansio) is None:
        return False, "jatkotietue puuttuu tai on rikki"
    return True, "jatkettavissa"


def kehoteteksti(kansio) -> str:
    """Rakentaa jatkokehotteen: kertoo mallille, etta kyseessa on jatko, ja mista vaiheesta jatketaan.
    Tyhja merkkijono, jos jatkotila ei riita (silloin ajo aloitetaan alusta normaalisti)."""
    ok, _syy = jatkettavissa(kansio)
    if not ok:
        return ""
    t = lataa(kansio)
    if t is None:
        return ""
    osat = [
        "JATKO: aiempi ajo keskeytyi. Ala aloita alusta; jatka talletetusta tilasta.",
        "Koneprofiili ja suunnitelma ovat ladattu tyokansiosta.",
        "Senhetkinen vaihe: %d (%s). Askelia tehty: %d." % (t.vaihe, yksi_rivi(t.vaihe_nimi, SELITE_MAX),
                                                                    t.askelia),
    ]
    if t.viimeiset:
        osat.append("Viimeiset askeleet:")
        for v in t.viimeiset:
            osat.append("- askel %d %s: %s" % (v.askel, yksi_rivi(v.nimi, SELITE_MAX),
                                                    yksi_rivi(v.selite, SELITE_MAX)))
    return "\n".join(osat)


def main(argv=None) -> int:
    """Komentorivikaytto (todennus ja testit). Alikomennot:
      tallenna <kansio> <vaihe> <vaihe_nimi> <askelia>
      nayta    <kansio>
      jatkuuko <kansio>   (tulostaa jatkettavissa-tilan)."""
    import argparse
    p = argparse.ArgumentParser(prog="aivo.jatko")
    ali = p.add_subparsers(dest="komento", required=True)
    t = ali.add_parser("tallenna")
    t.add_argument("kansio")
    t.add_argument("vaihe", type=int)
    t.add_argument("vaihe_nimi")
    t.add_argument("askelia", type=int)
    n = ali.add_parser("nayta")
    n.add_argument("kansio")
    j = ali.add_parser("jatkuuko")
    j.add_argument("kansio")
    a = p.parse_args(argv)
    if a.komento == "tallenna":
        tallenna(a.kansio, a.vaihe, a.vaihe_nimi, a.askelia)
        print("tallennettu vaihe=%d" % a.vaihe)
        return 0
    if a.komento == "jatkuuko":
        ok, syy = jatkettavissa(a.kansio)
        print("%s: %s" % ("kylla" if ok else "ei", syy))
        return 0 if ok else 1
    teksti = kehoteteksti(a.kansio)
    print(teksti if teksti else "(ei jatkotilaa)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
