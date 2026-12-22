#!/bin/bash
# rakenna.sh: kontin 126 OpenClaw-koeymparisto tyohakemistoon (OpenClaw 2026.12.5, Node 24.23.0).
# Syy: virheloki 12.12.2026 (paste-token hylattiin kontissa, koska paikallisesta kokeesta puuttui
# asennettu Gateway-palvelu). Kontin 126 tilaa muuttavat komennot kokeillaan tassa ennen Tonya.
#
# Kaytto (EI rootina):
#   bash rakenna.sh --juuri /abs/hakemisto [--node NODE_HAK] [--openclaw PAKETTI_HAK] [--systemd]
#   bash rakenna.sh --pura --juuri /abs/hakemisto
#   --node      valmis node-v24.23.0-linux-x64 -hakemisto (muuten ladataan ja tarkistetaan SHA256)
#   --openclaw  valmis openclaw@2026.12.5 -paketti (muuten npm install, tiiviste tarkistetaan ensin)
#   --systemd   asenna unit oikeaan systemd --user -manageriin (systemctl --user link, ei kaynnistysta).
#               Vaatii toimivan kayttajan systemd-managerin. Ilman sita (esim. CT115:n jonokayttaja,
#               cgroupia ei delegoitu) Gateway ajetaan samasta unit-tiedostosta koe126_ymparisto.py:lla.
#
# Rakenne juuren alla (kontin 126 polut etuliitteella): etc/openclaw/{openclaw.json 0640,
# ymparisto.env, openclaw.env 0640 valeavaimin}, etc/systemd/user/openclaw-gateway.service,
# home/openclaw/.openclaw (tila), opt/node, opt/openclaw, bin/{oc,ockerta,gw}.
# Ero konttiin: yksi kayttaja (ei root:openclaw-jakoa), polut etuliitteella, gateway.bind=loopback.
# Skripti ei tulosta avaimia; kaikki tunnukset ovat valetunnuksia.
[ -n "${BASH_VERSION:-}" ] || { echo "Aja bashilla"; exit 2; }
set -euo pipefail

OC_VERSIO=2026.12.5
OC_TIIVISTE="sha512-r6rvwp671JYaM61j1x00OnFmsrEVTCJHnMKD73QP6ysyTKAQ/o5wpY3gqyqlUxtgYtv0pbbTE7CwIwjzTQGZXw=="
NODE=node-v24.23.0-linux-x64
NODE_SHA256=87245483164e626bcc267117435d5642609c53df37a26cc51d9545cc9956b49a
TAMA=$(cd "$(dirname "$0")" && pwd)
APU="$TAMA/../koe126_ymparisto.py"
MERKKI=koe126.tila

virhe() { echo "VIRHE: $*" >&2; exit 1; }

R="" NODE_HAK="" OC_HAK="" SYSTEMD=0 PURA=0
while [ $# -gt 0 ]; do
  case "$1" in
    --juuri) R=${2:-}; shift 2 ;;
    --node) NODE_HAK=${2:-}; shift 2 ;;
    --openclaw) OC_HAK=${2:-}; shift 2 ;;
    --systemd) SYSTEMD=1; shift ;;
    --pura) PURA=1; shift ;;
    *) echo "tuntematon argumentti: $1" >&2; exit 2 ;;
  esac
done
[ -n "$R" ] || { sed -n '6,14p' "$0"; exit 2; }
[ "$(id -u)" != 0 ] || virhe "ala aja rootina: koeymparisto on tavallisen kayttajan tyohakemistossa"
case "$R" in /*) ;; *) virhe "--juuri pitaa olla absoluuttinen polku" ;; esac
[[ "$R" =~ ^[A-Za-z0-9/._-]+$ ]] || virhe "--juuri: vain merkit A-Z a-z 0-9 / . _ - (unit-tiedoston polut)"
while [ "${R%/}" != "$R" ]; do R=${R%/}; done
case "/$R/" in */../*|*/./*) virhe "--juuri: ei . tai .. -osia" ;; esac
case "$R" in ""|/|/etc*|/home|/home/*/.*|/opt|/usr*|/var|/root*) virhe "--juuri $R ei kelpaa: kayta tyohakemiston alihakemistoa" ;; esac

