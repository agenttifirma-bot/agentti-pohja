#!/usr/bin/env bash
# =============================================================================
# paivita-aivo.sh - paivittaa kontin 122 Aivon (/opt/agentti-pohja) mainin karkeen yhdella komennolla (aja rootina
# kontissa 122). Korvaa commit-kohtaiset kasiohjeet (docs-repo suunnitelmat/aivo-paivitys-122-*.md, vaiheet b-g).
#
# KAYTTO
#   paivita-aivo.sh                                  kuivaharjoitus: esitarkistus, fetch, muutoslista; ei muuta mitaan
#   paivita-aivo.sh --aja --snapshot-otettu NIMI     ff-merge, palvelut uudelleen, tarkistus, tarvittaessa paluu
#   Valinnaiset: --tarkistus-arg ARG (toistettava; valitetaan aivo.tarkista_asennukselle, esim. --ohita-taustaajo)
#
# Vaiheet: esitarkistus (puhdas puu, VANHA, palvelun kayttaja, asetusten NIMET) -> git fetch -> vain fast-forward
# -> (--aja) merge --ff-only UUSI -> aivo-chat uudelleen, aivo-agentit uudelleen vain jos se on aktiivinen
# -> runuser -u <kayttaja> -- python3 -m aivo.tarkista_asennus UUSI -> koekirjaus --commit UUSI
# -> koekirjauksen agenttiosa aivo-agentit-palvelun kayttajana (koekirjaus.agentit_aliprosessina, PR #505), jos palvelu
#    on asennettu ja sen User ei ole tyhja, root eika sama kuin chatilla; muuten loppuriville "agenttiosa ohitettu (syy)".
# Paluu VANHAan (checkout --detach VANHA ja palvelut uudelleen), jos uudelleenkaynnistys epaonnistuu tai tarkistuksessa
# on VIKA-rivi, jota ei ollut ennen paivitysta (tarkistus ajetaan esitarkistuksessa myos VANHAlle).
# Koekirjausten paluuarvot kirjataan loppuriville, mutta se ei kaynnista paluuta (se on kirjaus, ei portti).
#
# Snapshot otetaan isannalla (pct snapshot), joten skripti ei voi ottaa sita: kuivaharjoitus tulostaa komennon, ja
# --aja vaatii nimen valitsimella --snapshot-otettu (nimi kirjataan lokiin).
# Rajat: ei lue .env- eika EnvironmentFile-tiedostoja, ei tulosta ymparistomuuttujien arvoja (vain nimet), ei
# muuta systemd-yksikoita, kayttajia eika asetuksia. Verkko: vain git fetch (origin).
# Poistumiskoodi: 0 = OK (myos kuivaharjoitus ja ajan tasalla), 1 = epaonnistui ja palautettu VANHAan,
# 2 = esitarkistus esti (mitaan ei muutettu), 3 = paluu VANHAan epaonnistui (loppurivi kertoo tilan).
# Loppurivi on aina "OK: ..." tai "EPAONNISTUI: ...". Loki: /var/log/paivita-aivo.log (vaiheet, commitit, tilat).
# =============================================================================
set -u -o pipefail
export LC_ALL=C.UTF-8

KOODI=${PAIVITA_AIVO_KOODI:-/opt/agentti-pohja}
HAARA=${PAIVITA_AIVO_HAARA:-main}
LOKI=${PAIVITA_AIVO_LOKI:-/var/log/paivita-aivo.log}
LUKKO=${PAIVITA_AIVO_LUKKO:-/run/lock/paivita-aivo.lock}
PYTHON=${PAIVITA_AIVO_PYTHON:-python3}
KONTTI=${PAIVITA_AIVO_KONTTI:-122}
ODOTA_S=${PAIVITA_AIVO_ODOTA_S:-5}              # odotus uudelleenkaynnistyksen jalkeen ennen is-activea ja tarkistusta
SALLI_EI_ROOT=${PAIVITA_AIVO_SALLI_EI_ROOT:-0}  # vain testeja varten
CHAT=aivo-chat
AGENTIT=aivo-agentit
EPA=$(printf 'EP\xc3\x84ONNISTUI')

