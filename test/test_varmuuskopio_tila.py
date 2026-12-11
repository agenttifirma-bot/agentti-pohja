"""Yon varmuuskopion tila: isannan kirjoitus (isanta/varmuuskopio_tila.py) ja raportin luku (agentti/varmuuskopio_raportti.py)."""
import contextlib
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agentti import varmuuskopio_raportti as raportti
from isanta import varmuuskopio_tila as isanta

NYT = time.mktime((2026, 12, 7, 4, 50, 0, 0, 0, -1))
YO = "2026_12_07-02_30_01"
EILEN = "2026_12_06-02_30_01"


class Suorita:
    """Vale-subprocess: pgrep, rclone lsjson ja pct push."""
    def __init__(self, eta=(), rclone_rc=0, kaynnissa=False, push_rc=0, rclone_ulos=None):
        self.eta, self.rclone_rc, self.kaynnissa, self.push_rc, self.ulos = eta, rclone_rc, kaynnissa, push_rc, rclone_ulos
        self.kutsut, self.viety = [], None

    def __call__(self, k, **kw):
        self.kutsut.append(k)
        rc, ulos = 0, ""
        if k[0] == "pgrep":
            rc = 0 if self.kaynnissa else 1
        elif k[0] == "rclone":
            rc = self.rclone_rc
            ulos = json.dumps([{"Name": n, "Size": s} for n, s in self.eta]) if self.ulos is None else self.ulos
        elif k[0] == "pct":
            self.viety, rc = json.loads(Path(k[3]).read_text()), self.push_rc
        return subprocess.CompletedProcess(k, rc, ulos, "SALAISUUS 192.0.2.1")


