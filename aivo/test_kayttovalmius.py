"""Testit aivo/kayttovalmius.py:lle. Vaarennetty systemctl muodostaa show-tulosteen testiaineiston
yksikkotiedostoista (aivo/testidata/kayttovalmius), ja EnvironmentFile luetaan testiaineistosta. Oikeaa systemd:ta ei ajeta."""
import os
import re
import shlex
import unittest

from aivo import chat, kayttovalmius as k

JUURI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AINEISTO = os.path.join(JUURI, "aivo", "testidata", "kayttovalmius")
KANARIAT = ("KANARIA", "/var/lib/aivo-yksityinen", "qwen/", "paalla", "/etc/aivo/chat.env")


def aineisto(nimi):
    with open(os.path.join(AINEISTO, nimi), encoding="utf-8") as f:
        return f.read()


def show(yksikkoteksti, ominaisuus):
    """systemctl show -p OMINAISUUS --value yksikkotiedostosta (Environment, EnvironmentFiles, ExecStart, LoadState)."""
    rivit = [r.strip() for r in yksikkoteksti.splitlines()]
    arvot = [r.split("=", 1)[1] for r in rivit if r.startswith(ominaisuus.rstrip("s") + "=")]
    if ominaisuus == "LoadState":
        return "loaded\n"
    if ominaisuus == "Environment":
        parit = [p for a in arvot for p in shlex.split(a)]
        return " ".join('"%s"' % p if " " in p else p for p in parit) + "\n"
    if ominaisuus == "EnvironmentFiles":
        return "".join("%s (ignore_errors=%s)\n" % (a.lstrip("-"), "yes" if a.startswith("-") else "no")
                       for a in arvot)
    if ominaisuus == "ExecStart":
        return "".join("{ path=%s ; argv[]=%s ; ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid=0 ; "
                       "code=(null) ; status=0/0 }\n" % (a.split()[0], a) for a in arvot)
    raise AssertionError(ominaisuus)


class Ymparisto:
    """Vaarennetty systemctl ja tiedostolukija. yksikot: {nimi: yksikkoteksti}; tiedostot: {polku: teksti tai poikkeus}."""

    def __init__(self, yksikot, tiedostot):
        self.yksikot, self.tiedostot, self.komennot = yksikot, tiedostot, []

    def ajuri(self, komento):
        self.komennot.append(komento)
        assert komento[:3] == ["systemctl", "show", "-p"] and komento[4] == "--value", komento
        teksti = self.yksikot.get(komento[5])
        if teksti is None:
            return 0, "not-found\n" if komento[3] == "LoadState" else "\n"
        return 0, show(teksti, komento[3])

    def lukija(self, polku):
        arvo = self.tiedostot.get(polku, FileNotFoundError(2, "ei"))
        if isinstance(arvo, Exception):
            raise arvo
        return arvo

    def aja(self, argv=()):
        rivit = []
        rc = k.main(list(argv), ajuri=self.ajuri, lukija=self.lukija, tulosta=rivit.append)
        return rc, rivit


def tila(env_tiedosto, haku_osoite=False, agentit=True, tausta=True):
    taustaajo = aineisto("aivo-taustaajo.service")
    if haku_osoite:
        taustaajo += "Environment=AIVO_HAKU_OSOITE=http://KANARIA-OSOITE:8890\n"
    yksikot = {k.CHAT: aineisto("aivo-chat.service")}
    if tausta:
        yksikot[k.TAUSTA] = taustaajo
    if agentit:
        yksikot[k.AGENTIT] = "[Service]\nExecStart=/usr/bin/python3 -m aivo.agentti_ajuri palvele\n"
    return Ymparisto(yksikot, {"/etc/aivo/chat.env": aineisto(env_tiedosto)})


def rivi(rivit, toiminto):
    osumat = [r for r in rivit if r.startswith(toiminto + ":")]
    assert len(osumat) == 1, (toiminto, rivit)
    return osumat[0]


