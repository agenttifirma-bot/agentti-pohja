"""aivo.paivitys_esitarkistus: vaarennetty ajuri (git ja systemctl), ei oikeaa repoa eika systemd:ta.
Asetusten tarkistukset ajavat oikean lapsiprosessin tyokopion aivo/-lahteilla (UUDEN version funktiot)."""
import contextlib
import io
import json
import os
import tempfile
import unittest

from aivo import paivitys_esitarkistus as pe

VANHA = "a" * 40
UUSI = "b" * 40

YKS_OR = """MUISTI_MAX_ALARAJA = 4_000
MUISTI_MAX_YLARAJA = 1_000_000
PAATTELY_MAX_YLARAJA = 6_000
MALLIT_YLARAJA = 10
NIMI = "AIVO_YKSITYINEN_PAATTELY_MAX"
M = "AIVO_YKSITYINEN_MUISTI_MAX"
"""
ZDR = """import re
AVOIMET_MALLIT = ("qwen/qwen3-32b", "meta-llama/llama-4-maverick")
_MALLI_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*$")
KIELLETYT_LIITTEET = (":free", ":nitro")
X = ("AIVO_OPENROUTER_MALLIT", "AIVO_OPENROUTER_MALLI")
"""
LUOV = 'LISAPALAT_ARVOT = ("kysy", "automaattinen")\nX = "AIVO_LISAPALAT"\n'
YHD = 'ROOLIT = {"yksi": (), "tarkastus": ("vastaaja", "tarkastaja")}\nERILLISROOLIT = ("vartija",)\n' \
      'X = "AIVO_YKSITYINEN_ROOLIT"\n'


def perustiedostot():
    return {
        "aivo/__init__.py": "",
        "aivo/chat.py": "from aivo import yksityinen_or, luovutuspaketti, yhdistelma\nimport json\n",
        "aivo/agentti/__init__.py": "",
        "aivo/agentti/malli.py": "from . import polut\n",
        "aivo/agentti/polut.py": "",
        "aivo/agentti_ajuri.py": "from aivo.agentti import malli\nfrom aivo import yksityinen_or\n",
        "aivo/tiivista.py": "import aivo.yksityinen_or\n",
        "aivo/taustaajo.py": "from aivo.chat import x\n",
        "aivo/mallivertailu.py": "",
        "aivo/kysymykset.py": "",
        "aivo/hakumittari.py": "import importlib\n",
        "aivo/yksityinen_or.py": YKS_OR + "from aivo import openrouter_zdr\n",
        "aivo/openrouter_zdr.py": ZDR,
        "aivo/luovutuspaketti.py": LUOV,
        "aivo/yhdistelma.py": YHD,
        "aivo/test_chat.py": "",
        "agentti/tulos.py": "",
    }


JUURI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_OIKEAT = {}


def oikeat_tiedostot():
    """Tyokopion aivo/-paketin lahteet (ei testeja eika testiaineistoa): UUDEN version oikeat tarkistusfunktiot."""
    if not _OIKEAT:
        for juuri, _, nimet in os.walk(os.path.join(JUURI, "aivo")):
            if "testidata" in juuri or "__pycache__" in juuri:
                continue
            for n in nimet:
                if n.endswith(".py") and not n.startswith("test_"):
                    polku = os.path.join(juuri, n)
                    with open(polku, encoding="utf-8") as f:
                        _OIKEAT[os.path.relpath(polku, JUURI).replace(os.sep, "/")] = f.read()
    return dict(_OIKEAT)


class Vaare:
    """Vaarennetty ajuri: git-komennot muistissa olevaa historiaa vasten ja systemctl show sanakirjasta.
    oikeat=True: molemmat versiot ovat tyokopion oikeat aivo/-lahteet."""

    def __init__(self, muuttuneet=(), uusi_puuttuu=False, esivanhempi=True, lisatyt="", vanhat_nimet="",
                 yksikot=None, uudet=None, loki=None, oikeat=False):
        pohja = oikeat_tiedostot if oikeat else perustiedostot
        self.tiedostot = {VANHA: pohja(), UUSI: pohja()}
        self.tiedostot[UUSI].update(uudet or {})
        self.muuttuneet = list(muuttuneet)
        self.uusi_puuttuu = uusi_puuttuu
        self.esivanhempi = esivanhempi
        self.lisatyt = lisatyt
        self.vanhat_nimet = vanhat_nimet
        self.yksikot = yksikot or {}
        self.loki = loki if loki is not None else "1111111 aivo: muutos (#12)\n2222222 aivo: toinen (#13)\n"
        self.komennot = []

    def _rev(self, r):
        r = r.replace("^{commit}", "")
        if r in ("HEAD", "7e815fb", VANHA):
            return VANHA
        if r in ("9b8146c", UUSI) and not self.uusi_puuttuu:
            return UUSI
        return None

    def __call__(self, k):
        self.komennot.append(k)
        if k[0] == "systemctl":
            _, _, _, om, _, yks = k
            return 0, self.yksikot.get(yks, {}).get(om, "not-found" if om == "LoadState" else "")
        g = k[3:]
        if g[0] == "rev-parse":
            r = self._rev(g[-1])
            return (0, r + "\n") if r else (1, "")
        if g[0] == "merge-base":
            return (0 if self.esivanhempi else 1), ""
        if g[0] == "rev-list":
            return 0, "3\n"
        if g[0] == "log":
            return 0, self.loki
        if g[0] == "ls-tree":
            return 0, "\n".join(self.tiedostot[g[-1]]) + "\n"
        if g[0] == "show":
            rev, _, polku = g[1].partition(":")
            sis = self.tiedostot[rev].get(polku)
            return (0, sis) if sis is not None else (128, "")
        if g[0] == "diff" and "--name-only" in g:
            return 0, "\n".join(self.muuttuneet) + "\n"
        if g[0] == "diff":
            return 0, "+++ b/x\n" + "".join("+%s\n" % r for r in self.lisatyt.splitlines())
        if g[0] == "grep":
            return 0, self.vanhat_nimet
        raise AssertionError("odottamaton komento %r" % (k,))


