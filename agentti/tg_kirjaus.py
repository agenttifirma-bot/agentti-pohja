"""Telegram-viestien kirjaus pilvi-Claudelle (Tony 22.12.2026: "kaikki tarvittava yhdesta paikasta").

Lahettajat (agentti.telegram.laheta, yojono.ajuri.laheta_telegram) kutsuvat kirjaa() VASTA lahetyksen jalkeen, joten
kirjaus ei voi estaa eika viivastyttaa viestia. kirjaa() ei koskaan nosta poikkeusta.

Paikallinen loki: JSON-rivit tiedostoon TELEGRAM_KIRJAUS (oletus /var/lib/claude-jono/telegram-loki.jsonl).
claude-jonon kaista 1 renderoi lokin docs-repoon tiedostoon claude-jono/halytykset/telegram-ct115.md (uusin ensin,
enintaan NAYTA_MAX viestia) nykyisella julkaise()-polulla: ei uutta tunnusta eika uutta verkkoyhteytta.

Suodatus ennen kirjoitusta:
  - Aivon ja OpenClaw'n sisaltoa ei kirjata (A728, A1285): aivo*/openclaw*-lahettajat ohitetaan kokonaan, ja jos
    tekstissa mainitaan Aivo tai OpenClaw, teksti korvataan merkinnalla (vain aika, lahettaja ja luokka jaavat).
  - Avaimen muotoinen merkkijono -> koko teksti korvataan merkinnalla (agentti.docs_vienti.avainmuotoinen ja
    LISAAVAIMET: glpat-, tskey-, AKIA, xox?-, AIza).
  - Muuten poistetaan avain=arvo-parit (myos NIMI_KEY=, *_TOKEN:, *_TUNNUS=, JSON-kentat "password": "..."), URL:n
    tunnus:salasana@, sahkopostit, puhelinnumerot, henkilotunnukset, IPv4- ja IPv6-osoitteet seka tailnet-nimet
    (osin agentti.docs_vienti.siivoa).
  - Ohjausmerkit pois, enintaan TEKSTI_MAX merkkia.
Vain stdlib.
"""
import fcntl
import ipaddress
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from . import docs_vienti

KIRJAUS_ENV = "TELEGRAM_KIRJAUS"
OLETUS_LOKI = "/var/lib/claude-jono/telegram-loki.jsonl"
DOCS_POLKU = "claude-jono/halytykset/telegram-ct115.md"
TEKSTI_MAX = 1500
NAYTA_MAX = 100
LOKI_MAX_RIVEJA = 300      # yli taman lokia lyhennetaan ...
LOKI_SAILYTA = 200         # ... uusimpiin LOKI_SAILYTA riviin (docs-tiedostoon riittaa NAYTA_MAX)
LAHETTAJA_MAX = 60
LUOKAT = ("halytys", "kooste", "muu")

YKSITYISET_LAHETTAJAT = ("aivo", "openclaw")
YKSITYINEN_SISALTO = re.compile(r"(?i)aivo|openclaw|open claw")
POIS_YKSITYINEN = "[sis\u00e4lt\u00f6 j\u00e4tetty pois: Aivo/OpenClaw (A728, A1285)]"
POIS_AVAIN = "[sis\u00e4lt\u00f6 j\u00e4tetty pois: avaimen muotoinen merkkijono]"

