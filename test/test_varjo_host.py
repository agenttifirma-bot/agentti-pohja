"""Yksikkotestit Varjon host-dispatcherille (isanta/varjo_host.py).

Painopiste: rajan pakotus -- CTID-validointi, turvaportti (eristys), set-sallilista, clone-rajat.
"""
import contextlib
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from isanta import varjo_host as vh


class FakeRun:
    """Korvaa subprocess.run: palauttaa kannatetut tulosteet ja kirjaa kutsut."""

    class Tulos:
        def __init__(self, returncode=0, stdout="", stderr=""):
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    def __init__(self, vastaukset=None):
        self.vastaukset = vastaukset or {}
        self.kutsut = []

    def __call__(self, args, **_kw):
        self.kutsut.append(args)
        avain = " ".join(args)
        for alku, tulos in self.vastaukset.items():
            if avain.startswith(alku):
                return tulos
        return self.Tulos(0, "", "")


ERISTETTY = "arch: amd64\nhostname: testi\nnet0: name=eth0,bridge=vmbr8,hwaddr=AA,ip=dhcp\nunprivileged: 1\nrootfs: konttilevy:vm-230-disk-0,size=8G\n"
LVS_OK = "vm-126-disk-0,konttilevy,Vwi-aotz--,konttilevy,10.00,5.00\nkonttilevy,konttilevy,twi-aotz--,,10.00,5.00\n"


class TestValidoiCtid(unittest.TestCase):
    def test_sallitut(self):
        for s in ("123", "126", "128", "129", "211", "230", "249"):
            self.assertEqual(vh.validoi_ctid(s), int(s))

    def test_hylatyt_rajat(self):
        for s in ("229", "250", "119", "100", "999"):
            with self.assertRaises(vh.Virhe):
                vh.validoi_ctid(s)

    def test_hylatyt_muoto(self):
        for s in ("12 6", "1_26", "-5", "12a", "", " 126", "126 ", "0x7e"):
            with self.assertRaises(vh.Virhe):
                vh.validoi_ctid(s)


class TestJasenna(unittest.TestCase):
    def test_luku_verbit(self):
        for v in ("status", "config-read", "start", "stop", "reboot", "snapshot-list"):
            verbi, a = vh.jasenna("%s 126" % v)
            self.assertEqual((verbi, a["ctid"]), (v, 126))

    def test_verbi_vaatii_ctidn_pinosta(self):
        with self.assertRaises(vh.Virhe):
            vh.jasenna("start 119")

    def test_snapshot_nimi(self):
        verbi, a = vh.jasenna("snapshot-create 126 ennen-testi-1")
        self.assertEqual((verbi, a["nimi"]), ("snapshot-create", "ennen-testi-1"))
        for huono in ("snapshot-create 126 testi", "snapshot-create 126 ennen-", "snapshot-create 126 ennen-A",
                      "snapshot-create 126 ennen-x y", "snapshot-create 126 -rf"):
            with self.assertRaises(vh.Virhe):
                vh.jasenna(huono)

    def test_clone_rajat(self):
        verbi, a = vh.jasenna("clone 126 230")
        self.assertEqual((a["lahde"], a["kohde"]), (126, 230))
        with self.assertRaises(vh.Virhe):   # kohde ei luontialueella
            vh.jasenna("clone 126 129")
        with self.assertRaises(vh.Virhe):   # lahde ei pinossa
            vh.jasenna("clone 119 230")

    def test_set_sallilista(self):
        self.assertEqual(vh.jasenna("set 126 memory 2048")[1]["arvo"], "2048")
        self.assertEqual(vh.jasenna("set 126 cores 2")[1]["arvo"], "2")
        # onboot EI ole sallittu (tarkastus A)
        for huono in ("set 126 onboot 1", "set 126 onboot 0",
                      "set 126 hookscript local:x", "set 126 rootfs a", "set 126 mp0 /etc",
                      "set 126 net0 bridge=vmbr0", "set 126 unprivileged 0", "set 126 features nesting=1",
                      "set 126 memory 0", "set 126 memory 99999", "set 126 cores 99",
                      "set 126 memory abc"):
            with self.assertRaises(vh.Virhe):
                vh.jasenna(huono)

    def test_tuntematon_verbi(self):
        for huono in ("", "restore 126 arkisto", "destroy 126", "pct start 126"):
            with self.assertRaises(vh.Virhe):
                vh.jasenna(huono)

    def test_exec_sallitut(self):
        for nimi in vh.EXEC_KOMENNOT:
            verbi, a = vh.jasenna("exec 126 %s" % nimi)
            self.assertEqual((verbi, a["ctid"], a["nimi"]), ("exec", 126, nimi))
        verbi, a = vh.jasenna("exec 230 failed")
        self.assertEqual(a["ctid"], 230)

    def test_exec_hylatyt(self):
        for huono in (
            "exec 123 failed",      # D: haku-kontti kielletty
            "exec 211 failed",      # D: proxy kielletty
            "exec 126 ls",          # tuntematon komento-nimi
            "exec 126 failed foo",  # vapaa argumentti
            "exec 126 rm",          # ei sallittu
            "exec 119 failed",      # ei pinossa
            "exec 126",             # puuttuu nimi
            "exec 126 --",          # lapivienti
        ):
            with self.assertRaises(vh.Virhe):
                vh.jasenna(huono)


