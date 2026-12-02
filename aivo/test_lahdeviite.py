"""Testit lahdeviitteen sisaltotarkistukselle (aivo/lahdeviite.py ja chat.lahteiden_sisalto). Ei verkkoa, ei mallia.

Tapaus 26.11.2026: vastaus mainitsi A1116:n oikein, mutta viittasi tiedostoon agenttidata/kompassi.md, vaikka
paatos on tiedostossa agenttidata/pohdinta-vastaukset.md. tarkista_lahteet hyvaksyi viitteen, koska tiedosto on
muistissa."""
import contextlib
import io
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path

from aivo import agenttidata_kehote as ak, chat, itsetarkistus as it, lahdeviite as lv, test_chat

R = chat.RAJA
KOMPASSI = "agenttidata/kompassi.md"
POHDINTA = "agenttidata/pohdinta-vastaukset.md"
FAKTAT = "agenttidata/faktat.md"


def osa(nimi, sisalto):
    return "%s\n### TIEDOSTO: %s\n%s\n" % (R, nimi, sisalto)


MUISTI = (osa(KOMPASSI, "# Kompassi\nTavoite: Aivo-koe 7.12. Painopiste A1001.")
          + osa(FAKTAT, "# Faktat\nKutsuraja 4 per viesti. Muisti 300000 tavua.")
          + osa(POHDINTA, "- **A1115** (25.11. klo 18.02): jotain\n- **A1116** (2026-11-26 klo 8.41): tuorein"))
TIEDOSTOT = [KOMPASSI, FAKTAT, POHDINTA]


class Tunnisteet(unittest.TestCase):
    def test_lajit(self):
        t = lv.tunnisteet("A1116 tehtiin 26.11. klo 8.41, raja 300000 ja 4 kutsua, 2026-11-25")
        self.assertEqual([(x[0], x[1]) for x in t],
                         [("paatos", "A1116"), ("pvm", "2026-11-25"), ("pvm", "26.11."), ("luku", "300000")])

    def test_osittainen_a_numero_ei_osu(self):
        self.assertFalse(lv._esiintyy(("paatos", "A111", "111"), "A1116"))
        self.assertTrue(lv._esiintyy(("paatos", "A1116", "1116"), "**A1116**"))

    def test_paivamaara_eri_muodoissa(self):
        t = ("pvm", "26.11.", (26, 11, None))
        self.assertTrue(lv._esiintyy(t, "2026-11-26"))
        self.assertTrue(lv._esiintyy(t, "26.11.2026"))
        self.assertFalse(lv._esiintyy(t, "6.11."))
        self.assertFalse(lv._esiintyy(t, "26.1.2026"))

    def test_vakiot_samat_kuin_chatissa(self):
        self.assertEqual(lv.RAJA, chat.RAJA)
        self.assertEqual(lv.LAHDE_RE.pattern, chat.LAHDE_RE.pattern)


