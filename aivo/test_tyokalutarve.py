"""Testit: aivo.tyokalutarve (Aivo R8 osa 1). Kaikki data on keksittya (192.0.2.0/24 = TEST-NET-1)."""
import io
import json
import os
import stat
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

from aivo import tyokalutarve as t

NYT = "2026-12-06T00:00:00"
PUTKI = "nmap -sV {ip} | grep open | awk '{{print $1}}'"


def rivi(komento, kohde, aika="2026-12-01T10:00:00", **muut):
    d = {t.KENTTA_KOMENTO: komento, t.KENTTA_KOHDE: kohde, t.KENTTA_AIKA: aika}
    d.update(muut)
    return d


class TestKuvio(unittest.TestCase):
    def test_arvot_ja_osoitteet_poistuvat(self):
        k = t.kuvio("/usr/bin/nmap -p80 -T4 --top-ports=100 -sV 192.0.2.10 2>/dev/null"
                    " | grep -E 'open|filtered' | awk -F: '{print $1}' > /tmp/salainen.txt")
        self.assertEqual(k, "nmap --top-ports -T -p -s | grep -E | awk -F")
        for kielletty in ("192.0.2", "80", "100", "/tmp", "salainen", "open", "print", "/usr/bin"):
            self.assertNotIn(kielletty, k)

    def test_sama_kuvio_eri_kohteilla(self):
        a = t.kuvio(PUTKI.format(ip="192.0.2.10"))
        b = t.kuvio(PUTKI.format(ip="192.0.2.99"))
        self.assertEqual(a, b)
        self.assertEqual(a, "nmap -s | grep | awk")

    def test_valitsimien_jarjestys_ei_vaikuta(self):
        self.assertEqual(t.kuvio("curl -s -k https://x.example/a | grep b"),
                         t.kuvio("curl -k -s https://y.example/c | grep d"))
        self.assertEqual(t.kuvio("curl -sk https://x.example/a | grep b"), "curl -s | grep")

    def test_kiinni_kirjoitettu_arvo_ei_vuoda(self):
        k = t.kuvio("mysql -uroot -pHunter -h 192.0.2.1 db | grep x")
        self.assertEqual(k, "mysql -h -p -u | grep")
        self.assertEqual(t.kuvio("curl --passwordhunter2 x | grep y"), "curl | grep")
        self.assertEqual(t.kuvio("curl --user=admin:hunter2 x | grep y"), "curl --user | grep")
        self.assertEqual(t.kuvio("curl --Salainen x | grep y"), "curl | grep")
        self.assertEqual(t.kuvio("grep -e -salainenkuvio f | awk x"), "grep -e -s | awk")
        for k in (t.kuvio("sshpass -pSalasana ssh -lroot 192.0.2.1 | grep x") or "",):
            self.assertNotIn("Salasana", k)
            self.assertNotIn("root", k)

    def test_lainattu_putkimerkki_ei_ole_putki(self):
        self.assertEqual(t.kuvio("grep '|' tiedosto | wc -l"), "grep | wc -l")
        self.assertEqual(t.kuvio('awk -F";" \'{print $1}\' x|sort'), "awk -F | sort")
        self.assertEqual(t.kuvio("echo a\\|b"), "echo")

    def test_ymparistomuuttuja_ja_numerovalitsin(self):
        self.assertEqual(t.kuvio("LC_ALL=C sort -u f | head -20"), "sort -u | head -N")

    def test_kelvoton_syote_palauttaa_none(self):
        for s in ("grep 'pariton", 'a "b', "", "   ", None, 42, "a && b", "a; b", "a || b", "a &",
                  "echo $(id)", "x |", "| x", "a | | b", "cat >", "x" * (t.KOMENTO_MAX + 1),
                  "ls -la | grep x\n rm -rf /", "nmap 192.0.2.1\rgrep x", "echo `id` | grep x",
                  'echo "$(id)" | grep x', "192.0.2.10 | grep x", "sudo nmap -sV 192.0.2.1 | grep open",
                  "timeout 10 curl -s x | grep y"):
            self.assertIsNone(t.kuvio(s), repr(s)[:40])

    def test_kasittelyputki(self):
        self.assertTrue(t.on_kasittelyputki("nmap -sV | grep"))
        self.assertTrue(t.on_kasittelyputki("curl -s | sed -n"))
        self.assertFalse(t.on_kasittelyputki("grep -r"))           # grep ensimmaisena ei riita
        self.assertFalse(t.on_kasittelyputki("cat | sort | uniq -c"))
        self.assertFalse(t.on_kasittelyputki(None))


