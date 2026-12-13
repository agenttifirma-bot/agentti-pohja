# OpenClaw-haku hakukontin kautta: asennus ja peruutus

OpenClaw-kontin (CT126) agentit hakevat verkosta hakukontin (CT123) kautta: SearXNG → Tor → Mullvad (WireGuard). OpenClaw'n SearXNG-lisäosa lähettää pyynnön kontin omaan hakusovittimeen. Sovitin lisää avaimen ja välittää haun hakuvälittäjän omaan OpenClaw-instanssiin portissa 8891. Aivon hakuvälittäjä (portti 8890) ja sen säännöt pysyvät ennallaan.

Pohja: suunnitelma `claude-jono/suunnitelmat/openclaw-yksityinen-verkkohaku.md` (docs-repo, kohdat 1–3) ja Tonyn päätös A1284 (10.12.2026: vaihtoehto A, portti 8891 ja palomuurimuutokset hyväksytty). OpenClaw'n asetusmuutos (`openclaw.json5`), isännän taulu `inet openclaw_verkko`, estotestit ja SearXNG-lisäosan asennus ovat docs-repon skripteissä (tehtävä 10-18), eivät tässä ohjeessa.

**RAJATTU:** ohje muuttaa kolmen kontin ja isännän palomuuria ja käynnistää kaksi uutta palvelua. Tony ajaa komennot itse isännällä rootina samassa pääteistunnossa, yksi kerrallaan. Jos tulos poikkeaa odotetusta, pysähdy.

## Tiedostot

| Tiedosto | Asennuspaikka | Tarkoitus |
|---|---|---|
| `isanta/hakukontti/aivo-haku-openclaw.service` | CT123 `/etc/systemd/system/` | Hakuvälittäjän toinen instanssi: portti 8891, avain `/etc/aivo-haku/avain-openclaw`, osoitteet `/etc/aivo-haku/osoitteet-openclaw.env`. Sama koodi (`hakuvalittaja.py`) kuin Aivon instanssissa. |
| `isanta/hakukontti/hakukontti-openclaw-reitti.service` | CT123 `/etc/systemd/system/` | Reitti CT126:n osoitteeseen isännän kautta (selitys alla). |
| `isanta/hakukontti/nftables.conf` | CT123 `/etc/nftables.conf` | Kontin palomuuri: CT126 vain porttiin 8891 ja vastaukset vain siitä portista. |
| `isanta/hakukontti/isanta-nat.nft.mall` ja `wg_asetus.py` | isäntä `/etc/aivo-hakuverkko.nft` | Isännän taulu: valinnaiset rivit CT126:lle (asetukset `IPOC` ja `OCSILTA`). |
| `isanta/openclaw/hakusovitin.py` | CT126 `/usr/local/lib/hakusovitin/` | Sovitin: SearXNG-muoto → hakuvälittäjän `POST /haku`. Vain Pythonin vakiokirjasto. |
| `isanta/openclaw/hakusovitin.service` | CT126 `/etc/systemd/system/` | Sovittimen yksikkö: käyttäjä `hakusovitin`, vain `127.0.0.1:8899`. |
| `isanta/openclaw/test_hakusovitin.py` | ei asenneta | Sovittimen testit valepalvelinta vasten. |

## Miten haku kulkee

1. OpenClaw'n SearXNG-lisäosa: `GET http://127.0.0.1:8899/search?q=…&format=json` ilman avainta. Lisäosa lisää parametrin `language`, jos malli antaa sen tai asetus `plugins.entries.searxng.config.webSearch.language` on asetettu.
2. Hakusovitin (CT126, käyttäjä `hakusovitin`) muuntaa pyynnön muotoon `POST http://<hakukontti>:8891/haku {lauseke, reitti: "tor", tunnus: "oc-<satunnainen>", kieli}` ja lisää otsakkeen `Authorization: Bearer <avain>`. Avain on tiedostossa `/etc/hakusovitin/avain` (`0640 root:hakusovitin`), joten OpenClaw'n käyttäjä ei voi lukea sitä.
3. Hakuvälittäjän OpenClaw-instanssi (CT123, `aivo-haku-openclaw.service`) hyväksyy vain CT126:n osoitteen ja oman avaimensa ja hakee SearXNG:n kautta Torin yli.
4. Sovitin muuntaa vastauksen: `tulokset[] → results[{title, url, content, engine}]` ja `estaneet[] → unresponsive_engines[[moottori, "esto"]]`.

