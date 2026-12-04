# Työkalutilaus: lomake, kuittaus ja issue

Moduuli `aivo/tyokalutilaus.py` toteuttaa työkalutilauksen ensimmäisen osan. Lomake tarkistetaan, Tony kuittaa sen, ja kuittauksen jälkeen avataan issue repoon `tony/tyokalukirjasto`. Chat-käyttöliittymän kytkentä tehdään erikseen.

## Lomake

Lomakkeessa on täsmälleen kuusi kenttää. Kukin alkaa omalla rivillään muodossa `## <kenttä>`.

| Kenttä | Raja |
|---|---|
| nimi | `[a-z0-9_]`, enintään 40 merkkiä |
| tarkoitus | enintään 300 merkkiä |
| syote | enintään 300 merkkiä |
| tuloste | enintään 300 merkkiä |
| esimerkit | 1–3 paria riveistä `syote:` ja `tuloste:`, yhteensä enintään 1 000 merkkiä |
| rajat | täsmälleen `verkoton; aikaraja N s; kokoraja N kt` (aikaraja 10/30/60/120, kokoraja 64/256/1024) |

Tarkistin hylkää puuttuvat, tyhjät, toistuvat ja ylimääräiset kentät sekä tekstin kenttien ulkopuolella. Se hylkää myös URLit, IP-osoitteet, tailnet-nimet, sähköpostit, puhelinnumerot, henkilötunnukset, IBANit, avaimet ja numerosarjat (vähintään 6 peräkkäistä numeroa ilman erotinta). Päivämäärät ja desimaaliluvut menevät läpi. Issue ei saa kertoa, mistä tilaus tuli, joten myös sanat aivo, tony ja keskustel- hylätään.

Lomakkeen voi tarkistaa ilman lähetystä: `python3 -m aivo.tyokalutilaus tarkista lomake.md`.

## Kuittaus

1. `luo_tilaus(hakemisto, lomake)` tallentaa kuitattavan tekstin (otsikko `Tilaus: <nimi>`, tyhjä rivi ja lomake) ehdotukseksi. Mitään ei lähetetä.
2. `hyvaksy_tilaus(...)` kulkee `luovutus.hyvaksy`-polun kautta: vahvistus `kyllä <sha8>`, vuotovartija (esto tai lisävahvistus) ja loki. Issuen avaus on julkaisufunktio, joten se tapahtuu vasta näiden jälkeen.
3. Issuen runkoon lisätään rivi `tilaus-sha: <sha>`. Sha lasketaan koko kuitatusta tekstistä. Vastaanottaja (tilauspalvelu ja myöhemmin jono) tarkistaa sha:n ja lomakkeen uudelleen funktiolla `tarkista_issue`.

## Tilauspalvelu

Gitean tunnus on vain käyttäjällä `aivo-tilaaja`. Chat-palvelu lähettää issuen unix-socketille `/run/aivo-tilaaja.sock`, ja systemd ajaa jokaisesta yhteydestä komennon `python3 -m aivo.tyokalutilaus palvele` käyttäjänä `aivo-tilaaja`. Mallit: `systemd/aivo-tilaaja.socket.mall` ja `systemd/aivo-tilaaja@.service.mall`.

- Tunnuksen oletuspolku on `/etc/aivo-tilaaja/gitea-tunnus` (valitsin `--tunnus` tai ympäristömuuttuja `AIVO_TILAAJA_TUNNUS`). Palvelu hylkää tiedoston, joka ei ole sen oma tai johon ryhmällä tai muilla on oikeuksia.
- Gitean osoite luetaan tiedostosta `/etc/aivo-tilaaja/gitea-osoite` (valitsin `--osoite`). Osoitteen sääntö on sama kuin jonon PR-työkalussa: vain `https://` ja tailnet-nimi.
- Issue avataan vain osoitteeseen `/api/v1/repos/tony/tyokalukirjasto/issues`. Uudelleenohjausta ei seurata, eikä tunnus kulje uudelleenohjauksen mukana.
- Virheistä palautetaan vain tyyppi tai HTTP-tila.

## Tunnetut rajat

- Jos Gitea avaa issuen mutta vastaus katoaa, tilaus jää odottamaan, ja uusi kuittaus voi avata toisen issuen. Jonon kaksoispoiminnan esto (suunnitelman kohta 8) kuuluu osaan 2.