class TestEhdokkaat(unittest.TestCase):
    def test_kaksi_kohdetta_ei_riita_kolme_riittaa(self):
        rivit = [rivi(PUTKI.format(ip="192.0.2.%d" % n), "192.0.2.%d" % n) for n in (1, 2)]
        self.assertEqual(t.ehdokkaat(rivit, NYT), [])
        rivit.append(rivi(PUTKI.format(ip="192.0.2.3"), "192.0.2.3"))
        tulos = t.ehdokkaat(rivit, NYT)
        self.assertEqual(len(tulos), 1)
        self.assertEqual(tulos[0], {t.ULOS_KUVIO: "nmap -s | grep | awk", t.ULOS_KOHTEITA: 3,
                                    t.ULOS_OSUMIA: 3, t.ULOS_VIITTEET: [0, 1, 2]})

    def test_sama_kohde_toistuvasti_ei_riita(self):
        rivit = [rivi(PUTKI.format(ip="192.0.2.1"), "192.0.2.1") for _ in range(5)]
        self.assertEqual(t.ehdokkaat(rivit, NYT), [])

    def test_ikkunan_ulkopuolinen_rivi_ei_laske(self):
        rivit = [rivi(PUTKI.format(ip="192.0.2.1"), "a"),
                 rivi(PUTKI.format(ip="192.0.2.2"), "b"),
                 rivi(PUTKI.format(ip="192.0.2.3"), "c", aika="2026-11-05T23:59:59")]  # 30 pv + 1 s
        self.assertEqual(t.ehdokkaat(rivit, NYT), [])
        rivit[2][t.KENTTA_AIKA] = "2026-11-06T00:00:00"  # tasan ikkunan reunalla
        self.assertEqual(len(t.ehdokkaat(rivit, NYT)), 1)
        rivit[2][t.KENTTA_AIKA] = "2026-12-07T00:00:00"  # tulevaisuus
        self.assertEqual(t.ehdokkaat(rivit, NYT), [])

    def test_putki_ilman_kasittelijaa_ei_ole_ehdokas(self):
        rivit = [rivi("cat /var/log/%d.log | sort | uniq -c" % n, "k%d" % n) for n in range(4)]
        rivit += [rivi("grep -r salasana /srv/%d" % n, "g%d" % n) for n in range(4)]
        self.assertEqual(t.ehdokkaat(rivit, NYT), [])

    def test_roskarivi_ohitetaan(self):
        roskat = [None, "teksti", 7, [], {}, rivi("grep 'pariton", "x"),
                  rivi(PUTKI.format(ip="192.0.2.9"), ""),
                  rivi(PUTKI.format(ip="192.0.2.9"), "y", aika="eilen"),
                  {t.KENTTA_KOMENTO: 5, t.KENTTA_KOHDE: "z", t.KENTTA_AIKA: NYT}]
        hyvat = [rivi(PUTKI.format(ip="192.0.2.%d" % n), "h%d" % n) for n in range(3)]
        tulos = t.ehdokkaat(roskat + hyvat, NYT)
        self.assertEqual(len(tulos), 1)
        self.assertEqual(tulos[0][t.ULOS_VIITTEET], [9, 10, 11])  # indeksit sailyvat

    def test_ajotunnus_viitteena_ja_aikavyohyke(self):
        rivit = [rivi(PUTKI.format(ip="192.0.2.%d" % n), "h%d" % n, aika="2026-12-01T10:00:00Z",
                      **{t.KENTTA_AJO: "ajo-%d" % n}) for n in range(3)]
        rivit[0][t.KENTTA_AJO] = "ei kelpaa /polku"
        tulos = t.ehdokkaat(rivit, datetime(2026, 12, 6, tzinfo=timezone.utc))
        self.assertEqual(tulos[0][t.ULOS_VIITTEET], [0, "ajo-1", "ajo-2"])

    def test_tulos_ei_sisalla_kohteita_eika_argumentteja(self):
        rivit = [rivi(PUTKI.format(ip="192.0.2.%d" % n), "192.0.2.%d" % n) for n in range(3)]
        teksti = json.dumps(t.ehdokkaat(rivit, NYT))
        self.assertNotIn("192.0.2", teksti)
        self.assertNotIn("open", teksti)

    def test_aariarvoinen_aika_ohitetaan(self):
        rivit = [rivi("a | grep", "x", aika="0001-01-01T00:00:00+01:00"),
                 rivi("a | grep", "y", aika="9999-12-31T23:59:59-01:00")]
        self.assertEqual(t.ehdokkaat(rivit, NYT, kohteita_min=1), [])

    def test_ip_ajotunnus_ei_kelpaa_viitteeksi(self):
        rivit = [rivi(PUTKI.format(ip="192.0.2.%d" % n), "h%d" % n, **{t.KENTTA_AJO: v})
                 for n, v in enumerate(("192.0.2.0", "fe80::1", "h2"))]
        self.assertEqual(t.ehdokkaat(rivit, NYT)[0][t.ULOS_VIITTEET], [0, 1, 2])

    def test_viiteraja_ja_lajittelu(self):
        rivit = [rivi("curl -s x | grep y", "k%d" % n) for n in range(t.VIITTEET_MAX + 5)]
        rivit += [rivi("nmap -sV x | awk y", "n%d" % n) for n in range(3)]
        rivit += [rivi("dig x | sed y", "d%d" % (n % 3)) for n in range(6)]
        tulos = t.ehdokkaat(rivit, NYT)
        self.assertEqual([e[t.ULOS_KUVIO] for e in tulos], ["curl -s | grep", "dig | sed", "nmap -s | awk"])
        self.assertEqual(tulos[0][t.ULOS_OSUMIA], t.VIITTEET_MAX + 5)
        self.assertEqual(len(tulos[0][t.ULOS_VIITTEET]), t.VIITTEET_MAX)

    def test_virheelliset_parametrit(self):
        for kw in ({"ikkuna_pv": True}, {"ikkuna_pv": t.IKKUNA_PV_MAX + 1}, {"kohteita_min": 1.5}):
            with self.assertRaises(ValueError):
                t.ehdokkaat([], NYT, **kw)
        with self.assertRaises(ValueError):
            t.ehdokkaat([], "0001-01-01T00:00:00")
        with self.assertRaises(ValueError):
            t.ehdokkaat([], "ei aika")
        with self.assertRaises(ValueError):
            t.ehdokkaat([], NYT, ikkuna_pv=0)
        with self.assertRaises(ValueError):
            t.ehdokkaat([], NYT, kohteita_min=0)