def ladattu(env="", user="aivo", exe="{ argv[]=/usr/bin/python3 -m aivo.chat palvele ; }", tiedostot=""):
    return {"LoadState": "loaded", "Environment": env, "User": user, "ExecStart": exe, "EnvironmentFiles": tiedostot}


def argv(valinnat):
    return "{ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 -m aivo.chat palvele %s ; ignore_errors=no }" % valinnat


def ajo(vaare, *argv, tiedostot=None, lapsi=pe.aja_lapsi):
    rivit = []
    lukija = Tiedostot(tiedostot or {})
    rc = pe.main(list(argv), ajuri=vaare, tulosta=rivit.append, lukija=lukija, lapsi=lapsi)
    return rc, "\n".join(rivit)


class Tiedostot:
    """Vaarennettu EnvironmentFile-lukija: {polku: teksti tai poikkeus}. Kutsuu oikeaa suodatusta kuten lue_aivo_rivit:
    palauttaa vain AIVO_-rivit."""

    def __init__(self, tiedostot):
        self.tiedostot = tiedostot

    def __call__(self, polku):
        arvo = self.tiedostot.get(polku, FileNotFoundError(2, "ei"))
        if isinstance(arvo, Exception):
            raise arvo
        return [r for r in arvo.splitlines(True) if r.lstrip().startswith("AIVO_")]


class Esivanhempi(unittest.TestCase):
    def test_esivanhempi_kylla(self):
        rc, ulos = ajo(Vaare(["aivo/chat.py"]), UUSI, "--ohita-systemd")
        self.assertEqual(rc, 0)
        self.assertIn("OK   esivanhempi", ulos)
        self.assertIn("OK   vanha (asennettu HEAD): aaaaaaaaaaaa", ulos)
        self.assertIn("aivo/:ssa 2 (#12, #13)", ulos)

    def test_esivanhempi_ei(self):
        rc, ulos = ajo(Vaare(["aivo/chat.py"], esivanhempi=False), UUSI, "--ohita-systemd")
        self.assertEqual(rc, 1)
        self.assertIn("VIKA esivanhempi", ulos)
        self.assertIn("ALA AJA", ulos)

    def test_puuttuva_commit_neuvoo_fetchin_eika_jatka(self):
        v = Vaare(uusi_puuttuu=True)
        rc, ulos = ajo(v, "9b8146c", "--ohita-systemd")
        self.assertEqual(rc, 1)
        self.assertIn("fetch origin", ulos)
        self.assertNotIn("Komennot", ulos)
        self.assertFalse(any(c[3] in ("fetch", "pull", "checkout") for c in v.komennot if c[0] == "git"))

    def test_vain_lukukomennot(self):
        v = Vaare(["aivo/chat.py"], yksikot={"aivo-chat.service": ladattu("AIVO_YKSITYINEN_MUISTI_MAX=5000")},
                  oikeat=True)
        ajo(v, UUSI)
        sallitut = {"rev-parse", "merge-base", "rev-list", "log", "ls-tree", "show", "diff", "grep"}
        for c in v.komennot:
            if c[0] == "git":
                self.assertIn(c[3], sallitut)
            else:
                self.assertEqual(c[:2], ["systemctl", "show"])