AJA=0; MUUTOS_TEHTY=0; PALVELUT_KOSKETTU=0; SNAPSHOT=""; TARKISTUS_ARGS=()
VANHA=""; UUSI=""; KAYTTAJA=""; GIT_OMISTAJA=""
MUUTOS_ALKANUT=0; AGENTIT_UUDELLEEN=0; LOPETETTU=0; PALUU_KAYNNISSA=0
AGENTTI_TULOS=""; ENNEN_RC=""; ENNEN_VIAT=""; TARKISTUS_RC=""                       # tarkistus VANHAlle: paluuarvo ja VIKA-nimet
T=""

# ---- aputoiminnot -----------------------------------------------------------------
info() { local m; m="[$(date +%H:%M:%S)] $*"; echo "$m"; echo "$m" >> "$LOKI" 2>/dev/null || true; }
loki() { echo "[$(date +%H:%M:%S)] $*" >> "$LOKI" 2>/dev/null || true; }   # vain lokiin
lyhyt() { echo "${1:0:7}"; }

lopeta() {                              # $1 = koodi, $2 = loppurivi ilman etuliitetta
  [ "$LOPETETTU" = 1 ] && return; LOPETETTU=1
  [ -n "$T" ] && [ -d "$T" ] && rm -rf -- "$T"
  if [ "$MUUTOS_TEHTY" = 1 ] && [ "$1" != 1 ]; then
    echo "peruutus: $(peruutuskomento)"
    echo "peruutus koko kontille (isannalla): pct stop $KONTTI && pct rollback $KONTTI ${SNAPSHOT:-<snapshot>} && pct start $KONTTI"
  fi
  local r
  if [ "$1" = 0 ]; then r="OK: $2"; else r="$EPA: $2"; fi
  echo "$r"; loki "$r (poistumiskoodi $1)"
  exit "$1"
}
esti() { lopeta 2 "$*; mitaan ei muutettu"; }

peruutuskomento() {
  local k=""
  [ -n "$GIT_OMISTAJA" ] && [ "$GIT_OMISTAJA" != root ] && k="runuser -u $GIT_OMISTAJA -- "
  k+="git -C $KOODI checkout --detach $(lyhyt "$VANHA") && systemctl restart $CHAT"
  [ "$AGENTIT_UUDELLEEN" = 1 ] && k+=" && systemctl restart $AGENTIT"
  echo "$k"
}

# Git ajetaan kloonin omistajana (root ei kirjoita toisen kayttajan repoon eika tarvitse safe.directory-poikkeusta).
kgit() {
  if [ -z "$GIT_OMISTAJA" ] || [ "$GIT_OMISTAJA" = "$(id -un)" ]; then
    git -C "$KOODI" "$@" 9>&-
  else
    local koti; koti=$(getent passwd "$GIT_OMISTAJA" | cut -d: -f6); [ -d "${koti:-}" ] || koti=/nonexistent
    runuser -u "$GIT_OMISTAJA" -- env HOME="$koti" git -C "$KOODI" "$@" 9>&-
  fi
}

# Palvelun kayttajana, puhtaalla ymparistolla, kloonin juuressa. Root ei aja uutta koodia.
# kayttajana_u KAYTTAJA KOMENTO...: sama annetulle kayttajalle (agenttiosan koekirjaus aivo-agentit-palvelun kayttajana).
kayttajana_u() { local k=$1; shift; ( cd "$KOODI" && runuser -u "$k" -- env -i HOME=/nonexistent PATH="$PATH" LC_ALL=C.UTF-8 "$@" 9>&- ); }
kayttajana() { kayttajana_u "$KAYTTAJA" "$@"; }

yksikko_tila() { systemctl show -p "$1" --value "$2" 2>/dev/null | head -1; }

# VIKA-rivien nimet tarkistuksen tulosteesta: "VIKA nimi: syy" -> "nimi"; sanat, jotka alkavat /-merkilla, pois.
viat() {
  sed -n 's/^VIKA \{1,\}\([^:]*\):.*/\1/p' "$1" \
    | awk '{o=""; for(i=1;i<=NF;i++) if (substr($i,1,1)!="/") o=o (o==""?"":" ") $i; print (o==""?"nimeton":o)}' \
    | LC_ALL=C sort -u
}

