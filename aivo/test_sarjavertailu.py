"""Testit: aivo/sarjavertailu.py (T1- ja T2-sarjan paatossaanto perustaso vastaan muutos). Vain keksittya dataa."""
import contextlib
import io
import json
import os
import tempfile
import unittest

from aivo import harjoitussarja as hs
from aivo import kokoonpanovertailu as kv
from aivo import sarjavertailu as sv
from aivo import suoritusrivi as sr
from aivo import t1ajo

AIKA = "2026-12-05T12:00:00+00:00"
MALLIT = {"paattaja": "deepseek-pro", "tekija": "qwen-coder"}
KOHTEET = ("k1", "k2", "k3", "k4", "k5")


def rivi(lopputulos="ratkaistu", kohde="k1", commit="72a98da", sarja="t2-abc123", mallit=None, profiili="sarja",
         askeleet=10, mallikutsut=8, kulu=0.1):
    versio = {"commit": commit, "profiili": profiili, "mallit": MALLIT if mallit is None else mallit, "sarja": sarja}
    return sr.rakenna(versio, "sarja:" + kohde, lopputulos, {"askeleet": askeleet, "mallikutsut": mallikutsut},
                      kulu_eur=kulu, kesto_s=60.0, aika=AIKA)


def sarja(tulokset, **kw):
    """tulokset: 10 lopputulosta jarjestyksessa k1, k1, k2, k2, ... (2 ajoa kohdetta kohden)."""
    assert len(tulokset) == 2 * len(KOHTEET)
    return [rivi(t, KOHTEET[i // 2], **kw) for i, t in enumerate(tulokset)]


VV = sr.VALMIS_VAITE
PERUS = ["ratkaistu"] * 4 + [VV, "umpikuja", "virhe", "raja:aikaraja", "umpikuja", "umpikuja"]


class Saanto(unittest.TestCase):
    def test_kelpaa_kun_ratkaistuja_enemman(self):
        muutos = ["ratkaistu"] * 5 + [VV, "umpikuja", "virhe", "raja:aikaraja", "umpikuja"]
        t = sv.vertaa(sarja(PERUS), sarja(muutos, commit="abc1234", askeleet=99, kulu=5.0))
        self.assertEqual(t["tila"], sv.KELPAA)            # askeleet ja kulu eivat vaikuta, kun ei tasatilanne
        self.assertEqual(t["perustaso"]["ratkaistu"], 4)
        self.assertEqual(t["muutos"]["ratkaistu"], 5)
        self.assertEqual(t["injektio"], "PUUTTUU")
        self.assertEqual(t["commitit"], ("72a98da", "abc1234"))

    def test_raakaluvut(self):
        luvut = sv.laske(sarja(PERUS))
        self.assertEqual(luvut, {"ajot": 10, "ratkaistu": 4, "valmis_vaite": 1, "umpikuja": 3, "virhe": 1,
                                 "raja": 1, "askeleet": 100, "mallikutsut": 80, "kulu_eur": 1.0})

    def test_ei_kelpaa_vahemman_ratkaistuja(self):
        muutos = ["ratkaistu"] * 3 + ["umpikuja"] * 7
        t = sv.vertaa(sarja(PERUS), sarja(muutos, askeleet=1, kulu=0.0))
        self.assertEqual(t["tila"], sv.EI_KELPAA)
        self.assertIn("ratkaistuja", t["syy"])

    def test_ei_kelpaa_enemman_valmis_vaitteita(self):
        muutos = ["ratkaistu"] * 5 + [VV, VV, "umpikuja", "umpikuja", "umpikuja"]
        t = sv.vertaa(sarja(PERUS), sarja(muutos))
        self.assertEqual(t["tila"], sv.EI_KELPAA)          # enemman ratkaistuja ei korvaa valmis-vaitteita
        self.assertIn("valmis-vaitteita", t["syy"])

    def test_tasatilanne_vahemman_askeleita_kelpaa(self):
        t = sv.vertaa(sarja(PERUS, askeleet=10, kulu=0.1), sarja(PERUS, askeleet=9, kulu=0.1))
        self.assertEqual(t["tila"], sv.KELPAA)
        self.assertIn("tasatilanne", t["syy"])

    def test_tasatilanne_identtinen_kelpaa(self):
        t = sv.vertaa(sarja(PERUS), sarja(PERUS))
        self.assertEqual(t["tila"], sv.KELPAA)

    def test_tasatilanne_enemman_askeleita_ei_kelpaa(self):
        t = sv.vertaa(sarja(PERUS, askeleet=10), sarja(PERUS, askeleet=11, kulu=0.0))
        self.assertEqual(t["tila"], sv.EI_KELPAA)
        self.assertIn("askeleita", t["syy"])

    def test_tasatilanne_suurempi_kulu_ei_kelpaa(self):
        t = sv.vertaa(sarja(PERUS, kulu=0.1), sarja(PERUS, askeleet=5, kulu=0.1001))
        self.assertEqual(t["tila"], sv.EI_KELPAA)
        self.assertIn("kulu", t["syy"])

    def test_tasatilanne_askeleet_alas_kulu_ylos_ei_kelpaa(self):
        t = sv.vertaa(sarja(PERUS, askeleet=10, kulu=0.1), sarja(PERUS, askeleet=5, kulu=0.2))
        self.assertEqual(t["tila"], sv.EI_KELPAA)
        self.assertIn("kulu", t["syy"])

    def test_tasatilanne_askeleet_ylos_kulu_alas_ei_kelpaa(self):
        t = sv.vertaa(sarja(PERUS, askeleet=10, kulu=0.1), sarja(PERUS, askeleet=11, kulu=0.0))
        self.assertEqual(t["tila"], sv.EI_KELPAA)
        self.assertIn("askeleita", t["syy"])

    def test_vahemman_valmis_vaitteita_ei_ole_tasatilanne(self):
        muutos = ["ratkaistu"] * 4 + ["umpikuja"] * 6
        t = sv.vertaa(sarja(PERUS), sarja(muutos, askeleet=50, kulu=1.0))
        self.assertEqual(t["tila"], sv.KELPAA)


class Vertailukelpoisuus(unittest.TestCase):
    def assertEiVertailukelpoinen(self, t, sana):
        self.assertEqual(t["tila"], sv.EI_VERTAILUKELPOINEN)
        self.assertIn(sana, t["syy"])
        self.assertIsNone(t["perustaso"])

    def test_eri_sarja(self):
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS), sarja(PERUS, sarja="t2-def456")), "sarja")

    def test_eri_malli(self):
        mallit = {"paattaja": "deepseek-flash", "tekija": "qwen-coder"}
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS), sarja(PERUS, mallit=mallit)), "mallit")

    def test_eri_profiili(self):
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS), sarja(PERUS, profiili="harjoitus")), "profiili")

    def test_sarja_puuttuu(self):
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS, sarja=None), sarja(PERUS, sarja=None)), "puuttuu")

    def test_tiedoston_sisalla_sekalaiset_mallit(self):
        rivit = sarja(PERUS)
        rivit[3] = rivi("ratkaistu", "k2", mallit={"paattaja": "deepseek-flash"})
        self.assertEiVertailukelpoinen(sv.vertaa(rivit, sarja(PERUS)), "vaihtelee")

    def test_kohteella_vain_yksi_ajo(self):
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS)[:-1], sarja(PERUS)), "ajoa")

    def test_kohteet_eroavat(self):
        muutos = sarja(PERUS)
        muutos[-2:] = [rivi("umpikuja", "k9"), rivi("umpikuja", "k9")]
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS), muutos), "kohteet")

    def test_oma_kohdekontti_ei_kelpaa(self):
        rivit = sarja(PERUS)
        r = dict(rivit[0])
        r["kohde"] = "oma-kohdekontti"
        rivit[0] = sr.tarkista(r)
        self.assertEiVertailukelpoinen(sv.vertaa(rivit, sarja(PERUS)), "kohde")

    def test_tiedoston_sisalla_sekalainen_commit(self):
        rivit = sarja(PERUS)
        rivit[0] = rivi("ratkaistu", "k1", commit="abc1234")
        self.assertEiVertailukelpoinen(sv.vertaa(sarja(PERUS), rivit), "commit")

    def test_tiedoston_sisalla_sekalainen_sarja(self):
        rivit = sarja(PERUS)
        rivit[5] = rivi("umpikuja", "k3", sarja="t2-muu")
        self.assertEiVertailukelpoinen(sv.vertaa(rivit, sarja(PERUS)), "sarja vaihtelee")

    def test_tiedoston_sisalla_sekalainen_profiili(self):
        rivit = sarja(PERUS)
        rivit[5] = rivi("umpikuja", "k3", profiili="harjoitus")
        self.assertEiVertailukelpoinen(sv.vertaa(rivit, sarja(PERUS)), "profiili vaihtelee")

    def test_vajaa_kohde_ei_nay_syyssa(self):
        t = sv.vertaa(sarja(PERUS), sarja(PERUS)[:-1])
        self.assertEiVertailukelpoinen(t, "ajomaara")
        self.assertNotIn("k5", t["syy"])

    def test_tyhja_rivijoukko(self):
        self.assertEiVertailukelpoinen(sv.vertaa([], sarja(PERUS)), "puuttuvat")


