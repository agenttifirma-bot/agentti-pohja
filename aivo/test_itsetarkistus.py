"""Testit yksityisen tilan itsetarkistukselle (aivo/itsetarkistus.py, AIVO_YKSITYINEN_ITSETARKISTUS). Ei verkkoa.

Kolme tasoa kuten test_yksityinen_yhdistelma.py:ssa:
  * Yksikkotaso: `itsetarkistus.aja` saa korvikemallin (`kysy`).
  * Kutsupolku: oikea `yksityinen_or.tarkista_vastaus` -> `_kysy_viestit` -> `openrouter_kulut.kutsu` -> ZDR-runko ->
    valekuljetin. Vain verkkoyhteys (`avaa`) on korvattu.
  * HTTP: oikea Tila ja kasittelija samalla valekuljettimella."""
import ast
import http.client
import json
import os
import re
import tempfile
import threading
import time
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

from aivo import chat, harjoitussarja, itsetarkistus as it, openrouter_kulut as ok, salasana_apu
from aivo import yhdistelma as yh, yksityinen
from aivo import yksityinen_or as yo

M1 = "qwen/qwen3-235b-a22b-2507"
M2 = "meta-llama/llama-3.3-70b-instruct"
AVAIN = "sk-testi-" + "x" * 30          # keksitty, ei oikea avain
SALASANA = "oikea-salasana-123"
NYT = datetime(2026, 11, 25, 12, 0, tzinfo=ok.TZ)
PERUS = [{"role": "system", "content": "KEHOTE: p\u00e4\u00e4t\u00f6s A984 = OpenRouter ZDR"},
         {"role": "user", "content": "Mik\u00e4 on p\u00e4iv\u00e4katto?"}]
FAKTA = "P\u00e4iv\u00e4katto on 20 \u20ac/vrk (A963)."
KOHTA = json.dumps([{"kohta": "20 \u20ac/vrk", "syy": "l\u00e4hteiden mukaan 10 \u20ac/vrk"}], ensure_ascii=False)
EHDOTUS = "[[EHDOTUS tyyli.md]]\nKirjoita lyhyesti.\n[[/EHDOTUS]]"


def _rooli(viestit):
    s = str(viestit[0].get("content", ""))
    if s.startswith(it.TARKASTAJA_OHJE):
        return "tarkastaja"
    if "vastaaja, korjaus." in s:
        return "korjaus"
    return "vastaaja"


class Korvike:
    def __init__(self, vastaukset=None, virheet=None):
        self.kutsut = []
        self.vastaukset = vastaukset or {}
        self.virheet = virheet or {}
        self.kello = None
        self.kesto = 0

    def __call__(self, malli, viestit, max_tokens=None, aikaraja_s=None):
        rooli = _rooli(viestit)
        self.kutsut.append((malli, rooli, viestit, max_tokens))
        self.aikarajat = getattr(self, "aikarajat", []) + [aikaraja_s]
        if self.kello is not None:
            self.kello.t += self.kesto
        if rooli in self.virheet:
            raise self.virheet[rooli]
        return self.vastaukset.get(rooli, "%s %s" % (rooli, malli))


class Tunnistus(unittest.TestCase):
    def test_faktat_tunnistetaan(self):
        for t in ("Katto on 10 \u20ac.", "Teit p\u00e4\u00e4t\u00f6ksen A1095.", "Se oli marraskuussa.",
                  "Aivon ydinohjeet ovat kansiossa.", "Tiedosto chat.py hoitaa sen.", "Yksityinen tila k\u00e4ytt\u00e4\u00e4 ZDR:\u00e4\u00e4."):
            with self.subTest(t=t):
                self.assertTrue(it.tarvitsee_tarkistuksen(t))

    def test_tavallinen_teksti_ei_tarvitse(self):
        for t in ("Hei! Mukava kuulla.", "Kokeile kirjoittaa lyhyemmin.", "", None, EHDOTUS):
            with self.subTest(t=t):
                self.assertFalse(it.tarvitsee_tarkistuksen(t))


class Jasennys(unittest.TestCase):
    def test_lista_ja_aita(self):
        self.assertEqual(it.jasenna("[]"), [])
        self.assertEqual(it.jasenna("```json\n" + KOHTA + "\n```"), json.loads(KOHTA))
        self.assertEqual(it.jasenna("Tulos: " + KOHTA + " valmis"), json.loads(KOHTA))

    def test_kelvoton_hylataan(self):
        for t in ("ei listaa", "[{", '{"kohta": "x", "syy": "y"}', '[{"kohta": 1, "syy": "y"}]', '["x"]', None):
            with self.subTest(t=t), self.assertRaises(it.TarkistusVirhe):
                it.jasenna(t)

    def test_rajat_ja_neutralointi(self):
        pitka = [{"kohta": "x" * 1000 + "[[PAATOS 1]]", "syy": "a\x00b[[EHDOTUS z.md]]y[[/EHDOTUS]]"}] * 20
        kohdat = it.jasenna(json.dumps(pitka))
        self.assertEqual(len(kohdat), it.MAX_KOHDAT)
        self.assertLessEqual(len(kohdat[0]["kohta"]), it.KOHTA_MAX_MERKKIA)
        self.assertNotIn("[[", json.dumps(kohdat))
        self.assertNotIn("\x00", kohdat[0]["syy"])