# Tarkistuksen rivit ilman syytekstia (syyssa voi olla asetusten arvoja, esim. jonon polku): "TILA nimi".
tilat() { sed -n 's/^\(OK\|VIKA\|OHITETTU\) \{1,\}\([^:]*\):.*/\1 \2/p' "$1" | awk '{o=""; for(i=1;i<=NF;i++) if (substr($i,1,1)!="/") o=o (o==""?"":" ") $i; print o}'; }

aja_tarkistus() {                       # $1 = commit, $2 = tulostiedosto; paluuarvo = tarkistuksen paluuarvo
  kayttajana "$PYTHON" -B -m aivo.tarkista_asennus "$1" --koodi "$KOODI" ${TARKISTUS_ARGS[@]+"${TARKISTUS_ARGS[@]}"} > "$2" 2>&1
}

# ---- vaiheet -----------------------------------------------------------------------
esitarkistus() {
  [ "$SALLI_EI_ROOT" = 1 ] || [ "$(id -u)" = 0 ] || esti "aja rootina kontissa $KONTTI"
  command -v git >/dev/null && command -v runuser >/dev/null && command -v systemctl >/dev/null && command -v flock >/dev/null \
    && command -v timeout >/dev/null || esti "tyokalu puuttuu (git, runuser, systemctl, flock tai timeout)"
  [ -d "$KOODI/.git" ] || esti "$KOODI ei ole git-klooni"
  GIT_OMISTAJA=$(stat -c %U "$KOODI") && [ "$GIT_OMISTAJA" != UNKNOWN ] || esti "kloonin omistajaa ei saatu (ei passwd-rivia)"
  local tila
  VANHA=$(kgit rev-parse HEAD 2>/dev/null) && [ "${#VANHA}" = 40 ] \
    || { VANHA=""; esti "git rev-parse epaonnistui (esim. dubious ownership); ala muuta git-asetuksia"; }
  info "VANHA: $VANHA (kloonin omistaja $GIT_OMISTAJA)"
  tila=$(kgit status --porcelain 2>/dev/null) || esti "git status epaonnistui"
  if [ -n "$tila" ]; then
    echo "$tila" | head -10
    esti "koodihakemistossa on paikallisia muutoksia (git status --porcelain)"
  fi
  [ "$(yksikko_tila LoadState "$CHAT")" = loaded ] || esti "$CHAT ei ole asennettu (LoadState ei loaded)"
  KAYTTAJA=$(yksikko_tila User "$CHAT")
  [ -n "$KAYTTAJA" ] || esti "$CHAT: User= puuttuu; tarkistusta ei ajeta rootina"
  [ "$KAYTTAJA" != root ] || esti "$CHAT ajetaan rootina; tarkistusta ei ajeta rootina"
  info "palvelun kayttaja: $KAYTTAJA"
  [ "$GIT_OMISTAJA" = "$KAYTTAJA" ] \
    || info "HUOM: kloonin omistaja $GIT_OMISTAJA ei ole palvelun kayttaja $KAYTTAJA: tarkistuksen commit-rivi voi olla VIKA (git: dubious ownership)"
  # Asetukset vain nimina (28.11. vaihe b): ei arvoja, ei EnvironmentFile-tiedostojen polkuja eika sisaltoa.
  local nimet n
  nimet=$(systemctl show -p Environment --value "$CHAT" 2>/dev/null | grep -o -E '(^|[[:space:]]|")AIVO_[A-Z0-9_]+=' | tr -d ' =\t"' | LC_ALL=C sort -u | tr '\n' ' ' | sed 's/ $//')
  info "Environment-nimet: ${nimet:-ei AIVO_-riveja}"
  n=$(systemctl show -p EnvironmentFiles --value "$CHAT" 2>/dev/null | grep -c .)
  if [ "${n:-0}" -gt 0 ]; then info "HUOM: EnvironmentFile-riveja $n kpl (arvot voittavat Environment-rivit; sisaltoa ei lueta)"
  else info "EnvironmentFile: ei"; fi
  nimet=$(systemctl show -p ExecStart --value "$CHAT" 2>/dev/null | grep -o -E '(^|[[:space:]])--[a-z0-9][a-z0-9-]*' | tr -d ' \t' | LC_ALL=C sort -u | tr '\n' ' ' | sed 's/ $//')
  if [ -n "$nimet" ]; then info "HUOM: ExecStart-valitsimet (voittavat ymparistomuuttujat): $nimet"
  else info "ExecStart-valitsimet: ei"; fi
}

