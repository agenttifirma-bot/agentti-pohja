# Kontin 126 OpenClaw-koeympäristö (koe126)

**Sääntö: kontin 126 tilaa muuttavat komennot (tunnukset, asetukset, `models auth`, `config set`) kokeillaan tässä ympäristössä ennen kuin ne annetaan Tonylle.**

Syy on virhelokin merkintä 12.12.2026. Suunnitelman `paste-token`-komento kertakopiota vastaan hylättiin kontissa 126 virheellä "CLI and installed Gateway service use different config paths". Jonon paikallisessa kokeessa ei ollut asennettua Gateway-palvelua, joten OpenClaw'n tilakansiotarkistus ei lauennut, ja koe näytti virheellisesti onnistuneen.

## Mitä ympäristö sisältää

`rakenna.sh` rakentaa annettuun hakemistoon (`--juuri`) kontin 126 rakenteen etuliitteen alle:

| Kontissa 126 | Koeympäristössä |
|---|---|
| `/etc/openclaw/openclaw.json` (0640) | `JUURI/etc/openclaw/openclaw.json` (0640) |
| `/etc/openclaw/ymparisto.env` (`OPENCLAW_CONFIG_PATH`, `OPENCLAW_STATE_DIR`, `OPENCLAW_CONFIG_READONLY=1`) | sama sisältö etuliitteellä |
| `/etc/openclaw/openclaw.env` (avaimet) | valeavaimet ja satunnainen Gateway-tunnus |
| `/etc/systemd/user/openclaw-gateway.service` | sama unit etuliitteellä |
| tilakansio `/home/openclaw/.openclaw` | `JUURI/home/openclaw/.openclaw` |
| `oc`, suunnitelman `ockerta` | `JUURI/bin/oc`, `JUURI/bin/ockerta` |
| OpenClaw 2026.12.5, Node 24.23.0 | samat versiot; tiivisteet tarkistetaan latauksessa (valmiista `--node`- ja `--openclaw`-hakemistoista tarkistetaan vain versio) |

Gatewayta hallitaan komennolla `JUURI/bin/gw kaynnista|pysayta|tila`.

## Kaksi taustaa

- **systemd** (`--systemd`): unit linkitetään käyttäjän oikeaan systemd --user -manageriin (`systemctl --user link`), mutta sitä ei käynnistetä. Tämä vastaa 12.12. tilannetta: palvelu on asennettu ja pysäytetty. Tausta vaatii toimivan käyttäjän systemd-managerin. Se toimii esimerkiksi kertakäyttöisessä kontissa tavallisella käyttäjällä, jolla on `loginctl enable-linger`.
- **jono** (oletus): CT115:n jonokäyttäjällä ei ole systemd-manageria. Sen cgroupia ei ole delegoitu, joten `systemd --user` kaatuu `mkdir …/init.scope` -kutsuun (EACCES). Gateway ajetaan silloin samasta unit-tiedostosta (`koe126_ymparisto.py aja`), jolloin ympäristömuuttujat ovat samat kuin unitissa. Asennetun palvelun polkuvertailu tehdään OpenClaw'n omalla funktiolla `compareCliGatewayStateDirs` unitin ympäristöstä (`vertaa_asennettu.mjs`). Ainoastaan systemd-väylän lukeminen on korvattu.

## Käyttö

```bash
cd agentti-pohja/isanta/openclaw/koe126
bash rakenna.sh --juuri /opt/agentscope/tyo/k2/_koe126          # lataa Noden ja OpenClaw'n, tarkistaa tiivisteet
bash toistotesti.sh --juuri /opt/agentscope/tyo/k2/_koe126      # viimeinen rivi TOISTOTESTI: OK
/opt/agentscope/tyo/k2/_koe126/bin/ockerta models auth list     # oma kokeiltava komento
bash rakenna.sh --pura --juuri /opt/agentscope/tyo/k2/_koe126   # pysäyttää Gatewayn ja poistaa ympäristön
```

Skriptiä ei ajeta rootina. Se ei kosketa konttiin 126, palomuuriin tai oikeisiin tunnuksiin.

## Toistotesti