class Tarkista(unittest.TestCase):
    def test_oikea_lahde_ei_muutosta(self):
        v = "Tuorein A-p\u00e4\u00e4t\u00f6s on A1116 (26.11.) [l\u00e4hde: %s]." % POHDINTA
        self.assertEqual(lv.tarkista(v, MUISTI, TIEDOSTOT), (v, []))

    def test_vaara_lahde_korjataan_ainoaan_ehdokkaaseen(self):
        v = "Tuorein A-p\u00e4\u00e4t\u00f6s on A1116, 26.11.2026 klo 8.41 [l\u00e4hde: %s]." % KOMPASSI
        t, h = lv.tarkista(v, MUISTI, TIEDOSTOT)
        self.assertIn("[l\u00e4hde: %s] (palvelin korjasi l\u00e4hteen: A1116, 26.11.2026 ei ole tiedostossa %s)"
                      % (POHDINTA, KOMPASSI), t)
        self.assertNotIn("[l\u00e4hde: %s]" % KOMPASSI, t)
        self.assertEqual(h, [{"viite": KOMPASSI, "tunnisteet": ["A1116", "26.11.2026"], "tila": "korjattu",
                              "ehdokkaat": [POHDINTA]}])
        # korjattu viite kelpaa myos olemassaolotarkistukselle
        self.assertEqual(chat.tarkista_lahteet(t, TIEDOSTOT)[1], [])

    def test_tunniste_ei_missaan_merkitaan(self):
        v = "P\u00e4\u00e4t\u00f6s A1200 tehtiin eilen [l\u00e4hde: %s]." % KOMPASSI
        t, h = lv.tarkista(v, MUISTI, TIEDOSTOT)
        self.assertIn("[l\u00e4hde: %s] (l\u00e4hde v\u00e4\u00e4r\u00e4: A1200 ei ole tiedostossa eik\u00e4 muualla "
                      "muistissa)" % KOMPASSI, t)
        self.assertEqual(h[0]["tila"], "vaara")
        self.assertEqual(h[0]["ehdokkaat"], [])

    def test_pelkka_luku_ilman_ehdokasta_ei_merkintaa(self):
        v = "Kutsuja on yhteens\u00e4 1200 [l\u00e4hde: %s]." % FAKTAT    # voi olla laskettu
        self.assertEqual(lv.tarkista(v, MUISTI, TIEDOSTOT), (v, []))

    def test_luku_toisessa_tiedostossa_korjataan(self):
        v = "Muistiraja on 300000 tavua [l\u00e4hde: %s]." % KOMPASSI
        t, h = lv.tarkista(v, MUISTI, TIEDOSTOT)
        self.assertIn("[l\u00e4hde: %s]" % FAKTAT, t)
        self.assertEqual(h[0]["tila"], "korjattu")

    def test_tuntematon_lahde_ei_kosketa(self):
        v = "A1116 on tuorein [l\u00e4hde: keksitty.md]."
        self.assertEqual(lv.tarkista(v, MUISTI, TIEDOSTOT), (v, []))
        # chatin jarjestyksessa tarkista_lahteet merkitsee ensin, sisaltotarkistus ei sen jalkeen tee mitaan
        t, tunn = chat.tarkista_lahteet(v, TIEDOSTOT)
        self.assertEqual(tunn, ["keksitty.md"])
        self.assertEqual(chat.lahteiden_sisalto(t, MUISTI, TIEDOSTOT), (t, []))

    def test_useita_viitteita_eri_vaitteille(self):
        v = ("Koe on 7.12. [l\u00e4hde: %s]. Tuorein p\u00e4\u00e4t\u00f6s on A1116 [l\u00e4hde: %s].\n"
             "Edellinen oli A1115 [l\u00e4hde: %s]." % (KOMPASSI, KOMPASSI, POHDINTA))
        t, h = lv.tarkista(v, MUISTI, TIEDOSTOT)
        self.assertEqual(len(h), 1)
        self.assertEqual(h[0]["tunnisteet"], ["A1116"])
        self.assertTrue(t.startswith("Koe on 7.12. [l\u00e4hde: %s]. Tuorein p\u00e4\u00e4t\u00f6s on A1116 [l\u00e4hde: %s] "
                                     "(palvelin korjasi" % (KOMPASSI, POHDINTA)))
        self.assertTrue(t.endswith("Edellinen oli A1115 [l\u00e4hde: %s]." % POHDINTA))

    def test_perakkaiset_viitteet_riittaa_yksi(self):
        v = "A1116 ja koe 7.12. [l\u00e4hde: %s] [l\u00e4hde: %s]." % (KOMPASSI, POHDINTA)
        self.assertEqual(lv.tarkista(v, MUISTI, TIEDOSTOT), (v, []))

    def test_perakkaiset_viitteet_vaarat_merkitaan_ei_korjata(self):
        v = "A1116 tehtiin [l\u00e4hde: %s] [l\u00e4hde: %s]." % (KOMPASSI, FAKTAT)
        t, h = lv.tarkista(v, MUISTI, TIEDOSTOT)
        self.assertEqual(t, v[:-1] + " (l\u00e4hde v\u00e4\u00e4r\u00e4: A1116 ei ole tiedostossa, oikea "
                         "todenn\u00e4k\u00f6isesti %s)." % POHDINTA)
        self.assertEqual(h[0]["viite"], "%s, %s" % (KOMPASSI, FAKTAT))

    def test_useita_ehdokkaita_merkitaan(self):
        muisti = MUISTI + osa("kirjasto.md", "A1116 mainittu my\u00f6s t\u00e4\u00e4ll\u00e4")
        v = "A1116 tehtiin [l\u00e4hde: %s]." % KOMPASSI
        t, h = lv.tarkista(v, muisti, TIEDOSTOT + ["kirjasto.md"])
        self.assertIn("oikea todenn\u00e4k\u00f6isesti %s, kirjasto.md)" % POHDINTA, t)
        self.assertEqual(h[0]["tila"], "vaara")

    def test_ehdokas_vain_kehotteen_tiedostoista(self):
        v = "A1116 tehtiin [l\u00e4hde: %s]." % KOMPASSI
        t, h = lv.tarkista(v, MUISTI, [KOMPASSI, FAKTAT])
        self.assertIn("ei ole tiedostossa eik\u00e4 muualla muistissa", t)

    def test_vaite_rajautuu_riviin(self):
        v = "A1116 on tuorein.\nKoe on 7.12. [l\u00e4hde: %s]." % KOMPASSI
        self.assertEqual(lv.tarkista(v, MUISTI, TIEDOSTOT), (v, []))

    def test_kelvoton_syote(self):
        self.assertEqual(lv.tarkista(None, MUISTI), (None, []))
        self.assertEqual(lv.tarkista("teksti", None), ("teksti", []))
        self.assertEqual(lv.tarkista("A1116 [l\u00e4hde: x.md]", "ei otsikoita"), ("A1116 [l\u00e4hde: x.md]", []))