if [ "$PURA" = 1 ]; then
  [ -f "$R/$MERKKI" ] || virhe "$R/$MERKKI puuttuu: ei koe126-ymparisto, ei poisteta"
  if [ -x "$R/bin/gw" ]; then "$R/bin/gw" pysayta || true; fi
  if grep -q '^TAUSTA=systemd$' "$R/$MERKKI"; then
    LINKKI="$HOME/.config/systemd/user/openclaw-gateway.service"
    if [ "$(readlink "$LINKKI" 2>/dev/null)" = "$R/etc/systemd/user/openclaw-gateway.service" ]; then
      rm -f "$LINKKI"
      systemctl --user daemon-reload || true
    else
      echo "HUOM: $LINKKI ei osoita tahan ymparistoon, ei poisteta"
    fi
  fi
  rm -rf -- "$R"
  echo "OK purettu: $R"
  exit 0
fi

if [ -e "$R" ] && [ -n "$(ls -A "$R")" ]; then virhe "$R on olemassa eika tyhja"; fi
TAUSTA=jono
XDG="$R/run/user"
if [ "$SYSTEMD" = 1 ]; then
  systemctl --user show-environment >/dev/null 2>&1 || virhe "--systemd: kayttajan systemd-manageri ei vastaa (systemctl --user)"
  [ -z "$(systemctl --user list-unit-files openclaw-gateway.service --no-legend 2>/dev/null)" ] \
    || virhe "--systemd: kayttajalla on jo openclaw-gateway.service, ei korvata"
  TAUSTA=systemd
  XDG=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
fi
command -v python3 >/dev/null || virhe "python3 puuttuu"
[ -f "$APU" ] || virhe "apuohjelma puuttuu: $APU"

umask 022
install -d -m 0755 "$R" "$R/opt" "$R/bin" "$R/etc" "$R/etc/systemd/user" "$R/lataus" "$R/loki" "$R/run"
install -d -m 0700 "$R/run/user" "$R/home/openclaw" "$R/home/openclaw/.openclaw"
install -d -m 0750 "$R/etc/openclaw"
# Merkkitiedosto heti, jotta --pura toimii myos kesken kaatuneelle rakennukselle.
{ echo "TAUSTA=$TAUSTA"; echo "KESKEN=1"; } >"$R/$MERKKI"

echo "== 1 Node.js 24.23.0"
if [ -n "$NODE_HAK" ]; then
  [ -x "$NODE_HAK/bin/node" ] || virhe "--node: $NODE_HAK/bin/node puuttuu"
  ln -sfn "$(cd "$NODE_HAK" && pwd)" "$R/opt/node"
else
  curl -fsSL -o "$R/lataus/$NODE.tar.gz" "https://nodejs.org/dist/v24.23.0/$NODE.tar.gz"
  echo "$NODE_SHA256  $R/lataus/$NODE.tar.gz" | sha256sum -c - || virhe "Node.js-paketin tiiviste ei tasmaa"
  tar -xzf "$R/lataus/$NODE.tar.gz" -C "$R/opt" --no-same-owner
  ln -sfn "$R/opt/$NODE" "$R/opt/node"
fi
[ "$("$R/opt/node/bin/node" --version)" = v24.23.0 ] || virhe "Node ei ole v24.23.0"
echo "OK node $("$R/opt/node/bin/node" --version)"

echo "== 2 OpenClaw $OC_VERSIO"
OC_JS="$R/opt/openclaw/lib/node_modules/openclaw"
if [ -n "$OC_HAK" ]; then
  [ -f "$OC_HAK/openclaw.mjs" ] || virhe "--openclaw: $OC_HAK/openclaw.mjs puuttuu"
  install -d -m 0755 "$R/opt/openclaw/lib/node_modules"
  ln -sfn "$(cd "$OC_HAK" && pwd)" "$OC_JS"
else
  [ "$(PATH="$R/opt/node/bin:$PATH" npm view "openclaw@$OC_VERSIO" dist.integrity)" = "$OC_TIIVISTE" ] \
    || virhe "openclaw@$OC_VERSIO: npm-tiiviste ei tasmaa - ei asenneta"
  PATH="$R/opt/node/bin:$PATH" npm install -g --prefix "$R/opt/openclaw" --no-fund --no-audit "openclaw@$OC_VERSIO" >"$R/loki/npm.log" 2>&1 \
    || virhe "npm install epaonnistui (loki $R/loki/npm.log)"
fi
V=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$OC_JS/package.json")
[ "$V" = "$OC_VERSIO" ] || virhe "OpenClaw-versio $V, odotettiin $OC_VERSIO"
echo "OK openclaw $V"