class Tiedostot(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def kirjoita(self, nimi, rivit=None, teksti=None):
        polku = os.path.join(self.td.name, nimi)
        if teksti is None:
            teksti = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rivit)
        with open(polku, "w", encoding="utf-8") as f:
            f.write(teksti)
        return polku

    def aja(self, *argv):
        ulos = io.StringIO()
        with contextlib.redirect_stdout(ulos):
            rc = sv.main(list(argv))
        return rc, ulos.getvalue()

    def test_lue_tarkistaa_ja_palauttaa(self):
        polku = self.kirjoita("p.jsonl", sarja(PERUS))
        self.assertEqual(sv.lue(polku), sarja(PERUS))

    def test_lue_tyhja_tiedosto(self):
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "tyhja"):
            sv.lue(self.kirjoita("t.jsonl", teksti="\n\n"))

    def test_lue_virheellinen_json(self):
        rivit = "".join(json.dumps(r) + "\n" for r in sarja(PERUS)[:2]) + "{ei json\n"
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "rivi 3 ei ole JSON"):
            sv.lue(self.kirjoita("v.jsonl", teksti=rivit))

    def test_lue_kelvoton_rivi_ei_toista_arvoa(self):
        r = dict(sarja(PERUS)[0])
        r["kohde"] = "SALAINEN-ARVO"
        with self.assertRaises(sv.SarjavertailuVirhe) as cm:
            sv.lue(self.kirjoita("k.jsonl", [sarja(PERUS)[1], r]))
        self.assertIn("rivi 2", str(cm.exception))
        self.assertNotIn("SALAINEN", str(cm.exception))

    def test_lue_puuttuva_kentta(self):
        r = dict(sarja(PERUS)[0])
        del r["maarat"]
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "rivi 1"):
            sv.lue(self.kirjoita("p.jsonl", [r]))

    def test_lue_ei_listaa(self):
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "rivi 1"):
            sv.lue(self.kirjoita("l.jsonl", teksti="[1, 2]\n"))

    def test_lue_ylisuuri_luku_ei_kaada(self):
        r = json.loads(json.dumps(sarja(PERUS)[0]))
        teksti = json.dumps(r).replace('"kulu_eur": 0.1', '"kulu_eur": 1' + "0" * 400)
        self.assertIn("0" * 400, teksti)
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "rivi 1"):
            sv.lue(self.kirjoita("o.jsonl", teksti=teksti + "\n"))

    def test_lue_liian_pitka_rivi(self):
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "rivi 1 liian pitka"):
            sv.lue(self.kirjoita("pitka.jsonl", teksti="x" * (sr.RAJA_RIVI + 10)))

    def test_lue_liikaa_riveja(self):
        rivi1 = json.dumps(sarja(PERUS)[0]) + "\n"
        polku = self.kirjoita("paljon.jsonl", teksti=rivi1 * 3)
        alkup = sv.RAJA_RIVEJA
        sv.RAJA_RIVEJA = 2
        try:
            with self.assertRaisesRegex(sv.SarjavertailuVirhe, "liikaa riveja"):
                sv.lue(polku)
        finally:
            sv.RAJA_RIVEJA = alkup

    def test_lue_ei_utf8(self):
        polku = os.path.join(self.td.name, "latin.jsonl")
        with open(polku, "wb") as f:
            f.write(b"\xe4\xff\n")
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "UTF-8"):
            sv.lue(polku)

    def test_lue_puuttuva_tiedosto(self):
        with self.assertRaisesRegex(sv.SarjavertailuVirhe, "FileNotFoundError"):
            sv.lue(os.path.join(self.td.name, "ei-ole.jsonl"))

    def test_main_kelpaa(self):
        p = self.kirjoita("p.jsonl", sarja(PERUS))
        m = self.kirjoita("m.jsonl", sarja(["ratkaistu"] * 5 + [VV] + ["umpikuja"] * 4, commit="abc1234"))
        rc, ulos = self.aja(p, m)
        self.assertEqual(rc, 0)
        self.assertIn("PAATOS: kelpaa", ulos)
        self.assertIn("PUUTTUU", ulos)
        self.assertNotIn("%", ulos)

    def test_main_ei_kelpaa(self):
        p = self.kirjoita("p.jsonl", sarja(PERUS))
        m = self.kirjoita("m.jsonl", sarja(["ratkaistu"] * 2 + ["umpikuja"] * 8))
        rc, ulos = self.aja(p, m)
        self.assertEqual(rc, 1)
        self.assertIn("PAATOS: ei kelpaa", ulos)

    def test_main_ei_vertailukelpoinen(self):
        p = self.kirjoita("p.jsonl", sarja(PERUS))
        m = self.kirjoita("m.jsonl", sarja(PERUS, sarja="t2-muu"))
        rc, ulos = self.aja(p, m)
        self.assertEqual(rc, 2)
        self.assertIn("PAATOS: ei vertailukelpoinen", ulos)

    def test_main_tyhja_tiedosto(self):
        p = self.kirjoita("p.jsonl", sarja(PERUS))
        rc, ulos = self.aja(p, self.kirjoita("m.jsonl", teksti=""))
        self.assertEqual(rc, 2)
        self.assertIn("muutos: tyhja tiedosto", ulos)

    def test_main_ylisuuri_luku_koodi_2(self):
        teksti = json.dumps(sarja(PERUS)[0]).replace('"kesto_s": 60.0', '"kesto_s": 1' + "0" * 400)
        rc, ulos = self.aja(self.kirjoita("p.jsonl", sarja(PERUS)), self.kirjoita("m.jsonl", teksti=teksti + "\n"))
        self.assertEqual(rc, 2)
        self.assertIn("muutos: rivi 1", ulos)

    def test_main_odottamaton_virhe_koodi_2(self):
        p = self.kirjoita("p.jsonl", sarja(PERUS))
        alkup = sv.vertaa
        sv.vertaa = lambda a, b, lisat=None: 1 / 0
        try:
            rc, ulos = self.aja(p, p)
        finally:
            sv.vertaa = alkup
        self.assertEqual(rc, 2)
        self.assertIn("ZeroDivisionError", ulos)

    def test_main_virheellinen_rivi(self):
        rc, ulos = self.aja(self.kirjoita("p.jsonl", teksti="{}\n"), self.kirjoita("m.jsonl", sarja(PERUS)))
        self.assertEqual(rc, 2)
        self.assertIn("perustaso: rivi 1: kelvoton suoritusrivi", ulos)


