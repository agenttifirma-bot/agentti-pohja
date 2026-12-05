"""Tulosikkuna: agenttisilmukan viestilistan tiivistys pitkassa ajossa (R6 "tiivistys", A1223).

Pitka ajo kasvattaa viestilistaa, koska `silmukka.aja` sailyttaa jokaisen tyokalutuloksen. Tama moduuli pitaa
taysina vain viimeiset `sailyta` tyokalutulosta ja korvaa vanhemmat yhdella rivilla (komento, paluukoodi,
lokiviite). Kytkenta silmukkaan tehdaan myohemmin omassa PR:ssa; tama moduuli ei muuta silmukkaa.

Viestilistan rakenne (silmukka.py): viestit ovat {"role": ..., "content": ...} -olioita. Tyokalun tulos on
"user"-viesti, jonka sisalto alkaa silmukan kehyksella "<<<DATA tunnus=" (`silmukka._kehys`). Sita edeltava
"assistant"-viesti sisaltaa mallin tyokalulohkon [[TYOKALU {...}]], josta komento luetaan (`protokolla.jasenna`).

Suojatut viestit eivat koskaan putoa pois eivatka tiivisty:
  * jarjestelmaviesti: rooli "system";
  * koneprofiili ja suunnitelma: "user"- tai "system"-viesti, jonka sisalto alkaa merkinnalla
    SUOJA_KONEPROFIILI ("[KONEPROFIILI]") tai SUOJA_SUUNNITELMA ("[SUUNNITELMA]"). Kytkenta lisaa ne omina
    viesteinaan talla merkinnalla. Merkinta tunnistetaan vain viestin alusta. Tyokalun tulos alkaa aina
    DATA-kehyksella, joten kohteen tuloste ei voi vaarentaa itseaan suojatuksi.
Tiivistys koskee vain tyokalutuloksia: muut viestit (tehtava, mallin vastaukset) kopioidaan sellaisinaan.

Tiivistetty rivi ei sisalla tulosteen tekstia. Siihen tulee vain:
  * komento: tyokalun nimi ja argumentit JSON-muodossa edeltavasta mallin vastauksesta, enintaan
    KOMENTO_MAX (200) merkkia;
  * paluukoodi ja lokiviite vain KOMENTOTYOKALU-kutsulle: sen tuloksen kiinteilta riveilta 1 "paluukoodi: N"
    ja 2 "loki: ajot/<askel>.txt" (tarkka muoto, fullmatch; muualla olevia riveja ei lueta). Kytkennan PR:n
    komentotyokalu kirjoittaa nama rivit tuloksen alkuun ennen komennon tulostetta. Muilla tyokaluilla (lue, kirjoita, ...) tulos on vapaata dataa,
    josta kohde voisi vaarentaa rivit, joten niille paluukoodi on "-" eika lokiviitetta ole.
Rajoite: komento on mallin argumentit (enintaan 200 merkkia). Jos malli on kopioinut aiemman tuloksen tekstia
argumenttiin (esim. kirjoita/sisalto), sita voi nakya rivilla; taman tuloksen omaa tulostetta rivilla ei ole.
Suojaus (`suojatut`) on erillinen varmistus: tiivistys koskee vain DATA-kehyksen tuloksia, ja suojattu viesti
ohitetaan aina ennen sita tarkistusta, jotta kytkenta voi myohemmin muuttaa tulosten tunnistusta rikkomatta
suojausta.
Jo tiivistetyt rivit (alku TIIVISTETTY) eivat ole tyokalutuloksia, joten toistuva tiivistys on idempotentti ja
`tiivistetyt` laskee vain uudet tiivistykset (suoritusrivin maarakentta "tiivistykset" varten).

Token-arvio kayttaa `aivo.kontekstiraja`n mallia (MERKKIA_PER_TOKEN, VIESTI_LISA, MARGINAALI); lukuja ei kopioida.
Moduuli annetaan parametrina `arviomalli` (kutsuja tekee `from aivo import kontekstiraja`), koska rakennevartija
test_agentti_tyokalut kieltaa aivo/agentti-moduuleja tuomasta muita aivo-moduuleja (A1072, A1101). Arviomalliksi
kelpaa olio, jolla on arvioi_tokenit(merkit), viestien_merkit(viestit) ja MARGINAALI.
Vain stdlib, puhtaat funktiot: ei tiedosto- eika verkko-I/O:ta, syotelistaa ei muuteta."""
from __future__ import annotations

import json
import re
from typing import NamedTuple

from . import protokolla

SUOJA_KONEPROFIILI = "[KONEPROFIILI]"
SUOJA_SUUNNITELMA = "[SUUNNITELMA]"
SUOJATUT = (SUOJA_KONEPROFIILI, SUOJA_SUUNNITELMA)
OLETUS_SAILYTA = 6
KOMENTO_MAX = 200
DATA_ALKU = "<<<DATA tunnus="        # silmukka._kehys
TIIVISTETTY = "[tiivistetty tulos]"

PALUUKOODI_RE = re.compile(r"paluukoodi: (-?[0-9]{1,6})")
LOKI_RE = re.compile(r"loki: (ajot/[0-9]{1,6}\.txt)")
KOMENTOTYOKALU = "komento"           # tuleva harjoitusprofiilin tyokalu (ei viela protokolla.NIMET-listassa)
_KAIKKI_NIMET = protokolla.NIMET + protokolla.VERKKONIMET + (KOMENTOTYOKALU,)


