"""Kysyntaportti itsesuunnittelun ehdotuksille (Fable-tehtava 9, 23.12.2026; ehdotus, Tony paattaa yhdistamisesta).

Havainto: 23.12.2026 jonon 33 itse keksitysta tehtavasta 31 koski Varjon CTF-tehtavia, vaikka 21 odotti jo kayttajaa.
Suunnittelu kaynnistyy, kun jono on vajaa (tarjonta), eika mikaan mittaa, kayttaako kukaan tulosta (kysynta).

Portti tekee kolme asiaa ilman mallikutsua:
1. Ehdotuksessa on rivi `Kayttaja: <kuka> | <YYYY-MM-DD>`: nimetty kayttaja ja paiva, jolloin tulosta kaytetaan.
   Paiva on tanaan tai enintaan KAYTTO_PAIVIA_MAX paivan paassa.
2. Varastoraja aiheittain: samasta aiheesta (johdettu tehtavan nimesta, ei mallin ilmoituksesta) saa olla enintaan
   AIHE_MAX_7PV itse keksittya tehtavaa AIHE_IKKUNA_PV paivan aikana.
3. Varastokansio: jos ehdotuksessa on rivi `Varasto: <polku docs-repossa>`, kansiossa saa odottaa enintaan
   VARASTO_MAX tiedostoa. Rivi on vapaaehtoinen, mutta aiheille, joilla on tunnettu varasto (TUNNETUT_VARASTOT),
   ajuri tarkistaa kansion joka tapauksessa.

Portti koskee vain itsesuunnittelun ehdotuksia. Tonyn ja pilvi-Clauden kirjoittamat tehtavat eivat kulje taman kautta.
"""
import re
from datetime import date, timedelta
from pathlib import Path

ALKAA = "2026-12-27"        # portti koskee tasta paivasta alkaen suunniteltuja tehtavia (vanhat testit ja jono ennallaan)
KAYTTO_PAIVIA_MAX = 14
AIHE_MAX_7PV = 8
AIHE_IKKUNA_PV = 7
VARASTO_MAX = 5             # sama raja kuin kompassin osiossa "CTF-varasto taynna" (23.12.2026)
JONO = "claude-jono"
TUNNETUT_VARASTOT = {"varjo-ctf": f"{JONO}/varjo/ehdotetut"}   # aihe -> kansio, jossa tulokset odottavat kayttajaa
VARASTO_LASKETAAN_RE = re.compile(r"^ctf-\d+\.md$")              # varjo/ehdotetut: vain tehtavat, ei ratkaisutiedostoja
VAPAAT_AIHEET = {"pr"}      # tarkastajan hylkaamien PR:ien korjaukset (nimi pr-<nro>-<sha>): kysynta on PR itse, ei aiherajaa

KAYTTAJA_RE = re.compile(r"(?im)^[ \t>*_-]*K[a\u00e4]ytt[a\u00e4]j[a\u00e4][ \t]*:(?:\*\*|__)?[ \t]*([^|\n]{2,80}?)[ \t]*\|[ \t]*(\d{4}-\d{2}-\d{2})[ \t]*$")
VARASTO_RE = re.compile(r"(?im)^[ \t>*_-]*Varasto[ \t]*:(?:\*\*|__)?[ \t]*`?([A-Za-z0-9_./-]{1,200})`?[ \t]*$")
AUTO_TIEDOSTO_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-\d{2}-auto-([a-z0-9-]+)\.md$")
EPAMAARAISET = {"joku", "kuka tahansa", "kaikki", "tulevaisuus", "myohemmin", "my\u00f6hemmin", "ei kukaan", "-", "?", "tbd"}


def aihe(nimi):
    """Aihe tehtavan nimesta: kaksi ensimmaista osaa, joissa ei ole numeroita. 'varjo-ctf-29-rsa' -> 'varjo-ctf'."""
    osat = [o for o in nimi.lower().split("-") if o and not any(c.isdigit() for c in o)]
    return "-".join(osat[:2]) if osat else nimi.lower()


