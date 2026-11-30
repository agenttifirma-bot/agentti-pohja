"""Testit aivo/koekirjaus.py:lle. Korvikkeet tarkistuksille, ei oikeaa systemd:ta, verkkoa eika mallikutsuja."""
import json
import os
import stat
import tempfile
import unittest
from datetime import datetime, timezone

from aivo import koekirjaus as k, vartija_osumat

ARVO = "KANARIA-ARVO-9f3c"          # testiaineiston arvo: ei saa paatya tiedostoon eika tulosteeseen
POLKU = "/var/lib/kanaria-polku"
NYT = datetime(2026, 12, 7, 7, 30, tzinfo=timezone.utc)


def _ok():
    return [(k.OK, "x: yksi"), (k.OK, "x: kaksi")]


class Pohja(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ulos = os.path.join(self.tmp.name, "tulos.md")
        self.tuloste = []

    def aja(self, osat, *argv):
        return k.main(["--ulos", self.ulos] + list(argv), osat=osat, nyt=NYT, tulosta=self.tuloste.append)

    def sisalto(self):
        with open(self.ulos, encoding="utf-8") as f:
            return f.read()


class PaaohjelmaTesti(Pohja):
    def test_kaikki_ok_paluuarvo_0_ja_tiedosto(self):
        self.assertEqual(self.aja([("x", _ok)]), 0)
        s = self.sisalto()
        self.assertIn("OK       x: yksi", s)
        self.assertIn("Yhteensa: OK 2, VIKA 0, OHITETTU 0", s)
        self.assertIn("Aika: 2026-12-07T07:30:00+00:00", s)
        self.assertEqual(stat.S_IMODE(os.stat(self.ulos).st_mode), 0o600)

    def test_yksi_vika_paluuarvo_1(self):
        osat = [("x", _ok), ("y", lambda: [(k.VIKA, "y: rikki")])]
        self.assertEqual(self.aja(osat), 1)
        self.assertIn("VIKA     y: rikki", self.sisalto())

    def test_ohitettu_ei_vaikuta_paluuarvoon(self):
        self.assertEqual(self.aja([("x", lambda: [(k.OHITETTU, "x: ei asennettu")])]), 0)

    def test_kaatuva_tarkistus_on_vika_ja_vain_tyyppi(self):
        def kaatuu():
            raise PermissionError("%s %s" % (POLKU, ARVO))
        self.assertEqual(self.aja([("x", _ok), ("kaatuja", kaatuu)]), 1)
        s = self.sisalto()
        self.assertIn("VIKA     kaatuja: PermissionError", s)
        self.assertNotIn(ARVO, s)
        self.assertNotIn(POLKU, s)

    def test_tarkistuksen_oma_tuloste_ei_paady_minnekaan(self):
        def puhuu():
            print("raaka %s" % ARVO)
            return [(k.OK, "x: puhuja")]
        self.assertEqual(self.aja([("x", puhuu)]), 0)
        self.assertNotIn(ARVO, self.sisalto())
        self.assertNotIn(ARVO, "\n".join(self.tuloste))

    def test_olemassa_olevaa_tiedostoa_ei_korvata(self):
        with open(self.ulos, "w") as f:
            f.write("vanha")
        self.assertEqual(self.aja([("x", _ok)]), 1)
        self.assertEqual(self.sisalto(), "vanha")
        self.assertIn("VIKA     tulostiedosto: FileExistsError", self.tuloste)

    def test_oletuspolku_tyokalualueen_vakiosta(self):
        from aivo import tyokalualue
        self.assertEqual(k.oletuspolku(NYT), os.path.join(tyokalualue.OLETUS_JUURI, "koekirjaus-20261207-073000.md"))


def asennus_korvike(rivit, rc=None):
    kutsut = []

    def tarkistus(argv, tulosta):
        kutsut.append(argv)
        for r in rivit:
            tulosta(r)
        return rc if rc is not None else (1 if any(r.startswith("VIKA") for r in rivit) else 0)
    return tarkistus, kutsut


class AsennusTesti(Pohja):
    RIVIT = ["OK   commit: abcdef012345",
             "OK   palvelu aivo-chat: active",
             "VIKA avain /etc/aivo/chat-salasana: oikeudet 644 (pitaa olla 600) %s" % ARVO,
             "OHITETTU taustaajo: aivo-taustaajo.timer ei ole asennettu (LoadState not-found)",
             "VIKA taustajono %s/tyot: puuttuu; korjaus: install -d %s" % (POLKU, ARVO)]

    def test_tilat_ja_nimet_ilman_syita_ja_polkuja(self):
        t, kutsut = asennus_korvike(self.RIVIT)
        rivit = k.asennus_rivit("abcdef0", "/koodi", tarkistus=t)
        self.assertEqual(kutsut, [["abcdef0", "--koodi", "/koodi"]])
        self.assertEqual(rivit, [(k.OK, "asennus: commit"), (k.OK, "asennus: palvelu aivo-chat"),
                                 (k.VIKA, "asennus: avain"), (k.OHITETTU, "asennus: taustaajo"),
                                 (k.VIKA, "asennus: taustajono")])

    def test_ilman_committia_head_ja_commit_ohitettu(self):
        t, kutsut = asennus_korvike(["OK   commit: 1234567890ab"])
        rivit = k.asennus_rivit("", "/koodi", tarkistus=t, ajuri=lambda kom: (0, "1234567890ab" + "0" * 28))
        self.assertEqual(kutsut[0][0], "1234567890ab" + "0" * 28)
        self.assertEqual(rivit, [(k.OHITETTU, "asennus: commit")])

    def test_tulkitsematon_rivi_ja_paluuarvo_ilman_vikaa(self):
        t, _ = asennus_korvike(["sekava rivi"], rc=1)
        rivit = k.asennus_rivit("abc1234", "/k", tarkistus=t)
        self.assertIn((k.VIKA, "asennus: tulkitsematon rivi"), rivit)
        t, _ = asennus_korvike(["OK   commit: x"], rc=1)
        self.assertIn((k.VIKA, "asennus: paluuarvo 1"), k.asennus_rivit("abc1234", "/k", tarkistus=t))

    def test_paaohjelman_kautta_testiaineiston_arvo_ei_paady_tiedostoon(self):
        t, _ = asennus_korvike(self.RIVIT)
        osat = [("asennus", lambda: k.asennus_rivit("abcdef0", "/koodi", tarkistus=t))]
        self.assertEqual(self.aja(osat), 1)
        s = self.sisalto()
        for kielletty in (ARVO, POLKU, "/etc/aivo", "abcdef012345", "644", "LoadState"):
            self.assertNotIn(kielletty, s)
            self.assertNotIn(kielletty, "\n".join(self.tuloste))
        self.assertIn("VIKA     asennus: avain", s)

    def test_puhdista_nimi(self):
        self.assertEqual(k.puhdista_nimi("terve /terve"), "terve")
        self.assertEqual(k.puhdista_nimi("kansio yksityinen/chat"), "kansio yksityinen/chat")
        self.assertEqual(k.puhdista_nimi("X=%s" % ARVO), "nimeton")
        self.assertEqual(k.puhdista_nimi("a`$(rm)|b"), "armb")


def ajuri_agentit(loadstate="loaded", kayttaja="root"):
    def ajuri(kom):
        if kom[:4] == ["systemctl", "show", "-p", "LoadState"]:
            return 0, loadstate
        if kom[:4] == ["systemctl", "show", "-p", "User"]:
            return 0, kayttaja
        return 1, ""
    return ajuri


class AgentitTesti(unittest.TestCase):
    def test_ei_asennettu_ohitettu(self):
        self.assertEqual(k.agentti_rivit(ajuri_agentit("not-found"), euid=0, tarkistus=lambda: []),
                         [(k.OHITETTU, "agentit: palvelua ei ole asennettu")])

    def test_rikki_vika(self):
        self.assertEqual(k.agentti_rivit(ajuri_agentit("masked"), euid=0)[0][0], k.VIKA)

    def test_eri_kayttaja_ohitettu_eika_tarkistusta_ajeta(self):
        def ei_saa():
            raise AssertionError("ei saa ajaa")
        self.assertEqual(k.agentti_rivit(ajuri_agentit(kayttaja="root"), euid=12345, tarkistus=ei_saa)[0][0],
                         k.OHITETTU)

    def test_oikea_kayttaja_virheista_vain_nimi(self):
        virheet = ["jono: oikeuksien pitaa olla 2770", "kulukirjanpito: kansioon %s ei voi kirjoittaa %s" % (POLKU, ARVO)]
        rivit = k.agentti_rivit(ajuri_agentit(kayttaja="root"), euid=0, tarkistus=lambda: virheet)
        self.assertEqual(rivit, [(k.VIKA, "agentit: jono"), (k.VIKA, "agentit: kulukirjanpito")])
        self.assertEqual(k.agentti_rivit(ajuri_agentit(kayttaja="root"), euid=0, tarkistus=lambda: []),
                         [(k.OK, "agentit: tarkista")])


class AliprosessiTesti(Pohja):
    """Rootina agenttiosa ajetaan aliprosessissa palvelun kayttajana. Komentoajuri on korvike: runuseria ei ajeta."""
    KAYTTAJA = "root"     # pwd.getpwnam onnistuu kaikkialla; uid korvataan setUpissa

    def ajuri(self, kayttaja=None):
        return ajuri_agentit(kayttaja=kayttaja or self.KAYTTAJA)

    def setUp(self):
        super().setUp()
        self.kutsut = []
        # Palvelun kayttajan uid on 0 (root), joten "rootin" euid simuloidaan arvolla 0 ja palvelun uid
        # korvataan arvolla 4242 paikkaamalla apufunktio.
        alkup = k._palvelun_kayttaja
        self.addCleanup(setattr, k, "_palvelun_kayttaja", alkup)

        def korvike(ajuri):
            on, uid, nimi = alkup(ajuri)
            return (on, 4242, "aivo-agentti-testi") if on else (on, uid, nimi)
        k._palvelun_kayttaja = korvike

    def komentoajuri(self, rc=0, ulos="", poikkeus=None):
        def f(komento, aikaraja, cwd):
            self.kutsut.append((komento, aikaraja, cwd))
            if poikkeus:
                raise poikkeus
            return rc, ulos
        return f

    def agentit(self, komentoajuri, euid=0):
        return k.agentti_rivit(self.ajuri(), euid=euid, aliprosessi=lambda kayttaja: k.agentit_aliprosessissa(
            kayttaja, komentoajuri=komentoajuri, aikaraja=7, koodi="/koodi"))

    def test_root_ja_aliprosessi_ok(self):
        rivit = self.agentit(self.komentoajuri(0, "OK       agentit: tarkista\n"
                                                 "OHITETTU agentit: kulukirjanpito vain palvelun liitoksilla\n"))
        self.assertEqual(rivit, [(k.OK, "agentit: tarkista"),
                                 (k.OHITETTU, "agentit: kulukirjanpito vain palvelun liitoksilla")])
        komento, aikaraja, cwd = self.kutsut[0]
        self.assertEqual(komento[:5], ["runuser", "-u", "aivo-agentti-testi", "--", k.sys.executable])
        self.assertEqual(komento[5:7], ["-I", "-c"])
        self.assertEqual(komento[-1], "/koodi")
        self.assertEqual((aikaraja, cwd), (7, "/koodi"))

    def test_aliprosessin_vika_rivit_ilman_polkuja(self):
        rivit = self.agentit(self.komentoajuri(0, "VIKA     agentit: jono %s\nVIKA     agentit: PermissionError\n" % POLKU))
        self.assertEqual(rivit, [(k.VIKA, "agentit: jono"), (k.VIKA, "agentit: PermissionError")])

    def test_aliprosessi_kaatuu_vika_ilman_tulostetta(self):
        rivit = self.agentit(self.komentoajuri(1, "Traceback %s %s\n" % (POLKU, ARVO)))
        self.assertIn((k.VIKA, "agentit: aliprosessi kaatui (paluuarvo 1)"), rivit)
        self.assertIn((k.VIKA, "agentit: tulkitsematon rivi"), rivit)
        self.assertNotIn(ARVO, repr(rivit))
        self.assertNotIn(POLKU, repr(rivit))
        self.assertEqual(self.agentit(self.komentoajuri(0, "")), [(k.VIKA, "agentit: aliprosessi ei tulostanut")])

    def test_aliprosessin_kaynnistys_kaatuu_vain_tyyppi(self):
        rivit = self.agentit(self.komentoajuri(poikkeus=FileNotFoundError("%s %s" % (POLKU, ARVO))))
        self.assertEqual(rivit, [(k.VIKA, "agentit: FileNotFoundError")])

    def test_aikaraja_ylittyy(self):
        rivit = self.agentit(self.komentoajuri(poikkeus=k.subprocess.TimeoutExpired(["runuser"], 7)))
        self.assertEqual(rivit, [(k.VIKA, "agentit: TimeoutExpired")])

    def test_liikaa_riveja(self):
        rivit = self.agentit(self.komentoajuri(0, "OK agentit: x\n" * (k.ALI_RIVEJA_MAX + 5)))
        self.assertEqual(len(rivit), k.ALI_RIVEJA_MAX + 1)
        self.assertEqual(rivit[-1], (k.VIKA, "agentit: liikaa riveja"))

    def test_palvelua_ei_asennettu_ohitettu_eika_aliprosessia(self):
        rivit = k.agentti_rivit(ajuri_agentit("not-found"), euid=0, aliprosessi=self.fail)
        self.assertEqual(rivit, [(k.OHITETTU, "agentit: palvelua ei ole asennettu")])

    def test_muu_kuin_root_eri_kayttaja_ohitettu_eika_aliprosessia(self):
        rivit = k.agentti_rivit(self.ajuri(), euid=12345, aliprosessi=self.fail, tarkistus=self.fail)
        self.assertEqual(rivit, [(k.OHITETTU, "agentit: eri kayttaja kuin agenttipalvelulla")])

    def test_palvelun_kayttajana_suora_ajo_ennallaan(self):
        rivit = k.agentti_rivit(self.ajuri(), euid=4242, aliprosessi=self.fail, tarkistus=lambda: [])
        self.assertEqual(rivit, [(k.OK, "agentit: tarkista")])

    def test_paaohjelman_kautta_yksi_tiedosto(self):
        osat = [("asennus", lambda: [(k.OK, "asennus: commit")]),
                ("agentit", lambda: self.agentit(self.komentoajuri(0, "OK       agentit: tarkista\n"))),
                ("vartija", lambda: [(k.OK, "vartija: osumat")])]
        self.assertEqual(self.aja(osat), 0)
        s = self.sisalto()
        for rivi in ("OK       asennus: commit", "OK       agentit: tarkista", "OK       vartija: osumat"):
            self.assertIn(rivi, s)
        self.assertNotIn("eri kayttaja", s)


class AliprosessinPaaohjelmaTesti(unittest.TestCase):
    """Aliprosessin oma paaohjelma: tulostaa vain tilarivit."""

    def aja(self, kirjoitettava, tarkistus):
        ulos = []
        ajuri = ajuri_agentit(kayttaja="root")
        alkup = k.os.geteuid
        k.os.geteuid = lambda: 0
        try:
            rc = k.agentit_aliprosessina(tulosta=ulos.append, ajuri=ajuri, tarkistus=tarkistus,
                                         kulukansio_kirjoitettava=lambda: kirjoitettava)
        finally:
            k.os.geteuid = alkup
        return rc, ulos

    def test_kulukansio_ei_kirjoitettava_ohitettu(self):
        saatu = []
        rc, ulos = self.aja(False, lambda kulukirjanpito: saatu.append(kulukirjanpito) or [])
        self.assertEqual(rc, 0)
        self.assertEqual(saatu, [False])
        self.assertEqual(ulos, ["OK       agentit: tarkista",
                                "OHITETTU agentit: kulukirjanpito vain palvelun liitoksilla"])

    def test_kulukansio_kirjoitettava_tarkistetaan_ja_vika(self):
        saatu = []
        rc, ulos = self.aja(True, lambda kulukirjanpito: saatu.append(kulukirjanpito) or ["kulukirjanpito: x %s" % ARVO])
        self.assertEqual(saatu, [True])
        self.assertEqual(ulos, ["VIKA     agentit: kulukirjanpito",
                                "VIKA     agentit: kulukansio kirjoitettavissa palvelun ulkopuolella"])
        _, ulos = self.aja(True, lambda kulukirjanpito: [])
        self.assertEqual(ulos, ["OK       agentit: tarkista",
                                "VIKA     agentit: kulukansio kirjoitettavissa palvelun ulkopuolella"])

    def test_kaatuva_tarkistus_vain_tyyppi(self):
        def kaatuu(kulukirjanpito):
            raise OSError(ARVO)
        rc, ulos = self.aja(False, kaatuu)
        self.assertEqual((rc, ulos), (0, ["VIKA     agentit: OSError"]))

    def test_tuloste_kelpaa_vanhemmalle(self):
        _, ulos = self.aja(False, lambda kulukirjanpito: [])
        rivit = k.agentit_aliprosessissa("x", komentoajuri=lambda kom, a, c: (0, "\n".join(ulos)), koodi="/k")
        self.assertEqual(rivit, [(k.OK, "agentit: tarkista"),
                                 (k.OHITETTU, "agentit: kulukirjanpito vain palvelun liitoksilla")])


class OikeaAliprosessiTesti(unittest.TestCase):
    """Oikea prosessi ilman runuseria: komennosta poistetaan 'runuser -u X --'. Palvelua ei ole testikoneella."""

    def ilman_runuseria(self, komento, aikaraja, cwd):
        self.assertEqual(komento[:4], ["runuser", "-u", "x", "--"])
        return k.aja_aliprosessi(komento[4:], aikaraja, cwd)

    def test_ali_koodi_toimii_eristettyna_ja_tuloste_kelpaa(self):
        with tempfile.TemporaryDirectory() as d:
            alkup = os.getcwd()
            os.chdir(d)
            try:
                rivit = k.agentit_aliprosessissa("x", komentoajuri=self.ilman_runuseria)
            finally:
                os.chdir(alkup)
        self.assertTrue(rivit, rivit)
        for tila, nimi in rivit:
            self.assertIn(tila, k.TILAT)
            self.assertTrue(nimi.startswith("agentit"), nimi)
        self.assertNotIn("aliprosessi", repr(rivit))
        self.assertNotIn("tulkitsematon", repr(rivit))

    def test_aikaraja_lopettaa_prosessiryhman(self):
        import sys
        import time
        komento = [sys.executable, "-I", "-c", "import time; time.sleep(30)"]
        alku = time.monotonic()
        with self.assertRaises(k.subprocess.TimeoutExpired):
            k.aja_aliprosessi(komento, 0.5, "/")
        self.assertLess(time.monotonic() - alku, 10)

    def test_ymparisto_on_minimi(self):
        import sys
        os.environ["KOEKIRJAUS_TESTI_ARVO"] = ARVO
        self.addCleanup(os.environ.pop, "KOEKIRJAUS_TESTI_ARVO", None)
        rc, ulos = k.aja_aliprosessi([sys.executable, "-I", "-c", "import os; print(sorted(os.environ))"], 10, "/")
        self.assertEqual(rc, 0)
        self.assertNotIn("KOEKIRJAUS_TESTI_ARVO", ulos)
        self.assertNotIn(ARVO, ulos)


class VartijaTesti(unittest.TestCase):
    def test_puuttuva_ohitettu_ja_luettu_ok_ilman_lukuja(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(k.vartija_rivit(d)[0][0], k.OHITETTU)
            with open(os.path.join(d, vartija_osumat.TIEDOSTO), "w") as f:
                f.write(json.dumps({"tapahtuma": "ratkaisu", "vartija": "esta", "ratkaisu": "hylatty",
                                    "lahde": "luovutus", "tunnus": ARVO}) + "\n")
            self.assertEqual(k.vartija_rivit(d), [(k.OK, "vartija: osumat")])


if __name__ == "__main__":
    unittest.main()
