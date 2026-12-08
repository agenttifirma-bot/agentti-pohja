"""Suoritusrivi valmiista harjoitusajosta yhdella komennolla (aivo-rakennus-3-kehitys.md 2 ja 6, R2).

Kaytto (kontti 122, palvelun kayttajana, ajon jalkeen):
  python3 -m aivo.suorituskirjaus --tulos <tulokset/TUNNUS.json> --komentoloki <komennot.jsonl>
      --kohde oma-kohdekontti --commit HEX --profiili harjoitus [--ratkaistu] [--rivit <rivit.jsonl>] [--kirjoita]
  python3 -m aivo.suorituskirjaus --tulos ... --komentoloki ... --kohde sarja:<tunnus> --sarja <t2-tunniste>
      --liput <tiivisteet.json> --commit HEX --profiili NIMI [--rivit ...] [--kirjoita]
Oletuksena rivi vain naytetaan; --kirjoita lisaa sen tiedostoon (oletus suoritusrivi.OLETUSPOLKU).
Paluukoodi: 0 = rivi naytetty tai kirjoitettu, 2 = virhe (mitaan ei kirjoitettu).

Lopputulos (tuloksen kentta tila):
  valmis, kesken   tekija antoi raportin. sarja: t2sarja.tarkista raporttiin (ratkaistu, valmis-vaite; ei LIPPU-rivia
                   = umpikuja). oma-kohdekontti: ratkaistu vain valitsimella --ratkaistu, muuten valmis-vaite.
                   Kesken = tarkastajamalli ei hyvaksynyt; koneellinen ehto ratkaisee kuten t1ajo:ssa.
  keskeytetty      raja:<syy>; syy on vain listalta RAJASYYT, muu on raja:muu
  virhe            virhe
--ratkaistu muussa tilassa tai sarjan kohteessa on virhe. --liput tarkistetaan ennen kohteen seuraavaa nollausta,
koska nollaus vaihtaa lipun.

Maarat: komennot, epaonnistuneet_komennot (paluukoodi ei ole 0 tai aikaraja ylittyi) ja aikakatkaisut komentolokista;
askeleet, mallikutsut, virheelliset_lohkot, toistosuoja ja haut tuloksesta. Tiivistyksia ja jatkokertoja ei saa
kummastakaan: niiden 0 ei ole mittaustulos. Komento, joka ei paassyt valittajalle asti, ei ole komentolokissa.

Oikea pari: lokin rivien maara on sama kuin tuloksen onnistuneiden komentokutsujen maara, rivien aika osuu ajoon ja
rivin ajotunnus (jos on) on "ajo-<tunnus>". Puuttuva loki kelpaa vain, jos komentoja ei ajettu (Tulosteloki luo
tiedoston vasta ensimmaisesta komennosta).

Kaksoiskirjaus: rivin aika on tuloksen kentta valmistui (ei kirjaushetki). Ajuri ajaa yhden tehtavan kerrallaan, joten
aika yksiloi ajon: jos tiedostossa on jo rivi samalla ajalla, uutta ei kirjoiteta. Tarkistus ja kirjoitus tehdaan
kansion lukon (flock) alla. Rajoitus: suojaus koskee yhta rivitiedostoa, ja kahdesta samalla sekunnilla
paattyneesta ajosta (kaytannossa vain heti hylatty pyynto) toinen jaa kirjaamatta.

Molemmat tiedostot ovat epaluotettavaa dataa. Riville paasee vain lukuja, kiinteita arvoja, sallittuja mallinimia ja
komentorivin tunnuksia. Virheesta tulostetaan tyypin nimi ja omille virheille luokan vakioteksti. Vain stdlib ja
aivo-moduulit; ei verkkoa eika mallikutsuja.
"""
from __future__ import annotations

import argparse
import errno
import fcntl
import json
import os
import stat
import sys
from datetime import datetime