# Avaimen muotoiset, joita docs_vienti.AVAIN_MUOTOISET ei tunne (tarkastaja 23.12.2026, kohta 4): koko teksti korvataan.
LISAAVAIMET = [
    re.compile(r"glpat-[A-Za-z0-9_-]{20,}"),              # GitLab
    re.compile(r"tskey-[A-Za-z0-9-]{16,}"),               # Tailscale
    re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])"),   # AWS
    re.compile(r"xox[abposr]-[A-Za-z0-9-]{10,}"),         # Slack
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),                 # Google
]
_NIMET = r"(?:api[_-]?key|key|token|tunnus|secret|password|passwd|passphrase|salasana|pwd|bearer|authorization)"
_ARVO = r"(?:\"[^\"\n]*\"|'[^'\n]*'|\S+)"
# Tiukemmat kuin docs_vienti.siivoa: avain=arvo-pari poistetaan arvon pituudesta riippumatta, samoin Bot API -osoitteen tunnus.
LISASALAISUUDET = [
    re.compile(r"(?i)\bbearer\s+\S+"),
    # JSON/YAML: "db_password": "x" -> nimi jaa, arvo pois.
    re.compile(r"(?i)([\"'][^\"'\n]*" + _NIMET + r"[^\"'\n]*[\"']\s*:\s*)(?:\"(?:[^\"\\\n]|\\.)*\"|'[^'\n]*'|[^\s,}\]]+)"),
    # nimi=arvo ja nimi: arvo, myos osana tunnistetta (LITELLM_API_KEY=, GITHUB_TOKEN:, holvi.tunnus=); "tokens: 5" ei.
    re.compile(r"(?i)(?<![A-Za-z0-9])(?:[A-Za-z0-9]+[_.-])*" + _NIMET + r"(?:[_.-][A-Za-z0-9]+)*\s*[:=]\s*" + _ARVO),
    re.compile(r"(?i)/bot[^/\s]+/"),
]
URL_TUNNUS = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]*@")
SAHKOPOSTI = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# Suomalainen henkilotunnus PPKKVV[-+A-FU-Y]NNNT (paiva ja kuukausi tarkistetaan, jotta muut numerosarjat sailyvat).
HETU = re.compile(r"(?<![A-Za-z0-9])(?:0[1-9]|[12]\d|3[01])(?:0[1-9]|1[0-2])\d{2}[-+A-FU-Y]\d{3}[0-9A-FHJ-NPR-Y](?![A-Za-z0-9])")
# Puhelinnumero: +maakoodi tai 0-alku ja yhteensa 7-12 numeroa (valeina enintaan yksi valilyonti tai viiva).
PUHELIN = re.compile(r"(?<![\w+.:/-])(?:\+\d{1,3}|0)(?:[ -]?\d){6,11}(?![\w.:/-])")
# IPv6-ehdokas tarkistetaan ipaddress-moduulilla: kellonajat (08:00:00) ja MAC-osoitteet eivat ole kelvollisia IPv6:ia.
IPV6_EHDOKAS = re.compile(r"(?<![\w:.])(?:[0-9A-Fa-f]{0,4}:){2,7}(?:[0-9A-Fa-f]{1,4}|(?:\d{1,3}\.){3}\d{1,3})?(?:%[\w.-]+)?(?:/\d{1,3})?(?![\w:])")


def _ipv6_pois(m):
    ehdokas = re.split(r"[%/]", m.group(0))[0]
    if ehdokas.count(":") < 2 or not re.search(r"[0-9]", ehdokas):   # a::b (C++-nimi) ei ole osoite
        return m.group(0)
    try:
        ipaddress.IPv6Address(ehdokas)
    except ValueError:
        return m.group(0)
    return "[ip-poistettu]"


def _henkilotiedot_pois(teksti):
    teksti = URL_TUNNUS.sub(r"\1[poistettu]@", teksti)
    teksti = SAHKOPOSTI.sub("[s\u00e4hk\u00f6posti-poistettu]", teksti)
    teksti = HETU.sub("[hetu-poistettu]", teksti)
    teksti = IPV6_EHDOKAS.sub(_ipv6_pois, teksti)
    return PUHELIN.sub("[puhelin-poistettu]", teksti)
HALYTYS_ALUT = ("HALYTYS", "H\u00c4LYTYS", "[VIRHE]", "VIRHE", "PAATOS", "P\u00c4\u00c4T\u00d6S", "[PAATOS]")
KOOSTE_LAHETTAJAT = ("claudejono.aamukooste", "claudejono.viikkoehdotus", "claudejono.laatu", "agentti.aamupaketti",
                     "agentti.viikkoraportti")


def loki_polku(env=None):
    env = os.environ if env is None else env
    return Path(env.get(KIRJAUS_ENV) or OLETUS_LOKI)


