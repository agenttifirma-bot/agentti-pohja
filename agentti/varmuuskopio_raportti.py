"""Yon varmuuskopion tila raporttiin: lukee isannan viemaan tilatiedoston (isanta/varmuuskopio_tila.py) ja tekee siita yhteenvedon.

Puuttuva, virheellinen tai yli 30 h vanha tila on aina "ei tietoa", ei koskaan ok. Tulokseen kootaan vain tunnetut, tarkistetut
kentat (luvut ja kiinteat sanat), joten lahdetiedoston muu sisalto ei paady docs-repoon.
"""
import json
import time
from pathlib import Path

LAHDE = "varmuuskopio-tila.json"
KOHDE = "varmuuskopio.json"
MAX_IKA_H = 30
TULEVA_SALLITTU_S = 600
LEVY_RAJA = 90
MAX_KOKO = 20_000
DRIVE_SANAT = ("ok", "puutteita", "kesken", "ei tietoa")


def _luku(x, ala, yla):
    if isinstance(x, bool) or not isinstance(x, int) or not ala <= x <= yla:
        raise ValueError("luku")
    return x


def _ct_lista(x):
    if not isinstance(x, list) or len(x) > 500:
        raise ValueError("lista")
    return sorted({_luku(ct, 1, 999_999_999) for ct in x})


def jasenna(data):
    """Palauttaa vain tunnetut kentat tai nostaa ValueErrorin."""
    if not isinstance(data, dict) or data.get("versio") != 1 or not isinstance(data.get("drive"), dict):
        raise ValueError("muoto")
    d = data["drive"]
    if d.get("tulos") not in DRIVE_SANAT:
        raise ValueError("drive")
    t = {
        "aika": _luku(data.get("aika"), 0, 2 ** 33),
        "kontteja": _luku(data.get("kontteja"), 1, 500),
        "onnistuneet": _luku(data.get("onnistuneet"), 0, 500),
        "epaonnistuneet": _ct_lista(data.get("epaonnistuneet")),
        "drive": {"tulos": d["tulos"],
                  "siirretty": None if d.get("siirretty") is None else _luku(d["siirretty"], 0, 500),
                  "puuttuvat": _ct_lista(d.get("puuttuvat"))},
        "levy_prosentti": None if data.get("levy_prosentti") is None else _luku(data["levy_prosentti"], 0, 100),
    }
    # Ristiriitainen tiedosto ei saa nayttaa onnistumiselta.
    if t["onnistuneet"] + len(t["epaonnistuneet"]) != t["kontteja"]:
        raise ValueError("summa")
    if t["drive"]["tulos"] == "ok" and (t["drive"]["puuttuvat"] or t["drive"]["siirretty"] != t["onnistuneet"]):
        raise ValueError("drive-summa")
    return t


def _aika(s):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(s))


def _ct(lista):
    return ", ".join("CT%d" % x for x in lista)


def ei_tietoa(syy):
    return {"tila": "ei tietoa", "yhteenveto": "Varmuuskopio: EI TIETOA (%s)" % syy}


def raportti(polku, nyt=None):
    nyt = time.time() if nyt is None else nyt
    try:
        with open(polku, "rb") as f:
            raaka = f.read(MAX_KOKO + 1)
    except FileNotFoundError:
        return ei_tietoa("tilatiedosto puuttuu")
    except OSError:
        return ei_tietoa("tilatiedostoa ei voi lukea")
    try:
        if len(raaka) > MAX_KOKO:
            raise ValueError("koko")
        t = jasenna(json.loads(raaka.decode("utf-8")))
    except (ValueError, RecursionError):
        return ei_tietoa("tilatiedosto on virheellinen")
    ika = nyt - t["aika"]
    if ika < -TULEVA_SALLITTU_S:
        return ei_tietoa("tilan aikaleima on tulevaisuudessa")
    if ika > MAX_IKA_H * 3600:
        return ei_tietoa("tila on yli %d h vanha, viimeisin %s" % (MAX_IKA_H, _aika(t["aika"])))

    d, levy = t["drive"], t["levy_prosentti"]
    vzdump = "vzdump %d/%d" % (t["onnistuneet"], t["kontteja"])
    if t["epaonnistuneet"]:
        vzdump += " (puuttuu: %s)" % _ct(t["epaonnistuneet"])
    drive = "Drive " + d["tulos"]
    if d["siirretty"] is not None:
        drive += " %d/%d" % (d["siirretty"], t["onnistuneet"])
    if d["puuttuvat"]:
        drive += " (puuttuu: %s)" % _ct(d["puuttuvat"])
    levyteksti = "levy ei liitetty" if levy is None else "levy %d %%" % levy
    if levy is not None and levy >= LEVY_RAJA:
        levyteksti += " (l\u00e4hes t\u00e4ynn\u00e4)"
    if t["epaonnistuneet"] or d["tulos"] == "puutteita" or levy is None or levy >= LEVY_RAJA:
        tila = "virhe"
    elif d["tulos"] != "ok":
        tila = d["tulos"]  # kesken tai ei tietoa
    else:
        tila = "ok"
    tulos = {"tila": tila,
             "yhteenveto": "Varmuuskopio: %s, %s, %s, %s (tarkistettu %s)" % (tila.upper(), vzdump, drive, levyteksti, _aika(t["aika"])),
             "tarkistettu": _aika(t["aika"]),
             # Lukija pilvessa: taman jalkeen tieto on vanhentunut, vaikka peilaus olisi pysahtynyt.
             "voimassa_asti": _aika(t["aika"] + MAX_IKA_H * 3600)}
    tulos.update((k, t[k]) for k in ("kontteja", "onnistuneet", "epaonnistuneet", "drive", "levy_prosentti"))
    return tulos


def kirjoita(perus, kohde, nyt=None):
    teksti = json.dumps(raportti(Path(perus) / LAHDE, nyt), ensure_ascii=False, indent=2)
    (Path(kohde) / KOHDE).write_text(teksti + "\n", encoding="utf-8")