class TestTurvaportti(unittest.TestCase):
    def test_ok(self):
        self.assertIsNone(vh.turvaportti(ERISTETTY))

    def test_hylkaa_vmbr0(self):
        with self.assertRaises(vh.PorttiVirhe):
            vh.turvaportti("net0: name=eth0,bridge=vmbr0,ip=dhcp\nunprivileged: 1\n")

    def test_hylkaa_gateway(self):
        with self.assertRaises(vh.PorttiVirhe):
            vh.turvaportti("net0: name=eth0,bridge=vmbr8,gw=oletus\nunprivileged: 1\n")

    def test_hylkaa_tuntematon_silta(self):
        with self.assertRaises(vh.PorttiVirhe):
            vh.turvaportti("net0: name=eth0,bridge=vmbr9\nunprivileged: 1\n")

    def test_hylkaa_mp_dev_hook_lxc(self):
        for rivi in ("mp0: /host,mp=/data", "dev0: /dev/sda", "hookscript: local:snippets/x.sh",
                     "lxc.cap.drop: "):
            with self.assertRaises(vh.PorttiVirhe):
                vh.turvaportti(ERISTETTY + rivi + "\n")

    def test_hylkaa_privileged(self):
        with self.assertRaises(vh.PorttiVirhe):
            vh.turvaportti("net0: name=eth0,bridge=vmbr8\nunprivileged: 0\n")
        with self.assertRaises(vh.PorttiVirhe):
            vh.turvaportti("net0: name=eth0,bridge=vmbr8\n")  # puuttuu kokonaan

    def test_hylkaa_gw6(self):
        with self.assertRaises(vh.PorttiVirhe):
            vh.turvaportti("net0: name=eth0,bridge=vmbr8,gw6=oletus\nunprivileged: 1\n")

    def test_hylkaa_riskifeature(self):
        for f in ("features: nesting=1", "features: keyctl=1,fuse=1", "features: mount=nfs"):
            with self.assertRaises(vh.PorttiVirhe):
                vh.turvaportti(ERISTETTY + f + "\n")