class Kartoitus(unittest.TestCase):
    def test_chat_ja_agentit_tuontien_mukaan(self):
        rc, ulos = ajo(Vaare(["aivo/yksityinen_or.py"]), UUSI, "--ohita-systemd")
        self.assertIn("HUOM kaynnista uudelleen aivo-chat.service", ulos)
        self.assertIn("HUOM kaynnista uudelleen aivo-agentit.service", ulos)
        self.assertIn("HUOM ajastin aivo-taustaajo.service", ulos)    # taustaajo tuo chatin
        self.assertIn("systemctl restart aivo-chat", ulos)
        self.assertEqual(rc, 0)

    def test_suhteellinen_tuonti_agentti_paketissa(self):
        rc, ulos = ajo(Vaare(["aivo/agentti/polut.py"]), UUSI, "--ohita-systemd")
        self.assertIn("HUOM kaynnista uudelleen aivo-agentit.service", ulos)
        self.assertIn("OK   palvelu aivo-chat.service: ei muuttuneita", ulos)
        self.assertNotIn("restart aivo-chat", ulos)

    def test_uusi_tuonti_vain_uudessa_versiossa(self):
        v = Vaare(["aivo/uusi.py", "aivo/agentti_ajuri.py"],
                  uudet={"aivo/uusi.py": "", "aivo/agentti_ajuri.py": "from aivo import uusi\n"})
        rc, ulos = ajo(v, UUSI, "--ohita-systemd")
        self.assertIn("aivo-agentit.service: 2 muuttunutta", ulos)

    def test_tuntematon_tiedosto_kaikki_uudelleen(self):
        rc, ulos = ajo(Vaare(["aivo/kysymysmallit.json"]), UUSI, "--ohita-systemd")
        self.assertIn("HUOM tuntematon", ulos)
        self.assertIn("systemctl restart aivo-chat", ulos)
        self.assertIn("systemctl restart aivo-agentit", ulos)

    def test_jasentymaton_moduuli_on_tuntematon(self):
        v = Vaare(["aivo/chat.py"], uudet={"aivo/chat.py": "def (:\n"})
        rc, ulos = ajo(v, UUSI, "--ohita-systemd")
        self.assertIn("HUOM tuntematon: aivo/chat.py", ulos)
        self.assertIn("systemctl restart aivo-agentit", ulos)

    def test_kasin_ajettava_ja_testit(self):
        rc, ulos = ajo(Vaare(["aivo/hakumittari.py", "aivo/test_chat.py", "agentti/tulos.py", "docs/x.md"]),
                       UUSI, "--ohita-systemd")
        self.assertIn("HUOM kasin ajettavat: aivo/hakumittari.py", ulos)
        self.assertIn("OK   muut tiedostot: 3", ulos)
        self.assertNotIn("restart", ulos)
        self.assertEqual(rc, 0)

    def test_systemd_muutos_on_vika(self):
        rc, ulos = ajo(Vaare(["systemd/aivo-agentit.service.mall"]), UUSI, "--ohita-systemd")
        self.assertEqual(rc, 1)
        self.assertIn("VIKA systemd: Aivon yksikkotiedostot muuttuivat", ulos)

    def test_muu_systemd_muutos_on_huom(self):
        rc, ulos = ajo(Vaare(["systemd/agentti.timer.mall"]), UUSI, "--ohita-systemd")
        self.assertEqual(rc, 0)
        self.assertIn("HUOM systemd", ulos)


class Nimet(unittest.TestCase):
    def test_uusi_aivo_nimi(self):
        v = Vaare(["aivo/chat.py"], lisatyt='x = os.environ.get("AIVO_UUSI_ASETUS")\ny = "AIVO_LISAPALAT"',
                  vanhat_nimet="AIVO_LISAPALAT\n")
        rc, ulos = ajo(v, UUSI, "--ohita-systemd")
        self.assertIn("HUOM uudet AIVO_*-nimet: AIVO_UUSI_ASETUS", ulos)
        self.assertNotIn("AIVO_LISAPALAT", ulos.split("uudet AIVO_*-nimet:")[1].splitlines()[0])
        self.assertEqual(rc, 0)

    def test_ei_uusia_nimia(self):
        rc, ulos = ajo(Vaare(["aivo/chat.py"]), UUSI, "--ohita-systemd")
        self.assertIn("OK   AIVO_*-nimet: ei uusia nimia", ulos)


from aivo import chat, openrouter_zdr      # noqa: E402  (vain odotettujen arvojen laskemiseen)

M1, M2 = sorted(openrouter_zdr.AVOIMET_MALLIT)[:2]
KANARIA = "KANARIA-EI-SAA-NAKYA"
CHAT_ENV = "/etc/aivo/chat.env (ignore_errors=no)\n/etc/aivo/valinnainen.env (ignore_errors=yes)"


def oikea(env="", exe=None, tiedostot="", muut=None, **kw):
    yksikot = {"aivo-chat.service": ladattu(env, exe=exe or argv(""), tiedostot=tiedostot)}
    yksikot.update(muut or {})
    return Vaare(["aivo/chat.py"], yksikot=yksikot, oikeat=True, **kw)


