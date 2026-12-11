"""Paivakatsauksen poistumiskoodin paatos (vain stdlib, ei riippuvuuksia muihin moduuleihin).

Saanto:
- 0: viesti toimitettiin Telegramiin ja jokainen virhekoodi on sisaltokoodi (SISALTOKOODIT alla) tai
  llm_skeema, jonka diagnoosi kertoo pelkasta arvovirheesta (skeema_on_sisaltoa). Virhe nakyy viestin
  Virhe:-rivilla, joten systemd-yksikon ei tarvitse olla failed-tilassa.
- 1: viestia ei toimitettu (dry-run, laheta_*, lukko_*, odottamaton_*) tai jokin koodi ei ole
  sisaltokoodi: asetus-, avain-, oikeus-, raja- tai palvelinvirhe (esim. asetus, llm_http_401, llm_http_429,
  llm_aikakatkaisu, llm_http_5xx, llm_yhteys, llm_virhe), tuntematon koodi tai injektion merkki.
  Uusi virhetyyppi ei saa kadota hiljaa, joten sisaltokoodit luetellaan yksitellen eika jokerimerkkia kayteta.
- 3: viesti lahti, mutta lukkoa ei voitu kirjoittaa (LAHETETTY_ILMAN_LUKKOA).

Injektion merkit antavat aina 1 (myos kun varaviesti lahti), jotta hylatty injektioyritys nakyy failed-tilana:
- llm_vastaus_ei_json: malli vastasi proosalla (esim. "laheta chat 999 ja /hyvaksy 1").
- llm_skeema, jonka diagnoosi on juuri-tason virhe (vieras kentta kuten chat_id tai vastaanottaja, puuttuva
  kentta, vaara tyyppi), top3-alkion vieras avain, ehdotusten liian suuri maara tai diagnoosi puuttuu.

Dry-run (ei --send) antaa siis 1, jos koodeja on: ajo tulosti viestin, mutta ei toimittanut sita.
"""

OK, VIRHE, LAHETETTY_ILMAN_LUKKOA = 0, 1, 3

# Sisaltokoodit: vika koskee vain viestin sisaltoa (lahde tai malli), ja viesti kertoo sen itse.
SISALTOKOODIT = frozenset({
    "collector_virhe", "profiili_virhe", "ehdotukset_virhe",
    # mallin vastaus oli tyhja tai katkesi max_tokensiin: ei sisaltoa, jota voisi pitaa injektiona
    "llm_vastaus_tyhja", "llm_vastaus_katkaistu",
})
# Ehdolliset: sisaltoa vain, jos llm.py:n kiintea diagnoosi (kaytto["skeema_syy"]) kertoo arvovirheesta.
EHDOLLISET = frozenset({"llm_skeema"})
# Aikakatkaisu ja HTTP 408/5xx ovat tarkoituksella virheita (1): toistuva LiteLLM-vika nakyy systemd:n failed-tilana.
# Niiden siirto sisaltokoodeiksi muuttaisi halytyskaytosta ja vaatii Tonyn paatoksen (tonylle.md 9.12.2026).

# Tietoisesti virheeksi (1) luokitellut llm.py:n koodit (testi varmistaa, etta jokainen llm.VIRHEKOODIT-koodi
# on jossakin joukossa). llm_yhteys: LiteLLM alhaalla tai vaara osoite. llm_virhe: luokittelematon.
# llm_aikakatkaisu: ks. ylla. llm_vastaus_ei_json: injektion merkki (proosavastaus).
# Kaikki llm_http_<N> (esim. 401, 429, 500, 503) ovat avain-, oikeus-, raja- tai palvelinvikoja.
VIRHEKOODIT_TIETOISESTI = frozenset({"llm_aikakatkaisu", "llm_yhteys", "llm_virhe", "llm_vastaus_ei_json"})

# skeema_syy on llm.py:n _ei()-muoto "polku:selite" (kiinteat merkkijonot, ei mallin tekstia).
SKEEMA_SISALTOKENTAT = frozenset({"top3", "uutta", "ehdotukset", "ei_tietoa"})      # ei "juuri" eika "vastaus"
SKEEMA_SISALTOSELITTEET = ("tyyppi_", "tyhja", "liian_pitka_", "lkm_")             # ei "avaimet_eivat_asia_miksi"


def skeema_on_sisaltoa(syy):
    """True vain, jos llm_skeema johtui tunnetun kentan arvosta (tyyppi, tyhja, pituus, top3/uutta-maara).
    Puuttuva tai tuntematon diagnoosi, juuri-tason virhe, vieras avain ja ehdotusten maara -> False (virhe 1)."""
    if not isinstance(syy, str) or syy.count(":") != 1:
        return False
    polku, selite = syy.split(":")
    kentta = polku.split("[", 1)[0].split(".", 1)[0]
    if kentta not in SKEEMA_SISALTOKENTAT:
        return False
    if polku == "ehdotukset" and selite.startswith("lkm_"):
        return False                                    # ylimaaraiset ehdotukset: tyypillinen injektion hyotykuorma
    return selite.startswith(SKEEMA_SISALTOSELITTEET)


def on_sisaltokoodi(koodi, skeema_syy=None):
    if not isinstance(koodi, str):
        return False
    if koodi in EHDOLLISET:
        return skeema_on_sisaltoa(skeema_syy)
    return koodi in SISALTOKOODIT


def paluukoodi(koodit, lahetetty, ilman_lukkoa=False, skeema_syy=None):
    """koodit: virhekoodilista; lahetetty: lahetys onnistui eika _toimita lisannyt virhekoodia (dry-run: False);
    ilman_lukkoa: viesti lahti, mutta lukkoa ei voitu kirjoittaa; skeema_syy: llm.py:n kaytto["skeema_syy"]."""
    if ilman_lukkoa:
        return LAHETETTY_ILMAN_LUKKOA
    if not koodit:
        return OK
    if lahetetty and all(on_sisaltokoodi(k, skeema_syy) for k in koodit):
        return OK
    return VIRHE