class TestAja(unittest.TestCase):
    def test_start_ajaa_turvaportin_ensin(self):
        run = FakeRun({"pct config 126": FakeRun.Tulos(0, ERISTETTY)})
        vh.aja("start 126", suorita=run, loki="/tmp/ei-ole.log")
        self.assertIn(["pct", "config", "126"], run.kutsut)
        self.assertIn(["pct", "start", "126"], run.kutsut)

    def test_start_hylkaa_ei_eristetyn_eika_kaynnista(self):
        run = FakeRun({"pct config 126": FakeRun.Tulos(0, "net0: name=eth0,bridge=vmbr0\nunprivileged: 1\n")})
        with self.assertRaises(vh.PorttiVirhe):
            vh.aja("start 126", suorita=run, loki="/tmp/ei-ole.log")
        self.assertNotIn(["pct", "start", "126"], run.kutsut)

    def test_config_read_on_vain_luku(self):
        run = FakeRun({"pct config 126": FakeRun.Tulos(0, ERISTETTY)})
        tulos = vh.aja("config-read 126", suorita=run, loki="/tmp/ei-ole.log")
        self.assertTrue(tulos["ok"])
        self.assertTrue(all(k[:2] == ["pct", "config"] for k in run.kutsut))

    def test_snapshot_create_tarkistaa_levyn(self):
        run = FakeRun({
            "pct listsnapshot 126": FakeRun.Tulos(0, ""),
            "lvs": FakeRun.Tulos(0, LVS_OK),
            "pct snapshot 126": FakeRun.Tulos(0, ""),
        })
        tulos = vh.aja("snapshot-create 126 ennen-testi-1", suorita=run, loki="/tmp/ei-ole.log")
        self.assertEqual(tulos["snapshot"], "ennen-testi-1")
        self.assertTrue(any(k[0] == "lvs" for k in run.kutsut))

    def test_clone_hylkaa_jos_kohde_olemassa(self):
        run = FakeRun({"pct config 230": FakeRun.Tulos(0, ERISTETTY)})  # 230 on jo olemassa
        with self.assertRaises(vh.Virhe):
            vh.aja("clone 126 230", suorita=run, loki="/tmp/ei-ole.log")
        self.assertFalse(any(k[:2] == ["pct", "clone"] for k in run.kutsut))

    def test_rollback_ei_kaynnista(self):
        run = FakeRun({
            "pct rollback 126": FakeRun.Tulos(0, ""),
            "pct config 126": FakeRun.Tulos(0, ERISTETTY),  # palautettu konfiguraatio eristetty
        })
        vh.aja("rollback 126 ennen-testi-1", suorita=run, loki="/tmp/ei-ole.log")
        self.assertIn(["pct", "rollback", "126", "ennen-testi-1"], run.kutsut)
        self.assertNotIn(["pct", "start", "126"], run.kutsut)

    def test_rollback_karanteeni_jos_ei_eristetty(self):
        # Tarkastus A: jos palautettu konfiguraatio ei ole eristetty, onboot=0 pakotetaan
        run = FakeRun({
            "pct rollback 230": FakeRun.Tulos(0, ""),
            "pct config 230": FakeRun.Tulos(0, "net0: name=eth0,bridge=vmbr0\nonboot: 1\nunprivileged: 1\n"),
        })
        tulos = vh.aja("rollback 230 ennen-vanha", suorita=run, loki="/tmp/ei-ole.log")
        self.assertIn("karanteeni", tulos)
        self.assertIn(["pct", "set", "230", "--onboot", "0"], run.kutsut)
        self.assertNotIn(["pct", "start", "230"], run.kutsut)

    def test_clone_hylatyn_portin_jalkeen_ei_kaynnista(self):
        # kohde 231 ei ole olemassa (config-kutsut palauttavat virheen), clone onnistuu,
        # mutta uuden kontin konfiguraatio ei ole eristetty -> PorttiVirhe, ei startia
        vastaukset = {
            "pct clone 126 231": FakeRun.Tulos(0, ""),
            "lvs": FakeRun.Tulos(0, LVS_OK),
        }
        run = FakeRun(vastaukset)

        def suorita(args, **kw):
            if args[:2] == ["pct", "config"] and args[2] == "231" and ["pct", "clone", "126", "231"] in run.kutsut:
                run.kutsut.append(args)
                return FakeRun.Tulos(0, "net0: name=eth0,bridge=vmbr0\nunprivileged: 1\n")  # clonen jalkeen: ei-eristetty
            if args[:2] == ["pct", "config"]:
                run.kutsut.append(args)
                return FakeRun.Tulos(1, "", "ei ole")  # ennen clonea: kohde ei olemassa
            return run(args, **kw)

        with self.assertRaises(vh.PorttiVirhe):
            vh.aja("clone 126 231", suorita=suorita, loki="/tmp/ei-ole.log")
        self.assertNotIn(["pct", "start", "231"], run.kutsut)


    def test_max_snapshotia(self):
        lista = "".join("`-> ennen-s%d 2027-01-01\n" % i for i in range(vh.MAX_SNAPSHOTIA))
        run = FakeRun({"pct listsnapshot 126": FakeRun.Tulos(0, lista)})
        with self.assertRaises(vh.RajaVirhe):
            vh.aja("snapshot-create 126 ennen-uusi", suorita=run, loki="/tmp/ei-ole.log")
        self.assertFalse(any(k[:2] == ["pct", "snapshot"] for k in run.kutsut))

    def test_exec_ajaa_kiintean_argvn(self):
        run = FakeRun({"pct exec 128 -- systemctl": FakeRun.Tulos(0, "")})
        vh.aja("exec 128 failed", suorita=run, loki="/tmp/ei-ole.log")
        self.assertIn(["pct", "exec", "128", "--", "systemctl", "--failed", "--no-legend", "--no-pager"], run.kutsut)

    def test_exec_ei_kohdistu_proxyyn(self):
        run = FakeRun({})
        with self.assertRaises(vh.Virhe):
            vh.aja("exec 211 failed", suorita=run, loki="/tmp/ei-ole.log")
        self.assertFalse(any(k[:2] == ["pct", "exec"] for k in run.kutsut))

    def test_clone_max_kontteja_luontialueella(self):
        # 230 vapaa (kohde), 231-249 olemassa -> 19 >= raja 10
        run = FakeRun({
            "pct config 230": FakeRun.Tulos(1, "", "ei ole"),
            "pct config 2": FakeRun.Tulos(0, ERISTETTY),
            "lvs": FakeRun.Tulos(0, LVS_OK),
        })
        with self.assertRaises(vh.RajaVirhe):
            vh.aja("clone 126 230", suorita=run, loki="/tmp/ei-ole.log")
        self.assertFalse(any(k[:2] == ["pct", "clone"] for k in run.kutsut))