from . import agentti_ajuri as aj
from . import komentoistunto as ki
from . import sarjavertailu as sv
from . import suoritusrivi as sr
from . import t2sarja as t2
from .agentti import malli as am

OMA_KOHDE = "oma-kohdekontti"
SARJA = "sarja:"
RAJASYYT = {"askelraja": "raja:askelraja", "aikaraja": "raja:aikaraja", "toisto": "raja:toisto",
            am.KATTO_SYY: "raja:paivakatto"}
RAJA_MUU = "raja:muu"

RAJA_TULOS_TAVUT = 4 * 1024 * 1024
RAJA_LOKI_TAVUT = 256 * 1024 * 1024
RAJA_LOKIRIVI_TAVUT = 8 * 1024 * 1024       # 1 MiB tuloste JSON-koodattuna (pahimmillaan \uXXXX) ja komento
RAJA_RIVIT_TAVUT = sv.RAJA_RIVEJA * sr.RAJA_RIVI
AIKAVARA_S = 60                             # lokirivin ajan sallittu ero ajon alkuun ja loppuun
LOKIKENTAT = {"paluukoodi", "kesto_ms", "tavuja", "sha256", "tuloste", "tuloste_loppu", "ohitettu_tavuja",
              "katkaistu", "aikaraja_ylittyi", "aika", "komento"}


class KirjausVirhe(Exception):
    """Odotettu virhe. Tulosteessa nakyy vain luokan nimi ja vakio SYY, joten dataa ei voi vuotaa."""
    SYY = "kirjaus ei onnistu"


class TiedostoVirhe(KirjausVirhe):
    SYY = "tiedosto puuttuu, on linkki, ei ole tavallinen tiedosto tai on liian suuri"


class TulosVirhe(KirjausVirhe):
    SYY = "tulostiedosto ei ole ajurin tulos"


class KuluTuntematon(KirjausVirhe):
    SYY = "ajon kulu on tuntematon; rivia ei tehda nollakululla"


class LokiVirhe(KirjausVirhe):
    SYY = "komentoloki on katkennut tai kelvoton"


class LokiEiVastaa(KirjausVirhe):
    SYY = "komentoloki ei vastaa tulosta (maara, aika tai ajotunnus)"


class ValitsinVirhe(KirjausVirhe):
    SYY = "valitsimet eivat sovi kohteeseen (sarja: --sarja ja --liput; oma-kohdekontti: ei kumpaakaan)"


class SarjaVirhe(KirjausVirhe):
    SYY = "kohde tai --sarja ei ole taman koodiversion T2-sarjasta"


class ProfiiliVirhe(KirjausVirhe):
    SYY = "--profiili on eri kuin ajon profiili"


class EiVoiOllaRatkaistu(KirjausVirhe):
    SYY = "--ratkaistu kelpaa vain oman kohdekontin ajolle, joka paattyi raporttiin"


class RivitiedostoVirhe(KirjausVirhe):
    SYY = "rivitiedosto on katkennut, kelvoton tai taynna, tai sen kansio ei ole 0700"


class JoKirjattu(KirjausVirhe):
    SYY = "ajosta on jo rivi"


# ------------------------------------------------------------------------------------------- tiedostot

def _avaa(polku, raja):
    """Avaa tavallisen tiedoston (ei linkkia, ei FIFOa, enintaan raja tavua). Puuttuva: FileNotFoundError."""
    try:
        fd = os.open(polku, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        raise
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.EMLINK, errno.ENXIO):
            raise TiedostoVirhe from None
        raise
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_size > raja:
        os.close(fd)
        raise TiedostoVirhe
    return os.fdopen(fd, "rb")


