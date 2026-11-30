"""Testit: yksityisen tiivistyksen epaonnistumisen syy lokiin ja yrityskertojen nollaus (--nollaa-yritykset).

Vain keksittya dataa. Kanaria on keksitty merkkijono, jonka ei kuulu paatya lokiin eika ruudulle."""
import fcntl
import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from pathlib import Path

from aivo import tiivista, tiivista_yksityinen as ty, yksityinen_or as yo
from aivo.test_tiivista_yksityinen import KID, NYT, Pohja, Vaarennos, kirjoita_keskustelu
from aivo.test_yksityinen_tiivistys_or import FeikkiVastaus, Pohja as OrPohja

KANARIA = "KANARIA-91be keksitty sisalto"
KANARIA_AAKKOS = "KANARIA-\u00e4\u00e4kk\u00f6set keksitty"


class Apu:
    def loki(self):
        p = self.a.polku("indeksi") / ty.LOKI_TIEDOSTO
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def aja_ulos(self, kysy, nyt=NYT, **kw):
        ulos = io.StringIO()
        with redirect_stdout(ulos):
            tulos = ty.aja(self.juuri, kysy, nyt=nyt, **kw)
        return tulos, ulos.getvalue()

    def tila(self):
        return json.loads((self.a.polku("indeksi") / ty.TILA_TIEDOSTO).read_text(encoding="utf-8"))

    def kanaria_keskustelu(self):
        kirjoita_keskustelu(self.chat, KID, [("tony", "Muista " + KANARIA + " ja " + KANARIA_AAKKOS),
                                             ("aivo", "Selva " + KANARIA), ("tony", "Kiitos.")],
                            NYT - timedelta(hours=1))


class VirheriviTesti(Apu, Pohja):
    def epaonnistumisrivi(self, mallin_vastaus):
        self.kanaria_keskustelu()
        tulos, ulos = self.aja_ulos(Vaarennos(mallin_vastaus))
        self.assertEqual(tulos["epaonnistui"], 1)
        [rivi] = [r for r in ulos.splitlines() if "epaonnistui:" in r]
        return rivi, ulos

    def test_ei_json_objektia(self):
        rivi, _ = self.epaonnistumisrivi("ei ole json")
        self.assertTrue(rivi.endswith("epaonnistui: %s viestit 0-2 (TiivistaVirhe: mallin vastaus ei ole "
                                      "JSON-objekti; vastaus 11 merkkia)" % KID), rivi)

    def test_rikkinainen_json(self):
        rivi, _ = self.epaonnistumisrivi('{"kohdat": [')
        self.assertIn("(TiivistaVirhe: mallin vastaus ei ole JSON-objekti; vastaus 12 merkkia)", rivi)
        rivi2, _ = self.epaonnistumisrivi('{"kohdat": [}')
        self.assertIn("(TiivistaVirhe: mallin vastaus ei ole JSON:ia; vastaus 13 merkkia)", rivi2)

    def test_vaara_muoto(self):
        rivi, _ = self.epaonnistumisrivi('{"muuta": 1}')
        self.assertIn("(TiivistaVirhe: mallin vastauksen muoto on virheellinen; vastaus 12 merkkia)", rivi)

    def test_kysyjan_virhe_ilman_vastausta(self):
        def kysy(ohje, data):
            raise ty.TiivistaVirhe("paikallinen malli ei vastannut (TimeoutError)")
        self.kanaria_keskustelu()
        _, ulos = self.aja_ulos(kysy)
        self.assertIn("viestit 0-2 (TiivistaVirhe: paikallinen malli ei vastannut (TimeoutError))", ulos)
        self.assertNotIn("merkkia", ulos)

    def test_viesti_joka_ei_ole_kiintea_muoto_kirjataan_vain_tyyppina(self):
        for viesti in (KANARIA_AAKKOS, "rivi\nvaihto", "x" * 161, ""):
            with self.subTest(viesti=viesti[:20]):
                self.assertEqual(ty.virheen_syy("TiivistaVirhe", viesti), "TiivistaVirhe")
        self.assertEqual(ty.virheen_syy("TiivistelmaVirhe", "kohta 1: tuntematon tyyppi"),
                         "TiivistelmaVirhe: kohta 1: tuntematon tyyppi")

    def test_kysyjan_vieras_viesti_ei_paady_lokiin(self):
        def kysy(ohje, data):
            raise ty.TiivistaVirhe(KANARIA_AAKKOS)
        self.kanaria_keskustelu()
        _, ulos = self.aja_ulos(kysy)
        self.assertIn("viestit 0-2 (TiivistaVirhe)", ulos)
        self.assertNotIn("KANARIA", ulos + self.loki())


