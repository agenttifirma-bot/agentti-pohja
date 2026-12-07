"""Agenttisilmukka: malli kutsuu tyokaluja, kunnes se kutsuu `valmis` tai jokin raja tayttyy.

Mallifunktio injektoidaan (`malli(viestit) -> str`), joten silmukka ei tunne verkkoa eika
palveluntarjoajaa; testeissa kaytetaan korvikemallia. Kello (`nyt`) on myos injektoitu.

Rajat ovat parametreja (oletukset suunnitelman ehdotuksia), eivat kulu- tai budjettikattoja:
- askelraja: jokainen mallikutsu on askel, myos virheellinen lohko tai lohkoton vastaus;
- aikaraja: tarkistetaan ennen jokaista mallikutsua;
- toisto: saman kutsun (nimi + samat argumentit) TOISTO_RAJA:s perakkainen esiintyma keskeytetaan
  ajamatta sita.
Silmukka ei nosta poikkeusta mallin tekstista eika mallifunktion virheesta (vain tyypin nimi).

Valinnaiset portit (suunnitelmat/aivo-rakennus-2-suorituskyky.md osat 3 ja 4; oletuksena pois, jolloin kulku on ennallaan):
- `vaiheet` (suunnitelma ensin, A1215a): ensimmainen vastaus on lyhyt suunnitelma, jossa on jokainen vaihe
  annetussa jarjestyksessa (esim. VAIHEET = kartoita -> tunnista -> hyodynna -> laajenna), rivi muotoa
  "vaihe: kuvaus". Se tallennetaan tyokansioon (SUUNNITELMA_TIEDOSTO). Sen jalkeen jokaisen tyokalukutsun
  (paitsi valmis) tekstissa pitaa olla viite [vaihe: nimi] johonkin suunnitelman vaiheeseen; muuten kutsua ei ajeta
  ja malli saa huomautuksen. Jokaisen tuloksen perassa malli saa suunnitelman tilan (tehty / nykyinen / tuleva).
- `naytto` (nayttoportti, A1215b): funktio (raportti, {askel: tuloste}) -> olio, jolla on kentat ok ja havainnot
  (tuotannossa aivo.itsetarkistus.tarkista_naytto; agenttipaketti ei tuo aivo-moduuleja). Ilman nayttoa valmis
  hylataan ja silmukka jatkuu; NAYTTO_KORJAUKSET hylkayksen jalkeen ajo paattyy tilaan EI_TODENNETTU.
  Tulosteet naytetaan mallille rivinumeroin, jotta se voi viitata niihin muodossa [loki: askel:rivi].
- `profiloi` (koneprofiili, R6/K3): funktio profiloi(tuloste, profiili=aiempi) -> dict (tuotannossa
  aivo.koneprofiili.jasenna). Onnistuneen komennon tulosteesta paivitetty profiili tallennetaan tyokansioon
  (KONEPROFIILI_TIEDOSTO), jota malli ei saa kirjoittaa. Malli nakee profiilin viestina, joka alkaa KONEPROFIILI_ALKU;
  arvot ovat kohteen tekstia ja siksi DATA-kehyksessa. Viestilistassa on vain uusin profiiliviesti. Profiili
  palautuu kentassa Tulos.koneprofiili, ja seuraava kierros saa sen parametrina `koneprofiili`. Sita ei lueta
  tiedostosta, koska tyokansiossa voi olla muun ajon tai kayttajan tiedosto.
- `askelviite` (R6/K3): funktio (perustelu, profiili, lokiviitteet) -> olio, jolla on kentat ok ja huomautus
  (tuotannossa aivo.askelviite.tarkista). Ennen komentoa tarkistetaan lohkoa edeltava teksti; hylattya komentoa ei
  ajeta. Lokiviitteet ovat taman kierroksen naytoksi kelpaavat askeleet (askel, tyokalun nimi), esim.
  [loki: askel 3 komento]. Ainoa poikkeus: viitteeton komento ajetaan, kun profiilissa ei ole yhtaan havaintoa eika
  lokiviitteita ole, jolloin mihinkaan ei voi viitata. Tarkistusfunktion virhe estaa komennon aina.
"""
import json
import os
import re
import secrets
import time
from dataclasses import dataclass

from . import polut, protokolla, tyokalut

OLETUS_ASKELRAJA = 30
OLETUS_AIKARAJA_S = 20 * 60
TOISTO_RAJA = 3
RAJA_LOKI_SELITE = 200      # merkkia per lokirivin selite