hae() {
  info "git fetch origin"
  kgit fetch --quiet origin >/dev/null 2>&1 || esti "git fetch epaonnistui (verkko tai oikeudet)"
  UUSI=$(kgit rev-parse "origin/$HAARA" 2>/dev/null) && [ "${#UUSI}" = 40 ] || { UUSI=""; esti "origin/$HAARA puuttuu"; }
  info "UUSI: $UUSI (origin/$HAARA)"
  if [ "$UUSI" = "$VANHA" ]; then lopeta 0 "ajan tasalla $(lyhyt "$VANHA"), ei muutoksia"; fi
  kgit merge-base --is-ancestor "$VANHA" "$UUSI" \
    || esti "VANHA $(lyhyt "$VANHA") ei ole origin/$HAARA:n esivanhempi (vain fast-forward sallitaan)"
  local lista n
  lista=$(kgit log --oneline "$VANHA..$UUSI" -- aivo/)
  n=$(printf '%s' "$lista" | grep -c .)
  info "muutokset hakemistossa aivo/: $n committia (git log --oneline $(lyhyt "$VANHA")..$(lyhyt "$UUSI") -- aivo/)"
  [ -n "$lista" ] && echo "$lista"
  kgit diff --quiet "$VANHA" "$UUSI" -- systemd/ \
    || info "HUOM: systemd/-mallit muuttuivat (git diff --stat $(lyhyt "$VANHA") $(lyhyt "$UUSI") -- systemd/); skripti ei asenna yksikoita"
  if kgit cat-file -e "$UUSI:aivo/paivitys_esitarkistus.py" 2>/dev/null; then
    info "vihje: asetusten esitarkistus uuden version saannoilla: docs/aivo-chat.md, osio Paivityksen esitarkistus"
  fi
}

tarkistus_ennen() {                     # vain luku: VANHAn tarkistus, jotta paivityksen jalkeen nahdaan vain uudet viat
  if ! kgit cat-file -e "$VANHA:aivo/tarkista_asennus.py" 2>/dev/null; then
    info "tarkistus ennen: aivo.tarkista_asennus puuttuu VANHAsta (paivityksen jalkeen vaaditaan paluu=0)"; return
  fi
  local rc=0
  aja_tarkistus "$VANHA" "$T/ennen.txt" || rc=$?
  ENNEN_RC=$rc; ENNEN_VIAT=$(viat "$T/ennen.txt" | tr '\n' ';')
  if [ "$rc" = 0 ]; then info "tarkistus ennen (VANHA): paluu=0"
  else
    info "HUOM: tarkistus ennen (VANHA): paluu=$rc, VIKA: ${ENNEN_VIAT:-ei nimettyja}"
    info "HUOM: nama viat eivat kaynnista paluuta; vain uusi VIKA-rivi kaynnistaa"
  fi
}

kuivaharjoitus_loppu() {
  info "snapshot isannalla ennen --aja: pct snapshot $KONTTI ennen-$(lyhyt "$UUSI") && pct listsnapshot $KONTTI"
  info "sitten: $0 --aja --snapshot-otettu ennen-$(lyhyt "$UUSI")${TARKISTUS_ARGS[*]:+ (lisaksi samat --tarkistus-arg-valinnat)}"
  lopeta 0 "kuivaharjoitus $(lyhyt "$VANHA") -> $(lyhyt "$UUSI"), mitaan ei muutettu"
}

kaynnista() {                           # $1 = yksikko; paluu 0 vain, jos restart onnistui ja palvelu on active
  systemctl restart "$1" >/dev/null 2>&1 || { info "VIRHE: systemctl restart $1 epaonnistui"; return 1; }
  sleep "$ODOTA_S"
  local t; t=$(systemctl is-active "$1" 2>/dev/null)
  [ "$t" = active ] || { info "VIRHE: $1 ei ole active vaan ${t:-tuntematon}"; return 1; }
  info "$1: active"
}

