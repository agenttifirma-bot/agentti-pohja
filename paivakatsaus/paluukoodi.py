"""Paivakatsauksen poistumiskoodin paatos (vain stdlib, ei riippuvuuksia muihin moduuleihin).

Saanto:
- 0: viesti lahti (tai ajo on dry-run) ja kaikki virhekoodit koskevat vain sisaltoa
  (collector_virhe, profiili_virhe, ehdotukset_virhe, llm_*). Virhe nakyy viestin Virhe:-rivilla.
- 1: viestin toimitus ei onnistunut tai on epavarma (laheta_*, lukko_*, odottamaton_*, asetus)
  tai koodi on tuntematon (uusi virhetyyppi ei saa kadota hiljaa).
- 3: viesti lahti, mutta lukkoa ei voitu kirjoittaa (LAHETETTY_ILMAN_LUKKOA).
"""
import re

OK, VIRHE, LAHETETTY_ILMAN_LUKKOA = 0, 1, 3

_SISALTO_TARKKA = frozenset({"collector_virhe", "profiili_virhe", "ehdotukset_virhe"})
_SISALTO_LLM = re.compile(r"llm_[a-z0-9_]+")


def on_sisaltokoodi(koodi):
    return isinstance(koodi, str) and (koodi in _SISALTO_TARKKA or _SISALTO_LLM.fullmatch(koodi) is not None)


def paluukoodi(koodit, lahetetty, ilman_lukkoa=False):
    """koodit: virhekoodilista; lahetetty: viesti toimitettiin (tai dry-run tulosti sen); ilman_lukkoa: lahti ilman lukkoa."""
    if ilman_lukkoa:
        return LAHETETTY_ILMAN_LUKKOA
    if not koodit:
        return OK
    if lahetetty and all(on_sisaltokoodi(k) for k in koodit):
        return OK
    return VIRHE