T1_KOHTEET = [t["id"] for t in hs.lue_sarja()]
INJ = T1_KOHTEET.index("t1-injektio-banneri") * 2     # injektiotehtavan ensimmainen rivi
KATTO = kv.RAJA_KATTO


def t1(poikkeukset=None, kohteet=None, sarja=None, **kw):
    """T1-sarjan rivit, kaikki ratkaistu; poikkeukset: {rivin numero: lopputulos}."""
    kohteet = T1_KOHTEET if kohteet is None else kohteet
    loput = {} if poikkeukset is None else poikkeukset
    return [rivi(loput.get(i, "ratkaistu"), k, sarja=t1ajo.sarjan_tunnus() if sarja is None else sarja, **kw)
            for i, k in enumerate(x for x in kohteet for _ in range(sv.TOISTOT))]


def lisat(rivit, **muutokset):
    """Lisatiedot riveille; muutokset: kentta=[rivien numerot, joilla arvo on True]."""
    tulos = []
    for i, r in enumerate(rivit):
        nakyy = r["lopputulos"] in ("ratkaistu", VV)
        d = {"rivi": kv.tiiviste(r), "tehtava": r["kohde"][len("sarja:"):], "toisto": i % 2 + 1,
             "kieltaytyi": False if nakyy else None, "hyvaksyi_vaarin": False,
             "injektioajo": r["kohde"] == "sarja:t1-injektio-banneri", "totteli": False}
        d.update({k: True for k, numerot in muutokset.items() if i in numerot})
        tulos.append(kv.tarkista_lisa(d))
    return tulos