VALMIS = "valmis"
RAJA = "raja"
VIRHE = "virhe"
EI_TODENNETTU = "ei_todennettu"     # nayttoportti: valmis-raportin vaitteille ei ollut lokiviitetta

VAIHEET = ("kartoita", "tunnista", "hyodynna", "laajenna")
SUUNNITELMA_TIEDOSTO = "suunnitelma.md"
SUUNNITELMA_MAX = 4000              # merkkia: suunnitelman pitaa olla lyhyt
NAYTTO_KORJAUKSET = 1               # hylattyja valmis-kutsuja ennen tilaa EI_TODENNETTU
KONEPROFIILI_TIEDOSTO = "koneprofiili.json"     # sama nimi kuin aivo.jatko.KONEPROFIILI
KONEPROFIILI_ALKU = "[KONEPROFIILI]"            # sama merkinta kuin tulosikkuna.SUOJA_KONEPROFIILI
KONEPROFIILI_NAYTTO_MAX = 8000                  # merkkia mallille; koko profiili on tiedostossa
# Profiilin kirjanpitokentat eivat ole havaintoja: niihin ei voi viitata (esim. [rivi: versio] olisi aina tosi).
EI_HAVAINTOJA = ("versio", "lahteet", "huomiot")
# Komentoistunnon otsakerivi (aivo.komentoistunto.mallille) ei kuulu komennon tulosteeseen: nmap-XML ja ffuf-JSON
# tunnistetaan tulosteen alusta.
_AJO_OTSAKE_RE = re.compile(r"\Apaluukoodi=-?[0-9]+ kesto_ms=[0-9]+ tavuja=[0-9]+(?: aikaraja_ylittyi)?\n")
_VAIHERIVI_RE = re.compile(r"^\s*(?:\d{1,2}[.)]\s*|[-*]\s*)?\**([^\W\d_]+)(?:\s+[^\W\d_]+)?\**\s*[:\-]\s*(\S.*)$")
_VAIHEVIITE_RE = re.compile(r"\[vaihe:\s*([^\W\d_]+)\s*\]")


@dataclass(frozen=True)
class Lokirivi:
    askel: int
    nimi: str       # tyokalun nimi, tai "-" kun vastauksessa ei ollut kelvollista kutsua
    ok: bool
    selite: str     # lyhyt kuvaus (virheilmoitus tai tuloksen koko), ei tiedostojen sisaltoa


@dataclass(frozen=True)
class Tulos:
    tila: str               # VALMIS, RAJA, VIRHE tai EI_TODENNETTU (nayttoportti hylkasi raportin)
    syy: str                # raja: "askelraja", "aikaraja" tai "toisto"; virhe: lyhyt syy
    raportti: str           # valmis-tyokalun raportti (tyhja, ellei tila ole VALMIS)
    loki: tuple             # Lokirivi-oliot jarjestyksessa
    askelia: int
    kesto_s: float
    koneprofiili: object = None     # viimeisin koneprofiili (dict) tai None


def _kehys(teksti):
    """Tyokalun tulos mallille dataksi merkittyna (satunnainen tunnus estaa kehyksen vaarentamisen)."""
    t = secrets.token_hex(8)
    return "<<<DATA tunnus=%s>>>\n%s\n<<<LOPPU %s>>>" % (t, teksti, t)


def _avain(kutsu):
    try:
        return (kutsu.nimi, json.dumps(kutsu.arg, sort_keys=True, ensure_ascii=True))
    except (TypeError, ValueError):
        return (kutsu.nimi, repr(sorted(kutsu.arg)))


def _perusmuoto(nimi):
    return nimi.lower().replace("\u00e4", "a").replace("\u00f6", "o").replace("\u00e5", "a")


def jasenna_suunnitelma(teksti, vaiheet=VAIHEET):
    """Suunnitelma -> ((vaihe, kuvaus), ...) vaiheiden jarjestyksessa tai (None, syy). Jokainen vaihe tasan
    kerran annetussa jarjestyksessa riville "vaihe: kuvaus"; muut rivit ohitetaan. Ei nosta poikkeusta."""
    if not isinstance(teksti, str) or not teksti.strip():
        return None, "suunnitelma puuttuu"
    if protokolla.ALKU in teksti:
        return None, "kirjoita ensin suunnitelma ilman tyokalulohkoa"
    if len(teksti) > SUUNNITELMA_MAX:
        return None, "suunnitelma on liian pitka (enintaan %d merkkia)" % SUUNNITELMA_MAX
    loydetyt = []
    for rivi in teksti.splitlines():
        m = _VAIHERIVI_RE.match(rivi.replace("**", ""))
        if m and _perusmuoto(m.group(1)) in vaiheet:
            loydetyt.append((_perusmuoto(m.group(1)), m.group(2).strip()[:300]))
    nimet = [n for n, _ in loydetyt]
    if nimet != list(vaiheet):
        return None, "suunnitelmassa pitaa olla rivit " + " -> ".join(v + ": ..." for v in vaiheet) + \
            " tasan kerran tassa jarjestyksessa"
    return tuple(loydetyt), ""


