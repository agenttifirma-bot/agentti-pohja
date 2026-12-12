import unittest

from agentti import yksikot
from agentti.yksikot import KOHINA, suodata_kohina


class SuodataKohinaTesti(unittest.TestCase):
    def test_kohinalista_sisaltaa_lxc_mountit(self):
        self.assertEqual(set(KOHINA), {"dev-mqueue.mount", "run-lock.mount", "tmp.mount"})
        self.assertIs(yksikot.KOHINA, KOHINA)

    def test_tyhja_teksti_palauttaa_tyhjan(self):
        self.assertEqual(suodata_kohina(""), "")

    def test_pelkka_kohina_poistuu_kokonaan(self):
        teksti = "\n".join("* %s loaded failed failed kuvaus" % k for k in KOHINA)
        self.assertEqual(suodata_kohina(teksti), "")

    def test_oikea_vika_sailyy_ja_kohina_poistuu(self):
        teksti = (
            "* dev-mqueue.mount loaded failed failed POSIX Message Queue File System\n"
            "* oikea.service loaded failed failed Oikea palvelu\n"
            "* tmp.mount loaded failed failed Temporary Directory\n"
        )
        self.assertEqual(suodata_kohina(teksti), "* oikea.service loaded failed failed Oikea palvelu")

    def test_ilman_kohinaa_teksti_ei_muutu_paitsi_reunojen_tyhjat(self):
        teksti = "a.service loaded failed failed A\nb.timer loaded failed failed B"
        self.assertEqual(suodata_kohina(teksti), teksti)
        self.assertEqual(suodata_kohina("\n\n" + teksti + "\n\n"), teksti)

    def test_kuvaussarakkeen_teksti_ei_poista_rivia(self):
        rivi = "x.service loaded failed failed run-lock.mount tmp.mount"
        self.assertEqual(suodata_kohina(rivi + "\ntmp.mount failed"), rivi)

    def test_tarkka_nimi_poistuu_pallomerkin_kanssa_ja_ilman(self):
        self.assertEqual(suodata_kohina("\u25cf tmp.mount loaded failed failed T\nsailyy.service"), "sailyy.service")
        self.assertEqual(suodata_kohina("tmp.mount loaded failed failed T\nsailyy.service"), "sailyy.service")
        self.assertEqual(suodata_kohina("  \u25cf  run-lock.mount failed"), "")

    def test_samankaltainen_mutta_eri_yksikko_sailyy(self):
        for nimi in ("dev-hugepages.mount", "run-lock", "tmp.mnt"):
            self.assertEqual(suodata_kohina("%s failed" % nimi), "%s failed" % nimi)

    def test_paatenimi_ei_osu_var_tmp_mount_sailyy(self):
        self.assertEqual(suodata_kohina("var-tmp.mount failed"), "var-tmp.mount failed")
        self.assertEqual(suodata_kohina("\u25cf srv-tmp.mount failed"), "\u25cf srv-tmp.mount failed")

    def test_valiin_jaavat_tyhjat_rivit_sailyvat(self):
        self.assertEqual(suodata_kohina("a.service\n\nb.service"), "a.service\n\nb.service")

    def test_crlf_rivinvaihdot_normalisoituvat(self):
        self.assertEqual(suodata_kohina("a.service\r\ntmp.mount\r\nb.service\r\n"), "a.service\nb.service")


if __name__ == "__main__":
    unittest.main()
