# lue_sivu: Varjon sivunluku (verkkotila vaihe 1, lisäosa)

`lue_sivu` on OpenClaw-työkalu, jolla yksityinen agentti (Varjo) lukee yhden https-sivun tekstin. Työkalu kutsuu vain kontin omaa hakusovitinta (`http://127.0.0.1:8899/sivu`). Sovitin välittää pyynnön hakuvälittäjälle, joka hakee sivun Torin ja Mullvadin kautta (ks. `docs/openclaw-sivu.md`).

Pohja: suunnitelma `varjo-verkkotila-2712.md`, vaihe 1 (rakennuslupa A1431). Tämä korvaa PR #658:n luonnoksen, josta puuttui kysymys jokaisesta osoitteesta.

## Kaksi erillistä lupaa

| Raja | Missä | Kuka päättää |
|---|---|---|
| Sallittujen lista `/etc/hakusovitin/sivu-sallitut` | hakusovitin (toinen käyttäjä, Varjo ei voi muuttaa) | Tony isännällä: `sivu-salli <osoite> [tunnit]` |
| Kysymys jokaisesta lukukerrasta: "salli kerran" tai "estä" | lisäosan koukku `before_tool_call` ja OpenClaw'n hyväksyntä | Tony käyttöliittymässä |

Molempien pitää sallia sama osoite. Kysymys näyttää koko osoitteen ja odottaa enintään 10 minuuttia. Ilman vastausta sivua ei lueta. Pysyvää lupaa ("salli aina") ei tarjota, ja Gateway hylkää sen.

## Tiedostot

| Tiedosto | Tarkoitus |
|---|---|
| `isanta/openclaw/lue-sivu-plugin/ydin.js` | Osoitteen tarkistus, koukku, hyväksyntöjen kirjanpito ja kutsu sovittimelle. Ei OpenClaw-riippuvuuksia. |
| `isanta/openclaw/lue-sivu-plugin/index.js` | Rekisteröi työkalun ja koukun OpenClaw'hun. |
| `openclaw.plugin.json`, `package.json` | Lisäosan kuvaus. Ei npm-riippuvuuksia, asennusskriptejä eikä käännösvaihetta. |
| `ydin.test.js`, `../test_lue_sivu_plugin.py` | Testit. Python-testi käynnistää Node-testit. |

Lisäosa on tavallista JavaScriptiä, jotta tarkastettu tiedosto on sama kuin ajettava tiedosto.

## Rajat koodissa

- **Osoite:** vain `https`, portti 443, tulostuva ASCII, ei tunnuksia ja enintään 400 merkkiä. OpenClaw rajaa kysymyksen tekstin 512 merkkiin, joten pidempää osoitetta ei voisi näyttää kokonaan. Se hylätään eikä lyhennetä.
- **Sama muoto näytetään ja haetaan.** Osoite normalisoidaan ennen kysymystä: `https://Example.org` muuttuu muotoon `https://example.org/`, ja ankkuri (`#...`) jää pois. Sallittujen listalla pitää olla sama muoto. Kopioi se `sivu-pyynnot`-komennon tulosteesta.
- **Toinen varmistus:** suoritus vaatii hyväksynnän samalla kutsun tunnisteella ja samalle osoitteelle. Hyväksyntä kelpaa kerran, 60 sekunnin ajan. Jos koukku jäisi ajamatta, sivua ei lueta.
- **Vain Varjo:** muut agentit eivät saa työkalua, vaikka se on ylätason allow-listassa.
- **Yhteys** avataan vain osoitteeseen `127.0.0.1:8899`. Uudelleenohjauksia ei seurata eikä välityspalvelinta käytetä. Aikaraja on 60 s ja koskee myös vastauksen runkoa.
- **Sivun teksti ja lopullinen osoite** merkitään epäluotettavaksi sisällöksi OpenClaw'n funktiolla `wrapWebContent`. Välittäjä seuraa enintään kolme uudelleenohjausta.

## Mitä tämä ei estä

- Epäluotettavan sisällön merkintä on ohje mallille, ei tekninen este. Varsinainen raja on se, että seuraavakin osoite kysytään.
- Osoitteessa voi kulkea tietoa ulos (`?d=...`). Tarkista osoitteen loppuosa ennen hyväksymistä.
- Uudelleenohjauksen kohdetta ei kysytä. Se näytetään tuloksessa.
- `wrapWebContent` tulee OpenClaw'n vanhentuvaksi merkitystä moduulista `security-runtime`. Jos päivitys poistaa sen, lisäosa ei lataudu ja työkalu puuttuu. Tarkista tämä jokaisessa OpenClaw-päivityksessä.

## Käyttöönotto

Asennuspaketti, komennot ja peruutus ovat docs-repossa: `claude-jono/skriptit/openclaw-koe/sivu-3012/LUEMINUT.md`. Asennus vaatii Tonyn luvan ja komentojen tarkastuksen (A872).

- `plugins.load.paths` saa lisäosan **kansion**, ei tiedostoa.
- `lue_sivu` tarvitaan kolmeen listaan: `tools.allow`, `tools.sandbox.tools.allow` ja agentin `yksityinen` oma `tools.allow`. Tony lisää rivit itse (A728).
- Uusi työkalu näkyy vain uudessa istunnossa. Vanha istunto käyttää aiempaa työkaluluetteloa.
- Hyväksyntä vaatii avoimen käyttöliittymän. Jos hyväksymiseen kykenevää yhteyttä ei ole, kutsu estyy heti.
