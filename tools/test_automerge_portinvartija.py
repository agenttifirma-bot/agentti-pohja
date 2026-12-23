"""Portinvartijan omat tiedostot ovat rajattuja: agentin PR ei muuta tarkastajaa, asennusskriptia tai yksikkopohjia ilman Tonya."""
import unittest

from tools import automerge


class Portinvartija(unittest.TestCase):
    def test_virhe_portinvartijan_tiedostot_ovat_rajattuja(self):
        for polku in ("claudejono/tarkastaja.py", "claudejono/tarkastaja-kehote.md", "isanta/paivita-ajurit.sh",
                      "isanta/paivita-aivo.sh", "isanta/julkaise.sh", "isanta/asenna.sh", "isanta/asenna-julkaise.sh", "claudejono/systemd/claude-jono@.service.mall",
                      "systemd/yojono.timer.mall", "claudejono/systemd/claude-laatu.timer.mall"):
            self.assertIsNotNone(automerge.rajattu("agentti-pohja", polku), polku)

    def test_tunnettu_tavallinen_koodi_ei_ole_rajattu(self):
        for polku in ("claudejono/ajuri.py", "claudejono/silmukka.py", "claudejono/test_tarkastaja.py", "isanta/VARMUUSKOPIO-DRIVE.md",
                      "paivakatsaus/run.py", "docs/muutokset/x.md"):
            self.assertIsNone(automerge.rajattu("agentti-pohja", polku), polku)


if __name__ == "__main__":
    unittest.main()