class TestLevyFailClosed(unittest.TestCase):
    def test_lvs_epaonnistuu_nostaa_virheen(self):
        run = FakeRun({"lvs": FakeRun.Tulos(1, "", "virhe")})
        with self.assertRaises(vh.LevyVirhe):
            vh.tarkista_levy(126, 80, suorita=run)

    def test_liian_taynna(self):
        tayusi = "vm-126-disk-0,konttilevy,Vwi-aotz--,konttilevy,95.00,5.00\nkonttilevy,konttilevy,twi-aotz--,,95.00,5.00\n"
        run = FakeRun({"lvs": FakeRun.Tulos(0, tayusi)})
        with self.assertRaises(vh.LevyVirhe):
            vh.tarkista_levy(126, 80, suorita=run)


EI_ERISTETTY = "net0: name=eth0,bridge=vmbr0\nonboot: 1\nunprivileged: 1\n"
AIKA = subprocess.TimeoutExpired("pct", 300)


class Isanta:
    """Vale-isanta: kontit = {ctid: asetukset}. virheet = {"pct verbi": poikkeus tai Tulos} ohittaa oletuksen.

    clone kopioi lahteen asetukset (kuten Proxmox), rollback asettaa arvon self.snapshot.
    """

    def __init__(self, kontit, snapshot=None, virheet=None):
        self.kontit, self.snapshot, self.virheet, self.kutsut = dict(kontit), snapshot, virheet or {}, []
        self.muutettu = False

    def __call__(self, args, **_kw):
        self.kutsut.append(args)
        tulos = FakeRun.Tulos
        if args[0] == "lvs":
            return tulos(0, LVS_OK)
        verbi, ctid = args[1], args[2]
        virhe = self.virheet.get(verbi)
        if verbi == "config" and not self.muutettu:
            virhe = None                     # config-virhe koskee vain muutoksen jalkeista lukua
        if verbi in ("clone", "rollback"):
            self.muutettu = True
        if isinstance(virhe, BaseException):
            raise virhe
        if virhe is not None:
            return virhe
        if verbi == "config":
            return tulos(0, self.kontit[ctid]) if ctid in self.kontit else tulos(1, "", "does not exist")
        if verbi == "clone":
            self.kontit[args[3]] = self.kontit[ctid]
        if verbi == "rollback":
            self.kontit[ctid] = self.snapshot
        return tulos(0, "")

    def ajoi(self, *alku):
        return any(k[1:1 + len(alku)] == list(alku) for k in self.kutsut)


