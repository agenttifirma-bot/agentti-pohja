"""Testit: aivo/umpikuja.py (toisto ennen silmukan rajaa, M askelta ilman uutta havaintoa, roskasyote)."""
import unittest

from aivo import koneprofiili, umpikuja as u
from aivo.agentti import silmukka

# Keksitty esimerkkidata: dokumentointiosoitteita ei tarvita, koneprofiili ei sisalla osoitetta.
SKANNAUS_1 = "PORT   STATE SERVICE VERSION\n22/tcp open  ssh     OpenSSH 9.6p1\n"
SKANNAUS_2 = SKANNAUS_1 + "80/tcp open  http    nginx 1.24.0\n"


def askelia(tila, n, nimi="aja", profiili=None, ok=True, vaihtele=True):
    for i in range(n):
        tila.paivita(nimi, {"komento": "ls %d" % i} if vaihtele else {"komento": "ls"}, profiili, ok)


class Vakiot(unittest.TestCase):
    def test_raja_luetaan_silmukasta(self):
        self.assertEqual(u.TOISTO_KYNNYS, silmukka.TOISTO_RAJA - 1)
        self.assertGreaterEqual(u.TOISTO_KYNNYS, 2)   # yksi kutsu ei ole toisto
        self.assertEqual(u.EI_UUTTA_RAJA, 5)


class Toisto(unittest.TestCase):
    def test_tyhja_historia_jatka(self):
        p = u.arvio(u.Tila())
        self.assertEqual((p.paatos, p.syy, p.toistoja, p.ilman_uutta), (u.JATKA, "", 0, 0))

    def test_toisto_laukeaa_ennen_silmukan_rajaa(self):
        tila = u.Tila()
        for i in range(1, silmukka.TOISTO_RAJA):
            tila.paivita("aja", {"komento": "ls", "polku": "."}, None, True)
            p = u.arvio(tila)
            if i < u.TOISTO_KYNNYS:
                self.assertEqual(p.paatos, u.JATKA)
        # silmukka lopettaisi vasta TOISTO_RAJA:nnella kutsulla; nosto tulee sita ennen
        self.assertEqual((p.paatos, p.syy), (u.NOSTA, u.SYY_TOISTO))
        self.assertLess(p.toistoja, silmukka.TOISTO_RAJA)

    def test_argumenttien_jarjestys_ei_vaikuta(self):
        tila = u.Tila()
        tila.paivita("aja", {"a": 1, "b": 2})
        tila.paivita("aja", {"b": 2, "a": 1})
        self.assertEqual(u.arvio(tila).syy, u.SYY_TOISTO)

    def test_vaihteleva_kutsu_ei_laukaise(self):
        tila = u.Tila()
        profiili = None
        for i in range(10):
            # uusi havainto joka toisella askeleella, jotta ei-uutta ei laukea
            if i % 2 == 0:
                profiili = koneprofiili.jasenna("%d/tcp open http\n" % (8000 + i))
            tila.paivita("aja" if i % 2 else "lue", {"komento": "ls"}, profiili, True)
            self.assertEqual(u.arvio(tila).paatos, u.JATKA, i)

    def test_kelvoton_kutsu_nollaa_toiston(self):
        tila = u.Tila()
        tila.paivita("aja", {"komento": "ls"})
        tila.paivita(None)
        tila.paivita("aja", {"komento": "ls"})
        self.assertEqual(u.arvio(tila).toistoja, 1)