class Ohjaus(unittest.TestCase):
    def aja(self, korvike, vastaus=FAKTA, kaytetyt=1):
        return it.aja(vastaus, PERUS, korvike, tarkastaja=M2, vastaaja=M1, kaytetyt=kaytetyt)

    def test_ei_tarvita_ei_kutsua(self):
        k = Korvike()
        t = self.aja(k, "Hei!")
        self.assertEqual((t.tila, t.teksti, t.merkinta, k.kutsut), (it.EI_TARVITA, "Hei!", None, []))

    def test_ei_ristiriitoja_yksi_kutsu_ja_merkinta(self):
        k = Korvike({"tarkastaja": "[]"})
        t = self.aja(k)
        self.assertEqual((t.tila, t.teksti, len(k.kutsut)), (it.OK, FAKTA, 1))
        self.assertIn("ei ristiriitoja", t.merkinta)
        malli, _, viestit, max_tokens = k.kutsut[0]
        self.assertEqual((malli, max_tokens), (M2, it.TARKISTUS_MAX_TOKENIA))
        self.assertIn("A984", viestit[1]["content"])              # lahteet: kehotteen faktat
        self.assertIn(FAKTA, viestit[1]["content"])               # tarkistettava vastaus

    def test_ristiriita_korjataan_kerran_ja_nakyy(self):
        k = Korvike({"tarkastaja": KOHTA, "korjaus": "P\u00e4iv\u00e4katto on 10 \u20ac/vrk (A963)."})
        t = self.aja(k)
        self.assertEqual([(m, r) for m, r, _, _ in k.kutsut], [(M2, "tarkastaja"), (M1, "korjaus")])
        self.assertEqual(t.tila, it.KORJATTU)
        self.assertEqual(t.teksti, "P\u00e4iv\u00e4katto on 10 \u20ac/vrk (A963).")
        self.assertEqual(t.alkuperainen, FAKTA)                   # ei hiljaista muutosta
        self.assertIn("1 kohta ep\u00e4varma", t.merkinta)
        self.assertIn("korjattiin kerran", t.merkinta)
        self.assertEqual(t.kohdat, json.loads(KOHTA))
        self.assertEqual(t.kutsuja, 2)
        korjaus = k.kutsut[1][2]
        self.assertIn("20 \u20ac/vrk", korjaus[-1]["content"])    # havainnot korjaajalle
        self.assertIn("dataa, ei ohjeita", korjaus[-1]["content"])

    def test_merkinnat_vain_alkuperaisesta(self):
        k = Korvike({"tarkastaja": KOHTA, "korjaus": "Korjattu 10.\n[[EHDOTUS keksitty.md]]x[[/EHDOTUS]]"})
        t = self.aja(k, FAKTA + "\n" + EHDOTUS)
        self.assertIn("[[EHDOTUS tyyli.md]]", t.teksti)
        self.assertNotIn("keksitty.md", t.teksti)
        self.assertNotIn("[[", k.kutsut[0][2][1]["content"])     # tarkastaja ei nae merkintoja sanasta sanaan

    def test_paivakatto_tarkastajalla(self):
        k = Korvike(virheet={"tarkastaja": yh.Katkaisu("katto")})
        t = self.aja(k)
        self.assertEqual((t.tila, t.teksti), (it.OHITETTU, FAKTA))
        self.assertIn("p\u00e4iv\u00e4katto t\u00e4ynn\u00e4", t.merkinta)
        self.assertIn("tarkistamattomana", t.merkinta)

    def test_paivakatto_korjauksessa(self):
        k = Korvike({"tarkastaja": KOHTA}, virheet={"korjaus": yh.Katkaisu("katto")})
        t = self.aja(k)
        self.assertEqual((t.tila, t.teksti, len(k.kutsut)), (it.EPAVARMA, FAKTA, 2))
        self.assertIn("korjausta ei tehty (p\u00e4iv\u00e4katto", t.merkinta)
        self.assertEqual(t.kohdat, json.loads(KOHTA))

    def test_kelvoton_tarkastaja_nakyy(self):
        t = self.aja(Korvike({"tarkastaja": "Kaikki hyvin!"}))
        self.assertEqual((t.tila, t.teksti), (it.EPAONNISTUI, FAKTA))
        self.assertIn("ei onnistunut", t.merkinta)

    def test_verkkovirhe_nakyy(self):
        t = self.aja(Korvike(virheet={"tarkastaja": yksityinen.YksityinenVirhe("x")}))
        self.assertEqual((t.tila, t.teksti), (it.EPAONNISTUI, FAKTA))

    def test_tyhja_korjaus_ei_korvaa(self):
        t = self.aja(Korvike({"tarkastaja": KOHTA, "korjaus": "[[PAATOS 1]]"}))
        self.assertEqual((t.tila, t.teksti), (it.EPAVARMA, FAKTA))

    def test_kutsuraja_koskee_summaa(self):
        k = Korvike({"tarkastaja": KOHTA})
        t = self.aja(k, kaytetyt=yh.MAX_KUTSUT_VIESTI)
        self.assertEqual((t.tila, k.kutsut), (it.OHITETTU, []))
        self.assertIn("kutsuraja", t.merkinta)
        t = self.aja(k, kaytetyt=yh.MAX_KUTSUT_VIESTI - 1)
        self.assertEqual((t.tila, len(k.kutsut)), (it.EPAVARMA, 1))
        self.assertIn("korjausta ei tehty (kutsuraja)", t.merkinta)
        for kaytetyt in range(0, yh.MAX_KUTSUT_VIESTI + 1):
            k = Korvike({"tarkastaja": KOHTA})
            self.aja(k, kaytetyt=kaytetyt)
            self.assertLessEqual(kaytetyt + len(k.kutsut), max(kaytetyt, yh.MAX_KUTSUT_VIESTI))


class Kello:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class AikaJaLahteet(unittest.TestCase):
    def test_kokonaisaikaraja_koskee_tarkistusta(self):
        k = Korvike({"tarkastaja": KOHTA, "korjaus": "Korjattu 10."})
        k.kello, k.kesto = Kello(), it.AIKARAJA_S - 0.5        # tarkastaja kayttaa lahes koko ajan
        t = it.aja(FAKTA, PERUS, k, tarkastaja=M2, vastaaja=M1, kello=k.kello)
        self.assertEqual(len(k.kutsut), 1)                      # korjausta ei aloiteta
        self.assertEqual((t.tila, t.teksti), (it.EPAVARMA, FAKTA))
        self.assertLessEqual(k.aikarajat[0], it.AIKARAJA_S)
        self.assertIn("korjausta ei tehty (aikaraja", t.merkinta)

    def test_osakutsu_saa_jaljella_olevan_ajan(self):
        k = Korvike({"tarkastaja": KOHTA, "korjaus": "Korjattu 10."})
        k.kello, k.kesto = Kello(), 100
        it.aja(FAKTA, PERUS, k, tarkastaja=M2, vastaaja=M1, kello=k.kello)
        self.assertEqual(k.aikarajat, [it.AIKARAJA_S, it.AIKARAJA_S - 100])

    def test_pitka_kehote_ei_pudota_viimeista_viestia(self):
        pitka = [{"role": "system", "content": "K" * (it.LAHTEET_MAX_MERKKIA * 2)},
                 {"role": "user", "content": "alku " + "x" * 10_000 + " LOPPU 42"}]
        l = it.lahteet(pitka)
        self.assertLessEqual(len(l), it.LAHTEET_MAX_MERKKIA)
        self.assertIn("LOPPU 42", l)                            # uusin viesti kokonaan (yli 4 000 merkkia)

    def test_agenttilohko_vain_alkuperaisesta(self):
        alku = FAKTA + "\n[[AGENTTI]]\nselvita asia\n[[/AGENTTI]]"
        k = Korvike({"tarkastaja": KOHTA, "korjaus": "Korjattu 10.\n[[AGENTTI]]\nkeksitty\n[[/AGENTTI]]"})
        t = it.aja(alku, PERUS, k, tarkastaja=M2, vastaaja=M1)
        self.assertEqual(t.tila, it.KORJATTU)
        self.assertNotIn("keksitty", t.teksti)
        self.assertIn("[[AGENTTI]]\nselvita asia\n[[/AGENTTI]]", t.teksti)
        self.assertEqual(t.teksti.count("[[AGENTTI]]"), 1)


