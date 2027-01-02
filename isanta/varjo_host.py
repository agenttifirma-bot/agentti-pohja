#!/usr/bin/env python3
"""Isannan pakotettu komento: Varjo saa hallita VAIN omaa pinoaan (A1457, A1458).

Asennetaan Proxmox-isannalle ja kytketaan Varjon (CT126) SSH-avaimen authorized_keys-riviin
forced-commandiksi (command="/root/varjo-host.py",restrict ...). Komento tulee ymparistomuuttujasta
SSH_ORIGINAL_COMMAND; kohde-CTID tulee komennon argumentista ja validoidaan tiukasti (asiakkaan
syotetta, toisin kuin snapshot-kutsussa, jossa kohde tulee hostilta).

Osa 1: ydin. Osa 2: exec tiukoin ehdoin (A1458). restore EI ole mukana (jaa pois pysyvasti).

Sallitut komennot (SSH_ORIGINAL_COMMAND), kaikki vain Varjon pinon CTID:ille:
  status <ctid>                 -> vain luku: kontin status
  config-read <ctid>            -> vain luku: pct config (ei salaisuuksia .conf:ssa)
  start <ctid>                  -> kaynnistys VAIN jos turvaportti lapi (ks. turvaportti)
  stop <ctid> | reboot <ctid>   -> sammutus / uudelleenkaynnistys
  snapshot-list <ctid>          -> snapshotit
  snapshot-create <ctid> ennen-x-> snapshot (nimi ^ennen-<a-z0-9-> )
  rollback <ctid> ennen-x       -> palautus snapshottiin (EI --start; start vaatii erikseen turvaportin)
  clone <lahde> <kohde>         -> uusi kontti: lahde pinossa, kohde luontialueella 230-249
  set <ctid> <kentta> <arvo>    -> vain {memory, cores}, arvo validoitu (EI onboot: ks. tarkastus A)
  exec <ctid> <komento-nimi>    -> KIINTEA argv EXEC_KOMENNOT:sta; ei CT123/CT211 (D); ei vapaita argumentteja

Ehdottomat rajat (rakenteellisesti):
- CTID vain joukosta PINO (123,126,128,129,211) + LUONTIALUE (230-249). Muu hylataan.
- turvaportti (start + clone jalkeen): net vain eristetylla sillalla (ei vmbr0), ei gw=/gw6=,
  ei yhtaan mp*/dev*/lxc.*/hookscript-rivia, unprivileged=1. Muuten hylkays, ei kaynnistysta.
- set on SALLILISTA (ei kieltolista): vain memory/cores. Ei onboot/hookscript/rootfs/dev/mp/lxc/features/protection/unprivileged.
- turvaportti hylkaa myos riskifeaturet (mount/fuse/keyctl/nesting). rollback karanteeni: ei-eristetty palautus -> onboot=0 pakotetaan.
- restore ei ole mukana; jaa pois pysyvasti (loisi kontin mielivaltaisella konfiguraatiolla).
- exec (osa 2) vain kiinteilla argumentittomilla komennoilla, ei koskaan CT123/CT211 (tarkastus D, A530):
  Varjo ei voi nain muuttaa proxyn sallittu-listaa eika eristysta. setilla ei voi muokata tiedostoja.
- DoS: snapshot-maara ja paivaotot rajattu, uusien konttien maara luontialueella rajattu, thin pool fail-closed.
- Wrapper, authorized_keys, allowlist ja loki ovat host-only root:root; CT126 unprivileged -> ei kontista kirjoitettavissa.
"""
import fcntl
import json
import os
import re
import subprocess
import sys
import time

# --- Varjon pino ja luontialue (A1458) ---
PINO = {123, 126, 128, 129, 211}
LUONTIALUE = range(230, 250)         # varattu uusille Varjon agenteille
SALLITUT_CTID = PINO | set(LUONTIALUE)
KULTAPOHJA = None                    # jos asetettu CTID, clone sallitaan vain siita; None = mika tahansa pinon CTID

