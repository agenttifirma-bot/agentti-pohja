"""Paivakatsauksen poistumiskoodin paatos (vain stdlib, ei riippuvuuksia muihin moduuleihin).

Saanto:
- 0: viesti toimitettiin Telegramiin ja kaikki virhekoodit ovat sisaltokoodeja (SISALTOKOODIT alla).
  Virhe nakyy viestin Virhe:-rivilla, joten systemd-yksikon ei tarvitse olla failed-tilassa.
- 1: viestia ei toimitettu (dry-run, laheta_*, lukko_*, odottamaton_*) tai jokin koodi ei ole
  sisaltokoodi: asetus-, avain-, oikeus-, raja- tai palvelinvirhe (esim. asetus, llm_http_401, llm_http_429,
  llm_aikakatkaisu, llm_http_5xx, llm_yhteys, llm_virhe) tai tuntematon koodi. Uusi virhetyyppi ei saa kadota hiljaa, joten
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
})
# Aikakatkaisu ja HTTP 408/5xx ovat tarkoituksella virheita (1): toistuva LiteLLM-vika nakyy systemd:n failed-tilana.
# Niiden siirto sisaltokoodeiksi muuttaisi halytyskaytosta ja vaatii Tonyn paatoksen (tonylle.md 9.12.2026).

# Tietoisesti virheeksi (1) luokitellut llm.py:n koodit (testi varmistaa, etta jokainen llm.VIRHEKOODIT-koodi
# on jommassakummassa joukossa). llm_yhteys: LiteLLM alhaalla tai vaara osoite. llm_virhe: luokittelematon.
# llm_aikakatkaisu: ks. ylla. Kaikki llm_http_<N> (esim. 401, 429, 500, 503) ovat avain-, oikeus-, raja- tai palvelinvikoja.
VIRHEKOODIT_TIETOISESTI = frozenset({"llm_aikakatkaisu", "llm_yhteys", "llm_virhe"})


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
