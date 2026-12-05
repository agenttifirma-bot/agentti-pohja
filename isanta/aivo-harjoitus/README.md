# Aivon harjoitusympäristön isäntäskriptit (R3)

Nämä skriptit rakentavat Aivon eristetyn harjoitusympäristön Proxmox-isännälle: kolme sisäistä siltaa, oman nft-taulun, ajokontin ja kohdekontin sekä estotestit. Suunnitelma on docs-repossa: `claude-jono/suunnitelmat/aivo-oppimistiimi-rakennus.md` §1 (Eristetty ajoympäristö) ja vaiheistus `aivo-rakennus-3-kehitys.md` (R3).

Skriptit ajetaan isännällä rootina ja vain bashilla. Ne kirjoitettiin ajoissa 2026-12-05-06, -08 ja -09 (docs-repo `claude-jono/tulokset/`). Niitä ei ole vielä ajettu `--aja`-tilassa.

## Tiedostot

| Tiedosto | Tehtävä |
|---|---|
| `yhteiset.sh` | Yhteiset funktiot (tila, loki, ajolukko, tarkistukset). Ei aja mitään itse. |
| `luo-ajoverkko.sh` | Luo ohjaus-, ajo- ja kohdesillan sekä nft-taulun `aivo_ajoverkko`. |
| `luo-ajokontti.sh` | Luo ajokontin (unprivileged Debian 13, vain ajosillassa). |
| `luo-kohdekontti.sh` | Luo kohdekontin ja asentaa harjoitussovelluksen ilman internetyhteyttä. |
| `estotestit.sh` | Todistaa sallitut ja kielletyt suunnat. Ei muuta mitään. |
| `puhdas.sh` | Ottaa tilannekuvan `puhdas` molemmista konteista kerran luonnin jälkeen. |
| `nollaa.sh` | Palauttaa kontit tilannekuvaan `puhdas` ennen jokaista harjoitusta. |
| `peru-kontit.sh` | Pysäyttää kontit ja sulkee käytön. Ei poista kontteja. |
| `peru-ajoverkko.sh` | Poistaa luo-ajoverkko.sh:n sillat, taulun ja tiedostot. |

## Ajojärjestys

Rakennus:

1. `luo-ajoverkko.sh`
2. `luo-ajokontti.sh`
3. `luo-kohdekontti.sh`
4. `estotestit.sh`: kaikkien rivien pitää olla OK ennen R4:ää.
5. `puhdas.sh`: kerran, kun estotestit ovat menneet läpi.

Ennen jokaista harjoitusta ajetaan `nollaa.sh`.

Peruutus:

1. `peru-kontit.sh`
2. `peru-ajoverkko.sh`

## Aja ensin kuivana

Aja jokainen skripti ensin valitsimella `--kuiva`. Kuiva-ajo tulostaa jokaisen komennon rivillä `KUIVA + ...` eikä muuta mitään. Lue tuloste ja vasta sitten aja sama komento valitsimella `--aja`. Ilman valitsinta skripti pysähtyy.

Ennen ensimmäistä `--aja`-ajoa ota tilannekuva kontista 122, esimerkiksi `pct snapshot 122 ennen-aivo-r3`. Isännän verkkoasetuksista ei voi ottaa tilannekuvaa `pct`:llä. Siksi `luo-ajoverkko.sh` tallentaa ennen muutosta interfaces-tiedoston, osoitteet, reitit ja nft-säännöt kansioon `/root/aivo-kontit/ajoverkko/ennen-<aika>` ja peruu omat muutoksensa, jos ajo kaatuu kesken. Aja verkkoskriptit mieluiten tmuxissa, jotta yhteyden katkeaminen ei keskeytä ajoa.

Lokit menevät kansioon `/root/aivo-kontit/loki/` (muutettavissa muuttujalla `AIVO_KONTIT_DIR`). Ajolukko estää kahden skriptin yhtäaikaisen ajon.

## Pakolliset parametrit

Parametrit annetaan ympäristömuuttujina. Pakollisilla parametreilla ei ole oletuksia. Esimerkkiarvot ovat tuloksista 06, 08 ja 09. Tarkista oikeat arvot isännältä ennen ajoa.

| Skripti | Pakolliset |
|---|---|
| `luo-ajoverkko.sh` | `OHJAUSSILTA`, `AJOSILTA`, `KOHDESILTA`, `OHJAUS_IP`, `OHJAUS_GW`, `AJO_IP`, `AJO_GW`, `KOHDE_IP`, `KOHDE_GW`, `VALITTAJA_PORTTI` |
| `luo-ajokontti.sh` | `--ajo CT`, `AJOSILTA`, `AJO_IP`, `AJO_GW` |
| `luo-kohdekontti.sh` | `--kohde CT`, `KOHDESILTA`, `KOHDE_IP`, `KOHDE_GW` |
| `estotestit.sh` | `AJO_CT`, `KOHDE_CT`, `AJO_IP`, `KOHDE_IP`, `VALITTAJA_PORTTI`, `KIELLETTY_122`, `REITITIN`, `TAILNET`, `HAKUKONTTI`, `ISANTA` (suositus: myös `INTERNET_IP`) |
| `puhdas.sh` | `--ajo CT`, `--kohde CT`, `AJOSILTA`, `KOHDESILTA` |
| `nollaa.sh` | `--ajo CT`, `--kohde CT`, `AJOSILTA`, `KOHDESILTA`, `AJO_IP`, `AJO_GW`, `KOHDE_IP`, `KOHDE_GW` |
| `peru-kontit.sh` | `--ajo CT` ja/tai `--kohde CT` |
| `peru-ajoverkko.sh` | ei pakollisia: sillat luetaan skriptin omasta interfaces-tiedostosta |

`*_IP` on kontin osoite ja peite (esim. `10.98.1.2/24`). `*_GW` on isännän osoite samassa sillassa. Valinnaiset parametrit on kuvattu kunkin skriptin alun kommentissa.

Esimerkki kuiva-ajosta:

```
OHJAUSSILTA=vmbr5 AJOSILTA=vmbr6 KOHDESILTA=vmbr7 \
OHJAUS_IP=10.98.3.2/24 OHJAUS_GW=10.98.3.1 AJO_IP=10.98.1.2/24 AJO_GW=10.98.1.1 \
KOHDE_IP=10.98.2.2/24 KOHDE_GW=10.98.2.1 VALITTAJA_PORTTI=8895 \
bash luo-ajoverkko.sh --kuiva
```

## Turvarajat

Skriptit tarkistavat siltojen nimet (vmbr0–vmbr4 ja ulosmenosilta on kielletty), aliverkkojen päällekkäisyyden, konttien asetukset ja lukot. Ne eivät poista kontteja eivätkä tilannekuvia. Näitä tarkistuksia ei saa poistaa ilman Tonyn päätöstä.

## Testit

`test/test_aivo_harjoitus_skriptit.py` ajaa jokaiselle skriptille `bash -n`:n, kuiva-ajon esimerkkiparametreilla sekä virhetapaukset (pakollinen parametri puuttuu, tila puuttuu, tuntematon valitsin). Testi piilottaa PATHista komennot `pct`, `nft`, `ip` ja muut isännän hallintakomennot, eikä se koskaan anna valitsinta `--aja`.

```
python3 -m unittest test.test_aivo_harjoitus_skriptit -v
```
