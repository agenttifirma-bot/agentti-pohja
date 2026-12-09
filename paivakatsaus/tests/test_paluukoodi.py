"""Testit paluukoodi.py:lle ja sen kytkennalle run.py:hin (vain stdlib).

run.py:ta ja llm.py:ta ei tuoda, koska niiden riippuvuudet (config, collectors, send, ...) ovat vain tuotantokopiossa.
Siksi kytkenta tarkistetaan lukemalla lahdekoodi (ast). paluukoodi.py ladataan polusta, eika sys.pathia muuteta,
jottei paivakatsaus/-hakemisto peita muiden testien samannimisia moduuleja CI:ssa.
"""
import ast
import importlib.util
import unittest
from pathlib import Path

PK = Path(__file__).resolve().parent.parent


def _lataa(nimi):
    spec = importlib.util.spec_from_file_location("paivakatsaus_testi_" + nimi, PK / (nimi + ".py"))
    moduuli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(moduuli)
    return moduuli


pk = _lataa("paluukoodi")
paluukoodi = pk.paluukoodi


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
                       ["llm_http_500"], ["llm_http_503"], ["llm_aikakatkaisu", "collector_virhe"]):
            self.assertEqual(paluukoodi(koodit, True), 0, koodit)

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


class LlmKoodienLuokitusTesti(unittest.TestCase):
    """Jokainen llm.py:n VIRHEKOODIT-koodi on luokiteltu tietoisesti (uusi koodi ilman paatosta kaataa testin)."""

    def test_jokainen_llm_koodi_luokiteltu(self):
        koodit = None
        for solmu in ast.walk(_puu("llm")):
            if (isinstance(solmu, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "VIRHEKOODIT" for t in solmu.targets)):
                koodit = {e.value for e in solmu.value.args[0].elts}
        self.assertTrue(koodit, "llm.VIRHEKOODIT puuttuu")
        luokittelemattomat = koodit - pk.SISALTOKOODIT - pk.VIRHEKOODIT_TIETOISESTI
        self.assertEqual(luokittelemattomat, set())


class RunKytkentaTesti(unittest.TestCase):
    """run.py kayttaa paluukoodi.py:ta oikein (luetaan lahdekoodista, koska run.py:ta ei voi tuoda CI:ssa)."""

    @classmethod
    def setUpClass(cls):
        cls.puu = _puu("run")

    def test_vakiot_tulevat_paluukoodista(self):
        arvot = {}
        for solmu in self.puu.body:
            if (isinstance(solmu, ast.Assign) and isinstance(solmu.targets[0], ast.Tuple)
                    and isinstance(solmu.value, ast.Tuple)):
                for nimi, arvo in zip(solmu.targets[0].elts, solmu.value.elts):
                    arvot[nimi.id] = arvo
        for nimi in ("OK", "VIRHE", "LAHETETTY_ILMAN_LUKKOA"):
            arvo = arvot[nimi]
            self.assertIsInstance(arvo, ast.Attribute, nimi)
            self.assertEqual((arvo.value.id, arvo.attr), ("paluukoodi", nimi))
        self.assertEqual([arvot[n].value for n in ("KULUKATTO", "KAYTTOVIRHE")], [2, 64])
        self.assertNotIn(2, (pk.OK, pk.VIRHE, pk.LAHETETTY_ILMAN_LUKKOA))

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
        ajo = _funktio(self.puu, "ajo")
        kutsut = [s for s in ast.walk(ajo) if isinstance(s, ast.Call) and isinstance(s.func, ast.Attribute)
                  and s.func.attr == "paluukoodi"]
        self.assertEqual(len(kutsut), 1)
        lahetetty = {k.arg: k.value for k in kutsut[0].keywords}["lahetetty"]
        self.assertEqual(ast.unparse(lahetetty), "toimitettu")
        lahde = ast.unparse(ajo)
        self.assertIn("toimitettu = laheta and len(koodit) == koodeja_ennen", lahde)


if __name__ == "__main__":
    unittest.main()
