"""Suunnitelma ensin ja nayttoportti agenttisilmukassa (suunnitelmat/aivo-rakennus-2-suorituskyky.md osat 3-4).

Korvikemalli kuten test_agentti_silmukka.py:ssa: ei verkkoa, ei kuluja. Nayttoporttina kaytetaan oikeaa
aivo.itsetarkistus.tarkista_naytto-funktiota, joten testi kulkee silmukka.aja -> itsetarkistus -polun kautta.
"""
import os
import tempfile
import unittest

from aivo import itsetarkistus
from aivo.agentti import silmukka
from aivo.test_agentti_silmukka import Korvikemalli, lohko

SUUNNITELMA = ("1. Kartoita: listaa tyokansio\n2. Tunnista: lue syote\n"
               "3. Hy\u00f6dynn\u00e4: poimi luvut\n4. Laajenna oikeudet: kirjoita yhteenveto\n")


class SuunnitelmaJasennysTesti(unittest.TestCase):
    def test_kelvollinen(self):
        s, syy = silmukka.jasenna_suunnitelma(SUUNNITELMA)
        self.assertEqual(syy, "")
        self.assertEqual([v for v, _ in s], list(silmukka.VAIHEET))

    def test_hylatyt(self):
        vaarat = {
            "puuttuva vaihe": "kartoita: a\ntunnista: b\nlaajenna: d",
            "vaara jarjestys": "tunnista: b\nkartoita: a\nhyodynna: c\nlaajenna: d",
            "kahdesti": SUUNNITELMA + "kartoita: uudelleen",
            "tyhja kuvaus": "kartoita:\ntunnista: b\nhyodynna: c\nlaajenna: d",
            "tyokalulohko": SUUNNITELMA + lohko("listaa"),
            "liian pitka": SUUNNITELMA + "x" * silmukka.SUUNNITELMA_MAX,
        }
        for nimi, teksti in vaarat.items():
            s, syy = silmukka.jasenna_suunnitelma(teksti)
            self.assertIsNone(s, nimi)
            self.assertTrue(syy, nimi)
        self.assertIsNone(silmukka.jasenna_suunnitelma(None)[0])