class Vuosi(unittest.TestCase):
    """Paivamaaran vuosi: 26.11.2025 ei ole sama kuin 26.11.2026."""
    X, Y, Z = "x.md", "y.md", "z.md"

    def test_avain_sisaltaa_vuoden(self):
        self.assertEqual([x[2] for x in lv.tunnisteet("26.11.2025, 2026-11-26 ja 7.12.")],
                         [(26, 11, 2026), (26, 11, 2025), (7, 12, None)])

    def test_esiintyy_vuoden_mukaan(self):
        t = ("pvm", "26.11.2025", (26, 11, 2025))
        self.assertTrue(lv._esiintyy(t, "pidettiin 26.11.2025"))
        self.assertTrue(lv._esiintyy(t, "pidettiin 2025-11-26"))
        self.assertTrue(lv._esiintyy(t, "pidettiin 26.11. klo 8"))          # vuodeton ei ole ristiriita
        self.assertFalse(lv._esiintyy(t, "pidettiin 26.11.2026"))
        self.assertFalse(lv._esiintyy(t, "pidettiin 2026-11-26"))
        self.assertFalse(lv._esiintyy(t, "pidettiin 26.11. klo 8", tarkka=True))   # ehdokkaaksi vuosi vaaditaan

    def test_oikea_vuosi_ei_muutosta(self):
        muisti = osa(self.X, "Koe 26.11.2025.") + osa(self.Y, "Koe 26.11.2026.")
        v = "Koe pidettiin 26.11.2025 [l\u00e4hde: %s]." % self.X
        self.assertEqual(lv.tarkista(v, muisti, [self.X, self.Y]), (v, []))

    def test_vaara_vuosi_ei_kelpaa_ehdokkaaksi(self):
        # vanha vertailu ohitti vuoden: A1200 ja 26.11. loytyivat Y:sta, joten oikea viite "korjattiin" Y:hyn
        muisti = osa(self.X, "Koe 26.11.2025.") + osa(self.Y, "A1200 tehtiin 26.11.2026.")
        v = "A1200 tehtiin 26.11.2025 [l\u00e4hde: %s]." % self.X
        t, h = lv.tarkista(v, muisti, [self.X, self.Y])
        self.assertIn("[l\u00e4hde: %s] (l\u00e4hde v\u00e4\u00e4r\u00e4: A1200 ei ole tiedostossa eik\u00e4 muualla "
                      "muistissa)" % self.X, t)
        self.assertNotIn("[l\u00e4hde: %s]" % self.Y, t)
        self.assertEqual((h[0]["tila"], h[0]["ehdokkaat"]), ("vaara", []))

    def test_2025_vs_2026_korjataan_oikean_vuoden_tiedostoon(self):
        muisti = osa(self.X, "Koe 2026-11-26.") + osa(self.Y, "Koe 26.11.2025.") + osa(self.Z, "Koe 26.11.2026.")
        v = "Koe pidettiin 26.11.2025 [l\u00e4hde: %s]." % self.X
        t, h = lv.tarkista(v, muisti, [self.X, self.Y, self.Z])
        self.assertIn("[l\u00e4hde: %s] (palvelin korjasi l\u00e4hteen: 26.11.2025 ei ole tiedostossa %s)"
                      % (self.Y, self.X), t)
        self.assertEqual(h[0]["ehdokkaat"], [self.Y])

    def test_vuodeton_vaite_vain_merkitaan(self):
        muisti = osa(self.X, "Koe 7.12.") + osa(self.Y, "A1200 tehtiin 26.11.2026.")
        v = "A1200 tehtiin 26.11. [l\u00e4hde: %s]." % self.X
        t, h = lv.tarkista(v, muisti, [self.X, self.Y])
        self.assertIn("[l\u00e4hde: %s] (l\u00e4hde v\u00e4\u00e4r\u00e4: A1200, 26.11. ei ole tiedostossa, oikea "
                      "todenn\u00e4k\u00f6isesti %s)" % (self.X, self.Y), t)
        self.assertEqual(h[0]["tila"], "vaara")


