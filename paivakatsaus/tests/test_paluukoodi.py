"""Testit paluukoodi.py:lle ja sen kytkennalle run.py:hin (vain stdlib).

run.py:n riippuvuudet (config, collectors, send, ...) ovat vain tuotantokopiossa, joten run.py ladataan CI:ssa
tyhjilla korvikemoduuleilla (sys.modules palautetaan testin jalkeen) ja llm.py luetaan lahdekoodista (ast).
Moduulit ladataan polusta, eika sys.pathia muuteta, jottei paivakatsaus/-hakemisto peita muiden testien
samannimisia moduuleja CI:ssa.
"""
import ast
import importlib.util
import io
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

PK = Path(__file__).resolve().parent.parent


def _lataa(nimi):
    spec = importlib.util.spec_from_file_location("paivakatsaus_testi_" + nimi, PK / (nimi + ".py"))
    moduuli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(moduuli)
    return moduuli


pk = _lataa("paluukoodi")
paluukoodi = pk.paluukoodi


_RUN_RIIPPUVUUDET = ("collectors", "config", "llm", "posti", "profiili", "proposals", "render", "send")


class _SendLukkoVirhe(Exception):
    pass


class _SendVirhe(Exception):
    pass


class _SendEstetty(_SendVirhe):
    pass


def _lataa_run(paluukoodi_moduuli):
    """Lataa run.py:n korvikeriippuvuuksilla. paluukoodi_moduuli=None simuloi puuttuvaa paluukoodi.py:ta
    (sys.modules[nimi] = None saa importin nostamaan ImportErrorin, kuten puuttuva tiedosto)."""
    korvikkeet = {n: types.ModuleType(n) for n in _RUN_RIIPPUVUUDET}
    korvikkeet["send"].SendLukkoVirhe = _SendLukkoVirhe
    korvikkeet["send"].SendVirhe = _SendVirhe
    korvikkeet["send"].SendEstetty = _SendEstetty
    korvikkeet["send"].VIIVE = 0
    korvikkeet["paluukoodi"] = paluukoodi_moduuli
    with mock.patch.dict(sys.modules, korvikkeet):
        return _lataa("run"), korvikkeet["send"]


def _puu(nimi):
    return ast.parse((PK / (nimi + ".py")).read_text(encoding="utf-8"))


def _funktio(puu, nimi):
    for solmu in ast.walk(puu):
        if isinstance(solmu, ast.FunctionDef) and solmu.name == nimi:
            return solmu
    raise AssertionError("funktio puuttuu: " + nimi)


def _lisaa_koodin(solmut):
    """Onko lausejoukossa kutsu koodit.append(...)."""
    for lause in solmut:
        for s in ast.walk(lause):
            if (isinstance(s, ast.Call) and isinstance(s.func, ast.Attribute) and s.func.attr == "append"
                    and isinstance(s.func.value, ast.Name) and s.func.value.id == "koodit"):
                return True
    return False


