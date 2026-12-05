"""Silta tyokalukirjastosta agenttisilmukalle (suunnitelma aivo-rakennus-3-kehitys.md, R6 "kirjaston kytkenta").

Tama moduuli tekee kuitatun kirjaston (aivo.tyokalukirjasto.lataa) tyokaluista mallille naytettavan listan ja
ajaa niita samassa muodossa kuin sisaiset tyokalut (aivo.agentti.tyokalut.suorita): tulos on olio, jolla on
kentat ok, teksti ja valmis. Mikaan mallin antama arvo ei nosta poikkeusta silmukalle.

Tarkistukset koodilla ennen kuin malli nakee mitaan:
  * Nimet saavat etuliitteen ETULIITE ("k_"), joten kirjaston tyokalu ei voi peittaa sisaista tyokalua.
    Jos kirjaston nimi tai etuliitteellinen nimi on silti sisainen nimi, tyokalu jatetaan pois (myos ajosta).
  * Kuvausteksti puhdistetaan samalla periaatteella kuin tyokalut.puhdista (ohjausmerkit nakyviksi \\xNN), ja
    lisaksi rivinvaihto, sarkain, Unicoden rivinerottimet (Zl, Zp) ja muotoilumerkit (Cf, esim. bidi-ohjaus)
    muutetaan nakyviksi, jotta kuvaus ei voi lisata listaan omia rivejaan.
    Pituudelle (MAX_KUVAUS, MAX_KENTTA_KUVAUS, MAX_RIVI), kenttien maaralle (MAX_KENTAT) ja tyokalujen maaralle
    (MAX_TYOKALUT) on vakiot.
  * Syote tarkistetaan tyokalukirjasto.tarkista_syote:lla (polut realpathilla tyokansion sisaan) ja ajo tehdaan
    tyokalukirjasto.aja:lla oletusaikarajalla. Tulos lyhennetaan sisaisen lue-tyokalun rajaan (RAJA_TULOS).
  * Virheesta palautetaan vain tyypin nimi tai maarittelysta koottu kiintea viesti, ei koskaan poikkeuksen
    tekstia (myoskaan lataajan Hylatty-viestia) eika tyokalun dataa.

Miksi kytkenta silmukkaan puuttuu: silmukka (aivo/agentti/silmukka.py) on muuttumassa PR #531:ssa, ja
suunnitelman ehto on, etta kirjaston tyokalut tulevat oletukseksi vasta, kun T1-vertailu ei nayta heikennysta.
Silta annetaan silmukalle myohemmin parametrina (aivo/agentti-kansion moduulit eivat saa tuoda muita
aivo-moduuleja, ks. test_agentti_tyokalut.RakenneTesti).

Oikeudet eivat tule sillasta: varsinainen raja on systemd-yksikko (S1: oma kayttaja, PrivateNetwork=yes,
ks. systemd/aivo-tyokalu-ajo.service.mall). Silta ei muuta yhtaan raja-, aikaraja- tai kuittausasetusta.
Vain vakiokirjasto ja aivo.tyokalukirjasto; ei verkkoa eika mallikutsuja.
"""

import json
import os
import re
import unicodedata
from dataclasses import dataclass

from aivo import tyokalukirjasto

ETULIITE = "k_"
# Sama joukko kuin aivo.agentti.tyokalut.TYOKALUT ja VERKKOTYOKALUT (testi tarkistaa).
SISAISET_NIMET = frozenset(("lue", "kirjoita", "listaa", "valmis", "hae", "sivu"))
MAX_TYOKALUT = 20             # mallille naytettavien kirjastotyokalujen enimmaismaara
MAX_KUVAUS = 300              # tyokalun kuvaus, merkkia
MAX_KENTTA_KUVAUS = 120       # syotekentan kuvaus, merkkia
MAX_KENTAT = 10               # naytettavia syotekenttia per tyokalu
MAX_RIVI = 1500               # yhden tyokalun listarivi, merkkia
MAX_VIESTI = 200              # virheviestin kenttaluettelo mallille, merkkia
RAJA_TULOS = 64 * 1024        # tavua; sama kuin aivo.agentti.tyokalut.RAJA_LUKU (testi tarkistaa)
_TYYPPI = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,60}")


