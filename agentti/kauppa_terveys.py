"""Kauppatiimin LLM-ajon terveys pilvi-Claudelle docs-repoon (claude-jono/laatu/kauppa-terveys.md).

Isanta kopioi kauppadatan joka aamu kansioon /var/lib/claude-jono/kauppa (kauppa-vienti.sh). claude-jonon kaista 1 lukee
kopion ja julkaisee tiedoston samalla polulla kuin Telegram-kopion: ei uutta tunnusta eika uutta verkkoyhteytta.

Tiedostoon paatyy VAIN: datapaiva, rivimaarat, kaksi kylla/ei-tietoa ja kopion aika. Ehdotuksen, hylkayssyyn ja mallin nimen
tekstia ei haeta kannasta lainkaan (kyselyt palauttavat vain lukuja), ja paivat jasennetaan ennen tulostusta.

Null-ehdotus ei aina ole vika (A1453): jos taulun paatos_syy mukaan datapaivan syy on kriitikko_hylkasi tai en_tieda,
LLM-ajo onnistui eika ratkaisua vain syntynyt. Syysta haetaan vain kylla/ei-tieto. Nolla LLM-kutsua on aina vika.

Sisalto riippuu vain datasta, ei ajohetkesta: enintaan yksi commit datakopiota kohti. Siksi tiedosto ei voi itse huomata,
etta kopiointi on pysahtynyt; tilarivi kertoo, mihin asti se on voimassa (kopion aika + VOIMASSA_H).
Vain stdlib.
"""
import sqlite3
import sys
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

DOCS_POLKU = "claude-jono/laatu/kauppa-terveys.md"
SALKUT = ("flash", "pro")
AIKATIEDOSTO = "PAIVITETTY"
# Vienti ajetaan ennen paivakeruuta, joten terveessa kopiossa uusin datapaiva on 2 paivaa kopion UTC-paivaa vanhempi
# (docs: claude-jono/kauppa/puuttuva-paiva-2026-11-15.md).
DATA_IKA_MAX = 2
VOIMASSA_H = 30            # kopio tehdaan kerran vuorokaudessa; 6 h varaa
LUKUYRITYKSIA = 3
_PAIVA_GLOB = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
# Kauppatiimin paiva.py: SYY_KRIITIKKO_HYLKASI ja SYY_EN_TIEDA.
NULL_OK_SYYT = ("kriitikko_hylkasi", "en_tieda")


def lue_kopioaika(hak):
    """Kopion aika (datetime aikavyohykkeella) tai None."""
    try:
        aika = datetime.fromisoformat((Path(hak) / AIKATIEDOSTO).read_text(encoding="ascii").strip())
        if aika.tzinfo is None:
            return None
        aika.astimezone(timezone.utc), aika + timedelta(hours=VOIMASSA_H)   # vuosi 1 tai 9999 -> OverflowError taalla, ei tulosteessa
        return aika
    except (OSError, ValueError, OverflowError):
        return None


def _syy_sallii_nullin(c, paiva):
    """True vain, jos paivan kirjattu syy on NULL_OK_SYYT. Vanhassa kannassa taulu puuttuu: null pysyy vikana."""
    try:
        return c.execute("SELECT COUNT(*) FROM paatos_syy WHERE paiva=? AND syy IN (?, ?)",
                         (paiva, *NULL_OK_SYYT)).fetchone()[0] > 0
    except sqlite3.Error:
        return False


def lue_salkku(polku):
    """Yhden salkun luvut. Datapaiva on uusin paiva kummasta tahansa taulusta: 5.-13.12.2026 paatos kirjattiin, vaikka
    kutsuja ei ollut, ja pelkka llm_kutsut olisi nayttanyt vanhaa tervetta paivaa. Virheesta vain tyyppi."""
    try:
        uri = Path(polku).resolve().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as c:
            paiva = c.execute("SELECT MAX(paiva) FROM (SELECT paiva FROM paatokset UNION ALL SELECT paiva FROM llm_kutsut) "
                              "WHERE paiva GLOB ?", (_PAIVA_GLOB,)).fetchone()[0]
            if paiva is None:
                return {"virhe": "ei datap\u00e4ivi\u00e4"}
            kutsut = c.execute("SELECT COUNT(*) FROM llm_kutsut WHERE paiva=?", (paiva,)).fetchone()[0]
            # Kauppakoodi tallentaa puuttuvan ehdotuksen JSON-tekstina 'null' (json.dumps(None)), ei SQL-nullina.
            paatokset, tyhja, hylatty = c.execute(
                "SELECT COUNT(*), COALESCE(MAX(ehdotus IS NULL OR LOWER(TRIM(ehdotus)) IN ('', 'null')), 0), "
                "COALESCE(MAX(COALESCE(hylatty, '') <> ''), 0) FROM paatokset WHERE paiva=?", (paiva,)).fetchone()
            syy_ok = _syy_sallii_nullin(c, paiva)
        return {"paiva": date.fromisoformat(paiva), "kutsut": kutsut, "paatokset": paatokset,
                "null": bool(tyhja), "hylatty": bool(hylatty),
                "syy_ok": syy_ok}
    except (sqlite3.Error, OSError, ValueError) as virhe:
        return {"virhe": f"kantaa ei voi lukea ({type(virhe).__name__})"}


