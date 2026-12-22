#!/bin/bash
# toistotesti.sh: toistaa 12.12.2026 tilanteen (virheloki: paste-token kertakopiota vastaan hylattiin
# kontissa 126, koska "CLI and installed Gateway service use different config paths").
# Kaytto: bash toistotesti.sh --juuri /abs/hakemisto   (ymparisto rakennettu: rakenna.sh)
# Valetunnus: sk-ant-oat01- + VALEKOE126-tayte, 74 merkkia kuten 12.12. Ei oikeita tunnuksia.
#
# Vaiheet (G = Gateway):
#  V0  G pysaytetty, kertakopio. systemd-tausta: hylkays "installed Gateway service" (12.12 tilanne).
#      jono-tausta: vain varoitus "could not be verified" -> 12-06 kokeen sokea piste.
#  V1  G kaynnissa, kertakopio -> hylkays "live Gateway use different config paths".
#  V2  G kaynnissa, samat polut -> ei polkuhylkaysta; OpenClaw vaatii pysaytetyn G:n (offline-only).
#  V3  G pysaytetty, samat polut -> esto lapaistaan, valetunnus hylataan lyhyena (12.12 kolmas yritys).
#  V4  asennetun palvelun vertailu OpenClaw'n omalla funktiolla unitin ymparistosta:
#      kertakopio -> refuse "installed Gateway service ... different config paths", samat polut -> allow.
#      HUOM: V4 todistaa vain OpenClaw'n vertailufunktion. Palvelun ympariston luku systemd-vaylalta
#      on korvattu koe126_ymparisto.py:lla; sen todentaa vain systemd-tausta (V0).
#  V5  tavallisella ei ole Anthropic-profiilia (models auth list), kertakopio on poistettu.
#  V6  G pysaytetty, samat polut, 84 merkin valetunnus, etc/openclaw vain luku (kuten openclaw-kayttajalle
#      kontissa, root:openclaw 0640/0750): komento kaatuu asetuksen kirjoitukseen, mutta profiili jaa
#      tallennetuksi (osittainen tila). Ajetaan viimeisena, koska se jattaa valeprofiilin.
# Viimeinen rivi: "TOISTOTESTI: OK" (systemd-tausta), "TOISTOTESTI: OSITTAINEN" (jono-tausta, paluuarvo 3:
# asennetun palvelun hylkays ei toistu CLI:ssa ilman systemd:ta) tai "TOISTOTESTI: KAATUI <n>".
[ -n "${BASH_VERSION:-}" ] || { echo "Aja bashilla"; exit 2; }
set -uo pipefail
TAMA=$(cd "$(dirname "$0")" && pwd)
APU="$TAMA/../koe126_ymparisto.py"
R=""
[ "${1:-}" = --juuri ] && R=${2:-}
[ -n "$R" ] && [ -f "$R/koe126.tila" ] || { echo "kaytto: bash toistotesti.sh --juuri DIR (rakenna.sh ensin)"; exit 2; }
R=${R%/}
TAUSTA=$(sed -n 's/^TAUSTA=//p' "$R/koe126.tila")
XDG=$(sed -n 's/^XDG_RUNTIME_DIR=//p' "$R/koe126.tila")
OC_JS="$R/opt/openclaw/lib/node_modules/openclaw"
UNIT="$R/etc/systemd/user/openclaw-gateway.service"
KERTA="$R/home/openclaw/kertakopio.json"
VIRHEITA=0
TULOS=""

ok() { echo "OK   $*"; }
ei() { echo "VIRHE $*"; VIRHEITA=$((VIRHEITA + 1)); }
sisaltaa() { case "$TULOS" in *"$1"*) return 0 ;; *) return 1 ;; esac; }