@dataclass(frozen=True)
class Tulos:
    """Sama muoto kuin aivo.agentti.tyokalut.Tulos (testi tarkistaa kentat)."""
    ok: bool
    teksti: str
    valmis: bool = False


_NAKYVIKSI = frozenset(("Cc", "Cf", "Zl", "Zp", "Cs"))


def _merkki(c):
    o = ord(c)
    if unicodedata.category(c) not in _NAKYVIKSI:
        return c
    return "\\x%02x" % o if o < 0x100 else "\\u%04x" % o if o < 0x10000 else "\\U%08x" % o


def puhdista(teksti):
    """Kuten tyokalut.puhdista, mutta myos rivinvaihto, sarkain, Unicoden rivinerottimet ja muotoilumerkit
    nakyviksi: tulos on aina yksi rivi (str.splitlines ei jaa sita)."""
    return "".join(_merkki(c) for c in teksti)


def _lyhenna(teksti, raja):
    """Puhdistaa ja lyhentaa enintaan `raja` merkkiin katkaisematta nakyvaksi tehtya merkkia kesken."""
    ulos, pituus = [], 0
    for c in teksti:
        m = _merkki(c)
        if pituus + len(m) > raja - 3:
            return "".join(ulos) + "..."
        ulos.append(m)
        pituus += len(m)
    return "".join(ulos)


def sallitut(kirjasto, sisaiset=SISAISET_NIMET):
    """Palauttaa {etuliitteellinen nimi: Tyokalu}. Tormaykset sisaisiin nimiin jatetaan pois; enintaan
    MAX_TYOKALUT nimijarjestyksessa. Kelvoton kirjasto -> tyhja."""
    if not isinstance(kirjasto, tyokalukirjasto.Kirjasto) or not isinstance(kirjasto.tyokalut, dict):
        return {}
    tulos = {}
    for nimi in sorted(n for n in kirjasto.tyokalut if isinstance(n, str)):
        tyokalu = kirjasto.tyokalut[nimi]
        julkinen = ETULIITE + nimi
        if (not isinstance(tyokalu, tyokalukirjasto.Tyokalu) or tyokalu.nimi != nimi
                or not tyokalukirjasto.NIMI.fullmatch(nimi) or nimi in sisaiset or julkinen in sisaiset):
            continue
        if len(tulos) >= MAX_TYOKALUT:
            break
        tulos[julkinen] = tyokalu
    return tulos


def _kentta(nimi, kuvaus):
    if not isinstance(kuvaus, dict):
        return None
    tyyppi = kuvaus.get("tyyppi")
    if not tyokalukirjasto.NIMI.fullmatch(str(nimi)) or tyyppi not in tyokalukirjasto.SYOTETYYPIT:
        return None
    osa = "%s: %s%s" % (nimi, tyyppi, ", pakollinen" if kuvaus.get("pakollinen") is True else "")
    selitys = kuvaus.get("kuvaus")
    if isinstance(selitys, str) and selitys.strip():
        osa += " = " + _lyhenna(selitys.strip(), MAX_KENTTA_KUVAUS)
    return osa


def _kentat_lyhyesti(tyokalu):
    return ", ".join("%s: %s" % (k, m.get("tyyppi")) for k, m in sorted(tyokalu.syotteet.items())
                     if isinstance(m, dict)) or "(ei syotteita)"


