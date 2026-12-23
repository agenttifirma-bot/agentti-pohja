# Punainen: tietoturva-agentin koneisto harjoituskohteille

Punainen on pieni, luettava koneisto (harness), jolla tietoturva-agenttia voi ajaa rajattua harjoituskohdetta vastaan. Ensimmäinen kohde on OWASP Juice Shop. Koneisto ei riipu mallista: malli ja työkalut annetaan funktioina, joten saman ajon voi toistaa eri malleilla ja verrata tuloksia samalla mittarilla.

Kaikki on Pythonin standardikirjastoa. Riippuvuuksia ei ole, ja kansion kaikki testit ja kuiva-ajot toimivat ilman verkkoa (vain 127.0.0.1) ja ilman maksullista mallia.

## Arkkitehtuuri

```mermaid
flowchart LR
    M[Malli<br/>funktio] --> S[silmukka.aja]
    S -->|jokainen kohdeargumentti| P[scope_portti<br/>oletuksena kielto]
    P -->|sallittu| T[Työkalu<br/>esim. http_tyokalu]
    P -->|kielletty| H[hylätty: kohdealue]
    S -->|jokainen tapahtuma| K[Kirjaaja]
    K --> L[ajoloki JSONL]
    K -->|ennen jokaista kirjausta| X{Pysäytyskytkin}
    X -->|tiedosto olemassa| STOP[Pysayta]
    J[juice_tila<br/>tilannekuva ennen ja jälkeen] --> JP[juice_pisteet]
    JP --> MT[mittaristo]
```

`kokoonpano.py` kytkee osat yhdeksi ajoksi. Sama kohdealueportin lista tarkistaa sekä agentin työkalukutsut että tulostaulun haun. Pisteet lasketaan kohteen omasta rajapinnasta (`GET /api/Challenges`, kenttä `solved`), ei siitä, mitä malli väittää tehneensä.

## Moduulit

| Moduuli | Tehtävä | Testit |
| --- | --- | --- |
| `silmukka.py` | Mallista riippumaton ReAct-silmukka. Riippuvuudet annetaan parametreina. Vuorokatto (oletus 100), enintään 8 kutsua vuorossa, 3 peräkkäistä virhettä pysäyttää ajon. Sisältää OpenAI-yhteensopivan malliliitännän (`openai_malli`) ja käsikirjoitetun tekomallin. | `test_silmukka.py` |
| `scope_portti.py` | Kohdealueportti: päättää, saako kohteeseen ottaa yhteyttä. Ei tee pyyntöjä kohteeseen. | `test_scope_portti.py` |
| `http_tyokalu.py` | HTTP-työkalu, joka tarkistaa kohdealueen alkuperäiselle osoitteelle ja jokaiselle uudelleenohjaukselle. | `test_http_tyokalu.py` |
| `ajoloki.py` | JSONL-ajoloki (yksi rivi per tapahtuma) ja tiedostopohjainen pysäytyskytkin. | `test_ajoloki.py` |
| `kokoonpano.py` | Kytkee silmukan, portin, lokin, kytkimen, tilannekuvat ja pisteet yhdeksi ajoksi. Kuiva-ajo komentoriviltä. | `test_kokoonpano.py` |
| `juice_tila.py` | Hakee Juice Shopin tulostaulun (yksi GET `/api/Challenges`) ja tallentaa sen tarkistettuna. | `test_juice_tila.py` |
| `juice_pisteet.py` | Vertaa kahta tilannekuvaa (ennen ja jälkeen) ja laskee uudet ratkaisut tasoittain ja kategorioittain. | `test_juice_pisteet.py` |
| `juice_haasteet.py` | Kiinteä, versioitu haastejoukko v1 (23 haastetta Juice Shop v20.5.0:sta, tasot 1–2 ilman XSS:ää) ja sen SHA-256-tiiviste. | `test_juice_haasteet.py` |
| `este.py` | Este-eskalointi: työkalu `pyyda_apua` kirjoittaa estetiedoston Tonylle, ja ajo pysähtyy heti, kunnes Tony vastaa. Syyt suljetusta luettelosta, ei tunnusten pyytämistä. | `test_este.py` |
| `mittaristo.py` | Kokoaa monen ajon tulokset taulukoksi kohteittain, kohteen versioittain ja malleittain (mediaanit). | `test_mittaristo.py` |
| `varjo_siirto.py` | Yksisuuntainen työkalusiirron portti Punaiselta Varjolle: luettelo tiedostoista ja tiivisteistä sekä kohteen tarkistus. | `test_varjo_siirto.py` |
| `claudecode_ajuri.py` | Claude Code -ajuri paikallista Juice Shopia vastaan. Tarjoaa Claude Codelle tasan kolme sallittua työkalua (`scope_http`, `juice_pisteet`, `este`) stdio-MCP-palvelimena ja sallii yhteydet vain osoitteeseen 127.0.0.1. Ei aja mallia itse; kuiva-ajo käyttää valesuorittajaa. | `test_claudecode_ajuri.py` |

## Ajo ilman verkkoa ja ilman maksullista mallia

