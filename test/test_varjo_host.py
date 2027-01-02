"""Yksikkotestit Varjon host-dispatcherille (isanta/varjo_host.py, osa 1).

Painopiste: rajan pakotus -- CTID-validointi, turvaportti (eristys), set-sallilista, clone-rajat.
"""
import unittest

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

    def __call__(self, args, capture_output=True, text=True, timeout=None):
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

    def test_hylkaa_vahvistamattomat_labrasillat(self):
        # C-loydos: vmbr5/6/7 eivat ole sallittujen joukossa ennen uplink-vahvistusta
        for silta in ("vmbr5", "vmbr6", "vmbr7"):
            with self.assertRaises(vh.PorttiVirhe):
                vh.turvaportti("net0: name=eth0,bridge=%s\nunprivileged: 1\n" % silta)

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


if __name__ == "__main__":
    unittest.main()