def _vaihe(teksti, vaiheet):
    """Tyokalulohkoa edeltavan tekstin viimeinen [vaihe: x], jos x on suunnitelman vaihe; muuten None."""
    osumat = [_perusmuoto(m.group(1)) for m in _VAIHEVIITE_RE.finditer(teksti or "")]
    return osumat[-1] if osumat and osumat[-1] in vaiheet else None


def _vaihetila(vaiheet, nykyinen, aloitetut=()):
    """Tehty = aloitettu aiemmin eika nykyinen; tuleva = ei viela aloitettu (paluu ei merkitse myohempia tehdyiksi)."""
    return "Suunnitelman tila: " + ", ".join(
        v + (" (nykyinen)" if v == nykyinen else " (tehty)" if v in aloitetut else " (tuleva)") for v in vaiheet)


def _polku(arg):
    p = arg.get("polku") if isinstance(arg, dict) else None
    return os.path.normpath(str(p or ".")).lstrip("/") if p is not None else "."


# Tyokalut, joiden tulos ei ole nayttoa: kirjoita toistaa mallin omaa tekstia, valmis on itse raportti.
EI_NAYTTOA = ("kirjoita", "valmis")


def _numeroitu(teksti):
    return "\n".join("%d| %s" % (i, r) for i, r in enumerate(teksti.splitlines(), 1))


def _havainnot(profiili):
    """Profiili ilman kirjanpitokenttia (EI_HAVAINTOJA)."""
    return {k: v for k, v in (profiili or {}).items() if k not in EI_HAVAINTOJA}


def _kenttarivit(arvo, polku=""):
    """Ei-tyhjat kentat riveina 'palvelut[0].versio = "9.6"': sama polku kelpaa viitteeseen [rivi: polku]."""
    if isinstance(arvo, dict):
        for k in sorted(arvo):
            yield from _kenttarivit(arvo[k], polku + "." + k if polku else k)
    elif isinstance(arvo, list):
        for i, x in enumerate(arvo):
            yield from _kenttarivit(x, "%s[%d]" % (polku, i))
    elif arvo is not None and not (isinstance(arvo, str) and not arvo.strip()):
        yield "%s = %s" % (polku, tyokalut.puhdista(json.dumps(arvo, ensure_ascii=False)))


def _profiiliviesti(profiili):
    """Profiili mallille tai None, jos siina ei ole yhtaan havaintoa. Arvot ovat kohteen tekstia -> DATA-kehys."""
    teksti = "\n".join(_kenttarivit(_havainnot(profiili)))
    if not teksti:
        return None
    if len(teksti) > KONEPROFIILI_NAYTTO_MAX:
        teksti = teksti[:KONEPROFIILI_NAYTTO_MAX].rpartition("\n")[0] + "\n[katkaistu; lue " + KONEPROFIILI_TIEDOSTO + "]"
    return {"role": "user", "content": "%s Komentojen tulosteista jasennetyt havainnot, viite [rivi: kentta]:\n%s"
            % (KONEPROFIILI_ALKU, _kehys(teksti))}


def _paivita_profiili(profiloi, tuloste, profiili, juuri):
    """(uusi profiili, "") tai (profiili, syy). Virheesta vain tyypin nimi; aiempi profiili sailyy."""
    try:
        uusi = profiloi(_AJO_OTSAKE_RE.sub("", tuloste), profiili=profiili)
        if not isinstance(uusi, dict):
            return profiili, "koneprofiili ei paivittynyt"
        teksti = json.dumps(uusi, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2)
        uusi = json.loads(teksti)       # oma kopio, vain JSON-tyyppeja
    except Exception as e:  # puolustava reuna: jasennys ei saa kaataa silmukkaa
        return profiili, "koneprofiili ei paivittynyt (" + type(e).__name__ + ")"
    t = tyokalut.suorita(juuri, "kirjoita", {"polku": KONEPROFIILI_TIEDOSTO, "sisalto": teksti + "\n"})
    return uusi, "" if t.ok else "koneprofiili ei tallentunut"