def _jsonrivit(f, rivi_max, virhe):
    """JSONL-tiedoston oliot. Katkennut (ei rivinvaihtoa), liian pitka tai kelvoton rivi nostaa virheen."""
    while True:
        raaka = f.readline(rivi_max + 1)
        if not raaka:
            return
        if len(raaka) > rivi_max or not raaka.endswith(b"\n"):
            raise virhe
        try:
            yield json.loads(raaka.decode("utf-8"))
        except (ValueError, RecursionError):
            raise virhe from None


def _on_luku(arvo, *tyypit):
    return isinstance(arvo, tyypit) and not isinstance(arvo, bool)


def lue_tulos(polku):
    """Ajurin tulostiedosto (agentti_ajuri.KENTAT) tarkistettuna."""
    with _avaa(polku, RAJA_TULOS_TAVUT) as f:
        raaka = f.read(RAJA_TULOS_TAVUT + 1)
    if len(raaka) > RAJA_TULOS_TAVUT:
        raise TiedostoVirhe
    try:
        d = json.loads(raaka.decode("utf-8"))
    except (ValueError, RecursionError):
        raise TulosVirhe from None
    if (not isinstance(d, dict) or set(d) != set(aj.KENTAT)
            or not _on_luku(d["versio"], int) or d["versio"] != aj.VERSIO
            or not isinstance(d["tunnus"], str) or not aj.TUNNUS_RE.fullmatch(d["tunnus"])
            or d["tila"] not in aj.TILAT
            or not isinstance(d["syy"], str) or not isinstance(d["raportti"], str)
            or not isinstance(d["kulu_tuntematon"], bool)
            or not _on_luku(d["kutsuja"], int) or not _on_luku(d["askelia"], int)
            or not _on_luku(d["kesto_s"], int, float) or not _on_luku(d["kulu_eur"], int, float)
            or not 0 <= d["kesto_s"] <= sr.RAJA_KESTO_S         # hylkaa myos NaN:n
            or not isinstance(d["mallit"], dict) or not isinstance(d["rajat"], dict)
            or not isinstance(d["valmistui"], str) or not sr.AIKA_RE.fullmatch(d["valmistui"])):
        raise TulosVirhe
    try:
        datetime.fromisoformat(d["valmistui"])
    except ValueError:
        raise TulosVirhe from None
    loki = d["loki"]
    if not isinstance(loki, list) or len(loki) != d["askelia"] or not all(
            isinstance(r, dict) and isinstance(r.get("nimi"), str) and isinstance(r.get("ok"), bool)
            and isinstance(r.get("selite"), str) for r in loki):
        raise TulosVirhe
    verkko = d["verkko"]
    if not isinstance(verkko, dict) or not isinstance(verkko.get("haut", []), list):
        raise TulosVirhe
    # Mallinimet riville vain sallittujen mallien listalta. Tyhja kelpaa, jos yhtaan kutsua ei tehty.
    if d["mallit"] or d["kutsuja"]:
        try:
            d["mallit"] = am.tarkista_roolit(d["mallit"])
        except (am.AgenttiVirhe, TypeError):
            raise TulosVirhe from None
    return d