VALE="sk-ant-oat01-VALEKOE126"
while [ ${#VALE} -lt 74 ]; do VALE="${VALE}VALEKOE126"; done
VALE=${VALE:0:74}

# aja_samat: kuten ockerta mutta asetuspolku = Gatewayn oma (vain luku -lippu poistettu kuten 12.12).
aja_samat() {
  ( cd "$R/home/openclaw" && timeout 180 env -i HOME="$R/home/openclaw" USER="$(id -un)" LANG=C.UTF-8 PATH="$R/opt/node/bin:/usr/bin:/bin" \
    XDG_RUNTIME_DIR="$XDG" bash -c 'set -a; . "$1/etc/openclaw/ymparisto.env"; . "$1/etc/openclaw/openclaw.env"; set +a
      unset OPENCLAW_CONFIG_READONLY; shift; exec "$@"' sh "$R" "$R/opt/node/bin/node" "$OC_JS/openclaw.mjs" "$@" )
}
liita() { # liita kerta|samat [tunnus]: paste-token valetunnuksella stdinista, tulos muuttujaan TULOS
  local VALE=${2:-$VALE}
  if [ "$1" = kerta ]; then
    TULOS=$(printf '%s\n' "$VALE" | timeout 180 "$R/bin/ockerta" models auth paste-token --provider anthropic --agent tavallinen 2>&1)
  else
    TULOS=$(printf '%s\n' "$VALE" | aja_samat models auth paste-token --provider anthropic --agent tavallinen 2>&1)
  fi
  echo "     rc=$? | $(printf '%s' "$TULOS" | grep -v '^\s*$' | tail -n 2 | tr '\n' ' ' | cut -c1-400)"
}
# CLI:n polkuymparisto samoilla tiedostoilla kuin ockerta/aja_samat (vain polkumuuttujat, ei avaimia)
cli_polut() { # cli_polut kerta|samat
  env -i HOME="$R/home/openclaw" PATH=/usr/bin:/bin bash -c 'set -a; . "$1/etc/openclaw/ymparisto.env"; set +a
    unset OPENCLAW_CONFIG_READONLY; [ "$2" = kerta ] && export OPENCLAW_CONFIG_PATH="$1/home/openclaw/kertakopio.json"
    python3 -c "import json,os; print(json.dumps({k: os.environ[k] for k in (\"OPENCLAW_STATE_DIR\",\"OPENCLAW_CONFIG_PATH\",\"OPENCLAW_HOME\",\"OPENCLAW_PROFILE\",\"HOME\") if k in os.environ}))"' sh "$R" "$1"
}

palauta() { chmod 0750 "$R/etc/openclaw"; chmod 0640 "$R/etc/openclaw/openclaw.json"; }
trap 'palauta; "$R/bin/gw" pysayta >/dev/null 2>&1' EXIT
echo "== koe126 toistotesti: tausta $TAUSTA, OpenClaw $(sed -n 's/^OC_VERSIO=//p' "$R/koe126.tila"), valetunnus ${#VALE} merkkia"
"$R/bin/gw" pysayta >/dev/null

echo "-- V0 Gateway pysaytetty, kertakopio (12.12 vaihe A4)"
liita kerta
if [ "$TAUSTA" = systemd ]; then
  if sisaltaa "installed Gateway service use different config paths" && sisaltaa "No credentials or configuration were written"; then
    ok "V0 hylkays toistui kuten kontissa 126"
  else ei "V0 odotettiin hylkaysta 'installed Gateway service use different config paths'"; fi
else
  if sisaltaa "could not be verified" && ! sisaltaa "different config paths"; then
    ok "V0 ilman systemd-palvelua OpenClaw vain varoittaa (12-06 kokeen sokea piste nakyy)"
  else ei "V0 odotettiin varoitusta 'could not be verified' ilman hylkaysta"; fi
fi

echo "-- V1 Gateway kaynnissa, kertakopio"
"$R/bin/gw" kaynnista || ei "V1 Gateway ei kaynnistynyt"
liita kerta
if sisaltaa "live Gateway use different config paths" && sisaltaa "No credentials or configuration were written"; then
  ok "V1 hylkays 'different config paths' (live Gateway)"
else ei "V1 odotettiin hylkaysta 'live Gateway use different config paths'"; fi

echo "-- V2 Gateway kaynnissa, samat polut kuin Gatewaylla"
liita samat
if ! sisaltaa "different config paths" && sisaltaa "offline-only"; then
  ok "V2 polkuesto lapaistaan; tilaa muuttava komento vaatii pysaytetyn Gatewayn (offline-only)"
else ei "V2 odotettiin offline-only-hylkaysta ilman polkuhylkaysta"; fi
"$R/bin/gw" pysayta >/dev/null

echo "-- V3 Gateway pysaytetty, samat polut (12.12 kolmas yritys)"
liita samat
if ! sisaltaa "different config paths" && sisaltaa "Token looks too short"; then
  ok "V3 esto lapaistaan; 74 merkin valetunnus hylataan lyhyena (min 80) kuten 12.12"
else ei "V3 odotettiin 'Token looks too short' ilman polkuhylkaysta"; fi

echo "-- V4 asennetun palvelun vertailu (OpenClaw'n compareCliGatewayStateDirs, unitin ymparisto)"
for tapa in kerta samat; do
  # HOME poistetaan: kontin unitissa sita ei ole (koeymparisto lisaa sen vain tyotilapolkuja varten).
  TULOS=$(python3 "$APU" polut "$UNIT" | python3 -c 'import json,sys; d=json.load(sys.stdin); d.pop("HOME",None); print(json.dumps(d))' | "$R/opt/node/bin/node" "$TAMA/vertaa_asennettu.mjs" "$OC_JS" "$(cli_polut "$tapa")" 2>&1)
  echo "     $tapa: $(printf '%s' "$TULOS" | tr '\n' ' ' | cut -c1-300)"
  if [ "$tapa" = kerta ]; then
    if sisaltaa "kind=refuse" && sisaltaa "installed Gateway service use different config paths"; then
      ok "V4 kertakopio: hylkays kuten kontissa 126"
    else ei "V4 kertakopio: odotettiin refuse"; fi
  else
    if sisaltaa "kind=allow"; then ok "V4 samat polut: sallitaan"; else ei "V4 samat polut: odotettiin allow"; fi
  fi
done

echo "-- V5 jaljet"
PROFIILIT=$(timeout 120 "$R/bin/oc" models auth list --agent tavallinen 2>&1)
if printf '%s' "$PROFIILIT" | grep -q "Profiles:" && ! printf '%s' "$PROFIILIT" | grep -q "anthropic:"; then
  ok "V5 tavallisella ei Anthropic-profiilia"
else ei "V5 Anthropic-profiili loytyi tai listaus epaonnistui"; fi
if grep -rlqs -- "VALEKOE126" "$R/home" "$R/etc" "$R/loki"; then ei "V5 valetunnus loytyi selvakielisena"; else ok "V5 valetunnus ei selvakielisena tiedostoissa"; fi
if [ -e "$KERTA" ]; then ei "V5 kertakopio jai"; else ok "V5 kertakopio poistettu"; fi

echo "-- V6 samat polut, 84 merkin valetunnus, asetus vain luku (kontin root:openclaw)"
PITKA="sk-ant-oat01-VALEKOE126"
while [ ${#PITKA} -lt 84 ]; do PITKA="${PITKA}VALEKOE126"; done
chmod 0440 "$R/etc/openclaw/openclaw.json"; chmod 0550 "$R/etc/openclaw"
liita samat "${PITKA:0:84}"
palauta
PROFIILIT=$(timeout 120 "$R/bin/oc" models auth list --agent tavallinen 2>&1)
if sisaltaa "Permission denied" && printf '%s' "$PROFIILIT" | grep -q "anthropic:manual"; then
  ok "V6 osittainen tila toistui: asetuksen kirjoitus kaatui, profiili anthropic:manual jai tallennetuksi"
else ei "V6 odotettiin Permission denied + tallentunut profiili"; fi

if [ "$VIRHEITA" != 0 ]; then echo "TOISTOTESTI: KAATUI $VIRHEITA"; exit 1; fi
if [ "$TAUSTA" = jono ]; then
  echo "TOISTOTESTI: OSITTAINEN (asennetun palvelun hylkays CLI:ssa vaatii systemd-taustan, ks. README)"; exit 3
fi
echo "TOISTOTESTI: OK"; exit 0
