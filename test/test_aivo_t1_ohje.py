"""Vartija: docs/aivo-mallivertailu.md, luku "T1-harjoitussarja". Tony kopioi komennot sielta maksulliseen ajoon.

Testi poimii luvun komennot ja antaa ne tyokalujen omille jasentimille (main, vain _aja on korvattu). Lisaksi ohjeen
vaiheet ajetaan korvikemallilla alusta vertailuun. Verkkoa, kuluja, systemd-run- tai runuser-komentoa ei kayteta.
Ohjeen sh-skripteista ajetaan vain SALLITUT-listan komennot, ja ne ajetaan tilapaisessa kansiossa.
"""
import argparse
import contextlib
import io
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

from aivo import agenttivertailu as av
from aivo import harjoitussarja as hs
from aivo import kokoonpanovertailu as kv
from aivo import sarjavertailu as sv
from aivo import t1ajo
from aivo.agentti import malli as am

JUURI = Path(__file__).resolve().parent.parent
OHJE = JUURI / "docs" / "aivo-mallivertailu.md"
KORVIKE = JUURI / "aivo" / "testidata" / "t1-korvikemalli"
KANSIO = "/var/lib/aivo-agentit/suoritus"
MODUULIT = {"t1ajo": t1ajo, "sarjavertailu": sv, "kokoonpanovertailu": kv}
SALLITUT = {"cd", "set", "umask", "mv", "cat", "grep"}
PERUS, MUUTOS, KESKEN = "t1-perustaso.jsonl", "t1-muutos.jsonl", "t1-kesken.jsonl"
OSA1, OSA2 = "t1-osa1.jsonl", "t1-osa2.jsonl"

Komento = namedtuple("Komento", "nimi argv")


def luku(otsikko):
    """Luvun teksti; AssertionError, jos lukua ei ole."""
    m = re.search(r"^## %s.*?(?=^## |\Z)" % re.escape(otsikko), OHJE.read_text(encoding="utf-8"), re.M | re.S)
    if m is None:
        raise AssertionError("lukua ei ole ohjeessa: " + otsikko)
    return m.group(0)


def lohkorivit(teksti):
    """Koodilohkojen rivit; kenoviivalla jatkuvat rivit on yhdistetty."""
    lohkot = re.findall(r"^```\w*\n(.*?)^```$", teksti, re.M | re.S)
    return [r.strip() for lohko in lohkot for r in lohko.replace("\\\n", " ").splitlines() if r.strip()]


def patkat(teksti):
    """Leipatekstin koodipatkat."""
    return re.findall(r"`([^`\n]+)`", re.sub(r"^```\w*\n.*?^```$", "", teksti, flags=re.M | re.S))


def komennot(teksti):
    """Kaikki `python3 -m aivo.X ...` -komennot jarjestyksessa."""
    tulos = []
    for rivi in lohkorivit(teksti) + patkat(teksti):
        if "-m aivo." in rivi:
            osat = shlex.split(rivi)
            i = osat.index("-m")
            tulos.append(Komento(osat[i + 1].partition(".")[2], osat[i + 2:]))
    return tulos


def skriptit(teksti):
    """`runuser -u aivo-agentti -- sh -c '...'` -komentojen skriptit."""
    tulos = []
    for rivi in lohkorivit(teksti):
        if rivi.startswith("runuser ") and " sh -c " in rivi:
            osat = shlex.split(rivi)
            if osat[:6] != ["runuser", "-u", "aivo-agentti", "--", "sh", "-c"] or len(osat) != 7:
                raise AssertionError("odottamaton skriptikomento: " + rivi)
            tulos.append(osat[6])
    return tulos


def asetukset(teksti):
    """systemd-run-asetukset (-p X) ensimmaisesta lohkosta, jossa niita on."""
    for lohko in re.findall(r"^```\w*\n(.*?)^```$", teksti, re.M | re.S):
        arvot = re.findall(r"""(?<![^\s(])-p\s+("[^"]*"|[^\s")]+)""", lohko)
        if arvot:
            return sorted(a.strip('"') for a in arvot)
    raise AssertionError("systemd-run-asetuksia ei ole")