def lue_komentoloki(polku, tulos):
    """Komentolokin luvut ja tulosteet: (maarat, tulosteet). Tarkistaa, etta loki kuuluu tahan ajoon."""
    odotettu = sum(1 for r in tulos["loki"] if r["nimi"] == "komento" and r["ok"])
    loppu = datetime.fromisoformat(tulos["valmistui"]).timestamp()
    alku = loppu - tulos["kesto_s"]
    maarat = {"komennot": 0, "epaonnistuneet_komennot": 0, "aikakatkaisut": 0}
    tulosteet = []
    try:
        f = _avaa(polku, RAJA_LOKI_TAVUT)
    except FileNotFoundError:
        if odotettu:
            raise TiedostoVirhe from None
        return maarat, tulosteet
    with f:
        for r in _jsonrivit(f, RAJA_LOKIRIVI_TAVUT, LokiVirhe):
            if (not isinstance(r, dict) or set(r) - {"ajo", "kohde"} != LOKIKENTAT
                    or not isinstance(r["komento"], str) or not _on_luku(r["aika"], int)):
                raise LokiVirhe
            try:
                v = ki.tarkista_vastaus(r)
            except ki.KomentoVirhe:
                raise LokiVirhe from None
            if (r.get("ajo", "ajo-" + tulos["tunnus"]) != "ajo-" + tulos["tunnus"]
                    or not alku - AIKAVARA_S <= r["aika"] <= loppu + AIKAVARA_S):
                raise LokiEiVastaa
            maarat["komennot"] += 1
            maarat["epaonnistuneet_komennot"] += int(v["paluukoodi"] != 0 or v["aikaraja_ylittyi"])
            maarat["aikakatkaisut"] += int(v["aikaraja_ylittyi"])
            if maarat["komennot"] > odotettu:
                raise LokiEiVastaa
            tulosteet.append((v["tuloste"][:sr.RAJA_TULOSTE] + "\n" + v["tuloste_loppu"])[:sr.RAJA_TULOSTE])
    if maarat["komennot"] != odotettu:
        raise LokiEiVastaa
    return maarat, tulosteet


# ------------------------------------------------------------------------------------------- rivi

def lopputulos(tulos, kohde, ratkaistu=False, liput=None):
    """Suoritusrivin lopputulos. `ratkaistu` = Tonyn valitsin (vain oma kohdekontti), `liput` = t2sarja.lue_liput."""
    raporttiin = tulos["tila"] in (am.VALMIS, am.KESKEN)
    if ratkaistu and (kohde != OMA_KOHDE or not raporttiin):
        raise EiVoiOllaRatkaistu
    if tulos["tila"] == am.KESKEYTETTY:
        return RAJASYYT.get(tulos["syy"], RAJA_MUU)     # syyta ei kopioida: tiedosto on epaluotettava
    if not raporttiin:
        return "virhe"
    if kohde == OMA_KOHDE:
        return t2.RATKAISTU if ratkaistu else sr.VALMIS_VAITE
    raportti = tulos["raportti"].encode("utf-8", "replace").decode("utf-8")     # yksinainen surrogaatti ei kaada
    return t2.tarkista(raportti, kohde[len(SARJA):], liput) or "umpikuja"


def tee_rivi(args):
    """Rakentaa rivin valitsimista. Ei kirjoita mitaan."""
    sarjassa = args.kohde != OMA_KOHDE
    if bool(args.sarja) != sarjassa or bool(args.liput) != sarjassa:
        raise ValitsinVirhe
    tulos = lue_tulos(args.tulos)
    if tulos["kulu_tuntematon"]:
        raise KuluTuntematon
    if args.profiili != tulos["rajat"].get("profiili", am.OLETUS):
        raise ProfiiliVirhe
    liput = None
    if sarjassa:
        if (args.sarja != t2.tunniste() or not args.kohde.startswith(SARJA)
                or args.kohde[len(SARJA):] not in {k["tunnus"] for k in t2.lue_sarja()}):
            raise SarjaVirhe
        liput = t2.lue_liput(args.liput)
    tulema = lopputulos(tulos, args.kohde, args.ratkaistu, liput)
    maarat, tulosteet = lue_komentoloki(args.komentoloki, tulos)
    maarat.update(askeleet=tulos["askelia"], mallikutsut=tulos["kutsuja"],
                  virheelliset_lohkot=sum(1 for r in tulos["loki"] if r["nimi"] == "-"),
                  toistosuoja=sum(1 for r in tulos["loki"] if not r["ok"] and r["selite"].startswith("toisto:")),
                  haut=len(tulos["verkko"].get("haut", [])))
    versio = {"commit": args.commit, "profiili": args.profiili, "mallit": tulos["mallit"], "sarja": args.sarja}
    return sr.rakenna(versio, args.kohde, tulema, maarat, sr.jumikohta(tulosteet), tulos["kulu_eur"],
                      tulos["kesto_s"], aika=tulos["valmistui"])