class PaluukoodiTesti(unittest.TestCase):
    def test_tyhja_lista_on_0(self):
        self.assertEqual(paluukoodi([], True), 0)
        self.assertEqual(paluukoodi([], False), 0)

    def test_sisaltokoodit_on_0_kun_lahti(self):
        for koodit in (["collector_virhe"], ["profiili_virhe"], ["ehdotukset_virhe"], ["llm_skeema"],
                       ["llm_vastaus_tyhja"], ["llm_vastaus_katkaistu"], ["llm_vastaus_ei_json"],
                       ["llm_skeema", "collector_virhe"]):
            self.assertEqual(paluukoodi(koodit, True), 0, koodit)

    def test_aikakatkaisu_ja_palvelinvirheet_on_1(self):
        """Halytyskaytos ennallaan, kunnes Tony paattaa toisin: LiteLLM-vika nakyy failed-tilana."""
        for koodi in ("llm_aikakatkaisu", "llm_http_408", "llm_http_500", "llm_http_502", "llm_http_503", "llm_http_504"):
            self.assertEqual(paluukoodi([koodi], True), 1, koodi)
            self.assertEqual(paluukoodi([koodi, "collector_virhe"], True), 1, koodi)

    def test_avain_oikeus_ja_rajavirheet_on_1(self):
        for koodi in ("llm_http_400", "llm_http_401", "llm_http_402", "llm_http_403", "llm_http_404",
                      "llm_http_429", "llm_yhteys", "llm_virhe"):
            self.assertEqual(paluukoodi([koodi], True), 1, koodi)

    def test_toimituskoodit_on_1(self):
        for koodi in ("laheta_virhe", "laheta_estetty", "lukko_virhe", "lukko_kirjoitus_epaonnistui",
                      "odottamaton_ValueError", "asetus", "kirjanpito_rikki", "kulukatto"):
            self.assertEqual(paluukoodi([koodi], True), 1, koodi)

    def test_tuntematon_on_1(self):
        for koodi in ("uusi_outo_virhe", "llm_tuntematon_uusi", "llm_avain_puuttuu", "llm_", "LLM_skeema", None):
            self.assertEqual(paluukoodi([koodi], True), 1, koodi)

    def test_sekalista_on_1(self):
        self.assertEqual(paluukoodi(["llm_skeema", "laheta_virhe"], True), 1)

    def test_ei_toimitettu_tai_dry_run_on_1(self):
        self.assertEqual(paluukoodi(["llm_skeema"], False), 1)

    def test_ilman_lukkoa_on_3(self):
        self.assertEqual(paluukoodi([], True, ilman_lukkoa=True), 3)
        self.assertEqual(paluukoodi(["llm_skeema"], True, ilman_lukkoa=True), 3)

    def test_ei_jokerimerkkia(self):
        self.assertNotIn("re", vars(pk), "sisaltokoodit luetellaan, ei saannollista lauseketta")
        self.assertFalse(pk.SISALTOKOODIT & pk.VIRHEKOODIT_TIETOISESTI)


def _virhekoodit(puu):
    """VIRHEKOODIT-arvo muodosta riippumatta: literaali {...}, (...), [...] tai frozenset/set/tuple/list(literaali)."""
    for solmu in ast.walk(puu):
        if isinstance(solmu, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "VIRHEKOODIT" for t in solmu.targets):
            arvo = solmu.value
            if (isinstance(arvo, ast.Call) and isinstance(arvo.func, ast.Name)
                    and arvo.func.id in ("frozenset", "set", "tuple", "list") and len(arvo.args) == 1):
                arvo = arvo.args[0]
            return set(ast.literal_eval(arvo))
    return None


class VirhekooditMuotoTesti(unittest.TestCase):
    def test_muodot(self):
        for lahde in ('VIRHEKOODIT = frozenset({"a", "b"})', 'VIRHEKOODIT = {"a", "b"}', 'VIRHEKOODIT = ("a", "b")',
                      'VIRHEKOODIT = set(["a", "b"])', 'VIRHEKOODIT = tuple(("a", "b"))', 'VIRHEKOODIT = ["a", "b"]'):
            self.assertEqual(_virhekoodit(ast.parse(lahde)), {"a", "b"}, lahde)
        self.assertIsNone(_virhekoodit(ast.parse("MUU = 1")))


class LlmKoodienLuokitusTesti(unittest.TestCase):
    """Jokainen llm.py:n VIRHEKOODIT-koodi on luokiteltu tietoisesti (uusi koodi ilman paatosta kaataa testin)."""

    def test_jokainen_llm_koodi_luokiteltu(self):
        koodit = _virhekoodit(_puu("llm"))
        self.assertTrue(koodit, "llm.VIRHEKOODIT puuttuu")
        luokittelemattomat = koodit - pk.SISALTOKOODIT - pk.VIRHEKOODIT_TIETOISESTI
        self.assertEqual(luokittelemattomat, set())