class Ymparisto(unittest.TestCase):
    def assertEiArvoja(self, ulos, *arvot):
        for a in (KANARIA, M1, M2) + arvot:
            self.assertNotIn(a, ulos)

    def test_kelvolliset_arvot(self):
        env = ('AIVO_YKSITYINEN_PAATTELY_MAX=2000 AIVO_YKSITYINEN_MUISTI_MAX=40000 AIVO_LISAPALAT=kysy '
               '"AIVO_OPENROUTER_MALLIT=%s, %s" AIVO_YKSITYINEN_ROOLIT=vastaaja:%s,tarkastaja:%s '
               'AIVO_YKSITYINEN_DATA=/%s' % (M1, M2, M1, M2, KANARIA))
        v = oikea(env, muut={"aivo-agentit.service": ladattu("PYTHONPATH=/%s" % KANARIA)})
        v.yksikot["aivo-chat.service"]["User"] = "aivo-yksityinen"
        rc, ulos = ajo(v, UUSI)
        self.assertEqual(rc, 0, ulos)
        for nimi in ("AIVO_YKSITYINEN_PAATTELY_MAX", "AIVO_LISAPALAT", "AIVO_OPENROUTER_MALLIT",
                     "AIVO_YKSITYINEN_ROOLIT"):
            self.assertIn("OK   aivo-chat.service %s: kelpaa uudelle versiolle" % nimi, ulos)
        self.assertIn("runuser -u aivo-yksityinen", ulos)
        self.assertIn("OHITETTU yksikko aivo-taustaajo.service: ei asennettu", ulos)
        self.assertEiArvoja(ulos, "40000")

    def test_kelvottomat_arvot(self):
        for env, arvot in (("AIVO_YKSITYINEN_MUISTI_MAX=100", ("100",)), ("AIVO_LISAPALAT=", ()),
                           ("AIVO_LISAPALAT=aina", ("aina",)), ("AIVO_OPENROUTER_MALLIT=openai/gpt-5", ("gpt-5",)),
                           ("AIVO_OPENROUTER_MALLIT=%s:free" % M1, (M1,)),
                           ("AIVO_OPENROUTER_MALLIT=%s,%s" % (M1, M1), (M1,)), ("'AIVO_OPENROUTER_MALLIT= '", ()),
                           ("AIVO_OPENROUTER_MALLIT=%s AIVO_YKSITYINEN_ROOLIT=vastaaja:%s" % (M1, M2), (M1, M2)),
                           ("AIVO_OPENROUTER_MALLIT=%s AIVO_YKSITYINEN_ROOLIT=keksitty:%s" % (M1, M1), ("keksitty",)),
                           ("AIVO_YKSITYINEN_PAATTELY_MAX=-1", ("-1",)),
                           ("AIVO_YKSITYINEN_PAATTELY_MAX=kaksi", ("kaksi",)),
                           ("AIVO_YKSITYINEN_ITSETARKISTUS=ehka", ("ehka",))):
            with self.subTest(env=env):
                rc, ulos = ajo(oikea(env), UUSI)
                self.assertEqual(rc, 1, ulos)
                self.assertIn("uusi versio hylkaa arvon", ulos)
                for arvo in arvot:
                    self.assertNotIn(arvo, ulos)

    def test_openrouter_malli_on_yksi_malli(self):
        rc, ulos = ajo(oikea("AIVO_OPENROUTER_MALLI=%s" % M1), UUSI)
        self.assertEqual(rc, 0, ulos)
        self.assertIn("OK   aivo-chat.service AIVO_OPENROUTER_MALLI: kelpaa", ulos)
        rc, ulos = ajo(oikea("AIVO_OPENROUTER_MALLI=%s,%s" % (M1, M2)), UUSI)
        self.assertEqual(rc, 1, ulos)
        self.assertIn("VIKA aivo-chat.service AIVO_OPENROUTER_MALLI: uusi versio hylkaa arvon (ValueError", ulos)
        self.assertEiArvoja(ulos)

    def test_execstart_openrouter_mallit_tarkistetaan(self):
        rc, ulos = ajo(oikea("AIVO_OPENROUTER_MALLIT=%s" % M1, exe=argv("--openrouter-mallit openai/gpt-5")), UUSI)
        self.assertEqual(rc, 1, ulos)
        self.assertIn("VIKA aivo-chat.service ExecStart --openrouter-mallit: uusi versio hylkaa", ulos)
        self.assertNotIn("openai/gpt-5", ulos)
        # valitsin voittaa ymparistomuuttujan: kelvoton muuttuja ei ole kaytossa
        rc, ulos = ajo(oikea("AIVO_OPENROUTER_MALLIT=openai/gpt-5", exe=argv("--openrouter-mallit=%s" % M1)), UUSI)
        self.assertEqual(rc, 0, ulos)
        self.assertIn("OK   aivo-chat.service ExecStart --openrouter-mallit: kelpaa", ulos)

    def test_execstart_valitsin_tarkistetaan(self):
        rc, ulos = ajo(oikea(exe=argv("--yksityinen-paattely-max 9000")), UUSI)
        self.assertEqual(rc, 1)
        self.assertIn("VIKA aivo-chat.service ExecStart --yksityinen-paattely-max", ulos)
        self.assertNotIn("9000", ulos)

    def test_boolean_valitsin_ei_syo_seuraavaa(self):
        rc, ulos = ajo(oikea(exe=argv("--kalenteri-kaytossa --yksityinen-paattely-max 9000")), UUSI)
        self.assertEqual(rc, 1, ulos)
        self.assertIn("VIKA aivo-chat.service ExecStart --yksityinen-paattely-max", ulos)
        rc, ulos = ajo(oikea(exe=argv("--tiivistelmat-kaytossa --yksityinen-muisti-max 5000")), UUSI)
        self.assertEqual(rc, 0, ulos)
        self.assertIn("OK   aivo-chat.service ExecStart --yksityinen-muisti-max: kelpaa", ulos)

    def test_tuntematon_ja_arvoton_valitsin(self):
        for valinnat, odotus in (("--ei-ole-olemassa x", "tuntematon valitsin --ei-ole-olemassa"),
                                 ("--kalenteri-kaytossa=1", "valitsin --kalenteri-kaytossa ei ota arvoa"),
                                 ("--tulos-repo", "valitsimelta --tulos-repo puuttuu arvo")):
            with self.subTest(valinnat=valinnat):
                rc, ulos = ajo(oikea(exe=argv(valinnat)), UUSI)
                self.assertEqual(rc, 1, ulos)
                self.assertIn("VIKA aivo-chat.service ExecStart: " + odotus, ulos)

    def test_taustapaan_kirjainkoko_kuten_chat(self):
        # chat: argparse choices ja Tila vertaavat tasmalleen, OpenRouter ei kelpaa
        rc, ulos = ajo(oikea(exe=argv("--yksityinen-taustapaa OpenRouter")), UUSI)
        self.assertEqual(rc, 1, ulos)
        self.assertIn("VIKA aivo-chat.service ExecStart --yksityinen-taustapaa: arvo ei ole sallittu", ulos)
        rc, ulos = ajo(oikea("AIVO_YKSITYINEN_TAUSTAPAA=OpenRouter AIVO_YKSITYINEN_DATA=/d "
                             "AIVO_OPENROUTER_MALLIT=%s" % M1), UUSI)
        self.assertEqual(rc, 1, ulos)
        self.assertIn("VIKA aivo-chat.service AIVO_YKSITYINEN_TAUSTAPAA: arvo ei ole sallittu", ulos)
        self.assertIn("HUOM valmius openrouter: puuttuu: AIVO_YKSITYINEN_TAUSTAPAA=openrouter", ulos)

    def test_itsetarkistuksen_kirjainkoko_kuten_chat(self):
        self.assertTrue(chat.tarkista_itsetarkistus(" PAALLA "))
        env = ("AIVO_YKSITYINEN_TAUSTAPAA=openrouter AIVO_YKSITYINEN_DATA=/d AIVO_OPENROUTER_MALLIT=%s "
               "\"AIVO_YKSITYINEN_ITSETARKISTUS= PAALLA \"" % M1)
        rc, ulos = ajo(oikea(env), UUSI, "--toiminto", "itsetarkistus")
        self.assertEqual(rc, 0, ulos)
        self.assertIn("OK   valmius itsetarkistus: valmis", ulos)
        rc, ulos = ajo(oikea(env.replace("PAALLA", "pois")), UUSI, "--toiminto", "itsetarkistus")
        self.assertIn("HUOM valmius itsetarkistus: puuttuu: AIVO_YKSITYINEN_ITSETARKISTUS=paalla", ulos)

    def test_openrouter_ilman_mallia_on_vika(self):
        rc, ulos = ajo(oikea("AIVO_YKSITYINEN_TAUSTAPAA=openrouter AIVO_YKSITYINEN_DATA=/d"), UUSI)
        self.assertEqual(rc, 1, ulos)
        self.assertIn("VIKA aivo-chat.service mallilista (taustapaa ilman mallimuuttujaa)", ulos)

    def test_tyhja_paattely_on_oletus(self):
        v = oikea(muut={"aivo-agentit.service": ladattu("AIVO_YKSITYINEN_PAATTELY_MAX=")})
        rc, ulos = ajo(v, UUSI)
        self.assertEqual(rc, 0, ulos)

    def test_rikki_lainaus_ja_rikki_yksikko(self):
        v = oikea('"AIVO_LISAPALAT=kysy', muut={"aivo-agentit.service": {"LoadState": "masked"}})
        rc, ulos = ajo(v, UUSI)
        self.assertEqual(rc, 1)
        self.assertIn("VIKA ymparisto aivo-chat.service: Environment ei jasenny", ulos)
        self.assertIn("VIKA yksikko aivo-agentit.service: LoadState masked", ulos)

    def test_lukematon_nimi_on_huom(self):
        v = oikea(muut={"aivo-agentit.service": ladattu("AIVO_LISAPALAT=%s" % KANARIA)})
        rc, ulos = ajo(v, UUSI)
        self.assertEqual(rc, 0, ulos)              # agentit ei lue AIVO_LISAPALAT-muuttujaa
        self.assertIn("HUOM ymparisto aivo-agentit.service: uusi versio ei lue nimia: AIVO_LISAPALAT", ulos)
        self.assertEiArvoja(ulos)

    def test_vain_restart_asennetuille(self):
        v = oikea()
        v.muuttuneet = ["aivo/yksityinen_or.py"]
        rc, ulos = ajo(v, UUSI)
        self.assertIn("systemctl restart aivo-chat", ulos)
        self.assertNotIn("restart aivo-agentit", ulos)
        self.assertNotIn("# jos asennettu", ulos)


