"""Tulosikkuna: agenttisilmukan viestilistan tiivistys pitkassa ajossa (R6 "tiivistys", A1223).

Pitka ajo kasvattaa viestilistaa, koska `silmukka.aja` sailyttaa jokaisen tyokalutuloksen. Tama moduuli pitaa
taysina vain viimeiset `sailyta` tyokalutulosta ja korvaa vanhemmat yhdella rivilla (askel, komento, paluukoodi,
aikarajan ylitys). Kytkenta silmukkaan tehdaan myohemmin omassa PR:ssa; tama moduuli ei muuta silmukkaa.

Viestilistan rakenne (silmukka.py): viestit ovat {"role": ..., "content": ...} -olioita. Tyokalun tulos on
"user"-viesti, jonka sisalto alkaa silmukan kehyksella "<<<DATA tunnus=" (`silmukka._kehys`). Kun nayttoportti on
paalla, kehysta edeltaa silmukan alkurivi "askel N, tulosteen rivit [loki: N:rivi]:" ja tulosteen rivit on
numeroitu ("1| ..."). Alkurivi kelpaa vain, jos sen askelnumerot ovat samat ja kehys alkaa heti seuraavalta
rivilta. Kehyksen jalkeen voi tulla suunnitelman tila, joka jaa tiivistyksessa pois. Tulosta edeltava
"assistant"-viesti sisaltaa mallin tyokalulohkon [[TYOKALU {...}]], josta komento luetaan (`protokolla.jasenna`).

Suojatut viestit eivat koskaan putoa pois eivatka tiivisty:
  * jarjestelmaviesti: rooli "system";
  * koneprofiili ja suunnitelma: "user"- tai "system"-viesti, jonka sisalto alkaa merkinnalla
    SUOJA_KONEPROFIILI ("[KONEPROFIILI]") tai SUOJA_SUUNNITELMA ("[SUUNNITELMA]"). Kytkenta lisaa ne omina
    viesteinaan talla merkinnalla. Merkinta tunnistetaan vain viestin alusta. Tyokalun tulos alkaa aina
    DATA-kehyksella tai silmukan alkurivilla, joten kohteen tuloste ei voi vaarentaa itseaan suojatuksi.
Tiivistys koskee vain tyokalutuloksia: muut viestit (tehtava, mallin vastaukset) kopioidaan sellaisinaan.

Tiivistetty rivi on "user"-viesti samassa DATA-kehyksessa kuin alkuperainen tyokalutulos (oma `_kehys`, sama
muoto kuin `silmukka._kehys`, uusi satunnainen tunnus): kehyksen sisalla on yksi rivi, joka alkaa TIIVISTETTY.
Rooli ja kehys pysyvat samoina kuin tyokalutuloksella, joten komento-osaan kopioitu kohteen teksti nakyy mallille
datana eika kayttajan ohjeena (riippumaton tarkastus 5.12.2026, PR #536).
Tiivistetty rivi ei sisalla tulosteen tekstia. Siihen tulee vain:
  * askel: numero nayttoportin alkurivilta, jotta viite [loki: askel:rivi] on yha ymmarrettava. Ilman
    nayttoporttia viestissa ei ole askelnumeroa, joten kentta puuttuu;
  * komento: tyokalun nimi ja argumentit JSON-muodossa edeltavasta mallin vastauksesta, enintaan
    KOMENTO_MAX (200) merkkia;
  * paluukoodi ja aikaraja_ylittyi vain KOMENTOTYOKALU-kutsulle: sen tuloksen ensimmaiselta rivilta, jonka
    `aivo.komentoistunto.mallille` kirjoittaa ennen komennon tulostetta (OTSAKE_RE, koko rivin pitaa tasmata;
    muita riveja ei lueta). Muilla tyokaluilla (lue, kirjoita, ...) tulos on vapaata dataa, josta kohde voisi
    vaarentaa rivin, joten niille paluukoodi on "-".
Rajoite: komento on mallin argumentit (enintaan 200 merkkia). Jos malli on kopioinut aiemman tuloksen tekstia
argumenttiin (esim. kirjoita/sisalto), sita voi nakya rivilla; taman tuloksen omaa tulostetta rivilla ei ole.
Siksi rivi on aina DATA-kehyksen sisalla: kohde ei voi paattaa kehysta, koska tunnus on satunnainen.
Suojaus (`suojatut`) on erillinen varmistus: tiivistys koskee vain DATA-kehyksen tuloksia, ja suojattu viesti
ohitetaan aina ennen sita tarkistusta, jotta kytkenta voi myohemmin muuttaa tulosten tunnistusta rikkomatta
suojausta.
Jo tiivistetyt rivit eivat ole tyokalutuloksia (`on_tiivistetty`: koko sisalto on tasan kehys + yksi enintaan
TIIVISTETTY_MAX merkin TIIVISTETTY-rivi), joten toistuva tiivistys on idempotentti ja `tiivistetyt` laskee vain
uudet tiivistykset (suoritusrivin maarakentta "tiivistykset" varten). Kohde voi vaarentaa tallaisen muodon vain
yhden lyhyen rivin tulosteella, joka jaa silloin taydeksi mutta pysyy kehyksessa; se ei kasvata kontekstia.

Token-arvio kayttaa `aivo.kontekstiraja`n mallia (MERKKIA_PER_TOKEN, VIESTI_LISA, MARGINAALI); lukuja ei kopioida.
Moduuli annetaan parametrina `arviomalli` (kutsuja tekee `from aivo import kontekstiraja`), koska rakennevartija
test_agentti_tyokalut kieltaa aivo/agentti-moduuleja tuomasta muita aivo-moduuleja (A1072, A1101). Arviomalliksi
kelpaa olio, jolla on arvioi_tokenit(merkit), viestien_merkit(viestit) ja MARGINAALI.
Vain stdlib: ei tiedosto- eika verkko-I/O:ta, syotelistaa ei muuteta. Ainoa ei-deterministinen osa on kehyksen
satunnainen tunnus (secrets)."""
from __future__ import annotations

