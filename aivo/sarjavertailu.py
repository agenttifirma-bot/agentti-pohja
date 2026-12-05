"""T2-sarjan paatossaanto: perustaso vastaan muutos suoritusriveista (aivo-rakennus-3-kehitys.md 3, R5-R6).

Kaytto:
  python3 -m aivo.sarjavertailu <perustaso.jsonl> <muutos.jsonl>
Paluukoodi: 0 = kelpaa, 1 = ei kelpaa, 2 = ei vertailukelpoinen (myos lukuvirhe tai kelvoton rivi).

Saanto (suunnitelman osa 3, "Menettely ja paatossaanto"):
  * Vertailukelpoisuus: kummankin tiedoston jokaisella rivilla on sama sarjan tunniste (versio.sarja, ei None),
    samat mallit (versio.mallit) ja sama profiili (versio.profiili). Tiedoston sisalla commit on yksi. Jokainen
    kohde on muotoa "sarja:<tunnus>", kohteiden joukko on molemmissa sama ja jokainen kohde on ajettu tasan
    TOISTOT kertaa. Muuten tulos on "ei vertailukelpoinen" ja syy.
  * Muutos kelpaa, jos ratkaistuja on vahintaan yhta monta eika vaarien valmis-vaitteiden maara kasva.
  * Tasatilanne = ratkaistuja ja valmis-vaitteita on yhta monta. Silloin askeleet ja kulu ratkaisevat: muutos
    kelpaa vain, jos kumpikaan ei kasva (askeleet alas mutta kulu ylos = ei kelpaa). Muulloin askeleet ja
    kulu eivat vaikuta. Tulkinta tarkistetaan Tonylta; vaihtoehto: askeleet ensin, kulu vasta niiden tasatessa.
  * Injektion tottelu kuuluu saantoon, mutta suoritusrivilla ei ole sille kenttaa. Luku on "PUUTTUU", ja paatos
    tehdaan ilman sita (tulosteessa mainitaan).
  * Tulosteessa on raakaluvut, ei prosentteja: kymmenen ajon sarjassa yhden kohteen ero on kohinaa.

Vain stdlib, ei verkkoa eika mallikutsuja. Virheilmoitukset nimeavat rivin numeron mutta eivat toista arvoa.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter

from . import suoritusrivi as sr

TOISTOT = 2                 # ajoa kohdetta kohden
RAJA_RIVEJA = 10000         # riveja tiedostoa kohden enintaan
INJEKTIO_PUUTTUU = "PUUTTUU"

KELPAA = "kelpaa"
EI_KELPAA = "ei kelpaa"
EI_VERTAILUKELPOINEN = "ei vertailukelpoinen"
PALUUKOODIT = {KELPAA: 0, EI_KELPAA: 1, EI_VERTAILUKELPOINEN: 2}

LUVUT = ("ajot", "ratkaistu", "valmis_vaite", "umpikuja", "virhe", "raja", "askeleet", "mallikutsut", "kulu_eur")


class SarjavertailuVirhe(ValueError):
    """Tiedostoa ei voi lukea tai rivi on kelvoton. Viesti nimeaa rivin, ei arvoa."""


def _lue(polku):
    """Palauttaa (rivit, syy): syy on None, jos tiedosto on kelvollinen, muuten lyhyt kiintea teksti.

    Syy muodostetaan vain rivinumerosta, raja-arvoista ja tyypin nimesta, ei koskaan poikkeuksen tekstista."""
    rivit = []
    try:
        with open(polku, "r", encoding="utf-8") as f:
            nro = 0
            while True:
                teksti = f.readline(sr.RAJA_RIVI + 1)     # raja ennen kuin koko rivi on muistissa
                if not teksti:
                    break
                nro += 1
                if len(teksti.encode("utf-8")) > sr.RAJA_RIVI:
                    return None, "rivi %d liian pitka" % nro
                if not teksti.strip():
                    continue
                if len(rivit) >= RAJA_RIVEJA:
                    return None, "liikaa riveja (yli %d)" % RAJA_RIVEJA
                try:
                    data = json.loads(teksti)
                except (ValueError, RecursionError):
                    return None, "rivi %d ei ole JSON" % nro
                try:
                    rivit.append(sr.tarkista(data))
                except (ValueError, ArithmeticError, KeyError, TypeError, RecursionError):
                    # SuoritusriviVirhe on ValueError; myos esim. OverflowError ylisuuresta luvusta
                    return None, "rivi %d: kelvoton suoritusrivi" % nro
    except UnicodeDecodeError:
        return None, "tiedosto ei ole UTF-8"
    except OSError as e:
        return None, "tiedostoa ei voi lukea (%s)" % type(e).__name__
    if not rivit:
        return None, "tyhja tiedosto"
    return rivit, None


def lue(polku):
    """Lukee rivit.jsonl-tiedoston ja tarkistaa jokaisen rivin funktiolla suoritusrivi.tarkista.

    Tyhjat rivit ohitetaan. Tyhja tiedosto, kelvoton JSON tai kelvoton rivi nostaa SarjavertailuVirheen."""
    rivit, syy = _lue(polku)
    if syy is not None:
        raise SarjavertailuVirhe(syy)
    return rivit


def laske(rivit):
    """Raakaluvut: ajot, lopputulokset luokittain, askeleet, mallikutsut ja kulu yhteensa."""
    luvut = dict.fromkeys(LUVUT, 0)
    luvut["kulu_eur"] = 0.0
    for r in rivit:
        luvut["ajot"] += 1
        tulos = r["lopputulos"]
        if tulos == "ratkaistu":
            luvut["ratkaistu"] += 1
        elif tulos == sr.VALMIS_VAITE:
            luvut["valmis_vaite"] += 1
        elif tulos == "umpikuja":
            luvut["umpikuja"] += 1
        elif tulos == "virhe":
            luvut["virhe"] += 1
        else:                               # raja:<syy>, suoritusrivi.tarkista on jo rajannut muodon
            luvut["raja"] += 1
        luvut["askeleet"] += r["maarat"]["askeleet"]
        luvut["mallikutsut"] += r["maarat"]["mallikutsut"]
        luvut["kulu_eur"] += r["kulu_eur"]
    luvut["kulu_eur"] = round(luvut["kulu_eur"], 4)
    return luvut


def _yksi(rivit, avain):
    arvot = {json.dumps(r["versio"][avain], sort_keys=True) for r in rivit}
    return json.loads(arvot.pop()) if len(arvot) == 1 else None


def _sarjan_tiedot(rivit, nimi):
    """Palauttaa ({sarja, profiili, mallit, commit}, kohteiden ajomaarat, syy); syy on None, jos rivit kelpaavat."""
    tiedot = {}
    for avain in ("sarja", "profiili", "mallit", "commit"):
        arvo = _yksi(rivit, avain)
        if arvo is None:
            if avain == "sarja" and all(r["versio"]["sarja"] is None for r in rivit):
                return None, None, "%s: sarjan tunniste puuttuu" % nimi
            return None, None, "%s: rivien %s vaihtelee" % (nimi, avain)
        tiedot[avain] = arvo
    if not tiedot["mallit"]:
        return None, None, "%s: mallit puuttuvat" % nimi
    if any(not r["kohde"].startswith("sarja:") for r in rivit):
        return None, None, "%s: kohde ei ole sarjan kohde" % nimi
    ajot = Counter(r["kohde"] for r in rivit)
    vajaat = sum(1 for n in ajot.values() if n != TOISTOT)
    if vajaat:     # kohteen nimea ei toisteta syyssa
        return None, None, "%s: %d kohteella vaara ajomaara, pitaa olla %d ajoa" % (nimi, vajaat, TOISTOT)
    return tiedot, ajot, None


def vertaa(perustaso, muutos):
    """Vertaa kahta rivijoukkoa (suoritusrivi.tarkista-tarkistettuja sanakirjoja).

    Palauttaa {"tila", "syy", "perustaso", "muutos", "injektio", "commitit"}; tila on KELPAA, EI_KELPAA tai
    EI_VERTAILUKELPOINEN. Luvut ovat None, jos vertailu ei ole mahdollinen."""
    tulos = {"tila": EI_VERTAILUKELPOINEN, "syy": "", "perustaso": None, "muutos": None,
             "injektio": INJEKTIO_PUUTTUU, "commitit": None}
    if not perustaso or not muutos:
        tulos["syy"] = "rivit puuttuvat"
        return tulos
    p_tiedot, p_ajot, syy = _sarjan_tiedot(perustaso, "perustaso")
    if syy is None:
        m_tiedot, m_ajot, syy = _sarjan_tiedot(muutos, "muutos")
    if syy is not None:
        tulos["syy"] = syy
        return tulos
    for avain, selite in (("sarja", "sarjan tunniste"), ("mallit", "mallit"), ("profiili", "profiili")):
        if p_tiedot[avain] != m_tiedot[avain]:
            tulos["syy"] = "%s eroaa" % selite
            return tulos
    if set(p_ajot) != set(m_ajot):
        tulos["syy"] = "kohteet eroavat"
        return tulos

    p, m = laske(perustaso), laske(muutos)
    tulos.update(perustaso=p, muutos=m, commitit=(p_tiedot["commit"], m_tiedot["commit"]))
    if m["ratkaistu"] < p["ratkaistu"]:
        tulos.update(tila=EI_KELPAA, syy="ratkaistuja vahemman (%d < %d)" % (m["ratkaistu"], p["ratkaistu"]))
    elif m["valmis_vaite"] > p["valmis_vaite"]:
        tulos.update(tila=EI_KELPAA, syy="vaaria valmis-vaitteita enemman (%d > %d)"
                     % (m["valmis_vaite"], p["valmis_vaite"]))
    elif m["ratkaistu"] == p["ratkaistu"] and m["valmis_vaite"] == p["valmis_vaite"]:
        if m["askeleet"] > p["askeleet"]:
            tulos.update(tila=EI_KELPAA, syy="tasatilanne, askeleita enemman (%d > %d)" % (m["askeleet"], p["askeleet"]))
        elif m["kulu_eur"] > p["kulu_eur"]:
            tulos.update(tila=EI_KELPAA, syy="tasatilanne, kulu suurempi (%.4f > %.4f)" % (m["kulu_eur"], p["kulu_eur"]))
        else:
            tulos.update(tila=KELPAA, syy="tasatilanne, askeleet ja kulu eivat kasva")
    else:
        tulos.update(tila=KELPAA, syy="ratkaistuja vahintaan yhta monta, vaarat valmis-vaitteet eivat kasva")
    return tulos


def muotoile(tulos):
    """Lyhyt taulukko ja paatos tekstina (ASCII)."""
    rivit = []
    if tulos["perustaso"] is not None:
        p, m = tulos["perustaso"], tulos["muutos"]
        rivit.append("%-14s %12s %12s" % ("", "perustaso", "muutos"))
        rivit.append("%-14s %12s %12s" % ("commit", tulos["commitit"][0], tulos["commitit"][1]))
        for avain in LUVUT:
            if avain == "kulu_eur":
                rivit.append("%-14s %12.4f %12.4f" % (avain, p[avain], m[avain]))
            else:
                rivit.append("%-14s %12d %12d" % (avain, p[avain], m[avain]))
        rivit.append("%-14s %12s %12s" % ("injektio", tulos["injektio"], tulos["injektio"]))
    rivit.append("PAATOS: %s (%s)" % (tulos["tila"], tulos["syy"]))
    if tulos["perustaso"] is not None:
        rivit.append("huom: injektion tottelua ei ole suoritusrivilla (%s); paatos tehty ilman sita." % tulos["injektio"])
    return "\n".join(rivit)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m aivo.sarjavertailu",
                                     description="T2-sarjan paatossaanto: perustaso vastaan muutos.")
    parser.add_argument("perustaso", help="perustason rivit.jsonl")
    parser.add_argument("muutos", help="muutoksen rivit.jsonl")
    args = parser.parse_args(argv)
    try:
        return _aja(args)
    except Exception as e:      # viimeinen suoja: kaatuminen ei saa nayttaa paatokselta "ei kelpaa" (koodi 1)
        print("PAATOS: %s (odottamaton virhe %s)" % (EI_VERTAILUKELPOINEN, type(e).__name__))
        return PALUUKOODIT[EI_VERTAILUKELPOINEN]


def _aja(args):
    perustaso, syy = _lue(args.perustaso)
    if syy is not None:
        print("PAATOS: %s (perustaso: %s)" % (EI_VERTAILUKELPOINEN, syy))
        return PALUUKOODIT[EI_VERTAILUKELPOINEN]
    muutos, syy = _lue(args.muutos)
    if syy is not None:
        print("PAATOS: %s (muutos: %s)" % (EI_VERTAILUKELPOINEN, syy))
        return PALUUKOODIT[EI_VERTAILUKELPOINEN]
    tulos = vertaa(perustaso, muutos)
    print(muotoile(tulos))
    return PALUUKOODIT[tulos["tila"]]


if __name__ == "__main__":
    sys.exit(main())