paluu() {                               # $1 = vaihe, jossa epaonnistui
  local vaihe=$1 ok=1
  PALUU_KAYNNISSA=1
  info "paluu VANHAan $(lyhyt "$VANHA") (syy: $vaihe)"
  if kgit checkout --quiet --detach "$VANHA" >/dev/null 2>&1 && [ "$(kgit rev-parse HEAD 2>/dev/null)" = "$VANHA" ]; then
    info "koodi palautettu: $(lyhyt "$VANHA")"
  else
    ok=0; info "VIRHE: checkout --detach $(lyhyt "$VANHA") epaonnistui"
  fi
  if [ "$PALVELUT_KOSKETTU" = 1 ]; then
    kaynnista "$CHAT" || ok=0
    [ "$AGENTIT_UUDELLEEN" = 1 ] && { kaynnista "$AGENTIT" || ok=0; }
  fi
  MUUTOS_ALKANUT=0                      # ei toista paluuta, jos keskeytys tulee taman jalkeen
  if [ "$ok" = 1 ]; then lopeta 1 "$vaihe; palautettu VANHAan $(lyhyt "$VANHA")"; fi
  lopeta 3 "$vaihe; PALUU VANHAan $(lyhyt "$VANHA") EPAONNISTUI (HEAD $(lyhyt "$(kgit rev-parse HEAD 2>/dev/null)"), $CHAT $(systemctl is-active "$CHAT" 2>/dev/null)); tarkista kasin"
}

paivita() {
  info "snapshot (Tonyn ilmoittama): $SNAPSHOT"
  case "$SNAPSHOT" in *"$(lyhyt "$UUSI")"*) ;; *) info "HUOM: snapshotin nimessa ei ole UUDEN lyhytta tunnusta $(lyhyt "$UUSI")" ;; esac
  [ "$(systemctl is-active "$AGENTIT" 2>/dev/null)" = active ] && AGENTIT_UUDELLEEN=1
  [ "$AGENTIT_UUDELLEEN" = 1 ] || info "$AGENTIT ei ole aktiivinen: ohitetaan"
  MUUTOS_ALKANUT=1; MUUTOS_TEHTY=1
  info "git merge --ff-only $(lyhyt "$UUSI")"
  kgit merge --quiet --ff-only "$UUSI" >/dev/null 2>&1 && [ "$(kgit rev-parse HEAD 2>/dev/null)" = "$UUSI" ] \
    || paluu "merge --ff-only"
  PALVELUT_KOSKETTU=1
  kaynnista "$CHAT" || paluu "$CHAT uudelleen"
  if [ "$AGENTIT_UUDELLEEN" = 1 ]; then kaynnista "$AGENTIT" || paluu "$AGENTIT uudelleen"; fi
  local rc=0 uudet
  info "tarkistus: runuser -u $KAYTTAJA -- $PYTHON -m aivo.tarkista_asennus $(lyhyt "$UUSI")"
  aja_tarkistus "$UUSI" "$T/jalkeen.txt" || rc=$?
  tilat "$T/jalkeen.txt"
  if [ "$rc" != 0 ]; then
    uudet=$(viat "$T/jalkeen.txt" | while IFS= read -r v; do case ";$ENNEN_VIAT" in *";$v;"*) ;; *) echo "$v" ;; esac; done | tr '\n' ';')
    # Paluu aina, paitsi jos tarkistus ajoi loppuun (paluu 1, VIKA-riveja on) ja kaikki VIKA-nimet olivat jo ennen.
    if [ -z "$ENNEN_RC" ] || [ "$ENNEN_RC" = 0 ] || [ "$rc" != 1 ] || [ -n "$uudet" ] || [ -z "$(viat "$T/jalkeen.txt")" ]; then
      info "tarkistus paluu=$rc, uudet VIKA: ${uudet:-ei nimettyja}"
      paluu "tarkistus paluu=$rc"
    fi
    info "tarkistus paluu=$rc, mutta samat viat kuin ennen paivitysta: ei paluuta"
  else
    info "tarkistus paluu=0"
  fi
  TARKISTUS_RC=$rc
  [ "$rc" = 0 ] || info "syyt: cd $KOODI && runuser -u $KAYTTAJA -- $PYTHON -m aivo.tarkista_asennus $(lyhyt "$UUSI")"
  MUUTOS_ALKANUT=0                      # paivitys on hyvaksytty: keskeytys koekirjauksessa ei enaa palauta
  local kk="ohitettu (aivo.koekirjaus puuttuu)" krc=0 ak="ohitettu (aivo.koekirjaus puuttuu)"
  if [ -f "$KOODI/aivo/koekirjaus.py" ]; then
    info "koekirjaus: runuser -u $KAYTTAJA -- $PYTHON -m aivo.koekirjaus --commit $(lyhyt "$UUSI")"
    kayttajana "$PYTHON" -B -m aivo.koekirjaus --commit "$UUSI" --koodi "$KOODI" || krc=$?
    kk="paluu=$krc"; info "koekirjaus paluu=$krc"
    agenttikirjaus; ak=$AGENTTI_TULOS
  fi
  lopeta 0 "$(lyhyt "$VANHA") -> $(lyhyt "$UUSI"), tarkistus paluu=$rc, koekirjaus $kk, agenttiosa $ak"
}