Kieli välitetään SearXNG:lle parametrina `language` normalisoituna (`fi`, `fi-FI`, `en-GB` tai `all`). Kelvoton arvo, esimerkiksi `Finnish` tai `auto`, ohitetaan, ja silloin SearXNG käyttää asetuksen `default_lang` arvoa (`en`). Kategoriat ja muut parametrit ohitetaan edelleen. Kielen kanssa on hyvä antaa maa: pelkkä `en` tai oletus tarkoittaa Bingille kieltä ilman markkina-aluetta, jolloin Bing päättelee alueen Torin ulostulon osoitteesta (diagnoosi docs-repossa `claude-jono/suunnitelmat/openclaw-haku-kieli.md`).

Sovittimen rajat ovat koodin vakioita: lauseke enintään 300 merkkiä, vastaus enintään 256 kt, kokonaisaikaraja 50 s (välittäjän 30 s + Torin herätys 15 s + varmuusvara), enintään 4 samanaikaista hakua ja enintään 10 tulosta. Uudelleenohjauksia ei seurata. Virheet palautetaan muodossa `{"error": koodi}`: hakuvälittäjän tunnistusvirhe 502 `tunnistus`, estetty lauseke 400 `lauseke_estetty`, kiire 503 `kiireinen`, aikaraja 504 `aikaraja`, liian suuri vastaus 502 `vastaus_liian_suuri` ja muut välittäjän virheet 502. Lokiin kirjataan vain toiminto, tila, virhekoodi, kesto ja tulosten määrä. Hakusanaa, osoitteita, tunnusta ja avainta ei kirjata.

### Miksi erillinen reitti hakukontissa

Hakukontin wg-quick ohjaa kaiken liikenteen wg0:aan (`AllowedIPs = 0.0.0.0/0`), ja päätaulun oletusreitti ohitetaan. Kontti 122 on samassa aliverkossa kuin hakukontti, joten sen vastaukset kulkevat suoraa reittiä. CT126 on toisella sillalla. Ilman omaa reittiä vastaukset CT126:lle menisivät wg0:aan, ja kill switch pudottaisi ne, koska kohde on yksityinen osoite. Haku jäisi silloin aikakatkaisuun. `hakukontti-openclaw-reitti.service` lisää vain CT126:n osoitteelle (`/32`) reitin isännän kautta. Palomuuri päästää eth0:aan silti vain vastaukset portista 8891. Nimiavaruussimulaatio (`test_wireguard.py`, vaihe C) todentaa molemmat tilanteet: ilman reittiä yhteys aikakatkaistaan, ja reitin kanssa se toimii.

### Palomuuri neljässä paikassa

Paketti kulkee kaikkien taulujen läpi, ja pudotus missä tahansa taulussa on lopullinen. Siksi jokaisen pitää sallia liikenne:

- a) Isäntä, taulu `inet openclaw_verkko`: docs-repon skripti (suunnitelman kohta 3.2 a).
- b) Isäntä, taulu `inet aivo_hakuverkko`: tämä repo, `isanta-nat.nft.mall`. Rivit kirjoitetaan vain, jos asetustiedostossa on `IPOC` ja `OCSILTA`. Muuten taulu on sama kuin ennen.
- c) Hakukontti, `nftables.conf`: CT126 vain porttiin 8891 (`define CT126` osoitetiedostossa).
- d) Proxmox-palomuuri `/etc/pve/firewall/123.fw`, jos se on käytössä.

## Asennus

### 1. Tilannekuvat ja tiedostot

```bash
pct snapshot 123 ennen-openclaw-haku && pct snapshot 126 ennen-openclaw-haku && pct listsnapshot 123 | grep -c ennen-openclaw-haku && pct listsnapshot 126 | grep -c ennen-openclaw-haku
```
Odotettu: kaksi riviä, kummallakin `1`.

```bash
pct exec 115 -- git -C /opt/agentti-pohja log -1 --format='%h %s' -- isanta/openclaw/hakusovitin.py
```
Odotettu: commit, jonka viesti mainitsee OpenClaw-haun. Tyhjä tuloste: muutos ei ole vielä ajurikloonissa, pysähdy.

```bash
mkdir -p /root/openclaw-haku && for f in hakukontti/nftables.conf hakukontti/aivo-haku-openclaw.service hakukontti/hakukontti-openclaw-reitti.service hakukontti/isanta-nat.nft.mall hakukontti/wg_asetus.py openclaw/hakusovitin.py openclaw/hakusovitin.service; do pct pull 115 "/opt/agentti-pohja/isanta/$f" "/root/openclaw-haku/$(basename "$f")" || echo "PUUTTUU $f"; done; ls /root/openclaw-haku | wc -l
```
Odotettu: `7`, ei yhtään `PUUTTUU`-riviä.

