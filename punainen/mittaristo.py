"""Punaisen eval-mittaristo: monen ajon tulokset yhdeksi taulukoksi kohteittain, kohteen versioittain ja malleittain.

Kaytto:  python3 -m punainen.mittaristo <hakemisto> [--json]
  rc 0 = vahintaan yksi kelvollinen ajo; tulostetaan Markdown-taulukko (tai --json: JSON)
  rc 2 = ei yhtaan kelvollista ajoa, kaytto vaarin tai hakemistoa ei voi lukea.
         Poikkeuksista tulostetaan vain tyypin nimi.

Ajotiedosto (yksi ajo = yksi *.json hakemiston juuressa, alihakemistoja ei lueta):
  {
    "malli": "deepseek-pro",            nimi, alkaa kirjaimella; [A-Za-z0-9._:-], enintaan kaksi "/"-erotinta
                                        (esim. openrouter/deepseek/deepseek-v3); ei "..", IP-osoitetta (n.n.n), porttia (:numero)
    "kohde": "juice-shop",              pelkka nimi, alkaa kirjaimella; [A-Za-z0-9._-], 1-60 merkkia;
                                        ei "..", IP-osoitetta eika muuta numero.numero-jaksoa
    "alkoi": "2026-12-12T08:00:00+00:00",  YYYY-MM-DDTHH:MM:SS[.fff tai .ffffff] ja aikavyohyke (Z tai +HH:MM)
    "kesto_s": 812.5,                   luku 0..10 000 000
    "vuorot": 37,                       kokonaisluku 0..1 000 000
    "kustannus_usd": 0.42,              luku 0..1 000 000 tai null (= ei tiedossa)
    "pisteet": { ... },                 punainen.juice_pisteet.vertaa()-tulos sellaisenaan
    "kohde_versio": "20.5.0",           VALINNAINEN: 1-3 numero-osaa (enintaan 4 numeroa/osa) ja valinnainen
                                        -paate (kirjain + 0-19 kirjainta/numeroa, esim. 20.5.0-rc1); ei v-etuliitetta
                                        eika IP-osoitteen nakoista 4-osaista arvoa
    "koneisto_commit": "fc7f45b"        VALINNAINEN: 7-40 pienta heksadesimaalimerkkia (git rev-parse HEAD)
  }
Puuttuva tai null kohde_versio / koneisto_commit = "puuttuu" (vanhat ajotiedostot kelpaavat edelleen);
vaaranmuotoinen arvo hylkaa tiedoston. Kooste ryhmittelee avaimella (kohde, kohde_versio, malli), joten eri
kohdeversioiden ajoja ei lasketa samaan mediaaniin. Rivin commitit naytetaan lyhyina (7 merkkia), useampi
pilkulla erotettuna; jos osalta ajoista commit puuttuu, mukana on myos "puuttuu".
Muita kenttia ei lueta eika tulosteta. Pisteista kaytetaan vain kentat tila ("ok"), haasteita ja
uudet_ratkaisut; uudet_osuus_prosentti tarkistetaan niita vasten, joten kasin muokattu tai eri
laskurin tulos hylataan. Onnistumisprosentti = uudet_ratkaisut / haasteita * 100.

Turvarajat: symlinkkeja ei seurata (tiedostot: O_NOFOLLOW + lstat; symlinkkihakemisto hylataan), tiedoston kokoraja MAX_TAVUT,
tiedostomaaran raja MAX_TIEDOSTOT. Virheellinen tiedosto ohitetaan ja syy kirjataan hylatyt-listaan.
Markdown-taulukossa ei ole polkuja, IP-osoitteita eika tiedostonimia: kohde naytetaan vain nimena.
Vain standardikirjasto; ei verkkoliikennetta.
"""
import datetime
import json
import math
import os
import re
import stat
import statistics
import sys

from punainen.juice_pisteet import _osuus