def oletuslahettaja(argv0=None):
    """Lahettajan nimi ajettavasta ohjelmasta: python3 -m claudejono.aamukooste -> 'claudejono.aamukooste',
    python3 -m claudejono (__main__.py) -> 'claudejono'."""
    p = Path(argv0 if argv0 is not None else (sys.argv[0] if sys.argv and sys.argv[0] else "tuntematon"))
    if p.stem == "__main__":
        return p.parent.name or "tuntematon"
    return f"{p.parent.name}.{p.stem}" if p.parent.name not in ("", ".", "bin") else p.stem


def luokittele(teksti, lahettaja=""):
    """halytys: alkaa HALYTYS/VIRHE/PAATOS-sanalla (samat, jotka ohittavat aamukoosteen). kooste: tunnettu koostelahettaja.
    Muut: muu."""
    alku = str(teksti).lstrip().upper()
    if alku.startswith(HALYTYS_ALUT):
        return "halytys"
    if lahettaja in KOOSTE_LAHETTAJAT:
        return "kooste"
    return "muu"


def _ohjausmerkit_pois(teksti):
    return "".join(c for c in str(teksti) if c == "\n" or (c >= " " and c != "\x7f"))


def suodata(teksti):
    """Palauttaa kirjattavan tekstin. Yksityinen sisalto ja avaimen muotoiset merkkijonot korvataan kokonaan."""
    teksti = _ohjausmerkit_pois(teksti)
    if YKSITYINEN_SISALTO.search(teksti):
        return POIS_YKSITYINEN
    if docs_vienti.avainmuotoinen(teksti) or any(k.search(teksti) for k in LISAAVAIMET):
        return POIS_AVAIN
    teksti = _henkilotiedot_pois(teksti)   # ennen avain=arvo-kuvioita: URL:n tunnus:salasana@ kokonaan pois
    for kuvio in LISASALAISUUDET:
        teksti = kuvio.sub(lambda m: (m.group(1) if m.re.groups else "") + "[poistettu]", teksti)
    return docs_vienti.siivoa(teksti).strip()[:TEKSTI_MAX]


def _siisti_aika(aika):
    return re.sub(r"[^0-9T:+.-]", "?", str(aika))[:40] or "?"


def _siisti_nimi(nimi):
    return re.sub(r"[^A-Za-z0-9_.@-]", "?", str(nimi))[:LAHETTAJA_MAX] or "tuntematon"


def _lukitse(f, yrityksia=50, vali_s=0.1):
    """Lukko ilman ikuista odotusta: jos toinen kirjaaja pitaa lukkoa yli ~5 s, nostetaan BlockingIOError (kirjaa() nielee)."""
    for _ in range(yrityksia - 1):
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            time.sleep(vali_s)
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)


def kirjaa(teksti, lahettaja=None, luokka=None, lahti=True, polku=None, nyt=None):
    """Lisaa viestin paikalliseen lokiin. Palauttaa True, jos rivi kirjoitettiin. Ei koskaan nosta poikkeusta:
    lahetys on jo tehty, eika kirjaus saa kaataa lahettajaa."""
    try:
        lahettaja = _siisti_nimi(lahettaja or oletuslahettaja())
        if lahettaja.lower().startswith(YKSITYISET_LAHETTAJAT):
            return False
        luokka = luokka if luokka in LUOKAT else luokittele(teksti, lahettaja)
        nyt = nyt or datetime.now().astimezone()
        rivi = json.dumps({"aika": nyt.isoformat(timespec="seconds"), "lahettaja": lahettaja, "luokka": luokka,
                           "lahti": bool(lahti), "teksti": suodata(teksti)}, ensure_ascii=False)
        if polku is None and not os.environ.get(KIRJAUS_ENV) and "unittest" in sys.modules:
            return False   # testiajo ei saa kirjoittaa palvelimen oikeaan lokiin (testit antavat polun tai TELEGRAM_KIRJAUS)
        if os.environ.get(KIRJAUS_ENV) == "pois":
            return False
        p = Path(polku) if polku else loki_polku()
        with open(p, "a+", encoding="utf-8") as f:
            _lukitse(f)
            f.write(rivi + "\n")
            f.flush()
            f.seek(0)
            rivit = f.read().splitlines()
            if len(rivit) > LOKI_MAX_RIVEJA:
                f.seek(0)
                f.truncate()
                f.write("\n".join(rivit[-LOKI_SAILYTA:]) + "\n")
        return True
    except Exception as virhe:  # kirjaus on sivutoiminto; vain tyyppi, ei sisaltoa
        try:
            print(f"telegram-kirjaus epaonnistui: {type(virhe).__name__}", file=sys.stderr)
        except Exception:
            pass
        return False