# Eristetyt sillat. vmbr0 on ainoa reititetty/tuotantosilta -> aina kielletty.
# vmbr1 (HIEKKALAATIKKO r.18), vmbr8 (CT126, faktat r.37). vmbr5/6/7 (labra) lisatty 2.1.2027 kun
# uplink-vapaus todennettiin: /sys/class/net/vmbrN/brif sisalsi vain veth-jasenet (vmbr5=veth126i1,
# vmbr6=veth128i0, vmbr7=veth129i0), ei yhtaan fyysista NIC:ia -> ei uplinkia tuotantoverkkoon.
SALLITUT_SILLAT = {"vmbr1", "vmbr5", "vmbr6", "vmbr7", "vmbr8"}
TUOTANTOSILTA = "vmbr0"

# onboot EI ole sallittu (tarkastus A: onboot=1 + rollback vanhaan konfiguraatioon ohittaisi
# turvaportin isannan bootissa). Varjo ei saa aseistaa auto-startia.
SET_SALLITUT = {"memory", "cores"}
# features-avaimet, jotka turvaportti hylkaa unprivileged-kontissakin (pakopinta, tarkastus B).
FEATURES_KIELLETYT = ("mount=", "fuse=1", "keyctl=1", "nesting=1")

# --- exec (osa 2, A1458: sallittu tiukoin ehdoin; tarkastus D) ---
# exec EI koskaan CT123 (haku) eika CT211 (proxy): ne ovat eristyksen toteutus (A530).
EXEC_ESTO_CTID = {123, 211}
# Per-komento KIINTEA argv (ei vapaita argumentteja, ei --lapivientia, ei shellia). Vain nama nimet sallittu.
# Aluksi vain vaarattomat, argumentittomat diagnostiikkakomennot. Kohteen ottavat komennot (skannerit)
# vaativat kohde-salli-sidonnan (A1447/A1448) ja lisataan erikseen myohemmin, eivat tassa.
EXEC_KOMENNOT = {
    "failed": ["systemctl", "--failed", "--no-legend", "--no-pager"],
    "uptime": ["uptime"],
    "levy": ["df", "-h"],
    "muisti": ["free", "-m"],
}
EXEC_NIMI_RE = re.compile(r"^[a-z]+$")
LEVY_RAJA = 80                       # thin pool data/metadata enintaan %
MAX_SNAPSHOTIA = 20
MAX_PAIVASSA = 10
MAX_KONTTEJA_LUONTIALUEELLA = 10

CTID_RE = re.compile(r"^[0-9]+$")
NIMI_RE = re.compile(r"^ennen-[a-z0-9][a-z0-9-]{1,40}$")
KENTTA_RE = re.compile(r"^[a-z]+$")
LVS_KENTAT = "lv_name,vg_name,lv_attr,pool_lv,data_percent,metadata_percent"
LOKI = "/var/log/varjo-host.log"
LUKKO = "/run/varjo-host.lock"


class Virhe(Exception):
    pass


class RajaVirhe(Virhe):
    pass


class LevyVirhe(Virhe):
    pass


class PorttiVirhe(Virhe):
    pass


def validoi_ctid(arvo):
    """Asiakkaan syote -> int, vain sallitusta joukosta. Torjuu valilyonnit, ei-numeeriset, johtavan '-', alaviivat."""
    if not isinstance(arvo, str) or not CTID_RE.match(arvo):
        raise Virhe("virheellinen CTID")
    ctid = int(arvo)
    if ctid not in SALLITUT_CTID:
        raise Virhe("CTID %d ei kuulu Varjon pinoon" % ctid)
    return ctid


