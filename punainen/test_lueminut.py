"""LUEMINUT.md pysyy koodin tasalla: moduulitaulukko ja komennot viittaavat oikeisiin moduuleihin."""
import importlib
import os
import re
import unittest

KANSIO = os.path.dirname(os.path.abspath(__file__))


def _lueminut():
    with open(os.path.join(KANSIO, "LUEMINUT.md"), encoding="utf-8") as f:
        return f.read()


def _moduulit():
    return sorted(n for n in os.listdir(KANSIO)
                  if n.endswith(".py") and not n.startswith("test_") and n != "__init__.py")


class TestLueminut(unittest.TestCase):
    def test_jokainen_moduuli_taulukossa(self):
        teksti = _lueminut()
        puuttuvat = [m for m in _moduulit() if "| `%s` |" % m not in teksti]
        self.assertEqual(puuttuvat, [], "moduuli puuttuu LUEMINUT.md:n taulukosta")

    def test_taulukossa_ei_olematonta_moduulia(self):
        taulukossa = set(re.findall(r"^\| `([a-z_]+\.py)` \|", _lueminut(), re.M))
        self.assertTrue(taulukossa)
        self.assertEqual(sorted(taulukossa - set(_moduulit())), [])

    def test_komennot_viittaavat_ajettaviin_moduuleihin(self):
        komennot = set(re.findall(r"python3 -m (punainen\.[a-z_]+)", _lueminut()))
        self.assertIn("punainen.juice_tila", komennot)
        for nimi in sorted(komennot):
            with self.subTest(moduuli=nimi):
                moduuli = importlib.import_module(nimi)
                self.assertTrue(callable(getattr(moduuli, "main", None)), "%s: main() puuttuu" % nimi)

    def test_harjoitus_sitoo_vain_paikalliseen_osoitteeseen(self):
        teksti = _lueminut()
        osio = teksti.split("## Ensimm\u00e4inen harjoitus", 1)[1].split("\n## ", 1)[0]
        self.assertIn("-p 127.0.0.1:3000:3000", osio)
        self.assertNotRegex(osio, r"-p 3000:3000")
        for osoite in re.findall(r"https?://([0-9.]+):", osio):
            self.assertEqual(osoite, "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
