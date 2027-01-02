### Lisatty
- `isanta/asenna-varjo-host.sh`: asentaa Varjon host-dispatcherin isannalle (Vaihe A osa 3, A1457/A1458). Vie varjo_host.py:n CT115:n kloonista root:root 0700 (py_compile-tarkistus); ESTOTESTI (sivuvaikutukseton) ajetaan ENNEN avaimen kytkentaa; avainpari luodaan ISANNALLA ja yksityisavain tyonnetaan CT126:een (Varjo ei syota avainmateriaalia -> ei avaininjektiota); authorized_keys-rivi from=CT126-IP (validoitu),restrict,command= vasta lopuksi.
### Muutettu
- `isanta/varjo_host.py`: SALLITUT_SILLAT kavennettu {vmbr1,vmbr8}:aan (vain dokumentoidusti eristetyt, C-loydos); vmbr5/6/7 lisataan vasta uplink-vapauden vahvistuksen jalkeen.
### Muutettu (2)
- `isanta/varjo_host.py`: SALLITUT_SILLAT laajennettu {vmbr1,vmbr5,vmbr6,vmbr7,vmbr8}:aan kun vmbr5/6/7:n uplink-vapaus todennettiin isannalta (brif vain veth-jasenet: vmbr5=veth126i1, vmbr6=veth128i0, vmbr7=veth129i0). C-loydos ratkennut.