class Tiivistys(NamedTuple):
    viestit: list       # uusi lista (syote ennallaan)
    tiivistetyt: int    # tassa kutsussa tiivistettyjen tyokalutulosten maara


def arvioi_tokenit(viestit, arviomalli) -> int:
    """Viestilistan arvioitu koko tokeneina arviomallilla (aivo.kontekstiraja)."""
    return arviomalli.arvioi_tokenit(arviomalli.viestien_merkit([v for v in viestit if isinstance(v, dict)]))


def pitaako_tiivistaa(viestit, konteksti_tokenit: int, arviomalli) -> bool:
    """Tosi, kun arvio ylittaa kontekstin, josta on vahennetty turvamarginaali (arviomalli.MARGINAALI)."""
    raja = int(int(konteksti_tokenit) * (1 - arviomalli.MARGINAALI))
    return arvioi_tokenit(viestit, arviomalli) > raja


def _sisalto(viesti) -> str:
    c = viesti.get("content", "") if isinstance(viesti, dict) else ""
    return c if isinstance(c, str) else ""


def on_suojattu(viesti, suojatut=SUOJATUT) -> bool:
    if not isinstance(viesti, dict):
        return False
    rooli = viesti.get("role")
    if rooli == "system":
        return True
    return rooli == "user" and any(_sisalto(viesti).startswith(m) for m in suojatut)


def on_tyokalutulos(viesti) -> bool:
    return isinstance(viesti, dict) and viesti.get("role") == "user" and _sisalto(viesti).startswith(DATA_ALKU)


def _kutsu(edellinen):
    if not isinstance(edellinen, dict) or edellinen.get("role") != "assistant":
        return None
    return protokolla.jasenna(_sisalto(edellinen), sallitut=_KAIKKI_NIMET).kutsu


def _komento(kutsu) -> str:
    if kutsu is None:
        return "-"
    try:
        arg = json.dumps(kutsu.arg, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        arg = "{}"
    teksti = " ".join((kutsu.nimi + " " + arg).split())     # rivinvaihdot pois: tiivistys on yksi rivi
    return teksti if len(teksti) <= KOMENTO_MAX else teksti[:KOMENTO_MAX - 3] + "..."



def _tila_ja_loki(sisalto):
    """Kiinteat paikat: rivi 0 on kehyksen alku, rivi 1 paluukoodi ja rivi 2 lokiviite. Jos rivi 1 ei ole
    paluukoodi, otsaketta ei ole, eika lokiviitetta etsita (komennon oma tuloste ei voi vaarentaa niita)."""
    rivit = sisalto.split("\n", 3)
    m = PALUUKOODI_RE.fullmatch(rivit[1]) if len(rivit) > 1 else None
    if m is None:
        return "-", None
    loki = LOKI_RE.fullmatch(rivit[2]) if len(rivit) > 2 else None
    return m.group(1), (loki.group(1) if loki else None)


def _tiivista_yksi(tulos, edellinen) -> dict:
    kutsu = _kutsu(edellinen)
    if kutsu is not None and kutsu.nimi == KOMENTOTYOKALU:
        paluukoodi, loki = _tila_ja_loki(_sisalto(tulos))
    else:
        paluukoodi, loki = "-", None
    rivi = "%s komento: %s | paluukoodi: %s" % (TIIVISTETTY, _komento(kutsu), paluukoodi)
    if loki:
        rivi += " | loki: " + loki
    return {"role": "user", "content": rivi}


def tiivista(viestit, sailyta: int = OLETUS_SAILYTA, suojatut=SUOJATUT, konteksti_tokenit=None,
             arviomalli=None) -> Tiivistys:
    """Palauttaa uuden viestilistan, jossa vain viimeiset `sailyta` tyokalutulosta ovat taysina.

    Jos `konteksti_tokenit` on annettu ja lista mahtuu rajaan (pitaako_tiivistaa epatosi), lista palautuu
    ennallaan (kopiona) ja tiivistettyja on 0; silloin `arviomalli` on pakollinen. Ilman rajaa tiivistetaan aina.
    Syotelistaa eika sen viesteja muuteta."""
    if isinstance(sailyta, bool) or not isinstance(sailyta, int) or sailyta < 0:
        raise ValueError("sailyta pitaa olla kokonaisluku >= 0")
    if konteksti_tokenit is not None and arviomalli is None:
        raise ValueError("konteksti_tokenit vaatii arviomallin")
    suojatut = (suojatut,) if isinstance(suojatut, str) else tuple(suojatut)
    kopio = [dict(v) if isinstance(v, dict) else v for v in viestit]
    if konteksti_tokenit is not None and not pitaako_tiivistaa(kopio, konteksti_tokenit, arviomalli):
        return Tiivistys(kopio, 0)
    tulokset = [i for i, v in enumerate(kopio) if not on_suojattu(v, suojatut) and on_tyokalutulos(v)]
    vanhat = tulokset[:max(0, len(tulokset) - sailyta)]
    for i in vanhat:
        kopio[i] = _tiivista_yksi(kopio[i], kopio[i - 1] if i > 0 else None)
    return Tiivistys(kopio, len(vanhat))