echo "== 3 asetukset (kontin 126 rakenne, valeavaimet)"
PORTTI=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
cat >"$R/etc/openclaw/openclaw.json" <<JSON
{
  "gateway": {
    "mode": "local",
    "port": $PORTTI,
    "bind": "loopback",
    "auth": { "mode": "token", "token": "\${OPENCLAW_GATEWAY_TOKEN}" },
    "tailscale": { "mode": "off" },
    "controlUi": { "enabled": false }
  },
  "update": { "checkOnStart": false },
  "discovery": { "mdns": { "mode": "off" } },
  "cron": { "enabled": false },
  "agents": {
    "ownership": "explicit",
    "defaults": { "systemAgent": { "agentId": "tavallinen" } },
    "entries": {
      "tavallinen": {
        "name": "Tavallinen",
        "workspace": "~/.openclaw/workspace-tavallinen",
        "agentDir": "~/.openclaw/agents/tavallinen/agent"
      },
      "yksityinen": {
        "name": "Yksityinen",
        "workspace": "~/.openclaw/workspace-yksityinen",
        "agentDir": "~/.openclaw/agents/yksityinen/agent"
      }
    }
  }
}
JSON
chmod 0640 "$R/etc/openclaw/openclaw.json"
cat >"$R/etc/openclaw/ymparisto.env" <<YMP
OPENCLAW_CONFIG_PATH=$R/etc/openclaw/openclaw.json
OPENCLAW_STATE_DIR=$R/home/openclaw/.openclaw
OPENCLAW_CONFIG_READONLY=1
OPENCLAW_NO_AUTO_UPDATE=1
OPENCLAW_DISABLE_BONJOUR=1
DO_NOT_TRACK=1
CLAWHUB_DISABLE_TELEMETRY=1
YMP
( umask 077
  { echo "# koe126: valeavaimet, ei oikeita tunnuksia"
    echo "OPENROUTER_API_KEY=vale-openrouter-koe126"
    echo "OPENROUTER_ZDR_API_KEY=vale-zdr-koe126"
    echo "OPENCLAW_GATEWAY_TOKEN=$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
  } >"$R/etc/openclaw/openclaw.env" )
chmod 0640 "$R/etc/openclaw/openclaw.env"

# Sama unit kuin kontissa 126 (asenna-openclaw.sh), polut etuliitteella. HOME asetetaan, koska koe
# ei ole kayttajan oma koti (kontissa HOME=/home/openclaw tulee kayttajalta).
UNIT="$R/etc/systemd/user/openclaw-gateway.service"
cat >"$UNIT" <<YKSIKKO
[Unit]
Description=OpenClaw Gateway (koe126)
ConditionUser=$(id -un)
[Service]
EnvironmentFile=$R/etc/openclaw/ymparisto.env
EnvironmentFile=$R/etc/openclaw/openclaw.env
Environment=PATH=$R/opt/node/bin:/usr/bin:/bin
Environment=NODE_OPTIONS=--max-old-space-size=3072
Environment=HOME=$R/home/openclaw
WorkingDirectory=$R/home/openclaw
ExecStart=$R/opt/node/bin/node $OC_JS/openclaw.mjs gateway run
Restart=on-failure
RestartSec=10
RestartPreventExitStatus=78
KillMode=mixed
TimeoutStopSec=330
Delegate=yes
DelegateSubgroup=gateway
[Install]
WantedBy=default.target
YKSIKKO

echo "== 4 komennot bin/oc, bin/ockerta, bin/gw"
# oc = kontin /usr/local/bin/oc ilman runuseria
cat >"$R/bin/oc" <<OC
#!/bin/bash
set -euo pipefail
cd "$R/home/openclaw"
exec env -i HOME="$R/home/openclaw" USER="\$(id -un)" LANG=C.UTF-8 PATH="$R/opt/node/bin:/usr/bin:/bin" \\
  XDG_RUNTIME_DIR="$XDG" bash -c '
  set -a; . "$R/etc/openclaw/ymparisto.env"; . "$R/etc/openclaw/openclaw.env"; set +a
  exec "$R/opt/node/bin/node" "$OC_JS/openclaw.mjs" "\$@"' oc "\$@"
