# Aivon päivitys kontissa 122 (`isanta/paivita-aivo.sh`)

Skripti päivittää kontin 122 Aivon koodin (`/opt/agentti-pohja`) GitHubin mainin kärkeen yhdellä komennolla. Se korvaa commit-kohtaiset käsiohjeet. Skripti ajetaan rootina kontissa 122. Snapshot otetaan isännällä, koska kontin sisältä sitä ei voi ottaa.

## Käyttö

1. Kuivaharjoitus kontissa (ei muuta mitään):

   ```
   /opt/agentti-pohja/isanta/paivita-aivo.sh
   ```

   Jos skriptiä ei vielä ole asennetussa versiossa, lataa se: `curl -fsSL -o /root/paivita-aivo.sh https://raw.githubusercontent.com/tonyweckstrom1987/agentti-pohja/main/isanta/paivita-aivo.sh && bash /root/paivita-aivo.sh`. Git-komentoja ei kannata ajaa rootina, jos klooni kuuluu toiselle käyttäjälle.

2. Snapshot isännällä. Kuivaharjoitus tulostaa valmiin komennon, esimerkiksi `pct snapshot 122 ennen-1234abc && pct listsnapshot 122`.

3. Päivitys kontissa:

   ```
   /opt/agentti-pohja/isanta/paivita-aivo.sh --aja --snapshot-otettu ennen-1234abc
   ```

   Lisävalinta `--tarkistus-arg ARG` välittää argumentin komennolle `aivo.tarkista_asennus` (toistettava), esimerkiksi `--tarkistus-arg --ohita-taustaajo` tai `--tarkistus-arg --tausta-jono --tarkistus-arg /polku`.

## Vaiheet

| Vaihe | Mitä tehdään | Esto tai virhe |
|---|---|---|
| Esitarkistus | Root, työkalut, `git status --porcelain` tyhjä, VANHA (`rev-parse HEAD`), palvelun käyttäjä (`systemctl show -p User --value aivo-chat`). Asetuksista tulostetaan vain nimet: `AIVO_*`-ympäristömuuttujat, `EnvironmentFile`-rivien määrä ja `ExecStart`-valitsimet. | Koodi 2 |
| Haku | `git fetch origin`, UUSI = `origin/main`, `git log --oneline VANHA..UUSI -- aivo/`. HUOM, jos `systemd/`-mallit muuttuivat. | Koodi 2, jos ei fast-forward |
| Tarkistus ennen | `runuser -u KÄYTTÄJÄ -- python3 -m aivo.tarkista_asennus VANHA` (vain luku). VIKA-rivien nimet talletetaan. | Ei estä |
| Kuivaharjoitus päättyy | Snapshot-komento ja `--aja`-komento tulostetaan. | |
| `--aja` | `git merge --ff-only UUSI`, `systemctl restart aivo-chat` ja `is-active`. `aivo-agentit` käynnistetään uudelleen vain, jos se on aktiivinen. | Paluu |
| Tarkistus | `runuser -u KÄYTTÄJÄ -- python3 -m aivo.tarkista_asennus UUSI`. | Paluu, jos tulee VIKA-rivi, jota ei ollut ennen |
| Koekirjaus | `runuser -u KÄYTTÄJÄ -- python3 -m aivo.koekirjaus --commit UUSI`, jos moduuli on olemassa. | Ei paluuta, paluuarvo loppurivillä |
| Koekirjauksen agenttiosa | `runuser -u AGENTTIKÄYTTÄJÄ -- timeout 60s python3 -I -B -c '<koekirjaus.agentit_aliprosessina()>' /opt/agentti-pohja`. AGENTTIKÄYTTÄJÄ on `systemctl show -p User --value aivo-agentit`. | Ei paluuta, paluuarvo ja agentit-rivien määrät loppurivillä |

Paluu VANHAan tarkoittaa komentoa `git checkout --detach VANHA` ja samojen palveluiden uudelleenkäynnistystä. Git-komennot ajetaan kloonin omistajana, ja tarkistukset ajetaan palvelun käyttäjänä puhtaalla ympäristöllä (`env -i`). Root ei aja uutta Aivon koodia.

Tarkistus ajetaan myös ennen päivitystä. Silloin jo olemassa oleva vika, esimerkiksi puuttuva `AIVO_TAUSTA_JONO`, ei käynnistä paluuta joka kerta. Paluu tehdään, jos tarkistus ennen päivitystä meni läpi, jos päivityksen jälkeen tulee uusi VIKA-nimi tai jos tarkistus kaatuu kesken (paluuarvo muu kuin 0 tai 1, tai ei yhtään VIKA-riviä).