### 2. Osoitteet

```bash
IP123=$(pct config 123 | sed -n 's/^net0:.*ip=\([0-9.]*\)\/.*/\1/p'); echo "$IP123"
```
Odotettu: hakukontin osoite. Tyhjä tuloste: pysähdy.

```bash
GW123=$(pct config 123 | sed -n 's/^net0:.*gw=\([0-9.]*\).*/\1/p'); echo "$GW123"
```
Odotettu: hakukontin oletusyhdyskäytävä (isännän osoite sisäsillalla). Tyhjä tuloste: pysähdy.

```bash
OC_IP=$(pct config 126 | sed -n 's/^net0:.*ip=\([0-9.]*\)\/.*/\1/p'); echo "$OC_IP"
```
Odotettu: CT126:n osoite. Tyhjä tuloste (DHCP): pysähdy, koska säännöt tarvitsevat kiinteän osoitteen.

```bash
OC_SILTA=$(pct config 126 | sed -n 's/^net0:.*bridge=\([A-Za-z0-9]*\).*/\1/p'); echo "$OC_SILTA"
```
Odotettu: `vmbr8`.

### 3. Hakukontti: palomuuri

Osoitetiedostoon lisätään ensin `define CT126`. Käyttämätön määrittely ei haittaa vanhaa sääntötiedostoa. Uusi `nftables.conf` taas ei lataudu ilman määrittelyä, joten järjestys on tärkeä.

```bash
pct pull 123 /etc/nftables.conf /root/openclaw-haku/nftables.conf.ennen && pct pull 123 /etc/nftables.d/hakukontti-osoitteet.nft /root/openclaw-haku/hakukontti-osoitteet.nft.ennen && cp /root/openclaw-haku/hakukontti-osoitteet.nft.ennen /root/openclaw-haku/hakukontti-osoitteet.nft && { grep -q '^define CT126 ' /root/openclaw-haku/hakukontti-osoitteet.nft || printf 'define CT126 = %s\n' "$OC_IP" >> /root/openclaw-haku/hakukontti-osoitteet.nft; } && grep -c -e '^define CT126 ' -e '^define WG_PALVELIN ' /root/openclaw-haku/hakukontti-osoitteet.nft
```
Odotettu: `2`.

```bash
pct push 123 /root/openclaw-haku/hakukontti-osoitteet.nft /etc/nftables.d/hakukontti-osoitteet.nft --perms 0644 && pct push 123 /root/openclaw-haku/nftables.conf /root/nftables.conf.uusi --perms 0644 && pct exec 123 -- nft -c -f /root/nftables.conf.uusi && echo SYNTAKSI_OK
```
Odotettu: `SYNTAKSI_OK`.

```bash
pct exec 123 -- sh -c 'install -m 0644 /root/nftables.conf.uusi /etc/nftables.conf && nft -f /etc/nftables.conf && nft list chain inet hakukontti input | grep -c "dport 8891"'
```
Odotettu: `1`. Aivon haku ei katkea: lataus vaihtaa säännöt yhdellä kertaa.

### 4. Hakukontti: avain, osoitteet ja palvelut

Avain luodaan tulostamatta sitä.

```bash
pct exec 123 -- sh -c 'test -e /etc/aivo-haku/avain-openclaw || (umask 027 && python3 -c "import secrets; print(secrets.token_urlsafe(32))" > /etc/aivo-haku/avain-openclaw && chgrp aivo-haku /etc/aivo-haku/avain-openclaw); stat -c "%a %U:%G %s" /etc/aivo-haku/avain-openclaw'
```
Odotettu: `640 root:aivo-haku 44` (koko tavuina, ei sisältöä).

```bash
printf 'HAKU_KUUNTELE=%s:8891\nHAKU_SALLITUT=%s\nHAKU_YHDYSKAYTAVA=%s\n' "$IP123" "$OC_IP" "$GW123" > /root/openclaw-haku/osoitteet-openclaw.env && pct push 123 /root/openclaw-haku/osoitteet-openclaw.env /etc/aivo-haku/osoitteet-openclaw.env --perms 0644 && pct exec 123 -- cat /etc/aivo-haku/osoitteet-openclaw.env
```
Odotettu: kolme riviä: hakukontin osoite ja portti 8891, CT126:n osoite ja yhdyskäytävä. Tiedostossa ei ole salaisuuksia.

