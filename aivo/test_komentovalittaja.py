"""Komentovalittajan testit korvikkeella: kayttajanvaihto ja ryhman lopetus injektoidaan, joten testit ajetaan ilman roottia.

Kaynnistaja-korvike ajaa komennon testin omana kayttajana (ilman user/group-lippuja), mutta valittajan antamat liput
(start_new_session, putket) kulkevat sellaisinaan. Ryhman lopetus kulkee oikeaan os.killpg-kutsuun, ja kutsut kirjataan.
Oikea kayttajanvaihto (harjoitus, CAP_SETUID) todennetaan ajokontin kayttoonotossa.
"""
import hashlib
import http.client
import io
import json
import os
import signal
import subprocess
import tempfile
import threading
import time
import unittest

from aivo import komentovalittaja as kv

AVAIN = "K" * 20 + "m" * 12 + "7" * 4
TUNNISTE = "nollaus_" + "a1" * 16
TUNNISTE2 = "nollaus_" + "b2" * 16


def kirjoita(polku, sisalto, oikeudet=0o600):
    fd = os.open(polku, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, oikeudet)
    with os.fdopen(fd, "w") as f:
        f.write(sisalto)
    os.chmod(polku, oikeudet)


def prosessi_elossa(pid):
    """True, jos prosessi on elossa eika zombi (Linuxissa /proc, muualla os.kill)."""
    stat_polku = "/proc/%d/stat" % pid
    if os.path.isdir("/proc/self"):
        try:
            with open(stat_polku) as f:
                return f.read().rsplit(")", 1)[1].split()[0] not in ("Z", "X")
        except OSError:  # prosessi poistui kesken luvun (FileNotFoundError tai ProcessLookupError)
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class Pohja(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.hak = self.tmp.name
        self.nollaus = os.path.join(self.hak, "nollaustunniste")
        self.tila = os.path.join(self.hak, "tila")
        os.mkdir(self.tila, 0o700)
        kirjoita(self.nollaus, TUNNISTE + "\n")
        self.kaynnistykset = []
        self.lopetukset = []
        self.loki = io.StringIO()

        def kaynnista(argv, **liput):  # korvike: ei kayttajanvaihtoa
            self.kaynnistykset.append((argv, liput))
            return subprocess.Popen(argv, cwd=self.hak, env=kv.ymparisto(self.hak, "testi"), **liput)

        def lopeta(pgid, signaali):
            self.lopetukset.append((pgid, signaali))
            kv.lopeta_ryhma(pgid, signaali)

        self.v = kv.Valittaja(AVAIN, kaynnista, self.nollaus, self.tila, lopeta=lopeta, loki=self.loki)

    def tearDown(self):
        self.tmp.cleanup()


class TestKomento(Pohja):
    def test_onnistunut_komento(self):
        self.v.aloita({})
        vastaus = self.v.komento({"komento": "echo hei; echo virhe >&2; exit 3", "aikaraja_s": 10})
        odotettu = b"hei\nvirhe\n"
        self.assertEqual(vastaus["paluukoodi"], 3)
        self.assertEqual(vastaus["tuloste"], odotettu.decode())
        self.assertEqual(vastaus["tavuja"], len(odotettu))
        self.assertEqual(vastaus["sha256"], hashlib.sha256(odotettu).hexdigest())
        self.assertFalse(vastaus["katkaistu"])
        self.assertFalse(vastaus["aikaraja_ylittyi"])
        self.assertIsInstance(vastaus["kesto_ms"], int)
        argv, liput = self.kaynnistykset[0]
        self.assertEqual(argv[:-1], list(kv.KUORI))
        self.assertTrue(liput["start_new_session"])  # oma istunto ja prosessiryhma
        self.assertEqual(liput["stdin"], subprocess.DEVNULL)

    def test_aikaraja_lopettaa_ryhman(self):
        self.v.aloita({})
        alku = time.monotonic()
        vastaus = self.v.komento({"komento": "sleep 30 & echo $!; sleep 30", "aikaraja_s": 1})
        self.assertLess(time.monotonic() - alku, 10)
        self.assertTrue(vastaus["aikaraja_ylittyi"])
        self.assertEqual(vastaus["paluukoodi"], -signal.SIGKILL)
        johtaja = self.kaynnistykset[0]
        tausta = int(vastaus["tuloste"].split()[0])
        self.assertIn(signal.SIGKILL, [s for _, s in self.lopetukset])
        pgidt = {p for p, _ in self.lopetukset}
        self.assertEqual(len(pgidt), 1)
        # Taustaprosessi kuului samaan ryhmaan, joten se on lopetettu.
        for _ in range(50):
            if not prosessi_elossa(tausta):
                break
            time.sleep(0.05)
        self.assertFalse(prosessi_elossa(tausta))
        self.assertTrue(johtaja)

    def test_taustaprosessi_lopetetaan_normaalin_paattymisen_jalkeen(self):
        self.v.aloita({})
        alku = time.monotonic()
        vastaus = self.v.komento({"komento": "sleep 30 & echo $!", "aikaraja_s": 20})
        self.assertLess(time.monotonic() - alku, 10)
        self.assertEqual(vastaus["paluukoodi"], 0)
        self.assertFalse(vastaus["aikaraja_ylittyi"])
        tausta = int(vastaus["tuloste"].split()[0])
        for _ in range(50):
            if not prosessi_elossa(tausta):
                break
            time.sleep(0.05)
        self.assertFalse(prosessi_elossa(tausta))

    def test_liian_suuri_tuloste_katkaistaan(self):
        self.v.aloita({})
        n = kv.TULOSTE_MAX_TAVUA + 300000
        vastaus = self.v.komento({"komento": "head -c %d /dev/zero | tr '\\0' x; echo LOPPU" % n, "aikaraja_s": 20})
        raaka = b"x" * n + b"LOPPU\n"
        self.assertEqual(vastaus["paluukoodi"], 0)
        self.assertTrue(vastaus["katkaistu"])
        self.assertEqual(vastaus["tavuja"], len(raaka))
        self.assertEqual(vastaus["sha256"], hashlib.sha256(raaka).hexdigest())
        alku_max = kv.TULOSTE_MAX_TAVUA - kv.TULOSTE_MAX_TAVUA // 4
        hanta_max = kv.TULOSTE_MAX_TAVUA // 4
        self.assertEqual(len(vastaus["tuloste"]), alku_max - 2)  # JSON-lainausmerkit mahtuvat rajaan
        self.assertTrue(vastaus["tuloste_loppu"].endswith("xLOPPU\n"))  # loppu (esim. virherivi) sailyy
        self.assertEqual(len(vastaus["tuloste_loppu"]), hanta_max - 3)  # lainausmerkit ja rivinvaihdon koodaus (\\n)
        self.assertEqual(vastaus["ohitettu_tavuja"], len(raaka) - alku_max - hanta_max)
        data = json.dumps(vastaus, ensure_ascii=False).encode("utf-8")
        self.assertLessEqual(len(data), kv.TULOSTE_MAX_TAVUA + kv.KEHYS_MAX_TAVUA)

    def test_koodaus_ei_kasvata_vastausta_yli_rajan(self):
        # NUL-tavut koodautuvat JSONissa kuusimerkkisiksi (\\u0000): raja pitaa silti.
        self.v.aloita({})
        vastaus = self.v.komento({"komento": "head -c 2000000 /dev/zero", "aikaraja_s": 20})
        data = json.dumps(vastaus, ensure_ascii=False).encode("utf-8")
        self.assertLessEqual(len(data), kv.TULOSTE_MAX_TAVUA + kv.KEHYS_MAX_TAVUA)
        self.assertTrue(vastaus["katkaistu"])
        self.assertEqual(vastaus["tavuja"], 2000000)
        # Tuloste ei tyhjene: alusta mahtuu noin 3/4 MiB / 6 tavua merkkia.
        self.assertGreater(len(vastaus["tuloste"]), 100000)
        self.assertGreater(len(vastaus["tuloste_loppu"]), 30000)

    def test_rajaus_ohjaus_ja_korvausmerkit(self):
        for raaka in (b"\xff" * 400000, b"a\x00" * 300000, "\u00e4".encode() * 300000):
            teksti, katkaistu = kv.rajaa_tuloste(raaka, 100000)
            self.assertTrue(katkaistu)
            koko = len(json.dumps(teksti, ensure_ascii=False).encode("utf-8"))
            self.assertLessEqual(koko, 100000)
            self.assertGreater(koko, 100000 - 8)  # pisin mahtuva osa, ei tyhja
        teksti, katkaistu = kv.rajaa_tuloste(b"abc", 100)
        self.assertEqual((teksti, katkaistu), ("abc", False))
        teksti, _ = kv.rajaa_tuloste(b"alku" + b"x" * 200, 50, lopusta=True)
        self.assertEqual(teksti, "x" * 48)

    def test_zombiryhman_eperm_ohitetaan(self):
        # macOS: killpg antaa EPERM, kun ryhmassa on vain korjaamaton johtaja. Johtaja korjataan ja yritetaan uudelleen.
        kutsut = []

        def eka_eperm(pgid, signaali):
            kutsut.append(pgid)
            if len(kutsut) == 1:
                raise PermissionError(1, "zombi")
            kv.lopeta_ryhma(pgid, signaali)
        self.v.lopeta = eka_eperm
        self.v.aloita({})
        vastaus = self.v.komento({"komento": "echo ok", "aikaraja_s": 10})
        self.assertEqual((vastaus["paluukoodi"], vastaus["tuloste"]), (0, "ok\n"))
        self.assertEqual(len(kutsut), 2)
        self.assertEqual(self.v.komento({"komento": "true", "aikaraja_s": 5})["paluukoodi"], 0)  # ei rikki-tilaa

    def test_lopetuksen_virhe_ei_jaa_hiljaiseksi(self):
        def ei_oikeutta(pgid, signaali):
            self.lopetukset.append((pgid, signaali))
            raise PermissionError(1, "ei oikeutta")
        self.v.lopeta = ei_oikeutta
        self.v.aloita({})
        with self.assertRaises(kv.Virhe) as cm:
            self.v.komento({"komento": "sleep 30", "aikaraja_s": 1})
        self.assertEqual(cm.exception.koodi, "lopetus_epaonnistui")
        self.assertTrue(self.lopetukset)
        # Valittaja ei aja uusia komentoja, koska ryhman prosesseja voi olla elossa.
        with self.assertRaises(kv.Virhe) as cm:
            self.v.komento({"komento": "true", "aikaraja_s": 5})
        self.assertEqual((cm.exception.koodi, cm.exception.http_tila), ("lopetus_epaonnistui", 503))
        self.assertEqual(len(self.kaynnistykset), 1)

    def test_syotteen_rajat(self):
        self.v.aloita({})
        for pyynto, koodi in (
            ({"komento": "", "aikaraja_s": 5}, "komento_puuttuu"),
            ({"komento": "x" * (kv.KOMENTO_MAX_MERKKIA + 1), "aikaraja_s": 5}, "komento_liian_pitka"),
            ({"komento": "echo\x00", "aikaraja_s": 5}, "komento_ei_kelpaa"),
            ({"komento": "true", "aikaraja_s": 0}, "aikaraja_ei_kelpaa"),
            ({"komento": "true", "aikaraja_s": 601}, "aikaraja_ei_kelpaa"),
            ({"komento": "true", "aikaraja_s": True}, "aikaraja_ei_kelpaa"),
            ({"komento": "true", "aikaraja_s": 1.5}, "aikaraja_ei_kelpaa"),
        ):
            with self.assertRaises(kv.Virhe) as cm:
                self.v.komento(pyynto)
            self.assertEqual(cm.exception.koodi, koodi)
        self.assertEqual(self.kaynnistykset, [])

    def test_konstruktori_voi_vain_pienentaa_rajoja(self):
        v = kv.Valittaja(AVAIN, None, self.nollaus, self.tila, tuloste_max=10 ** 9, aikaraja_max=10 ** 6)
        self.assertEqual(v.tuloste_max, kv.TULOSTE_MAX_TAVUA)
        self.assertEqual(v.aikaraja_max, kv.AIKARAJA_MAX_S)


class TestNollaus(Pohja):
    def test_komento_vaatii_istunnon(self):
        with self.assertRaises(kv.Virhe) as cm:
            self.v.komento({"komento": "true", "aikaraja_s": 5})
        self.assertEqual(cm.exception.koodi, "ei_istuntoa")
        self.assertEqual(self.kaynnistykset, [])

    def test_kaytetty_tunniste_hylataan_valittajassa(self):
        self.assertEqual(self.v.aloita({}), {"nollaustunniste": TUNNISTE})
        with self.assertRaises(kv.Virhe) as cm:
            self.v.aloita({})
        self.assertEqual(cm.exception.koodi, "tunniste_kaytetty")
        # Uudelleenkaynnistetty valittaja (sama tila, ei nollausta) ei myoskaan hyvaksy.
        uusi = kv.Valittaja(AVAIN, None, self.nollaus, self.tila, loki=self.loki)
        with self.assertRaises(kv.Virhe) as cm:
            uusi.aloita({})
        self.assertEqual(cm.exception.koodi, "tunniste_kaytetty")
        # Merkinta on tiiviste, ei tunniste itse.
        with open(os.path.join(self.tila, kv.KAYTETTY_NIMI)) as f:
            self.assertNotIn(TUNNISTE, f.read())

    def test_uusi_tunniste_avaa_uuden_istunnon_ja_vanha_sulkeutuu(self):
        self.v.aloita({})
        kirjoita(self.nollaus, TUNNISTE2 + "\n")  # nollausskripti kirjoitti uuden tunnisteen
        with self.assertRaises(kv.Virhe) as cm:
            self.v.komento({"komento": "true", "aikaraja_s": 5})
        self.assertEqual(cm.exception.koodi, "ei_istuntoa")
        self.assertEqual(self.v.aloita({}), {"nollaustunniste": TUNNISTE2})
        self.assertEqual(self.v.komento({"komento": "true", "aikaraja_s": 5})["paluukoodi"], 0)

    def test_puuttuva_tai_kelvoton_tunniste(self):
        os.unlink(self.nollaus)
        with self.assertRaises(kv.Virhe) as cm:
            self.v.aloita({})
        self.assertEqual(cm.exception.koodi, "nollaus_puuttuu")
        kirjoita(self.nollaus, "lyhyt\n")
        with self.assertRaises(kv.Virhe) as cm:
            self.v.aloita({})
        self.assertEqual(cm.exception.koodi, "nollaus_ei_kelpaa")
        kirjoita(self.nollaus, TUNNISTE + "\n", 0o644)  # liian vapaat oikeudet
        with self.assertRaises(kv.Virhe) as cm:
            self.v.aloita({})
        self.assertEqual(cm.exception.koodi, "nollaus_ei_kelpaa")

    def test_tunniste_ei_hyvaksy_lopun_rivinvaihtoa(self):
        kirja = kv.Nollauskirjanpito(self.nollaus, os.path.join(self.hak, "kaytetyt"))
        with self.assertRaises(kv.Virhe) as cm:
            kirja.hyvaksy(TUNNISTE + "\n")
        self.assertEqual(cm.exception.koodi, "tunniste_ei_kelpaa")

    def test_kirjanpito_kontissa_122(self):
        oma = os.path.join(self.hak, "oma")
        kaytetyt = os.path.join(self.hak, "kaytetyt")
        kirjoita(oma, TUNNISTE + "\n")
        kirja = kv.Nollauskirjanpito(oma, kaytetyt)
        with self.assertRaises(kv.Virhe) as cm:
            kirja.hyvaksy(TUNNISTE2)
        self.assertEqual(cm.exception.koodi, "tunniste_ei_tasmaa")
        self.assertTrue(kirja.hyvaksy(TUNNISTE))
        with self.assertRaises(kv.Virhe) as cm:
            kirja.hyvaksy(TUNNISTE)  # sama kayttamaton tunniste vain kerran
        self.assertEqual(cm.exception.koodi, "tunniste_kaytetty")
        self.assertEqual(os.stat(kaytetyt).st_mode & 0o777, 0o600)


STATUS_OK = "Uid:\t1001\t1001\t1001\t1001\nCapInh:\t0000000000000000\nCapPrm:\t0000000000000000\n" \
    "CapEff:\t0000000000000000\nCapBnd:\t000001ffffffffff\nCapAmb:\t0000000000000000\nNoNewPrivs:\t1\n"


class TestKyvyt(unittest.TestCase):
    def test_setpriv_pudottaa_kyvyt(self):
        argv = kv.setpriv_argv(1001, 1002)
        for lippu in ("--reuid=1001", "--regid=1002", "--clear-groups", "--inh-caps=-all", "--ambient-caps=-all",
                      "--no-new-privs"):
            self.assertIn(lippu, argv)
        self.assertEqual(argv[-1], "--")

    def test_tarkista_kyvyt(self):
        self.assertTrue(kv.tarkista_kyvyt(STATUS_OK, 1001))
        for vaara in (STATUS_OK.replace("CapAmb:\t0000000000000000", "CapAmb:\t00000000000000c0"),
                      STATUS_OK.replace("CapEff:\t0000000000000000", "CapEff:\t0000000000000020"),
                      STATUS_OK.replace("NoNewPrivs:\t1", "NoNewPrivs:\t0"),
                      STATUS_OK.replace("Uid:\t1001\t1001\t1001\t1001", "Uid:\t1001\t0\t0\t0"),
                      STATUS_OK.replace("CapPrm:\t0000000000000000\n", "")):
            with self.assertRaises(ValueError):
                kv.tarkista_kyvyt(vaara, 1001)
        with self.assertRaises(ValueError):
            kv.tarkista_kyvyt(STATUS_OK, 1002)
        gid_ok = STATUS_OK + "Gid:\t1001\t1001\t1001\t1001\nGroups:\t\n"
        self.assertTrue(kv.tarkista_kyvyt(gid_ok, 1001, 1001))
        with self.assertRaises(ValueError):
            kv.tarkista_kyvyt(gid_ok, 1001, 1002)
        with self.assertRaises(ValueError):
            kv.tarkista_kyvyt(gid_ok.replace("Groups:\t", "Groups:\t27"), 1001, 1001)

    @unittest.skipUnless(os.path.exists(kv.SETPRIV) and os.path.isdir("/proc/self"), "vaatii setprivin ja /procin")
    @unittest.skipIf(os.geteuid() == 0, "rootilla execve antaa taydet kyvyt ilman uid-vaihtoa")
    def test_oikea_setpriv_ilman_kayttajanvaihtoa(self):
        # Kayttajanvaihto vaatii kyvyt; muut setprivin liput todennetaan oikealla ohjelmalla omana kayttajana.
        argv = [a for a in kv.setpriv_argv(0, 0) if not a.startswith(("--reuid", "--regid", "--clear-groups"))]
        tulos = subprocess.run(argv + ["/bin/cat", "/proc/self/status"], stdout=subprocess.PIPE, check=True)
        self.assertTrue(kv.tarkista_kyvyt(tulos.stdout.decode(), os.getuid()))


class TestTiedostot(unittest.TestCase):
    def test_avain_vaatii_0600(self):
        with tempfile.TemporaryDirectory() as hak:
            polku = os.path.join(hak, "avain")
            kirjoita(polku, AVAIN + "\n", 0o640)
            with self.assertRaises(ValueError):
                kv.lue_avain(polku)
            os.chmod(polku, 0o600)
            self.assertEqual(kv.lue_avain(polku), AVAIN)
            linkki = os.path.join(hak, "linkki")
            os.symlink(polku, linkki)
            with self.assertRaises(OSError):
                kv.lue_avain(linkki)

    def test_kayttajaksi_ei_kelpaa_oma_eika_root(self):
        import pwd
        oma = pwd.getpwuid(os.geteuid()).pw_name
        with self.assertRaises(ValueError):
            kv.tee_kaynnistaja(oma)
        with self.assertRaises(ValueError):
            kv.tee_kaynnistaja(pwd.getpwuid(0).pw_name)

    def test_kuunteluosoite_ei_jokeria(self):
        for arvo in ("0.0.0.0:8890", "[::]:8890", "kone:8890", ""):
            with self.assertRaises(ValueError):
                kv.kuunteluosoite(arvo)


class TestHttp(Pohja):
    def setUp(self):
        super().setUp()
        self.palvelin = kv.Palvelin(("127.0.0.1", 0), kv.tee_kasittelija(self.v), {"127.0.0.1"}, kirjaa=self.v.kirjaa)
        self.saie = threading.Thread(target=self.palvelin.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.saie.start()

    def tearDown(self):
        self.palvelin.shutdown()
        self.palvelin.server_close()
        super().tearDown()

    def kutsu(self, polku, runko, avain=AVAIN):
        yhteys = http.client.HTTPConnection("127.0.0.1", self.palvelin.server_address[1], timeout=30)
        data = json.dumps(runko).encode()
        yhteys.request("POST", polku, body=data, headers={"Authorization": "Bearer " + avain,
                                                          "Content-Type": "application/json"})
        vastaus = yhteys.getresponse()
        tulos = (vastaus.status, json.loads(vastaus.read().decode("utf-8")))
        yhteys.close()
        return tulos

    def test_vaara_tunnus_hylataan(self):
        tila, runko = self.kutsu("/aloita", {}, avain="V" * 36)
        self.assertEqual((tila, runko), (401, {"virhe": "tunnistus"}))
        tila, runko = self.kutsu("/komento", {"komento": "echo x", "aikaraja_s": 5}, avain="")
        self.assertEqual(tila, 401)
        self.assertEqual(self.kaynnistykset, [])
        # Tunnistusta ei kuluteta: oikealla avaimella istunto aukeaa yha.
        self.assertEqual(self.kutsu("/aloita", {})[0], 200)

    def test_koko_kulku_ja_loki(self):
        tila, runko = self.kutsu("/aloita", {})
        self.assertEqual((tila, runko), (200, {"nollaustunniste": TUNNISTE}))
        tila, runko = self.kutsu("/komento", {"komento": "echo salainen_sisalto", "aikaraja_s": 5})
        self.assertEqual(tila, 200)
        self.assertEqual(runko["tuloste"], "salainen_sisalto\n")
        self.assertEqual(self.kutsu("/aloita", {}), (409, {"virhe": "tunniste_kaytetty"}))
        loki = self.loki.getvalue()
        self.assertNotIn("salainen_sisalto", loki)  # ei komentoa eika tulostetta lokiin
        rivit = [json.loads(r) for r in loki.splitlines()]
        self.assertEqual([r["toiminto"] for r in rivit], ["aloita", "komento", "aloita"])
        self.assertEqual(rivit[1]["paluukoodi"], 0)

    def test_tuntematon_polku_ja_metodi(self):
        self.assertEqual(self.kutsu("/muu", {})[0], 404)
        yhteys = http.client.HTTPConnection("127.0.0.1", self.palvelin.server_address[1], timeout=10)
        yhteys.request("GET", "/komento")
        self.assertEqual(yhteys.getresponse().status, 405)
        yhteys.close()


if __name__ == "__main__":
    unittest.main()