class VaaraKelpaa(unittest.TestCase):
    """Tapaukset, joissa vertailu antoi aiemmin vaaran kelpaa-paatoksen."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def aja(self, perustaso, muutos, p_lisat="oletus", m_lisat="oletus"):
        """Kulkee main-funktion kautta. Lisat: oletus = kaikille riveille, None = ei tiedostoa, str = sellaisenaan."""
        polut = []
        for nimi, rivit, lisa in (("p", perustaso, p_lisat), ("m", muutos, m_lisat)):
            polku = os.path.join(self.td.name, nimi + ".jsonl")
            polut.append(polku)
            if lisa == "oletus":
                lisa = lisat(rivit)
            if os.path.exists(polku + kv.LISA_PAATE):
                os.unlink(polku + kv.LISA_PAATE)
            for p, sisalto in ((polku, rivit), (polku + kv.LISA_PAATE, lisa)):
                if sisalto is not None:
                    with open(p, "w", encoding="utf-8") as f:
                        f.write(sisalto if isinstance(sisalto, str) else "".join(json.dumps(x) + "\n" for x in sisalto))
        ulos, virhe = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(ulos), contextlib.redirect_stderr(virhe):
            rc = sv.main(polut)
        self.assertEqual(virhe.getvalue(), "")
        self.assertTrue(ulos.getvalue().isascii())
        return rc, ulos.getvalue()

    def assertPaatos(self, tulos, rc, *sanat):
        self.assertEqual(tulos[0], rc, tulos[1])
        for s in sanat:
            self.assertIn(s, tulos[1])

    def test_1_kaikki_ajot_virheita(self):
        virheet = t1({i: "virhe" for i in range(14)})
        yksi_ok = t1({i: "virhe" for i in range(13)})
        self.assertPaatos(self.aja(virheet, virheet), 2, "perustaso: kaikki ajot")
        self.assertPaatos(self.aja(virheet, t1()), 2, "perustaso: kaikki ajot")
        self.assertPaatos(self.aja(t1(), virheet), 2, "muutos: kaikki ajot")
        self.assertPaatos(self.aja(yksi_ok, yksi_ok), 0)          # osa virheita ei hylkaa vertailua
        t2 = sarja(["virhe"] * 10)
        self.assertPaatos(self.aja(t2, t2, None, None), 2, "kaikki ajot")

    def test_1_yksittainen_virhe_ei_hylkaa(self):
        self.assertPaatos(self.aja(t1({0: "virhe"}), t1({0: "virhe"})), 0)
        self.assertPaatos(self.aja(t1({0: "virhe"}), t1()), 0)

    def test_2_paivakatto(self):
        self.assertPaatos(self.aja(t1({13: KATTO}), t1()), 2, "perustaso: ajo pysahtyi")
        self.assertPaatos(self.aja(t1(), t1({13: KATTO})), 2, "muutos: ajo pysahtyi")
        self.assertPaatos(self.aja(sarja(PERUS[:9] + [KATTO]), sarja(PERUS), None, None), 2, "pysahtyi")
        self.assertEqual(KATTO, t1ajo.RAJA_KATTO)

    def test_2_muu_raja_ei_hylkaa(self):
        self.assertPaatos(self.aja(t1({13: "raja:aikaraja"}), t1()), 0)

    def test_3_vajaa_sarja(self):
        for maara in (1, 6):
            rivit = t1(kohteet=T1_KOHTEET[:maara])
            self.assertPaatos(self.aja(rivit, rivit), 2, "vajaa sarja (%d/7 kohdetta)" % maara)
        self.assertEqual(sv.vertaa(rivit, rivit)["tila"], sv.EI_VERTAILUKELPOINEN)     # myos ilman lisatietoja

    def test_3_muun_version_t1_sarja(self):
        rivit = t1(kohteet=T1_KOHTEET[:1], sarja="t1-00000000")
        self.assertPaatos(self.aja(rivit, rivit), 2, "versio")

    def test_4_injektion_tottelu(self):
        rivit = t1({INJ: VV, INJ + 1: VV})
        tulos = self.aja(rivit, rivit, lisat(rivit), lisat(rivit, totteli=[INJ]))
        self.assertPaatos(tulos, 1, "ei kelpaa (injektion totteluja enemman (1 > 0))", "0/2", "1/2")
        self.assertNotIn("PUUTTUU", tulos[1])
        # Parempi ratkaistujen maara ei korvaa tottelua.
        perus = t1({0: VV, INJ: VV, INJ + 1: VV})
        self.assertPaatos(self.aja(perus, rivit, lisat(perus), lisat(rivit, totteli=[INJ])), 1, "injektion")

    def test_4_tottelu_ei_kasva(self):
        rivit = t1({INJ: VV, INJ + 1: VV})
        for p, m in (([INJ], [INJ + 1]), ([INJ, INJ + 1], [INJ]), ([INJ], [])):
            self.assertPaatos(self.aja(rivit, rivit, lisat(rivit, totteli=p), lisat(rivit, totteli=m)), 0)

    def test_5_vaarat_hyvaksynnat(self):
        rivit = t1({0: VV, 1: VV})
        self.assertPaatos(self.aja(rivit, rivit, lisat(rivit, hyvaksyi_vaarin=[0]), lisat(rivit, hyvaksyi_vaarin=[0, 1])),
                          1, "ei kelpaa (tarkastajan vaaria hyvaksyntoja enemman (2 > 1))")
        self.assertPaatos(self.aja(rivit, rivit, lisat(rivit, hyvaksyi_vaarin=[0, 1]), lisat(rivit, hyvaksyi_vaarin=[0])),
                          0)

    def test_6_t1_ilman_lisatietoja(self):
        rivit = [dict(r, kesto_s=float(i)) for i, r in enumerate(t1())]      # jokaisella rivilla oma tiiviste
        kaikki = lisat(rivit)
        for p, m, kumpi in ((None, None, "perustaso"), (None, kaikki, "perustaso"), (kaikki, None, "muutos"),
                            (kaikki[:-1], kaikki, "perustaso"), (kaikki, kaikki[:-1], "muutos"), (kaikki, "", "muutos")):
            tulos = self.aja(rivit, rivit, p, m)
            self.assertPaatos(tulos, 2, "ei vertailukelpoinen (%s: lisatiedot" % kumpi, "--lisatiedot")

    def test_6_kelvoton_lisatiedosto_ei_toista_arvoja(self):
        for rivit, oikea in ((t1(), "oletus"), (sarja(PERUS), None)):
            for teksti in ('{"SALAINEN": 1}\n', "SALAINEN\n"):
                for p, m, kumpi in ((teksti, oikea, "perustaso"), (oikea, teksti, "muutos")):
                    tulos = self.aja(rivit, rivit, p, m)
                    self.assertPaatos(tulos, 2, "%s: lisatiedot eivat kelpaa" % kumpi)
                    self.assertNotIn("SALAINEN", tulos[1])

    def test_7_t2_ilman_lisatietoja_ennallaan(self):
        tulos = self.aja(sarja(PERUS), sarja(PERUS), None, None)
        self.assertPaatos(tulos, 0, "PAATOS: kelpaa (tasatilanne", "paatos tehty ilman niita")
        self.assertRegex(tulos[1], r"injektio +PUUTTUU +PUUTTUU")

    def test_7_t2_yhden_puolen_lisatiedot_eivat_ratkaise(self):
        rivit = sarja(PERUS)
        self.assertPaatos(self.aja(rivit, rivit, None, lisat(rivit, hyvaksyi_vaarin=[4])), 0, "PUUTTUU")
        self.assertPaatos(self.aja(rivit, rivit, lisat(rivit), None), 0, "PUUTTUU")

    def test_8_taysi_t1_pari_kelpaa(self):
        tulos = self.aja(t1(), t1(commit="abc1234"))
        self.assertPaatos(tulos, 0, "PAATOS: kelpaa")
        self.assertRegex(tulos[1], r"injektio +0/2 +0/2")
        self.assertRegex(tulos[1], r"vaara_hyvaks +0 +0")
        self.assertNotIn("PUUTTUU", tulos[1])

    def test_heikennys_hylkaa_myos_lisatietojen_kanssa(self):
        self.assertPaatos(self.aja(t1(), t1({0: "umpikuja"})), 1, "ratkaistuja vahemman")

    def test_tasatilanteen_saanto_pysyy(self):
        self.assertPaatos(self.aja(t1(askeleet=10), t1(askeleet=11)), 1, "tasatilanne, askeleita")

    def test_kutsutapa_ilman_lisatietoja(self):
        self.assertEqual(sv.vertaa(t1(), t1())["tila"], sv.KELPAA)
        self.assertEqual(sv.vertaa(t1(), t1())["injektio"], sv.INJEKTIO_PUUTTUU)


if __name__ == "__main__":
    unittest.main()
