"""Koesiivouksen testit. Kaikki poistot tapahtuvat vain valiaikaiskansiossa.

Jokaiselle ehdolle: (1) kansio, jossa vain se ehto ei tayty, jaa paikoilleen, ja (2) kun ehto poistetaan EHDOT-listasta,
sama kansio poistuisi. Kohta 2 todistaa, etta juuri tama ehto suojaa kansion: ehdon poisto koodista kaataa testin."""
import contextlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from claudejono import ajuri, koesiivous as ks

VRK = 86400
PROC = os.path.isdir("/proc/self/fd")
EI_ROOT = os.geteuid() != 0


@unittest.skipUnless(PROC, "ilman /procia siivooja kieltaytyy aina")
class Pohja(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.juuri = os.path.join(self.tmp, "tyo")
        self.koti = os.path.join(self.tmp, "koti")
        os.makedirs(self.juuri)
        os.makedirs(self.koti)
        self.nyt = time.time() + 6 * VRK     # ctimea ei voi asettaa, joten kello siirretaan eteenpain

    def ymparisto(self, suht="_koe/koe", merkki="TAUSTA=jono\nPORTTI=1\n"):
        p = os.path.join(self.juuri, suht)
        os.makedirs(os.path.join(p, "opt", "node"))
        Path(p, "opt", "node", "a.js").write_text("x" * 5000)
        if merkki is not None:
            Path(p, ks.MERKKI).write_text(merkki)
        return p

    def tilanne(self, **kw):
        kw.setdefault("nyt", self.nyt)
        return ks.Tilanne(self.juuri, self.koti, **kw)

    def siivoa(self, poistetaan=True, **kw):
        rivit = []
        luvut = ks.siivoa(self.tilanne(**kw), poistetaan, rivit.append)
        return luvut, rivit

    def syy(self, polku):
        t = self.tilanne()
        t.skannaa()
        return ks.tarkista(polku, t)

    def vain_ehto(self, ehto, polku, osa):
        """Kansio jaa paikoilleen taman ehdon takia, ja ilman ehtoa se poistuisi."""
        self.assertIn(osa, self.syy(polku) or "")
        self.siivoa()
        self.assertTrue(os.path.isdir(polku))
        with mock.patch.object(ks, "EHDOT", tuple(e for e in ks.EHDOT if e is not ehto)):
            self.assertIsNone(self.syy(polku))


class Ehdot(Pohja):
    def test_vanha_ymparisto_poistuu_ja_ymparoiva_kansio_jaa(self):
        p = self.ymparisto()
        muu = Path(self.juuri, "_koe", "loki.txt")
        muu.write_text("x")
        luvut, rivit = self.siivoa()
        self.assertEqual(luvut[:2], (1, 0), rivit)
        self.assertGreaterEqual(luvut[2], 5000)
        self.assertEqual(os.listdir(os.path.dirname(p)), ["loki.txt"])

    def test_merkiton_kansio_jaa_aina(self):
        p = self.ymparisto(merkki=None)
        luvut, rivit = self.siivoa()
        self.assertEqual((luvut, rivit), ((0, 0, 0), []))
        self.assertTrue(os.path.isdir(p))
        self.assertEqual(self.syy(p), "merkkia ei ole")

    def test_merkin_sisalto(self):
        p = self.ymparisto(merkki="")
        self.vain_ehto(ks.ehto_merkki, p, "sisalto ei ole")

    def test_merkki_symlinkkina(self):
        p = self.ymparisto(merkki=None)
        oikea = Path(self.juuri, "oikea-merkki")
        oikea.write_text("TAUSTA=jono\n")
        os.symlink(oikea, os.path.join(p, ks.MERKKI))
        self.vain_ehto(ks.ehto_merkki, p, "tavallinen tiedosto")

    def test_systemd_tausta_puretaan_kasin(self):
        self.vain_ehto(ks.ehto_merkki, self.ymparisto(merkki="TAUSTA=systemd\n"), "systemd")

    def test_juuri_ja_sen_ulkopuoli(self):
        self.ymparisto()
        Path(self.juuri, ks.MERKKI).write_text("TAUSTA=jono\n")
        self.vain_ehto(ks.ehto_polku, self.juuri, "tyohakemiston alla")
        ulko = os.path.join(self.tmp, "tyo-toinen")
        os.makedirs(ulko)
        Path(ulko, ks.MERKKI).write_text("TAUSTA=jono\n")
        self.vain_ehto(ks.ehto_polku, ulko, "tyohakemiston alla")

    def test_polun_merkit(self):
        self.vain_ehto(ks.ehto_polku, self.ymparisto("_koe/koe a"), "merkkeja")

    def test_kaistan_juuri(self):
        for k in ("k1", "k2", "k3", "k4"):
            self.vain_ehto(ks.ehto_kaistan_juuri, self.ymparisto(k), "kaistan juuri")

    def test_kaistan_alla_oleva_ymparisto_poistuu(self):
        p = self.ymparisto("k2/k2")
        self.assertIsNone(self.syy(p))

    def test_symlinkki_polussa(self):
        os.symlink(os.path.dirname(self.ymparisto("../ulko/koe")), os.path.join(self.juuri, "linkki"))
        via = os.path.join(self.juuri, "linkki", "koe")
        self.vain_ehto(ks.ehto_symlinkki, via, "symlinkki")

    def test_omistaja(self):
        p = self.ymparisto()
        with mock.patch.object(ks.os, "geteuid", return_value=os.geteuid() + 1):
            self.vain_ehto(ks.ehto_omistaja, p, "toinen kayttaja")

    def test_sailytysaika(self):
        p = self.ymparisto()
        self.nyt = time.time() + 4.9 * VRK
        self.vain_ehto(ks.ehto_sailytys, p, "sailytysaika kesken")
        self.nyt = time.time() + 5.1 * VRK
        self.assertIsNone(self.syy(p))

    def test_vanhaksi_asetettu_mtime_ei_kelpaa(self):
        p = self.ymparisto()
        os.utime(os.path.join(p, ks.MERKKI), (1, 1))
        self.nyt = time.time() + 60
        self.assertIn("sailytysaika", self.syy(p))

    def test_liitospiste(self):
        p = self.ymparisto()
        lista = os.path.join(self.tmp, "mountinfo")
        for kohta in (p, p + "/opt/oma\\040levy"):
            Path(lista).write_text("1 1 8:1 / / rw - ext4 x rw\n36 1 8:1 / %s rw - ext4 x rw\n" % kohta)
            with mock.patch.object(ks, "MOUNTINFO", lista):
                self.vain_ehto(ks.ehto_liitospiste, p, "liitospiste")
        with mock.patch.object(ks, "MOUNTINFO", lista + "-puuttuu"):
            self.vain_ehto(ks.ehto_liitospiste, p, "ei voitu lukea")

    def test_muutos_alle_24_h(self):
        p = self.ymparisto()
        t = self.nyt - 23 * 3600
        os.utime(os.path.join(p, "opt", "node", "a.js"), (t, t))
        self.vain_ehto(ks.ehto_muuttumaton, p, "alle 24 tunnin")
        t = self.nyt - 25 * 3600
        os.utime(os.path.join(p, "opt", "node", "a.js"), (t, t))
        self.assertIsNone(self.syy(p))

    def test_symlinkki_muualta(self):
        p = self.ymparisto()
        for paikka in (self.juuri, self.koti):
            for kohde in (p, p + "/opt/node", p + "/ei-olemassa"):
                l = os.path.join(paikka, "l")
                os.symlink(kohde, l)
                self.vain_ehto(ks.ehto_linkki_muualta, p, "osoittaa sisaan")
                os.unlink(l)

    def test_symlinkkiketju_koeympariston_kautta_ulos(self):
        p = self.ymparisto()
        os.symlink(self.koti, os.path.join(p, "ulos"))
        self.assertIsNone(self.syy(p))
        os.symlink(os.path.join(p, "ulos"), os.path.join(self.juuri, "ketju"))
        self.vain_ehto(ks.ehto_linkki_muualta, p, "osoittaa sisaan")

    def test_oma_sisainen_symlinkki_ja_naapurin_nimi_eivat_esta(self):
        p = self.ymparisto()
        os.symlink(p + "/opt/node", p + "/opt/oma")
        os.symlink(p + "-toinen", os.path.join(self.juuri, "naapuri"))
        self.assertIsNone(self.syy(p))

    @unittest.skipUnless(EI_ROOT, "root lukee kaiken")
    def test_lukukelvoton_kansio_on_epaselva(self):
        p = self.ymparisto()
        suljettu = os.path.join(self.juuri, "suljettu")
        os.mkdir(suljettu)
        self.addCleanup(os.chmod, suljettu, 0o700)
        os.chmod(suljettu, 0o300)
        self.vain_ehto(ks.ehto_linkki_muualta, p, "ei voitu lukea")
        os.chmod(suljettu, 0)       # systemd:n inaccessible/dir: kukaan ei kayta
        self.assertIsNone(self.syy(p))

    def test_prosessi(self):
        p = self.ymparisto()
        uni = [sys.executable, "-c", "import time; print(1, flush=True); time.sleep(60)"]
        for kom, kw in ((uni, {"cwd": p}), (uni + [p + "/opt"], {}), (uni, {"env": {**os.environ, "KOE": p}})):
            pr = subprocess.Popen(kom, stdout=subprocess.PIPE, **kw)
            try:
                pr.stdout.readline()
                self.vain_ehto(ks.ehto_prosessi, p, "prosessi")
            finally:
                pr.kill()
                pr.wait()
                pr.stdout.close()
        self.assertIsNone(self.syy(p))

    def test_prosessilistaa_ei_saada(self):
        p = self.ymparisto()
        aito = os.listdir
        with mock.patch.object(ks.os, "listdir", side_effect=lambda d=".": [] if d == "/proc" else aito(d)):
            self.assertIn("ei voitu lukea", self.syy(p))

    def test_git_kopio(self):
        p = self.ymparisto()
        repo = os.path.join(p, "home", "repo")
        subprocess.run(["git", "init", "-q", repo], check=True)
        Path(repo, "tyo.txt").write_text("tallentamatta")
        self.vain_ehto(ks.ehto_git, p, "git-kopio home/repo")
        with mock.patch.object(ks.pk, "tarkista", return_value=[]) as m:    # poista_klooni sanoo: kaikki tallessa
            self.assertIsNone(self.syy(p))
        m.assert_called_once_with(repo, self.juuri)

    def test_git_tyopuu_ja_paljas_repo(self):
        p = self.ymparisto("a/koe")
        Path(p, "opt", ".git").write_text("gitdir: /muualla\n")
        self.vain_ehto(ks.ehto_git, p, "repo on muualla")
        q = self.ymparisto("b/koe")
        subprocess.run(["git", "init", "-q", "--bare", os.path.join(q, "r")], check=True)
        self.vain_ehto(ks.ehto_git, q, "paljas")

    def test_jokainen_ehto_on_listalla(self):
        ehdot = {v for n, v in vars(ks).items() if n.startswith("ehto_")}
        self.assertEqual(set(ks.EHDOT), ehdot)

    def test_vakiot(self):
        rakenna = Path(__file__).resolve().parent.parent / "isanta/openclaw/koe126/rakenna.sh"
        self.assertEqual(re.search(r"^MERKKI=(\S+)$", rakenna.read_text(), re.M).group(1), ks.MERKKI)
        self.assertEqual((ks.SAILYTYS_S, ks.MUUTTUMATON_S), (5 * VRK, VRK))
        self.assertEqual(ks.JUURI, "/opt/agentscope/tyo")


class Poisto(Pohja):
    def test_kuiva_ajo_ei_muuta_mitaan(self):
        p = self.ymparisto()
        ennen = ks.pk._sormenjalki(self.tmp)
        luvut, rivit = self.siivoa(poistetaan=False)
        self.assertEqual(luvut[:2], (1, 0))
        self.assertIn("POISTETTAISIIN " + p, rivit[0])
        self.assertEqual(ks.pk._sormenjalki(self.tmp), ennen)

    def test_muutos_tarkistuksen_aikana_palauttaa(self):
        p = self.ymparisto()
        ennen = ks.pk._sormenjalki(p)
        Path(p, "opt", "uusi").write_text("x")
        self.assertIn("muuttui", ks.poista(p, ennen))
        self.assertEqual(os.listdir(os.path.dirname(p)), ["koe"])
        self.assertTrue(os.path.exists(os.path.join(p, "opt", "uusi")))

    def test_prosessi_siirron_jalkeen_palauttaa(self):
        p = self.ymparisto()
        with mock.patch.object(ks, "prosessi_kayttaa", return_value="prosessi 1") as m:
            self.assertEqual(ks.poista(p, ks.pk._sormenjalki(p)), "prosessi 1")
        self.assertEqual(len(m.call_args[0][0]), 2)     # vanha ja uusi nimi
        self.assertEqual(os.listdir(os.path.dirname(p)), ["koe"])

    def test_kesken_jaanyt_poisto_jatkuu_seuraavalla_ajolla(self):
        p = self.ymparisto()
        with mock.patch.object(ks.shutil, "rmtree", side_effect=PermissionError("salaisuus")):
            luvut, rivit = self.siivoa()
        self.assertEqual(luvut, (0, 1, 0))
        self.assertIn("PermissionError", rivit[0])
        self.assertNotIn("salaisuus", rivit[0])
        jaannos = os.listdir(os.path.dirname(p))
        self.assertTrue(jaannos[0].startswith(ks.KARANTEENI))
        self.assertIn(ks.MERKKI, os.listdir(os.path.join(os.path.dirname(p), jaannos[0])))
        self.assertEqual(self.siivoa()[0][:2], (1, 0))
        self.assertEqual(os.listdir(os.path.dirname(p)), [])

    def test_symlinkin_kohdetta_ei_poisteta(self):
        p = self.ymparisto()
        Path(self.koti, "tarkea").write_text("x")
        os.symlink(self.koti, os.path.join(p, "ulos"))
        os.symlink(self.koti, os.path.join(p, "opt", "ulos"))
        self.assertEqual(self.siivoa()[0][:2], (1, 0))
        self.assertEqual(os.listdir(self.koti), ["tarkea"])

    def test_virhe_yhdessa_ei_esta_muita(self):
        self.ymparisto("a/koe")
        b = self.ymparisto("b/koe")
        aito = ks.tarkista
        with mock.patch.object(ks, "tarkista", side_effect=lambda p, t: aito(p, t) if p == b else 1 / 0):
            luvut, rivit = self.siivoa()
        self.assertEqual(luvut[:2], (1, 1))
        self.assertIn("ZeroDivisionError", rivit[0])

    def test_aikaraja_ei_poista(self):
        p = self.ymparisto()
        t = self.tilanne()
        aito = t.skannaa
        t.skannaa = lambda: (aito(), setattr(t, "loppu", 0))
        self.assertEqual(ks.siivoa(t, True), (0, 1, 0))
        self.assertTrue(os.path.isdir(p))


class Komento(Pohja):
    def aja(self, asetus, *args, uid=1000):
        ymp = {k: v for k, v in os.environ.items() if k != "CLAUDEJONO_KOESIIVOUS"}
        if asetus is not None:
            ymp["CLAUDEJONO_KOESIIVOUS"] = asetus
        ulos = io.StringIO()
        ehdot = tuple(e for e in ks.EHDOT if e is not ks.ehto_omistaja)
        with mock.patch.dict(os.environ, ymp, clear=True), contextlib.redirect_stdout(ulos), \
                mock.patch.object(ks.time, "time", return_value=self.nyt), mock.patch.object(ks, "EHDOT", ehdot), \
                mock.patch.object(ks.os, "geteuid", return_value=uid):
            rc = ks.main(["--juuri", self.juuri, "--koti", self.koti, *args])
        return rc, ulos.getvalue()

    def test_vain_tasmallinen_asetus_poistaa(self):
        p = self.ymparisto()
        for asetus in (None, "", "1", "kylla", "POISTA", "kuiva"):
            rc, ulos = self.aja(asetus)
            self.assertEqual(rc, 0)
            self.assertIn("(kuiva-ajo): poistettaisiin 1", ulos)
            self.assertTrue(os.path.isdir(p))
        self.assertEqual(self.aja("pois"), (0, "koesiivous: pois paalta\n"))
        self.assertTrue(os.path.isdir(p))
        rc, ulos = self.aja("poista", "--lokirivi")
        self.assertEqual(rc, 0)
        self.assertRegex(ulos, r"^koesiivous: poistettu 1, ohitettu 0, vapautettu \d+ Mt\n$")
        self.assertFalse(os.path.exists(p))

    @unittest.skipUnless(EI_ROOT, "siivooja kieltaytyy rootina")
    def test_kova_raja_lopettaa_kesken_poiston_ja_merkki_sailyy(self):
        """Ajurin aikakatkaisu ei tapa runuserin lasta: siivoojan on lopetettava itsensa (PR #659, tarkastaja)."""
        self.assertLess(ks.KOVA_RAJA_S, ajuri.KOESIIVOUS_AIKARAJA_S)
        self.assertLess(ks.AIKARAJA_S, ks.KOVA_RAJA_S)
        p = self.ymparisto()
        koodi = ("import sys, time; from claudejono import koesiivous as ks; aito = time.time\n"
                 "ks.time.time = lambda: aito() + 6 * 86400\n"
                 "ks.KOVA_RAJA_S = 1; ks.shutil.rmtree = lambda p: time.sleep(30)\n"
                 "ks.main(['--juuri', sys.argv[1], '--koti', sys.argv[2]])")
        # Polku kulkee argumenttina, mutta siivooja ei laske itseaan kayttajaksi.
        r = subprocess.run([sys.executable, "-B", "-c", koodi, self.juuri, self.koti], timeout=20, capture_output=True,
                           cwd=Path(__file__).resolve().parent.parent, env={**os.environ, "CLAUDEJONO_KOESIIVOUS": "poista"})
        self.assertEqual(r.returncode, -signal.SIGALRM, r)
        jaannos, = os.listdir(os.path.dirname(p))
        self.assertTrue(jaannos.startswith(ks.KARANTEENI))
        self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(p), jaannos, ks.MERKKI)))
        self.assertEqual(self.siivoa()[0][:2], (1, 0))

    def test_ei_rootina(self):
        p = self.ymparisto()
        self.assertEqual(self.aja("poista", uid=0)[0], 2)
        self.assertTrue(os.path.isdir(p))


