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
  stop <ctid>                   -> sammutus (ei porttia: sammutus on turvallinen suunta)
  reboot <ctid>                 -> uudelleenkaynnistys VAIN jos turvaportti lapi (kuten start)
  snapshot-list <ctid>          -> snapshotit
  snapshot-create <ctid> ennen-x-> snapshot (nimi ^ennen-<a-z0-9-> )
  rollback <ctid> ennen-x       -> palautus snapshottiin (EI --start; start vaatii erikseen turvaportin)
  clone <lahde> <kohde>         -> uusi kontti: lahde pinossa, kohde luontialueella 230-249
  set <ctid> <kentta> <arvo>    -> vain {memory, cores}, arvo validoitu (EI onboot: ks. tarkastus A)
  exec <ctid> <komento-nimi>    -> KIINTEA argv EXEC_KOMENNOT:sta; ei CT123/CT211 (D); ei vapaita argumentteja;
                                   vastauksessa tuloste (rajattu, ohjausmerkit korvattu), ei lokissa

Ehdottomat rajat (rakenteellisesti):
- CTID vain joukosta PINO (123,126,128,129,211) + LUONTIALUE (230-249). Muu hylataan.
- turvaportti (ennen start ja reboot, clonen ja rollbackin jalkeen): net vain eristetylla sillalla (ei vmbr0), ei gw=/gw6=,
  ei yhtaan mp*/dev*/lxc.*/hookscript-rivia, unprivileged=1. Muuten hylkays, ei kaynnistysta.
- set on SALLILISTA (ei kieltolista): vain memory/cores. Ei onboot/hookscript/rootfs/dev/mp/lxc/features/protection/unprivileged.
- turvaportti hylkaa myos riskifeaturet (mount/fuse/keyctl/nesting). Karanteeni: jos clonen tai
  rollbackin tulos ei lapaise porttia TAI sita ei voida tarkistaa, onboot=0 pakotetaan. Konttia ei tuhota.
- restore ei ole mukana; jaa pois pysyvasti (loisi kontin mielivaltaisella konfiguraatiolla).
- exec (osa 2) vain kiinteilla argumentittomilla komennoilla, ei koskaan CT123/CT211 (tarkastus D, A530):
  Varjo ei voi nain muuttaa proxyn sallittu-listaa eika eristysta. setilla ei voi muokata tiedostoja.
- DoS: snapshot-maara ja paivaotot rajattu, uusien konttien maara luontialueella rajattu, thin pool fail-closed.
- Loki on fail-closed: jos lokiin ei voi kirjoittaa, mitaan muuta kuin stop ei suoriteta; jos lokia ei voi lukea,
  snapshotia ei oteta. Puuttuva loki (ensimmainen ajo) on 0 ottoa.