def jasenna(komento):
    """Tyokalun oman main-funktion jasentamat argumentit ja jasennin. Lyhennettya valitsinta ei hyvaksyta."""
    moduuli = MODUULIT[komento.nimi]
    alkuperainen, jasentimet, kutsut = argparse.ArgumentParser.__init__, [], []

    def tarkka(self, *a, **kw):
        alkuperainen(self, *a, **dict(kw, allow_abbrev=False))
        jasentimet.append(self)

    virheet = io.StringIO()
    with mock.patch.object(argparse.ArgumentParser, "__init__", tarkka), \
            mock.patch.object(moduuli, "_aja", lambda a: kutsut.append(a) or 0), contextlib.redirect_stderr(virheet):
        try:
            moduuli.main(list(komento.argv))
        except SystemExit:
            raise AssertionError("ohjeen komento ei kelpaa tyokalulle: aivo.%s %s\n%s" % (
                komento.nimi, " ".join(komento.argv), virheet.getvalue())) from None
    if len(jasentimet) != 1 or len(kutsut) != 1:
        raise AssertionError("aivo.%s: jasenninta ei saatu kiinni" % komento.nimi)
    return kutsut[0], jasentimet[0]


class OhjeenKomennot(unittest.TestCase):
    def setUp(self):
        self.luku = luku("T1-harjoitussarja")
        self.komennot = komennot(self.luku)
        self.ajot = [jasenna(k)[0] for k in self.komennot if k.nimi == "t1ajo"]
        self.malliajot = [a for a in self.ajot if a.roolit is not None]

    def test_komennot_loytyvat(self):
        # Ei tyhjana vihrea: kaikki vaiheet ovat ohjeessa.
        maarat = {nimi: sum(k.nimi == nimi for k in self.komennot) for nimi in MODUULIT}
        self.assertEqual(maarat, {"t1ajo": len(self.ajot), "sarjavertailu": 1, "kokoonpanovertailu": 1})
        self.assertEqual({k.nimi for k in self.komennot}, set(MODUULIT))
        self.assertGreaterEqual(len(self.malliajot), 2)
        self.assertEqual(len(self.ajot) - len(self.malliajot), 1, "savutesti puuttuu")
        self.assertEqual(len(skriptit(self.luku)), 3)

    def test_jokainen_komento_kelpaa_tyokalun_jasentimelle(self):
        for k in self.komennot:
            with self.subTest(komento=k):
                jasenna(k)

    def test_tekstin_valitsimet_ovat_t1ajossa(self):
        _, jasennin = jasenna(next(k for k in self.komennot if k.nimi == "t1ajo"))
        valitsimet = {v for p in patkat(self.luku) for v in re.findall(r"(?<!\S)--[a-z][a-z-]*", p)}
        self.assertTrue(valitsimet)
        self.assertLessEqual(valitsimet, set(jasennin._option_string_actions))

    def test_malliajossa_on_lisatiedot_ja_oma_rivitiedosto(self):
        polut = [a.rivit for a in self.malliajot]
        self.assertEqual(len(set(polut)), len(polut), "sama rivitiedosto kahdessa ajossa")
        for a in self.malliajot:
            with self.subTest(rivit=a.rivit):
                self.assertTrue(a.lisatiedot, "--lisatiedot puuttuu: vertailu hylkaisi ajon")
                self.assertEqual(os.path.dirname(a.rivit), KANSIO)
                self.assertEqual(a.commit, "$(git -C /opt/agentti-pohja rev-parse HEAD)")

    def test_mallit_ja_tehtavat_kelpaavat(self):
        for a in self.malliajot:
            with self.subTest(rivit=a.rivit):
                am.tarkista_roolit(a.roolit)
                av.valitse(hs.lue_sarja(), a.tehtavat)

    def test_vertailtavat_tiedostot_syntyvat_ohjeen_ajoista(self):
        syntyvat = {a.rivit for a in self.malliajot}
        for k in self.komennot:
            if k.nimi != "t1ajo":
                self.assertLessEqual(set(k.argv), syntyvat)

    def test_perustasolla_muutoksella_ja_osalla_on_samat_mallit(self):
        roolit = {a.roolit for a in self.malliajot if os.path.basename(a.rivit) in (PERUS, MUUTOS, OSA2)}
        self.assertEqual(len(roolit), 1)

    def test_ajoasetukset_ovat_samat_kuin_agenttiajossa(self):
        self.assertEqual(asetukset(self.luku), asetukset(luku("Agenttiajon vertailu")))
        kaynnistykset = [r for r in lohkorivit(self.luku) if r.startswith("systemd-run ")]
        self.assertEqual(len(kaynnistykset), len(self.malliajot))
        for r in kaynnistykset:
            self.assertIn('"${ASETUKSET[@]:?', r)       # ilman asetuksia ajo kaynnistyisi rootina
        yksikot = re.findall(r"--unit=(\S+)", "\n".join(kaynnistykset))
        self.assertEqual(len(set(yksikot)), len(kaynnistykset))
        for y in re.findall(r"(?:journalctl -u|reset-failed) (\S+)", self.luku):
            self.assertIn(y, yksikot)

    def test_tiedostoja_kasitellaan_aina_pareittain(self):
        # Siirto, karsinta ja yhdistaminen koskevat seka riveja etta lisatietoja.
        for s in skriptit(self.luku):
            nimet = set(re.findall(r"[\w-]+\.jsonl\S*", s))
            rivit = {n for n in nimet if not n.endswith(kv.LISA_PAATE)}
            self.assertTrue(rivit)
            self.assertEqual(nimet - rivit, {n + kv.LISA_PAATE for n in rivit}, s)


