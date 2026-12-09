"""CI:n keruu paivakatsaus/tests/-testeille (unittestin load_tests-protokolla).

Repossa on vain osa paivakatsauksen moduuleista (llm.py, run.py, paluukoodi.py); loput (config, collectors, send, ...)
ovat vain tuotantokopiossa. Siksi testit, jotka tuovat niita, eivat lataudu CI:ssa. Ne naytetaan ohitettuina (skip)
syyn kanssa eika niita piiloteta. CI_PAKOLLISET-testien on aina latauduttava: niiden latausvirhe kaataa ajon.

Tuotannossa (cd paivakatsaus && python3 -B -m unittest discover -s tests) tata tiedostoa ei kayteta, koska
aloitushakemisto on silloin myos ylin hakemisto.
"""
import sys
import unittest

CI_PAKOLLISET = frozenset({"test_paluukoodi"})


def _ohitettu(nimi, puuttuva):
    """Yksi ohitettu testi, jonka nimesta ja syysta nakee, mika moduuli jai ajamatta."""
    @unittest.skip(f"tuotantomoduuli {puuttuva} puuttuu repossa")
    class Ohitettu(unittest.TestCase):
        def test_moduuli(self):
            pass
    Ohitettu.__module__ = f"{__name__}.{nimi}"
    return unittest.defaultTestLoader.loadTestsFromTestCase(Ohitettu)


def load_tests(loader, tests, pattern):
    import fnmatch
    import importlib
    from pathlib import Path

    kooste = unittest.TestSuite()
    for polku in sorted(Path(__file__).resolve().parent.glob("*.py")):
        nimi = polku.stem
        if not fnmatch.fnmatch(polku.name, pattern or "test*.py"):
            continue
        polku_ennen, moduulit_ennen = list(sys.path), set(sys.modules)
        try:
            moduuli = importlib.import_module(f"{__name__}.{nimi}")
        except ModuleNotFoundError as e:
            if nimi in CI_PAKOLLISET:
                raise
            # testi lisasi paivakatsaus/:n sys.pathin alkuun ennen kaatumista: palautetaan, jottei se peita muita
            sys.path[:] = polku_ennen
            for m in set(sys.modules) - moduulit_ennen:
                sys.modules.pop(m, None)
            kooste.addTest(_ohitettu(nimi, e.name))
            continue
        kooste.addTests(loader.loadTestsFromModule(moduuli))
    return kooste