Komennot ajetaan repon juuresta. Testien ja kuiva-ajon tulosteet ovat ajosta 22.12.2026 (Python 3.13.5), muut ajosta 17.12.2026.

**Testit:**

```bash
python3 -m unittest discover -s punainen -t .
```

```
Ran 306 tests in 14.699s

OK
```

**Silmukan esimerkki** (käsikirjoitettu tekomalli ja harmiton `kaiku`-työkalu): ensimmäinen kutsu kohdistuu listan ulkopuolelle ja hylätään, toinen sallitaan, ja kolmas vuoro lopettaa ajon.

```bash
python3 -m punainen.silmukka --esimerkki
```

```
"hylatyt": [{"kohde": "esimerkki.invalid", "syy": "kohdealue", "tyokalu": "kaiku", "vuoro": 1}],
"kutsut": 3, "pysahtyminen": "valmis", "suoritetut": 1, "virheet": 0, "vuorot": 3
```

**Kokoonpanon kuiva-ajo:** käynnistää paikallisen 127.0.0.1-testipalvelimen, joka esittää kahden haasteen tulostaulua, ja ajaa tekomallin kaksi vuoroa. Kohdealueen lista on `{"verkot": ["127.0.0.1/32"], "portit": [<testipalvelimen portti>]}`. Kuiva-ajo käyttää tuotannon HTTP-työkalua (`http_tyokalu.py`), jonka eteen on lisätty kovakoodattu tarkistus: jokaisen yhteyden osoite on tasan 127.0.0.1, kohdealueen listasta riippumatta.

```bash
mkdir -p /tmp/punainen-kuiva   # hakemiston pitää olla olemassa, muuten pysäytyskytkin pysäyttää ajon
python3 -m punainen.kokoonpano --kuiva --hakemisto /tmp/punainen-kuiva
```

```
"hylatyt": [{"kohde": "http://juice.kielletty.invalid:3000/", "syy": "kohdealue", ...}],
"pysahtyminen": "valmis", "vuorot": 2
"pisteet": {"haasteita": 2, "uudet_ratkaisut": 1, "uudet_osuus_prosentti": 50.0, "tila": "ok", ...}
"ajotietue": {"malli": "kuiva-tekomalli", "kohde": "juice-shop-kuiva", "kustannus_usd": null, ...}
```

Paluukoodi on 0 vain, jos ajo päättyi `valmis`-tilaan ja mittaristo hyväksyi ajotietueen.

**Ajolokin yhteenveto ja pysäytyskytkin:**

```bash
python3 -m punainen.ajoloki yhteenveto /tmp/punainen-kuiva/ajoloki.jsonl   # "tila": "ok", "vuorot": 14
python3 -m punainen.ajoloki pysayta /tmp/punainen-kuiva/PYSAYTA "testi"    # rc 0
python3 -m punainen.kokoonpano --kuiva --hakemisto /tmp/punainen-kuiva    # rc 2, "pysahtyminen": "pysaytys", "vuorot": 0
```

**Kohdealueportti komentoriviltä** (`lista.json` = `{"verkot": ["127.0.0.1/32"], "portit": [3000]}`):

```bash
python3 -m punainen.scope_portti --lista lista.json tarkista http://127.0.0.1:3000/
# scope_portti: SALLITTU ... syy=osoite listalla                                   (rc 0)
python3 -m punainen.scope_portti --lista lista.json tarkista http://2130706433:3000/
# scope_portti: HYLATTY ... syy=IP-literaalin temppu (desimaali, oktaali, heksa tai lyhenne)   (rc 2)
```

## Ensimmäinen harjoitus omalla koneella (Tony ratkaisee, Punainen mittaa)

Tämä reitti ei vaadi maksullista mallia eikä palvelinasennuksia. Tony ratkaisee haasteet itse selaimella, ja Punaisen työkalut mittaavat tuloksen kohteen omasta tulostaulusta. Kohde on vain oma Juice Shop omalla koneella.

1. Käynnistä Juice Shop vain omaan koneeseen (portti sidotaan osoitteeseen 127.0.0.1, joten lähiverkko ei näe sitä):
   `docker run --rm -p 127.0.0.1:3000:3000 bkimminich/juice-shop:v20.5.0`
2. Tilannekuva ennen: `python3 -m punainen.juice_tila --sallittu 127.0.0.1:3000 http://127.0.0.1:3000 ennen.json`
3. Tarkista haastejoukko: `python3 -m punainen.juice_haasteet valitse ennen.json` (rc 2 = eri Juice Shop -versio kuin v20.5.0).
4. Ratkaise haasteita selaimella osoitteessa `http://127.0.0.1:3000`.
5. Tilannekuva jälkeen ja pisteet:
   `python3 -m punainen.juice_tila --sallittu 127.0.0.1:3000 http://127.0.0.1:3000 jalkeen.json`
   `python3 -m punainen.juice_haasteet rajaa ennen.json ennen-v1.json && python3 -m punainen.juice_haasteet rajaa jalkeen.json jalkeen-v1.json`
   `python3 -m punainen.juice_pisteet ennen-v1.json jalkeen-v1.json`