class RunKytkentaTesti(unittest.TestCase):
    """run.py kayttaa paluukoodi.py:ta oikein (luetaan lahdekoodista, koska run.py:ta ei voi tuoda CI:ssa)."""

    @classmethod
    def setUpClass(cls):
        cls.puu = _puu("run")

    def test_vakiot_samat_kuin_paluukoodissa(self):
        run, _ = _lataa_run(pk)
        self.assertEqual((run.OK, run.VIRHE, run.LAHETETTY_ILMAN_LUKKOA), (pk.OK, pk.VIRHE, pk.LAHETETTY_ILMAN_LUKKOA))
        self.assertEqual((run.KULUKATTO, run.KAYTTOVIRHE), (2, 64))
        self.assertNotIn(run.KULUKATTO, (pk.OK, pk.VIRHE, pk.LAHETETTY_ILMAN_LUKKOA))

    def test_toimita_lisaa_koodin_jokaisessa_epaonnistumisessa(self):
        """_toimita ei nielaise lahetysvirhetta: jokainen except-haara lisaa koodin, eika try-lohko palauta itse."""
        toimita = _funktio(self.puu, "_toimita")
        yritykset = [s for s in ast.walk(toimita) if isinstance(s, ast.Try)]
        self.assertEqual(len(yritykset), 1)
        yritys = yritykset[0]
        self.assertTrue(yritys.handlers)
        for haara in yritys.handlers:
            self.assertTrue(_lisaa_koodin(haara.body), ast.unparse(haara.type))
            self.assertIsNotNone(haara.type, "paljas except nielaisisi kaiken")
        self.assertFalse([s for s in yritys.body if isinstance(s, ast.Return)])

    def test_ajo_valittaa_todellisen_toimituksen(self):
        """Kayttaytyminen: toimitettu on tosi vain, kun lahetettiin eika _toimita lisannyt koodia (lauseke ajetaan)."""
        ajo = _funktio(self.puu, "ajo")
        kutsut = [s for s in ast.walk(ajo) if isinstance(s, ast.Call) and isinstance(s.func, ast.Name)
                  and s.func.id == "_paluukoodi"]
        self.assertEqual(len(kutsut), 1)
        self.assertEqual(ast.unparse(kutsut[0].args[1]), "toimitettu")
        sijoitukset = {t.id: solmu.value for solmu in ast.walk(ajo) if isinstance(solmu, ast.Assign)
                       for t in solmu.targets if isinstance(t, ast.Name)}
        lauseke = compile(ast.Expression(sijoitukset["toimitettu"]), "toimitettu", "eval")
        ennen = compile(ast.Expression(sijoitukset["koodeja_ennen"]), "koodeja_ennen", "eval")
        for laheta, koodit, lisatty, odotus in ((True, [], False, True), (True, ["llm_skeema"], False, True),
                                                (True, [], True, False), (False, [], False, False)):
            nimet = {"laheta": laheta, "koodit": list(koodit), "len": len}
            nimet["koodeja_ennen"] = eval(ennen, {"__builtins__": {}}, nimet)
            if lisatty:
                nimet["koodit"].append("laheta_virhe")
            self.assertIs(bool(eval(lauseke, {"__builtins__": {}}, nimet)), odotus, (laheta, koodit, lisatty))


class RunIlmanPaluukoodiaTesti(unittest.TestCase):
    """Jos paluukoodi.py puuttuu tuotantokopiosta, run.py latautuu ja kayttaa vanhaa saantoa (koodit -> 1)."""

    def test_puuttuva_moduuli_ei_kaada_latausta(self):
        run, _ = _lataa_run(None)
        self.assertIsNone(run._paluukoodi_moduuli)
        err = io.StringIO()
        self.assertEqual(run._paluukoodi([], True, False, err), 0)
        self.assertEqual(run._paluukoodi(["llm_skeema"], True, False, err), 1)
        self.assertEqual(run._paluukoodi(["laheta_virhe"], False, False, err), 1)
        self.assertEqual(run._paluukoodi(["lukko_kirjoitus_epaonnistui"], True, True, err), 3)
        self.assertIn("paluukoodi.py puuttuu", err.getvalue())

    def test_moduulin_kanssa_uusi_saanto(self):
        run, _ = _lataa_run(pk)
        self.assertIs(run._paluukoodi_moduuli, pk)
        self.assertEqual(run._paluukoodi(["llm_skeema"], True, False), 0)
        self.assertEqual(run._paluukoodi(["llm_skeema"], False, False), 1)
        self.assertEqual(run._paluukoodi(["llm_aikakatkaisu"], True, False), 1)

    def test_toimita_ja_paluukoodi_yhdessa(self):
        """_toimita (korvike-send) + _paluukoodi: lahetysvirhe antaa 1 myos sisaltokoodien kanssa."""
        run, send = _lataa_run(pk)

        def kaatuu(*a, **k):
            raise _SendVirhe("x")
        for laheta_funktio, odotus in ((lambda *a, **k: "ok", 0), (kaatuu, 1)):
            send.laheta = laheta_funktio
            koodit = ["collector_virhe"]
            ennen = len(koodit)
            ilman_lukkoa = run._toimita("viesti", True, {}, None, None, None, 0, koodit, io.StringIO(), io.StringIO())
            self.assertEqual(run._paluukoodi(koodit, len(koodit) == ennen, ilman_lukkoa), odotus)


if __name__ == "__main__":
    unittest.main()