import json
import re
import secrets
from typing import NamedTuple

from . import protokolla

SUOJA_KONEPROFIILI = "[KONEPROFIILI]"
SUOJA_SUUNNITELMA = "[SUUNNITELMA]"
SUOJATUT = (SUOJA_KONEPROFIILI, SUOJA_SUUNNITELMA)
OLETUS_SAILYTA = 6
KOMENTO_MAX = 200
DATA_ALKU = "<<<DATA tunnus="        # silmukka._kehys
TIIVISTETTY = "[tiivistetty tulos]"
TIIVISTETTY_MAX = len(TIIVISTETTY) + KOMENTO_MAX + 64     # rivin enimmaispituus (muut kentat <= 64)
_TIIVISTETTY_RE = re.compile(r"<<<DATA tunnus=([0-9a-f]{16})>>>\n(%s[^\n]{0,%d})\n<<<LOPPU \1>>>"
                             % (re.escape(TIIVISTETTY), TIIVISTETTY_MAX - len(TIIVISTETTY)))

# aivo.komentoistunto.mallille: tuloksen ensimmainen rivi (sopimustesti: aivo/test_agentti_tulosikkuna_kontekstiraja)
OTSAKE_RE = re.compile(r"paluukoodi=(-?[0-9]{1,3}) kesto_ms=[0-9]{1,16} tavuja=[0-9]{1,16}( aikaraja_ylittyi)?")
# silmukka.aja: nayttoportin alkurivi ja heti sen jalkeen kehys
NAYTTO_RE = re.compile(r"askel ([0-9]{1,6}), tulosteen rivit \[loki: \1:rivi\]:\n(?=<<<DATA tunnus=[0-9a-f]{16}>>>\n)")
NUMERO_ALKU = "1| "                  # silmukka._numeroitu: tulosteen ensimmainen rivi nayttoportin kanssa
KOMENTOTYOKALU = "komento"           # protokolla.AJONIMET
_KAIKKI_NIMET = protokolla.NIMET + protokolla.VERKKONIMET + protokolla.AJONIMET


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


def _kehys(teksti):
    """Sama muoto kuin silmukka._kehys (ei tuoda: silmukka tuo tyokalut, jossa on I/O:ta)."""
    t = secrets.token_hex(8)
    return "<<<DATA tunnus=%s>>>\n%s\n<<<LOPPU %s>>>" % (t, teksti, t)


def tiivistetty_rivi(viesti):
    """Kehyksen sisainen tiivistetty rivi, tai None jos viesti ei ole tiivistetty tulos."""
    if not isinstance(viesti, dict) or viesti.get("role") != "user":
        return None
    m = _TIIVISTETTY_RE.fullmatch(_sisalto(viesti))
    return m.group(2) if m else None


def on_tiivistetty(viesti) -> bool:
    return tiivistetty_rivi(viesti) is not None


def on_tyokalutulos(viesti) -> bool:
    if not isinstance(viesti, dict) or viesti.get("role") != "user" or on_tiivistetty(viesti):
        return False
    sisalto = _sisalto(viesti)
    return sisalto.startswith(DATA_ALKU) or NAYTTO_RE.match(sisalto) is not None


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


def _askel_ja_rivi(sisalto):
    """(askelnumero tai None, tuloksen ensimmainen rivi). Nayttoportin viestista poistetaan rivinumero "1| "."""
    m = NAYTTO_RE.match(sisalto)
    rivit = sisalto[m.end() if m else 0:].split("\n", 2)     # rivi 0 on kehyksen alku
    rivi = rivit[1] if len(rivit) > 1 else ""
    if m is None:
        return None, rivi
    return m.group(1), (rivi[len(NUMERO_ALKU):] if rivi.startswith(NUMERO_ALKU) else "")


def _tiivista_yksi(tulos, edellinen) -> dict:
    kutsu = _kutsu(edellinen)
    askel, eka = _askel_ja_rivi(_sisalto(tulos))
    m = OTSAKE_RE.fullmatch(eka) if kutsu is not None and kutsu.nimi == KOMENTOTYOKALU else None
    rivi = "%s%s komento: %s | paluukoodi: %s%s" % (
        TIIVISTETTY, " askel: %s |" % askel if askel else "", _komento(kutsu), m.group(1) if m else "-",
        " | aikaraja_ylittyi" if m and m.group(2) else "")
    return {"role": "user", "content": _kehys(rivi)}     # sama rooli ja kehys kuin tyokalutuloksella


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