def kuvaukset(kirjasto, sisaiset=SISAISET_NIMET):
    """Mallille naytettava tyokalulista: yksi rivi per tyokalu, muoto
    `k_nimi(kentta: tyyppi[, pakollinen] = kuvaus; ...): kuvaus`. Ei nosta poikkeusta."""
    try:
        rivit = []
        for julkinen, tyokalu in sallitut(kirjasto, sisaiset).items():
            syotteet = tyokalu.syotteet if isinstance(tyokalu.syotteet, dict) else {}
            kentat = [k for k in (_kentta(n, syotteet[n]) for n in sorted(syotteet, key=str)) if k]
            if len(kentat) > MAX_KENTAT:
                kentat = kentat[:MAX_KENTAT] + ["[%d kenttaa pois]" % (len(kentat) - MAX_KENTAT)]
            kuvaus = tyokalu.kuvaus if isinstance(tyokalu.kuvaus, str) else ""
            rivi = "%s(%s): %s" % (julkinen, "; ".join(kentat), _lyhenna(kuvaus.strip(), MAX_KUVAUS))
            rivit.append(rivi if len(rivi) <= MAX_RIVI else rivi[:MAX_RIVI - 3] + "...")
        return "\n".join(rivit) if rivit else "(ei kirjastotyokaluja)"
    except Exception:  # kuvauslista ei saa kaataa silmukan rakentamista
        return "(ei kirjastotyokaluja)"


def _tuloksen_teksti(arvo):
    teksti = puhdista(json.dumps(arvo, ensure_ascii=False, sort_keys=True))
    data = teksti.encode("utf-8")
    if len(data) <= RAJA_TULOS:
        return teksti
    merkinta = "\n[katkaistu, %d tavua]" % len(data)          # merkinta mahtuu rajan sisaan
    return data[:RAJA_TULOS - len(merkinta)].decode("utf-8", "ignore") + merkinta


def suorita(kirjasto, nimi, arg, tyokansio, tuloskansio, sisaiset=SISAISET_NIMET):
    """Ajaa kirjastotyokalun `nimi` (etuliitteellinen). Palauttaa Tulos-olion; ei koskaan nosta poikkeusta.
    Tulostiedosto jaa tuloskansioon (tyokalukirjasto.aja kirjoittaa sen 0600)."""
    try:
        tyokalu = sallitut(kirjasto, sisaiset).get(nimi) if isinstance(nimi, str) else None
        if tyokalu is None:
            return Tulos(False, "tuntematon tyokalu")
        if not isinstance(arg, dict):
            return Tulos(False, "arg pitaa olla JSON-olio")
        puuttuvat = sorted(k for k, m in tyokalu.syotteet.items()
                           if isinstance(m, dict) and m.get("pakollinen") is True and k not in arg)
        if puuttuvat:
            return Tulos(False, "hylatty: pakollinen syote puuttuu: " + _lyhenna(", ".join(puuttuvat), MAX_VIESTI))
        if set(arg) - set(tyokalu.syotteet):
            return Tulos(False, "hylatty: tuntematon syotekentta")
        # Lataajan viestia (str(e)) ei vieda mallille (test_aivo_poikkeusteksti); viesti muodostetaan maarittelysta.
        try:
            tyokalukirjasto.tarkista_syote(tyokalu, arg, os.path.realpath(tyokansio))
        except tyokalukirjasto.Hylatty:
            return Tulos(False, "hylatty: syote ei kelpaa (polku-tyyppisen syotteen pitaa olla tyokansion sisalla, "
                                "luku-tyyppisen luku); odotetut: " + _lyhenna(_kentat_lyhyesti(tyokalu), MAX_VIESTI))
        try:
            tila, polku = tyokalukirjasto.aja(tyokalu, arg, tyokansio, tuloskansio)
        except tyokalukirjasto.Hylatty:
            return Tulos(False, "hylatty: ajo ei kaynnistynyt (tyokansio tai tuloskansio ei kelpaa)")
        with open(polku, encoding="utf-8") as f:
            sisalto = json.load(f)
        if tila == "ok" and isinstance(sisalto, dict) and sisalto.get("tila") == "ok":
            return Tulos(True, _tuloksen_teksti(sisalto.get("tulos")))
        tyyppi = sisalto.get("tyyppi") if isinstance(sisalto, dict) else None
        if not isinstance(tyyppi, str) or not _TYYPPI.fullmatch(tyyppi):
            tyyppi = "tuntematon"
        return Tulos(False, "tyokalu epaonnistui (" + tyyppi + ")")
    except Exception as e:  # vain tyypin nimi (viesti voi sisaltaa polkuja tai dataa)
        return Tulos(False, "sisainen virhe (" + type(e).__name__ + ")")