class Ymparistotiedosto(unittest.TestCase):
    def test_tiedosto_voittaa_environment_rivin_ja_vain_aivo_rivit(self):
        tiedosto = ("OTHER_SECRET=%s\n# AIVO_LISAPALAT=kommentti\nAIVO_YKSITYINEN_PAATTELY_MAX = \"9999\"\n"
                    % KANARIA)
        rc, ulos = ajo(oikea("AIVO_YKSITYINEN_PAATTELY_MAX=100", tiedostot=CHAT_ENV), UUSI,
                       tiedostot={"/etc/aivo/chat.env": tiedosto})
        self.assertEqual(rc, 1, ulos)
        self.assertIn("VIKA aivo-chat.service AIVO_YKSITYINEN_PAATTELY_MAX", ulos)
        self.assertNotIn("9999", ulos)
        self.assertNotIn(KANARIA, ulos)
        self.assertNotIn("OTHER_SECRET", ulos)

    def test_tiedoston_arvo_kelpaa(self):
        rc, ulos = ajo(oikea("AIVO_YKSITYINEN_PAATTELY_MAX=99999", tiedostot=CHAT_ENV), UUSI,
                       tiedostot={"/etc/aivo/chat.env": "AIVO_YKSITYINEN_PAATTELY_MAX='3000'\n"})
        self.assertEqual(rc, 0, ulos)

    def test_lukuoikeus_puuttuu(self):
        rc, ulos = ajo(oikea(tiedostot=CHAT_ENV), UUSI,
                       tiedostot={"/etc/aivo/chat.env": PermissionError(13, KANARIA)})
        self.assertEqual(rc, 1)
        self.assertIn("VIKA ymparisto aivo-chat.service: EnvironmentFilea ei voitu lukea: PermissionError", ulos)
        self.assertIn("VIKA valmius paluupolut: asetuksia ei voitu lukea (aivo-chat.service)", ulos)
        self.assertNotIn(KANARIA, ulos)

    def test_pakollinen_puuttuu_valinnainen_ei(self):
        rc, ulos = ajo(oikea(tiedostot=CHAT_ENV), UUSI, tiedostot={"/etc/aivo/chat.env": ""})
        self.assertEqual(rc, 0, ulos)                 # valinnainen.env puuttuu: ei virhe
        rc, ulos = ajo(oikea(tiedostot=CHAT_ENV), UUSI)
        self.assertEqual(rc, 1)
        self.assertIn("VIKA ymparisto aivo-chat.service: pakollinen EnvironmentFile puuttuu", ulos)

    def test_jatkorivi_on_vika(self):
        rc, ulos = ajo(oikea(tiedostot=CHAT_ENV), UUSI,
                       tiedostot={"/etc/aivo/chat.env": "AIVO_LISAPALAT=ky\\\nsy\n"})
        self.assertEqual(rc, 1)
        self.assertIn("VIKA ymparisto aivo-chat.service: EnvironmentFilen AIVO_-rivi jatkuu seuraavalle riville", ulos)

    def test_oletuslukija_palauttaa_vain_aivo_rivit(self):
        with tempfile.TemporaryDirectory() as d:
            polku = os.path.join(d, "x.env")
            with open(polku, "w", encoding="utf-8") as f:
                f.write("SALAINEN=%s\n  AIVO_A=1\n#AIVO_B=2\nAIVO_C=\"%s\"\n" % (KANARIA, "c"))
            rivit = pe.lue_aivo_rivit(polku)
        self.assertEqual([r.strip() for r in rivit], ["AIVO_A=1", 'AIVO_C="c"'])
        self.assertNotIn(KANARIA, "".join(rivit))
        self.assertEqual(pe.jasenna_aivo_rivit(rivit), {"AIVO_A": "1", "AIVO_C": "c"})