class SisaltoEiLokiinTesti(Apu, Pohja):
    def test_mallin_kaiuttama_sisalto_ei_paady_lokiin(self):
        vastaukset = [KANARIA + " " + KANARIA_AAKKOS, "{" + KANARIA + "}", json.dumps({KANARIA: [KANARIA_AAKKOS]}),
                      json.dumps({"kohdat": KANARIA})]
        for v in vastaukset:
            with self.subTest(v=v[:30]):
                for p in self.a.polku("indeksi").iterdir():
                    p.unlink()
                self.kanaria_keskustelu()
                tulos, ulos = self.aja_ulos(Vaarennos(v))
                self.assertEqual(tulos["epaonnistui"], 1)
                loki = self.loki()
                self.assertIn("epaonnistui:", loki)
                for teksti in (ulos, loki):
                    self.assertNotIn("KANARIA", teksti)
                    self.assertNotIn("Muista", teksti)


class FinishReasonTesti(OrPohja):
    def avaa_raaka(self, data):
        def avaa(pyynto, timeout=None):
            return FeikkiVastaus(data)
        return avaa

    def test_katkennut_vastaus_kirjaa_pituuden_ja_finish_reasonin(self):
        self.keskustelu(teksti="Muista " + KANARIA)
        sisalto = '{"kohdat": [{"tulkinta": "' + KANARIA
        kysy, malli = self.or_kysy(avaa=self.avaa_raaka({
            "choices": [{"message": {"content": sisalto}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 500, "completion_tokens": 1500, "cost": 0.0004}}))
        with redirect_stderr(io.StringIO()):
            tulos, ulos = self.aja(kysy, malli)
        self.assertEqual(tulos["epaonnistui"], 1)
        self.assertIn("(TiivistaVirhe: mallin vastaus ei ole JSON-objekti; vastaus %d merkkia, finish_reason length)"
                      % len(sisalto), ulos)
        self.assertNotIn("KANARIA", ulos)

    def test_outo_finish_reason_ei_paady_lokiin(self):
        self.keskustelu()
        kysy, malli = self.or_kysy(avaa=self.avaa_raaka({
            "choices": [{"message": {"content": "ei json"}, "finish_reason": "Stop " + KANARIA}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 5, "cost": 0.0001}}))
        with redirect_stderr(io.StringIO()):
            _, ulos = self.aja(kysy, malli)
        self.assertIn("(TiivistaVirhe: mallin vastaus ei ole JSON-objekti; vastaus 7 merkkia)", ulos)
        self.assertNotIn("KANARIA", ulos)
        self.assertNotIn("finish_reason", ulos)

    def test_finish_reason_apufunktio(self):
        self.assertEqual(yo.finish_reason({"choices": [{"finish_reason": "stop"}]}), "stop")
        for data in ({}, {"choices": []}, {"choices": [{"finish_reason": None}]}, {"choices": [{"finish_reason": 3}]},
                     {"choices": [{"finish_reason": "x" * 33}]}, {"choices": [{"finish_reason": "a b"}]}, None):
            self.assertIsNone(yo.finish_reason(data))


class NollausTesti(Apu, Pohja):
    def tayta_yritykset(self):
        """Kaksi epaonnistunutta ajoa => yrityskerrat taynna, kolmas ajo ohittaa."""
        self.kanaria_keskustelu()
        self.aja_ulos(Vaarennos("ei json"))
        self.aja_ulos(Vaarennos("ei json"))
        k = Vaarennos()
        _, ulos = self.aja_ulos(k)
        self.assertEqual(k.syotteet, [])
        self.assertIn("ohitettu: %s viestit 0-2, yrityskerrat taynna" % KID, ulos)
        t = ty.lue_tila(self.a.polku("indeksi"), NYT)
        t["kutsuja"], t["katto_kirjattu"] = 7, t["paiva"]
        ty.kirjoita_tila(self.a.polku("indeksi"), t)

    def nollaa(self, *argv, paa=None):
        ulos, virhe = io.StringIO(), io.StringIO()
        with redirect_stdout(ulos), redirect_stderr(virhe):
            koodi = (paa or (lambda a: ty.main(a, nyt=NYT)))(["--juuri", str(self.juuri), "--nollaa-yritykset", *argv])
        return koodi, ulos.getvalue(), virhe.getvalue()

    def test_nollaus_tyhjentaa_yrityskerrat_mutta_ei_paivalaskuria(self):
        self.tayta_yritykset()
        ennen = self.tila()
        koodi, ulos, virhe = self.nollaa()
        self.assertEqual((koodi, virhe), (0, ""))
        self.assertEqual(ulos.strip().split(" ", 1)[1], "nollaus: yrityskerrat nollattu, alueita 1")
        jalkeen = self.tila()
        self.assertEqual(jalkeen["yritykset"], {})
        for k in ("paiva", "kutsuja", "katto_kirjattu"):
            self.assertEqual(jalkeen[k], ennen[k], k)
        self.assertEqual(jalkeen["kutsuja"], 7)
        self.assertIn("nollaus: yrityskerrat nollattu, alueita 1", self.loki())
        self.assertNotIn("KANARIA", ulos + self.loki())
        k = Vaarennos()                                   # nollauksen jalkeen alue yritetaan uudelleen
        tulos, _ = self.aja_ulos(k)
        self.assertEqual((len(k.syotteet), tulos["tiivistetty"]), (1, 1))

    def test_kaksoisnollaus(self):
        self.tayta_yritykset()
        self.assertEqual(self.nollaa()[0], 0)
        tila1 = self.tila()
        koodi, ulos, _ = self.nollaa()
        self.assertEqual(koodi, 0)
        self.assertIn("alueita 0", ulos)
        self.assertEqual(self.tila(), tila1)
        self.assertEqual(self.loki().count("nollaus: yrityskerrat nollattu"), 2)

    def test_nollaus_ilman_tilatiedostoa(self):
        koodi, ulos, _ = self.nollaa()
        self.assertEqual(koodi, 0)
        self.assertIn("alueita 0", ulos)
        self.assertFalse((self.a.polku("indeksi") / ty.TILA_TIEDOSTO).exists())

    def test_nollaus_ei_kutsu_mallia_eika_lue_avainta(self):
        self.tayta_yritykset()
        ulos, virhe = io.StringIO(), io.StringIO()
        with redirect_stdout(ulos), redirect_stderr(virhe):
            koodi = ty.main(["--juuri", str(self.juuri), "--nollaa-yritykset", "--taustapaa", "openrouter",
                             "--openrouter-avain-tiedosto", "/ei/ole/olemassa"],
                            kysy=lambda o, d: self.fail("mallia ei saa kutsua"), nyt=NYT)
        self.assertEqual(koodi, 0)
        self.assertEqual(self.tila()["kutsuja"], 7)

    def test_nollaus_kulkee_aivo_tiivista_ohjauksen_kautta(self):
        self.tayta_yritykset()
        t = self.tila()
        t["paiva"] = ty._paiva(ty._nyt())                  # tiivista.main kayttaa oikeaa kelloa
        ty.kirjoita_tila(self.a.polku("indeksi"), t)
        koodi, ulos, _ = self.nollaa(paa=lambda a: tiivista.main(["--alue", "yksityinen", *a]))
        self.assertEqual(koodi, 0)
        self.assertIn("alueita 1", ulos)
        self.assertEqual((self.tila()["yritykset"], self.tila()["kutsuja"]), ({}, 7))

    def test_nollaus_ei_tee_mitaan_kun_toinen_ajo_on_kaynnissa(self):
        self.tayta_yritykset()
        ennen = self.tila()
        fd = os.open(self.a.polku("indeksi") / ty.LUKKO_TIEDOSTO, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            koodi, _, virhe = self.nollaa()
        finally:
            os.close(fd)
        self.assertEqual(koodi, 1)
        self.assertIn("toinen tiivistysajo on kaynnissa", virhe)
        self.assertEqual(self.tila(), ennen)


if __name__ == "__main__":
    unittest.main()