class TestPortinOhitukset(unittest.TestCase):
    """PR #672 havainnot 1-3: eristamaton kontti ei saa kaynnistya portin ohi."""

    def test_reboot_hylkaa_ei_eristetyn(self):
        isanta = Isanta({"126": EI_ERISTETTY})
        with self.assertRaises(vh.PorttiVirhe):
            vh.aja("reboot 126", suorita=isanta)
        self.assertFalse(isanta.ajoi("reboot"))

    def test_reboot_hylkaa_jos_asetuksia_ei_saada(self):
        isanta = Isanta({})
        with self.assertRaises(vh.Virhe):
            vh.aja("reboot 126", suorita=isanta)
        self.assertFalse(isanta.ajoi("reboot"))

    def test_reboot_sallii_eristetyn(self):
        isanta = Isanta({"126": ERISTETTY})
        self.assertTrue(vh.aja("reboot 126", suorita=isanta)["ok"])
        self.assertTrue(isanta.ajoi("reboot", "126"))

    def test_stop_ei_vaadi_porttia(self):
        isanta = Isanta({"126": EI_ERISTETTY})
        self.assertTrue(vh.aja("stop 126", suorita=isanta)["ok"])

    def test_clone_hylatty_saa_onboot_0_ja_numero_kerrotaan(self):
        isanta = Isanta({"126": EI_ERISTETTY})
        with self.assertRaisesRegex(vh.PorttiVirhe, "kontti 231 jai isannalle; onboot=0 pakotettu"):
            vh.aja("clone 126 231", suorita=isanta)
        self.assertTrue(isanta.ajoi("set", "231", "--onboot", "0"))
        self.assertFalse(isanta.ajoi("destroy"))

    def test_clone_tarkistamaton_saa_onboot_0(self):
        for virhe in (FakeRun.Tulos(1, "", "cfs"), AIKA):
            isanta = Isanta({"126": ERISTETTY}, virheet={"config": virhe})
            with self.assertRaisesRegex(vh.Virhe, "kontti 231 jai isannalle"):
                vh.aja("clone 126 231", suorita=isanta)
            self.assertTrue(isanta.ajoi("set", "231", "--onboot", "0"))

    def test_clone_aikakatkaisu_yrittaa_karanteenia_ja_kertoo(self):
        lukittu = FakeRun.Tulos(1, "", "CT is locked (create)")
        isanta = Isanta({"126": ERISTETTY}, virheet={"clone": AIKA, "set": lukittu})
        with self.assertRaisesRegex(vh.Virhe, "kontti 231 .*EI ONNISTUNUT"):
            vh.aja("clone 126 231", suorita=isanta)

    def test_clone_epaonnistui_eika_konttia_jaanyt(self):
        ei = FakeRun.Tulos(1, "", "ei")
        isanta = Isanta({"126": ERISTETTY}, virheet={"clone": ei, "set": ei})
        with self.assertRaisesRegex(vh.Virhe, "konttia 231 ei loydy"):
            vh.aja("clone 126 231", suorita=isanta)

    def test_rollback_tarkistamaton_saa_onboot_0(self):
        for virhe in (FakeRun.Tulos(1, "", "cfs"), AIKA, OSError("x")):
            isanta = Isanta({"126": ERISTETTY}, snapshot=ERISTETTY, virheet={"config": virhe})
            with self.assertRaisesRegex(vh.Virhe, "onboot=0 pakotettu"):
                vh.aja("rollback 126 ennen-abc", suorita=isanta)
            self.assertTrue(isanta.ajoi("set", "126", "--onboot", "0"))

    def test_rollback_aikakatkaisu_saa_onboot_0(self):
        isanta = Isanta({"126": ERISTETTY}, virheet={"rollback": AIKA})
        with self.assertRaises(vh.Virhe):
            vh.aja("rollback 126 ennen-abc", suorita=isanta)
        self.assertTrue(isanta.ajoi("set", "126", "--onboot", "0"))

    def test_rollback_karanteenin_epaonnistuminen_on_virhe(self):
        isanta = Isanta({"126": ERISTETTY}, snapshot=EI_ERISTETTY, virheet={"set": FakeRun.Tulos(1, "", "ei")})
        with self.assertRaisesRegex(vh.PorttiVirhe, "EI ONNISTUNUT"):
            vh.aja("rollback 126 ennen-abc", suorita=isanta)

    def test_rollback_ilman_muutosta_ei_koske_onbootiin(self):
        # Kirjoitusvirhe snapshotin nimessa ei saa jattaa konttia sammuksiin isannan kaynnistyessa.
        isanta = Isanta({"126": ERISTETTY}, virheet={"rollback": FakeRun.Tulos(1, "", "does not exist")})
        with self.assertRaisesRegex(vh.Virhe, "does not exist"):
            vh.aja("rollback 126 ennen-abc", suorita=isanta)
        self.assertFalse(isanta.ajoi("set"))

    def test_portti_vertaa_sillan_koko_nimea(self):
        for silta in ("vmbr1_x", "vmbr1.5", "vmbr1-lan", ""):
            with self.assertRaises(vh.PorttiVirhe):
                vh.turvaportti("net0: name=eth0,bridge=%s,firewall=0\nunprivileged: 1\n" % silta)


    def test_portti_tunnistaa_totuusarvon_kaikki_muodot(self):
        for piirre in ("nesting=on", "fuse=yes", "keyctl=True", "nesting=on,fuse=0"):
            isanta = Isanta({"126": ERISTETTY + "features: %s\n" % piirre})
            with self.assertRaises(vh.PorttiVirhe, msg=piirre):
                vh.aja("start 126", suorita=isanta)
            self.assertFalse(isanta.ajoi("start"))
        for piirre in ("nesting=0", "nesting=off,fuse=no"):
            self.assertIsNone(vh.turvaportti(ERISTETTY + "features: %s\n" % piirre))


