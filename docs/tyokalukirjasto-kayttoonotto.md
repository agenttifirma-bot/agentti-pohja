# Työkalukirjaston käyttöönotto kontissa 122

Skripti `isanta/tyokalukirjasto/kayttoonotto.sh` asentaa kuitatun työkalukirjaston ja sen eristetyn ajoyksikön (`systemd/aivo-tyokalu-ajo.service.mall`). Se ajetaan rootina kontissa 122. Ilman argumentteja se vain näyttää nykytilan.

| Komento | Mitä se tekee |
|---|---|
| `asenna BUNDLE SHA --snapshot-otettu NIMI` | Luo ajokäyttäjän ja kansiot, kloonaa kirjaston rootin omistukseen git-bundlesta ja asentaa yksikön. Ajaa eristyskokeen. Snapshotin NIMI pitää olla listassa, joka annetaan syötteenä (ks. alla). Bundlen mainin pitää olla täsmälleen SHA (40 merkkiä). Ei kuittaa. |
| `kuittaa SHA` | Kysyy `kyllä <sha8>` ja kirjoittaa koko shan kuittaustiedostoon. Vain päätteeltä. |
| `savutesti` | Viisi koetta: lataaja, kuittaamattoman hylkäys, eristys, keksitty CSV ja työkansion ulkopuolisen polun hylkäys. |
| `peruuta` | Siirtää kuittaukset ja yksikön pois käytöstä. Mitään ei poisteta. |

Kontissa ei ole `pct`-komentoa, joten `asenna` ajetaan isännältä ja snapshot-lista putkitetaan sille. Jos nimeä ei ole listassa, skripti pysähtyy ennen muutoksia:

```
pct listsnapshot 122 | pct exec 122 -- bash /opt/agentti-pohja/isanta/tyokalukirjasto/kayttoonotto.sh asenna BUNDLE SHA --snapshot-otettu NIMI
```

Kirjasto tuodaan bundlena, joten kontti ei tarvitse Gitean tunnusta. Sha sitoo sisällön: lataaja laskee jokaisen objektin tiivisteen itse.

Eristyskoe (`eristyskoe.py`) ajetaan yksikön kopiossa, jossa `ExecStart` on vaihdettu ja `RemainAfterExit=yes` lisätty. Koe on läpäisty vain, jos systemd kertoo yksikön tyypiksi `oneshot` ja kokeen päättyneen paluuarvoon 0 (`systemctl show`). Pelkkä `systemctl start` -komennon onnistuminen ei riitä. Se on tarpeen, koska systemd voi jättää esimerkiksi `PrivateNetwork`-rajan pois pelkällä varoituksella, jos kontti ei salli nimiavaruutta.

Skripti ei kytke työkaluja agenttisilmukkaan. Jos kytkentä kutsuu `aivo/kirjastosilta.py`:n funktiota `suorita` suoraan agenttiprosessista, työkalu ajetaan agentin käyttäjänä eikä tässä yksikössä.