```bash
pct push 123 /root/openclaw-haku/aivo-haku-openclaw.service /etc/systemd/system/aivo-haku-openclaw.service --perms 0644 && pct push 123 /root/openclaw-haku/hakukontti-openclaw-reitti.service /etc/systemd/system/hakukontti-openclaw-reitti.service --perms 0644 && pct exec 123 -- systemd-analyze verify /etc/systemd/system/aivo-haku-openclaw.service /etc/systemd/system/hakukontti-openclaw-reitti.service; echo "paluuarvo $?"
```
Odotettu: `paluuarvo 0`.

```bash
pct exec 123 -- sh -c 'set -a; . /etc/aivo-haku/osoitteet-openclaw.env; set +a; setpriv --reuid=aivo-haku --regid=aivo-haku --init-groups python3 -I /usr/local/lib/hakukontti/hakuvalittaja.py --avain /etc/aivo-haku/avain-openclaw --kuuntele "$HAKU_KUUNTELE" --salli "$HAKU_SALLITUT" --tarkista'
```
Odotettu: `TARKISTUS: OK`.

```bash
pct exec 123 -- systemctl daemon-reload && pct exec 123 -- systemctl enable --now hakukontti-openclaw-reitti aivo-haku-openclaw && pct exec 123 -- systemctl is-active hakukontti-openclaw-reitti aivo-haku-openclaw aivo-haku
```
Odotettu: kolme riviä `active`. Aivon `aivo-haku` on mukana tarkistuksessa, koska sen pitää pysyä käynnissä.

```bash
pct exec 123 -- ip -4 route get "$OC_IP"
```
Odotettu: rivi, jossa on `via` ja kohdan 2 yhdyskäytävä sekä `dev eth0`. Jos rivissä on `dev wg0`, pysähdy.

```bash
pct exec 123 -- ss -Hltn 'sport = :8891'
```
Odotettu: yksi rivi, jonka osoite on hakukontin oma osoite ja portti 8891. Jos osoite on `0.0.0.0` tai `*`, pysähdy.

```bash
pct exec 123 -- python3 -I /usr/local/lib/hakukontti/hakuvalittaja.py --avain /etc/aivo-haku/avain-openclaw --koe haku "open source metasearch engine"
```
Odotettu: `KOE haku: tila 200, tuloksia <n>, estaneet <m>`, jossa n on vähintään 1.

### 5. Isäntä: taulu aivo_hakuverkko

Taulu kirjoitetaan hakukontin osoitetiedostosta (`--nft`), joten wg0.confia (yksityinen avain) ei tarvita isännällä.

```bash
cp -a /etc/aivo-hakuverkko.nft /root/openclaw-haku/aivo-hakuverkko.nft.ennen && { grep -q '^IPOC=' /root/hakukontti/asetukset.env || printf 'IPOC=%s\nOCSILTA=%s\n' "$OC_IP" "$OC_SILTA" >> /root/hakukontti/asetukset.env; } && grep -c -e '^IPOC=' -e '^OCSILTA=' /root/hakukontti/asetukset.env
```
Odotettu: `2`.

```bash
python3 -I /root/openclaw-haku/wg_asetus.py isanta /root/openclaw-haku/hakukontti-osoitteet.nft --nft --mall /root/openclaw-haku/isanta-nat.nft.mall --pohja /root/openclaw-haku/nftables.conf --asetukset /root/hakukontti/asetukset.env > /root/openclaw-haku/aivo-hakuverkko.nft && nft -c -f /root/openclaw-haku/aivo-hakuverkko.nft && echo SYNTAKSI_OK
```
Odotettu: `SYNTAKSI_OK`.

```bash
diff /etc/aivo-hakuverkko.nft /root/openclaw-haku/aivo-hakuverkko.nft | grep '^[<>]' | grep -v '^> #' | sort | uniq -c
```
Odotettu: kaksi `>`-riviä, joissa on `8891`, eikä yhtään `<`-riviä. Muuten pysähdy: nykyinen taulu ei vastaa pohjaa.

```bash
install -m 0644 /root/openclaw-haku/aivo-hakuverkko.nft /etc/aivo-hakuverkko.nft && nft -f /etc/aivo-hakuverkko.nft && nft list chain inet aivo_hakuverkko forward | grep -c 8891
```
Odotettu: `2`. Isännällä ei ajeta komentoa `nft flush ruleset`.