def lue(hak, odota=time.sleep):
    """(kopioaika, {salkku: luvut}). Isanta vaihtaa koko kansion kesken luvun: luetaan uudelleen, jos aika muuttui tai puuttuu."""
    for yritys in range(LUKUYRITYKSIA):
        if yritys:
            odota(0.5)
        aika = lue_kopioaika(hak)
        salkut = {s: lue_salkku(Path(hak) / f"salkku_{s}.db") for s in SALKUT}
        if aika is not None and aika == lue_kopioaika(hak):
            break
    return aika, salkut


def viat(aika, salkut):
    """Lista vioista selkokielella; tyhja lista = OK."""
    loydot = [] if aika else ["kopion aikaleima puuttuu tai on virheellinen"]
    for nimi, d in salkut.items():
        if "virhe" in d:
            loydot.append(f"{nimi}: {d['virhe']}")
            continue
        if aika:
            ika = (aika.astimezone(timezone.utc).date() - d["paiva"]).days
            if ika > DATA_IKA_MAX:
                loydot.append(f"{nimi}: data on vanhentunut ({ika} p\u00e4iv\u00e4\u00e4 kopiota vanhempi, terveess\u00e4 kopiossa enint\u00e4\u00e4n {DATA_IKA_MAX})")
            elif ika < 0:
                loydot.append(f"{nimi}: datap\u00e4iv\u00e4 on kopion aikaa uudempi")
        if d["kutsut"] == 0:
            loydot.append(f"{nimi}: ei yht\u00e4\u00e4n LLM-kutsua")
        if d["paatokset"] == 0:
            loydot.append(f"{nimi}: p\u00e4\u00e4t\u00f6s puuttuu")
        elif d["null"] and not d["syy_ok"]:
            loydot.append(f"{nimi}: ehdotus on null")
    return loydot


def _pvm(p):
    return f"{p.day}.{p.month}.{p.year}"


def _klo(a):
    return f"{_pvm(a)} klo {a.hour}.{a.minute:02d}"


def _kylla(arvo):
    return "kyll\u00e4" if arvo else "ei"


def renderoi(aika, salkut):
    loydot = viat(aika, salkut)
    raja = _klo(aika + timedelta(hours=VOIMASSA_H)) if aika else None
    osat = [f"TILA: {'VIKA' if loydot else 'OK'}" + (f" (voimassa {raja} asti)" if raja else ""), "",
            "# Kauppatiimin LLM-ajon terveys", ""]
    if loydot:
        osat += ["Viat:", ""] + [f"- {v}" for v in loydot] + [""]
    osat += [f"Datakopio tehty: {_klo(aika) if aika else 'ei tiedossa'}", "",
             "| Salkku | Datap\u00e4iv\u00e4 | llm_kutsut | paatokset | Ehdotus null | P\u00e4\u00e4t\u00f6s hyl\u00e4tty |", "|---|---|---|---|---|---|"]
    for nimi, d in salkut.items():
        if "virhe" in d:
            osat.append(f"| {nimi} | \u2013 | \u2013 | \u2013 | \u2013 | \u2013 |")
        else:
            liput = (_kylla(d["null"]), _kylla(d["hylatty"])) if d["paatokset"] else ("\u2013", "\u2013")
            osat.append(f"| {nimi} | {_pvm(d['paiva'])} | {d['kutsut']} | {d['paatokset']} | {liput[0]} | {liput[1]} |")
    osat += ["", "Ajuri kirjoittaa t\u00e4m\u00e4n aamun datakopiosta, kun sis\u00e4lt\u00f6 muuttuu. "
             "Jos voimassaoloaika on ohi, kopiointi tai jono on pys\u00e4htynyt: tulkitse tila viaksi. "
             f"Terveess\u00e4 kopiossa datap\u00e4iv\u00e4 on {DATA_IKA_MAX} p\u00e4iv\u00e4\u00e4 kopion p\u00e4iv\u00e4\u00e4 vanhempi. "
             "Null-ehdotus ei ole vika, jos p\u00e4iv\u00e4n kirjattu syy on kriitikko_hylkasi tai en_tieda: LLM-ajo onnistui, "
             "mutta ehdotusta ei synny. Muulla syyll\u00e4 tai ilman syyt\u00e4 null on vika. Null-p\u00e4iv\u00e4n\u00e4 my\u00f6s \"P\u00e4\u00e4t\u00f6s hyl\u00e4tty\" on yleens\u00e4 kyll\u00e4, "
             "koska kauppakoodi kirjaa puuttuvan ehdotuksen hyl\u00e4tyksi. Nolla LLM-kutsua on aina vika."]
    return "\n".join(osat) + "\n"


def paivita_docs(repo, hak):
    """Kirjoittaa repo/DOCS_POLKU:n, jos sisalto muuttui. Palauttaa polun tai None (ei muutosta).
    Jos koko datakansio puuttuu eika tiedostoa ole viela julkaistu, koneella ei ole kauppadataa: ei tehda mitaan."""
    kohde = Path(repo) / DOCS_POLKU
    if not Path(hak).is_dir() and not kohde.exists():
        return None
    uusi = renderoi(*lue(hak))
    try:
        if kohde.read_text(encoding="utf-8") == uusi:
            return None
    except (OSError, ValueError):
        pass
    kohde.parent.mkdir(parents=True, exist_ok=True)
    kohde.write_text(uusi, encoding="utf-8")
    return kohde


def main(argv=None):
    """Kuiva-ajo: python3 -m agentti.kauppa_terveys DATAKANSIO  (tulostaa sisallon, ei kirjoita mitaan)"""
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("kaytto: python3 -m agentti.kauppa_terveys DATAKANSIO", file=sys.stderr)
        return 2
    print(renderoi(*lue(argv[0])), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