class EiUutta(unittest.TestCase):
    def test_m_askelta_samalla_profiililla_laukaisee(self):
        tila = u.Tila()
        profiili = koneprofiili.jasenna(SKANNAUS_1)
        self.assertTrue(tila.paivita("aja", {"komento": "skannaa"}, profiili, True))
        for i in range(u.EI_UUTTA_RAJA - 1):
            tila.paivita("aja", {"komento": "ls %d" % i}, profiili, True)
            self.assertEqual(u.arvio(tila).paatos, u.JATKA)
        tila.paivita("aja", {"komento": "viimeinen"}, profiili, True)
        p = u.arvio(tila)
        self.assertEqual((p.paatos, p.syy, p.ilman_uutta), (u.NOSTA, u.SYY_EI_UUTTA, u.EI_UUTTA_RAJA))

    def test_uusi_palvelu_nollaa_laskurin(self):
        tila = u.Tila()
        askelia(tila, u.EI_UUTTA_RAJA - 1, profiili=koneprofiili.jasenna(SKANNAUS_1))
        self.assertTrue(tila.paivita("aja", {"komento": "skannaa"}, koneprofiili.jasenna(SKANNAUS_2), True))
        self.assertEqual(tila.ilman_uutta, 0)
        self.assertEqual(u.arvio(tila).paatos, u.JATKA)

    def test_pelkka_huomio_ei_nollaa(self):
        tila = u.Tila()
        perus = koneprofiili.jasenna(SKANNAUS_1)
        tila.paivita("aja", {"komento": "a"}, perus, True)
        for i in range(u.EI_UUTTA_RAJA):
            muokattu = dict(perus, huomiot=["ohitettu rivi %d" % i])
            self.assertFalse(tila.paivita("aja", {"komento": "b%d" % i}, muokattu, True))
        self.assertEqual(u.arvio(tila).syy, u.SYY_EI_UUTTA)

    def test_oikea_jasennys_kahdesti_ei_ole_uusi(self):
        """Sama keksitty syote koneprofiili.jasenna():n kautta kahdesti -> sama tiiviste, ei uutta havaintoa."""
        syote = "HTTP/1.1 200 OK\nServer: nginx/1.24.0\nContent-Type: text/html\n\n"
        eka = koneprofiili.jasenna(syote)
        toka = koneprofiili.jasenna(syote)
        self.assertIsNot(eka, toka)
        self.assertEqual(u.profiilin_tiiviste(eka), u.profiilin_tiiviste(toka))
        tila = u.Tila()
        self.assertTrue(tila.paivita("aja", {"komento": "curl"}, eka, True))
        self.assertFalse(tila.paivita("aja", {"komento": "curl -I"}, toka, True))
        self.assertEqual(tila.ilman_uutta, 1)
        # aiemman profiilin yhdistaminen samaan syotteeseen ei myoskaan tuota uutta havaintoa
        self.assertFalse(tila.paivita("aja", {"komento": "x"}, koneprofiili.jasenna(syote, profiili=eka), True))

    def test_paluu_aiempaan_profiiliin_ei_ole_uusi(self):
        tila = u.Tila()
        a, b = koneprofiili.jasenna(SKANNAUS_1), koneprofiili.jasenna(SKANNAUS_2)
        self.assertTrue(tila.paivita("aja", {"k": 1}, a, True))
        self.assertTrue(tila.paivita("aja", {"k": 2}, b, True))
        self.assertFalse(tila.paivita("aja", {"k": 3}, a, True))

    def test_tyhja_profiili_ei_ole_havainto(self):
        tila = u.Tila()
        self.assertFalse(tila.paivita("aja", {"k": 1}, koneprofiili.jasenna("ei tunnistettavaa"), True))

    def test_epaonnistunut_komento_ilman_uutta_lasketaan(self):
        tila = u.Tila()
        askelia(tila, u.EI_UUTTA_RAJA, profiili=None, ok=False)
        p = u.arvio(tila)
        self.assertEqual((p.paatos, p.syy), (u.NOSTA, u.SYY_EI_UUTTA))
        self.assertEqual(tila.epaonnistuneita, u.EI_UUTTA_RAJA)


class Roskasyote(unittest.TestCase):
    def test_roska_ei_nosta_poikkeusta(self):
        tila = u.Tila()
        kehna = {"a": float("nan")}
        silmukkainen = {}
        silmukkainen["itse"] = silmukkainen
        roskat = [
            (None, None, None, None), (123, [1], "x", "kylla"), ("", {}, [], 0),
            ("aja", {1: "a", "b": 2}, {1: "a", "b": 2}, True),    # sekalaiset avaimet
            ("aja", object(), kehna, True), ("aja", {"x": object()}, silmukkainen, False),
            ("aja", "merkkijono", {"huomiot": object()}, True),
        ]
        for nimi, arg, profiili, ok in roskat:
            tila.paivita(nimi, arg, profiili, ok)
            self.assertIn(u.arvio(tila).paatos, (u.JATKA, u.NOSTA))
        self.assertEqual(tila.askelia, len(roskat))

    def test_arvio_roskasta_jatka(self):
        for roska in (None, 0, "tila", {}, []):
            self.assertEqual(u.arvio(roska), u.Paatos(u.JATKA, "", 0, 0))

    def test_tiiviste_roskasta_none(self):
        for roska in (None, [], "x", {"a": float("inf")}, {1: 1, "b": 2}):
            self.assertIsNone(u.profiilin_tiiviste(roska))


if __name__ == "__main__":
    unittest.main()
