"""Kontin 126 koeymparisto: lukee systemd-unitin [Service]-osion kuten systemd ja ajaa ExecStartin.

Kaytetaan, kun koneella ei ole kaytettavaa systemd --user -manageria (esim. CT115:n jonokayttaja,
jonka cgroupia ei ole delegoitu). Gateway kaynnistetaan silloin samasta unit-tiedostosta samoilla
ymparistomuuttujilla, joten koe ei voi ajautua eri asetuksiin kuin unit.

systemd-saannot, jotka toteutetaan (man systemd.exec):
- Environment= ja EnvironmentFile= luetaan jarjestyksessa; tyhja arvo nollaa aiemmat.
- EnvironmentFile=-arvot ohittavat Environment=-arvot jarjestyksesta riippumatta.
- EnvironmentFile=-polku, jonka alussa on "-", saa puuttua.
- WorkingDirectory= ja ExecStart= (yksi rivi, ilman etuliitteita @-+!:).

Kaytto:
  python3 koe126_ymparisto.py nayta UNIT [--perus K=V ...]   polut ja avainten nimet (ei arvoja salaisille)
  python3 koe126_ymparisto.py aja UNIT [--perus K=V ...]     ajaa ExecStartin unitin ymparistossa
  python3 koe126_ymparisto.py polut UNIT [--perus K=V ...]   JSON: vain polkumuuttujat (POLKUAVAIMET)
Vain stdlib.
"""
import json
import os
import shlex
import sys

SALAINEN_OSA = ("TOKEN", "KEY", "SECRET", "PASSWORD")
# Muuttujat, joista OpenClaw paattelee palvelun tila- ja asetuspolut (state-dir-gateway-check).
POLKUAVAIMET = ("OPENCLAW_STATE_DIR", "OPENCLAW_CONFIG_PATH", "OPENCLAW_HOME", "OPENCLAW_PROFILE",
                "HOME", "USERPROFILE")


class UnitVirhe(Exception):
    pass


def _rivit(teksti):
    """Yhdistaa kenoviivaan paattyvat rivit kuten systemd."""
    tulos, kesken = [], ""
    for rivi in teksti.splitlines():
        if rivi.endswith("\\"):
            kesken += rivi[:-1] + " "
            continue
        tulos.append(kesken + rivi)
        kesken = ""
    if kesken:
        tulos.append(kesken)
    return tulos


def lue_unit(teksti):
    """Palauttaa [Service]-osion direktiivit jarjestyksessa: lista (avain, arvo)."""
    osio, direktiivit = None, []
    for rivi in _rivit(teksti):
        r = rivi.strip()
        if not r or r[0] in "#;":
            continue
        if r.startswith("[") and r.endswith("]"):
            osio = r[1:-1]
            continue
        if osio != "Service" or "=" not in r:
            continue
        avain, arvo = r.split("=", 1)
        direktiivit.append((avain.strip(), arvo.strip()))
    return direktiivit


def _poista_lainaus(arvo):
    if len(arvo) >= 2 and arvo[0] == arvo[-1] and arvo[0] in "\"'":
        return arvo[1:-1]
    return arvo


def lue_envfile(teksti):
    """EnvironmentFile-muoto: KEY=VALUE, # ja ; ovat kommentteja, export-sanaa ei sallita."""
    tulos = {}
    for rivi in _rivit(teksti):
        r = rivi.strip()
        if not r or r[0] in "#;":
            continue
        if "=" not in r:
            raise UnitVirhe("EnvironmentFile-rivi ilman =-merkkia")
        avain, arvo = r.split("=", 1)
        avain = avain.strip()
        if not avain.replace("_", "a").isalnum() or avain[0].isdigit():
            raise UnitVirhe("EnvironmentFile: virheellinen avain")
        tulos[avain] = _poista_lainaus(arvo.strip())
    return tulos


def ymparisto(direktiivit, perus, lue=None):
    """Laskee prosessin ympariston. lue(polku) palauttaa tiedoston tekstin tai None, jos puuttuu."""
    if lue is None:
        lue = _lue_tiedosto
    inline, tiedostot = {}, []
    for avain, arvo in direktiivit:
        if avain == "Environment":
            if not arvo:
                inline = {}
                continue
            for pala in shlex.split(arvo):
                if "=" not in pala:
                    raise UnitVirhe("Environment= ilman =-merkkia")
                k, v = pala.split("=", 1)
                inline[k] = v
        elif avain == "EnvironmentFile":
            if not arvo:
                tiedostot = []
                continue
            tiedostot.append(arvo)
    env = dict(perus)
    env.update(inline)
    for spec in tiedostot:
        valinnainen = spec.startswith("-")
        polku = spec[1:] if valinnainen else spec
        teksti = lue(polku)
        if teksti is None:
            if valinnainen:
                continue
            raise UnitVirhe("EnvironmentFile puuttuu: %s" % polku)
        env.update(lue_envfile(teksti))
    return env


def _lue_tiedosto(polku):
    try:
        with open(polku, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def komento(direktiivit):
    exec_start = [a for k, a in direktiivit if k == "ExecStart" and a]
    if len(exec_start) != 1:
        raise UnitVirhe("tarvitaan tasan yksi ExecStart=")
    arvo = exec_start[0]
    if arvo[0] in "@-+!:":
        raise UnitVirhe("ExecStart-etuliitteita ei tueta")
    argv = shlex.split(arvo)
    tyohak = [a for k, a in direktiivit if k == "WorkingDirectory"]
    return argv, (tyohak[-1].lstrip("-") if tyohak else None)


def polkuymparisto(env):
    return {k: env[k] for k in POLKUAVAIMET if k in env}


def nayta_rivi(avain, arvo):
    if any(o in avain.upper() for o in SALAINEN_OSA):
        return "%s=<asetettu, %d merkkia>" % (avain, len(arvo))
    return "%s=%s" % (avain, arvo)


def _jasenna(argv):
    if len(argv) < 2 or argv[0] not in ("nayta", "aja", "polut"):
        raise SystemExit(__doc__)
    perus = {}
    loput = argv[2:]
    while loput:
        if loput[0] != "--perus" or len(loput) < 2 or "=" not in loput[1]:
            raise SystemExit("tuntematon argumentti: %s" % loput[0])
        k, v = loput[1].split("=", 1)
        perus[k] = v
        loput = loput[2:]
    return argv[0], argv[1], perus


def main(argv):
    toiminto, unit_polku, perus = _jasenna(argv)
    teksti = _lue_tiedosto(unit_polku)
    if teksti is None:
        print("VIRHE: unit puuttuu: %s" % unit_polku, file=sys.stderr)
        return 2
    try:
        d = lue_unit(teksti)
        env = ymparisto(d, perus)
        args, tyohak = komento(d)
    except UnitVirhe as e:
        print("VIRHE: %s" % e, file=sys.stderr)
        return 2
    if toiminto == "polut":
        print(json.dumps(polkuymparisto(env), sort_keys=True))
        return 0
    if toiminto == "nayta":
        for k in sorted(env):
            print(nayta_rivi(k, env[k]))
        print("WorkingDirectory=%s" % tyohak)
        print("ExecStart=%s" % " ".join(shlex.quote(a) for a in args))
        return 0
    if tyohak:
        os.chdir(tyohak)
    os.execve(args[0], args, env)
    return 1  # ei palaa


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