Taulu `inet openclaw_verkko` päivitetään docs-repon skriptillä (suunnitelman kohta 3.2 a). Tarkistus sen jälkeen:

```bash
nft list chain inet openclaw_verkko forward | grep -c 8891
```
Odotettu: `2`.

Proxmox-palomuuri hakukontille, jos se on käytössä:

```bash
if test -e /etc/pve/firewall/123.fw; then tail -n 1 /etc/pve/firewall/123.fw | grep -q '^\(IN\|OUT\) ' && { grep -q 'dport 8891' /etc/pve/firewall/123.fw || printf 'IN ACCEPT -source %s -p tcp -dport 8891 # hakuvalittaja vain OpenClaw-kontille\n' "$OC_IP" >> /etc/pve/firewall/123.fw; }; grep -c 'dport 8891' /etc/pve/firewall/123.fw; else echo EI_TIEDOSTOA; fi
```
Odotettu: `1` tai `EI_TIEDOSTOA`. Tulos `0` tarkoittaa, että tiedoston viimeinen osio ei ole `[RULES]`: lisää rivi käsin `[RULES]`-osioon.

### 6. OpenClaw-kontti: hakusovitin

```bash
pct exec 126 -- sh -c 'command -v python3 || echo PUUTTUU'
```
Odotettu: `/usr/bin/python3`. Jos tulos on `PUUTTUU`, asenna `python3-minimal` (suunnitelman kohta 2) tai pysähdy.

```bash
pct exec 126 -- sh -c 'id -u hakusovitin >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin hakusovitin; install -d -m 0755 /usr/local/lib/hakusovitin && install -d -m 0750 -o root -g hakusovitin /etc/hakusovitin && stat -c "%a %U:%G %n" /etc/hakusovitin'
```
Odotettu: `750 root:hakusovitin /etc/hakusovitin`.

```bash
pct push 126 /root/openclaw-haku/hakusovitin.py /usr/local/lib/hakusovitin/hakusovitin.py --perms 0644 && pct push 126 /root/openclaw-haku/hakusovitin.service /etc/systemd/system/hakusovitin.service --perms 0644 && printf 'HAKUSOVITIN_VALITTAJA=http://%s:8891\n' "$IP123" > /root/openclaw-haku/osoite.env && pct push 126 /root/openclaw-haku/osoite.env /etc/hakusovitin/osoite.env --perms 0644 && pct exec 126 -- cat /etc/hakusovitin/osoite.env
```
Odotettu: yksi rivi `HAKUSOVITIN_VALITTAJA=http://` + hakukontin osoite + `:8891`.

Avain siirretään isännän kautta tulostamatta sitä. Väliaikainen tiedosto tuhotaan heti.

```bash
(umask 077 && pct pull 123 /etc/aivo-haku/avain-openclaw /root/.oc-haku-avain.tmp && pct push 126 /root/.oc-haku-avain.tmp /etc/hakusovitin/avain --perms 0640); shred -u /root/.oc-haku-avain.tmp; pct exec 126 -- chown root:hakusovitin /etc/hakusovitin/avain && pct exec 126 -- stat -c '%a %U:%G %s' /etc/hakusovitin/avain
```
Odotettu: `640 root:hakusovitin 44`.

```bash
pct exec 126 -- setpriv --reuid=openclaw --regid=openclaw --init-groups sh -c 'test -r /etc/hakusovitin/avain && echo LUETTAVA || echo EI_LUETTAVA'
```
Odotettu: `EI_LUETTAVA`. OpenClaw'n käyttäjä ei saa lukea avainta.

```bash
pct exec 126 -- sh -c 'set -a; . /etc/hakusovitin/osoite.env; set +a; setpriv --reuid=hakusovitin --regid=hakusovitin --init-groups python3 -I /usr/local/lib/hakusovitin/hakusovitin.py --kuuntele 127.0.0.1:8899 --valittaja "$HAKUSOVITIN_VALITTAJA" --tarkista'
```
Odotettu: `TARKISTUS: OK`.

```bash
pct exec 126 -- systemctl daemon-reload && pct exec 126 -- systemctl enable --now hakusovitin && pct exec 126 -- systemctl is-active hakusovitin
```
Odotettu: `active`.

```bash
pct exec 126 -- ss -Hltn 'sport = :8899'
```
Odotettu: yksi rivi, jonka osoite on `127.0.0.1:8899`. Muu osoite: pysähdy (estotestit vaativat, että sovitin kuuntelee vain silmukkaosoitetta).

### 7. Kokeet