# Koekirjauksen agenttiosa: aivo.koekirjaus tarkistaa agentit vain aivo-agentit-palvelun kayttajana tai rootina, joten
# chatin kayttajana ajettu kirjaus antaa siita rivin "OHITETTU agentit: eri kayttaja kuin agenttipalvelulla". Root ei
# aja Aivon koodia, joten agenttiosa ajetaan erikseen palvelun kayttajana samalla puhtaalla ymparistolla kuin
# kayttajana(). Ajetaan koekirjauksen oma aliprosessin paaohjelma agentit_aliprosessina (PR #505): pelkalla runuserilla
# ei ole yksikon liitoksia, joten se kirjaa kulukirjanpidon OHITETTU-tilaan eika anna vaaraa VIKA-rivia (suora
# "python3 -m aivo.koekirjaus" palvelun kayttajana antaisi). Ilman sita (vanha versio) agenttiosa ohitetaan syineen.
# Rivit (vain tila ja nimi) tulostetaan ja kirjataan lokiin. Asettaa AGENTTI_TULOS (loppurivin osa):
# "paluu=N (agentit: OK a, VIKA v, OHITETTU o)" tai "ohitettu (syy)".
AGENTTI_KOODI='import sys; sys.path.insert(0, sys.argv[1]); from aivo import koekirjaus; sys.exit(koekirjaus.agentit_aliprosessina())'
AGENTTI_AIKARAJA=${PAIVITA_AIVO_AGENTTI_AIKARAJA:-60}
agenttikirjaus() {
  local syy="" ak_kayttaja arc=0 r a=0 v=0 o=0 n=0
  if ! grep -q '^def agentit_aliprosessina' "$KOODI/aivo/koekirjaus.py" 2>/dev/null; then
    syy="aivo.koekirjaus ilman agentit_aliprosessina, PR #505"
  elif [ "$(yksikko_tila LoadState "$AGENTIT")" != loaded ]; then syy="$AGENTIT ei ole asennettu"
  else
    ak_kayttaja=$(yksikko_tila User "$AGENTIT")
    if [ -z "$ak_kayttaja" ]; then syy="$AGENTIT: User= puuttuu, ei ajeta rootina"
    elif [ "$ak_kayttaja" = root ]; then syy="$AGENTIT ajetaan rootina, ei ajeta rootina"
    elif [ "$ak_kayttaja" = "$KAYTTAJA" ]; then syy="sama kayttaja kuin $CHAT, sisaltyy koekirjaukseen"
    elif ! getent passwd "$ak_kayttaja" >/dev/null 2>&1; then syy="kayttajaa $ak_kayttaja ei ole"
    fi
  fi
  if [ -n "$syy" ]; then
    info "koekirjaus (agenttiosa) ohitettu: $syy"
    AGENTTI_TULOS="ohitettu ($syy)"; return
  fi
  info "koekirjaus (agenttiosa): runuser -u $ak_kayttaja -- timeout ${AGENTTI_AIKARAJA}s $PYTHON -I -B -c '<koekirjaus.agentit_aliprosessina()>' $KOODI"
  kayttajana_u "$ak_kayttaja" timeout -k 5 "$AGENTTI_AIKARAJA" "$PYTHON" -I -B -c "$AGENTTI_KOODI" "$KOODI" \
    > "$T/agentit.txt" 2>/dev/null </dev/null || arc=$?
  # Vain tunnistetut rivit (tila ja puhdistettu nimi, enintaan 20); muu tuloste ei paady minnekaan.
  while IFS= read -r r || [ -n "$r" ]; do
    n=$((n + 1)); [ "$n" -le 20 ] || { v=$((v + 1)); info "VIKA agentit: liikaa riveja"; break; }
    if [[ "$r" =~ ^(OK|VIKA|OHITETTU)\ +agentit(:\ [A-Za-z0-9\ _./-]{0,80})?$ ]]; then
      case "${BASH_REMATCH[1]}" in OK) a=$((a + 1)) ;; VIKA) v=$((v + 1)) ;; *) o=$((o + 1)) ;; esac
      info "$r"
    else
      v=$((v + 1)); info "VIKA     agentit: tulkitsematon rivi"
    fi
  done < "$T/agentit.txt"
  [ "$arc" = 0 ] || [ "$v" -gt 0 ] || v=1
  [ "$n" -gt 0 ] || { v=$((v > 0 ? v : 1)); info "VIKA     agentit: ei tulostetta"; }
  info "koekirjaus (agenttiosa) paluu=$arc, agentit: OK $a, VIKA $v, OHITETTU $o"
  AGENTTI_TULOS="paluu=$arc (agentit: OK $a, VIKA $v, OHITETTU $o)"
}