Tarkistuksesta tulostetaan vain tila ja nimi (`OK syvenna aivo-chat`), ei syytekstiä, koska siinä voi olla asetusten arvoja. Jos paluuarvo ei ole 0, skripti tulostaa komennon, jolla syyt näkee. Jos kloonin omistaja ei ole palvelun käyttäjä, esitarkistus tulostaa HUOM-rivin: tarkistuksen commit-rivi voi silloin olla VIKA (git: dubious ownership) jo ennen päivitystä.

Keskeytys (Ctrl-C, HUP) ennen tarkistuksen hyväksymistä palauttaa VANHAn. Keskeytys koekirjauksen aikana ei palauta. Paluun jälkeen klooni on irrotetussa tilassa VANHAssa.

Koekirjaus ei käynnistä paluuta. Se kokoaa tilat tiedostoon, ja sen asennusosa on sama kuin edellinen tarkistus.

### Koekirjauksen agenttiosa

`aivo.koekirjaus` tarkistaa agenttiosan vain `aivo-agentit`-palvelun käyttäjänä. Chatin käyttäjänä ajettu kirjaus antaa siitä rivin `OHITETTU agentit: eri kayttaja kuin agenttipalvelulla`. Siksi skripti ajaa agenttiosan erikseen agenttipalvelun käyttäjänä samalla puhtaalla ympäristöllä (`env -i`). Root ei aja Aivon koodia.

Ajo käyttää koekirjauksen omaa aliprosessin pääohjelmaa `agentit_aliprosessina` (PR #505). Pelkällä `runuser`-komennolla palvelulla ei ole yksikön liitoksia, joten kulukirjanpito kirjataan riville `OHITETTU agentit: kulukirjanpito vain palvelun liitoksilla` eikä väärälle VIKA-riville. Suora `python3 -m aivo.koekirjaus` agenttikäyttäjänä antaisi väärän VIKA-rivin, koska kulukirjanpidon kansioon ei voi kirjoittaa palvelun ulkopuolella.

Agentit-rivit (vain tila ja nimi) tulostetaan ja kirjataan lokiin `/var/log/paivita-aivo.log`. Muu tuloste hylätään, ja tunnistamaton rivi on `VIKA agentit: tulkitsematon rivi`. Aikaraja on 60 sekuntia.

Agenttiosa ohitetaan, ja syy näkyy loppurivillä (`agenttiosa ohitettu (syy)`), jos:

- uudessa versiossa ei ole funktiota `agentit_aliprosessina` (#505 ei ole mainissa)
- `aivo-agentit` ei ole asennettu
- palvelun `User=` puuttuu tai on `root` (ei ajeta rootina)
- käyttäjä on sama kuin chatilla (agenttiosa sisältyy silloin koekirjaukseen)
- käyttäjää ei ole olemassa.

## Loppurivi ja poistumiskoodit

| Koodi | Loppurivi | Merkitys |
|---|---|---|
| 0 | `OK: VANHA -> UUSI, tarkistus paluu=0, koekirjaus paluu=0, agenttiosa paluu=0 (agentit: OK 1, VIKA 0, OHITETTU 1)` | Päivitetty |
| 0 | `OK: kuivaharjoitus VANHA -> UUSI, mitaan ei muutettu` | Kuivaharjoitus |
| 0 | `OK: ajan tasalla VANHA, ei muutoksia` | Ei mitään päivitettävää |
| 1 | `EPÄONNISTUI: <vaihe>; palautettu VANHAan VANHA` | Uusi versio ei toiminut, vanha on palautettu |
| 2 | `EPÄONNISTUI: <syy>; mitaan ei muutettu` | Esitarkistus esti |
| 3 | `EPÄONNISTUI: <vaihe>; PALUU VANHAan ... EPAONNISTUI (...)` | Tarkista käsin, tai palauta snapshot |

Koodien 0 (päivitetty) ja 3 jälkeen tulostetaan peruutuskomento (`git checkout --detach VANHA && systemctl restart ...`) ja koko kontin palautus isännällä (`pct rollback 122 <snapshot>`).

## Rajat

- Skripti ei lue `.env`- eikä `EnvironmentFile`-tiedostoja eikä tulosta ympäristömuuttujien arvoja.
- Se ei muuta systemd-yksiköitä, käyttäjiä, oikeuksia eikä `AIVO_*`-asetuksia. Verkkoyhteys on vain `git fetch origin`.
- Loki: `/var/log/paivita-aivo.log`. Lokiin kirjataan vaiheet, commitit, tilat ja snapshotin nimi.
- Lukko `/run/lock/paivita-aivo.lock` estää kaksi samanaikaista ajoa.
- Asetusten sisällön tarkistus uuden version säännöillä on erillinen työkalu (`aivo.paivitys_esitarkistus`, PR #501). Jos se on uudessa versiossa, kuivaharjoitus tulostaa sen komennon.

Testit: `python3 -m unittest test.test_paivita_aivo` (väliaikainen git-repo, systemctl- ja runuser-korvikkeet).