class Ajurikutsu(unittest.TestCase):
    ENV = {"CLAUDEJONO_KAYTTAJA": "claudejono", "YOJONO_TELEGRAM_TOKEN": "x", "GIT_SSH_COMMAND": "x"}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tila = Path(tmp.name)
        self.kutsut = []

    def suorita(self, kom, **kw):
        self.kutsut.append((kom, kw))
        return SimpleNamespace(returncode=0, stdout="koesiivous: rivi\x1b\n", stderr="")

    def kutsu(self, env=None, suorita=None, nyt=1e9):
        with contextlib.redirect_stderr(io.StringIO()) as virta:
            r = ajuri.siivoa_koeymparistot(self.tila, "/opt/agentscope", self.ENV if env is None else env,
                                           suorita or self.suorita, nyt)
        self.assertEqual(virta.getvalue(), r + "\n" if r else "")     # tasan yksi lokirivi
        return r

    def test_agenttikayttajana_ilman_ajurin_tunnuksia(self):
        self.assertEqual(self.kutsu(), "koesiivous: rivi ")
        (kom, kw), = self.kutsut
        self.assertEqual(kom[:4], [ajuri.RUNUSER, "-u", "claudejono", "--"])
        self.assertEqual(kom[kom.index("--juuri") + 1], "/opt/agentscope/tyo")
        self.assertEqual(set(kw["env"]), {"PATH", "HOME", "USER", "LOGNAME", "LANG", "CLAUDEJONO_KOESIIVOUS"})
        self.assertEqual(kw["env"]["CLAUDEJONO_KOESIIVOUS"], "")
        self.assertTrue(Path(kw["cwd"], "claudejono", "koesiivous.py").is_file())

    def test_asetus_valittyy(self):
        self.kutsu({**self.ENV, "CLAUDEJONO_KOESIIVOUS": "poista"})
        self.assertEqual(self.kutsut[0][1]["env"]["CLAUDEJONO_KOESIIVOUS"], "poista")

    def test_kerran_vuorokaudessa(self):
        self.kutsu(nyt=1e9)
        self.assertIsNone(self.kutsu(nyt=1e9 + 86399))
        self.assertEqual(len(self.kutsut), 1)
        self.kutsu(nyt=1e9 + 86400)
        self.assertEqual(len(self.kutsut), 2)

    def test_ei_kutsua(self):
        for env in ({}, {"CLAUDEJONO_KAYTTAJA": "root"}, {"CLAUDEJONO_KAYTTAJA": "a b"},
                    {**self.ENV, "CLAUDEJONO_KOESIIVOUS": "pois"}):
            self.assertIsNone(self.kutsu(env))
        self.assertEqual(self.kutsut, [])

    def test_virhe_ei_kaada_eika_toistu(self):
        for virhe in (FileNotFoundError("salaisuus"), subprocess.TimeoutExpired("salaisuus", 1)):
            (self.tila / ajuri.KOESIIVOUS_TILA).unlink(missing_ok=True)
            r = self.kutsu(suorita=mock.Mock(side_effect=virhe))
            self.assertIn(type(virhe).__name__, r)
            self.assertNotIn("salaisuus", r)
            self.assertIsNone(self.kutsu())
        self.assertEqual(self.kutsut, [])

    def test_ilman_tilatiedostoa_ei_ajeta(self):
        (self.tila / ajuri.KOESIIVOUS_TILA).mkdir()
        self.assertIn("epaonnistui", self.kutsu())
        self.assertEqual(self.kutsut, [])

    def test_rikkinainen_tilatiedosto(self):
        for sisalto in ("", "[]", json.dumps({"aika": None}), json.dumps({"aika": 2e9})):
            (self.tila / ajuri.KOESIIVOUS_TILA).write_text(sisalto)
            self.assertEqual(self.kutsu(), "koesiivous: rivi ")

    def test_main_kutsuu_vain_kaistalta_1(self):
        repo = self.tila / "docs"
        repo.mkdir()
        for kaista, maara in ((1, 1), (2, 0)):
            with mock.patch.dict(os.environ, {"CLAUDEJONO_REPO": str(repo), "CLAUDEJONO_TYOHAK": str(self.tila)}), \
                    mock.patch.object(ajuri, "aja", return_value="valmis"), mock.patch.object(ajuri, "tarkista_kaista"), \
                    mock.patch.object(ajuri, "varjoarvioija", return_value=None), \
                    mock.patch.object(ajuri, "vie_telegram_kirjaus"), contextlib.redirect_stdout(io.StringIO()), \
                    mock.patch.object(ajuri, "siivoa_koeymparistot") as m:
                self.assertEqual(ajuri.main(["ajo", "--kaista", str(kaista)]), 0)
            self.assertEqual(m.call_count, maara)


if __name__ == "__main__":
    unittest.main()
