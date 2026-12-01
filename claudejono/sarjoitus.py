"""PR-sarjoitus (Tonyn paatos A1174, 1.12.2026): jono ei aloita uutta PR-tehtavaa tiedostoon, jolla on jo avoin PR.

Syy: 1.12. aamulla kuusi yon PR:aa samaan tiedostoon rakentui eri vanhoista maineista eika yksikaan yhdistynyt
yhdessa. Sarjoitus estaa ruuhkan syntymisen: ennen kuin ajuri varaa PR-tehtavan, se lukee kohderepon avoimet PR:t
ja niiden tiedostot (GitHub REST, vain GET, github_luku: vain luku -tunnus, ETag-valimuisti, rajavartija).

Saannot (tarkista()):
1. Tehtava jatkaa avointa PR:aa, jos se viittaa sen numeroon (#N, PR N, /pull/N): sallittu aina.
2. Jos tehtavan mainitsema tiedosto on avoimessa PR:ssa, jota tehtava ei jatka: tehtava odottaa (jaa jonoon ilman tulosta).
3. Jos repossa on RAJA_AVOIMIA tai enemman avoimia PR:ia eika tehtava jatka niista mitaan: tehtava odottaa.

Kohde: tehtavassa nimetyt repot (pr_kutsu.REPOT); jos repoa ei nimeta mutta tehtava mainitsee koodipolkuja, OLETUS_REPO.
Sarjoitus koskee vain PR-tehtavia (teksti mainitsee PR:n) ja vain Claude-reittia (ajuri.aja).
Lukuvirhe (verkko, raja, JSON) ei esta ajoa: sarjoitus on ruuhkan ehkaisy, ei turvaraja (PR-tyokalun omat rajat
pysyvat). Virheesta kirjataan vain tyypin nimi.
"""
import re

RAJA_AVOIMIA = 5            # avoimia PR:ia per repo (A1174); vanha PR-jarru (silmukka.PR_JARRU_RAJA) koskee vain suunnittelua
OLETUS_REPO = "agentti-pohja"
OMISTAJA = "tonyweckstrom1987"
OLETUS_REPOT = ("agentti-pohja", "mcp-model-router", "ai-pr-reviewer-action", "llm-stopcheck", "ideapankki", "evalkit",
                "kauppatiimi", "mcp-doctor", "llm-cassette")

PR_TEHTAVA_RE = re.compile(r"\bPR\b|(?i:pull request)")   # isot kirjaimet: "pr-tila", "pr_kutsu" eivat ole PR-tehtavia
# Polku: vahintaan yksi kauttaviiva ja paate, tai pelkka nimi.paate lainausmerkeissa. Ei URL:ia eika absoluuttista polkua.
POLKU_RE = re.compile(r"(?<![\w/.:~-])((?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]*\.[A-Za-z0-9]{1,6})(?![\w/])")
NIMI_RE = re.compile(r"`([A-Za-z0-9_-][A-Za-z0-9_.-]*\.[A-Za-z0-9]{1,6})`")
OHITETUT_ALUT = ("docs-ulos/", "docs/muutokset/")   # docs-repoon menevat ja haarakohtaiset muutosrivit eivat ole jaettuja
VIITE_RE = re.compile(r"(?:#|\bPR(?::[a-z\u00e4\u00f6]+)?\s+#?|/pull/)(\d{1,6})\b", re.IGNORECASE)


def on_pr_tehtava(teksti):
    return bool(PR_TEHTAVA_RE.search(teksti or ""))


def tehtavan_polut(teksti):
    """Tehtavan mainitsemat tiedostopolut (joukko). URL:t, absoluuttiset polut ja docs-ulos/-polut ohitetaan."""
    teksti = re.sub(r"https?://\S+", " ", teksti or "")
    polut = set(POLKU_RE.findall(teksti)) | set(NIMI_RE.findall(teksti))
    tulos = set()
    for p in polut:
        p = p.strip(".")
        while p.startswith("./"):
            p = p[2:]
        if not p or ".." in p.split("/") or p.startswith(OHITETUT_ALUT) or "." not in p.rsplit("/", 1)[-1]:
            continue
        tulos.add(p)
    return tulos