class TestTiedostot(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_kirjoita_oikeudet_0600(self):
        p = self.h / t.TIEDOSTONIMI
        vanha = os.umask(0o022)
        try:
            # vanha valiaikaistiedosto vaarilla oikeuksilla ei saa periytya
            (self.h / ("." + t.TIEDOSTONIMI + ".tmp")).write_text("x")
            os.chmod(self.h / ("." + t.TIEDOSTONIMI + ".tmp"), 0o644)
            e = [{t.ULOS_KUVIO: "a | grep", t.ULOS_KOHTEITA: 3, t.ULOS_OSUMIA: 3, t.ULOS_VIITTEET: [1]}]
            t.kirjoita(p, e)
        finally:
            os.umask(vanha)
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        self.assertEqual([json.loads(r) for r in p.read_text().splitlines()], e)
        self.assertFalse((self.h / ("." + t.TIEDOSTONIMI + ".tmp")).exists())

    def test_kirjoita_ei_seuraa_linkkia(self):
        kohde = self.h / "muu.txt"
        kohde.write_text("ennallaan")
        os.symlink(kohde, self.h / ("." + t.TIEDOSTONIMI + ".tmp"))
        with self.assertRaises(OSError):
            t.kirjoita(self.h / t.TIEDOSTONIMI, [])
        self.assertEqual(kohde.read_text(), "ennallaan")

    def test_cli_yksi_ehdokas(self):
        p = self.h / "komennot.jsonl"
        rivit = [rivi(PUTKI.format(ip="192.0.2.%d" % n), "192.0.2.%d" % n) for n in range(3)]
        rivit += [rivi("curl -s http://192.0.2.%d/ | sed -n 1p" % n, "192.0.2.%d" % n) for n in range(2)]
        p.write_text("".join(json.dumps(r) + "\n" for r in rivit) + "roskaa{\n")
        ulos = io.StringIO()
        with redirect_stdout(ulos):
            rc = t.main([str(p), "--nyt", NYT])
        self.assertEqual(rc, 0)
        self.assertEqual(ulos.getvalue().splitlines(),
                         ["ehdokkaita: 1", "3 kohdetta, 3 osumaa: nmap -s | grep | awk  (viitteet: 0, 1, 2)"])

    def test_cli_syva_json_rivi_ohitetaan(self):
        p = self.h / "komennot.jsonl"
        p.write_text("[" * 100000 + "\n")
        with redirect_stdout(io.StringIO()) as ulos:
            rc = t.main([str(p), "--nyt", NYT])
        self.assertEqual(rc, 0)
        self.assertEqual(ulos.getvalue().strip(), "ehdokkaita: 0")

    def test_cli_puuttuva_tiedosto(self):
        with redirect_stdout(io.StringIO()), unittest.mock.patch("sys.stderr", new=io.StringIO()) as err:
            rc = t.main([str(self.h / "ei-ole.jsonl"), "--nyt", NYT])
        self.assertEqual(rc, 2)
        self.assertEqual(err.getvalue().strip(), "virhe: FileNotFoundError")


if __name__ == "__main__":
    unittest.main()
