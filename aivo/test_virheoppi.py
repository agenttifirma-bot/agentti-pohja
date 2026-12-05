"""Testit aivo/virheoppi.py (aivo-rakennus 2/3, osa 6): epaonnistunut komento/askel kirjataan koneprofiilin
viereen, suunnittelija lukee sen, korjaus voidaan merkita, saannot (rivimaara, kenttapituus, ASCII) pitavat.
Vain keksittya dataa, ei verkkoa, ei oikeita avaimia."""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from aivo import virheoppi


def kello(arvot):
    """Deterministinen kello: palauttaa annetut aikaleimat jarjestyksessa, viimeinen toistuu."""
    jono = list(arvot)

    def nyt():
        return jono.pop(0) if len(jono) > 1 else jono[0]
    return nyt


class KirjausJaLuku(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.kansio = self.tmp

    def test_kirjaa_ja_lue_palauttaa_tietueen(self):
        tid = virheoppi.kirjaa(self.kansio, "ffuf -u http://198.51.100.9", 2, "aikakatkaisu",
                               kohdetyyppi="web", nyt=kello(["2026-12-05T10:00:00+00:00"]))
        self.assertEqual(tid, 1)
        rivit = virheoppi.lue(self.kansio)
        self.assertEqual(len(rivit), 1)
        self.assertEqual(rivit[0].komento, "ffuf -u http://198.51.100.9")
        self.assertEqual(rivit[0].paluukoodi, 2)
        self.assertEqual(rivit[0].syy, "aikakatkaisu")
        self.assertEqual(rivit[0].kohdetyyppi, "web")
        self.assertFalse(rivit[0].korjattu)

    def test_tiedosto_on_jsonl_ja_oikeudet_0600(self):
        virheoppi.kirjaa(self.kansio, "komento a", 1, "syy a")
        virheoppi.kirjaa(self.kansio, "komento b", 1, "syy b")
        polku = Path(self.kansio) / virheoppi.TIEDOSTO
        rivit = polku.read_text(encoding="ascii").splitlines()
        self.assertEqual(len(rivit), 2)
        for r in rivit:
            json.loads(r)                      # jokainen rivi on itsenaista JSONia
        tila = os.stat(polku)
        self.assertEqual(stat.S_IMODE(tila.st_mode), 0o600)

    def test_id_kasvaa_ja_sailyy_uudessa_ajossa(self):
        virheoppi.kirjaa(self.kansio, "a", 1, "s")
        tid2 = virheoppi.kirjaa(self.kansio, "b", 1, "s")
        self.assertEqual(tid2, 2)
        # "uusi ajo" = uusi kutsu samaan kansioon, ei lataa vanhoja muuttujia
        tid3 = virheoppi.kirjaa(self.kansio, "c", 1, "s")
        self.assertEqual(tid3, 3)

    def test_merkitse_korjattu_paivittaa_oikean_rivin(self):
        t1 = virheoppi.kirjaa(self.kansio, "nmap puuttuu", 127, "komentoa ei loydy")
        t2 = virheoppi.kirjaa(self.kansio, "muu", 1, "muu")
        self.assertTrue(virheoppi.merkitse_korjattu(self.kansio, t1, "asennettiin nmap"))
        rivit = {r.id: r for r in virheoppi.lue(self.kansio)}
        self.assertTrue(rivit[t1].korjattu)
        self.assertEqual(rivit[t1].korjaus, "asennettiin nmap")
        self.assertFalse(rivit[t2].korjattu)

    def test_merkitse_korjattu_tuntematon_id_palauttaa_false(self):
        virheoppi.kirjaa(self.kansio, "a", 1, "s")
        self.assertFalse(virheoppi.merkitse_korjattu(self.kansio, 999, "x"))

    def test_kohdetyyppi_suodattaa(self):
        virheoppi.kirjaa(self.kansio, "web-komento", 1, "s", kohdetyyppi="web")
        virheoppi.kirjaa(self.kansio, "verkko-komento", 1, "s", kohdetyyppi="verkko")
        web = virheoppi.lue(self.kansio, kohdetyyppi="web")
        self.assertEqual([r.komento for r in web], ["web-komento"])


class SaannotJaKehote(unittest.TestCase):
    def setUp(self):
        self.kansio = tempfile.mkdtemp()

    def test_rivimaara_rajautuu(self):
        for i in range(virheoppi.RIVEJA_MAX + 25):
            virheoppi.kirjaa(self.kansio, "komento %d" % i, 1, "s")
        rivit = virheoppi.lue(self.kansio)
        self.assertEqual(len(rivit), virheoppi.RIVEJA_MAX)
        # vanhimmat karsitaan, uusimmat sailyvat
        self.assertEqual(rivit[-1].komento, "komento %d" % (virheoppi.RIVEJA_MAX + 24))
        self.assertTrue(rivit[0].id > 1)

    def test_pitka_kentta_katkaistaan(self):
        virheoppi.kirjaa(self.kansio, "x" * 5000, 1, "y" * 5000)
        r = virheoppi.lue(self.kansio)[0]
        self.assertEqual(len(r.komento), virheoppi.KENTTA_MAX)
        self.assertEqual(len(r.syy), virheoppi.KENTTA_MAX)

    def test_tiedosto_pysyy_ascii_vaikka_syote_ei(self):
        virheoppi.kirjaa(self.kansio, "aakkoset: \u00e4\u00f6", 1, "sy\u00f6")
        raaka = (Path(self.kansio) / virheoppi.TIEDOSTO).read_bytes()
        self.assertTrue(all(b < 128 for b in raaka))     # ASCII-tiedosto (escape \\uXXXX)
        # luku palauttaa alkuperaiset merkit
        self.assertIn("\u00e4\u00f6", virheoppi.lue(self.kansio)[0].komento)

    def test_kehoteteksti_tyhja_kun_ei_kirjauksia(self):
        self.assertEqual(virheoppi.kehoteteksti(self.kansio), "")

    def test_kehoteteksti_sisaltaa_korjauksen(self):
        tid = virheoppi.kirjaa(self.kansio, "nmap puuttuu", 127, "ei loydy", kohdetyyppi="verkko")
        virheoppi.merkitse_korjattu(self.kansio, tid, "asennettiin nmap")
        teksti = virheoppi.kehoteteksti(self.kansio)
        self.assertIn("nmap puuttuu", teksti)
        self.assertIn("rc=127", teksti)
        self.assertIn("asennettiin nmap", teksti)
        self.assertIn("[verkko]", teksti)

    def test_rikkinainen_rivi_ohitetaan(self):
        virheoppi.kirjaa(self.kansio, "ok-komento", 1, "s")
        polku = Path(self.kansio) / virheoppi.TIEDOSTO
        with open(polku, "a", encoding="ascii") as f:
            f.write("tama ei ole jsonia\n")
        rivit = virheoppi.lue(self.kansio)
        self.assertEqual(len(rivit), 1)
        self.assertEqual(rivit[0].komento, "ok-komento")

    def test_lue_puuttuvasta_kansiosta_on_tyhja(self):
        tyhja = os.path.join(self.kansio, "ei-ole")
        self.assertEqual(virheoppi.lue(tyhja), [])


class Mainkautta(unittest.TestCase):
    """Todennus paaohjelman kautta: kirjaa ja nayta samassa ajossa (virheloki 2026-11-10)."""
    def setUp(self):
        self.kansio = tempfile.mkdtemp()

    def test_main_kirjaa_ja_nayta(self):
        import contextlib
        import io
        rc = virheoppi.main(["kirjaa", self.kansio, "ffuf kaatui", "2", "aikakatkaisu", "web"])
        self.assertEqual(rc, 0)
        ulos = io.StringIO()
        with contextlib.redirect_stdout(ulos):
            rc2 = virheoppi.main(["nayta", self.kansio, "web"])
        self.assertEqual(rc2, 0)
        self.assertIn("ffuf kaatui", ulos.getvalue())


if __name__ == "__main__":
    unittest.main()