def jasenna(komento):
    """SSH_ORIGINAL_COMMAND kentittain (ei alimerkkijonohakua). Palauttaa (verbi, dict)."""
    osat = (komento or "").split()
    if not osat:
        raise Virhe("tyhja komento")
    verbi = osat[0]
    if verbi in ("status", "config-read", "start", "stop", "reboot", "snapshot-list"):
        if len(osat) != 2:
            raise Virhe("kaytto: %s <ctid>" % verbi)
        return (verbi, {"ctid": validoi_ctid(osat[1])})
    if verbi in ("snapshot-create", "rollback"):
        if len(osat) != 3 or not NIMI_RE.match(osat[2]):
            raise Virhe("kaytto: %s <ctid> ennen-<a-z0-9->" % verbi)
        return (verbi, {"ctid": validoi_ctid(osat[1]), "nimi": osat[2]})
    if verbi == "clone":
        if len(osat) != 3:
            raise Virhe("kaytto: clone <lahde-ctid> <kohde-ctid>")
        lahde = validoi_ctid(osat[1])
        kohde = validoi_ctid(osat[2])
        if kohde not in LUONTIALUE:
            raise Virhe("clone-kohteen oltava luontialueella 230-249")
        if KULTAPOHJA is not None and lahde != KULTAPOHJA:
            raise Virhe("clone sallittu vain kultapohjasta %s" % KULTAPOHJA)
        return ("clone", {"lahde": lahde, "kohde": kohde})
    if verbi == "set":
        if len(osat) != 4 or not KENTTA_RE.match(osat[2]):
            raise Virhe("kaytto: set <ctid> <kentta> <arvo>")
        ctid, kentta, arvo = validoi_ctid(osat[1]), osat[2], osat[3]
        if kentta not in SET_SALLITUT:
            raise Virhe("set sallii vain: %s" % ", ".join(sorted(SET_SALLITUT)))
        if not re.match(r"^[0-9]{1,6}$", arvo):   # memory, cores: numeerinen + ylaraja
            raise Virhe("%s vain numeerinen" % kentta)
        raja = 32768 if kentta == "memory" else 8
        if not (1 <= int(arvo) <= raja):
            raise Virhe("%s sallittu valilla 1-%d" % (kentta, raja))
        return ("set", {"ctid": ctid, "kentta": kentta, "arvo": arvo})
    if verbi == "exec":
        if len(osat) != 3 or not EXEC_NIMI_RE.match(osat[2]):
            raise Virhe("kaytto: exec <ctid> <komento-nimi>")
        ctid = validoi_ctid(osat[1])
        if ctid in EXEC_ESTO_CTID:
            raise Virhe("exec ei sallittu konttiin %d (eristyksen toteutus)" % ctid)
        if osat[2] not in EXEC_KOMENNOT:
            raise Virhe("exec sallii vain: %s" % ", ".join(sorted(EXEC_KOMENNOT)))
        return ("exec", {"ctid": ctid, "nimi": osat[2]})
    raise Virhe("tuntematon verbi: %s" % verbi)