class LokiPohja(unittest.TestCase):
    """Tilapainen loki ja main()-ajo."""

    def setUp(self):
        hak = tempfile.TemporaryDirectory()
        self.addCleanup(hak.cleanup)
        self.hak = hak.name
        self.loki = os.path.join(hak.name, "varjo.log")
        self.paiva = time.strftime("%Y-%m-%d")

    def aja_main(self, komento, isanta, loki=None):
        ulos = io.StringIO()
        with mock.patch.object(vh, "LOKI", loki or self.loki), \
                mock.patch.object(vh, "LUKKO", os.path.join(self.hak, "lukko")), \
                mock.patch.dict(os.environ, {"SSH_ORIGINAL_COMMAND": komento}), \
                contextlib.redirect_stdout(ulos):
            koodi = vh.main(suorita=isanta) if isanta else vh.main()
        return koodi, json.loads(ulos.getvalue())

    def rivit(self):
        with open(self.loki) as f:
            return f.read().splitlines()


    def vale_pct(self, runko, nimi="pct"):
        polku = os.path.join(self.hak, nimi)
        with open(polku, "w") as f:
            f.write("#!/bin/sh\n" + runko + "\n")
        os.chmod(polku, 0o755)
        p = mock.patch.dict(os.environ, {"PATH": self.hak + os.pathsep + os.environ.get("PATH", os.defpath)})
        p.start()
        self.addCleanup(p.stop)