```bash
pct exec 126 -- curl -s -m 60 -o /dev/null -w '%{http_code}\n' 'http://127.0.0.1:8899/search?q=open+source+metasearch&format=json'
```
Odotettu: `200`. Tämä todistaa koko reitin: sovitin, isäntä, hakukontti, Tor ja Mullvad.

```bash
pct exec 126 -- curl -s -m 10 -o /dev/null -w '%{http_code}\n' -X POST "http://$IP123:8891/haku"
```
Odotettu: `401` (ilman avainta: vastaaja on hakuvälittäjä, ja tunnistus on päällä).

```bash
pct exec 126 -- curl -sS -m 5 -o /dev/null "http://$IP123:8890/"; echo "paluuarvo $?"
```
Odotettu: paluuarvo `28` (aikakatkaisu). Aivon portti ei avaudu CT126:lle.

```bash
pct exec 123 -- sh -c 'journalctl -u aivo-haku-openclaw --since "-30min" -o cat | grep -c -i metasearch'; pct exec 126 -- sh -c 'journalctl -u hakusovitin --since "-30min" -o cat | grep -c -i metasearch'
```
Odotettu: kaksi riviä `0`. Hakusana ei näy kummankaan lokissa.

Tämän jälkeen docs-repon estotestit (`estotestit.sh --kuiva` ja `--aja`, suunnitelman kohta 3.3). Vaatimus on `PETTI 0, SALLITTU EI TOIMI 0` ennen kuin OpenClaw'n asetus vaihdetaan (suunnitelman kohta 6.3, vaiheet 6–8).

## Peruutus

Pelkkä palveluiden pysäytys katkaisee reitin, vaikka säännöt jäisivät paikalleen:

```bash
pct exec 126 -- systemctl disable --now hakusovitin; pct exec 123 -- systemctl disable --now aivo-haku-openclaw hakukontti-openclaw-reitti; pct exec 123 -- systemctl is-active aivo-haku
```
Odotettu: `active` (Aivon haku jatkuu).

Säännöt edellisistä tiedostoista (hakukontti ja isäntä):

```bash
pct push 123 /root/openclaw-haku/nftables.conf.ennen /etc/nftables.conf --perms 0644 && pct exec 123 -- nft -c -f /etc/nftables.conf && pct exec 123 -- nft -f /etc/nftables.conf && pct exec 123 -- nft list chain inet hakukontti input | grep -c 8891
```
Odotettu: `0`. Osoitetiedoston `define CT126` -rivi voi jäädä, koska käyttämätön määrittely ei haittaa.

```bash
install -m 0644 /root/openclaw-haku/aivo-hakuverkko.nft.ennen /etc/aivo-hakuverkko.nft && nft -c -f /etc/aivo-hakuverkko.nft && nft -f /etc/aivo-hakuverkko.nft && nft list chain inet aivo_hakuverkko forward | grep -c 8891
```
Odotettu: `0`. Poista lisäksi rivit `IPOC=` ja `OCSILTA=` tiedostosta `/root/hakukontti/asetukset.env`, jotta seuraava uudelleenkirjoitus ei palauta niitä. Proxmox-palomuurin rivi `dport 8891` poistetaan käsin, jos se lisättiin.

Avaintiedostot (`/etc/aivo-haku/avain-openclaw` ja `/etc/hakusovitin/avain`) poistaa Tony komennolla `shred -u`, jos haku lopetetaan pysyvästi. Viimeinen keino on `pct rollback 123 ennen-openclaw-haku` ja sama CT126:lle. Huomaa, että hakukontin palautus koskee myös Aivon hakua.

## Testit

```bash
python3 -m unittest isanta.openclaw.test_hakusovitin isanta.openclaw.test_hakukieli isanta.hakukontti.test_hakukontti isanta.hakukontti.test_wireguard
```
Odotettu: `OK`. Sovittimen testit ajavat valehakuvälittäjää silmukkaosoitteessa: muunnos GET → POST Bearer-avaimella, vastauksen SearXNG-muoto, 401, aikaraja (myös hitaasti tippuva vastaus), iso vastaus, välittäjän virhekoodit, samanaikaisuusraja ja lokit ilman hakusanaa. Palomuurin testit tarkistavat sääntörivit, ajavat `nft -c`:n ja nimiavaruussimulaation (CT126 → 8891 sallittu vain reitin kanssa, 8890 ja 22 estetty, hakukontti ei avaa yhteyksiä CT126:een), jos `nft`, `unshare` ja `iptables-legacy` ovat saatavilla.