def tehtavan_repot(teksti, repot=OLETUS_REPOT):
    """Nimetyt repot tekstin jarjestyksessa; jos ei yhtaan mutta koodipolkuja on, [OLETUS_REPO]; muuten []."""
    teksti = teksti or ""
    loydetyt = []
    for r in repot:
        m = re.search(r"(?<![\w-])" + re.escape(r) + r"(?![\w-])", teksti)
        if m:
            loydetyt.append((m.start(), r))
    if loydetyt:
        return [r for _, r in sorted(loydetyt)]
    return [OLETUS_REPO] if tehtavan_polut(teksti) else []


def viitatut_prt(teksti):
    return {int(n) for n in VIITE_RE.findall(teksti or "")}


def sama_tiedosto(tehtavan, pr_n):
    """Tehtavan polku osuu PR:n tiedostoon, jos se on sama tai PR-polun loppuosa (kokonaisina osina)."""
    return pr_n == tehtavan or pr_n.endswith("/" + tehtavan)


def tarkista(teksti, hae_avoimet, raja=RAJA_AVOIMIA, repot=OLETUS_REPOT):
    """(syy, huom): syy = miksi tehtava odottaa (None = saa alkaa); huom = lukuvirheen tyyppi tai "".
    hae_avoimet(repo) -> lista {"nro": int, "tiedostot": [polku, ...]} (voi nostaa poikkeuksen)."""
    if not on_pr_tehtava(teksti):
        return None, ""
    kohteet = tehtavan_repot(teksti, repot)
    if not kohteet:
        return None, ""
    polut = tehtavan_polut(teksti)
    viitteet = viitatut_prt(teksti)
    huom = []
    for repo in kohteet:
        try:
            avoimet = hae_avoimet(repo)
        except Exception as virhe:   # ei esta ajoa; vain tyyppi (viesti voi sisaltaa osoitteita tai otsakkeita)
            huom.append(f"{repo}: {type(virhe).__name__}")
            continue
        jatkettavat = {a["nro"] for a in avoimet} & viitteet
        if jatkettavat:
            continue   # tehtava jatkaa avointa PR:aa: sama PR paivittyy, uutta ei synny
        for a in avoimet:
            osumat = sorted(t for t in polut if any(sama_tiedosto(t, f) for f in a.get("tiedostot", ())))
            if osumat:
                return f"{repo}#{a['nro']} muuttaa jo tiedostoa {osumat[0]}: jatka sita PR:aa (viittaa #{a['nro']}) tai odota yhdistamista", ""
        if len(avoimet) >= raja:
            return f"{repo}: {len(avoimet)} avointa PR:aa (raja {raja}): odota yhdistamista tai jatka avointa PR:aa", ""
    return None, "; ".join(huom)


def hae_avoimet(repo, omistaja=OMISTAJA, hae=None, raja=None, hak=None):
    """Avoimet PR:t tiedostoineen: yksi GET listaan + yksi per PR (ETag-valimuisti: muuttumaton vastaus ei kuluta rajaa).
    Nostaa poikkeuksen, jos luku ei onnistu (RajaTaynna, HTTPError, ...)."""
    from agentti import github_luku   # myohainen tuonti, kuten silmukka.avoimet_prt
    import os
    hak = hak or os.path.expanduser(github_luku.VALIMUISTI_OLETUS)
    raja = raja or github_luku.Raja()
    hae = hae or (lambda url: github_luku.hae_json(url, raja, hak, user_agent="claudejono-sarjoitus")[0])
    pohja = f"https://api.github.com/repos/{omistaja}/{repo}/pulls"
    lista = hae(f"{pohja}?state=open&per_page=100")
    if not isinstance(lista, list):
        raise ValueError("ei lista")
    tulos = []
    for pr in lista:
        nro = pr.get("number")
        if not isinstance(nro, int) or isinstance(nro, bool):
            continue
        tiedostot = hae(f"{pohja}/{nro}/files?per_page=100")
        nimet = []
        for t in tiedostot if isinstance(tiedostot, list) else ():
            for avain in ("filename", "previous_filename"):   # uudelleennimetty: molemmat nimet ovat varattuja
                if isinstance(t.get(avain), str):
                    nimet.append(t[avain])
        tulos.append({"nro": nro, "tiedostot": nimet})
    return tulos