class TestLoki(LokiPohja):
    """PR #672 havainnot 4 ja 7: paivaraja ja loki, koko polku main()-funktion kautta."""

    def test_paivaraja_tayttyy_kirjaa_funktion_riveilla(self):
        isanta = Isanta({"126": ERISTETTY})
        for i in range(vh.MAX_PAIVASSA - 1):
            vh.kirjaa(self.loki, "ok", "snapshot-create 126 ennen-s%d" % i)
        vh.kirjaa(self.loki, "hylky", "snapshot-create 126 ennen-h", "syy")   # hylatty ei kuluta rajaa
        vh.kirjaa(self.loki, "ok", "status 126")
        self.assertEqual(vh.paivan_otot(self.loki, self.paiva), vh.MAX_PAIVASSA - 1)
        self.assertEqual(vh.paivan_otot(self.loki, "2000-01-01"), 0)
        vh.aja("snapshot-create 126 ennen-viela", suorita=isanta, loki=self.loki)
        vh.kirjaa(self.loki, "ok", "snapshot-create 126 ennen-viela")
        isanta.kutsut.clear()
        with self.assertRaises(vh.RajaVirhe):
            vh.aja("snapshot-create 126 ennen-liikaa", suorita=isanta, loki=self.loki)
        self.assertFalse(isanta.ajoi("snapshot"))

    def test_paivaraja_mainin_kautta_myos_valilyonneilla(self):
        isanta = Isanta({"126": ERISTETTY})
        muodot = ("snapshot-create 126 ennen-s%d", "  snapshot-create 126 ennen-s%d", "snapshot-create\t126\tennen-s%d")
        for i in range(vh.MAX_PAIVASSA):
            koodi, _ = self.aja_main(muodot[i % 3] % i, isanta)
            self.assertEqual(koodi, 0)
        koodi, vastaus = self.aja_main(" snapshot-create 126 ennen-liikaa", isanta)
        self.assertEqual(koodi, 1)
        self.assertIn("paivan snapshot-raja", vastaus["virhe"])
        self.assertEqual(sum(1 for k in isanta.kutsut if k[1] == "snapshot"), vh.MAX_PAIVASSA)

    def test_puuttuva_loki_on_nolla_mutta_lukuvirhe_hylataan(self):
        self.assertEqual(vh.paivan_otot(self.loki, self.paiva), 0)
        isanta = Isanta({"126": ERISTETTY})
        with self.assertRaises(vh.Virhe):
            vh.aja("snapshot-create 126 ennen-abc", suorita=isanta, loki=self.hak)   # hakemisto: lukuvirhe
        self.assertFalse(isanta.ajoi("snapshot"))

    def test_kirjoitusvirhe_ei_ole_hiljainen(self):
        with self.assertRaises(vh.Virhe):
            vh.kirjaa(self.hak, "ok", "status 126")

    def test_ilman_lokia_vain_stop_suoritetaan(self):
        for komento in ("start 126", "reboot 126", "set 126 cores 2", "rollback 126 ennen-abc", "clone 126 231"):
            isanta = Isanta({"126": ERISTETTY})
            koodi, vastaus = self.aja_main(komento, isanta, loki=self.hak)
            self.assertEqual((koodi, isanta.kutsut), (1, []), komento)
            self.assertIn("lokivirhe", vastaus)
        isanta = Isanta({"126": ERISTETTY})
        koodi, vastaus = self.aja_main("stop 126", isanta, loki=self.hak)
        self.assertEqual(koodi, 0)
        self.assertTrue(isanta.ajoi("stop", "126"))
        self.assertIn("lokivirhe", vastaus)

    def test_hylkays_ja_karanteeni_nakyvat_lokissa(self):
        self.aja_main("reboot 126", Isanta({"126": EI_ERISTETTY}))
        self.assertIn(" reboot hylky reboot 126 | net-silta ei ole eristetty", self.rivit()[-1])
        self.aja_main("rollback 126 ennen-abc", Isanta({"126": ERISTETTY}, snapshot=EI_ERISTETTY))
        self.assertIn(" rollback ok rollback 126 ennen-abc | net-silta ei ole eristetty", self.rivit()[-1])

    def test_ylipitka_ctid_hylataan_ja_kirjataan(self):
        koodi, _ = self.aja_main("status " + "9" * 5000, Isanta({}))
        self.assertEqual(koodi, 1)
        self.assertIn(" status hylky ", self.rivit()[-1])


class TestVirheellinenTavu(LokiPohja):
    """Kontin tiedostonimi voi tuoda pct:n tulosteeseen tavun, joka ei ole UTF-8:aa."""

    def test_clone_saa_karanteenin_ja_lokirivin(self):
        self.vale_pct("echo '%s'" % LVS_OK.strip(), nimi="lvs")
        self.vale_pct("""cd '%s'; echo "$@" >> kutsut
case "$1 $2" in
  "config 230") [ -e klooni ] || exit 2; printf 'net0: bridge=vmbr0\\nonboot: 1\\nunprivileged: 1\\n';;
  config*) exit 2;;
  clone*) touch klooni; printf 'varoitus \\377\\n';;
esac""" % self.hak)
        koodi, vastaus = self.aja_main("clone 126 230", None)
        self.assertEqual(koodi, 1)
        self.assertIn("onboot=0 pakotettu", vastaus["virhe"])
        with open(os.path.join(self.hak, "kutsut")) as f:
            self.assertIn("set 230 --onboot 0\n", f.readlines())
        self.assertIn(" clone hylky ", self.rivit()[-1])