def lue(polku=None):
    """Lokin rivit vanhimmasta uusimpaan; rikkinaiset rivit ohitetaan. Puuttuva tiedosto -> []."""
    p = Path(polku) if polku else loki_polku()
    tulos = []
    try:
        sisalto = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    for r in sisalto.splitlines():
        try:
            d = json.loads(r)
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("teksti"), str):
            tulos.append(d)
    return tulos


def _lainaa(teksti):
    return "\n".join("> " + r if r else ">" for r in teksti.splitlines()) or ">"


def renderoi(merkinnat, enintaan=NAYTA_MAX):
    """Markdown, uusin ensin. Teksti suodatetaan uudelleen (lokiin on voinut kirjoittaa vanhempi versio)."""
    valitut = list(reversed(merkinnat))[:enintaan]
    osat = ["# Telegram-viestit (CT115)", "",
            "Ajuri kirjoittaa t\u00e4m\u00e4n. L\u00e4hett\u00e4j\u00e4t kirjaavat viestins\u00e4 l\u00e4hetyksen j\u00e4lkeen; t\u00e4m\u00e4 on kopio, ei komentokanava. "
            f"Uusin ensin, enint\u00e4\u00e4n {enintaan} viesti\u00e4. Teksti on suodatettu (avaimet, IP-osoitteet, s\u00e4hk\u00f6postit, puhelinnumerot, henkil\u00f6tunnukset, "
            "Aivo ja OpenClaw pois) "
            f"ja rajattu {TEKSTI_MAX} merkkiin.", ""]
    if not valitut:
        osat.append("Ei kirjattuja viestej\u00e4.")
    for m in valitut:
        tila = "" if m.get("lahti", True) else " (l\u00e4hetys ep\u00e4onnistui)"
        osat += [f"## {_siisti_aika(m.get('aika', '?'))} {_siisti_nimi(m.get('lahettaja', '?'))} [{m.get('luokka') if m.get('luokka') in LUOKAT else 'muu'}]{tila}",
                 "", _lainaa(suodata(m.get("teksti", ""))), ""]
    return "\n".join(osat).rstrip() + "\n"


def paivita_docs(repo, polku=None, enintaan=NAYTA_MAX):
    """Kirjoittaa repo/DOCS_POLKU:n, jos sisalto muuttui. Palauttaa polun tai None (ei muutosta / ei lokia)."""
    merkinnat = lue(polku)
    if not merkinnat:
        return None
    kohde = Path(repo) / DOCS_POLKU
    uusi = renderoi(merkinnat, enintaan)
    try:
        if kohde.read_text(encoding="utf-8") == uusi:
            return None
    except OSError:
        pass
    kohde.parent.mkdir(parents=True, exist_ok=True)
    kohde.write_text(uusi, encoding="utf-8")
    return kohde


def main(argv=None):
    """Kuiva-ajo: python3 -m agentti.tg_kirjaus kuiva "TEKSTI" [LAHETTAJA]
    Kirjaa tekstin tilapaislokiin (ei oikeaan lokiin, ei Telegramiin) ja tulostaa docs-tiedoston sisallon."""
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) not in (2, 3) or argv[0] != "kuiva":
        print('kaytto: python3 -m agentti.tg_kirjaus kuiva "TEKSTI" [LAHETTAJA]', file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as hak:
        loki = Path(hak) / "loki.jsonl"
        ok = kirjaa(argv[1], argv[2] if len(argv) == 3 else "kuiva-ajo", polku=loki)
        kohde = paivita_docs(hak, loki)
        print(f"kirjattu: {'kylla' if ok else 'ei'}; tiedosto: {DOCS_POLKU if kohde else '-'}")
        if kohde:
            print(kohde.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
