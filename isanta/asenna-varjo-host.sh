#!/bin/bash
# Ajetaan Proxmox-isannalla (root). Idempotentti. Asentaa Varjon (CT126) rajatun host-dispatcherin
# (isanta/varjo_host.py, Vaihe A, A1457/A1458). Varjo saa SSH:lla isannalle forced-commandin, joka sallii
# vain dispatcherin verbit ja vain Varjon pinon CTID:t.
#
# TURVA (A872-tarkastus 2.1.2027): avainpari luodaan ISANNALLA ja yksityisavain tyonnetaan CT126:een.
# Varjo EI syota avainmateriaalia -> ei monirivista avaininjektiota authorized_keysiin. Estotesti ajetaan
# ENNEN kuin avain kytketaan, jottei liian salliva dispatcher ehdi aseistua. Kaikki host-tiedostot root:root.
set -euo pipefail

LAHDE_CT=115                                   # CT115:n klooni pitaa varjo_host.py:n (git pull mainista)
SRC=/opt/yojono-ajuri/isanta/varjo_host.py     # polku CT115:n sisalla (sama konventio kuin asenna.sh; vahvista jos eri)
VARJO_CT=126                                   # Varjon gateway: talle annetaan host-SSH forced-command
DEST=/root/varjo-host.py
HOSTKEY=/root/varjo-host-key                    # avainpari luodaan isannalla tanne

# 1) Tarkista, etta lahde on CT115:ssa (failaa siististi jos klooni­polku on eri kuin oletus).
if ! pct exec "$LAHDE_CT" -- test -f "$SRC"; then
  echo "VIRHE: $SRC ei ole CT$LAHDE_CT:ssa. Varmista CT$LAHDE_CT:n agentti-pohja-kloonin polku ja etta se on"
  echo "       pullannut mainin (jossa isanta/varjo_host.py on). Korjaa SRC ja aja uudelleen."
  exit 1
fi

# 2) Vie dispatcher isannalle, root:root, vain root ajaa.
pct pull "$LAHDE_CT" "$SRC" "$DEST"
chown root:root "$DEST"
chmod 700 "$DEST"
python3 -c "import py_compile; py_compile.compile('$DEST', doraise=True)" || { echo "VIRHE: $DEST ei kaanny"; exit 1; }

# 3) ESTOTESTI ENNEN avaimen kytkentaa (sivuvaikutukseton: kielletyt hylataan ennen yhtaan pct-kutsua).
echo "== estotesti (validointikerros) =="
ESTO=("status 119" "exec 211 failed" "exec 123 failed" "set 126 onboot 1" "clone 126 129" "rollback 300 ennen-x" "destroy 126")
for cmd in "${ESTO[@]}"; do
  OUT=$(SSH_ORIGINAL_COMMAND="$cmd" "$DEST" 2>&1 || true)
  if echo "$OUT" | grep -q '"ok": false'; then
    echo "  OK hylatty: $cmd"
  else
    echo "  ESTOTESTI EPAONNISTUI: '$cmd' ei hylatty -> $OUT"
    echo "  KESKEYTETAAN: avainta EI kytketa, koska dispatcher on liian salliva."
    exit 1
  fi
done

# 4) Avainpari ISANNALLA (Varjo ei syota avainmateriaalia). Yksityisavain tyonnetaan CT126:een.
if [ ! -f "$HOSTKEY" ]; then
  ssh-keygen -q -t ed25519 -N "" -C varjo-host -f "$HOSTKEY"
fi
pct push "$VARJO_CT" "$HOSTKEY" /root/.ssh/varjo_host_key --perms 0600 --user root --group root
PUB=$(cat "$HOSTKEY.pub")                        # isannan luoma, yksirivinen, luotettava
# IP CT126:sta; validoi yksi IPv4-token (puolustus: ei valilyontia/rivinvaihtoa from=-kenttaan).
IP=$(pct exec "$VARJO_CT" -- hostname -I | awk '{print $1}')
if ! printf '%s' "$IP" | grep -qE '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$'; then
  echo "VIRHE: CT$VARJO_CT:n IP ei ole kelvollinen yksi IPv4 ($IP)"; exit 1
fi

# 5) authorized_keys-rivi VASTA nyt (estotesti lapi, avain isannan hallussa yksirivisena).
mkdir -p /root/.ssh && touch /root/.ssh/authorized_keys && chmod 600 /root/.ssh/authorized_keys
if grep -qF "$PUB" /root/.ssh/authorized_keys; then
  echo "authorized_keys: rivi on jo olemassa"
else
  printf 'from="%s",restrict,command="%s" %s\n' "$IP" "$DEST" "$PUB" >> /root/.ssh/authorized_keys
  echo "authorized_keys: rivi lisatty (from=$IP)"
fi

echo "Valmis. Dispatcher $DEST asennettu; CT$VARJO_CT:n (isannan luoma) avain kytketty forced-commandiin."
echo "Testi CT$VARJO_CT:sta (vain luku): ssh -i /root/.ssh/varjo_host_key root@<isanta-tailscale-ip> status 126"
echo "HUOM C: SALLITUT_SILLAT on nyt vain {vmbr1,vmbr8}. Lisaa vmbr5/6/7 vasta kun olet vahvistanut"
echo "niiden uplink-vapauden (ip -d link show <silta>: ei fyysista porttia/uplinkia)."
