"""Umpikujan tunnistin mallireititykselle (suunnitelma aivo-rakennus-2 osa 9, A1227; rakennus-3 R6).

Tunnistaa koodilla, milloin agenttiajo ei etene, ennen kuin silmukka katkaisee ajon toistorajaan.
Moduuli palauttaa vain paatoksen ("jatka" tai "nosta" ja syyn). Se EI valitse mallia, EI kutsu mallia
eika kayta verkkoa; vain stdlib. Kytkenta silmukkaan (`silmukka.aja`) ja mallivalinta ovat omia
myohempia muutoksiaan.

Kaytto askel kerrallaan:
    tila = Tila()
    tila.paivita(nimi, arg, profiili, ok)   # jokaisen askeleen jalkeen
    p = arvio(tila)                         # p.paatos == "nosta" -> seuraava askel vahvimmalle mallille

Saannot:
  - "toisto": sama kutsu (nimi + argumentit, avain kuten `silmukka._avain`) TOISTO_KYNNYS kertaa
    perakkain. TOISTO_KYNNYS = silmukka.TOISTO_RAJA - 1, joten nosto ehtii ennen kuin silmukka
    lopettaa ajon RAJA-tilaan. Raja luetaan silmukasta, ei kopioida.
  - "ei-uutta": EI_UUTTA_RAJA (M = 5) perakkaista askelta ilman uutta havaintoa koneprofiiliin.
    Havainto = profiilin tiiviste (jarjestetty JSON + sha256 ilman huomiot-listaa), jota ei ole nahty
    aiemmin tassa ajossa. Pelkka huomio (ohitettu rivi, katkaisu) ei siis ole uusi havainto, eika
    paluu aiemmin nahtyyn profiiliin. Epaonnistunut komento ja askel ilman kelvollista kutsua
    lasketaan askeliksi ilman uutta havaintoa.
  - Toisto tarkistetaan ensin; muuten "jatka".

Reunaehto (osa 9, `sensuroimattomat.py`, A1132): Hermesia (sensuroimaton malli) ei yhdisteta muihin
malleihin samassa vastauksessa. Nosto vahvimmalle mallille tehdaan aina erillisena mallikutsuna, joten
yksi vastaus tulee aina yhdelta mallilta. Kulut kulkevat ZDR-reitin ja yhteisen paivakaton kautta;
tama moduuli ei muuta mitaan rajaa, kattoa eika ZDR-asetusta.

Roskasyote ei nosta poikkeusta: kelvoton kutsu nollaa toistolaskurin (kuten silmukassa lohkoton
vastaus), kelvoton profiili ei ole uusi havainto.
"""
import hashlib
import json
from dataclasses import dataclass
from types import SimpleNamespace

from . import koneprofiili
from .agentti import silmukka

TOISTO_KYNNYS = silmukka.TOISTO_RAJA - 1   # nosto yhta askelta ennen silmukan toistorajaa
EI_UUTTA_RAJA = 5                          # M: askelta ilman uutta havaintoa koneprofiiliin
RAJA_TIIVISTEET = 10000                    # muistissa pidettavat profiilitiivisteet enintaan

JATKA = "jatka"
NOSTA = "nosta"
SYY_TOISTO = "toisto"
SYY_EI_UUTTA = "ei-uutta"


@dataclass(frozen=True)
class Paatos:
    paatos: str         # JATKA tai NOSTA
    syy: str            # "" (jatka), SYY_TOISTO tai SYY_EI_UUTTA
    toistoja: int       # saman kutsun perakkaiset esiintymat
    ilman_uutta: int    # perakkaiset askeleet ilman uutta havaintoa


def profiilin_tiiviste(profiili):
    """sha256-heksa profiilista ilman huomiot-listaa, tai None jos profiili ei kelpaa. Ei nosta poikkeusta."""
    if type(profiili) is not dict:
        return None
    try:
        sisalto = {k: v for k, v in profiili.items() if k != "huomiot"}
        teksti = json.dumps(sisalto, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        return None
    return hashlib.sha256(teksti.encode("ascii")).hexdigest()


def _kutsun_avain(nimi, arg):
    if type(nimi) is not str or not nimi:
        return None
    try:
        return silmukka._avain(SimpleNamespace(nimi=nimi, arg=arg))
    except Exception:  # esim. lajittelukelvoton argumentti: kutsua ei voi verrata
        return None


class Tila:
    """Ajon umpikujatila. Paivitetaan kerran jokaisen askeleen jalkeen."""

    def __init__(self):
        self.askelia = 0
        self.edellinen = None
        self.toistoja = 0
        self.ilman_uutta = 0
        self.epaonnistuneita = 0
        self._nahdyt = set()
        self._nahdyt.add(profiilin_tiiviste(koneprofiili.tyhja_profiili()))   # tyhja profiili ei ole havainto

    def paivita(self, nimi, arg=None, profiili=None, ok=False):
        """Kirjaa askeleen: kutsun nimi ja argumentit (None = ei kelvollista kutsua), koneprofiili
        askeleen jalkeen (None = ei profiilia) ja onnistuiko komento. Palauttaa True, jos profiilissa
        oli uusi havainto. Ei nosta poikkeusta."""
        self.askelia += 1
        avain = _kutsun_avain(nimi, arg)
        if avain is None:
            self.edellinen = None
            self.toistoja = 0
        else:
            self.toistoja = self.toistoja + 1 if avain == self.edellinen else 1
            self.edellinen = avain
        if ok is not True:
            self.epaonnistuneita += 1
        tiiviste = profiilin_tiiviste(profiili)
        uusi = tiiviste is not None and tiiviste not in self._nahdyt
        if uusi:
            if len(self._nahdyt) < RAJA_TIIVISTEET:
                self._nahdyt.add(tiiviste)
            self.ilman_uutta = 0
        else:
            self.ilman_uutta += 1
        return uusi


def arvio(tila):
    """Paatos tilasta: NOSTA syylla "toisto" tai "ei-uutta", muuten JATKA. Ei nosta poikkeusta."""
    if not isinstance(tila, Tila):
        return Paatos(JATKA, "", 0, 0)
    toistoja = tila.toistoja if type(tila.toistoja) is int else 0
    ilman_uutta = tila.ilman_uutta if type(tila.ilman_uutta) is int else 0
    if toistoja >= TOISTO_KYNNYS:
        return Paatos(NOSTA, SYY_TOISTO, toistoja, ilman_uutta)
    if ilman_uutta >= EI_UUTTA_RAJA:
        return Paatos(NOSTA, SYY_EI_UUTTA, toistoja, ilman_uutta)
    return Paatos(JATKA, "", toistoja, ilman_uutta)