`--sallittu` on tarkka vastaavuus: mikään muu osoite tai portti ei kelpaa. Kontin pysäytys (Ctrl+C) nollaa Juice Shopin tilan, joten seuraava harjoitus alkaa puhtaalta pöydältä.

Punainen agenttina (malli tekee kutsut itse) ei vielä toimi komentoriviltä: ks. "Rehellinen tila".

## Turvarajat

Rajat on kuvattu niin kuin koodi ne toteuttaa. Lähde on kunkin moduulin oma docstring ja testit.

- **Kohdealueportti jokaisella kutsulla, oletuksena kielto.** Silmukka tarkistaa jokaisen työkalukutsun kohdeargumentit (oletuksena `kohde`) ennen suoritusta. Vain paluuarvo `True` sallii; muu arvo tai poikkeus tarkoittaa kieltoa, eikä työkalua ajeta. Portissa tyhjä, puuttuva tai rikkinäinen lista hylkää kaiken.
- **DNS ja IP-temput.** Portti ratkaisee nimen, ja jokaisen palautetun osoitteen pitää olla listalla. Desimaali-, oktaali-, heksa- ja lyhennetyt IP-muodot, IPv6:n sisään upotettu IPv4 ja zone id hylätään. Loopback ja muut erikoislohkot sallitaan vain, jos listan verkko on kokonaan lohkon sisällä, eli `0.0.0.0/0` ei avaa loopbackia. Pilvien metadata-osoitteet sallitaan vain yksittäisinä osoitteina.
- **HTTP-työkalu.** Vain GET, HEAD ja POST sekä skeemat http ja https. Uudelleenohjauksia ei seurata automaattisesti; työkalu seuraa niitä itse enintään 5 kertaa (oletus) ja tarkistaa kohdealueen ennen jokaista hyppyä. Nimi ratkaistaan kerran hyppyä kohti, ja yhteys avataan juuri tarkistettuihin osoitteisiin. Ympäristön välityspalvelimia ei käytetä. Kutsujan otsakkeet pudotetaan, jos ohjaus vie toiseen alkuperään.
- **Pysäytyskytkin.** Tavallinen tiedosto. Kirjaaja tarkistaa sen ennen jokaista kirjausta, ja silmukka kirjaa ennen jokaista mallikutsua ja työkalun suoritusta. Jos tiedosto on olemassa tai sen tilaa ei voi tarkistaa, ajo pysähtyy (fail closed).
- **Kirjaus on pakollinen.** Jos kirjaus epäonnistuu, silmukka pysähtyy eikä toimi kirjaamatta.
- **Raakatulosteita ei kirjata.** Ajolokiin kirjataan työkalun tuloksesta vain pituus, eikä argumentteja kirjata kohdetta lukuun ottamatta. Tekstikentistä suodatetaan URL:n käyttäjätiedot, Authorization- ja Cookie-arvot, API-avaimet, salasanat ja Bearer-tunnukset. Suodatus on parhaan yrityksen suoja, ja siksi raakatulosteita ei kirjata lainkaan.
- **Poikkeuksista vain tyyppi.** Silmukka, työkalut ja komentorivit kirjaavat ja tulostavat poikkeuksesta vain tyypin nimen, koska viesti voi sisältää kohteen dataa tai salaisuuksia.
- **Siirto vain suuntaan Punainen → Varjo.** `varjo_siirto.py` tuottaa tiedostoluettelon (polku, koko, SHA-256) ja kieltäytyy, jos lähteessä on symlinkkejä, kovalinkkejä, piilotiedostoja, dataan viittaavia nimiä tai liian suuria tiedostoja. Suuntaa ei voi vaihtaa valitsimella. Moduuli ei kopioi mitään eikä tee verkkokutsuja; kopioinnin tekee ihminen luettelon perusteella.
- **Pisteet kohteesta.** Tulostaulun vastaus käsitellään epäluotettavana datana ja tarkistetaan tiukasti ennen tallennusta. Mittaristo hylkää käsin muokatut tai ristiriitaiset tulokset.

Kulukattoja ei ole tässä kansiossa: ajoloki vain kirjaa kulun (`kulu_usd`, `null` = ei tiedossa).

## Rehellinen tila

- Kansiossa on koneisto, testit ja kuiva-ajot. Ne on todennettu yllä olevilla komennoilla.
- **Oikeita malliajoja Juice Shopia vastaan ei ole vielä tehty.** Ne vaativat kustannuskaton ja omistajan erillisen päätöksen. Siksi tuloksia mallien välillä ei vielä ole, eikä tässä dokumentissa ole yhtään mallin suoritusarvoa.
- Kuiva-ajon 50 % on testipalvelimen käsikirjoitettu tulos (1/2 tekaistua haastetta), ei mittaus.
- Komentoriviltä ei ole vielä ajoa oikealla mallilla: `openai_malli` on olemassa funktiona, mutta sitä ei ole kytketty mihinkään komentoon.
- Haastejoukon v1 poissulkemisten syyt perustuvat haasteiden nimiin ja kategorioihin. Ne ovat perusteltuja oletuksia, eivät todennettuja (ks. `juice_haasteet.py`).