OC
# ockerta = suunnitelman openclaw-claude-ja-github.md vaihe A4 (kertakopio), polut etuliitteella
cat >"$R/bin/ockerta" <<OCK
#!/bin/bash
set -uo pipefail
install -m 0600 "$R/etc/openclaw/openclaw.json" "$R/home/openclaw/kertakopio.json"
( cd "$R/home/openclaw" && env -i HOME="$R/home/openclaw" USER="\$(id -un)" LANG=C.UTF-8 PATH="$R/opt/node/bin:/usr/bin:/bin" \\
  XDG_RUNTIME_DIR="$XDG" bash -c 'set -a; . "$R/etc/openclaw/ymparisto.env"; . "$R/etc/openclaw/openclaw.env"; set +a
    unset OPENCLAW_CONFIG_READONLY; export OPENCLAW_CONFIG_PATH="$R/home/openclaw/kertakopio.json"
    exec "$R/opt/node/bin/node" "$OC_JS/openclaw.mjs" "\$@"' oc "\$@" )
rc=\$?
rm -f "$R/home/openclaw/kertakopio.json" "$R/home/openclaw/kertakopio.json.bak"*
exit \$rc
OCK
# gw = Gatewayn hallinta: systemd-taustalla systemctl --user, muuten unit ajetaan koe126_ymparisto.py:lla
cat >"$R/bin/gw" <<GW
#!/bin/bash
set -euo pipefail
R="$R"; TAUSTA="$TAUSTA"; PID="\$R/run/gateway.pid"
kuuntelee() { python3 -c 'import socket,sys; s=socket.socket(); s.settimeout(1); sys.exit(s.connect_ex(("127.0.0.1",$PORTTI)))'; }
case "\${1:-}" in
  kaynnista)
    if [ "\$TAUSTA" = systemd ]; then systemctl --user start openclaw-gateway.service
    else
      if [ -f "\$PID" ] && kill -0 "\$(cat "\$PID")" 2>/dev/null; then echo "gw: kaynnissa jo"; exit 0; fi
      setsid python3 "$APU" aja "\$R/etc/systemd/user/openclaw-gateway.service" \\
        --perus USER="\$(id -un)" --perus LOGNAME="\$(id -un)" --perus LANG=C.UTF-8 --perus XDG_RUNTIME_DIR="$XDG" \\
        >>"\$R/loki/gateway.log" 2>&1 </dev/null &
      echo \$! >"\$PID"
    fi
    for _ in \$(seq 1 120); do kuuntelee && { echo "gw: kuuntelee 127.0.0.1:$PORTTI"; exit 0; }; sleep 1; done
    echo "gw: ei kuuntele 120 s:ssa (loki \$R/loki/gateway.log)" >&2; exit 1 ;;
  pysayta)
    if [ "\$TAUSTA" = systemd ]; then systemctl --user stop openclaw-gateway.service; exit 0; fi
    [ -f "\$PID" ] || { echo "gw: ei kaynnissa"; exit 0; }
    p=\$(cat "\$PID")
    tr '\\0' ' ' <"/proc/\$p/cmdline" 2>/dev/null | grep -q "openclaw.mjs gateway run" || { echo "gw: PID \$p ei ole Gateway, ei tapeta"; rm -f "\$PID"; exit 0; }
    kill -TERM -- "-\$p" 2>/dev/null || kill -TERM "\$p" 2>/dev/null || true
    for _ in \$(seq 1 60); do kill -0 "\$p" 2>/dev/null || break; sleep 1; done
    kill -0 "\$p" 2>/dev/null && kill -KILL -- "-\$p" 2>/dev/null || true
    rm -f "\$PID"; echo "gw: pysaytetty" ;;
  tila) if kuuntelee; then echo kuuntelee; else echo "ei kuuntele"; fi ;;
  *) echo "kaytto: gw kaynnista|pysayta|tila" >&2; exit 2 ;;
esac
GW
chmod 0755 "$R/bin/oc" "$R/bin/ockerta" "$R/bin/gw"

if [ "$TAUSTA" = systemd ]; then
  echo "== 5 unit systemd --user -manageriin (ei kaynnistysta)"
  systemctl --user link "$UNIT"
  systemctl --user daemon-reload
  systemctl --user show openclaw-gateway.service -p LoadState -p FragmentPath
fi

{ echo "TAUSTA=$TAUSTA"; echo "PORTTI=$PORTTI"; echo "OC_VERSIO=$OC_VERSIO"; echo "XDG_RUNTIME_DIR=$XDG"; } >"$R/$MERKKI"

echo "== tarkistus: config validate"
"$R/bin/oc" config validate
echo "VALMIS: $R (tausta $TAUSTA, portti $PORTTI). Gateway: $R/bin/gw kaynnista|pysayta. Toistotesti: bash $TAMA/toistotesti.sh --juuri $R"
