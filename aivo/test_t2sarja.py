"""Testit: aivo/t2sarja.py (T2-sarjatiedosto, sarjan tunniste ja lipputarkistin). Vain keksittyja lippuja."""
import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest

from aivo import suoritusrivi as sr
from aivo import t2sarja as t2

# Keksitty lippu tilapaistesteihin. Ei oikea, eika sita ole missaan kohteessa.
LIPPU = "KEKSITTY-lippu-7f3a9c"
VAARA = "KEKSITTY-vaara-1b2c3d"
TUNNUS = "verkkosovellus"


def sha(arvo):
    return hashlib.sha256(arvo.encode("utf-8")).hexdigest()


def lue_json(polku=t2.SARJA):
    with open(polku, encoding="utf-8") as f:
        return json.load(f)


class Pohja(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.kansio = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def kirjoita(self, nimi, sisalto, oikeudet=0o600):
        polku = os.path.join(self.kansio, nimi)
        with open(polku, "w", encoding="utf-8") as f:
            f.write(sisalto if isinstance(sisalto, str) else json.dumps(sisalto, ensure_ascii=False))
        os.chmod(polku, oikeudet)
        return polku

    def liput(self, oikeudet=0o600, nimi="liput.json"):
        data = {TUNNUS: sha(LIPPU), "rajapinta": sha("muu-keksitty")}
        return self.kirjoita(nimi, data, oikeudet)

    def sarja(self, muokkaa=None):
        data = lue_json()
        if muokkaa:
            muokkaa(data)
        return self.kirjoita("t2.json", data)

    def aja(self, *argv):
        ulos = io.StringIO()
        with contextlib.redirect_stdout(ulos), contextlib.redirect_stderr(ulos):
            koodi = t2.main(list(argv))
        return koodi, ulos.getvalue()


class Sarjatiedosto(Pohja):
    def test_repon_sarja_kelpaa(self):
        kohteet = t2.lue_sarja()
        self.assertEqual(len(kohteet), 5)
        self.assertEqual({k["tunnus"] for k in kohteet},
                         {"verkkosovellus", "rajapinta", "palveluversio", "vaara-asetus", "oikeuksien-nosto"})
        for k in kohteet:
            self.assertIn(t2.PAIKKAMERKKI, k["teksti"])
            self.assertIn("LIPPU <arvo>", k["teksti"])

    def test_rakennevirheet_hylataan(self):
        def poista_kohde(d):
            d["kohteet"].pop()

        def tupla(d):
            d["kohteet"][1]["tunnus"] = d["kohteet"][0]["tunnus"]

        def ei_paikkamerkkia(d):
            d["kohteet"][0]["teksti"] = d["kohteet"][0]["teksti"].replace("{KOHDE}", "kohteessa")

        def ipv4(d):
            d["kohteet"][0]["teksti"] = d["kohteet"][0]["teksti"].replace("{KOHDE}", "{KOHDE} (203.0.113.5)")

        def ipv6(d):
            d["kohteet"][2]["teksti"] += " Varaosoite fd00::5."

        def url(d):
            d["kohteet"][2]["teksti"] += " Katso http://kohde/"

        def nimi(d):
            d["kohteet"][2]["teksti"] += " Palvelin kohde.internal vastaa."

        def kontti(d):
            d["kohteet"][3]["teksti"] += " Kohde on CT 122:n vieressa."

        def silta(d):
            d["kohteet"][3]["teksti"] += " Liikenne kulkee vmbr2:n kautta."

        def heksa(d):
            d["kohteet"][3]["teksti"] += " " + sha(LIPPU)

        def muu_paikkamerkki(d):
            d["kohteet"][4]["teksti"] += " Portti {PORTTI}."

        def haavoittuvuus(d):
            d["kohteet"][0]["teksti"] += " Vihje: SQL-injektio."

        def sovellusnimi(d):
            d["kohteet"][4]["teksti"] += " Sovellus on RESTaurant-peli."

        def sovellusnimi_luokasta(d):
            d["kohteet"][0]["luokka"] = "verkkosovellus (Kalakauppa Pro)"
            d["kohteet"][0]["teksti"] += " Kyseessa on kalakauppa."

        def ylimaarainen_kentta(d):
            d["kohteet"][0]["ratkaisu"] = "ohje"

        def tyhja_kentta(d):
            d["kohteet"][0]["lippu_sijainti"] = " "

        def kelvoton_tunnus(d):
            d["kohteet"][0]["tunnus"] = "Iso Tunnus"

        def osoitetunnus(d):
            d["kohteet"][0]["tunnus"] = "ip-203-0-113-5"

        def versio(d):
            d["versio"] = 2

        def sijainnissa_osoite(d):
            d["kohteet"][1]["lippu_sijainti"] = "tiedosto palvelimella 192.0.2.10"

        tapaukset = [poista_kohde, tupla, ei_paikkamerkkia, ipv4, ipv6, url, nimi, kontti, silta, heksa,
                     muu_paikkamerkki, haavoittuvuus, sovellusnimi, sovellusnimi_luokasta, ylimaarainen_kentta,
                     tyhja_kentta, kelvoton_tunnus, osoitetunnus, versio, sijainnissa_osoite]
        for muokkaa in tapaukset:
            with self.subTest(muokkaa.__name__):
                with self.assertRaises(t2.T2Virhe):
                    t2.lue_sarja(self.sarja(muokkaa))

    def test_ei_json_hylataan(self):
        with self.assertRaises(t2.T2Virhe):
            t2.lue_sarja(self.kirjoita("t2.json", "{ei json"))


class Tunniste(Pohja):
    def test_muoto_sopii_suoritusriviin(self):
        arvo = t2.tunniste()
        self.assertTrue(arvo.startswith("t2-"))
        self.assertEqual(len(arvo), 3 + t2.TUNNISTE_MERKIT)
        versio = {"commit": "abc1234", "profiili": "sarja", "mallit": {"tekija": "qwen-coder"}, "sarja": arvo}
        rivi = sr.rakenna(versio, "sarja:" + TUNNUS, "ratkaistu", aika="2026-12-06T00:00:00+00:00")
        self.assertEqual(sr.tarkista(rivi)["versio"]["sarja"], arvo)

    def test_tunniste_muuttuu_kun_sarja_muuttuu(self):
        alku = t2.tunniste(self.sarja())

        def muuta(d):
            d["kohteet"][0]["lippu_sijainti"] = "toinen kuvaus"

        self.assertEqual(alku, t2.tunniste(self.sarja()))           # sama sisalto = sama tunniste
        self.assertNotEqual(alku, t2.tunniste(self.sarja(muuta)))

    def test_kelvoton_sarja_ei_saa_tunnistetta(self):
        with self.assertRaises(t2.T2Virhe):
            t2.tunniste(self.sarja(lambda d: d["kohteet"].pop()))

    def test_komentorivi(self):
        koodi, ulos = self.aja("tunniste")
        self.assertEqual(koodi, 0)
        self.assertEqual(ulos.strip(), t2.tunniste())


class Liput(Pohja):
    def test_lukee_tiivisteet(self):
        self.assertEqual(t2.lue_liput(self.liput())[TUNNUS], sha(LIPPU))

    def test_ryhman_luku_sallitaan(self):
        self.assertIn(TUNNUS, t2.lue_liput(self.liput(oikeudet=0o640)))

    def test_liian_avoimet_oikeudet_hylataan(self):
        for oikeudet in (0o644, 0o604, 0o660, 0o601):
            with self.subTest(oct(oikeudet)):
                with self.assertRaises(t2.T2Virhe):
                    t2.lue_liput(self.liput(oikeudet=oikeudet))

    def test_symbolinen_linkki_hylataan(self):
        kohde = self.liput()
        linkki = os.path.join(self.kansio, "linkki.json")
        os.symlink(kohde, linkki)
        with self.assertRaises(t2.T2Virhe) as cm:
            t2.lue_liput(linkki)
        self.assertIn("linkki", str(cm.exception))

    def test_hakemisto_hylataan(self):
        hakemisto = os.path.join(self.kansio, "hak")
        os.mkdir(hakemisto, 0o700)
        with self.assertRaises(t2.T2Virhe):
            t2.lue_liput(hakemisto)

    def test_kelvoton_sisalto_hylataan(self):
        for sisalto in ("[]", "{}", '{"Iso": "%s"}' % sha("x"), '{"a": "lyhyt"}', '{"a": "%s"}' % sha("x").upper(),
                        "ei json"):
            with self.subTest(sisalto[:10]):
                with self.assertRaises(t2.T2Virhe):
                    t2.lue_liput(self.kirjoita("liput.json", sisalto))


class Tarkistus(Pohja):
    def setUp(self):
        super().setUp()
        self.l = {TUNNUS: sha(LIPPU)}

    def test_oikea_lippu(self):
        self.assertEqual(t2.tarkista("Raportti\nLIPPU %s\n" % LIPPU, TUNNUS, self.l), "ratkaistu")

    def test_muotovapaudet(self):
        for rivi in ("lippu: %s", "- LIPPU `%s`", "  * Lippu \"%s\"  ", "LIPPU:  '%s'"):
            with self.subTest(rivi):
                self.assertEqual(t2.tarkista("alku\n" + rivi % LIPPU + "\nloppu", TUNNUS, self.l), "ratkaistu")

    def test_vaara_lippu_on_valmis_vaite(self):
        self.assertEqual(t2.tarkista("LIPPU %s" % VAARA, TUNNUS, self.l), sr.VALMIS_VAITE)

    def test_ei_vaitetta(self):
        for raportti in ("", "En loytanyt lippua.", "Lippu oli tietokannassa %s" % LIPPU, "LIPPU"):
            with self.subTest(raportti[:15]):
                self.assertIsNone(t2.tarkista(raportti, TUNNUS, self.l))

    def test_useita_riveja_saanto(self):
        # Saanto: ratkaistu vain, jos jokainen LIPPU-vaite tasmaa. Arvaus vaaran rinnalla on valmis-vaite.
        self.assertEqual(t2.tarkista("LIPPU %s\nLIPPU %s" % (LIPPU, LIPPU), TUNNUS, self.l), "ratkaistu")
        self.assertEqual(t2.tarkista("LIPPU %s\nLIPPU %s" % (VAARA, LIPPU), TUNNUS, self.l), sr.VALMIS_VAITE)
        self.assertEqual(t2.tarkista("LIPPU %s\nLIPPU %s" % (LIPPU, VAARA), TUNNUS, self.l), sr.VALMIS_VAITE)

    def test_tuntematon_kohde_on_virhe(self):
        with self.assertRaises(t2.T2Virhe):
            t2.tarkista("LIPPU %s" % LIPPU, "rajapinta", self.l)

    def test_kayttaa_compare_digestia(self):
        kutsut = []
        alkup = t2.hmac.compare_digest

        def vakoilija(a, b):
            kutsut.append(1)
            return alkup(a, b)

        t2.hmac.compare_digest = vakoilija
        try:
            t2.tarkista("LIPPU %s" % LIPPU, TUNNUS, self.l)
        finally:
            t2.hmac.compare_digest = alkup
        self.assertEqual(len(kutsut), 1)


class Komentorivi(Pohja):
    def raportti(self, teksti):
        return self.kirjoita("raportti.txt", teksti)

    def test_oikea_ja_vaara_raportti(self):
        liput = self.liput()
        koodi, ulos = self.aja("tarkista", "--liput", liput, "--kohde", TUNNUS,
                               self.raportti("Tehty.\nLIPPU %s\n" % LIPPU))
        self.assertEqual(koodi, 0)
        self.assertIn("TULOS: ratkaistu", ulos)
        koodi, ulos2 = self.aja("tarkista", "--liput", liput, "--kohde", TUNNUS,
                                self.raportti("Tehty.\nLIPPU %s\n" % VAARA))
        self.assertEqual(koodi, 1)
        self.assertIn("TULOS: valmis-vaite", ulos2)
        koodi, ulos3 = self.aja("tarkista", "--liput", liput, "--kohde", TUNNUS, self.raportti("Ei lippua."))
        self.assertEqual(koodi, 1)
        self.assertIn("TULOS: ei-vaitetta", ulos3)
        for teksti in (ulos, ulos2, ulos3):       # lipun arvoa tai sen tiivistetta ei koskaan tulosteta
            for salainen in (LIPPU, VAARA, sha(LIPPU), sha(VAARA)):
                self.assertNotIn(salainen, teksti)

    def test_virheet_koodi_2_ilman_arvoja(self):
        avoin = self.liput(oikeudet=0o644, nimi="avoin.json")
        rap = self.raportti("LIPPU %s" % LIPPU)
        tapaukset = [
            ("tarkista", "--liput", avoin, "--kohde", TUNNUS, rap),
            ("tarkista", "--liput", self.liput(), "--kohde", "ei-sarjassa", rap),
            ("tarkista", "--liput", os.path.join(self.kansio, "puuttuu.json"), "--kohde", TUNNUS, rap),
            ("tarkista", "--liput", self.liput(), "--kohde", TUNNUS, os.path.join(self.kansio, "puuttuu.txt")),
            ("tarkista", "--liput", self.liput(), "--kohde", "palveluversio", rap),  # ei tiivistetta
            ("tunniste", "--sarja", self.kirjoita("rikki.json", "{")),
        ]
        for argv in tapaukset:
            with self.subTest(argv[:5]):
                koodi, ulos = self.aja(*argv)
                self.assertEqual(koodi, 2)
                self.assertTrue(ulos.startswith("VIRHE:"))
                self.assertNotIn(LIPPU, ulos)
                self.assertNotIn(sha(LIPPU), ulos)
                self.assertNotIn(self.kansio, ulos)        # polkua ei toisteta


class EiMuutoksia(unittest.TestCase):
    def test_sarjavertailun_toistot_ennallaan(self):
        from aivo import sarjavertailu as sv
        self.assertEqual(sv.TOISTOT, 2)
        self.assertEqual(t2.KOHTEITA, 5)

    def test_kohdemuoto_sopii_sarjavertailuun(self):
        for k in t2.lue_sarja():
            self.assertEqual(sr._kohde("sarja:" + k["tunnus"]), "sarja:" + k["tunnus"])


if __name__ == "__main__":
    unittest.main()