class IsantaTesti(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.levy, self.pve = Path(tmp.name) / "levy", Path(tmp.name) / "pve"
        (self.levy / "dump").mkdir(parents=True)
        (self.pve / "lxc").mkdir(parents=True)
        (self.pve / "qemu-server").mkdir()
        for ct in (110, 111):
            (self.pve / "lxc" / ("%d.conf" % ct)).write_text("")
        (self.pve / "qemu-server" / "200.conf").write_text("")

    def arkisto(self, ct, aika=YO, paate="tar.zst", laji="lxc", sisalto=b"x" * 7):
        n = "vzdump-%s-%d-%s.%s" % (laji, ct, aika, paate)
        (self.levy / "dump" / n).write_bytes(sisalto)
        return n, len(sisalto)

    def kaikki(self):
        return [self.arkisto(110), self.arkisto(111), self.arkisto(200, paate="vma.zst", laji="qemu")]

    def keraa(self, s, kaytto=58):
        return isanta.keraa(levy=self.levy, pve=self.pve, nyt=NYT, suorita=s, kaytto=lambda _: kaytto)

    def test_kaikki_onnistui(self):
        t = self.keraa(Suorita(self.kaikki()))
        self.assertEqual((t["kontteja"], t["onnistuneet"], t["epaonnistuneet"]), (3, 3, []))
        self.assertEqual(t["drive"], {"tulos": "ok", "siirretty": 3, "puuttuvat": []})
        self.assertEqual(t["levy_prosentti"], 58)

    def test_eilinen_loki_keskenerainen_ja_tyhja_eivat_kelpaa(self):
        a = self.arkisto(200, paate="vma.zst", laji="qemu")
        self.arkisto(110, aika=EILEN)
        self.arkisto(110, paate="log")
        self.arkisto(111, paate="tar.dat")
        self.arkisto(111, sisalto=b"")
        self.assertEqual(self.keraa(Suorita([a]))["epaonnistuneet"], [110, 111])

    def test_yon_raja(self):
        self.arkisto(110, aika="2026_12_06-10_00_00")  # eilen kasin otettu
        self.arkisto(111, aika="2026_12_07-02_00_00")
        self.arkisto(200, aika="2026_12_07-05_00_00", paate="vma.zst", laji="qemu")  # tulevaisuudessa
        self.assertEqual(self.keraa(Suorita())["epaonnistuneet"], [110, 200])
        self.assertEqual(isanta.yon_alku(NYT - 4 * 3600), NYT - 4 * 3600 - 22 * 3600 - 50 * 60)  # klo 0.50 -> eilen 2.00

    def test_dump_hakemisto_puuttuu(self):
        (self.levy / "dump").rmdir()
        self.assertEqual(self.keraa(Suorita())["epaonnistuneet"], [110, 111, 200])

    def test_rclone_aikakatkaisu(self):
        self.kaikki()
        t = self.keraa(mock.Mock(side_effect=subprocess.TimeoutExpired("rclone", 1)))
        self.assertEqual(t["drive"]["tulos"], "ei tietoa")

    def test_poistetun_kontin_arkisto_ei_laske(self):
        self.arkisto(999)
        self.assertEqual(self.keraa(Suorita())["onnistuneet"], 0)

    def test_drive_puuttuva_ja_vaarankokoinen(self):
        a, b, _ = self.kaikki()
        d = self.keraa(Suorita([a, (b[0], b[1] + 1)]))["drive"]
        self.assertEqual(d, {"tulos": "puutteita", "siirretty": 1, "puuttuvat": [111, 200]})

    def test_drive_kesken_kun_rclone_kay(self):
        a = self.kaikki()
        s = Suorita(a[:1], kaynnissa=True)
        self.assertEqual(self.keraa(s)["drive"]["tulos"], "kesken")
        self.assertEqual([k[0] for k in s.kutsut], ["pgrep", "rclone"])  # oma listaus ei nay siirtona

    def test_drive_virhe_on_ei_tietoa(self):
        self.kaikki()
        for s in (Suorita(rclone_rc=1), Suorita(rclone_ulos="roskaa"), Suorita(rclone_ulos="[1]")):
            t = self.keraa(s)
            self.assertEqual(t["drive"]["tulos"], "ei tietoa")
            self.assertNotIn("SALAISUUS", json.dumps(t))

    def test_levy_irti(self):
        with mock.patch("os.path.ismount", return_value=False):
            self.assertIsNone(isanta.levyn_kaytto(self.levy))

    def test_levyn_kaytto_kuten_df(self):
        with mock.patch("os.path.ismount", return_value=True), \
                mock.patch("os.statvfs", return_value=mock.Mock(f_blocks=100, f_bfree=40, f_bavail=20)):
            self.assertEqual(isanta.levyn_kaytto("x"), 75)

    def aja_main(self, argv, s):
        ulos, virhe = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(ulos), contextlib.redirect_stderr(virhe):
            rc = isanta.main(argv, levy=self.levy, pve=self.pve, nyt=NYT, suorita=s, kaytto=lambda _: 58)
        return rc, ulos.getvalue(), virhe.getvalue()

    def test_main_vie_tilan_jonka_raportti_lukee(self):
        s = Suorita(self.kaikki())
        self.assertEqual(self.aja_main([], s)[0], 0)
        self.assertEqual(s.kutsut[-1][:3] + s.kutsut[-1][4:], ["pct", "push", "115", isanta.KOHDE, "--perms", "0644"])
        self.assertEqual(Path(isanta.KOHDE).name, raportti.LAHDE)
        p = self.levy / "t.json"
        p.write_text(json.dumps(s.viety))
        self.assertEqual(raportti.raportti(p, NYT + 600)["tila"], "ok")

    def test_main_kuiva_ei_vie(self):
        s = Suorita(self.kaikki())
        rc, ulos, _ = self.aja_main(["--kuiva"], s)
        self.assertEqual((rc, json.loads(ulos)["onnistuneet"], s.viety), (0, 3, None))

    def test_main_pushvirhe_ja_tyhja_konttilista(self):
        rc, _, virhe = self.aja_main([], Suorita(self.kaikki(), push_rc=1))
        self.assertEqual(rc, 1)
        self.assertNotIn("SALAISUUS", virhe)
        for p in self.pve.glob("*/*.conf"):
            p.unlink()
        s = Suorita()
        self.assertEqual(self.aja_main([], s)[0], 1)
        self.assertIsNone(s.viety)


class RaporttiTesti(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t = Path(tmp.name)

    def tila(self, **muutos):
        d = {"versio": 1, "aika": int(NYT), "kontteja": 16, "onnistuneet": 16, "epaonnistuneet": [],
             "drive": {"tulos": "ok", "siirretty": 16, "puuttuvat": []}, "levy_prosentti": 58}
        d.update(muutos)
        return d

    def raportti(self, data, nyt=NYT):
        p = self.t / raportti.LAHDE
        p.write_text(data if isinstance(data, str) else json.dumps(data))
        return raportti.raportti(p, nyt)

    def test_onnistunut(self):
        r = self.raportti(self.tila())
        self.assertEqual(r["tila"], "ok")
        self.assertEqual(r["yhteenveto"], "Varmuuskopio: OK, vzdump 16/16, Drive ok 16/16, levy 58 % (tarkistettu 2026-12-07 04:50)")
        self.assertEqual((r["tarkistettu"], r["voimassa_asti"]), ("2026-12-07 04:50", "2026-12-08 10:50"))

    def test_osittain_epaonnistunut(self):
        r = self.raportti(self.tila(onnistuneet=15, epaonnistuneet=[115],
                                    drive={"tulos": "puutteita", "siirretty": 14, "puuttuvat": [113]}))
        self.assertEqual(r["tila"], "virhe")
        self.assertIn("vzdump 15/16 (puuttuu: CT115), Drive puutteita 14/15 (puuttuu: CT113)", r["yhteenveto"])

    def test_pelkka_vzdump_tai_pelkka_drive_virhe(self):
        self.assertEqual(self.raportti(self.tila(onnistuneet=15, epaonnistuneet=[115],
                                                 drive={"tulos": "ok", "siirretty": 15, "puuttuvat": []}))["tila"], "virhe")
        self.assertEqual(self.raportti(self.tila(drive={"tulos": "puutteita", "siirretty": 15, "puuttuvat": [113]}))["tila"], "virhe")

    def test_puuttuva(self):
        r = raportti.raportti(self.t / "ei-ole.json", NYT)
        self.assertEqual(r, {"tila": "ei tietoa", "yhteenveto": "Varmuuskopio: EI TIETOA (tilatiedosto puuttuu)"})

    def test_ikaraja_30_h(self):
        self.assertEqual(self.raportti(self.tila(), NYT + 30 * 3600)["tila"], "ok")
        r = self.raportti(self.tila(), NYT + 30 * 3600 + 1)
        self.assertEqual(r["tila"], "ei tietoa")
        self.assertIn("EI TIETOA (tila on yli 30 h vanha", r["yhteenveto"])

    def test_aikaleima_tulevaisuudessa(self):
        self.assertEqual(self.raportti(self.tila(), NYT - 3600)["tila"], "ei tietoa")

    def test_drive_ei_tietoa_tai_kesken_ei_ole_ok(self):
        for sana in ("ei tietoa", "kesken"):
            r = self.raportti(self.tila(drive={"tulos": sana, "siirretty": None, "puuttuvat": []}))
            self.assertEqual(r["tila"], sana)

    def test_levy_taynna_tai_irti_on_virhe(self):
        for p, odotus in ((None, "virhe"), (90, "virhe"), (89, "ok")):
            self.assertEqual(self.raportti(self.tila(levy_prosentti=p))["tila"], odotus, p)

    def test_virheellinen_on_ei_tietoa(self):
        for data in ("", "{", "[]", "x" * 30000, "[" * 15000, self.tila(versio=2), self.tila(aika="nyt"), self.tila(kontteja=True),
                     self.tila(drive=None), self.tila(epaonnistuneet=["192.0.2.1"]), self.tila(onnistuneet=15), self.tila(epaonnistuneet=[115]),
                     self.tila(drive={"tulos": "ok", "siirretty": 16, "puuttuvat": [113]}),
                     self.tila(drive={"tulos": "gcrypt:polku", "siirretty": 1, "puuttuvat": []}),
                     self.tila(drive={"tulos": "ok", "siirretty": 3, "puuttuvat": []})):
            self.assertEqual(self.raportti(data)["tila"], "ei tietoa", str(data)[:80])

    def test_tuntemattomat_kentat_eivat_vuoda(self):
        d = self.tila(polku="gdrive:salainen", ip="192.0.2.1")
        d["drive"]["polku"] = "gdrive:salainen"
        teksti = json.dumps(self.raportti(d))
        self.assertIn('"ok"', teksti)
        self.assertNotIn("salainen", teksti)
        self.assertNotIn("192.0.2.1", teksti)

    @unittest.skipIf(os.geteuid() == 0, "root lukee kaiken")
    def test_lukukelvoton(self):
        p = self.t / "x.json"
        p.write_text("{}")
        p.chmod(0)
        self.assertEqual(raportti.raportti(p, NYT)["tila"], "ei tietoa")


if __name__ == "__main__":
    unittest.main()
