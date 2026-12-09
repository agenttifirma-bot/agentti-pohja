# PR #581: käsin tehtävä käyttöönotto tuotantokopioon

Tuotantokopio `/opt/agentscope/paivakatsaus` on rootin omistama erillinen git-repo (ei etärepoa). Siihen ei synkronoida mitään automaattisesti:

- `git -C /opt/agentscope/paivakatsaus remote -v` on tyhjä.
- Ajastimista vain `docs-pull.timer` hakee koodia, ja se koskee hakemistoa `/opt/agenttifirma-docs`.
- `paivakatsaus.service` ajaa pelkän komennon `run.py --send` eikä aja testejä ennen käynnistystä.
- Repon työnkuluissa (`.github/workflows/`) ei ole käyttöönottoa CT115:een.

Muutos otetaan siis käyttöön vain näillä käsin tehtävillä vaiheilla. Jos vaiheet jäävät tekemättä, tuotanto toimii kuten ennen.

## 0. Snapshot

Ota ensin snapshot hostilta: `pct snapshot 115 ennen-paivakatsaus-581`.

## 1. Kopioitavat tiedostot (rootina CT115:ssä)

    cd /opt/agentscope/paivakatsaus
    git status --short          # run.py ja llm.py ovat jo muutettuja (ei commitoitu), siksi varmuuskopiot
    for f in run.py tests/test_run.py tests/test_injection.py; do cp "$f" "$f.ennen-581"; done
    cp <repo>/paivakatsaus/paluukoodi.py .
    cp <repo>/paivakatsaus/run.py .

Kopioi molemmat tiedostot. Jos kopioit vain `run.py`:n, ajo ei kaadu. Se käyttää silloin vanhaa sääntöä (virhekoodit antavat 1) ja kirjoittaa virhekoodien yhteydessä varoituksen "paluukoodi.py puuttuu".
`llm.py` on repossa ja tuotannossa sama (tarkistettu `diff`-komennolla 9.12.2026), joten sitä ei tarvitse kopioida.

## 2. Tuotantokopion testien odotusarvot (yhdeksän riviä)

Uusi sääntö antaa koodin 0, kun viesti lähti ja virheet koskivat vain sisältöä. Näiden testien odotusarvo muutetaan arvosta 1 arvoon 0:

| Tiedosto:rivi | Testi | Muutos |
|---|---|---|
| tests/test_run.py:127 | test_ehdotusten_luonti_epaonnistuu_viesti_ilman_ehdotusosiota | `self.ajo(laheta=True), 1)` → `0)` |
| tests/test_run.py:163 | test_collector_virhe_antaa_varaviestin_ilman_mallikutsua | `..., keraa=keraa), 1)` → `0)` |
| tests/test_run.py:173 | test_collectorin_poikkeus_antaa_varaviestin | `..., keraa=keraa), 1)` → `0)` |
| tests/test_run.py:180 | test_virheellinen_mallin_vastaus_antaa_varaviestin | `...("ei json"))), 1)` → `0)` |
| tests/test_run.py:187 | test_katkennut_mallin_vastaus_antaa_varaviestin | `...finish="length"))), 1)` → `0)` |
| tests/test_run.py:192 | test_katkaisu_5000_raja_lahettaa_virhekoodin_ja_lokitiivistelman_telegramiin | `...completion=5000))), 1)` → `0)` |
| tests/test_run.py:218 | test_profiilivirhe_ei_kayta_mallia_ja_lahettaa_varaviestin | `self.ajo(laheta=True), 1)` → `0)` |
| tests/test_injection.py:142 | test_mallin_vastaanottajakentta_hylataan_ja_varaviesti_lahtee_oikeaan_chattiin | `assertEqual(koodi, 1)` → `assertEqual(koodi, 0)` |
| tests/test_injection.py:150 | test_mallin_proosavastaus_komennoilla_hylataan | `assertEqual(koodi, 1)` → `assertEqual(koodi, 0)` |

Sama komentoina (rivinumerot tuotantokopion tilasta 9.12.2026, tarkista ensin `git diff` -komennolla):

    sed -i '127s/), 1)/), 0)/;163s/), 1)/), 0)/;173s/), 1)/), 0)/;180s/), 1)/), 0)/;187s/), 1)/), 0)/;192s/), 1)/), 0)/;218s/), 1)/), 0)/' tests/test_run.py
    sed -i '142s/assertEqual(koodi, 1)/assertEqual(koodi, 0)/;150s/assertEqual(koodi, 1)/assertEqual(koodi, 0)/' tests/test_injection.py

Aikakatkaisun ja HTTP 5xx -virheiden testit (esim. test_aikakatkaisu_120.py) eivät muutu, koska nämä koodit antavat edelleen 1.

## 3. Tarkistus

    cd /opt/agentscope/paivakatsaus && python3 -B -m unittest discover -s tests

Tuloksen pitää olla sama kuin ennen muutosta. Tilapäisessä kopiossa (ilman profiili-hakemistoa) ennen ja jälkeen jäi samat kolme ympäristöstä johtuvaa virhettä, eikä uusia tullut.

## 4. Peruminen

    cd /opt/agentscope/paivakatsaus
    for f in run.py tests/test_run.py tests/test_injection.py; do cp "$f.ennen-581" "$f"; done
    rm paluukoodi.py

Älä käytä komentoa `git checkout`, koska tuotantokopion `run.py`:ssä on jo ennestään muutoksia, joita ei ole commitoitu.