class TestAineistolla(unittest.TestCase):
    def assertEiArvoja(self, rivit):
        teksti = "\n".join(rivit)
        for kanaria in KANARIAT:
            self.assertNotIn(kanaria, teksti)

    def test_kaikki_kunnossa(self):
        y = tila("chat-kunnossa.ymparisto", haku_osoite=True)
        rc, rivit = y.aja()
        self.assertEqual(rc, 0, rivit)
        self.assertEqual(len(rivit), len(k.TOIMINNOT))
        self.assertTrue(all(r.endswith(" valmis") for r in rivit), rivit)
        self.assertEiArvoja(rivit)
        # vain lukukomentoja
        self.assertTrue(all(c[:2] == ["systemctl", "show"] for c in y.komennot))

    def test_puuttuva_rivi(self):
        rc, rivit = tila("chat-puuttuva.ymparisto").aja()
        self.assertEqual(rc, 1)
        self.assertEqual(rivi(rivit, "paluupolut"), "paluupolut:       puuttuu: AIVO_TULOS_REPO (aivo-chat.service)")
        self.assertIn("puuttuu: AIVO_TULOS_REPO (aivo-chat.service)", rivi(rivit, "syvenna-koonti"))
        self.assertTrue(rivi(rivit, "syvenna").endswith(" valmis"))
        self.assertTrue(rivi(rivit, "itsetarkistus").endswith(" valmis"))
        self.assertIn("AIVO_AGENTIT", rivi(rivit, "agenttitehtavat"))
        self.assertIn("AIVO_HAKU_JONO", rivi(rivit, "verkkohaku"))
        self.assertIn("AIVO_HAKU_OSOITE (aivo-taustaajo.service)", rivi(rivit, "verkkohaku"))
        self.assertEiArvoja(rivit)

    def test_tyhja_arvo(self):
        rc, rivit = tila("chat-tyhja.ymparisto").aja()
        self.assertEqual(rc, 1)
        self.assertIn("AIVO_TULOS_REPO (aivo-chat.service) (rivi on, arvo tyhja tai ei kelpaa)",
                      rivi(rivit, "paluupolut"))
        # EnvironmentFile voittaa Environment-rivin: tyhja AIVO_TAUSTA_JONO tiedostossa poistaa Syvenna-polun
        self.assertIn("AIVO_TAUSTA_JONO", rivi(rivit, "syvenna"))
        self.assertEiArvoja(rivit)

    def test_yksikko_puuttuu(self):
        rc, rivit = tila("chat-kunnossa.ymparisto", tausta=False, agentit=False).aja()
        self.assertEqual(rc, 1)
        self.assertIn("yksikko aivo-taustaajo.service ei ole asennettu", rivi(rivit, "syvenna"))
        self.assertIn("yksikko aivo-agentit.service ei ole asennettu", rivi(rivit, "agenttitehtavat"))
        self.assertTrue(rivi(rivit, "paluupolut").endswith(" valmis"))

    def test_valitsin_voittaa_ymparistomuuttujan(self):
        y = tila("chat-kunnossa.ymparisto", haku_osoite=True)
        y.yksikot[k.CHAT] = y.yksikot[k.CHAT].replace("--yksityinen-taustapaa openrouter",
                                                      "--yksityinen-taustapaa loopback")
        y.yksikot[k.CHAT] += "Environment=AIVO_YKSITYINEN_TAUSTAPAA=openrouter\n"
        rc, rivit = y.aja(["openrouter", "paluupolut"])
        self.assertEqual(rc, 1)
        self.assertEqual(len(rivit), 2)
        self.assertIn("AIVO_YKSITYINEN_TAUSTAPAA=openrouter (aivo-chat.service)", rivi(rivit, "openrouter"))
        self.assertNotIn("loopback", "\n".join(rivit))

    def test_valitsin_riittaa_ilman_rivia(self):
        y = tila("chat-puuttuva.ymparisto")
        y.yksikot[k.CHAT] = y.yksikot[k.CHAT].replace("palvele ", "palvele --tulos-repo=/KANARIA/repo ")
        rc, rivit = y.aja(["paluupolut"])
        self.assertEqual((rc, rivit), (0, ["paluupolut:       valmis"]))

    def test_lukuoikeus_puuttuu(self):
        y = tila("chat-kunnossa.ymparisto", haku_osoite=True)
        y.tiedostot["/etc/aivo/chat.env"] = PermissionError(13, "KANARIA viesti")
        rc, rivit = y.aja()
        self.assertEqual(rc, 2)
        self.assertIn("VIKA aivo-chat.service: EnvironmentFile /etc/aivo/chat.env: PermissionError", rivit[0])
        self.assertIn("asetuksia ei voitu lukea (aivo-chat.service)", rivi(rivit, "paluupolut"))
        self.assertNotIn("KANARIA", "\n".join(rivit))

    def test_pakollinen_tiedosto_puuttuu_valinnainen_ei(self):
        y = tila("chat-kunnossa.ymparisto", haku_osoite=True)
        del y.tiedostot["/etc/aivo/chat.env"]
        rc, rivit = y.aja(["luovutus"])
        self.assertEqual(rc, 2)
        self.assertIn("EnvironmentFile /etc/aivo/chat.env puuttuu", rivit[0])
        # -/etc/aivo/chat-valinnainen.env puuttuu aina aineistossa, eika se ole virhe (test_kaikki_kunnossa)

    def test_tuntematon_toiminto(self):
        rc, rivit = tila("chat-kunnossa.ymparisto").aja(["eiole"])
        self.assertEqual(rc, 2)
        self.assertIn("tuntematon toiminto: eiole", rivit[0])

    def test_systemctl_virhe(self):
        y = tila("chat-kunnossa.ymparisto")
        rivit = []
        rc = k.main(["luovutus"], ajuri=lambda c: (1, ""), lukija=y.lukija, tulosta=rivit.append)
        self.assertEqual(rc, 2)
        self.assertIn("VIKA aivo-chat.service: systemctl show -p LoadState aivo-chat.service epaonnistui", rivit[0])


