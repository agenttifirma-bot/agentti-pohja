#!/usr/bin/env python3
"""Tarkistaa tehtavatiedostot ajurin omilla funktioilla ennen pushia, jotta puute nakyy heti eika vasta ajurin hylkayksena.

Kaytto: tools/tarkista_tehtava.py <tiedosto...>
Tarkistukset (saannot ovat ajurissa, eivat taalla):
- tiedostonimi (ajuri.kelvollinen_nimi) ja osa 'auto' pilvi-Clauden tehtavan nimessa (ajuri.pilvinimen_virhe)
- koko (ajuri.TEHTAVA_MAX_TAVUA)
- tavoiteportti (tavoite.hylkaysperuste): ensimmainen `Tavoite:`-rivi ratkaisee; pakollinen nimen paivayksesta TAVOITE_ALKAEN alkaen
- tehtavatarkastus (ajuri.tarkista_tehtava): Hyoty, Valmis kun, Pisteet tai Mittari, Todennus ja kelloportti
- nykytilaportti (nykytila.tehtavan_virhe): infraa luova tai korvaava tehtava vaatii rivin `Nykytila tarkistettu: <lahde> -> <mita loytyi>`
- kohderepo (rivi luetaan kuten sarjoitus.py lukee, listat ovat pr_kutsun): `Kohderepo:` ei saa nimeta repoa, johon PR-tyokalu ei
  avaa PR:aa (pr_kutsu.KIELLETYT_REPOT). Hyvaksytaan "ei"-alkuinen arvo, Gitea-repot, agenttifirma-docs (tulos docs-ulos-kansiosta)
  ja puuttuva rivi. Suluissa oleva selite ohitetaan. Ajurissa ei ole tata tarkistusta, joten se on vain tassa.
Ei kata: kirjoitusvirhetta repon nimessa, PR-sarjoitus, kaistan, mallin ja kayttorajojen valinta, itsesuunnittelun omat portit (silmukka.py) eika se, onko samalla
nimella jo tulos. OK tarkoittaa siis, etta ajuri ei hylkaa tehtavaa sisallon takia ja nimettyyn kohderepoon voi avata PR:n, ei sita, etta tehtava ajetaan heti.
Tuloste: yksi rivi per tiedosto, "OK tiedosto" tai "VIRHE tiedosto: puute; puute" (kaikki puutteet kerralla). Poistumiskoodi 0 = kaikki
kelpaavat, 1 = ainakin yksi hylataan, 2 = kayttovirhe tai tiedostoa ei voi lukea. Vain stdlib.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agentti import pr_kutsu  # noqa: E402
from claudejono import ajuri, nykytila, sarjoitus, tavoite  # noqa: E402

DOCS_REPO = "agenttifirma-docs"   # PR-tyokalu kieltaa, mutta tulos toimitetaan ajurin docs-ulos-kansiosta
EI_RE = re.compile(r"^[\s`*_]*ei\b", re.IGNORECASE)


def kohderepon_virhe(teksti):
    """Puute, jos `Kohderepo:`-rivi nimeaa repon, johon PR-tyokalu ei avaa PR:aa; muuten ""."""
    m = sarjoitus.KOHDEREPO_RE.search(teksti)
    if not m or EI_RE.match(m.group(1)):
        return ""
    arvo = re.sub(r"\([^()]*\)", " ", m.group(1))
    kielletyt = [r for r in pr_kutsu.KIELLETYT_REPOT
                 if r != DOCS_REPO and not pr_kutsu.sallittu_gitea_repo(r)
                 and re.search(r"(?<![\w.-])" + re.escape(r) + r"(?![\w-])", arvo, re.IGNORECASE)]
    if not kielletyt:
        return ""
    return (f"Kohderepo {', '.join(kielletyt)}: PR-tyokalu ei avaa PR:aa tahan repoon; "
            "pyyda tulos pakettina docs-ulos-kansioon (rivi: Kohderepo: ei (docs-ulos, ei PR:aa))")


def tarkista(polku):
    """Palauttaa kaikki puutteet yhtena tekstina ("; " valissa) tai "" jos tehtava kelpaa. OSError nousee kutsujalle."""
    nimi = os.path.basename(polku)
    with open(polku, "rb") as f:
        data = f.read(ajuri.TEHTAVA_MAX_TAVUA + 1)
    teksti = data[:ajuri.TEHTAVA_MAX_TAVUA].decode("utf-8", "replace")   # sama rajaus kuin ajurin _lue_teksti
    puutteet = []
    if not ajuri.kelvollinen_nimi(nimi):
        puutteet.append("tiedostonimi ei kelpaa (muoto PVM-NN-nimi.md, a-z A-Z 0-9 -)")
    puutteet.append(ajuri.pilvinimen_virhe(polku))
    if len(data) > ajuri.TEHTAVA_MAX_TAVUA:
        puutteet.append(f"tehtava yli {ajuri.TEHTAVA_MAX_TAVUA} tavua")
    if tavoite.pakollinen(nimi):
        puutteet.append(tavoite.hylkaysperuste(teksti))
    puutteet.extend(ajuri.tarkista_tehtava(nimi, teksti))
    puutteet.append(nykytila.tehtavan_virhe(nimi, teksti))
    puutteet.append(kohderepon_virhe(teksti))
    return "; ".join(p for p in puutteet if p)


def main(argv=None):
    tiedostot = list(sys.argv[1:] if argv is None else argv)
    if not tiedostot:
        print("kaytto: tarkista_tehtava.py <tiedosto...>", file=sys.stderr)
        return 2
    koodi = 0
    for polku in tiedostot:
        try:
            syy = tarkista(polku)
        except OSError as virhe:
            print(f"VIRHE {polku}: ei voi lukea ({type(virhe).__name__})")
            koodi = max(koodi, 2)
            continue
        if syy:
            print(f"VIRHE {polku}: {syy}")
            koodi = max(koodi, 1)
        else:
            print(f"OK {polku}")
    return koodi


if __name__ == "__main__":
    sys.exit(main())