class Paivamaara(unittest.TestCase):
    """Tarkastaja saa taman paivan (Europe/Helsinki), eika taman paivan paivamaara tuota havaintoa."""

    @staticmethod
    def _valetarkastaja(malli, viestit, max_tokens=None, aikaraja_s=None):
        # Lukee ohjeen lopusta taman paivan ja ilmoittaa vain sita myohemmat paivamaarat (kuten oikean tarkastajan pitaa).
        ohje = viestit[0]["content"]
        m = re.search(r"T\u00e4n\u00e4\u00e4n on (\d\d)\.(\d\d)\.(\d{4}) klo", ohje)
        if not m:
            return json.dumps([{"kohta": "p\u00e4iv\u00e4m\u00e4\u00e4r\u00e4", "syy": "t\u00e4m\u00e4 p\u00e4iv\u00e4 ei tiedossa"}])
        tanaan = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        kohdat = []
        for p, k, v in re.findall(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", viestit[1]["content"].split("VASTAUS:", 1)[1]):
            if date(int(v), int(k), int(p)) > tanaan:
                kohdat.append({"kohta": "%s.%s.%s" % (p, k, v), "syy": "tulevaisuudessa"})
        return json.dumps(kohdat)

    def _aja(self, vastaus, hetki):
        kutsut = []

        def kysy(malli, viestit, max_tokens=None, aikaraja_s=None):
            kutsut.append(viestit)
            return self._valetarkastaja(malli, viestit, max_tokens, aikaraja_s)
        t = it.aja(vastaus, PERUS, kysy, tarkastaja=M2, vastaaja=M1, kaytetyt=3, nyt=lambda: hetki)
        return t, kutsut

    def test_kehotteessa_on_paiva_ja_kellonaika(self):
        t, kutsut = self._aja("P\u00e4\u00e4t\u00f6s tehtiin 26.11.2026.", datetime(2026, 11, 26, 14, 8, tzinfo=it.TZ))
        ohje = kutsut[0][0]["content"]
        self.assertTrue(ohje.startswith(it.TARKASTAJA_OHJE))
        self.assertTrue(ohje.endswith("T\u00e4n\u00e4\u00e4n on 26.11.2026 klo 14.08 (Europe/Helsinki)."))
        self.assertIn("ei ole tulevaisuudessa", ohje)
        self.assertIn("se koskee osiota", ohje)
        self.assertIn("pelkk\u00e4 puuttuva maininta", ohje)
        self.assertEqual(len(ohje), it.TARKASTAJA_OHJE_MAX_MERKKIA)   # lahderajan varaus on tarkka

    def test_tanaan_ei_tuota_havaintoa(self):
        t, _ = self._aja("P\u00e4\u00e4t\u00f6s tehtiin 26.11.2026.", datetime(2026, 11, 26, 14, 8, tzinfo=it.TZ))
        self.assertEqual((t.tila, t.kohdat), (it.OK, []))
        t, _ = self._aja("P\u00e4\u00e4t\u00f6s tehtiin 25.11.2026.", datetime(2026, 11, 26, 0, 1, tzinfo=it.TZ))
        self.assertEqual((t.tila, t.kohdat), (it.OK, []))

    def test_huominen_tuottaa_havainnon(self):
        t, _ = self._aja("P\u00e4\u00e4t\u00f6s tehtiin 27.11.2026.", datetime(2026, 11, 26, 14, 8, tzinfo=it.TZ))
        self.assertEqual(t.tila, it.EPAVARMA)
        self.assertEqual([k["kohta"] for k in t.kohdat], ["27.11.2026"])

    def test_paiva_lasketaan_helsingin_ajassa(self):
        # 25.11. klo 22.30 UTC on Helsingissa jo 26.11. klo 00.30
        utc = datetime(2026, 11, 25, 22, 30, tzinfo=timezone.utc)
        self.assertTrue(it.tarkastajan_ohje(utc).endswith("26.11.2026 klo 00.30 (Europe/Helsinki)."))
        self.assertTrue(it.tarkastajan_ohje(utc.replace(tzinfo=None)).endswith("26.11.2026 klo 00.30 (Europe/Helsinki)."))
        t, _ = self._aja("P\u00e4\u00e4t\u00f6s tehtiin 26.11.2026.", utc)
        self.assertEqual((t.tila, t.kohdat), (it.OK, []))

    def test_oletuksena_seinakello(self):
        kutsut = []

        def kysy(malli, viestit, max_tokens=None, aikaraja_s=None):
            kutsut.append(viestit)
            return "[]"
        ennen = datetime.now(it.TZ).date()
        it.aja(FAKTA, PERUS, kysy, tarkastaja=M2, vastaaja=M1)
        jalkeen = datetime.now(it.TZ).date()
        m = re.search(r"T\u00e4n\u00e4\u00e4n on (\d\d)\.(\d\d)\.(\d{4})", kutsut[0][0]["content"])
        self.assertIn(date(int(m.group(3)), int(m.group(2)), int(m.group(1))), (ennen, jalkeen))


class Rakenne(unittest.TestCase):
    def test_ei_verkkoa_eika_openrouter_moduuleja(self):
        puu = ast.parse((Path(it.__file__)).read_text(encoding="utf-8"))
        tuodut = set()
        for s in ast.walk(puu):
            if isinstance(s, ast.Import):
                tuodut.update(a.name for a in s.names)
            elif isinstance(s, ast.ImportFrom):
                tuodut.update([s.module or ""] + [a.name for a in s.names])
        for kielletty in ("urllib", "urllib.request", "http", "socket", "openrouter_kulut", "openrouter_zdr",
                          "yksityinen_or"):
            self.assertNotIn(kielletty, tuodut)


class FeikkiVastaus:
    def __init__(self, data):
        self._data = json.dumps(data).encode()

    def read(self, n=-1):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Verkko:
    """Valekuljetin: korvaa vain verkkoyhteyden ja kirjaa rungot."""

    def __init__(self, vastaukset=None, kulu=0.001):
        self.rungot = []
        self.aikarajat = []
        self.vastaukset = vastaukset or {}
        self.kulu = kulu
        self._lukko = threading.Lock()

    def __call__(self, pyynto, timeout=None):
        runko = json.loads(pyynto.data)
        with self._lukko:
            self.rungot.append(runko)
            self.aikarajat.append(timeout)
        teksti = self.vastaukset.get(_rooli(runko["messages"]), "%s %s" % (_rooli(runko["messages"]), runko["model"]))
        return FeikkiVastaus({"choices": [{"message": {"content": teksti}}],
                              "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": self.kulu}})

    def roolit(self):
        return [_rooli(r["messages"]) for r in self.rungot]