class Poikkeus(unittest.TestCase):
    """chat.lahteiden_sisalto ei kaada vastausta millaan poikkeuksella, eika kirjoita sisaltoa lokiin."""

    def test_mika_tahansa_poikkeus_palauttaa_alkuperaisen(self):
        v = "A1116 SALAINEN-SISALTO [l\u00e4hde: %s]." % KOMPASSI
        for virhe in (RuntimeError("SALAINEN-SISALTO"), KeyError("SALAINEN-SISALTO"), IndexError("x"),
                      AttributeError("x"), RecursionError("x")):
            def kaatuu(*a, **k):
                raise virhe
            loki = io.StringIO()
            with mock.patch.object(lv, "tarkista", kaatuu), contextlib.redirect_stderr(loki):
                self.assertEqual(chat.lahteiden_sisalto(v, MUISTI, TIEDOSTOT), (v, []))
            self.assertIn("lahdetarkistus ohitettu (%s)" % type(virhe).__name__, loki.getvalue())
            self.assertNotIn("SALAINEN", loki.getvalue())


class OikeaMuisti(unittest.TestCase):
    """Muisti agenttidata_kehote.muodosta-funktiolla, kuten yksityisessa tilassa."""

    def test_tapaus_26_11(self):
        with tempfile.TemporaryDirectory() as d:
            ad = Path(d)
            (ad / ".git").mkdir()
            (ad / "kompassi.md").write_text("# Kompassi\nAivo-koe 7.12.\n", encoding="utf-8")
            (ad / "faktat.md").write_text("# Faktat\nkontti 122\n", encoding="utf-8")
            (ad / "pohdinta-vastaukset.md").write_text(
                "# Pohdinta\n- **A1115** 25.11. jotain\n- **A1116** 26.11. klo 8.41 tuorein\n", encoding="utf-8")
            muisti, tiedostot = ak.muodosta(str(ad), R, 300_000, 120_000, nyt=datetime.now(timezone.utc))
        self.assertIn(POHDINTA, tiedostot)
        v = "Tuorein A-p\u00e4\u00e4t\u00f6s on A1116 (26.11. klo 8.41) [l\u00e4hde: %s]." % KOMPASSI
        v, tunn = chat.tarkista_lahteet(v, tiedostot)
        self.assertEqual(tunn, [])                          # olemassaolo riitti ennen tata muutosta
        t, h = chat.lahteiden_sisalto(v, muisti, tiedostot)
        # paivamaarasta puuttuu vuosi: ei automaattista korjausta, vain merkinta ehdokkaineen
        self.assertIn("[l\u00e4hde: %s] (l\u00e4hde v\u00e4\u00e4r\u00e4: A1116, 26.11. ei ole tiedostossa, oikea "
                      "todenn\u00e4k\u00f6isesti %s)" % (KOMPASSI, POHDINTA), t)
        self.assertEqual((h[0]["tila"], h[0]["ehdokkaat"]), ("vaara", [POHDINTA]))
        # ilman paivamaaraa A-numero riittaa korjaukseen
        v2 = "Tuorein A-p\u00e4\u00e4t\u00f6s on A1116 [l\u00e4hde: %s]." % KOMPASSI
        t2, h2 = chat.lahteiden_sisalto(v2, muisti, tiedostot)
        self.assertIn("[l\u00e4hde: %s] (palvelin korjasi" % POHDINTA, t2)
        self.assertEqual(h2[0]["tila"], "korjattu")