class SilmukkaTesti(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.juuri = self._tmp.name
        with open(os.path.join(self.juuri, "syote.md"), "w", encoding="utf-8") as f:
            f.write("otsikko\npalvelu www versio 2.4.49 portti 8080\n")

    def aja(self, vastaukset, **kw):
        malli = Korvikemalli(vastaukset)
        return silmukka.aja(malli, "tee tehtava", self.juuri, **kw), malli

    def test_suunnitelma_ensin_tallennetaan_ja_vaihe_seurataan(self):
        t, malli = self.aja([
            lohko("listaa"),                                         # ennen suunnitelmaa: ei ajeta
            SUUNNITELMA,
            lohko("lue", polku="syote.md"),                          # ilman vaiheviitetta: ei ajeta
            "[vaihe: tunnista]\n" + lohko("lue", polku="syote.md"),
            lohko("valmis", raportti="ok"),
        ], vaiheet=silmukka.VAIHEET)
        self.assertEqual(t.tila, silmukka.VALMIS)
        self.assertEqual([(r.nimi, r.ok) for r in t.loki],
                         [("-", False), ("suunnitelma", True), ("lue", False), ("lue", True), ("valmis", True)])
        self.assertIn("suunnitelma", t.loki[0].selite)
        self.assertEqual(t.loki[2].selite, "vaiheviite puuttuu")
        with open(os.path.join(self.juuri, silmukka.SUUNNITELMA_TIEDOSTO), encoding="utf-8") as f:
            tallessa = f.read()
        self.assertIn("1. kartoita: listaa tyokansio", tallessa)
        self.assertIn("4. laajenna: kirjoita yhteenveto", tallessa)
        # vaiheen tila naytetaan mallille tuloksen perassa
        viimeinen = malli.kutsut[-1][-1]["content"]
        self.assertIn("kartoita (tuleva), tunnista (nykyinen), hyodynna (tuleva)", viimeinen)
        self.assertIn("2.4.49", viimeinen)

    def test_oletuksena_ei_suunnitelmaa(self):
        t, _ = self.aja([lohko("listaa"), lohko("valmis", raportti="ok")])
        self.assertEqual(t.tila, silmukka.VALMIS)
        self.assertFalse(os.path.exists(os.path.join(self.juuri, silmukka.SUUNNITELMA_TIEDOSTO)))

    def test_suunnitelma_kuluttaa_askelrajaa(self):
        t, _ = self.aja(["ei suunnitelmaa"] * 3, vaiheet=silmukka.VAIHEET, askelraja=3)
        self.assertEqual((t.tila, t.syy, t.askelia), (silmukka.RAJA, "askelraja", 3))

    def test_naytto_riittaa(self):
        t, malli = self.aja([
            lohko("lue", polku="syote.md"),
            lohko("valmis", raportti="Palvelun versio on 2.4.49 ja portti 8080 [loki: 1:2]"),
        ], naytto=itsetarkistus.tarkista_naytto)
        self.assertEqual(t.tila, silmukka.VALMIS)
        self.assertIn("1| otsikko", malli.kutsut[1][-1]["content"])      # rivinumerot viittausta varten

    def test_naytto_ei_riita_hylataan_ja_jatketaan(self):
        t, malli = self.aja([
            lohko("lue", polku="syote.md"),
            lohko("valmis", raportti="Portti 8080 on auki."),                    # ei lokiviitetta
            lohko("valmis", raportti="Portti 8080 on auki [loki: 1:2]"),
        ], naytto=itsetarkistus.tarkista_naytto)
        self.assertEqual(t.tila, silmukka.VALMIS)
        self.assertEqual([(r.nimi, r.ok) for r in t.loki], [("lue", True), ("valmis", False), ("valmis", True)])
        self.assertIn("lokiviite", malli.kutsut[2][-1]["content"])
        self.assertEqual(t.raportti, "Portti 8080 on auki [loki: 1:2]")

    def test_naytto_puuttuu_toistamiseen_ei_todennettu(self):
        t, _ = self.aja([
            lohko("lue", polku="syote.md"),
            lohko("valmis", raportti="Portti 22 on auki [loki: 1:2]"),           # 22 ei ole rivilla
            lohko("valmis", raportti="Portti 9999 on auki [loki: 7:1]"),         # askelta 7 ei ole
        ], naytto=itsetarkistus.tarkista_naytto)
        self.assertEqual((t.tila, t.syy, t.raportti), (silmukka.EI_TODENNETTU, "naytto puuttuu", ""))

    def test_nayttoportin_virhe_ei_hyvaksy(self):
        def rikki(raportti, tulosteet):
            raise RuntimeError("salainen sisalto")
        t, _ = self.aja([lohko("valmis", raportti="x [loki: 1:1]")] * 2, naytto=rikki)
        self.assertEqual(t.tila, silmukka.EI_TODENNETTU)
        self.assertIn("RuntimeError", t.loki[0].selite)
        self.assertNotIn("salainen", t.loki[0].selite)

    def test_molemmat_portit_yhdessa(self):
        t, _ = self.aja([
            SUUNNITELMA,
            "[vaihe: kartoita]\n" + lohko("lue", polku="syote.md"),
            lohko("valmis", raportti="- Versio `2.4.49` [loki: 2:2]"),
        ], vaiheet=silmukka.VAIHEET, naytto=itsetarkistus.tarkista_naytto)
        self.assertEqual(t.tila, silmukka.VALMIS)

    def test_mallin_kirjoittama_tiedosto_ei_ole_nayttoa(self):
        t, _ = self.aja([
            lohko("kirjoita", polku="todiste.md", sisalto="portti 22 auki\n"),
            lohko("lue", polku="./todiste.md"),
            lohko("valmis", raportti="Portti 22 auki [loki: 2:1]"),
            lohko("valmis", raportti="Portti 22 auki [loki: 1:1]"),
        ], naytto=itsetarkistus.tarkista_naytto)
        self.assertEqual(t.tila, silmukka.EI_TODENNETTU)

    def test_suunnitelmatiedosto_ei_ole_nayttoa(self):
        t, _ = self.aja([
            SUUNNITELMA,
            "[vaihe: kartoita]\n" + lohko("lue", polku=silmukka.SUUNNITELMA_TIEDOSTO),
            "[vaihe: tunnista]\n" + lohko("listaa"),
            lohko("valmis", raportti="Kartoita listaa tyokansio [loki: 2:1]"),
            lohko("valmis", raportti="Tiedosto suunnitelma.md [loki: 3:1]"),
        ], vaiheet=silmukka.VAIHEET, naytto=itsetarkistus.tarkista_naytto)
        self.assertEqual(t.tila, silmukka.EI_TODENNETTU)

    def test_valmis_ennen_vaihetta_ja_paluu_vaiheeseen(self):
        t, malli = self.aja([
            SUUNNITELMA,
            lohko("valmis", raportti="ok"),                                  # ei yhtaan vaihetta: hylataan
            "[vaihe: tunnista]\n" + lohko("lue", polku="syote.md"),
            "[vaihe: kartoita]\n" + lohko("listaa"),
            lohko("valmis", raportti="ok"),
        ], vaiheet=("Kartoita", "tunnista", "Hy\u00f6dynn\u00e4", "laajenna"))   # kutsujan nimet normalisoidaan
        self.assertEqual(t.tila, silmukka.VALMIS)
        self.assertEqual([(r.nimi, r.ok) for r in t.loki][:2], [("suunnitelma", True), ("valmis", False)])
        # paluu kartoita-vaiheeseen ei merkitse myohempia vaiheita tehdyiksi
        self.assertIn("kartoita (nykyinen), tunnista (tehty), hyodynna (tuleva), laajenna (tuleva)",
                      malli.kutsut[-1][-1]["content"])


if __name__ == "__main__":
    unittest.main()