class TestJasennys(unittest.TestCase):
    def test_ymparistotiedosto_vain_aivo_rivit(self):
        tulos = k.jasenna_ymparistotiedosto('MUU=x\n# AIVO_A=1\nAIVO_B = "y z"\nAIVO_C=\'q\'\nAIVO_D\n')
        self.assertEqual(tulos, {"AIVO_B": "y z", "AIVO_C": "q"})

    def test_environment_lainaus(self):
        self.assertEqual(k.jasenna_environment('HOME=/h "AIVO_X=a b" AIVO_Y='), {"AIVO_X": "a b", "AIVO_Y": ""})

    def test_valitsimet(self):
        v = k.valitsimet("{ path=/p ; argv[]=/p -m aivo.chat palvele --a 1 --b=2 --c ; ignore_errors=no }")
        self.assertEqual(v, {"--a": "1", "--b": "2", "--c": ""})


class TestTaulukkoKoodissa(unittest.TestCase):
    """Taulukon jokainen rivinimi ja valitsin esiintyy yha koodissa, jossa se luetaan."""

    def lahde(self, polku):
        with open(os.path.join(JUURI, polku), encoding="utf-8") as f:
            return f.read()

    def test_nimet_ja_valitsimet_lahteessa(self):
        nahty = set()
        for nimi, _, vaatimukset in k.TOIMINNOT:
            for v in vaatimukset:
                self.assertIn(v.yksikko, (k.CHAT, k.TAUSTA, k.AGENTIT))
                teksti = self.lahde(v.lahde)
                if not v.nimet:
                    self.assertIn(v.yksikko.rsplit(".", 1)[0], teksti, (nimi, v))
                for env, valitsin in v.nimet:
                    nahty.add(env)
                    self.assertRegex(teksti, r"""\.get\(["']%s["']""" % env, (nimi, v.lahde, env))
                    if valitsin:
                        # sama argparse-lause lukee valitsimen ja ymparistomuuttujan (valitsin voittaa)
                        lause = re.search(r'add_argument\("%s",[^\n]*\n?[^\n]*' % re.escape(valitsin), teksti)
                        self.assertIsNotNone(lause, (nimi, valitsin))
                        self.assertIn('"%s"' % env, lause.group(0), (nimi, valitsin))
        for odotettu in ("AIVO_TULOS_REPO", "AIVO_TAUSTA_JONO", "AIVO_YKSITYINEN_DATA", "AIVO_AGENTIT"):
            self.assertIn(odotettu, nahty)

    def test_itsetarkistuksen_sallitut_arvot(self):
        paalla = tuple(a for a, on in chat.ITSETARKISTUS_ARVOT.items() if on)
        v = [v for n, _, vv in k.TOIMINNOT if n == "itsetarkistus" for v in vv
             if v.nimet[:1] and v.nimet[0][0] == "AIVO_YKSITYINEN_ITSETARKISTUS"][0]
        self.assertEqual(v.sallitut, paalla)

    def test_aineisto_ei_ole_gitignoren_alla(self):
        # .gitignore ohittaa *.env-tiedostot: sellainen aineisto puuttuisi CI:sta (FileNotFoundError)
        nimet = os.listdir(AINEISTO)
        self.assertTrue(nimet)
        self.assertFalse([n for n in nimet if n.endswith(".env")], nimet)

    def test_toimintonimet_ascii_ja_yksilolliset(self):
        nimet = [t[0] for t in k.TOIMINNOT]
        self.assertEqual(len(nimet), len(set(nimet)))
        self.assertTrue(all(re.fullmatch(r"[a-z-]+", n) for n in nimet))


if __name__ == "__main__":
    unittest.main()