def _pohdinta(n, alku=1):
    rivit = ["# Pohdinta-vastaukset", ""]
    for i in range(alku, alku + n):
        rivit.append("- **A%d (23.11.):** Tony: \"p\u00e4\u00e4t\u00f6s numero %d\" -> kirjattu." % (i, i))
    return "\n".join(rivit) + "\n"


OSITTAINEN = osa(POHDINTA, ak.OSITTAIN_ALKU + "vain tiedoston loppu: 2 viimeist\u00e4 A-merkint\u00e4\u00e4)\n"
                 "- **A1140** (29.11.): jotain\n- **A1141** (29.11.): tuorein")
MUISTI_OSITTAIN = (osa(KOMPASSI, "# Kompassi\nTavoite: Aivo-koe 7.12. Painopiste A1001.")
                   + osa(FAKTAT, "# Faktat\nKutsuraja 4 per viesti.") + OSITTAINEN)


class Osittainen(unittest.TestCase):
    """Tapaus 29.11.2026: viitattu tiedosto oli muistiotteessa vain osittain (pohdinta-vastausten loppu)."""

    def test_vakio_sama_kuin_kehotteessa(self):
        self.assertEqual(lv.OSITTAIN_ALKU, ak.OSITTAIN_ALKU)

    def test_osittaiset_tunnistetaan(self):
        self.assertEqual(lv.osittaiset(lv.jasenna_muisti(MUISTI_OSITTAIN)), {POHDINTA})
        self.assertEqual(lv.osittaiset(lv.jasenna_muisti(MUISTI)), set())

    def test_osittainen_tiedosto_uusi_merkinta(self):
        v = "Koulu on JS-perusteet (A1135) [l\u00e4hde: %s]." % POHDINTA
        t, h = lv.tarkista(v, MUISTI_OSITTAIN)
        self.assertIn("[l\u00e4hde: %s] (A1135 ei mukana muistiotteessa \u2013 tiedosto osittain)" % POHDINTA, t)
        self.assertNotIn("v\u00e4\u00e4r\u00e4", t)
        self.assertNotIn("EI L\u00d6YDY", t)
        self.assertEqual(h, [{"viite": POHDINTA, "tunnisteet": ["A1135"], "tila": "osittain", "ehdokkaat": []}])

    def test_kokonainen_tiedosto_vanha_merkinta(self):
        v = "Koulu on JS-perusteet (A1135) [l\u00e4hde: %s]." % POHDINTA
        t, h = lv.tarkista(v, MUISTI)
        self.assertIn("(l\u00e4hde v\u00e4\u00e4r\u00e4: A1135 ei ole tiedostossa eik\u00e4 muualla muistissa)", t)
        self.assertEqual(h[0]["tila"], "vaara")

    def test_korjaus_yksiselitteiseen_ehdokkaaseen_ennallaan(self):
        # A1001 on vain kompassissa: viite osittaiseen pohdintaan korjataan kuten ennenkin
        t, h = lv.tarkista("Painopiste on A1001 [l\u00e4hde: %s]." % POHDINTA, MUISTI_OSITTAIN)
        self.assertIn("[l\u00e4hde: %s] (palvelin korjasi l\u00e4hteen: A1001 ei ole tiedostossa %s)"
                      % (KOMPASSI, POHDINTA), t)
        self.assertEqual(h[0]["tila"], "korjattu")

    def test_osittainen_ryhmaviite_ehdokkaineen(self):
        v = "Painopiste on A1001 [l\u00e4hde: %s] [l\u00e4hde: %s]." % (POHDINTA, FAKTAT)
        t, h = lv.tarkista(v, MUISTI_OSITTAIN)
        self.assertIn("A1001 ei mukana muistiotteessa \u2013 tiedosto osittain; l\u00f6ytyy tiedostosta %s" % KOMPASSI, t)
        self.assertEqual((h[0]["tila"], h[0]["ehdokkaat"]), ("osittain", [KOMPASSI]))