keskeytys() {
  info "keskeytys vastaanotettu"
  [ "$PALUU_KAYNNISSA" = 1 ] && { info "paluu on kesken: jatketaan paluuta"; return; }
  if [ "$MUUTOS_ALKANUT" = 1 ]; then paluu "keskeytetty"
  elif [ "$MUUTOS_TEHTY" = 1 ]; then lopeta 0 "$(lyhyt "$VANHA") -> $(lyhyt "$UUSI"), tarkistus paluu=$TARKISTUS_RC, koekirjaus keskeytetty"
  else lopeta 2 "keskeytetty ennen muutosta, mitaan ei muutettu"; fi
}

paa() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --aja) AJA=1 ;;
      --snapshot-otettu) shift; case "${1:-}" in ""|-*) echo "$EPA: --snapshot-otettu vaatii nimen; mitaan ei muutettu"; exit 2 ;; esac; SNAPSHOT=$1 ;;
      --tarkistus-arg) shift; [ -n "${1:-}" ] || { echo "$EPA: --tarkistus-arg vaatii arvon; mitaan ei muutettu"; exit 2; }; TARKISTUS_ARGS+=("$1") ;;
      -h|--help) sed -n '2,28p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
      *) echo "$EPA: tuntematon valinta: $1; mitaan ei muutettu"; exit 2 ;;
    esac; shift
  done
  if [ "$AJA" = 1 ]; then
    [ -n "$SNAPSHOT" ] || { echo "$EPA: --aja vaatii valitsimen --snapshot-otettu NIMI (ota snapshot isannalla: pct snapshot $KONTTI ennen-<UUSI7>); mitaan ei muutettu"; exit 2; }
    [[ "$SNAPSHOT" =~ ^[A-Za-z][A-Za-z0-9_-]{0,39}$ ]] || { echo "$EPA: snapshotin nimi ei kelpaa (kirjaimia, numeroita, - ja _); mitaan ei muutettu"; exit 2; }
  fi
  mkdir -p "$(dirname "$LUKKO")" 2>/dev/null
  exec 9>"$LUKKO" || { echo "$EPA: lukkotiedostoa ei voi avata; mitaan ei muutettu"; exit 2; }
  flock -n 9 || { echo "$EPA: toinen paivitys on kesken (lukko); mitaan ei muutettu"; exit 2; }
  T=$(mktemp -d) || { echo "$EPA: valiaikaiskansio; mitaan ei muutettu"; exit 2; }
  trap 'keskeytys' INT TERM HUP
  info "paivita-aivo alkaa ($( [ "$AJA" = 1 ] && echo aja || echo kuivaharjoitus ))"
  esitarkistus
  hae
  tarkistus_ennen
  [ "$AJA" = 1 ] || kuivaharjoitus_loppu
  paivita
}
paa "$@"