| Vaihe | Tilanne | Odotus |
|---|---|---|
| V0 | Gateway pysäytetty, kertakopio (12.12. vaihe A4) | systemd: hylkäys "installed Gateway service use different config paths". jono: pelkkä varoitus "could not be verified" (tämä on 12-06-kokeen sokea piste). |
| V1 | Gateway käynnissä, kertakopio | hylkäys "live Gateway use different config paths", ei kirjoituksia |
| V2 | Gateway käynnissä, samat polut | ei polkuhylkäystä; OpenClaw vaatii pysäytetyn Gatewayn (offline-only) |
| V3 | Gateway pysäytetty, samat polut (12.12. kolmas yritys) | esto läpäistään; 74 merkin valetunnus hylätään lyhyenä (vähintään 80) |
| V4 | asennetun palvelun vertailu unitin ympäristöstä | kertakopio: refuse "installed Gateway service … different config paths"; samat polut: allow |
| V5 | jäljet | tavallisella ei ole Anthropic-profiilia (`models auth list`), valetunnusta ei ole selväkielisenä, kertakopio on poistettu |
| V6 | Gateway pysäytetty, samat polut, 84 merkin valetunnus, `etc/openclaw` vain luku (kuten openclaw-käyttäjälle kontissa) | komento kaatuu asetuksen kirjoitukseen ("Permission denied", rc=1), mutta profiili `anthropic:manual` jää tallennetuksi: **osittainen tila** |

Viimeinen rivi on systemd-taustalla `TOISTOTESTI: OK`. Jono-taustalla rivi on `TOISTOTESTI: OSITTAINEN` ja paluuarvo 3, koska asennetun palvelun hylkäys ei toistu CLI:ssä ilman systemd:tä.

**V4 ei ole täysi toisto.** Se todistaa vain OpenClaw'n vertailufunktion. Palvelun ympäristön lukeminen systemd-väylältä (D-Bus, EnvironmentFiles) on korvattu tiedostolla `koe126_ymparisto.py`. Sen todentaa vain systemd-taustan V0.

**V6:n opetus kontille:** "esto läpäistään" ei tarkoita, että komento onnistuu kontissa. Jos `paste-token` ajetaan openclaw-käyttäjänä Gatewayn omalla asetuspolulla, tunnus tallentuu, mutta asetuksen päivitys kaatuu. Kertakopiota taas estää asennetun palvelun tarkistus. Toimiva tapa on vielä auki. Kokeile valittu komento tässä ympäristössä ennen kuin annat sen Tonylle.

## Rajat ja erot konttiin

- Koeympäristössä on yksi käyttäjä. Kontin jako `root:openclaw` (root omistaa asetukset, openclaw saa vain lukea) ei toistu, joten "asetus ei ole kirjoitettavissa" -virheet näkyvät vain kontissa tai systemd-taustalla erillisellä käyttäjällä.
- Unitissa on `Environment=HOME=…`, jota kontin unitissa ei ole. Se pitää työtilapolut (`~/.openclaw/workspace-*`) koeympäristön sisällä. V4 poistaa HOMEn ennen vertailua, jotta tulos riippuu vain EnvironmentFile-arvoista kuten kontissa.
- Tunnus syötetään putkella, Tony syöttää sen päätteessä. Tarkistus on sama, mutta kopioinnin vaikutusta pituuteen ei testata.
- Gateway kuuntelee vain osoitetta 127.0.0.1 satunnaisessa portissa. Kontissa on oma osoite ja portti 18789.
- Asetus on suppea: agentit `tavallinen` ja `yksityinen`, ei lisäosia eikä hiekkalaatikkoa. Jos kokeiltava komento riippuu muista asetuksista, kopioi kontin asetus ilman salaisuuksia tiedostoon `JUURI/etc/openclaw/openclaw.json` ja aja `JUURI/bin/oc config validate`.
- Jono-taustalla V0 ei voi antaa samaa hylkäystä kuin kontti, koska OpenClaw lukee asennetun palvelun polut vain systemd-väylältä. V4 tarkistaa saman vertailun OpenClaw'n omalla koodilla. Täysi toisto vaatii systemd-taustan.