class Tarkenne(unittest.TestCase):
    """Tapaus 29.11.2026: malli kirjoitti A-numeron viitteen sisaan: [lahde: agenttidata/pohdinta-vastaukset.md, A1141].
    tarkista_lahteet vertasi koko tekstia tiedostonimiin ja merkitsi viitteen "EI LOYDY MUISTISTA"."""

    def test_erota_viite(self):
        self.assertEqual(lv.erota_viite("%s, A1141" % POHDINTA, TIEDOSTOT), (POHDINTA, "A1141"))
        self.assertEqual(lv.erota_viite("%s; 29.11." % POHDINTA, TIEDOSTOT), (POHDINTA, "29.11."))
        self.assertEqual(lv.erota_viite(POHDINTA, TIEDOSTOT), (POHDINTA, ""))
        self.assertEqual(lv.erota_viite("keksitty.md, A1", TIEDOSTOT), ("keksitty.md, A1", ""))
        self.assertEqual(lv.erota_viite("%s \u2013 EI L\u00d6YDY MUISTISTA" % POHDINTA, TIEDOSTOT),
                         ("%s \u2013 EI L\u00d6YDY MUISTISTA" % POHDINTA, ""))

    def test_tarkenteellinen_viite_ei_tuntematon(self):
        v = "Tuorein on #492 [l\u00e4hde: %s, A1116]. Toinen [l\u00e4hde: keksitty.md, A1]." % POHDINTA
        t, tunn = chat.tarkista_lahteet(v, TIEDOSTOT)
        self.assertIn("[l\u00e4hde: %s, A1116]." % POHDINTA, t)
        self.assertIn("[l\u00e4hde: keksitty.md, A1 \u2013 EI L\u00d6YDY MUISTISTA]", t)
        self.assertEqual(tunn, ["keksitty.md, A1"])
        t2, h = chat.lahteiden_sisalto(t, MUISTI, TIEDOSTOT)
        self.assertEqual((t2, h), (t, []))

    def test_tarkenteen_tunniste_tarkistetaan(self):
        v = "Tuorein on Venice [l\u00e4hde: %s, A1135]." % POHDINTA
        t, h = lv.tarkista(v, MUISTI)
        self.assertIn("(l\u00e4hde v\u00e4\u00e4r\u00e4: A1135 ei ole tiedostossa eik\u00e4 muualla muistissa)", t)
        t, h = lv.tarkista(v, MUISTI_OSITTAIN)
        self.assertIn("(A1135 ei mukana muistiotteessa \u2013 tiedosto osittain)", t)

    def test_korjaus_sailyttaa_tarkenteen(self):
        t, h = lv.tarkista("Painopiste [l\u00e4hde: %s, A1001]." % POHDINTA, MUISTI)
        self.assertIn("[l\u00e4hde: %s, A1001] (palvelin korjasi l\u00e4hteen: A1001 ei ole tiedostossa %s)"
                      % (KOMPASSI, POHDINTA), t)
        self.assertEqual(h[0]["tila"], "korjattu")

    def test_itsetarkistus_nostaa_tarkenteellisen_lahteen(self):
        self.assertIn(POHDINTA, it._viitteet("x [l\u00e4hde: %s, A1141]" % POHDINTA))