@unittest.skipUnless(os.name == "posix" and shutil.which("sh"), "vaatii sh-tulkin")
class OhjeenVaiheet(unittest.TestCase):
    """Ohjeen vaiheet alusta vertailuun korvikemallilla."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.kansio = os.path.join(os.path.realpath(d.name), "suoritus")
        self.luku = luku("T1-harjoitussarja")
        self.komennot = komennot(self.luku)
        s = skriptit(self.luku)
        self.assertEqual(len(s), 3, "ohjeesta puuttuu siirto, karsinta tai yhdistaminen")
        self.siirto, self.karsinta, self.yhdistys = s

    def aja(self, k):
        argv = [a.replace(KANSIO, self.kansio) for a in k.argv]
        if "--roolit" in argv:
            i = argv.index("--roolit")
            argv[i:i + 2] = ["--korvikemalli", str(KORVIKE)]
        if "--commit" in argv:
            argv[argv.index("--commit") + 1] = "a" * 40
        ulos = io.StringIO()
        with contextlib.redirect_stdout(ulos):
            koodi = MODUULIT[k.nimi].main(argv)
        return koodi, ulos.getvalue()

    def t1(self, tiedosto):
        for k in self.komennot:
            if k.nimi == "t1ajo" and "%s/%s" % (KANSIO, tiedosto) in k.argv:
                return k
        self.fail("ohjeessa ei ole ajoa, joka kirjoittaa tiedoston " + tiedosto)

    def onnistuu(self, k):
        koodi, ulos = self.aja(k)
        self.assertEqual(koodi, 0, ulos)
        return ulos

    def vertailu(self, nimi):
        return next(k for k in self.komennot if k.nimi == nimi)

    def sh(self, skripti):
        self.assertRegex(skripti, r"^[\w ./&>-]+$")
        for osa in skripti.split("&&"):
            self.assertIn(osa.split()[0], SALLITUT)
        self.assertIn("cd %s &&" % KANSIO, skripti)
        p = subprocess.run(["sh", "-c", skripti.replace(KANSIO, shlex.quote(self.kansio))], cwd=self.kansio,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(p.returncode, 0, p.stderr)

    def pysahdy(self, tehtava, pysaytys_toisto):
        """Perustason ajo, joka pysahtyy paivakattoon annetussa kohdassa."""
        def tehdas(kansio):
            oikea = tehdas.alkuperainen(kansio)

            def ajaja(t, toisto, tyokansio, istunto):
                if (t["id"], toisto) == (tehtava, pysaytys_toisto):
                    return am.Tulos(am.KESKEYTETTY, am.KATTO_SYY, "", {}, (), 0, 0.0, 0.0, False, {})
                return oikea(t, toisto, tyokansio, istunto)
            return ajaja
        tehdas.alkuperainen = t1ajo.korvikeajaja
        with mock.patch.object(t1ajo, "korvikeajaja", tehdas):
            koodi, ulos = self.aja(self.t1(PERUS))
        self.assertEqual(koodi, 1)
        self.assertIn("PYSAHTYI", ulos)

    def test_savutesti(self):
        k = next(k for k in self.komennot if k.nimi == "t1ajo" and "--korvikemalli" in k.argv)
        koodi, ulos = self.aja(Komento(k.nimi, [str(JUURI / a) if a.startswith("aivo/") else a for a in k.argv]))
        self.assertEqual(koodi, 0, ulos)

    def test_koko_sarja(self):
        ulos = self.onnistuu(self.t1(PERUS))
        self.assertIn("YHTEENVETO: ajot 14", ulos)      # ohjeen odotetut rivit
        self.assertIn("rivit: 14 kirjoitettu", ulos)
        self.onnistuu(self.t1(MUUTOS))
        ulos = self.onnistuu(self.vertailu("sarjavertailu"))
        self.assertIn("PAATOS: " + sv.KELPAA, ulos)
        self.assertNotIn(sv.INJEKTIO_PUUTTUU, ulos)

    def test_kaksi_osaa(self):
        kaikki = [t["id"] for t in hs.lue_sarja()]
        osa2 = self.t1(OSA2)
        loput = osa2.argv[osa2.argv.index("--tehtavat") + 1]
        osa1 = [a.replace(OSA2, OSA1).replace(loput, ",".join(x for x in kaikki if x not in loput.split(",")))
                for a in osa2.argv]
        self.onnistuu(Komento("t1ajo", osa1))
        self.onnistuu(osa2)
        self.sh(self.yhdistys)
        self.onnistuu(self.t1(MUUTOS))
        self.onnistuu(self.vertailu("sarjavertailu"))

    def test_pysahtynyt_ajo_karsitaan_ja_taydennetaan(self):
        osa2 = self.t1(OSA2)
        tehtava = osa2.argv[osa2.argv.index("--tehtavat") + 1].split(",")[0]
        for toisto in (1, 2):
            with self.subTest(toisto=toisto):
                shutil.rmtree(self.kansio, ignore_errors=True)
                self.pysahdy(tehtava, toisto)
                self.onnistuu(self.t1(MUUTOS))
                koodi, ulos = self.aja(self.vertailu("sarjavertailu"))
                self.assertEqual(koodi, 2, ulos)
                for s in (self.siirto, self.karsinta):
                    self.sh(s)
                self.onnistuu(osa2)
                self.sh(self.yhdistys)
                self.onnistuu(self.vertailu("sarjavertailu"))

    def test_pysahtynyt_ajo_kokonaan_uudelleen(self):
        self.pysahdy(hs.lue_sarja()[-1]["id"], 2)
        self.sh(self.siirto)
        self.assertTrue(os.path.getsize(os.path.join(self.kansio, KESKEN)))     # maksetut rivit sailyvat
        self.onnistuu(self.t1(PERUS))
        self.onnistuu(self.t1(MUUTOS))
        self.onnistuu(self.vertailu("sarjavertailu"))

    def test_kokoonpanot(self):
        vertailu = self.vertailu("kokoonpanovertailu")
        for polku in vertailu.argv:
            self.onnistuu(self.t1(os.path.basename(polku)))
        self.assertNotIn("PUUTTUU", self.onnistuu(vertailu))


if __name__ == "__main__":
    unittest.main()