- Wrapper, authorized_keys, allowlist ja loki ovat host-only root:root; CT126 unprivileged -> ei kontista kirjoitettavissa.
"""
import fcntl
import json
import os
import re
import selectors
import subprocess
import sys
import time
import unicodedata

# --- Varjon pino ja luontialue (A1458) ---
PINO = {123, 126, 128, 129, 211}
LUONTIALUE = range(230, 250)         # varattu uusille Varjon agenteille
SALLITUT_CTID = PINO | set(LUONTIALUE)
KULTAPOHJA = None                    # jos asetettu CTID, clone sallitaan vain siita; None = mika tahansa pinon CTID

# Eristetyt sillat (vahvistetaan asennuksessa). vmbr0 on ainoa reititetty/tuotantosilta -> aina kielletty.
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
EXEC_TULOSTE_MAX = 8000              # merkkia vastauksessa; loput pudotetaan ja katkaistu=true
LEVY_RAJA = 80                       # thin pool data/metadata enintaan %
MAX_SNAPSHOTIA = 20
MAX_PAIVASSA = 10
MAX_KONTTEJA_LUONTIALUEELLA = 10

CTID_RE = re.compile(r"^[0-9]{1,9}$")   # pituusraja: int() nostaisi tuhansista numeroista ValueErrorin lokin ohi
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


class LokiVirhe(Virhe):
    pass


class ExecVirhe(Virhe):
    """Komento epaonnistui. Viesti menee lokiin, joten tuloste on vain kentassa lisa (vastaukseen)."""

    def __init__(self, viesti, lisa):
        super().__init__(viesti)
        self.lisa = lisa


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


def _suorita(args, raja=None, timeout=None, **kw):
    """subprocess.run; jos raja on annettu, tulosteesta pidetaan muistissa enintaan 4 * raja + 1 tavua.

    Kontin sisalto paattaa, paljonko exec tulostaa, joten capture_output voisi tayttaa isannan muistin.
    Ylimenevat tavut luetaan ja pudotetaan, jotta komento paattyy normaalisti ja paluukoodi saadaan.
    Merkki on enintaan 4 tavua: jos tavuja jai pois, merkkeja on aina yli rajan.
    """
    if raja is None:
        # Virheellinen tavu tulosteessa ei saa kaataa ohjainta: UnicodeDecodeError ohittaisi karanteenin ja lokin.
        return subprocess.run(args, timeout=timeout, errors="replace", **kw)
    loppu = time.monotonic() + timeout
    tavut = b""
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as p:
        try:
            with selectors.DefaultSelector() as valitsin:
                valitsin.register(p.stdout, selectors.EVENT_READ)
                while True:
                    jaljella = loppu - time.monotonic()
                    if jaljella <= 0 or not valitsin.select(jaljella):
                        raise subprocess.TimeoutExpired(args, timeout)
                    pala = os.read(p.stdout.fileno(), 65536)
                    if not pala:
                        break
                    tavut += pala[:4 * raja + 1 - len(tavut)]
            p.wait(timeout=max(0.1, loppu - time.monotonic()))
        except BaseException:
            p.kill()
            raise
    return subprocess.CompletedProcess(args, p.returncode, tavut.decode("utf-8", "replace"), "")


_KORVATTAVAT = {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}


def _siisti_tuloste(teksti):
    """Kontin tuloste on epaluotettavaa: ohjaus- ja muotoilumerkit (ESC, suunnanvaihto...) -> '?', rivinvaihto jaa."""
    return "".join("?" if m != "\n" and unicodedata.category(m) in _KORVATTAVAT else m for m in teksti)


def _exec(suorita, ctid, nimi):
    """Kiintea argv EXEC_KOMENNOT:sta, ei Varjon argumentteja: pct exec <ctid> -- <argv>."""
    r = suorita(["pct", "exec", str(ctid), "--", *EXEC_KOMENNOT[nimi]], raja=EXEC_TULOSTE_MAX,
                capture_output=True, text=True, timeout=300)
    teksti = (r.stdout or "") + (r.stderr or "")
    lisa = {"tuloste": _siisti_tuloste(teksti[:EXEC_TULOSTE_MAX]), "katkaistu": len(teksti) > EXEC_TULOSTE_MAX}
    if r.returncode != 0:
        raise ExecVirhe("exec %s epaonnistui kontissa %d (paluukoodi %d)" % (nimi, ctid, r.returncode), lisa)
    return {"ok": True, "exec": nimi, "ctid": ctid, **lisa}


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
            m = re.search(r"(?:^|,)bridge=([^,]*)", arvo)   # koko nimi: vmbr1_x ei ole vmbr1
            silta = m.group(1) if m else None
            if silta == TUOTANTOSILTA or not silta:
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
            # Proxmox hyvaksyy totuusarvoksi myos on/yes/true: nesting=on on sama kuin nesting=1.
            piirteet = re.sub(r"=(?:on|yes|true)(?=,|$)", "=1", arvo.replace(" ", "").lower())
            for kielletty in FEATURES_KIELLETYT:
                if kielletty in piirteet:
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


def _karanteeni(suorita, ctid):
    """Pakottaa onboot=0 ja palauttaa (onnistuiko, selite). Ei nosta virhetta."""
    try:
        _pct(suorita, "set", str(ctid), "--onboot", "0")
        return True, "onboot=0 pakotettu"
    except (Virhe, OSError, subprocess.TimeoutExpired):
        return False, "onboot=0 EI ONNISTUNUT, tarkista kasin"


def _rollback(suorita, ctid, nimi):
    """Palautus ja karanteeni. Epaselva tilanne (asetuksia ei saada luettua, aikakatkaisu) -> onboot=0 ja virhe."""
    ennen = _pct(suorita, "config", str(ctid))
    try:
        _pct(suorita, "rollback", str(ctid), nimi)  # ei --start: start vaatii turvaportin erikseen
    except Virhe:
        # pct palautti virheen (esim. snapshotia ei ole). Jos asetukset eivat muuttuneet, kontti on ennallaan.
        try:
            ennallaan = _pct(suorita, "config", str(ctid)) == ennen
        except (Virhe, OSError, subprocess.TimeoutExpired):
            ennallaan = False
        if ennallaan:
            raise
        raise Virhe("rollback epaonnistui, kontti %d: %s" % (ctid, _karanteeni(suorita, ctid)[1]))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Virhe("rollback kesken, kontti %d: %s (%s)" % (ctid, _karanteeni(suorita, ctid)[1], type(e).__name__))
    # Tarkastus A: rollback voi palauttaa ei-eristetyn konfiguraation, joka onboot=1:lla kaynnistyisi
    # isannan bootissa turvaportin ohi.
    try:
        turvaportti(_pct(suorita, "config", str(ctid)))
    except PorttiVirhe as e:
        onnistui, selite = _karanteeni(suorita, ctid)
        if not onnistui:
            raise PorttiVirhe("kontti %d ei eristetty; %s: %s" % (ctid, selite, e))
        return {"ok": True, "rollback": nimi, "karanteeni": str(e),
                "huom": "palautettu konfiguraatio ei ole eristetty; onboot=0 pakotettu, ei auto-startia"}
    except (Virhe, OSError, subprocess.TimeoutExpired) as e:
        raise Virhe("rollback tehty, asetuksia ei voitu tarkistaa, kontti %d: %s (%s)"
                    % (ctid, _karanteeni(suorita, ctid)[1], type(e).__name__))
    return {"ok": True, "rollback": nimi, "huom": "start vaatii turvaportin"}


def _clone(suorita, lahde, kohde):
    """Kloonaus ja portti. Hylatty tai tarkistamaton klooni jaa isannalle (ei tuhota), mutta onboot=0 pakotetaan:
    pct clone kopioi lahteen onboot-arvon."""
    try:
        _pct(suorita, "clone", str(lahde), str(kohde))
        turvaportti(_pct(suorita, "config", str(kohde)))  # uuden kontin konfiguraation oltava eristetty
    except (Virhe, OSError, subprocess.TimeoutExpired) as e:
        try:
            jai = _olemassa(suorita, kohde)
        except (OSError, subprocess.TimeoutExpired):
            jai = True
        # Porttivirhe tai muu kuin pct:n oma virhe: kontti on tai voi olla olemassa, vaikka config ei vastaa.
        # Karanteeni yritetaan aina; olemattomaan konttiin se vain epaonnistuu.
        onnistui, selite = _karanteeni(suorita, kohde)
        if not jai and not onnistui and not isinstance(e, subprocess.TimeoutExpired):
            raise Virhe("clone epaonnistui, konttia %d ei loydy: %s" % (kohde, e))
        luokka = PorttiVirhe if isinstance(e, PorttiVirhe) else Virhe
        raise luokka("kontti %d jai isannalle; %s: %s" % (kohde, selite, e))
    return {"ok": True, "clone": kohde, "huom": "start vaatii turvaportin"}


def aja(komento, suorita=_suorita, loki=LOKI, nyt=None):
    verbi, a = jasenna(komento)

    if verbi == "status":
        return {"ok": True, "status": _pct(suorita, "status", str(a["ctid"]))}
    if verbi == "config-read":
        return {"ok": True, "config": _pct(suorita, "config", str(a["ctid"]))}
    if verbi == "stop":
        _pct(suorita, "stop", str(a["ctid"]))
        return {"ok": True, "stop": a["ctid"]}
    if verbi == "reboot":
        # reboot ottaa odottavat asetukset kayttoon; pct config nayttaa ne, joten portti tarkistaa tulevan tilan.
        turvaportti(_pct(suorita, "config", str(a["ctid"])))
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
        return _rollback(suorita, a["ctid"], a["nimi"])
    if verbi == "set":
        _pct(suorita, "set", str(a["ctid"]), "--%s" % a["kentta"], a["arvo"])
        return {"ok": True, "set": a["kentta"]}
    if verbi == "exec":
        return _exec(suorita, a["ctid"], a["nimi"])
    if verbi == "clone":
        if _olemassa(suorita, a["kohde"]):
            raise Virhe("kohde-CTID %d on jo olemassa" % a["kohde"])
        olevat = sum(1 for c in LUONTIALUE if _olemassa(suorita, c))
        if olevat >= MAX_KONTTEJA_LUONTIALUEELLA:
            raise RajaVirhe("luontialueella jo %d konttia (raja %d)" % (olevat, MAX_KONTTEJA_LUONTIALUEELLA))
        tarkista_levy(a["lahde"], LEVY_RAJA, suorita)
        return _clone(suorita, a["lahde"], a["kohde"])
    raise Virhe("tuntematon verbi")


def _on_ok_snapshot(rivi, paiva):
    """Lokirivi on muotoa 'PVM KLO verbi tila komento' (ks. kirjaa)."""
    osat = rivi.rstrip("\n").split(" ", 4)
    return len(osat) >= 4 and osat[0] == paiva and osat[2] == "snapshot-create" and osat[3] == "ok"


def paivan_otot(loki, paiva):
    """Paivan onnistuneet snapshotit. Puuttuva loki = ensimmainen ajo = 0; muu lukuvirhe -> LokiVirhe (fail closed)."""
    try:
        with open(loki, encoding="ascii", errors="replace") as f:
            return sum(1 for rivi in f if _on_ok_snapshot(rivi, paiva))
    except FileNotFoundError:
        return 0
    except OSError as e:
        raise LokiVirhe("lokia ei voi lukea (%s), paivarajaa ei voi tarkistaa" % type(e).__name__)


def _puhdista(teksti):
    return re.sub(r"[^\x20-\x7e]", "?", teksti or "")[:120]


def kirjaa(loki, tila, komento, syy=""):
    """Lisaa lokirivin. Nostaa LokiVirhe, jos kirjoitus ei onnistu: loki on tarkein turvasignaali."""
    # Sama valilyontien kasittely kuin jasenna():ssa: muuten " snapshot-create ..." kirjautuisi tyhjalla verbilla
    # eika sita laskettaisi paivarajaan.
    komento = _puhdista(" ".join((komento or "").split()))
    verbi = komento.split(" ", 1)[0] if komento else "-"
    rivi = "%s %s %s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), verbi, tila, komento)
    if syy:
        rivi += " | " + _puhdista(syy)
    try:
        with open(loki, "a") as f:
            f.write(rivi + "\n")
    except OSError as e:
        raise LokiVirhe("lokiin ei voi kirjoittaa (%s)" % type(e).__name__)


def _yrita_kirjata(tila, komento, syy=""):
    """Kirjaa; palauttaa None tai virheen tekstin (vastaukseen), jottei lokivirhe katoa hiljaa."""
    try:
        kirjaa(LOKI, tila, komento, syy)
        return None
    except LokiVirhe as e:
        return str(e)


def main(argv=(), suorita=_suorita):
    komento = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    try:
        with open(LUKKO, "w") as lukko:
            fcntl.flock(lukko, fcntl.LOCK_EX | fcntl.LOCK_NB)
            verbi, _ = jasenna(komento)
            # Alku kirjataan ennen suoritusta: jos loki ei toimi, mitaan ei tehda. Poikkeus: stop (turvallinen suunta).
            lokivirhe = _yrita_kirjata("alku", komento)
            if lokivirhe and verbi != "stop":
                raise LokiVirhe(lokivirhe + ", komentoa ei suoritettu")
            tulos = aja(komento, suorita=suorita, loki=LOKI)
            # Lukon sisalla: seuraava komento nakee taman rivin paivarajassa.
            lokivirhe = _yrita_kirjata("ok", komento, tulos.get("karanteeni", "")) or lokivirhe
        if lokivirhe:
            tulos["lokivirhe"] = lokivirhe + "; komento suoritettiin"
        print(json.dumps(tulos))
        return 0
    except (Virhe, OSError, subprocess.TimeoutExpired) as e:
        vastaus = {"ok": False, "virhe": str(e), **getattr(e, "lisa", {})}
        lokivirhe = _yrita_kirjata("hylky", komento, str(e))
        if lokivirhe:
            vastaus["lokivirhe"] = lokivirhe
        print(json.dumps(vastaus))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