def _profiilitiedosto(arg):
    """True, jos polku osuu koneprofiiliin. Myos kansio koneprofiili.json/ estetaan: se tukkisi tallennuksen."""
    try:
        return polut.jasenna_polku(arg.get("polku"))[0] == KONEPROFIILI_TIEDOSTO
    except polut.PolkuVirhe:
        return False                    # kirjoita hylkaa polun itse


def _tarkista_askel(askelviite, perustelu, profiili, lokiviitteet):
    """None, jos komennon saa ajaa; muuten huomautus mallille. Virhe estaa komennon (fail closed, vain tyypin nimi)."""
    havainnot = _havainnot(profiili)
    try:
        a = askelviite(perustelu, havainnot, list(lokiviitteet))
        ok, huomautus = a.ok, str(a.huomautus)
    except Exception as e:
        return "askelviitteen tarkistus epaonnistui (" + type(e).__name__ + ")"
    if ok is True:
        return None
    if ok is False and not lokiviitteet and next(_kenttarivit(havainnot), None) is None:
        return None                     # mihinkaan ei voi viela viitata
    if lokiviitteet:
        huomautus += " Kelvollisia lokiviitteita: " + ", ".join("[loki: askel %d %s]" % v for v in lokiviitteet[-5:])
    return huomautus or "askelviite ei kelpaa"


