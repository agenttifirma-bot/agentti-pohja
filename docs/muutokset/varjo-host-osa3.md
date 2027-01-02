### Lisatty
- `isanta/asenna-varjo-host.sh`: asentaa Varjon host-dispatcherin isannalle (Vaihe A osa 3, A1457/A1458). Vie varjo_host.py:n CT115:n kloonista root:root 0700 (py_compile-tarkistus); ESTOTESTI (sivuvaikutukseton) ajetaan ENNEN avaimen kytkentaa; avainpari luodaan ISANNALLA ja yksityisavain tyonnetaan CT126:een (Varjo ei syota avainmateriaalia -> ei avaininjektiota); authorized_keys-rivi from=CT126-IP (validoitu),restrict,command= vasta lopuksi.
### Muutettu
- `isanta/varjo_host.py`: SALLITUT_SILLAT kavennettu {vmbr1,vmbr8}:aan (vain dokumentoidusti eristetyt, C-loydos); vmbr5/6/7 lisataan vasta uplink-vapauden vahvistuksen jalkeen.