class Valitsimet(unittest.TestCase):
    def setUp(self):
        self.tunnetut = pe.chat_valitsimet(oikeat_tiedostot()["aivo/chat.py"])

    def test_boolean_ja_lyhenne(self):
        a = [["/usr/bin/python3", "-m", "aivo.chat", "--kalenteri-kaytossa", "palvele", "--tulos=/r",
              "--yksityinen-data", "/d"]]
        arvot, virheet = pe.valitsimet(a, self.tunnetut)
        self.assertEqual(virheet, [])
        self.assertEqual(arvot, {"--kalenteri-kaytossa": True, "--tulos-repo": "/r", "--yksityinen-data": "/d"})

    def test_python_valitsimia_ei_tulkita(self):
        arvot, virheet = pe.valitsimet([["/usr/bin/python3", "-I", "-m", "aivo.chat", "palvele"]], self.tunnetut)
        self.assertEqual((arvot, virheet), ({}, []))

    def test_ymparistonimet_uudesta_chatista(self):
        env = {v.ymparisto: s for s, v in self.tunnetut.items() if v.ymparisto}
        for nimi, _ in pe.TARKISTETTAVAT:
            self.assertIn(nimi, env, nimi)
        self.assertEqual(env["AIVO_OPENROUTER_MALLIT"], "--openrouter-mallit")
        self.assertEqual(env["AIVO_OPENROUTER_MALLI"], "--openrouter-malli")
        self.assertFalse(self.tunnetut["--kalenteri-kaytossa"].ottaa_arvon)
        self.assertEqual(self.tunnetut["--yksityinen-taustapaa"].valinnat, ("loopback", "openrouter"))

    def test_kelvoton_maarittely(self):
        for lahde in ("def (:\n", "x = 1\n", "ap.add_argument('--a', choices=hae())\n",
                      "ap.add_argument('--a', choices=5)\n", "ap.add_argument('--a', action=TOIMINTO)\n"):
            with self.subTest(lahde=lahde):
                with self.assertRaises(ValueError):
                    pe.chat_valitsimet(lahde)

    def test_kelvoton_chat_on_vika(self):
        v = oikea()
        v.tiedostot[UUSI]["aivo/chat.py"] = "ap.add_argument('--a', choices=5)\n"
        rc, ulos = ajo(v, UUSI)
        self.assertEqual(rc, 1)
        self.assertIn("VIKA uuden chat.py:n valitsimet: argparse-maarittelya ei voitu lukea", ulos)