class YksityinenMuistiKetju(unittest.TestCase):
    """Koko ketju kuten /api/viesti yksityisessa tilassa: chat.yksityinen_muisti (agenttidata_kehote.muodosta oikealla
    kopiolla) -> tarkista_lahteet -> lahteiden_sisalto. Ei mallikutsua (malli-parametri vain rajan laskentaan)."""

    def rakenna(self, malli):
        from types import SimpleNamespace
        from aivo import yhdistelma
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            ad, kirjasto, kor = r / "ad", r / "kirjasto", r / "kor"
            for k in (ad / ".git", kirjasto, kor):
                k.mkdir(parents=True)
            (ad / "kompassi.md").write_text("# Kompassi\nAivo-koe 7.12.\n", encoding="utf-8")
            (ad / "faktat.md").write_text("# Faktat\nkontti 122\n", encoding="utf-8")
            (ad / "pohdinta-vastaukset.md").write_text(_pohdinta(2000), encoding="utf-8")
            tila = SimpleNamespace(agenttidata=str(ad), yks_muisti=str(kirjasto), yks_tiivistelmat=None,
                                   korjaukset=str(kor), odottavat_ehdotustiedostot=lambda: [], muisti_max=40_000,
                                   roolit={}, tarkista_yks=None)
            with contextlib.redirect_stderr(io.StringIO()):
                return chat.yksityinen_muisti(tila, "mit\u00e4 p\u00e4\u00e4tettiin?", [], "ohjeet", malli,
                                              yhdistelma.OLETUS)

    def tarkista(self, malli):
        muisti, tiedostot = self.rakenna(malli)
        self.assertIn(POHDINTA, tiedostot)
        self.assertEqual(lv.osittaiset(lv.jasenna_muisti(muisti)), {POHDINTA})
        v = ("Uusin on A2000 [l\u00e4hde: %s, A2000]. Vanha A15 [l\u00e4hde: %s]. Keksitty A9999 [l\u00e4hde: %s]."
             % (POHDINTA, POHDINTA, KOMPASSI))
        v, tunn = chat.tarkista_lahteet(v, tiedostot)
        self.assertEqual(tunn, [])
        t, h = chat.lahteiden_sisalto(v, muisti, tiedostot)
        self.assertIn("Uusin on A2000 [l\u00e4hde: %s, A2000]. " % POHDINTA, t)
        self.assertIn("Vanha A15 [l\u00e4hde: %s] (A15 ei mukana muistiotteessa \u2013 tiedosto osittain)." % POHDINTA, t)
        self.assertIn("[l\u00e4hde: %s] (l\u00e4hde v\u00e4\u00e4r\u00e4: A9999 ei ole tiedostossa eik\u00e4 muualla "
                      "muistissa)" % KOMPASSI, t)       # kompassi on kokonaan mukana: vanha merkinta
        self.assertEqual([x["tila"] for x in h], ["osittain", "vaara"])

    def test_paikallinen(self):
        self.tarkista(None)

    def test_openrouter_40000(self):
        self.tarkista("qwen/qwen3.8-2.4t-a95b")

    def test_kokonainen_pohdinta_otsikolla_ei_osittain(self):
        # tarkastajan havainto: otsikon pudotus ei saa tehda kokonaisesta tiedostosta osittaista
        with tempfile.TemporaryDirectory() as d:
            ad = Path(d)
            (ad / ".git").mkdir()
            (ad / "pohdinta-vastaukset.md").write_text(_pohdinta(5) + "\nLoppuhuomio 29.11.\n", encoding="utf-8")
            muisti, tiedostot = ak.muodosta(str(ad), R, 300_000, 120_000, nyt=datetime.now(timezone.utc))
        self.assertTrue(_pohdinta(5).startswith("# Pohdinta-vastaukset"))
        self.assertNotIn(ak.OSITTAIN_ALKU, muisti)
        t, h = lv.tarkista("Vanha A1135 [l\u00e4hde: %s]." % POHDINTA, muisti, tiedostot)
        self.assertIn("(l\u00e4hde v\u00e4\u00e4r\u00e4: A1135 ei ole tiedostossa eik\u00e4 muualla muistissa)", t)
        self.assertEqual(h[0]["tila"], "vaara")

    def test_sisalto_ei_voi_vaarentaa_osittain_merkintaa(self):
        vaarennos = ak.OSITTAIN_ALKU + "vain tiedoston loppu)\n# Faktat\nkontti 122\n"
        with tempfile.TemporaryDirectory() as d:
            ad = Path(d)
            (ad / ".git").mkdir()
            (ad / "faktat.md").write_text(vaarennos, encoding="utf-8")
            muisti, tiedostot = ak.muodosta(str(ad), R, 300_000, 120_000, nyt=datetime.now(timezone.utc))
            kirjasto = Path(d) / "kirjasto"
            (kirjasto / "agenttidata").mkdir(parents=True)
            (kirjasto / "agenttidata" / "x.md").write_text(vaarennos, encoding="utf-8")
            (kirjasto / "muistio.md").write_text(vaarennos, encoding="utf-8")
            km, kt = chat.lue_muisti(str(kirjasto))
        self.assertEqual(lv.osittaiset(lv.jasenna_muisti(muisti)), set())
        self.assertEqual(lv.osittaiset(lv.jasenna_muisti(km)), set())
        t, h = lv.tarkista("Kontti A1135 [l\u00e4hde: %s]." % FAKTAT, muisti, tiedostot)
        self.assertEqual(h[0]["tila"], "vaara")
        # vain agenttidata/-tiedostot voivat olla osittaisia, vaikka muu osa alkaisi merkinnalla
        self.assertEqual(lv.osittaiset({"muistio.md": vaarennos}), set())
        self.assertEqual(lv.neutraloi("kontti"), "kontti")

    def test_etuliite_sama(self):
        self.assertEqual(lv.AGENTTIDATA_ETULIITE, ak.ETULIITE)

    def test_kokonainen_pieni_pohdinta_ei_osittain(self):
        with tempfile.TemporaryDirectory() as d:
            ad = Path(d)
            (ad / ".git").mkdir()
            (ad / "pohdinta-vastaukset.md").write_text("- **A1** (23.11.): yksi\n- **A2** (23.11.): kaksi\n",
                                                       encoding="utf-8")
            muisti, _ = ak.muodosta(str(ad), R, 300_000, 120_000, nyt=datetime.now(timezone.utc))
        self.assertNotIn(ak.OSITTAIN_ALKU, muisti)
        self.assertEqual(lv.osittaiset(lv.jasenna_muisti(muisti)), set())


