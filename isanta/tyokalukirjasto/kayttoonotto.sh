#!/usr/bin/env bash
# Tyokalukirjasto v0 kayttoon kontissa 122 (aja rootina kontissa). Ohje: docs/tyokalukirjasto-kayttoonotto.md
#   kayttoonotto.sh                                     kuivaharjoitus: nykytila, ei muuta mitaan
#   kayttoonotto.sh asenna BUNDLE SHA40 --snapshot-otettu NIMI   kayttaja, kansiot, rootin klooni, yksikko (ei kuittausta)
#     asenna ajetaan isannalta, ja se lukee snapshot-listan syotteesta: pct listsnapshot 122 | pct exec 122 -- ... asenna ...
#   kayttoonotto.sh kuittaa SHA40                       kysyy "kylla <sha8>" ja kirjoittaa koko shan (S4; vain paatteelta)
#   kayttoonotto.sh savutesti                           keksitty CSV yksikon lapi, kielteiset kokeet, eristyskoe
#   kayttoonotto.sh peruuta                             yksikko ja kuittaukset pois kaytosta (siirto, ei poistoa)
# Ei verkkoa, ei tunnuksia: kirjasto tulee git-bundlena, ja sen sisallon sitoo sha, jonka Tony kuittaa.
# Poistumiskoodi: 0 OK, 1 epaonnistui, 2 esitarkistus esti.
set -u -o pipefail
umask 022
export LC_ALL=C.UTF-8
J=${TK_JUURI:-}                                  # vain testeja varten
KOODI=${TK_KOODI:-/opt/agentti-pohja}
KIRJASTO=$J/var/lib/aivo-tyokalukirjasto
AJO=$J/var/lib/aivo-tyokaluajo
KUITTAUS=$J/etc/aivo-tyokalu/kuittaukset
YKSIKKO=aivo-tyokalu-ajo.service
KOE=aivo-tyokalu-koe.service
YKSIKKOPOLKU=$J/etc/systemd/system/$YKSIKKO
KOEPOLKU=$J/run/systemd/system/$KOE
KAYTTAJA=aivo-tyokaluajo
MALLI=$KOODI/systemd/$YKSIKKO.mall

ok() { echo "OK: $*"; }
esti() { echo "ESTETTY: $*"; exit 2; }
virhe() { echo "EPAONNISTUI: $*"; exit 1; }
sha_kelpaa() { [[ "${1:-}" =~ ^[0-9a-f]{40}$ ]] || esti "sha ei ole 40 heksamerkkia"; }
kgit() { GIT_CONFIG_NOSYSTEM=1 HOME=/nonexistent git -c core.hooksPath=/dev/null -c "safe.directory=$KIRJASTO" "$@"; }
sha_nyt() { kgit -C "$KIRJASTO" rev-parse --verify --quiet 'HEAD^{commit}' 2>/dev/null; }
ajajana() { ( cd "$KOODI" && runuser -u "$KAYTTAJA" -- env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 "$@" ); }
kirjastokomento() { ajajana /usr/bin/python3 -m aivo.tyokalukirjasto "$@" --kirjasto "$KIRJASTO"; }

esitarkistus() {
  [ "$(id -u)" = 0 ] || [ -n "$J" ] || esti "aja rootina kontissa 122"
  local t; for t in git runuser systemctl python3 useradd install; do command -v "$t" >/dev/null || esti "tyokalu puuttuu: $t"; done
  [ -f "$MALLI" ] && [ -f "$KOODI/aivo/tyokalukirjasto.py" ] || esti "$KOODI: lataaja puuttuu (aja ensin paivita-aivo.sh)"
  # Root ajaa taman kloonin koodia ja asentaa siita yksikon: kloonin pitaa olla rootin.
  [ -n "$J" ] || [ "$(stat -c %U "$KOODI" "$MALLI" | sort -u)" = root ] || esti "$KOODI ei ole rootin omistama"
}