class TestExecTuloste(LokiPohja):
    """exec palauttaa komennon tulosteen rajattuna. Vale-pct on oikea ohjelma PATHissa, ja ajaja on oletusajaja."""

    def test_tuloste_ja_kiintea_argv_palautuvat(self):
        self.vale_pct('echo "$@"; echo toinen rivi')
        tulos = vh.aja("exec 126 uptime", loki=self.loki)
        self.assertEqual(tulos, {"ok": True, "exec": "uptime", "ctid": 126,
                                 "tuloste": "exec 126 -- uptime\ntoinen rivi\n", "katkaistu": False})

    def test_raja_on_tarkka_ja_katkaisu_kerrotaan(self):
        for maara, katkaistu in ((vh.EXEC_TULOSTE_MAX, False), (vh.EXEC_TULOSTE_MAX + 1, True)):
            self.vale_pct("head -c %d /dev/zero | tr '\\0' a" % maara)
            tulos = vh.aja("exec 126 levy", loki=self.loki)
            self.assertEqual(tulos["tuloste"], "a" * vh.EXEC_TULOSTE_MAX)
            self.assertIs(tulos["katkaistu"], katkaistu)

    def test_monitavuinen_pitka_tuloste_katkeaa(self):
        self.vale_pct("yes '\u20ac\U0001f600' | head -n 20000")
        tulos = vh.aja("exec 126 levy", loki=self.loki)
        self.assertEqual(len(tulos["tuloste"]), vh.EXEC_TULOSTE_MAX)
        self.assertTrue(tulos["katkaistu"])

    def test_valtava_tuloste_ei_kerry_isannan_muistiin(self):
        self.vale_pct("head -c 20000000 /dev/zero")
        r = vh._suorita(["pct"], raja=100, timeout=60)
        self.assertEqual((r.returncode, len(r.stdout)), (0, 401))

    def test_ohjausmerkit_korvataan_rivinvaihdot_sailyvat(self):
        # ESC, BEL, CR, DEL, C1 (U+009B), suunnanvaihto (U+202E), rivinerotin (U+2028) ja virheellinen UTF-8.
        self.vale_pct(r"printf 'a\033[31mb\007c\rd\177e\302\233f\342\200\256g\342\200\250h\n\303\244\377\n'")
        tulos = vh.aja("exec 126 muisti", loki=self.loki)
        self.assertEqual(tulos["tuloste"], "a?[31mb?c?d?e?f?g?h\n\u00e4\ufffd\n")

    def test_epaonnistunut_komento_on_virhe_ja_tuloste_vain_vastauksessa(self):
        self.vale_pct("echo salainen-ulos; echo salainen-virhe >&2; exit 3")
        with self.assertRaisesRegex(vh.Virhe, "paluukoodi 3"):
            vh.aja("exec 126 uptime", loki=self.loki)
        koodi, vastaus = self.aja_main("exec 126 uptime", None)
        self.assertEqual((koodi, vastaus["ok"]), (1, False))
        self.assertEqual(vastaus["tuloste"], "salainen-ulos\nsalainen-virhe\n")
        self.assertNotIn("salainen", vastaus["virhe"] + "\n".join(self.rivit()))
        self.assertIn(" exec hylky exec 126 uptime | exec uptime epaonnistui", self.rivit()[-1])

    def test_onnistuneen_tuloste_ei_paady_lokiin(self):
        self.vale_pct("echo salainen-ulos")
        koodi, vastaus = self.aja_main("exec 126 uptime", None)
        self.assertEqual((koodi, vastaus.get("tuloste")), (0, "salainen-ulos\n"))
        self.assertEqual([r.split(" ", 2)[2] for r in self.rivit()],
                         ["exec alku exec 126 uptime", "exec ok exec 126 uptime"])

    def test_aikakatkaisu_lopettaa_komennon(self):
        self.vale_pct("echo alku; exec sleep 30")
        alku = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            vh._suorita(["pct"], raja=100, timeout=0.5)
        self.assertLess(time.monotonic() - alku, 10)

    def test_kielletty_kontti_ei_aja_mitaan(self):
        merkki = os.path.join(self.hak, "ajettu")
        self.vale_pct("touch '%s'" % merkki)
        for komento in ("exec 123 uptime", "exec 211 uptime", "exec 126 uptime -s"):
            with self.assertRaises(vh.Virhe):
                vh.aja(komento, loki=self.loki)
        self.assertFalse(os.path.exists(merkki))


if __name__ == "__main__":
    unittest.main()