class Lapsi(unittest.TestCase):
    def test_lapsi_ei_tulosta_arvoja(self):
        lahteet = {p: s for p, s in oikeat_tiedostot().items()}
        syote = json.dumps({"lahteet": lahteet, "tarkistukset": [
            ["a", "muisti_max", KANARIA, None], ["b", "mallit", KANARIA + "/x", None],
            ["c", "roolit", "vastaaja:" + KANARIA, M1], ["d", "itsetarkistus", KANARIA, None],
            ["e", "lisapalat", KANARIA, None], ["f", "malli", M1, None]]})
        rc, ulos = pe.aja_lapsi(syote)
        self.assertEqual(rc, 0)
        self.assertNotIn(KANARIA, ulos)
        self.assertNotIn(M1, ulos)
        tulos = json.loads(ulos)
        self.assertEqual({k: v[0] for k, v in tulos.items()},
                         {"a": "VIKA", "b": "VIKA", "c": "VIKA", "d": "VIKA", "e": "VIKA", "f": "OK"})

    def test_lataus_ei_kayta_asennettua_pakettia(self):
        syote = json.dumps({"lahteet": {"aivo/__init__.py": ""}, "tarkistukset": [["a", "malli", M1, None]]})
        rc, ulos = pe.aja_lapsi(syote)
        self.assertEqual(json.loads(ulos), {"_lataus": ["VIKA", "ModuleNotFoundError"]})

    def test_lapsen_kaatuminen_on_vika(self):
        for vastaus in ((1, ""), (0, "ei json"), (0, json.dumps({"_lataus": ["VIKA", "SyntaxError"]}))):
            with self.subTest(vastaus=vastaus):
                rc, ulos = ajo(oikea("AIVO_YKSITYINEN_MUISTI_MAX=5000"), UUSI, lapsi=lambda s, v=vastaus: v)
                self.assertEqual(rc, 1, ulos)
                self.assertIn("VIKA aivo-chat.service AIVO_YKSITYINEN_MUISTI_MAX: uusi versio hylkaa", ulos)

    def test_arvot_vain_stdinissa(self):
        kutsut = []

        def lapsi(syote):
            kutsut.append(syote)
            return pe.aja_lapsi(syote)
        rc, ulos = ajo(oikea("AIVO_YKSITYINEN_MUISTI_MAX=4321"), UUSI, lapsi=lapsi)
        self.assertEqual(len(kutsut), 1)
        self.assertIn("4321", kutsut[0])
        self.assertNotIn("4321", ulos)
        self.assertNotIn("4321", pe.LAPSI)