tila() {
  id "$KAYTTAJA" >/dev/null 2>&1 && echo "kayttaja $KAYTTAJA: on" || echo "kayttaja $KAYTTAJA: ei"
  echo "kirjasto: $(sha_nyt || echo ei)"
  if [ -f "$KUITTAUS" ]; then echo "kuittauksia: $(grep -c . "$KUITTAUS")"; else echo "kuittauksia: ei tiedostoa"; fi
  if [ ! -f "$YKSIKKOPOLKU" ]; then echo "yksikko: ei"
  elif cmp -s "$MALLI" "$YKSIKKOPOLKU"; then echo "yksikko: on, sama kuin malli"
  else echo "yksikko: on, ERI kuin malli"; fi
}

# Sama yksikko, vain ExecStart vaihdettu. Ei aja kirjaston koodia, joten ei vaadi kuittausta.
# Lapaisy luetaan koeyksikon omasta lopputuloksesta, ei pelkasta "systemctl start" -paluuarvosta: jos tyyppi ei ole oneshot
# tai ehto ohittaa ajon, start palauttaa 0 ennen kuin koe on ajettu. RemainAfterExit pitaa yksikon muistissa lukemiseen asti:
# muuten systemd voi unohtaa paattyneen yksikon, ja show nayttaa oletusarvot (Result=success, ExecMainStatus=0).
koe_lapi() {
  local nyt a
  nyt=$(systemctl show -p Type -p Result -p ExecMainCode -p ExecMainStatus -p ExecMainExitTimestampMonotonic "$KOE") || return 1
  for a in Type=oneshot Result=success ExecMainCode=1 ExecMainStatus=0; do   # ExecMainCode 1 = CLD_EXITED
    grep -qx -- "$a" <<< "$nyt" || { echo "eristyskoe: odotettu $a"; return 1; }
  done
  grep -qxE 'ExecMainExitTimestampMonotonic=[1-9][0-9]*' <<< "$nyt" || { echo "eristyskoe: koetta ei ajettu loppuun"; return 1; }
}

eristys() {
  local rc=0
  install -d -m 0755 "$(dirname "$KOEPOLKU")"
  systemctl stop "$KOE" 2>/dev/null                # keskeytyneesta ajosta jaanyt aktiivinen koe tekisi startista tyhjan
  sed "s#^ExecStart=.*#ExecStart=/usr/bin/python3 -I $KOODI/isanta/tyokalukirjasto/eristyskoe.py\nRemainAfterExit=yes#" "$YKSIKKOPOLKU" > "$KOEPOLKU" || virhe "koeyksikko"
  systemctl daemon-reload || rc=1
  [ "$rc" != 0 ] || systemctl start "$KOE" || rc=$?
  [ "$rc" != 0 ] || koe_lapi || rc=1
  systemctl stop "$KOE" 2>/dev/null
  [ "$rc" = 0 ] || systemctl reset-failed "$KOE" 2>/dev/null
  rm -f -- "$KOEPOLKU"; systemctl daemon-reload
  [ "$rc" = 0 ] || virhe "eristys EI pida tai koetta ei ajettu, ala ota kayttoon. Syy: journalctl -u $KOE -n 20"
}

# Kontissa ei ole pct:ta, joten isanta syottaa listan: pct listsnapshot 122 | pct exec 122 -- ... asenna ...
snapshot_on() {
  local lista
  [ ! -t 0 ] || esti "snapshot-lista puuttuu. Aja isannalla: pct listsnapshot 122 | pct exec 122 -- $0 asenna ..."
  lista=$(timeout 30 cat) || esti "snapshot-listaa ei saatu luettua"
  [ "$1" != current ] && awk -v n="$1" '$1 == "`->" && $2 == n { on = 1 } END { exit !on }' <<< "$lista" \
    || esti "snapshotia $1 ei ole listassa (pct listsnapshot 122)"
}

