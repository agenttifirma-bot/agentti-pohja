"""Paivakatsauksen poistumiskoodin paatos (vain stdlib, ei riippuvuuksia muihin moduuleihin).

Saanto:
- 0: viesti toimitettiin Telegramiin ja kaikki virhekoodit ovat sisaltokoodeja (SISALTOKOODIT alla).
  Virhe nakyy viestin Virhe:-rivilla, joten systemd-yksikon ei tarvitse olla failed-tilassa.
- 1: viestia ei toimitettu (dry-run, laheta_*, lukko_*, odottamaton_*) tai jokin koodi ei ole
  sisaltokoodi: asetus-, avain-, oikeus- tai rajavirhe (esim. asetus, llm_http_401, llm_http_429,
  llm_yhteys, llm_virhe) tai tuntematon koodi. Uusi virhetyyppi ei saa kadota hiljaa, joten
  sisaltokoodit luetellaan yksitellen eika jokerimerkkia kayteta.
- 3: viesti lahti, mutta lukkoa ei voitu kirjoittaa (LAHETETTY_ILMAN_LUKKOA).

Dry-run (ei --send) antaa siis 1, jos koodeja on: ajo tulosti viestin, mutta ei toimittanut sita.
"""

OK, VIRHE, LAHETETTY_ILMAN_LUKKOA = 0, 1, 3

# Sisaltokoodit: vika koskee vain viestin sisaltoa (lahde tai malli), ja viesti kertoo sen itse.
SISALTOKOODIT = frozenset({
    "collector_virhe", "profiili_virhe", "ehdotukset_virhe",
    # mallin vastaus oli tyhja, katkaistu, ei JSONia tai ei skeeman mukainen
    "llm_vastaus_tyhja", "llm_vastaus_katkaistu", "llm_vastaus_ei_json", "llm_skeema",
    # ohimenevat palvelinviat: aikakatkaisu ja 5xx-yhdyskaytavavirheet
    "llm_aikakatkaisu", "llm_http_408", "llm_http_500", "llm_http_502", "llm_http_503", "llm_http_504",
})

# Tietoisesti virheeksi (1) luokitellut llm.py:n koodit (testi varmistaa, etta jokainen llm.VIRHEKOODIT-koodi
# on jommassakummassa joukossa). llm_yhteys: LiteLLM alhaalla tai vaara osoite. llm_virhe: luokittelematon.
# Muut llm_http_<N> (esim. 400, 401, 402, 403, 404, 429) ovat avain-, oikeus-, malli- tai rajavikoja.
VIRHEKOODIT_TIETOISESTI = frozenset({"llm_yhteys", "llm_virhe"})


def on_sisaltokoodi(koodi):
    return isinstance(koodi, str) and koodi in SISALTOKOODIT


def paluukoodi(koodit, lahetetty, ilman_lukkoa=False):
    """koodit: virhekoodilista; lahetetty: lahetys onnistui eika _toimita lisannyt virhekoodia (dry-run: False);
    ilman_lukkoa: viesti lahti, mutta lukkoa ei voitu kirjoittaa."""
    if ilman_lukkoa:
        return LAHETETTY_ILMAN_LUKKOA
    if not koodit:
        return OK
    if lahetetty and all(on_sisaltokoodi(k) for k in koodit):
        return OK
    return VIRHE