class Valmius(unittest.TestCase):
    TAUSTA = ladattu('AIVO_OPENROUTER_MALLIT=%s "AIVO_HAKU_OSOITE=http://%s"' % (M1, KANARIA))

    def kaikki(self):
        env = ("AIVO_YKSITYINEN_DATA=/%s AIVO_YKSITYINEN_TAUSTAPAA=openrouter AIVO_OPENROUTER_MALLIT=%s "
               "AIVO_YKSITYINEN_ITSETARKISTUS=paalla AIVO_TULOS_REPO=/r AIVO_TAUSTA_JONO=/j AIVO_AGENTIT=/a "
               "AIVO_HAKU_JONO=/h" % (KANARIA, M1))
        return oikea(env, muut={"aivo-taustaajo.service": dict(self.TAUSTA), "aivo-agentit.service": ladattu()})

    def test_kaikki_valmiina(self):
        rc, ulos = ajo(self.kaikki(), UUSI)
        self.assertEqual(rc, 0, ulos)
        for nimi, _, _ in pe.TOIMINNOT:
            self.assertIn("OK   valmius %s: valmis" % nimi, ulos)
        self.assertNotIn(KANARIA, ulos)
        self.assertNotIn(M1, ulos)

    def test_puuttuva_rivi_on_huom(self):
        v = self.kaikki()
        e = v.yksikot["aivo-chat.service"]["Environment"]
        v.yksikot["aivo-chat.service"]["Environment"] = e.replace("AIVO_TULOS_REPO=/r", "AIVO_TULOS_REPO=")
        rc, ulos = ajo(v, UUSI)
        self.assertIn("HUOM valmius paluupolut: puuttuu: AIVO_TULOS_REPO (aivo-chat.service) (rivi on, arvo tyhja",
                      ulos)
        self.assertIn("OK   valmius syvenna: valmis", ulos)

    def test_valitsin_riittaa_ilman_rivia(self):
        v = self.kaikki()
        e = v.yksikot["aivo-chat.service"]["Environment"]
        v.yksikot["aivo-chat.service"]["Environment"] = e.replace("AIVO_TULOS_REPO=/r", "")
        v.yksikot["aivo-chat.service"]["ExecStart"] = argv("--tulos-repo /%s" % KANARIA)
        rc, ulos = ajo(v, UUSI, "--toiminto", "paluupolut")
        self.assertIn("OK   valmius paluupolut: valmis", ulos)
        self.assertNotIn("valmius syvenna", ulos)
        self.assertNotIn(KANARIA, ulos)

    def test_yksikko_puuttuu(self):
        v = self.kaikki()
        del v.yksikot["aivo-taustaajo.service"]
        rc, ulos = ajo(v, UUSI)
        self.assertIn("HUOM valmius syvenna: puuttuu: yksikko aivo-taustaajo.service ei ole asennettu", ulos)

    def test_nimi_puuttuu_uudesta_versiosta(self):
        v = self.kaikki()
        v.tiedostot[UUSI]["aivo/taustaajo.py"] = v.tiedostot[UUSI]["aivo/taustaajo.py"].replace(
            "AIVO_HAKU_OSOITE", "AIVO_HAKU_OSOITE2")
        rc, ulos = ajo(v, UUSI, "--toiminto", "verkkohaku")
        self.assertEqual(rc, 1)
        self.assertIn("VIKA valmius verkkohaku: uusi versio ei lue nimia AIVO_HAKU_OSOITE", ulos)

    def test_taulukon_valitsimet_vastaavat_chatia(self):
        tunnetut = pe.chat_valitsimet(oikeat_tiedostot()["aivo/chat.py"])
        for nimi, _, vaatimukset in pe.TOIMINNOT:
            for v in vaatimukset:
                for env, valitsin in v.nimet:
                    if valitsin:
                        self.assertEqual(tunnetut[valitsin].ymparisto, env, (nimi, valitsin))
                    self.assertIn(env, oikeat_tiedostot()[v.lahde], (nimi, env))

    def test_toimintonimet_ascii_ja_yksilolliset(self):
        nimet = [t[0] for t in pe.TOIMINNOT]
        self.assertEqual(len(nimet), len(set(nimet)))
        self.assertTrue(all(n.replace("-", "").isalpha() and n.isascii() and n.islower() for n in nimet))


class Muut(unittest.TestCase):
    def test_kontti_valitsimella(self):
        rc, ulos = ajo(Vaare(["docs/x.md"]), UUSI, "--ohita-systemd", "--kontti", "115")
        self.assertIn("pct snapshot 115 ennen-bbbbbbb && pct listsnapshot 115", ulos)
        rc, ulos = ajo(Vaare(["docs/x.md"]), UUSI, "--ohita-systemd")
        self.assertIn("pct snapshot 122 ", ulos)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            ajo(Vaare(), UUSI, "--kontti", "122; rm")

    def test_docstring_vastaa_koodia(self):
        self.assertNotIn("cat-file", pe.__doc__)
        for komento in ("rev-parse", "merge-base", "rev-list", "log", "diff", "ls-tree", "show", "grep"):
            self.assertIn(komento, pe.__doc__.split("Mita tarkistetaan")[0])

    def test_lisapalojen_ehto_sama_kuin_chatissa(self):
        self.assertIn("if lisapalat not in luovutuspaketti.LISAPALAT_ARVOT:", oikeat_tiedostot()["aivo/chat.py"])
        self.assertIn("arvo not in luovutuspaketti.LISAPALAT_ARVOT", pe.LAPSI)

    def test_saantoja_ei_kopioida(self):
        with open(pe.__file__, encoding="utf-8") as f:
            lahde = f.read()
        for kopio in ("AVOIMET_MALLIT", "MUISTI_MAX_ALARAJA", "PAATTELY_MAX_YLARAJA", "KIELLETYT_LIITTEET",
                      "VAKIOLAHTEET", "def arvo_kelpaa"):
            self.assertNotIn(kopio, lahde)


if __name__ == "__main__":
    unittest.main()