asenna() {
  local bundle=${1:-} sha=${2:-} uusi=$KIRJASTO.uusi vanha
  sha_kelpaa "$sha"
  [ "${3:-}" = --snapshot-otettu ] && [[ "${4:-}" =~ ^[A-Za-z][A-Za-z0-9_-]{0,39}$ ]] || esti "puuttuu: --snapshot-otettu NIMI"
  [ -f "$bundle" ] || esti "bundlea ei ole"
  snapshot_on "$4"
  [ ! -e "$uusi" ] || esti "$uusi on jo olemassa (keskeytynyt ajo): tarkista ja siirra pois"
  # 1. klooni sivuun; mitaan kaytossa olevaa ei kosketa ennen kuin sha tasmaa
  kgit -c transfer.fsckObjects=true clone --quiet --no-checkout --template= --branch main "$bundle" "$uusi" 2>/dev/null || { rm -rf -- "$uusi"; esti "bundlea ei voi kloonata"; }
  if [ "$(GIT_CONFIG_NOSYSTEM=1 HOME=/nonexistent git -C "$uusi" rev-parse HEAD 2>/dev/null)" != "$sha" ] \
     || ! GIT_CONFIG_NOSYSTEM=1 HOME=/nonexistent git -C "$uusi" fsck --strict --no-dangling >/dev/null 2>&1; then
    rm -rf -- "$uusi"; esti "bundlen main ei ole $sha"
  fi
  # 2. kayttaja ja kansiot
  id "$KAYTTAJA" >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin "$KAYTTAJA" || virhe "useradd"
  install -d -m 0755 "$J/etc/aivo-tyokalu" "$AJO" || virhe "kansiot"
  install -d -o "$KAYTTAJA" -g "$KAYTTAJA" -m 0700 "$AJO/tyo" "$AJO/tulos" || virhe "ajokansiot"
  [ -e "$AJO/syote.json" ] || { echo '{}' > "$AJO/syote.json" && chmod 0644 "$AJO/syote.json"; } || virhe "syote.json"
  [ -e "$KUITTAUS" ] || { : > "$KUITTAUS" && chmod 0644 "$KUITTAUS"; } || virhe "kuittaustiedosto"
  # 3. klooni paikalleen (vanha jaa talteen) ja yksikko
  if [ -e "$KIRJASTO" ]; then vanha=$KIRJASTO.vanha-$(date +%Y%m%d%H%M%S); mv -- "$KIRJASTO" "$vanha" || virhe "vanhan kloonin siirto"; echo "vanha klooni: $vanha"; fi
  mv -- "$uusi" "$KIRJASTO" || virhe "kloonin siirto"
  chmod -R u=rwX,go=rX "$KIRJASTO"
  install -D -m 0644 "$MALLI" "$YKSIKKOPOLKU" && systemctl daemon-reload || virhe "yksikon asennus"
  ajajana test -r aivo/tyokalukirjasto.py || virhe "$KAYTTAJA ei voi lukea kansiota $KOODI"
  eristys
  ok "eristys pitaa"
  tila
  ok "asennettu ${sha:0:8}, ei viela kuitattu"
}

kuittaa() {
  local sha=${1:-} vastaus
  sha_kelpaa "$sha"
  [ "$(sha_nyt)" = "$sha" ] || esti "asennettu kirjasto ei ole $sha"
  [ -f "$KUITTAUS" ] || esti "kuittaustiedosto puuttuu (aja ensin asenna)"
  grep -qx "kylla $sha" "$KUITTAUS" && { ok "oli jo kuitattu ${sha:0:8}"; return; }
  [ -t 0 ] || [ -n "$J" ] || esti "kuittaus vain paatteelta"
  printf 'Kirjoita: kylla %s (tai ei): ' "${sha:0:8}"
  IFS= read -r vastaus || vastaus=""
  case "$vastaus" in "kylla ${sha:0:8}"|$'kyll\xc3\xa4 '"${sha:0:8}") ;; *) esti "ei kuitattu" ;; esac
  echo "kylla $sha" >> "$KUITTAUS" || virhe "kuittauksen kirjoitus"
  ok "kuitattu ${sha:0:8}"
}

siivoa_savutesti() {
  rm -f -- "$AJO/tyo/savutesti.csv"
  echo '{}' > "$AJO/syote.json"
  systemctl reset-failed "$YKSIKKO" 2>/dev/null || true
}