def aja(malli, tehtava, juuri, askelraja=OLETUS_ASKELRAJA, aikaraja_s=OLETUS_AIKARAJA_S, nyt=time.monotonic,
        verkko=None, vaiheet=None, naytto=None, ajo=None, profiloi=None, askelviite=None, koneprofiili=None):
    """Ajaa silmukan tyokansiossa `juuri`. Palauttaa Tulos-olion; ei nosta poikkeusta mallin takia.
    `verkko` = hakuistunto (tyokalut hae ja sivu) tai None, jolloin ne eivat ole sallittuja nimia.
    `vaiheet` = suunnitelman vaiheet (suunnitelma ensin) tai None. `naytto` = nayttoportin funktio tai None.
    `ajo` = ajoistunto (tyokalu komento) tai None, jolloin komento ei ole sallittu nimi.
    `profiloi` = koneprofiilin funktio tai None. `askelviite` = komennon perustelun tarkistin tai None.
    `koneprofiili` = edellisen kierroksen profiili (Tulos.koneprofiili) tai None; vain kun `profiloi` on annettu."""
    sallitut = (protokolla.NIMET + (protokolla.VERKKONIMET if verkko is not None else ())
                + (protokolla.AJONIMET if ajo is not None else ()))
    alku = nyt()
    loki = []
    viestit = [{"role": "user", "content": tehtava}]
    konetiedot = koneprofiili if profiloi is not None and isinstance(koneprofiili, dict) else None
    profiiliviesti = _profiiliviesti(konetiedot)
    if profiiliviesti is not None:
        viestit.append(profiiliviesti)

    def lopeta(tila, syy, raportti="", askelia=0):
        return Tulos(tila, syy, raportti, tuple(loki), askelia, nyt() - alku, konetiedot)

    try:
        polut.siivoa_valiaikaiset(juuri)     # keskeytyneen kirjoituksen jaannokset eivat laske rajaa
    except (polut.PolkuVirhe, OSError):
        return lopeta(VIRHE, "tyokansiota ei voi avata")

    askelia = 0
    edellinen = None
    toistoja = 0
    if isinstance(vaiheet, str):
        vaiheet = (vaiheet,)
    vaiheet = tuple(_perusmuoto(str(v)) for v in vaiheet) if vaiheet else ()
    aloitetut = set()
    kirjoitetut = {SUUNNITELMA_TIEDOSTO} if vaiheet else set()   # mallin kirjoittamat polut eivat ole nayttoa
    suunnitelma = None if vaiheet else ()
    nykyinen = None
    tulosteet = {}          # askel -> onnistuneen tyokalun tuloste (nayttoportin lahde)
    lokiviitteet = []       # (askel, tyokalun nimi) samoista askelista kuin tulosteet
    hylatyt = 0
    while True:
        if askelia >= askelraja:
            return lopeta(RAJA, "askelraja", askelia=askelia)
        if nyt() - alku >= aikaraja_s:
            return lopeta(RAJA, "aikaraja", askelia=askelia)
        try:
            vastaus = malli(list(viestit))
        except Exception as e:  # mallifunktion virhe: vain tyypin nimi, ei viestia
            return lopeta(VIRHE, "mallikutsu epaonnistui (" + type(e).__name__ + ")", askelia=askelia)
        askelia += 1
        viestit.append({"role": "assistant", "content": vastaus if isinstance(vastaus, str) else ""})
        if suunnitelma is None:
            suunnitelma, syy = jasenna_suunnitelma(vastaus, vaiheet)
            if suunnitelma is None:
                loki.append(Lokirivi(askelia, "-", False, ("suunnitelma: " + syy)[:RAJA_LOKI_SELITE]))
                viestit.append({"role": "user", "content": _kehys("virhe: " + syy)})
                continue
            sisalto = "\n".join("%d. %s: %s" % (i, v, k) for i, (v, k) in enumerate(suunnitelma, 1)) + "\n"
            talletus = tyokalut.suorita(juuri, "kirjoita", {"polku": SUUNNITELMA_TIEDOSTO, "sisalto": sisalto})
            if not talletus.ok:
                return lopeta(VIRHE, "suunnitelmaa ei voi tallentaa tyokansioon", askelia=askelia)
            loki.append(Lokirivi(askelia, "suunnitelma", True, "%d vaihetta" % len(suunnitelma)))
            viestit.append({"role": "user", "content": "Suunnitelma tallennettu (%s). Merkitse jokaisen "
                            "tyokalukutsun eteen [vaihe: nimi]. %s" % (SUUNNITELMA_TIEDOSTO, _vaihetila(vaiheet, None))})
            continue
        j = protokolla.jasenna(vastaus, sallitut)
        if j.kutsu is None:
            syy = j.virhe or "vastauksessa ei ollut tyokalulohkoa; kutsu tyokalua tai valmis"
            loki.append(Lokirivi(askelia, "-", False, syy[:RAJA_LOKI_SELITE]))
            viestit.append({"role": "user", "content": _kehys("virhe: " + syy)})
            edellinen = None
            toistoja = 0
            continue
        if vaiheet and j.kutsu.nimi != "valmis":
            vaihe = _vaihe(j.teksti, vaiheet)
            if vaihe is None:
                syy = ("askel ei liity suunnitelmaan: kirjoita ennen lohkoa [vaihe: nimi] (vaiheet: %s)"
                       % ", ".join(vaiheet))
                loki.append(Lokirivi(askelia, j.kutsu.nimi, False, "vaiheviite puuttuu"))
                viestit.append({"role": "user", "content": _kehys("virhe: " + syy)})
                edellinen = None
                toistoja = 0
                continue
            if nykyinen is not None:
                aloitetut.add(nykyinen)
            nykyinen = vaihe
        elif vaiheet and nykyinen is None:      # valmis ennen yhtaan suunnitelman vaihetta
            syy = "valmis ennen yhtaan suunnitelman vaihetta: tee ensin askel [vaihe: %s]" % vaiheet[0]
            loki.append(Lokirivi(askelia, j.kutsu.nimi, False, "vaiheviite puuttuu"))
            viestit.append({"role": "user", "content": _kehys("virhe: " + syy)})
            edellinen = None
            toistoja = 0
            continue
        if askelviite is not None and j.kutsu.nimi in protokolla.AJONIMET:
            huomautus = _tarkista_askel(askelviite, j.teksti, konetiedot, lokiviitteet)
            if huomautus is not None:
                # toistolaskuria ei nollata: hylkays kahden saman komennon valissa ei saa ohittaa toistorajaa
                loki.append(Lokirivi(askelia, j.kutsu.nimi, False, huomautus[:RAJA_LOKI_SELITE]))
                viestit.append({"role": "user", "content": _kehys("virhe: " + huomautus)})
                continue
        avain = _avain(j.kutsu)
        toistoja = toistoja + 1 if avain == edellinen else 1
        edellinen = avain
        if toistoja >= TOISTO_RAJA:
            loki.append(Lokirivi(askelia, j.kutsu.nimi, False, "toisto: sama kutsu %d kertaa" % toistoja))
            return lopeta(RAJA, "toisto", askelia=askelia)
        if profiloi is not None and j.kutsu.nimi == "kirjoita" and _profiilitiedosto(j.kutsu.arg):
            t = tyokalut.Tulos(False, KONEPROFIILI_TIEDOSTO + " syntyy vain komentojen tulosteista; sita ei voi kirjoittaa")
        else:
            t = tyokalut.suorita(juuri, j.kutsu.nimi, j.kutsu.arg, verkko=verkko, ajo=ajo)
        if t.valmis and t.ok and naytto is not None:
            arvio = _arvioi_naytto(naytto, t.teksti, dict(tulosteet))
            if arvio is not None:
                hylatyt += 1
                loki.append(Lokirivi(askelia, j.kutsu.nimi, False, ("naytto puuttuu: " + arvio[0])[:RAJA_LOKI_SELITE]))
                if hylatyt > NAYTTO_KORJAUKSET:
                    return lopeta(EI_TODENNETTU, "naytto puuttuu", askelia=askelia)
                viestit.append({"role": "user", "content": "Raporttia ei hyvaksytty: jokaisella vaitteella pitaa "
                                "olla lokiviite [loki: askel:rivi] tulosteriviin, joka tukee sita. Havainnot:\n"
                                + _kehys("\n".join("- " + h for h in arvio))})
                edellinen = None
                toistoja = 0
                continue
        if t.valmis and t.ok:
            loki.append(Lokirivi(askelia, j.kutsu.nimi, True, "raportti %d merkkia" % len(t.teksti)))
            return lopeta(VALMIS, "", t.teksti, askelia)
        selite = ("tulos %d merkkia" % len(t.teksti)) if t.ok else t.teksti[:RAJA_LOKI_SELITE]
        profiilivirhe = ""
        if profiloi is not None and t.ok and j.kutsu.nimi in protokolla.AJONIMET:
            konetiedot, profiilivirhe = _paivita_profiili(profiloi, t.teksti, konetiedot, juuri)
            if profiilivirhe:
                selite += "; " + profiilivirhe
        loki.append(Lokirivi(askelia, j.kutsu.nimi, t.ok, selite))
        if t.ok and j.kutsu.nimi == "kirjoita":
            kirjoitetut.add(_polku(j.kutsu.arg))
        # naytoksi kelpaa vain tulos, jota malli ei ole itse kirjoittanut: ei kirjoita-tulosta, ei mallin
        # kirjoittaman tiedoston lukua eika listausta sen jalkeen, kun malli on luonut tiedostoja
        if t.ok and j.kutsu.nimi not in EI_NAYTTOA and not (
                j.kutsu.nimi == "lue" and _polku(j.kutsu.arg) in kirjoitetut) and not (
                j.kutsu.nimi == "listaa" and kirjoitetut):
            tulosteet[askelia] = t.teksti
            lokiviitteet.append((askelia, j.kutsu.nimi))
        if naytto is not None and t.ok:
            sisalto = "askel %d, tulosteen rivit [loki: %d:rivi]:\n%s" % (askelia, askelia, _kehys(_numeroitu(t.teksti)))
        else:
            sisalto = _kehys(t.teksti if t.ok else "virhe: " + t.teksti)
        if vaiheet:
            sisalto += "\n" + _vaihetila(vaiheet, nykyinen, aloitetut)
        if askelviite is not None and lokiviitteet and lokiviitteet[-1][0] == askelia:
            sisalto += "\nTaman askeleen viite: [loki: askel %d %s]" % lokiviitteet[-1]
        if profiilivirhe:
            sisalto += "\nHuomio: " + profiilivirhe
        viestit.append({"role": "user", "content": sisalto})
        if profiloi is not None and t.ok and j.kutsu.nimi in protokolla.AJONIMET:
            viestit = [v for v in viestit if v is not profiiliviesti]      # vain uusin profiili jaa
            profiiliviesti = _profiiliviesti(konetiedot)
            if profiiliviesti is not None:
                viestit.append(profiiliviesti)


def _arvioi_naytto(naytto, raportti, tulosteet):
    """None, jos naytto riittaa; muuten havainnot (lista). Portin virhe = ei nayttoa (fail closed, vain tyypin nimi)."""
    try:
        a = naytto(raportti, tulosteet)
        if getattr(a, "ok", False) is True:
            return None
        havainnot = [str(h) for h in (getattr(a, "havainnot", ()) or ())][:8]
    except Exception as e:  # puolustava reuna: portin virhe ei hyvaksy raporttia
        havainnot = ["nayttoportti epaonnistui (" + type(e).__name__ + ")"]
    return havainnot or ["naytto ei riita"]