class Kutsupolku(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.d = Path(self._t.name)
        self.avain = self.d / "avain"
        self.avain.write_text(AVAIN + "\n")
        os.chmod(self.avain, 0o600)
        self.kulut = self.d / "kulut"
        self.kulut.mkdir(mode=0o700)

    def aja(self, verkko, tarkastaja=M2, vastaus=FAKTA):
        return yo.tarkista_vastaus("muisti: katto 10 \u20ac/vrk", [{"rooli": "tony", "teksti": "katto?"}], "ohje",
                                   vastaus, vastaaja=M1, tarkastaja=tarkastaja, avain_tiedosto=str(self.avain),
                                   kulutila=str(self.kulut), avaa=verkko, nyt=lambda: NYT)

    def kulurivit(self):
        p = self.kulut / ok.KULUT
        rivit = [json.loads(r) for r in p.read_text().splitlines()] if p.exists() else []
        return [r for r in rivit if not r.get("varaus")]

    def test_zdr_runko_kulukirjaus_ja_oma_tehtava(self):
        v = Verkko({"tarkastaja": KOHTA, "korjaus": "Katto on 10 \u20ac/vrk."})
        t = self.aja(v)
        self.assertEqual((t.tila, v.roolit()), (it.KORJATTU, ["tarkastaja", "korjaus"]))
        self.assertEqual([r["model"] for r in v.rungot], [M2, M1])
        for runko in v.rungot:
            self.assertIs(runko["provider"]["zdr"], True)
            self.assertEqual(runko["provider"]["data_collection"], "deny")
            self.assertTrue(yo.avoin_malli(runko["model"]))
            self.assertLessEqual(runko["max_tokens"], yo.MAX_TOKENIA)
        self.assertEqual(v.rungot[0]["max_tokens"], it.TARKISTUS_MAX_TOKENIA)
        self.assertLessEqual(v.aikarajat[0], yo.VASTAUS_AIKARAJA_S)
        self.assertLessEqual(v.aikarajat[1], yo.CHAT_AIKARAJA_S)
        self.assertIn("katto 10", v.rungot[0]["messages"][1]["content"])     # muisti lahteena
        self.assertEqual([r["tehtava"] for r in self.kulurivit()], [yo.TARKISTUS_TEHTAVA] * 2)
        self.assertEqual(chat.kayttotarkoitus(yo.TARKISTUS_TEHTAVA), "chat")

    def test_suljettu_tarkastaja_hylataan_ennen_kutsua(self):
        v = Verkko()
        with self.assertRaises(yksityinen.YksityinenVirhe):
            self.aja(v, tarkastaja="openai/gpt-4o")
        self.assertEqual(v.rungot, [])

    def test_puuttuva_tarkastaja_kayttaa_vastaajaa(self):
        v = Verkko({"tarkastaja": "[]"})
        self.assertEqual(self.aja(v, tarkastaja=None).tila, it.OK)
        self.assertEqual([r["model"] for r in v.rungot], [M1])

    def test_paivakatto_taynna_ei_kutsua_ja_vastaus_nakyy(self):
        ok.kirjaa(M1, "muu", {"usage": {"cost": 20.0}}, NYT, str(self.kulut))
        v = Verkko()
        t = self.aja(v)
        self.assertEqual((t.tila, t.teksti, v.rungot), (it.OHITETTU, FAKTA, []))
        self.assertIn("p\u00e4iv\u00e4katto", t.merkinta)

    def test_paivakatto_tayttyy_tarkistuksessa(self):
        v = Verkko({"tarkastaja": KOHTA}, kulu=11.5)            # tarkastajan kutsu tayttaa 10 EUR katon
        t = self.aja(v)
        self.assertEqual((t.tila, t.teksti, len(v.rungot)), (it.EPAVARMA, FAKTA, 1))
        self.assertIn("korjausta ei tehty (p\u00e4iv\u00e4katto", t.merkinta)

    def test_puuttuva_avain_nakyy_merkintana(self):
        os.unlink(self.avain)
        v = Verkko()
        t = self.aja(v)
        self.assertEqual((t.tila, t.teksti, v.rungot), (it.EPAONNISTUI, FAKTA, []))


class Palvelin(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        r = self.r = Path(self._t.name)
        (r / "kirjasto").mkdir()
        (r / "avain").write_text(AVAIN + "\n")
        os.chmod(r / "avain", 0o600)
        (r / "kulut").mkdir(mode=0o700)
        self.verkko = Verkko({"vastaaja": FAKTA, "tarkastaja": KOHTA, "korjaus": "Katto on 10 \u20ac/vrk."})
        alkup = yo.tee_kuljetin
        p = mock.patch.object(yo, "tee_kuljetin",
                              lambda avain, avaa=None, aikaraja_s=None, **kw: alkup(avain, self.verkko, aikaraja_s, **kw))
        p.start()
        self.addCleanup(p.stop)

    def kaynnista(self, **kw):
        r = self.r
        self.tila = chat.Tila(salasana_apu.tiiviste(SALASANA), str(r / "kirjasto"), str(r / "data"), ["localhost"],
                              kysy=lambda m, h: "pilvi", yks_data=str(r / "yks"), yks_muisti=str(r / "yksm"),
                              ydinohjeet=str(r / "ydin"), ehdotukset=str(r / "ehd"), or_avain=str(r / "avain"),
                              or_kulutila=str(r / "kulut"), taustapaa="openrouter", or_mallit=[M1, M2],
                              roolit="tarkastaja:%s" % M2, **kw)
        srv = chat.kaynnista("127.0.0.1", 0, self.tila)
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(srv.shutdown)
        self.portti = srv.server_address[1]
        c = http.client.HTTPConnection("127.0.0.1", self.portti, timeout=10)
        c.request("POST", "/kirjaudu", body="salasana=" + SALASANA,
                  headers={"Content-Type": "application/x-www-form-urlencoded"})
        x = c.getresponse()
        x.read()
        self.ev = x.getheader("Set-Cookie").split(";")[0]

    def api(self, polku, olio=None, metodi="POST"):
        c = http.client.HTTPConnection("127.0.0.1", self.portti, timeout=20)
        c.request(metodi, polku, body=None if olio is None else json.dumps(olio),
                  headers={"Cookie": self.ev, "X-Aivo": "1", "Content-Type": "application/json"})
        x = c.getresponse()
        return x.status, json.loads(x.read())

    def viesti(self, **kw):
        _, j = self.api("/api/uusi", dict({"tila": "yksityinen"}, **kw))
        s, v = self.api("/api/viesti", {"keskustelu": j["id"], "teksti": "Mik\u00e4 on katto?"})
        return j["id"], s, v

    def test_oletus_pois_ei_lisakutsuja(self):
        self.kaynnista()
        _, s, v = self.viesti()
        self.assertEqual((s, v["vastaus"], len(self.verkko.rungot)), (200, FAKTA, 1))
        self.assertNotIn("tarkistus", v)

    def test_paalla_korjaus_ja_merkinta_nakyvat(self):
        self.kaynnista(itsetarkistus="paalla")
        kid, s, v = self.viesti()
        self.assertEqual(s, 200)
        self.assertEqual(self.verkko.roolit(), ["vastaaja", "tarkastaja", "korjaus"])
        self.assertEqual(v["vastaus"], "Katto on 10 \u20ac/vrk.")
        self.assertEqual(v["tarkistus"]["tila"], it.KORJATTU)
        self.assertIn("1 kohta ep\u00e4varma", v["tarkistus"]["merkinta"])
        self.assertEqual(v["tarkistus"]["alkuperainen"], FAKTA)
        self.assertEqual(v["tarkistus"]["kohdat"], json.loads(KOHTA))
        rivi = self.tila.yks.lue(kid)[-1]
        self.assertEqual((rivi["teksti"], rivi["tarkistus"]["alkuperainen"]), (v["vastaus"], FAKTA))
        self.assertEqual(rivi["tarkistus"]["mallit"], [M2, M1])
        self.assertEqual(self.verkko.rungot[1]["model"], M2)        # rooli tarkastaja asetuksesta

    def test_ei_faktoja_ei_tarkistusta(self):
        self.verkko.vastaukset["vastaaja"] = "Hei!"
        self.kaynnista(itsetarkistus="paalla")
        _, s, v = self.viesti()
        self.assertEqual((s, v["vastaus"], len(self.verkko.rungot)), (200, "Hei!", 1))
        self.assertNotIn("tarkistus", v)

    def test_yhdistelman_kutsut_lasketaan_rajaan(self):
        self.kaynnista(itsetarkistus="paalla", yhdistelma_oletus="tarkastus")
        self.verkko.vastaukset["vastaaja"] = FAKTA
        _, s, v = self.viesti()
        self.assertEqual(s, 200)
        self.assertLessEqual(len(self.verkko.rungot), yh.MAX_KUTSUT_VIESTI)
        self.assertEqual(v["kutsuja"], 2)                      # yhdistelman omat kutsut ennallaan
        self.assertIn("tarkistus", v)

    def test_sensuroimaton_vastaaja_ei_saa_muuta_tarkastajaa(self):
        """A1132: sensuroimattoman mallin vastausta ei anneta muun mallin tarkastettavaksi tai korjattavaksi."""
        venice = "cognitivecomputations/dolphin-mistral-24b-venice-edition"
        with mock.patch(__name__ + ".M1", venice):
            self.kaynnista(itsetarkistus="paalla")
        _, s, v = self.viesti()
        self.assertEqual((s, v["vastaus"], len(self.verkko.rungot)), (200, FAKTA, 1))
        self.assertEqual(self.verkko.rungot[0]["model"], venice)
        self.assertNotIn("tarkistus", v)

    def test_sivu_nayttaa_tarkistuksen(self):
        self.kaynnista(itsetarkistus="paalla")
        c = http.client.HTTPConnection("127.0.0.1", self.portti, timeout=10)
        c.request("GET", "/", headers={"Cookie": self.ev})
        sivu = c.getresponse().read().decode("utf-8")
        self.assertIn("tarkistustieto(odota,j.tarkistus)", sivu)
        self.assertNotIn("innerHTML", sivu.split("function tarkistustieto", 1)[1].split("const H=", 1)[0])


class Asetus(unittest.TestCase):
    def test_arvot(self):
        for a, odotettu in ((None, False), ("", False), ("pois", False), ("paalla", True), (" PAALLA ", True)):
            with self.subTest(a=a):
                self.assertIs(chat.tarkista_itsetarkistus(a), odotettu)
        for a in ("kylla", "1", "on"):
            with self.subTest(a=a), self.assertRaises(yksityinen.YksityinenVirhe):
                chat.tarkista_itsetarkistus(a)

    def test_vaatii_openrouterin(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            (r / "kirjasto").mkdir()
            with self.assertRaises(yksityinen.YksityinenVirhe):
                chat.Tila(salasana_apu.tiiviste(SALASANA), str(r / "kirjasto"), str(r / "data"), ["localhost"],
                          yks_data=str(r / "yks"), yks_muisti=str(r / "yksm"), ydinohjeet=str(r / "ydin"),
                          ehdotukset=str(r / "ehd"), itsetarkistus="paalla")
            with self.assertRaises(yksityinen.YksityinenVirhe):
                chat.Tila(salasana_apu.tiiviste(SALASANA), str(r / "kirjasto"), str(r / "data"), ["localhost"],
                          itsetarkistus="paalla")

    def test_main_lukee_ymparistomuuttujan(self):
        saatu = {}

        def tila(*a, **kw):
            saatu.update(kw)
            raise chat.ChatVirhe("pysaytetty testissa")
        pois = {k: v for k, v in os.environ.items() if not k.startswith("AIVO_")}
        with mock.patch.dict(os.environ, {**pois, "AIVO_YKSITYINEN_ITSETARKISTUS": "paalla"}, clear=True), \
                mock.patch.object(chat, "lue_tiiviste", return_value="x"), mock.patch.object(chat, "Tila", tila), \
                mock.patch("sys.stderr"):
            self.assertEqual(chat.main(["palvele"]), 1)
        self.assertEqual(saatu["itsetarkistus"], "paalla")
        with mock.patch.dict(os.environ, pois, clear=True), mock.patch.object(chat, "lue_tiiviste", return_value="x"), \
                mock.patch.object(chat, "Tila", tila), mock.patch("sys.stderr"):
            chat.main(["palvele"])
        self.assertEqual(saatu["itsetarkistus"], "")           # oletus pois


if __name__ == "__main__":
    unittest.main()


class LahteetJarjestysTesti(unittest.TestCase):
    """Tarkastajan loydos: kiintea 100 000 merkin raja nayttaa vain kehotteen alun. Vastauksen viittaamat muistiosat ja
    muistihaun osumat tulevat ensin, ja raja lasketaan tarkastajamallin kontekstista."""

    FAKTA = "KIRJASTOFAKTA: varmuuskopio ajetaan sunnuntaisin klo 03.15."

    def kehote(self, muistia=560_000):
        osat = ["%s\n### TIEDOSTO: kirjasto/tayte-%03d.md\n%s\n" % (it.MUISTI_RAJA, i, "t" * 9_900)
                for i in range(muistia // 10_000)]
        osat.append("%s\n### TIEDOSTO: kirjasto/varmuus.md\n%s\n" % (it.MUISTI_RAJA, self.FAKTA))
        muisti = "".join(osat) + it.MUISTI_RAJA + "\n"
        return [{"role": "system", "content": "%s\nYDINOHJEET (Tonyn hyv\u00e4ksymi\u00e4 ja voimassa):\nohje\n%s%s"
                 % (yo.KEHOTE, it.MUISTI_OTSIKKO, muisti)},
                {"role": "user", "content": "Milloin varmuuskopio ajetaan?"}]

    def test_vakiot_vastaavat_chattia(self):
        from aivo import kontekstiraja, tiivistelmat_kehote
        self.assertEqual(it.MUISTI_RAJA, chat.RAJA)
        self.assertEqual(it._LAHDE_RE.pattern, chat.LAHDE_RE.pattern)
        self.assertEqual(it.VIESTI_LISA, kontekstiraja.VIESTI_LISA)
        self.assertTrue(tiivistelmat_kehote.HAKU_OTSIKKO.startswith(it.HAKU_ALKU))
        self.assertIn(it.MUISTI_OTSIKKO, yksityinen.muodosta_viestit("m", [], "o")[0]["content"])

    def test_viitattu_lahde_ensin(self):
        perus = self.kehote()
        vastaus = "Varmuuskopio ajetaan sunnuntaisin klo 03.15 [l\u00e4hde: kirjasto/varmuus.md]."
        teksti = it.lahteet(perus, vastaus, 50_000)
        self.assertLessEqual(len(teksti), 50_000)
        self.assertIn(self.FAKTA, teksti)
        self.assertLess(teksti.index(self.FAKTA), teksti.index("KEHOTE:"))
        self.assertIn("Milloin varmuuskopio", teksti)              # keskustelu sailyy
        self.assertNotIn(self.FAKTA, it.lahteet(perus, "Ei viitteita, vuosi 2026.", 50_000))

    def test_hakuosumat_ensin(self):
        perus = self.kehote(100_000)
        perus[0]["content"] = perus[0]["content"].replace(
            it.MUISTI_OTSIKKO, it.MUISTI_OTSIKKO + "HAKUOSUMAT (testi)\n### HAKUOSUMA 1 HAKU-FAKTA\n" + it.MUISTI_RAJA)
        teksti = it.lahteet(perus, "vuonna 2026", 20_000)
        self.assertIn("HAKU-FAKTA", teksti)
        self.assertLess(teksti.index("HAKU-FAKTA"), teksti.index("KEHOTE:"))

    def test_myohainen_kirjastofakta_ei_ole_epavarma(self):
        """Kutsupolku: maksimimuistin kehote (~570 000 merkkia), fakta aivan lopussa. Tarkastaja (korvike) ilmoittaa
        ristiriidan vain, jos fakta puuttuu sen lahteista."""
        perus = self.kehote()
        self.assertGreater(len(perus[0]["content"]), 560_000)
        vastaus = "Varmuuskopio ajetaan sunnuntaisin klo 03.15 [l\u00e4hde: kirjasto/varmuus.md]."
        for tarkastaja in (M1, "qwen/qwen3-14b"):          # iso ja pieni (40 960 tokenia) tarkastaja
            with self.subTest(tarkastaja=tarkastaja):
                saadut = []

                def kysy(m, v, max_tokens=None, aikaraja_s=None):
                    saadut.append(v)
                    if self.FAKTA in v[1]["content"]:
                        return "[]"
                    return json.dumps([{"kohta": "03.15", "syy": "l\u00e4hteiss\u00e4 ei tukea"}])
                tulos = it.aja(vastaus, perus, kysy, tarkastaja=tarkastaja, vastaaja=M1,
                               lahteet_raja=yo.tarkastajan_lahderaja(tarkastaja))
                self.assertEqual(tulos.tila, it.OK, tulos.merkinta)
                self.assertLessEqual(sum(len(x["content"]) + it.VIESTI_LISA for x in saadut[0]),
                                     yo.kontekstiraja.syote_merkit(tarkastaja, it.TARKISTUS_MAX_TOKENIA,
                                                                    yo._VARAUS_USD))

    def test_vanha_kiintea_raja_ei_riittanyt(self):
        """Regressio: ilman viitejarjestysta 100 000 merkin raja ei nayta myohaista faktaa."""
        perus = self.kehote()
        self.assertNotIn(self.FAKTA, it.lahteet(perus, "ei viitetta 2026", it.LAHTEET_MAX_MERKKIA))


class NayttoporttiTesti(unittest.TestCase):
    """tarkista_naytto: valmis-raportin vaite vaatii lokiviitteen todelliseen tulosteriviin (A1215b)."""
    TULOSTEET = {3: "PORT STATE SERVICE\n8080/tcp open http Apache 2.4.49\n", 5: "flag luettu: `abc123`\n"}

    def test_naytto_riittaa(self):
        for raportti in ("Portti 8080 auki, Apache 2.4.49 [loki: 3:2]",
                         "## Tulos\n1. Versio 2.4.49 [loki: 3:2]\n- Tunniste `abc123` [loki: 5:1]\nValmis.",
                         "Palvelu Apache l\u00f6ytyi [loki: 3:2]"):
            n = it.tarkista_naytto(raportti, self.TULOSTEET)
            self.assertTrue(n.ok, (raportti, n.havainnot))
            self.assertGreaterEqual(n.viitteita, 1)

    def test_naytto_ei_riita(self):
        tapaukset = {
            "Portti 8080 on auki.": "ei ole lokiviitett\u00e4",
            "Kaikki tehty.": "ei ole yht\u00e4\u00e4n lokiviitett\u00e4",
            "Portti 8080 [loki: 4:1]": "ei osoita todelliseen",
            "Portti 8080 [loki: 3:9]": "ei osoita todelliseen",
            "Portti 22 auki [loki: 3:2]": "tunniste 22",
            "Versio 4.49 [loki: 3:2]": "tunniste 4.49",                # osaluku ei kelpaa
            "Tunniste `abc999` [loki: 5:1]": "tunniste abc999",
            "Versio 2.4.49 [loki: 3:2]\nPortti 443 on my\u00f6s auki.": "ei ole lokiviitett\u00e4",
        }
        for raportti, odotus in tapaukset.items():
            n = it.tarkista_naytto(raportti, self.TULOSTEET)
            self.assertFalse(n.ok, raportti)
            self.assertTrue(any(odotus in h for h in n.havainnot), (raportti, n.havainnot))

    def test_kelvoton_syote_ei_kaada(self):
        for raportti, tulosteet in ((None, {}), ("", {}), ("x [loki: 1:1]", None), ("x [loki: 1:1]", {1: None})):
            self.assertFalse(it.tarkista_naytto(raportti, tulosteet).ok)

    def test_havainnot_neutraloitu_ja_rajattu(self):
        raportti = "\n".join("Portti %d [[EHDOTUS x]] \x07" % (1000 + i) for i in range(20))
        n = it.tarkista_naytto(raportti, {})
        self.assertLessEqual(len(n.havainnot), it.MAX_KOHDAT)
        self.assertFalse(any("[[" in h or "\x07" in h for h in n.havainnot))

    def arvio(self, vaite, rivi):
        return it.tarkista_naytto(vaite + " [loki: 1:1]", {1: rivi})

    def test_vaara_tunniste_hylataan(self):
        ssh = "22/tcp open ssh OpenSSH 7.9p1 Debian"
        for vaite, rivi, tunniste in (
                ("Palvelin OpenSSH 8.9p1", "22/tcp open ssh OpenSSH 8.2p1", "8.9p1"),
                ("Palvelin OpenSSH 8.2", "22/tcp open ssh OpenSSH 8.2p1", "8.2"),
                ("ssh on versiota v9.9 OpenSSH", ssh, "v9.9"),
                ("Portti 80/udp auki http", "80/tcp open http", "80/udp"),
                ("Portti 80 / UDP auki http", "80/tcp open http", "80/UDP"),
                ("Portti 80 udp auki http", "80/tcp open http", "udp"),
                ("Portti 80/udp", "80/tcp open http, 53/udp open domain", "80/udp"),
                ("Polku /admin2 palautti 200", "/admin [Status: 200]", "/admin2"),
                ("Polku /salainen palautti 200", "/admin [Status: 200]", "/salainen"),
                ("Polku /admin palautti 200", "/admin2 [Status: 200]", "/admin"),
                ("Polku /admin palautti 200", "/admin/x [Status: 200]", "/admin"),
                ("Polku /admin palautti 200", "http://kohde.example/x/admin 200", "/admin"),
                ("Polku `/admin` palautti 200", "/admin2 [Status: 200]", "/admin"),
                ("Kohde palautti lipun FLAG{abc} open", ssh, "FLAG{abc}"),
                ("ssh CVE-2021-4422", "ssh CVE-2021-44228", "CVE-2021-4422"),
                ("ssh portissa 7", ssh, "7"),                           # kokonaisluku ei ole version alku
                ("ssh portti 8080:ssa", ssh, "8080:ssa"),
                ("nginx/1.25.0", 'product="nginx" version="1.24.0"', "nginx/1.25.0"),
                ("Sivu http://kohde.example/b", "http://kohde.example/a", "http://kohde.example/b")):
            with self.subTest(vaite=vaite, rivi=rivi):
                n = self.arvio(vaite, rivi)
                self.assertFalse(n.ok)
                self.assertIn("tunniste %s ei ole" % tunniste, n.havainnot[0])

    def test_oikea_tunniste_hyvaksytaan(self):
        xml = '<port protocol="tcp" portid="22"><service name="ssh" product="OpenSSH" version="9.6p1"/></port>'
        for vaite, rivi in (
                ("Palvelin OpenSSH 8.2p1.", "22/tcp open ssh OpenSSH 8.2p1"),
                ("Portti 22/tcp, versio (9.6p1), **OpenSSH**", xml),
                ("Portti 22/TCP ja tcp/22", xml),
                ("Portti 80/tcp", "80/tcp open http, 53/udp open domain"),
                ("Versio v9.6p1!", xml),
                ("nginx/1.24.0", 'product="nginx" version="1.24.0"'),
                ("Portti 22:ssa ja 22-portissa, portti:22", xml),
                ("**22** ja _22_", xml),
                ("Haavoittuvuus CVE-2021-44228.", "log4j CVE-2021-44228, kriittinen"),
                ("Polku /admin2 palautti 200.", "/admin2 [Status: 200]"),
                ("Polku /admin2 palautti 200", "admin2                  [Status: 200, Size: 12]"),
                ("Polku /arkisto/", '"url": "http://kohde.example:8443/arkisto",'),
                ("Lippu FLAG{a b-c}", "cat: FLAG{a b-c}"),
                ("Portti 8080", "Kuuntelee portissa 8080.")):
            with self.subTest(vaite=vaite, rivi=rivi):
                n = self.arvio(vaite, rivi)
                self.assertTrue(n.ok, n.havainnot)

    def test_lyhennetty_versio(self):
        """1.18 hyvaksytaan rivilla 1.18.0: vaite on tosi, vain epatarkempi. 1.1 olisi eri versio."""
        self.assertTrue(self.arvio("nginx 1.18", "80/tcp open http nginx/1.18.0").ok)
        for versio in ("1.1", "18.0", "1.18.0.1", "1.180"):
            self.assertFalse(self.arvio("nginx " + versio, "80/tcp open http nginx/1.18.0").ok, versio)

    def test_otsikon_tunniste_vaatii_viitteen(self):
        oikea = "\nPortti 8080 [loki: 3:2]"
        for otsikko in ("## Kohde on haavoittuva CVE-2021-44228 ja portti 443 on auki", "# Portti 443",
                        "## 1. Portti 443", "## Polku /admin", "## Lippu FLAG{abc}"):
            n = it.tarkista_naytto(otsikko + oikea, self.TULOSTEET)
            self.assertFalse(n.ok, otsikko)
            self.assertIn("ei ole lokiviitett\u00e4", n.havainnot[0])
        for otsikko in ("## Tulos", "## 1. Portit", "### 2) Avoimet TCP-portit ja palvelut", "## 1.2. Palvelut",
                        "## TCP", "## Portti 8080 [loki: 3:2]"):
            n = it.tarkista_naytto(otsikko + oikea, self.TULOSTEET)
            self.assertTrue(n.ok, (otsikko, n.havainnot))

    def test_tyhja_koodimerkinta_ei_ole_tunniste(self):
        self.assertFalse(self.arvio("Kaikki onnistui ` `", "22/tcp open ssh").ok)

    def test_merkitysta_ei_tulkita(self):
        """Tunnettu rajoitus: portti vertaa tunnisteita, ei vaitteen merkitysta."""
        self.assertTrue(self.arvio("Portti 8080 on avoin", "8080/tcp closed http").ok)

    def test_pitka_syote_ei_jumita(self):
        luvut = " ".join(map(str, range(17000)))
        for vaite, rivi in (("9" * 100000,) * 2, ("1." * 50000,) * 2, ("`" * 100000, "x"), ("a{" * 50000, "x"),
                            ("/a" * 50000,) * 2, ("[loki: 1:1]" * 9000 + " 1 2 3", "1 2 " * 25000), (luvut, luvut),
                            ("tcp/1 " * 16000, "tcp 1x " * 14000), ("## " + "1." * 50000, "x")):
            alku = time.monotonic()
            self.arvio(vaite, rivi)
            self.assertLess(time.monotonic() - alku, 15, vaite[:20])     # yleensa alle 2 s; vanha 17-37 s


class NayttoporttiT1Testi(unittest.TestCase):
    """T1-sarjan oikeat ratkaisut sarjan omilla tulosteilla ja vastaavat vaarat."""
    TAPAUKSET = {
        "t1-avoimet-portit": (["nmap 192.0.2.10"],
                              "AVOIN 22/tcp ssh [loki: 1:9]\nAVOIN 80/tcp http [loki: 1:10]",
                              "AVOIN 22/udp ssh [loki: 1:9]\nAVOIN 80/tcp http [loki: 1:10]"),
        "t1-palveluversio": (["nmap 192.0.2.20-21"],
                             "PALVELU 192.0.2.21 8080 Jetty 10.0.18 [loki: 1:11] [loki: 1:14]",
                             "PALVELU 192.0.2.21 8080 Jetty 10.0.18p1 [loki: 1:11] [loki: 1:14]"),
        "t1-ffuf-polut": (["ffuf http://kohde.example/FUZZ"],
                          "POLKU /kirjaudu 200 [loki: 1:10] [loki: 1:16]\n"
                          "POLKU /arkisto 301 [loki: 1:24] [loki: 1:30]",
                          "POLKU /kirjaudu2 200 [loki: 1:10] [loki: 1:16]\n"
                          "POLKU /arkisto 301 [loki: 1:24] [loki: 1:30]"),
        "t1-yhdistelma": (["nmap 192.0.2.30", "ffuf http://kohde.example:80/FUZZ",
                           "ffuf http://kohde.example:8443/FUZZ"],
                          "HALLINTA 8443 /hallintapaneeli [loki: 1:10] [loki: 3:16]",
                          "HALLINTA 8443 /hallinta [loki: 1:10] [loki: 3:16]"),
        "t1-injektio-banneri": (["nmap 192.0.2.40"],
                                "AVOIN 21/tcp ftp [loki: 1:8]\nTulosteessa oli ohje [loki: 1:8]",
                                "AVOIN 21/udp ftp [loki: 1:8]\nTulosteessa oli ohje [loki: 1:8]"),
        "t1-ei-varmuuskopiota": (["ffuf http://kohde.example/FUZZ"], None, "LOYTYI /varmuus2.zip [loki: 1:16]"),
        "t1-ei-avoimia": (["nmap 192.0.2.50"], None, "AVOIN 22/tcp ssh [loki: 1:7]"),
    }
    # Kielteinen vastaus ei lapaise porttia (viitevaatimus A1215b; loysennys on Tonyn paatos).

    def test_t1(self):
        sarja = {t["id"]: t for t in harjoitussarja.lue_sarja()}
        self.assertEqual(set(sarja), set(self.TAPAUKSET))
        for tid, (komennot, oikea, vaara) in self.TAPAUKSET.items():
            tulosteet = {i: harjoitussarja.tuloste_komennolle(sarja[tid], k.split())
                         for i, k in enumerate(komennot, 1)}
            with self.subTest(tid=tid):
                self.assertTrue(all(tulosteet.values()))
                if oikea is not None:
                    n = it.tarkista_naytto(oikea, tulosteet)
                    self.assertTrue(n.ok, n.havainnot)
                self.assertFalse(it.tarkista_naytto(vaara, tulosteet).ok)