savutesti() {
  local rc ulos tulos tyhja sha
  [ -f "$YKSIKKOPOLKU" ] && [ -f "$AJO/syote.json" ] || esti "yksikkoa ei ole asennettu"
  [ "$(cat "$AJO/syote.json")" = '{}' ] || esti "syote.json ei ole tyhja: toinen ajo voi olla kesken (jos ei ole: kirjoita tiedostoon {})"
  sha=$(sha_nyt) || esti "kirjastoa ei ole"
  trap siivoa_savutesti EXIT
  # a) lataaja ajokayttajana
  ulos=$(kirjastokomento tarkista --kuittaus "$KUITTAUS") || virhe "a) lataaja: $ulos"
  ok "a) lataaja: $ulos"
  # b) kuittaamaton kirjasto hylataan (tyhja rootin tiedosto samassa rootin kansiossa)
  tyhja=$J/etc/aivo-tyokalu/tyhja-savutesti; : > "$tyhja"; chmod 0644 "$tyhja"
  ulos=$(kirjastokomento tarkista --kuittaus "$tyhja"); rc=$?; rm -f -- "$tyhja"
  [ "$rc" = 2 ] && [[ "$ulos" == *"ei ole kuitattu"* ]] || virhe "b) kuittaamaton meni lapi (paluu $rc)"
  ok "b) kuittaamaton hylattiin"
  # c) eristys uudelleen
  eristys
  ok "c) eristys pitaa (ei verkkoa, muiden kansiot eivat nay, ei kirjoitusta)"
  # d) keksitty CSV yksikon lapi
  # Ajokayttajana: kansio on sen oma, joten root ei kirjoita sinne (symlinkki voisi ohjata kirjoituksen muualle).
  ajajana /bin/sh -c 'umask 077; printf "nimi,pisteet\nAada,10\nEero,20\nIida,\n" > "$1"' sh "$AJO/tyo/savutesti.csv" || virhe "d) CSV:n kirjoitus"
  echo '{"tiedosto": "savutesti.csv"}' > "$AJO/syote.json"
  systemctl start "$YKSIKKO" || virhe "d) ajo. Syy: journalctl -u $YKSIKKO -n 20"
  tulos=$(ls -t "$AJO"/tulos/csv_yhteenveto-"${sha:0:8}"-*.json 2>/dev/null | head -1)
  [ -n "$tulos" ] || virhe "d) tulostiedostoa ei ole"
  python3 -I -c 'import json,sys
d = json.load(open(sys.argv[1]))
o = {"sarakkeet": ["nimi", "pisteet"], "rivimaara": 3,
     "numerosarakkeet": {"pisteet": {"min": 10.0, "max": 20.0, "keskiarvo": 15.0, "tyhjia": 1}}}
sys.exit(0 if d.get("tila") == "ok" and d.get("kirjasto_sha") == sys.argv[2] and d.get("tulos") == o else 1)' "$tulos" "$sha" \
    || virhe "d) tulos ei ole odotettu: $tulos"
  ok "d) csv_yhteenveto: 3 rivia, pisteet min 10, max 20, keskiarvo 15, tyhjia 1"
  # e) polku tyokansion ulkopuolelle hylataan
  echo '{"tiedosto": "../syote.json"}' > "$AJO/syote.json"
  if systemctl start "$YKSIKKO" 2>/dev/null; then virhe "e) ulkopuolinen polku meni lapi"; fi
  rc=$(systemctl show -p ExecMainStatus --value "$YKSIKKO")
  systemctl reset-failed "$YKSIKKO" 2>/dev/null
  [ "$rc" = 2 ] || virhe "e) odotettu paluuarvo 2, saatiin $rc"
  ok "e) tyokansion ulkopuolinen polku hylattiin"
  ok "savutesti 5/5"
}

peruuta() {
  local aika; aika=$(date +%Y%m%d%H%M%S)
  systemctl stop "$YKSIKKO" 2>/dev/null
  [ ! -e "$KUITTAUS" ] || mv -- "$KUITTAUS" "$KUITTAUS.pois-$aika" || virhe "kuittausten siirto"
  [ ! -e "$YKSIKKOPOLKU" ] || mv -- "$YKSIKKOPOLKU" "$J/etc/aivo-tyokalu/$YKSIKKO.pois-$aika" || virhe "yksikon siirto"
  systemctl daemon-reload
  ok "peruutettu: lataaja hylkaa kirjaston, yksikkoa ei ole (kayttaja ja klooni jaivat)"
}

komento=${1:-}; [ $# -gt 0 ] && shift
case "$komento" in
  "") esitarkistus; tila; ok "kuivaharjoitus, mitaan ei muutettu" ;;
  asenna|kuittaa|savutesti|peruuta) esitarkistus; "$komento" "$@" ;;
  *) esti "tuntematon komento (asenna, kuittaa, savutesti, peruuta)" ;;
esac
