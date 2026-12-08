"""Eristyskoe: ajetaan aivo-tyokalu-ajo-yksikon kopiossa (sama kayttaja ja samat rajat, vain ExecStart vaihdettu).
Tarkistaa kaytossa sen, minka yksikko lupaa (S1). systemd voi jattaa PrivateNetwork- tai mount-rajan pois pelkalla
varoituksella, jos kontti ei salli nimiavaruutta, joten yksikon teksti ei yksin todista mitaan.
Tulostaa vain koodin nimia. Paluuarvo: 0 = kaikki rajat voimassa, 1 = jokin raja vuotaa."""
import os
import socket
import sys

SALLITTU_VAR_LIB = {"aivo-tyokalukirjasto", "aivo-tyokaluajo"}
SALLITTU_OPT = {"agentti-pohja"}
VAIN_LUKU = ("/usr", "/etc", "/opt", "/var/lib")   # liitoksen ro-lippu: tiedosto-oikeudet yksin eivat riita (ProtectSystem)
EI_LUETTAVISSA = ("/home", "/root", "/etc/aivo")
EI_KIRJOITUSTA = ("/var/lib", "/var/lib/aivo-tyokalukirjasto", "/opt/agentti-pohja", "/etc/aivo-tyokalu", "/etc")


def vuodot(juuri=""):
    ulos = []
    if os.geteuid() == 0:
        ulos.append("root")
    for nimi in ("AF_INET", "AF_INET6", "AF_UNIX"):
        try:
            socket.socket(getattr(socket, nimi), socket.SOCK_STREAM).close()
            ulos.append("socket-" + nimi)
        except OSError:
            pass
    try:
        with open(juuri + "/proc/self/net/dev", encoding="ascii") as f:
            liitannat = {r.split(":")[0].strip() for r in f if ":" in r}
        if liitannat - {"lo"}:
            ulos.append("verkkoliitanta")
    except OSError:
        ulos.append("verkkoliitantoja-ei-voi-lukea")
    for kansio, sallitut in (("/var/lib", SALLITTU_VAR_LIB), ("/opt", SALLITTU_OPT)):
        try:
            if set(os.listdir(juuri + kansio)) - sallitut:
                ulos.append("nakyy" + kansio.replace("/", "-"))
        except OSError:
            ulos.append("ei-voi-lukea" + kansio.replace("/", "-"))
    for kansio in VAIN_LUKU:
        if not os.statvfs(juuri + kansio).f_flag & os.ST_RDONLY:
            ulos.append("ei-vain-luku" + kansio.replace("/", "-"))
    for kansio in EI_LUETTAVISSA:
        if os.access(juuri + kansio, os.R_OK) and os.listdir(juuri + kansio):
            ulos.append("luettavissa" + kansio.replace("/", "-"))
    for kansio in EI_KIRJOITUSTA:
        if os.access(juuri + kansio, os.W_OK):
            ulos.append("kirjoitus" + kansio.replace("/", "-"))
    return ulos


if __name__ == "__main__":
    loydetyt = vuodot()
    print("ERISTYS: " + ("OK" if not loydetyt else "VUOTAA " + " ".join(loydetyt)))
    sys.exit(1 if loydetyt else 0)