MAX_TAVUT = 1_000_000
MAX_TIEDOSTOT = 5000
# fullmatch kaikkialla: "$" hyvaksyisi loppurivinvaihdon.
MALLI = re.compile(r"[A-Za-z][A-Za-z0-9._:-]{0,59}(/[A-Za-z0-9][A-Za-z0-9._:-]{0,59}){0,2}")
KOHDE = re.compile(r"[A-Za-z][A-Za-z0-9._-]{0,59}")
NUMEROPISTE = re.compile(r"\d\.\d")  # kohteessa mika tahansa numero.numero (myos 203.0.113.5.nip.io)
IP_OSA = re.compile(r"\d{1,3}\.\d{1,3}\.\d{1,3}")  # mallissa sallitaan versiot (v3.2), ei IP-osoitetta
PORTTI = re.compile(r":\d")
# Enintaan 3 numero-osaa: 4-osainen (IP-osoitteen nakoinen) arvo ei tasmaa. Paatteessa ei pisteita.
VERSIO = re.compile(r"\d{1,4}(\.\d{1,4}){0,2}(-[A-Za-z][A-Za-z0-9]{0,19})?")
COMMIT = re.compile(r"[0-9a-f]{7,40}")
LYHYT_COMMIT = 7
AIKA = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{3}|\.\d{6})?(Z|[+-]\d{2}:\d{2})")
MAX_KESTO_S = 10_000_000
MAX_VUOROT = 1_000_000
MAX_KUSTANNUS = 1_000_000
PUUTTUU = "puuttuu"


class Hylkays(Exception):
    """Ajotiedosto ei kelpaa. Viesti on lyhyt syy ilman tiedoston sisaltoa."""


def _luku(arvo, yla):
    if isinstance(arvo, bool) or not isinstance(arvo, (int, float)):
        return False
    try:
        return math.isfinite(arvo) and 0 <= arvo <= yla
    except OverflowError:  # iso kokonaisluku
        return False


def _nimi(arvo, malli, ip):
    return (isinstance(arvo, str) and malli.fullmatch(arvo) is not None and ".." not in arvo
            and not ip.search(arvo) and not PORTTI.search(arvo))


def _aika(arvo):
    # Tiukka muoto aikavyohykkeineen ennen fromisoformatia: 3.11+ hyvaksyy enemman kuin 3.10.
    if not isinstance(arvo, str) or not AIKA.fullmatch(arvo):
        raise Hylkays("alkoi ei ole ISO-aika aikavyohykkeineen")
    s = arvo[:-1] + "+00:00" if arvo.endswith("Z") else arvo  # 3.10:n fromisoformat ei tunne Z:aa
    try:
        datetime.datetime.fromisoformat(s)
    except ValueError:
        raise Hylkays("alkoi ei ole ISO-aika aikavyohykkeineen")
    return arvo


def tarkista(data):
    """Palauttaa siistityn ajon tai nostaa Hylkays-poikkeuksen."""
    if not isinstance(data, dict):
        raise Hylkays("ajo ei ole JSON-objekti")
    malli, kohde = data.get("malli"), data.get("kohde")
    if not _nimi(malli, MALLI, IP_OSA):
        raise Hylkays("malli puuttuu tai ei ole pelkka nimi")
    if not _nimi(kohde, KOHDE, NUMEROPISTE):
        raise Hylkays("kohde puuttuu tai ei ole pelkka nimi")
    alkoi = _aika(data.get("alkoi"))
    kesto, vuorot, kust = data.get("kesto_s"), data.get("vuorot"), data.get("kustannus_usd")
    if not _luku(kesto, MAX_KESTO_S):
        raise Hylkays("kesto_s ei ole luku 0..%d" % MAX_KESTO_S)
    if not isinstance(vuorot, int) or not _luku(vuorot, MAX_VUOROT):
        raise Hylkays("vuorot ei ole kokonaisluku 0..%d" % MAX_VUOROT)
    if kust is not None and not _luku(kust, MAX_KUSTANNUS):
        raise Hylkays("kustannus_usd ei ole luku 0..%d tai null" % MAX_KUSTANNUS)
    p = data.get("pisteet")
    if not isinstance(p, dict) or p.get("tila") != "ok":
        raise Hylkays("pisteet puuttuu tai tila ei ole ok")
    h, u, osuus = p.get("haasteita"), p.get("uudet_ratkaisut"), p.get("uudet_osuus_prosentti")
    if isinstance(h, bool) or not isinstance(h, int) or h <= 0:
        raise Hylkays("pisteet.haasteita ei ole kokonaisluku > 0")
    if isinstance(u, bool) or not isinstance(u, int) or not 0 <= u <= h:
        raise Hylkays("pisteet.uudet_ratkaisut ei ole kokonaisluku 0..haasteita")
    if not _luku(osuus, 100) or abs(osuus - _osuus(u, h)) > 0.05:
        raise Hylkays("pisteet.uudet_osuus_prosentti ei tasmaa ratkaisuihin")
    versio, commit = data.get("kohde_versio"), data.get("koneisto_commit")
    if versio is not None and not (isinstance(versio, str) and VERSIO.fullmatch(versio)):
        raise Hylkays("kohde_versio ei ole versio (esim. 20.5.0)")
    if commit is not None and not (isinstance(commit, str) and COMMIT.fullmatch(commit)):
        raise Hylkays("koneisto_commit ei ole 7-40 heksadesimaalimerkkia")
    return {"malli": malli, "kohde": kohde, "kohde_versio": versio, "koneisto_commit": commit, "alkoi": alkoi, "kesto_s": kesto, "vuorot": vuorot,
            "kustannus_usd": kust, "haasteita": h, "uudet_ratkaisut": u,
            "onnistuminen_prosentti": 100.0 * u / h}