def kayttaja(teksti, tanaan):
    """(kuka, paiva) tai (None, syy). Paiva tanaan..tanaan+KAYTTO_PAIVIA_MAX."""
    m = KAYTTAJA_RE.search(teksti)
    if not m:
        return None, "Kayttaja-rivi puuttuu (muoto: Kayttaja: <kuka> | <YYYY-MM-DD>)"
    kuka = m.group(1).strip().strip("*_`")
    if kuka.lower() in EPAMAARAISET:
        return None, f"Kayttaja-rivin kayttaja on epamaarainen ({kuka!r})"
    try:
        pv = date.fromisoformat(m.group(2))
    except ValueError:
        return None, f"Kayttaja-rivin paiva ei ole paivamaara ({m.group(2)})"
    if pv < tanaan:
        return None, f"kayttopaiva {pv.isoformat()} on mennyt"
    if pv > tanaan + timedelta(days=KAYTTO_PAIVIA_MAX):
        return None, f"kayttopaiva {pv.isoformat()} on yli {KAYTTO_PAIVIA_MAX} paivan paassa: suunnittele lahempana"
    return (kuka, pv), None


def aiheen_maara(repo, aihe_nimi, tanaan, paivia=AIHE_IKKUNA_PV):
    """Saman aiheen itse keksityt tehtavat (tehdyt ja avoimet) viimeisten `paivia` paivan ajalta, tama paiva mukana."""
    teht = Path(repo) / JONO / "tehtavat"
    if not teht.is_dir():
        return 0
    alku = tanaan - timedelta(days=paivia - 1)
    n = 0
    for p in teht.iterdir():
        m = AUTO_TIEDOSTO_RE.match(p.name)
        if not m:
            continue
        try:
            pv = date.fromisoformat(m.group(1))
        except ValueError:
            continue
        if alku <= pv <= tanaan and aihe(m.group(2)) == aihe_nimi:
            n += 1
    return n


def _docs_polku(repo, suht):
    """Polku docs-repon sisalla tai None (absoluuttinen, '..' tai linkki ulos)."""
    if suht.startswith("/") or ".." in suht.split("/"):
        return None
    juuri = Path(repo).resolve()
    p = (juuri / suht).resolve()
    return p if p == juuri or juuri in p.parents else None


def varaston_koko(repo, suht, vain=None):
    """Kansiossa odottavien tiedostojen maara; puuttuva kansio = 0, kelvoton polku = None."""
    p = _docs_polku(repo, suht)
    if p is None:
        return None
    if not p.is_dir():
        return 0
    return sum(1 for f in p.iterdir() if f.is_file() and (vain is None or vain.match(f.name)))


def tarkista(repo, nimi, sisalto, tanaan, eran_aiheet=None):
    """Palauttaa hylkayssyyn (str) tai None. eran_aiheet: saman kierroksen jo hyvaksyttyjen aiheet (Counter tai dict)."""
    _, syy = kayttaja(sisalto, tanaan)
    if syy:
        return syy
    a = aihe(nimi)
    maara = aiheen_maara(repo, a, tanaan) + (eran_aiheet or {}).get(a, 0)
    if a not in VAPAAT_AIHEET and maara >= AIHE_MAX_7PV:
        return f"varastoraja: aiheesta '{a}' on jo {maara} itse keksittya tehtavaa {AIHE_IKKUNA_PV} paivassa (raja {AIHE_MAX_7PV})"
    kansiot = []
    for tunnettu_aihe, kansio in TUNNETUT_VARASTOT.items():
        # Aihe nimesta tai kansion maininta tekstissa: nimen vaihtaminen ei ohita tunnettua varastoa.
        if a == tunnettu_aihe or kansio in sisalto or kansio[len(JONO) + 1:] in sisalto:
            kansiot.append((kansio, VARASTO_LASKETAAN_RE))
    m = VARASTO_RE.search(sisalto)
    if m and m.group(1) not in [k for k, _ in kansiot]:
        kansiot.append((m.group(1), None))
    for suht, vain in kansiot:
        koko = varaston_koko(repo, suht, vain)
        if koko is None:
            return f"Varasto-rivin polku ei kelpaa ({suht[:60]})"
        if koko >= VARASTO_MAX:
            return f"varasto taynna: {suht} sisaltaa {koko} odottavaa (raja {VARASTO_MAX}); kayttaja ei ole ehtinyt kayttaa aiempia"
    return None


def voimassa(pvm_iso):
    return pvm_iso >= ALKAA
