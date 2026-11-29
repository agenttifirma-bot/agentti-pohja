"""aivo.paivitys_esitarkistus: vaarennetty ajuri (git ja systemctl), ei oikeaa repoa eika systemd:ta."""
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


class Vaare:
    """Vaarennetty ajuri: git-komennot muistissa olevaa historiaa vasten ja systemctl show sanakirjasta."""

    def __init__(self, muuttuneet=(), uusi_puuttuu=False, esivanhempi=True, lisatyt="", vanhat_nimet="",
                 yksikot=None, uudet=None, loki=None):
        self.tiedostot = {VANHA: perustiedostot(), UUSI: perustiedostot()}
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


def ladattu(env="", user="aivo", exe="{ argv[]=/usr/bin/python3 -m aivo.chat palvele ; }"):
    return {"LoadState": "loaded", "Environment": env, "User": user, "ExecStart": exe}


def ajo(vaare, *argv):
    rivit = []
    rc = pe.main(list(argv), ajuri=vaare, tulosta=rivit.append)
    return rc, "\n".join(rivit)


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
        v = Vaare(["aivo/chat.py"], yksikot={"aivo-chat.service": ladattu()})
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


class Ymparisto(unittest.TestCase):
    def test_kelvoton_paattely_max_on_vika_eika_arvoa_nay(self):
        v = Vaare(["aivo/chat.py"], yksikot={
            "aivo-agentit.service": ladattu("PYTHONPATH=/salainen/polku AIVO_YKSITYINEN_PAATTELY_MAX=987654")})
        rc, ulos = ajo(v, UUSI)
        self.assertEqual(rc, 1)
        self.assertIn("VIKA aivo-agentit.service AIVO_YKSITYINEN_PAATTELY_MAX", ulos)
        self.assertNotIn("987654", ulos)
        self.assertNotIn("/salainen/polku", ulos)

    def test_kelvolliset_arvot(self):
        env = ('AIVO_YKSITYINEN_PAATTELY_MAX=2000 AIVO_YKSITYINEN_MUISTI_MAX=40000 AIVO_LISAPALAT=kysy '
               '"AIVO_OPENROUTER_MALLIT=qwen/qwen3-32b, meta-llama/llama-4-maverick" '
               'AIVO_YKSITYINEN_ROOLIT=vastaaja:qwen/qwen3-32b,tarkastaja:meta-llama/llama-4-maverick')
        v = Vaare(["aivo/chat.py"], yksikot={"aivo-chat.service": ladattu(env, user="aivo-yksityinen")})
        rc, ulos = ajo(v, UUSI)
        self.assertEqual(rc, 0, ulos)
        self.assertIn("OK   ymparisto aivo-chat.service: 5 tunnettua arvoa", ulos)
        self.assertIn("runuser -u aivo-yksityinen", ulos)
        self.assertIn("OHITETTU yksikko aivo-taustaajo.service: ei asennettu", ulos)
        self.assertNotIn("qwen/qwen3-32b", ulos)

    def test_kelvottomat_arvot(self):
        for env in ("AIVO_YKSITYINEN_MUISTI_MAX=100", "AIVO_LISAPALAT=", "AIVO_LISAPALAT=aina",
                    "AIVO_OPENROUTER_MALLIT=openai/gpt-5", "AIVO_OPENROUTER_MALLIT=qwen/qwen3-32b:free",
                    "AIVO_OPENROUTER_MALLIT=qwen/qwen3-32b,qwen/qwen3-32b",
                    "AIVO_OPENROUTER_MALLIT=qwen/qwen3-32b AIVO_YKSITYINEN_ROOLIT=vastaaja:meta-llama/llama-4-maverick",
                    "AIVO_YKSITYINEN_ROOLIT=keksitty:qwen/qwen3-32b", "AIVO_YKSITYINEN_PAATTELY_MAX=-1",
                    "AIVO_YKSITYINEN_PAATTELY_MAX=kaksi"):
            with self.subTest(env=env):
                v = Vaare(["aivo/chat.py"], yksikot={"aivo-chat.service": ladattu(env)})
                rc, ulos = ajo(v, UUSI)
                self.assertEqual(rc, 1, ulos)
                arvo = env.split("=", 1)[1].split(" ")[0]
                if arvo:
                    self.assertNotIn(arvo, ulos)

    def test_execstart_valitsin_tarkistetaan(self):
        exe = "{ argv[]=/usr/bin/python3 -m aivo.chat palvele --yksityinen-paattely-max 9000 ; }"
        v = Vaare(["aivo/chat.py"], yksikot={"aivo-chat.service": ladattu("", exe=exe)})
        rc, ulos = ajo(v, UUSI)
        self.assertEqual(rc, 1)
        self.assertIn("VIKA aivo-chat.service ExecStart --yksityinen-paattely-max", ulos)
        self.assertNotIn("9000", ulos)

    def test_tyhja_paattely_on_oletus(self):
        v = Vaare(["aivo/chat.py"], yksikot={"aivo-agentit.service": ladattu("AIVO_YKSITYINEN_PAATTELY_MAX=")})
        rc, ulos = ajo(v, UUSI)
        self.assertEqual(rc, 0, ulos)

    def test_rikki_lainaus_ja_rikki_yksikko(self):
        v = Vaare(["aivo/chat.py"], yksikot={"aivo-chat.service": ladattu('"AIVO_LISAPALAT=kysy'),
                                             "aivo-agentit.service": {"LoadState": "masked"}})
        rc, ulos = ajo(v, UUSI)
        self.assertEqual(rc, 1)
        self.assertIn("VIKA ymparisto aivo-chat.service: Environment ei jasenny", ulos)
        self.assertIn("VIKA yksikko aivo-agentit.service: LoadState masked", ulos)

    def test_lukematon_nimi_on_huom(self):
        v = Vaare(["aivo/chat.py"], yksikot={"aivo-agentit.service": ladattu("AIVO_LISAPALAT=jotain")})
        rc, ulos = ajo(v, UUSI)
        self.assertEqual(rc, 0, ulos)              # agentit ei lue AIVO_LISAPALAT-muuttujaa
        self.assertIn("HUOM ymparisto aivo-agentit.service: uusi versio ei lue nimia: AIVO_LISAPALAT", ulos)
        self.assertNotIn("jotain", ulos)

    def test_vakio_puuttuu_uudesta_versiosta(self):
        v = Vaare(["aivo/chat.py"], uudet={"aivo/luovutuspaketti.py": "X = 1\n"},
                  yksikot={"aivo-chat.service": ladattu()})
        rc, ulos = ajo(v, UUSI)
        self.assertEqual(rc, 1)
        self.assertIn("LISAPALAT_ARVOT", ulos)

    def test_vain_restart_asennetuille(self):
        v = Vaare(["aivo/yksityinen_or.py"], yksikot={"aivo-chat.service": ladattu()})
        rc, ulos = ajo(v, UUSI)
        self.assertIn("systemctl restart aivo-chat", ulos)
        self.assertNotIn("restart aivo-agentit", ulos)
        self.assertNotIn("# jos asennettu", ulos)


class Vakiot(unittest.TestCase):
    def test_lue_vakiot(self):
        v = pe.lue_vakiot(ZDR + YKS_OR + "S = frozenset({'a'})\n",
                          ("AVOIMET_MALLIT", "_MALLI_RE", "MUISTI_MAX_YLARAJA", "S", "EI_OLE"))
        self.assertEqual(v["MUISTI_MAX_YLARAJA"], 1_000_000)
        self.assertTrue(v["_MALLI_RE"].startswith("^"))
        self.assertEqual(v["S"], {"a"})
        self.assertNotIn("EI_OLE", v)

    def test_oikean_repon_vakiot_loytyvat(self):
        """Tyoskentelykopion omat lahteet: VAKIOLAHTEET-taulukko vastaa nykyista koodia."""
        import os
        juuri = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for polku, nimet in pe.VAKIOLAHTEET.items():
            with open(os.path.join(juuri, polku), encoding="utf-8") as f:
                saadut = pe.lue_vakiot(f.read(), nimet)
            self.assertEqual(sorted(saadut), sorted(nimet), polku)


if __name__ == "__main__":
    unittest.main()
