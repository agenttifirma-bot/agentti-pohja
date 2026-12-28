# Varjon sivunluku hakuvälittäjän kautta: verkkotila vaihe 1

OpenClaw-kontin (CT126) agentti voi lukea **yhden** sivun hakuvälittäjän (CT123) `/sivu`-rajapinnan kautta: SearXNG-reitin tapaan hakusovitin lisää avaimen ja välittää pyynnön, ja välittäjä hakee sivun Torin + Mullvadin yli. Hiekkalaatikon oma verkko pysyy `none` — sivunluku kulkee vain sovittimen kautta osoitteeseen `127.0.0.1:8899`.

**Ydinturva: jokainen osoite sallitaan erikseen.** Sovitin lukee salli-listan (`/etc/hakusovitin/sivu-sallitut`) jokaisella pyynnöllä. Jos pyydettyä osoitetta ei ole listalla (tai se on vanhentunut), sovitin **ei hae sivua** vaan palauttaa `odottaa_vahvistusta` ja kirjaa osoitteen odottavien pyyntöjen tiedostoon. Osoite hyväksytään komennolla `sivu-salli` (oletus 24 h). Sovitin ei jää roikkumaan: pyyntö palautuu heti, ja agentti yrittää uudelleen, kun osoite on sallittu.

Pohja: `claude-jono/suunnitelmat/varjo-verkkotila-2712.md` (vaihe 1, rakennuslupa A1431, Tony 27.12.2026) ja A1284. **Tämä ohje kattaa sovitinpuolen (reitti + sallinta).** OpenClaw'n oma työkalu (lisäosa), jolla agentti kutsuu `/sivu`:a, on erillinen pala eikä sisälly tähän.

## RAJATTU

Ohje muuttaa sovitinta ja sen palveluyksikköä OpenClaw-kontissa sekä asentaa kaksi isäntäkomentoa. Tony ajaa komennot itse isännällä rootina samassa pääteistunnossa, yksi kerrallaan. Jos tulos poikkeaa odotetusta, pysähdy. Palomuuriin ei kosketa: CT126 → CT123:8891 on jo auki haulle, ja `/sivu` kulkee samaa reittiä.

## Miten sivunluku kulkee

1. Agentin työkalu (erillinen pala): `GET http://127.0.0.1:8899/sivu?url=<https-osoite>` ilman avainta.
2. Hakusovitin (CT126, käyttäjä `hakusovitin`): tarkistaa osoitteen kevyesti (vain `https`, ei tunnistetietoja, enintään 2048 merkkiä) ja katsoo salli-listasta, onko osoite voimassa.
   - **Ei sallittu** → vastaus `{"error":"odottaa_vahvistusta"}` (403); osoite kirjataan tiedostoon `/var/lib/hakusovitin/sivu-pyynnot` (ei journaliin). Välittäjää ei kutsuta.
   - **Sallittu** → `POST http://<hakukontti>:8891/sivu {url, reitti:"tor", tunnus:"oc-<satunnainen>"}` otsakkeella `Authorization: Bearer <avain>`.
3. Välittäjän OpenClaw-instanssi hakee sivun Torin yli ja palauttaa siivotun tekstin.
4. Sovitin palauttaa suppean muodon: `teksti` (enintään 30 000 merkkiä), `merkkeja`, `url` (lopullinen osoite uudelleenohjausten jälkeen), `ohjauksia`, `katkaistu`, `sisaltotyyppi`.

Välittäjän rajat (eivät muutu tässä): vain `https` ja portti 443, enintään 3 uudelleenohjausta, raakadata enintään 2 Mt, ei JavaScriptiä, ei kirjautumista. Lokiin vain toiminto, tila, virhekoodi, kesto — **ei osoitetta, ei avainta**.

## Tiedostot

| Tiedosto | Asennuspaikka | Tarkoitus |
|---|---|---|
| `isanta/openclaw/hakusovitin.py` | CT126 `/usr/local/lib/hakusovitin/` | Lisätty `/sivu`-reitti, salli-listan luku ja odottavien pyyntöjen kirjaus. |
| `isanta/openclaw/hakusovitin.service` | CT126 `/etc/systemd/system/` | Lisätty `StateDirectory=hakusovitin` (pyyntötiedoston kirjoitusoikeus). |
| `isanta/openclaw/sivu-salli` | isäntä `/usr/local/sbin/sivu-salli` | Sallii yhden osoitteen (oletus 24 h). |
| `isanta/openclaw/sivu-pyynnot` | isäntä `/usr/local/sbin/sivu-pyynnot` | Näyttää odottavat osoitteet. |

Salli-lista `/etc/hakusovitin/sivu-sallitut` (CT126, `root:hakusovitin 0640`) luodaan ensimmäisellä `sivu-salli`-ajolla. Pyyntötiedosto `/var/lib/hakusovitin/sivu-pyynnot` syntyy `StateDirectory`-asetuksen myötä käyttäjän `hakusovitin` omistamaan hakemistoon.

## Asennus

PR yhdistetty ja CT115:n ajuriklooni `/opt/agentti-pohja` synkronoitu (tarkista commitin tiiviste). Jokainen palvelinkomento tarkastetaan erikseen (A872) ennen antamista.

1. **Tilannekuva ja koodin haku CT115:n kloonista.** Esim.:
   ```
   pct snapshot 126 ennen-sivu
   pct pull 115 /opt/agentti-pohja/isanta/openclaw/hakusovitin.py /root/sivu/hakusovitin.py
   pct pull 115 /opt/agentti-pohja/isanta/openclaw/hakusovitin.service /root/sivu/hakusovitin.service
   pct pull 115 /opt/agentti-pohja/isanta/openclaw/sivu-salli /root/sivu/sivu-salli
   pct pull 115 /opt/agentti-pohja/isanta/openclaw/sivu-pyynnot /root/sivu/sivu-pyynnot
   ```
   Vertaa tiivisteet (`sha256sum`) ennen asennusta.
2. **Sovitin ja palveluyksikkö CT126:een.** Kopioi `hakusovitin.py` paikkaan `/usr/local/lib/hakusovitin/` (root:root 0644) ja `hakusovitin.service` paikkaan `/etc/systemd/system/`, sitten `systemctl daemon-reload` ja `systemctl restart hakusovitin`. Tarkistus: `systemctl is-active hakusovitin` = `active`, ja `ss -Hltn | grep 8899` näyttää vain `127.0.0.1:8899`.
3. **Isäntäkomennot.** Kopioi `sivu-salli` ja `sivu-pyynnot` isännän paikkaan `/usr/local/sbin/` (0755 root:root).
4. **Todennus ilman agenttia.** `sivu-salli https://example.org/` ja sitten CT126:ssa `curl -s 'http://127.0.0.1:8899/sivu?url=https://example.org/'` → siivottu teksti. Ilman sallintaa sama kutsu antaa `{"error":"odottaa_vahvistusta"}`, ja `sivu-pyynnot` näyttää osoitteen.

## Käyttö

- `sivu-salli <https-osoite> [tunnit]` — sallii yhden osoitteen (oletus 24 h). Osoite täsmätään merkilleen.
- `sivu-pyynnot` — näyttää, mitä osoitteita agentti on yrittänyt lukea ilman lupaa.

## Peruutus

Poista `/sivu`-reitti palauttamalla edellinen `hakusovitin.py` snapshotista tai kloonista ja käynnistä palvelu uudelleen. Yksittäisen luvan voi perua tyhjentämällä tai muokkaamalla `/etc/hakusovitin/sivu-sallitut`-tiedostoa CT126:ssa. Palomuuriin ei kosketa missään vaiheessa.