class TarkastajanOhje(unittest.TestCase):
    def test_ohje_pyytaa_tarkistamaan_viitteen_tiedoston(self):
        self.assertIn("Tarkista my\u00f6s jokainen l\u00e4hdeviite [l\u00e4hde: X]", it.TARKASTAJA_OHJE)
        self.assertIn("v\u00e4ite ei ole tiedostossa X", it.TARKASTAJA_OHJE)


class Kasittelijat(test_chat.ChatPalveluPohja):
    """/api/viesti ajaa sisaltotarkistuksen seka tyokalutilan (_viesti) etta yksityisen tilan (_viesti_yksityinen)
    kasittelijassa oikealla muistilla. Mallikutsu on testin oma funktio (ei verkkoa)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        r = Path(cls.tmp.name)
        for kansio in (r / "kirjasto", r / "yks" / "muisti"):
            (kansio / "kompassi.md").write_text("# Kompassi\nAivo-koe 7.12.\n", encoding="utf-8")
            (kansio / "pohdinta.md").write_text("# Pohdinta\n- A1116 tuorein p\u00e4\u00e4t\u00f6s\n", encoding="utf-8")

    def setUp(self):
        self.kutsut = []
        alkuperainen = lv.tarkista

        def tallentava(vastaus, muisti, tiedostot=None):
            self.kutsut.append((muisti, list(tiedostot or [])))
            return alkuperainen(vastaus, muisti, tiedostot)
        p = mock.patch.object(lv, "tarkista", tallentava)
        p.start()
        self.addCleanup(p.stop)

    def tarkista_tila(self, tila):
        _, _, v = self.viesti(tila, "mik\u00e4 on tuorein?", "Tuorein on A1116 [l\u00e4hde: kompassi.md].")
        self.assertEqual(len(self.kutsut), 1, tila)
        muisti, tiedostot = self.kutsut[0]
        self.assertIn("### TIEDOSTO: pohdinta.md", muisti)
        self.assertIn("pohdinta.md", tiedostot)
        self.assertIn("[l\u00e4hde: pohdinta.md] (palvelin korjasi l\u00e4hteen: A1116 ei ole tiedostossa kompassi.md)",
                      v["vastaus"])
        self.assertEqual(v["lahdekorjaukset"], [{"viite": "kompassi.md", "tunnisteet": ["A1116"], "tila": "korjattu",
                                                 "ehdokkaat": ["pohdinta.md"]}])

    def test_tyokalutila(self):
        self.tarkista_tila("tyokalu")

    def test_yksityinen_tila(self):
        self.tarkista_tila("yksityinen")

    def test_tarkenteellinen_viite_kasittelijassa(self):
        for tila in ("tyokalu", "yksityinen"):
            _, _, v = self.viesti(tila, "mik\u00e4 on tuorein?", "Tuorein on A1116 [l\u00e4hde: pohdinta.md, A1116].")
            self.assertEqual(v["vastaus"], "Tuorein on A1116 [l\u00e4hde: pohdinta.md, A1116].", tila)
            self.assertEqual(v["tuntemattomia_lahteita"], 0, tila)
            self.assertNotIn("lahdekorjaukset", v)

    def test_kaatuva_tarkistus_ei_kaada_vastausta(self):
        def kaatuu(*a, **k):
            raise RuntimeError("x")
        for tila in ("tyokalu", "yksityinen"):
            with mock.patch.object(lv, "tarkista", kaatuu), contextlib.redirect_stderr(io.StringIO()):
                _, _, v = self.viesti(tila, "hei", "Tuorein on A1116 [l\u00e4hde: kompassi.md].")
            self.assertEqual(v["vastaus"], "Tuorein on A1116 [l\u00e4hde: kompassi.md].", tila)
            self.assertNotIn("lahdekorjaukset", v)


if __name__ == "__main__":
    unittest.main()