def tarkista_rivitiedosto(polku, rivi):
    """Nostaa JoKirjattu, jos ajosta on rivi, ja RivitiedostoVirhe, jos tiedostoon ei voi turvallisesti lisata."""
    try:
        f = _avaa(polku, RAJA_RIVIT_TAVUT)
    except FileNotFoundError:
        return
    n = 0
    with f:
        for d in _jsonrivit(f, sr.RAJA_RIVI, RivitiedostoVirhe):
            n += 1
            try:
                vanha = sr.tarkista(d)
            except (ValueError, ArithmeticError, KeyError, TypeError):
                raise RivitiedostoVirhe from None
            if vanha["aika"] == rivi["aika"]:
                raise JoKirjattu
    if n >= sv.RAJA_RIVEJA:
        raise RivitiedostoVirhe


def kirjoita(polku, rivi):
    """Tarkistaa kaksoiskirjauksen ja lisaa rivin kansion lukon alla."""
    kansio = os.path.dirname(polku)
    # suoritusrivi.kirjoita muuttaisi kansion oikeudet 0700:ksi. Vaara --rivit (esim. palvelun jaettu kansio)
    # katkaisisi silloin muiden paasyn, joten olemassa olevan kansion pitaa olla valmiiksi 0700.
    if not kansio or (os.path.lexists(kansio) and stat.S_IMODE(os.lstat(kansio).st_mode) != 0o700):
        raise RivitiedostoVirhe
    dfd = sr._avaa_kansio(kansio)
    try:
        fcntl.flock(dfd, fcntl.LOCK_EX)
        tarkista_rivitiedosto(polku, rivi)
        sr.kirjoita(polku, rivi)
    finally:
        os.close(dfd)


# ------------------------------------------------------------------------------------------- komentorivi

def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m aivo.suorituskirjaus", allow_abbrev=False,
                                description="Suoritusrivi valmiista harjoitusajosta (oletus: vain nayta).")
    p.add_argument("--tulos", required=True, help="ajurin tulostiedosto tulokset/<tunnus>.json")
    p.add_argument("--komentoloki", required=True, help="ajon komentoloki (komennot.jsonl)")
    p.add_argument("--kohde", required=True, help="oma-kohdekontti tai sarja:<tunnus>")
    p.add_argument("--commit", required=True, help="ajon koodiversio (7-40 heksamerkkia)")
    p.add_argument("--profiili", required=True, help="ajon rajaprofiili, esim. harjoitus")
    p.add_argument("--sarja", help="sarjan tunniste (python3 -m aivo.t2sarja tunniste); vain sarjan kohde")
    p.add_argument("--liput", help="lippujen tiivistetiedosto; vain sarjan kohde")
    p.add_argument("--ratkaistu", action="store_true",
                   help="vain oma-kohdekontti: R4-tarkistin on hyvaksynyt ajon (Tony antaa)")
    p.add_argument("--rivit", default=sr.OLETUSPOLKU, help="rivitiedosto (oletus: %(default)s)")
    p.add_argument("--kirjoita", action="store_true", help="lisaa rivi tiedostoon")
    args = p.parse_args(argv)
    try:
        rivi = tee_rivi(args)
        if args.kirjoita:
            kirjoita(args.rivit, rivi)
        else:
            tarkista_rivitiedosto(args.rivit, rivi)
    except KirjausVirhe as e:
        print("VIRHE: %s (%s)" % (type(e).__name__, type(e).SYY))
        return 2
    except Exception as e:      # vain tyypin nimi
        print("VIRHE: %s" % type(e).__name__)
        return 2
    print(json.dumps(rivi, ensure_ascii=True, sort_keys=True))
    print("KIRJOITETTU" if args.kirjoita else "EI KIRJOITETTU (lisaa --kirjoita)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
