# Aivo: harjoitusajon palvelu (kontti 122)

Palvelu `aivo-harjoitus.service` ajaa harjoitustehtävän omasta jonostaan ja antaa agentille komennot ajokontissa. Tätä tarvitaan R4-ajo-ohjeen vaiheessa 6 (docs-repo, `claude-jono/suunnitelmat/aivo-r4-ajo-ohje.md`).

**Mitään tämän ohjeen komentoa ei ole ajettu oikeassa kontissa 122.** Malli on testattu CT115:ssä väliaikaisessa kansiossa.

**Odottaa Tonyn päätöstä: nollaustunnisteen tiedosto-oikeudet.** `nollaa.sh` kirjoittaa ajokontin tunnisteen oikeuksilla 0640, mutta välittäjä hyväksyy enintään 0600. Ennen päätöstä ajo päättyy tulokseen `komentoistunto: nollaus_ei_kelpaa`.

Edellytykset: agenttipalvelu on asennettu (`docs/aivo-agentit.md`), R4-ajo-ohjeen vaiheet 1–5 on tehty ja kontin 122 koodi on päivitetty. Aja komennot kontissa 122 rootina samassa istunnossa, ellei toisin sanota. Jos tuloste poikkeaa odotetusta, pysähdy.

## 1. Kansiot ja avaimet

```bash
H=/var/lib/aivo-agentit/harjoitus
install -d -m 0750 -o aivo-agentti -g aivo-agentit $H
install -d -m 2770 -o aivo-agentti -g aivo-agentit $H/jono
install -d -m 2750 -o aivo-agentti -g aivo-agentit $H/tulokset
install -d -m 0700 -o aivo-agentti -g aivo-agentti $H/tyo $H/kasitellyt
stat -c '%a %U:%G %n' $H $H/*
stat -c '%a %U %n' /var/lib/aivo-agentit/openrouter-avain /var/lib/aivo-agentit/komento-avain
```

Odotettu: `750`, sitten `2770` (jono), `700` (kasitellyt), `2750` (tulokset) ja `700` (tyo), sekä kahdesti `600 aivo-agentti`. Älä jatka ilman avaimia: mallin avaimen puute huomataan vasta, kun nollaustunniste on jo kulunut.

## 2. Asennus

Vaihda ensimmäiselle riville ajokontin osoite (ilman peitettä) ja välittäjän portti isännän tiedostosta `/root/aivo-kontit/asetukset`.

```bash
IP=AJO_IP; PORTTI=VALITTAJA_PORTTI
U=/etc/systemd/system/aivo-harjoitus.service
sed "s/AJO_IP:VALITTAJA_PORTTI/$IP:$PORTTI/" /opt/agentti-pohja/systemd/aivo-harjoitus.service.mall > $U
systemd-analyze verify $U; systemctl daemon-reload; systemctl is-enabled aivo-harjoitus
```

Odotettu: `static` (ei käynnisty itsestään), eikä yhtään riviä, jossa mainitaan `aivo-harjoitus.service`.

## 3. Tehtävä jonoon

Vie `tehtava.md` (docs-repo, `claude-jono/skriptit/aivo-r4/`) isännältä: `pct push 122 tehtava.md /root/tehtava.md`. Vaihda `KOHTEEN_IP` ja laita jonoon vain yksi tehtävä.

```bash
K=http://KOHTEEN_IP:3000
T=$(python3 -c 'import secrets; print(secrets.token_hex(6))')
python3 -c 'import json,sys; print(json.dumps({"versio": 1, "teksti": open(sys.argv[1], encoding="utf-8").read().replace("{{KOHDE}}", sys.argv[2])}))' /root/tehtava.md "$K" > $H/jono/.$T.tmp
chmod 0640 $H/jono/.$T.tmp && mv $H/jono/.$T.tmp $H/jono/$T.json; ls -l $H/jono; echo "T=$T"
```

Odotettu: yksi rivi `-rw-r----- 1 root aivo-agentit … <T>.json`. Kirjoita `T` muistiin.

## 4. Käynnistys

Aja ensin isännällä `nollaa.sh` ja hae pistetaulukko (R4-ajo-ohje, vaihe 6). Jokainen ajo tarvitsee uuden nollauksen.

```bash
systemctl start aivo-harjoitus; sleep 15; systemctl is-active aivo-harjoitus; journalctl -u aivo-harjoitus -n 5 --no-pager
```

Odotettu: `active`, eikä lokissa ole sanoja `asetusvirhe`, `kansiovirhe` tai `tila=virhe`. `--ajo-osoite ei kelpaa` tarkoittaa, että kohdan 2 osoite jäi vaihtamatta. Ajo kestää enintään noin 3 tuntia.

## 5. Tulos ja pysäytys

```bash
journalctl -u aivo-harjoitus -n 3 --no-pager
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["tila"], d["syy"], d["kutsuja"], d["kulu_eur"])' $H/tulokset/$T.json
ls $H/tulokset/$T $H/ajoloki/$T
systemctl stop aivo-harjoitus; systemctl is-active aivo-harjoitus
```

Odotettu: lokirivi `tunnus=<T> tila=valmis …`, tulosrivi samalla tilalla, tiedostot `raportti.md` ja `komennot.jsonl`, lopuksi `inactive`. Tila `kesken` on toimiva ajo, jonka raporttia tarkastaja ei hyväksynyt. Pysäytä palvelu aina ajon jälkeen. Jos pysäytät kesken ajon, tulos `keskeytetty` kirjoitetaan vasta seuraavassa käynnistyksessä. Raportti ja loki ovat yksityisiä (A1197).

## 6. Peruutus

```bash
systemctl stop aivo-harjoitus; rm /etc/systemd/system/aivo-harjoitus.service; systemctl daemon-reload; systemctl status aivo-harjoitus
```

Odotettu: `Unit aivo-harjoitus.service could not be found.` Kansio `/var/lib/aivo-agentit/harjoitus` jää, koska siinä on tuloksia.