def _pct(suorita, *args):
    r = suorita(["pct", *args], capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise Virhe(("pct %s epaonnistui: " % args[0]) + (r.stderr or r.stdout).strip()[-200:])
    return r.stdout


def turvaportti(config_teksti):
    """Nostaa PorttiVirhe, jos kontin konfiguraatio ei ole eristetty. Palauttaa None jos OK.

    Vaatimukset: jokainen netN bridgella SALLITUT_SILLAT:sta (ei vmbr0), ei gw=/gw6=;
    ei mp*/dev*/lxc.*/hookscript; unprivileged=1.
    """
    rivit = [r.strip() for r in (config_teksti or "").splitlines() if r.strip()]
    netteja = 0
    unprivileged = None
    for rivi in rivit:
        avain = rivi.split(":", 1)[0].strip().lower()
        arvo = rivi.split(":", 1)[1].strip() if ":" in rivi else ""
        if re.match(r"^net[0-9]+$", avain):
            netteja += 1
            m = re.search(r"(?:^|,)bridge=([a-z0-9]+)", arvo)
            silta = m.group(1) if m else None
            if silta == TUOTANTOSILTA or silta is None:
                raise PorttiVirhe("net-silta ei ole eristetty (%s)" % (silta or "?"))
            if silta not in SALLITUT_SILLAT:
                raise PorttiVirhe("net-silta %s ei ole sallittujen eristettyjen joukossa" % silta)
            if re.search(r"(?:^|,)gw6?=", arvo):
                raise PorttiVirhe("net-rivilla on gateway (gw=)")
        if re.match(r"^mp[0-9]+$", avain) or re.match(r"^dev[0-9]+$", avain):
            raise PorttiVirhe("kontilla on host-liitos (%s)" % avain)
        if avain == "hookscript":
            raise PorttiVirhe("kontilla on hookscript (host-root-exec)")
        if avain.startswith("lxc."):
            raise PorttiVirhe("kontilla on raaka lxc.-asetus (%s)" % avain)
        if avain == "features":
            for kielletty in FEATURES_KIELLETYT:
                if kielletty in arvo.replace(" ", ""):
                    raise PorttiVirhe("kontilla on riskifeature (%s)" % kielletty)
        if avain == "unprivileged":
            unprivileged = arvo
    if unprivileged != "1":
        raise PorttiVirhe("kontti ei ole unprivileged")
    if netteja == 0:
        return None
    return None


def _prosentti(teksti):
    try:
        v = float(teksti)
    except ValueError:
        raise LevyVirhe("levytilaa ei voitu tarkistaa (lvs-arvo)")
    if not 0 <= v <= 100:
        raise LevyVirhe("levytilaa ei voitu tarkistaa (lvs-arvo)")
    return v


def tarkista_levy(kohde, raja, suorita=subprocess.run):
    """Fail closed: kohdekontin thin pool (data JA metadata) enintaan raja %; jos arvoa ei saada, ei jatketa."""
    try:
        r = suorita(["lvs", "--noheadings", "--nosuffix", "--separator", ",", "-o", LVS_KENTAT],
                    capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        raise LevyVirhe("levytilaa ei voitu tarkistaa (lvs)")
    if r.returncode != 0:
        raise LevyVirhe("levytilaa ei voitu tarkistaa (lvs)")
    rivit = [[k.strip() for k in rivi.split(",")] for rivi in (r.stdout or "").splitlines() if rivi.strip()]
    rivit = [x for x in rivit if len(x) == 6]
    levyt = [x for x in rivit if re.fullmatch(r"vm-%d-disk-[0-9]+" % kohde, x[0]) and x[2][:1] == "V" and x[3]]
    if not levyt:
        raise LevyVirhe("levytilaa ei voitu tarkistaa (kontin levya ei loytynyt)")
    for vg, allas in sorted({(x[1], x[3]) for x in levyt}):
        altaat = [x for x in rivit if x[0] == allas and x[1] == vg and x[2][:1] == "t"]
        if len(altaat) != 1:
            raise LevyVirhe("levytilaa ei voitu tarkistaa (thin pool %s)" % allas)
        data, meta = _prosentti(altaat[0][4]), _prosentti(altaat[0][5])
        if data > raja or meta > raja:
            raise LevyVirhe("thin pool %s liian taynna (data %.2f %%, metadata %.2f %%)" % (allas, data, meta))


def _snapshot_nimet(teksti):
    return [m.group(1) for m in re.finditer(r"`->\s+(\S+)", teksti or "") if m.group(1) != "current"]


def _olemassa(suorita, ctid):
    """True jos CTID on jo olemassa (pct config onnistuu)."""
    r = suorita(["pct", "config", str(ctid)], capture_output=True, text=True, timeout=30)
    return r.returncode == 0


def aja(komento, suorita=subprocess.run, loki=LOKI, nyt=None):
    verbi, a = jasenna(komento)

    if verbi == "status":
        return {"ok": True, "status": _pct(suorita, "status", str(a["ctid"]))}
    if verbi == "config-read":
        return {"ok": True, "config": _pct(suorita, "config", str(a["ctid"]))}
    if verbi == "stop":
        _pct(suorita, "stop", str(a["ctid"]))
        return {"ok": True, "stop": a["ctid"]}
    if verbi == "reboot":
        _pct(suorita, "reboot", str(a["ctid"]))
        return {"ok": True, "reboot": a["ctid"]}
    if verbi == "start":
        turvaportti(_pct(suorita, "config", str(a["ctid"])))
        _pct(suorita, "start", str(a["ctid"]))
        return {"ok": True, "start": a["ctid"]}
    if verbi == "snapshot-list":
        return {"ok": True, "snapshotit": _snapshot_nimet(_pct(suorita, "listsnapshot", str(a["ctid"])))}
    if verbi == "snapshot-create":
        nykyiset = _snapshot_nimet(_pct(suorita, "listsnapshot", str(a["ctid"])))
        if a["nimi"] in nykyiset:
            raise Virhe("snapshot on jo olemassa: " + a["nimi"])
        if len(nykyiset) >= MAX_SNAPSHOTIA:
            raise RajaVirhe("snapshotteja jo %d (raja %d)" % (len(nykyiset), MAX_SNAPSHOTIA))
        if paivan_otot(loki, time.strftime("%Y-%m-%d", nyt or time.localtime())) >= MAX_PAIVASSA:
            raise RajaVirhe("paivan snapshot-raja %d tayttynyt" % MAX_PAIVASSA)
        tarkista_levy(a["ctid"], LEVY_RAJA, suorita)
        _pct(suorita, "snapshot", str(a["ctid"]), a["nimi"], "--description", "Varjo-pyynto")
        return {"ok": True, "snapshot": a["nimi"]}
    if verbi == "rollback":
        _pct(suorita, "rollback", str(a["ctid"]), a["nimi"])  # ei --start: start vaatii turvaportin erikseen
        # Tarkastus A: rollback voi palauttaa ei-eristetyn konfiguraation, joka onboot=1:lla
        # kaynnistyisi isannan bootissa turvaportin ohi. Jos palautettu konfiguraatio ei lapaise
        # porttia, pakotetaan onboot=0 (karanteeni), jottei auto-start ohita porttia.
        try:
            turvaportti(_pct(suorita, "config", str(a["ctid"])))
            return {"ok": True, "rollback": a["nimi"], "huom": "start vaatii turvaportin"}
        except PorttiVirhe as e:
            _pct(suorita, "set", str(a["ctid"]), "--onboot", "0")
            return {"ok": True, "rollback": a["nimi"], "karanteeni": str(e),
                    "huom": "palautettu konfiguraatio ei ole eristetty; onboot=0 pakotettu, ei auto-startia"}
    if verbi == "set":
        _pct(suorita, "set", str(a["ctid"]), "--%s" % a["kentta"], a["arvo"])
        return {"ok": True, "set": a["kentta"]}
    if verbi == "exec":
        # Kiintea argv EXEC_KOMENNOT:sta, ei Varjon argumentteja. pct exec <ctid> -- <argv>.
        _pct(suorita, "exec", str(a["ctid"]), "--", *EXEC_KOMENNOT[a["nimi"]])
        return {"ok": True, "exec": a["nimi"], "ctid": a["ctid"]}
    if verbi == "clone":
        if _olemassa(suorita, a["kohde"]):
            raise Virhe("kohde-CTID %d on jo olemassa" % a["kohde"])
        olevat = sum(1 for c in LUONTIALUE if _olemassa(suorita, c))
        if olevat >= MAX_KONTTEJA_LUONTIALUEELLA:
            raise RajaVirhe("luontialueella jo %d konttia (raja %d)" % (olevat, MAX_KONTTEJA_LUONTIALUEELLA))
        tarkista_levy(a["lahde"], LEVY_RAJA, suorita)
        _pct(suorita, "clone", str(a["lahde"]), str(a["kohde"]))
        turvaportti(_pct(suorita, "config", str(a["kohde"])))  # uuden kontin konfiguraation oltava eristetty
        return {"ok": True, "clone": a["kohde"], "huom": "start vaatii turvaportin"}
    raise Virhe("tuntematon verbi")


def _on_ok_snapshot(rivi, paiva):
    osat = rivi.rstrip("\n").split(" ", 3)
    return len(osat) >= 3 and osat[0] == paiva and osat[1] == "snapshot-create" and osat[2] == "ok"


def paivan_otot(loki, paiva):
    try:
        with open(loki) as f:
            return sum(1 for rivi in f if _on_ok_snapshot(rivi, paiva))
    except OSError:
        return 0


def _puhdista(teksti):
    return re.sub(r"[^\x20-\x7e]", "?", teksti or "")[:120]


def kirjaa(loki, tila, komento, syy=""):
    komento = _puhdista(komento)
    verbi = komento.split(" ", 1)[0] if komento else "-"
    rivi = "%s %s %s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), verbi, tila, komento)
    if syy:
        rivi += " | " + _puhdista(syy)
    try:
        with open(loki, "a") as f:
            f.write(rivi + "\n")
    except OSError:
        pass


def main(argv=()):
    komento = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    try:
        with open(LUKKO, "w") as lukko:
            fcntl.flock(lukko, fcntl.LOCK_EX | fcntl.LOCK_NB)
            tulos = aja(komento)
        kirjaa(LOKI, "ok", komento)
        print(json.dumps(tulos))
        return 0
    except (Virhe, OSError, subprocess.TimeoutExpired) as e:
        kirjaa(LOKI, "hylky", komento, str(e))
        print(json.dumps({"ok": False, "virhe": str(e)}))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
