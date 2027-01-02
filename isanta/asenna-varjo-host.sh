#!/bin/bash
# Ajetaan Proxmox-isannalla (root). Idempotentti. Asentaa Varjon (CT126) rajatun host-dispatcherin
# (isanta/varjo_host.py, Vaihe A osat 1-2, A1457/A1458). Varjo saa SSH:lla isannalle forced-commandin,
# joka sallii vain dispatcherin verbit ja vain Varjon pinon CTID:t (123/126/128/129/211 + 230-249).
#
# Malli: isanta/asenna.sh (CT115 snapshot). Lahde (varjo_host.py) pull:ataan CT115:n kloonista;
# avain ja from= ovat CT126:n (Varjon gateway). Kaikki host-tiedostot root:root.
#
# EI tee: kohteen ottavia exec-komentoja (vain kiinteat diagnostiikkakomennot), ei CT123/CT211 exec (D),
# ei siltojen/proxyn muutoksia. C-loydos (siltojen uplink-vapaus) todennetaan ERIKSEEN ennen kayttoa
# (ks. docs suunnitelmat/vaihe-a-osa3-asennus-aloitus.md kohta 1) -- tama skripti ei sita tee.
set -euo pipefail

LAHDE_CT=115                                   # CT115:n klooni pitaa varjo_host.py:n (git pull mainista)
SRC=/opt/yojono-ajuri/isanta/varjo_host.py     # polku CT115:n sisalla (sama konventio kuin asenna.sh)
VARJO_CT=126                                    # Varjon gateway: talle annetaan host-SSH forced-command
DEST=/root/varjo-host.py

# 1) Tarkista, etta lahde on CT115:ssa (failaa siististi jos klooni­polku on eri kuin oletus).
if ! pct exec "$LAHDE_CT" -- test -f "$SRC"; then
  echo "VIRHE: $SRC ei ole CT$LAHDE_CT:ssa. Varmista CT$LAHDE_CT:n agentti-pohja-kloonin polku ja etta se on"
  echo "       pullannut mainin (jossa isanta/varjo_host.py on, PR #672). Korjaa SRC ja aja uudelleen."
  exit 1
fi

# 2) Vie dispatcher isannalle, root:root, vain root ajaa.
pct pull "$LAHDE_CT" "$SRC" "$DEST"
chown root:root "$DEST"
chmod 700 "$DEST"
python3 -c "import py_compile,sys; py_compile.compile('$DEST', doraise=True)" || { echo "VIRHE: $DEST ei kaanny"; exit 1; }

# 3) Varjon (CT126) SSH-avain, jos puuttuu.
pct exec "$VARJO_CT" -- bash -c '[ -f /root/.ssh/varjo_host_key ] || ssh-keygen -q -t ed25519 -N "" -C varjo-host -f /root/.ssh/varjo_host_key'
AVAIN=$(pct exec "$VARJO_CT" -- cat /root/.ssh/varjo_host_key.pub | awk '{print $1" "$2}')
IP=$(pct exec "$VARJO_CT" -- hostname -I | awk '{print $1}')

# 4) authorized_keys-rivi isannalle: from=CT126-IP, restrict, forced-command = dispatcher.
mkdir -p /root/.ssh && touch /root/.ssh/authorized_keys && chmod 600 /root/.ssh/authorized_keys
if grep -qF "$AVAIN" /root/.ssh/authorized_keys; then
  echo "authorized_keys: rivi on jo olemassa"
else
  echo "from=\"$IP\",restrict,command=\"$DEST\" $AVAIN varjo-host" >> /root/.ssh/authorized_keys
  echo "authorized_keys: rivi lisatty (from=$IP)"
fi

# 5) Sisaanrakennettu estotesti (sivuvaikutukseton): kielletyt komennot hylataan ENNEN yhtaan pct-kutsua.
#    (validoi_ctid / jasenna / EXEC_ESTO torjuvat nama, joten mitaan konttia ei kosketa.)
echo "== estotesti (validointikerros) =="
ESTO=("status 119" "exec 211 failed" "exec 123 failed" "set 126 onboot 1" "clone 126 129" "rollback 300 ennen-x" "destroy 126")
for cmd in "${ESTO[@]}"; do
  OUT=$(SSH_ORIGINAL_COMMAND="$cmd" "$DEST" 2>&1 || true)
  if echo "$OUT" | grep -q '"ok": false'; then
    echo "  OK hylatty: $cmd"
  else
    echo "  ESTOTESTI EPAONNISTUI: '$cmd' ei hylatty -> $OUT"
    exit 1
  fi
done

echo "Valmis. Dispatcher $DEST asennettu, CT$VARJO_CT:n avain kytketty forced-commandiin."
echo "Testi CT$VARJO_CT:sta (vain luku): ssh root@<isanta-tailscale-ip> status 126"
echo "MUISTA ENNEN KAYTTOA: vahvista Varjon sallittujen siltojen uplink-vapaus (ip -d link show) ja"
echo "kavenna varjo_host.py:n SALLITUT_SILLAT vain todennettuihin (C-loydos)."