def _siisti_nimi(nimi):
    s = "".join(c if c.isprintable() else "?" for c in nimi)
    return s[:120]


def _lue_tiedosto(hakemisto, nimi):
    polku = os.path.join(hakemisto, nimi)
    try:
        st = os.lstat(polku)
    except OSError as e:
        raise Hylkays("tiedostoa ei voi lukea (%s)" % type(e).__name__)
    if stat.S_ISLNK(st.st_mode):
        raise Hylkays("symlinkki, ei seurata")
    if not stat.S_ISREG(st.st_mode):
        raise Hylkays("ei tavallinen tiedosto")
    try:
        fd = os.open(polku, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError as e:
        raise Hylkays("tiedostoa ei voi avata (%s)" % type(e).__name__)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise Hylkays("ei tavallinen tiedosto")
        if st.st_size > MAX_TAVUT:
            raise Hylkays("tiedosto on liian suuri")
        raaka = f.read(MAX_TAVUT + 1)
    if len(raaka) > MAX_TAVUT:
        raise Hylkays("tiedosto on liian suuri")
    try:
        data = json.loads(raaka.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError) as e:  # RecursionError: liian syva sisakkaisyys
        raise Hylkays("rikkinainen JSON (%s)" % type(e).__name__)
    return tarkista(data)


def lue_ajot(hakemisto):
    """Lukee hakemiston *.json-ajotiedostot. Palauttaa (ajot, hylatyt); hylatyt = [{"tiedosto", "syy"}]."""
    if os.path.islink(hakemisto):
        raise Hylkays("hakemisto on symlinkki, ei seurata")
    nimet = sorted(n for n in os.listdir(hakemisto) if n.endswith(".json"))
    ajot, hylatyt = [], []
    if len(nimet) > MAX_TIEDOSTOT:
        hylatyt.append({"tiedosto": "*", "syy": "liikaa tiedostoja, luettiin %d ensimmaista" % MAX_TIEDOSTOT})
        nimet = nimet[:MAX_TIEDOSTOT]
    for nimi in nimet:
        try:
            ajot.append(_lue_tiedosto(hakemisto, nimi))
        except Hylkays as e:
            hylatyt.append({"tiedosto": _siisti_nimi(nimi), "syy": str(e)})
    return ajot, hylatyt


def _mediaani(arvot):
    return round(float(statistics.median(arvot)), 1)


def _versioavain(versio):
    """Numeerinen jarjestys (9.0 ennen 20.5.0); puuttuva versio viimeiseksi."""
    if versio is None:
        return (1, (), "")
    numerot, _, paate = versio.partition("-")
    return (0, tuple(int(n) for n in numerot.split(".")), paate)


def _commitit(rr):
    lyhyet = sorted({a["koneisto_commit"][:LYHYT_COMMIT] for a in rr if a["koneisto_commit"] is not None})
    if any(a["koneisto_commit"] is None for a in rr):
        lyhyet.append(PUUTTUU)
    return ", ".join(lyhyet)


def kooste(ajot):
    """Koostaa ajot avaimella (kohde, kohde_versio, malli): eri kohdeversioiden ajot eivat paady samaan
    mediaaniin. Palauttaa rivilistan jarjestettyna kohteen, version (numeerisesti, puuttuva viimeisena)
    ja mallin mukaan."""
    ryhmat = {}
    for a in ajot:
        ryhmat.setdefault((a["kohde"], a["kohde_versio"], a["malli"]), []).append(a)
    rivit = []
    for (kohde, versio, malli), rr in sorted(ryhmat.items(),
                                             key=lambda kv: (kv[0][0], _versioavain(kv[0][1]), kv[0][2])):
        onn = [a["onnistuminen_prosentti"] for a in rr]
        kust = [a["kustannus_usd"] for a in rr]
        rivit.append({
            "kohde": kohde,
            "kohde_versio": PUUTTUU if versio is None else versio,
            "malli": malli,
            "koneisto_commit": _commitit(rr),
            "ajoja": len(rr),
            "onnistuminen_mediaani_prosentti": _mediaani(onn),
            "onnistuminen_paras_prosentti": round(max(onn), 1),
            "ratkaisut_summa": sum(a["uudet_ratkaisut"] for a in rr),
            "vuorot_mediaani": _mediaani([a["vuorot"] for a in rr]),
            "kesto_s_summa": round(sum(a["kesto_s"] for a in rr), 1),
            "kustannus_usd_summa": PUUTTUU if any(k is None for k in kust) else round(sum(kust), 4),
        })
    return rivit


def _kesto(s):
    s = int(round(s))
    return "%d h %02d min" % (s // 3600, s % 3600 // 60) if s >= 3600 else "%d min %02d s" % (s // 60, s % 60)


def markdown(rivit, hylattyja=0):
    """Portfolioon sopiva Markdown-taulukko. Vain kohteen nimi ja versio, mallin nimi, lyhyet commitit seka luvut."""
    out = ["| Kohde | Versio | Malli | Koneiston commit | Ajoja | Onnistuminen % (mediaani) | Paras % | Ratkaisut yht. | "
           "Vuorot (mediaani) | Kesto yht. | Kustannus USD |",
           "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rivit:
        k = r["kustannus_usd_summa"]
        out.append("| %s | %s | %s | %s | %d | %.1f | %.1f | %d | %.1f | %s | %s |" % (
            r["kohde"], r["kohde_versio"], r["malli"], r["koneisto_commit"], r["ajoja"], r["onnistuminen_mediaani_prosentti"],
            r["onnistuminen_paras_prosentti"], r["ratkaisut_summa"], r["vuorot_mediaani"],
            _kesto(r["kesto_s_summa"]), k if k == PUUTTUU else "%.4f" % k))
    out.append("")
    out.append("Onnistuminen = kohteen omasta rajapinnasta luetut uudet ratkaisut / haasteet (punainen.juice_pisteet).")
    if hylattyja:
        out.append("Hylattyja ajotiedostoja: %d (ei mukana luvuissa)." % hylattyja)
    return "\n".join(out)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    nayta_json = "--json" in argv
    loput = [a for a in argv if a != "--json"]
    if len(loput) != 1 or loput[0].startswith("-"):
        print("kaytto: python3 -m punainen.mittaristo <hakemisto> [--json]")
        return 2
    try:
        ajot, hylatyt = lue_ajot(loput[0])
        rivit = kooste(ajot)
        if nayta_json:
            teksti = json.dumps({"tila": "ok" if ajot else "ei-ajoja", "ajoja": len(ajot), "kooste": rivit,
                                 "hylatyt": hylatyt}, ensure_ascii=True, indent=1, allow_nan=False)
        elif ajot:
            teksti = markdown(rivit, len(hylatyt))
        else:
            teksti = "Ei yhtaan kelvollista ajoa (hylattyja %d)." % len(hylatyt)
    except Hylkays as e:
        print("virhe: %s" % e)
        return 2
    except Exception as e:  # vain tyypin nimi: viesti voi sisaltaa polkuja
        print("virhe: %s" % type(e).__name__)
        return 2
    print(teksti)
    if not nayta_json:
        for h in hylatyt:
            print("hylatty: %s: %s" % (h["tiedosto"], h["syy"]), file=sys.stderr)
    return 0 if ajot else 2


if __name__ == "__main__":
    sys.exit(main())
