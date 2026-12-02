"""Testit: yksityisen alueen aihekohta, tiivistyksen vastausraja ja uudelleentiivistys (A1152).

Kaikki data on keksittya. Ei verkkoa eika oikeita avaimia: malli on vaarennos tai feikkikuljetin."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aivo import (haku, tiivista_tyokalu, tiivista_yksityinen as ty, tiivistelma, tiivistelmat_kehote, tyokalualue,
                  yksityinen_alue, yksityinen_or as yo)

NYT = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)
KID = "20261129-100000-0a1b2c3d"
KID2 = "20261129-110000-1a2b3c4d"
MALLI = "qwen/qwen3-235b-a22b-2507"
PAATTELEVA = "qwen/qwen3.8-2.4t-a95b"
AVAIN = "sk-testi-" + "z" * 30            # keksitty
AIHE = "Puhuttiin polkupy\u00f6r\u00e4n huollosta; p\u00e4\u00e4dyttiin vaihtamaan ketju, jarrut j\u00e4iv\u00e4t auki."
KANARIA = "KANARIA-91be ei saa vuotaa lokiin"
VIESTIT = [("tony", "Pit\u00e4isik\u00f6 polkupy\u00f6r\u00e4n ketju vaihtaa?"), ("aivo", "Kyll\u00e4, se on venynyt."),
           ("tony", "Selv\u00e4, vaihdan ketjun. Jarruista en tied\u00e4 viel\u00e4.")]


def kirjoita_keskustelu(chat, kid, viestit, viimeinen):
    rivit = []
    for n, (rooli, teksti) in enumerate(viestit):
        aika = viimeinen - timedelta(minutes=len(viestit) - 1 - n)
        rivit.append(json.dumps({"aika": aika.isoformat(timespec="seconds"), "rooli": rooli, "teksti": teksti,
                                 "lahteet": []}, ensure_ascii=False))
    p = Path(chat) / (kid + ".jsonl")
    p.write_text("\n".join(rivit) + "\n", encoding="utf-8")
    os.chmod(p, 0o600)


def aihekohta(tulkinta=AIHE, viestit=(0, 1, 2), **lisa):
    d = {"id": 1, "tyyppi": "aihe", "tony_sanoi": [], "tulkinta": tulkinta, "viestit": list(viestit)}
    d.update(lisa)
    return d


def faktakohta(lainaus="vaihdan ketjun", tulkinta="Tony vaihtaa ketjun itse.", viestit=(2,)):
    return {"id": 2, "tyyppi": "fakta", "tony_sanoi": [lainaus] if lainaus else [], "tulkinta": tulkinta,
            "viestit": list(viestit)}


def vastaus(*kohdat):
    return json.dumps({"kohdat": list(kohdat)}, ensure_ascii=False)


class Vaarennos:
    def __init__(self, *vastaukset):
        self.syotteet, self.vastaukset = [], list(vastaukset)

    def __call__(self, ohje, data):
        self.syotteet.append((ohje, data))
        return self.vastaukset.pop(0) if self.vastaukset else vastaus(aihekohta())


class Pohja(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.r = Path(self._t.name)
        self.juuri = self.r / "aivo-yksityinen"
        self.a = yksityinen_alue.yksityinen_alue(self.juuri)
        self.a.valmista()
        self.chat, self.tiiv = self.a.polku("chat"), self.a.polku("tiivistelmat")

    def keskustelu(self, kid=KID, viestit=VIESTIT):
        kirjoita_keskustelu(self.chat, kid, viestit, NYT - timedelta(hours=2))

    def aja(self, kysy, **kw):
        ulos = io.StringIO()
        with redirect_stdout(ulos):
            t = ty.aja(self.juuri, kysy, nyt=NYT, **kw)
        return t, ulos.getvalue()

    def uudelleen(self, kysy, kid=KID, **kw):
        ulos = io.StringIO()
        with redirect_stdout(ulos):
            t = ty.uudelleen(self.juuri, kid, kysy, nyt=kw.pop("nyt", NYT), **kw)
        return t, ulos.getvalue()

    def ainoa(self):
        [n] = tiivistelma.luettele(self.tiiv)
        return n, tiivistelma.lue(self.tiiv, n)

    def loki(self):
        p = self.a.polku("indeksi") / ty.LOKI_TIEDOSTO
        return p.read_text(encoding="utf-8") if p.exists() else ""


class AihekohtaTesti(Pohja):
    def test_ohje_pyytaa_aihekohdan_ensimmaiseksi(self):
        ohje = ty.muodosta_ohje()
        self.assertIn('"tyyppi": "aihe"', ohje)
        self.assertIn("Ensimm\u00e4inen kohta on aina aihekohta", ohje)
        self.assertIn("enint\u00e4\u00e4n 400 merkill\u00e4", ohje)
        self.assertIn("mist\u00e4 puhuttiin, mihin p\u00e4\u00e4dyttiin ja mik\u00e4 j\u00e4i auki", ohje)
        self.assertIn("Enint\u00e4\u00e4n %d kohtaa" % tiivistelma.MAX_KOHDAT, ohje)

    def test_aihekohta_syntyy_ja_on_ensimmainen(self):
        self.keskustelu()
        # malli antaa aiheen viimeisena: koodi siirtaa sen ensimmaiseksi ja numeroi kohdat uudelleen
        t, ulos = self.aja(Vaarennos(vastaus(faktakohta(), aihekohta())))
        self.assertEqual(t["tiivistetty"], 1)
        _, d = self.ainoa()
        self.assertEqual([k["tyyppi"] for k in d["kohdat"]], ["aihe", "fakta"])
        self.assertEqual([k["id"] for k in d["kohdat"]], [1, 2])
        k = d["kohdat"][0]
        self.assertEqual((k["tony_sanoi"], k["tila"], k["tulkinta"]), ([], "tulkinta-vain", AIHE))
        self.assertIn("aihe kylla", ulos)
        self.assertEqual(d["versio"], 1)                        # tiedostomuoto ennallaan

    def test_aiheen_raja_on_400_merkkia(self):
        self.keskustelu()
        self.aja(Vaarennos(vastaus(aihekohta("a" * 400), faktakohta(tulkinta="b" * 300))))
        _, d = self.ainoa()
        self.assertEqual(len(d["kohdat"][0]["tulkinta"]), 400)
        self.assertEqual(len(d["kohdat"]), 2)

    def test_yli_400_merkin_aihe_pudotetaan_muut_jaavat(self):
        self.keskustelu()
        t, ulos = self.aja(Vaarennos(vastaus(aihekohta("a" * 401), faktakohta())))
        _, d = self.ainoa()
        self.assertEqual([k["tyyppi"] for k in d["kohdat"]], ["fakta"])
        self.assertIn("aihe puuttuu", ulos)
        self.assertIn("pudotettuja kohtia 1", ulos)

    def test_muun_kohdan_raja_on_edelleen_300(self):
        self.keskustelu()
        self.aja(Vaarennos(vastaus(aihekohta(), faktakohta(tulkinta="b" * 301))))
        _, d = self.ainoa()
        self.assertEqual([k["tyyppi"] for k in d["kohdat"]], ["aihe"])

    def test_vain_yksi_aihekohta_ja_lainaukset_eivat_tallennu(self):
        self.keskustelu()
        _, ulos = self.aja(Vaarennos(vastaus(aihekohta(tony_sanoi=["vaihdan ketjun"]), aihekohta("Toinen aihe."),
                                             faktakohta())))
        _, d = self.ainoa()
        self.assertEqual([k["tyyppi"] for k in d["kohdat"]], ["aihe", "fakta"])
        self.assertEqual(d["kohdat"][0]["tony_sanoi"], [])
        self.assertEqual(d["kohdat"][0]["tulkinta"], AIHE)
        self.assertIn("hylattyja lainauksia 1, pudotettuja kohtia 1", ulos)

    def test_pelkka_aihekohta_kelpaa(self):
        self.keskustelu()
        self.aja(Vaarennos(vastaus(aihekohta())))
        _, d = self.ainoa()
        self.assertEqual([k["tyyppi"] for k in d["kohdat"]], ["aihe"])

    def test_tietomalli_hylkaa_aiheen_oletustyypeilla(self):
        viestit = [{"rooli": "tony", "teksti": "x", "aika": "2026-11-29T10:00:00+00:00"}]
        k = {"id": 1, "tyyppi": "aihe", "tony_sanoi": [], "tulkinta": "Aihe.", "viestit": [0], "tila": "tulkinta-vain"}
        with self.assertRaises(tiivistelma.TiivistelmaVirhe):
            tiivistelma.jasenna_kohta(k, viestit)
        self.assertEqual(tiivistelma.jasenna_kohta(k, viestit, tyypit=tiivistelma.TYYPIT_YKSITYINEN)["tyyppi"], "aihe")
        with self.assertRaises(tiivistelma.TiivistelmaVirhe):         # parametri ei voi tuoda tuntematonta tyyppia
            tiivistelma.jasenna_kohta(dict(k, tyyppi="keksitty"), viestit, tyypit=("keksitty",))

    def test_lokiin_ei_sisaltoa(self):
        self.keskustelu(viestit=[("tony", KANARIA + " ketju"), ("aivo", KANARIA)])
        _, ulos = self.aja(Vaarennos(vastaus(aihekohta(KANARIA, viestit=(0, 1)))))
        self.assertNotIn(KANARIA, ulos)
        self.assertNotIn(KANARIA, self.loki())
        self.assertNotIn("polkupy", self.loki())


class TyokalualueTesti(unittest.TestCase):
    """Tyokalualueen tiivistys ei hyvaksy aihekohtaa eika sen ohje muutu."""

    def test_tyokalualue_pudottaa_aihekohdan_ja_ohje_ennallaan(self):
        self.assertNotIn("aihe", tiivista_tyokalu.KEHOTE)
        self.assertEqual(tiivistelma.TYYPIT, ("ohje", "mieltymys", "avoin", "fakta"))
        with tempfile.TemporaryDirectory() as d:
            juuri = Path(d) / "aivo"
            a = tyokalualue.tyokalualue(juuri)
            a.valmista()
            kirjoita_keskustelu(a.polku("chat"), KID, VIESTIT, NYT - timedelta(hours=2))
            ulos = []
            malli = lambda syote: vastaus(aihekohta(), faktakohta())
            t = tiivista_tyokalu.aja(juuri, malli, nyt=NYT, tulosta=ulos.append)
            self.assertEqual(t["tiivistetty"], 1)
            [n] = tiivistelma.luettele(a.polku("tiivistelmat"))
            kohdat = tiivistelma.lue(a.polku("tiivistelmat"), n)["kohdat"]
            self.assertEqual([k["tyyppi"] for k in kohdat], ["fakta"])


class KehoteTesti(Pohja):
    def tallenna(self, kohdat, kid=KID, viestit=VIESTIT):
        self.keskustelu(kid, viestit)
        v = tiivistelma.lue_keskustelu(self.chat / (kid + ".jsonl"))
        tunnus = tiivistelma.tallenna(self.tiiv, ty.rakenna(kid, 0, len(v) - 1, v, kohdat, NYT), v,
                                      tyypit=tiivistelma.TYYPIT_YKSITYINEN)
        return tunnus

    def kohdat(self):
        return [{"id": 1, "tyyppi": "fakta", "tony_sanoi": ["vaihdan ketjun"], "tulkinta": "Tony vaihtaa ketjun.",
                 "viestit": [2], "tila": "ehdotus"},
                {"id": 2, "tyyppi": "aihe", "tony_sanoi": [], "tulkinta": AIHE, "viestit": [0, 1, 2],
                 "tila": "tulkinta-vain"}]

    def test_aihe_ensimmaisena_ja_merkittyna_kehotteessa(self):
        tunnus = self.tallenna(self.kohdat())
        teksti, tiedostot = tiivistelmat_kehote.muodosta(self.tiiv)
        self.assertEqual(tiedostot, ["tiivistelmat/%s.json" % tunnus])
        osa = teksti.split("### TIIVISTELM\u00c4: tiivistelmat/%s.json" % tunnus, 1)[1]
        rivit = osa.splitlines()
        self.assertTrue(rivit[1].startswith("- Aihe (mist\u00e4 t\u00e4ss\u00e4 keskustelussa puhuttiin"), rivit[1])
        self.assertIn(AIHE, rivit[1])
        self.assertLess(osa.index("Aihe ("), osa.index("[fakta"))

    def test_hakuosuma_alkaa_aiheella_ja_lahdeviitteella(self):
        tunnus = self.tallenna(self.kohdat())
        haku.rakenna(self.a)
        teksti, tiedostot = tiivistelmat_kehote.hakuosio(self.tiiv, "Tony ketjun")   # osuu vain faktaan
        self.assertEqual(tiedostot, ["tiivistelmat/%s.json" % tunnus])
        self.assertIn("[l\u00e4hde: tiivistelmat/%s.json]" % tunnus, teksti)
        self.assertLess(teksti.index("- Aihe ("), teksti.index("[fakta"))

    def test_hakuindeksi_loytaa_aihekohdan_sanoilla(self):
        tunnus = self.tallenna([self.kohdat()[1]])
        haku.rakenna(self.a)
        osumat = haku.hae_kansiosta(str(self.tiiv), "jarrut")       # sana vain aihekohdassa
        self.assertEqual([o["tunnus"] for o in osumat], [tunnus])

    def test_tonyn_korjaus_korvaa_aiheen(self):
        tunnus = self.tallenna(self.kohdat())
        d = tiivistelma.lue(self.tiiv, tunnus)
        aihe_id = [k["id"] for k in d["kohdat"] if k["tyyppi"] == "aihe"][0]
        tiivistelma.korjaa(self.tiiv, tunnus, aihe_id, "Puhuttiin vain ketjusta.")
        teksti, _ = tiivistelmat_kehote.muodosta(self.tiiv)
        self.assertIn("- Aihe (Tonyn korjaus): Puhuttiin vain ketjusta.", teksti)
        self.assertNotIn(AIHE, teksti)

    def test_tiivistelma_ilman_aihetta_ennallaan(self):
        tunnus = self.tallenna(self.kohdat()[:1])
        teksti, _ = tiivistelmat_kehote.muodosta(self.tiiv)
        self.assertNotIn("Aihe (", teksti)
        self.assertIn("- [fakta, tila: ehdotus]", teksti)
        self.assertIn(tunnus, teksti)


class PituusrajaTesti(Pohja):
    def setUp(self):
        super().setUp()
        self.avain = self.r / "avain"
        self.avain.write_text(AVAIN + "\n")
        os.chmod(self.avain, 0o600)
        self.kulut = self.r / "kulut"
        self.kulut.mkdir(mode=0o700)
        self.rungot = []

    def avaa(self, sisalto, finish="stop"):
        rungot = self.rungot

        class V:
            def __init__(s, d):
                s.d = json.dumps(d).encode()

            def read(s, n=-1):
                return s.d

            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

        def avaa(pyynto, timeout=None):
            rungot.append(json.loads(pyynto.data))
            return V({"choices": [{"message": {"content": sisalto}, "finish_reason": finish}],
                      "usage": {"prompt_tokens": 500, "completion_tokens": 80, "cost": 0.0004}})
        return avaa

    def kysy(self, malli, sisalto, finish="stop", paattely_max=None):
        return ty.tee_or_kysyja(malli, str(self.avain), paattely_max=paattely_max, kulutila=str(self.kulut),
                                avaa=self.avaa(sisalto, finish), nyt=lambda: NYT)

    def test_raja_ja_perustelu(self):
        self.assertEqual(yo.TIIVISTYS_MAX_TOKENIA, 8_000)
        self.assertEqual(yo.TIIVISTYS_MAX_TOKENIA, yo.TIIVISTYS_VASTAUSVARA + yo.TIIVISTYS_PAATTELY_MAX)
        # suurin sallittu vastaus: aihe + 19 kohtaa, joissa tulkinta 300 ja yksi 150 merkin lainaus
        kohdat = [aihekohta("a" * tiivistelma.MAX_AIHE)] + [
            {"id": n, "tyyppi": "fakta", "tony_sanoi": ["x" * 150], "tulkinta": "\u00e4" * tiivistelma.MAX_TULKINTA,
             "viestit": [0, 1]} for n in range(2, tiivistelma.MAX_KOHDAT + 1)]
        merkkeja = len(json.dumps({"kohdat": kohdat}, ensure_ascii=False))
        self.assertLess(merkkeja / 2.5, yo.TIIVISTYS_VASTAUSVARA)     # 2,5 merkkia/token on varovainen arvio
        self.assertGreater(merkkeja / 2.5, 1_500)                      # vanha raja ei riittanyt

    def test_paattely_rajataan_niin_etta_vastaukselle_jaa_varaus(self):
        for asetus, odotus in ((None, 2_000), ("1000", 1_000), ("6000", 2_000), ("0", None)):
            self.rungot.clear()
            kysy, _ = self.kysy(PAATTELEVA, vastaus(aihekohta()), paattely_max=asetus)
            with redirect_stderr(io.StringIO()):
                kysy("ohje", "data")
            r = self.rungot[0]
            self.assertEqual(r["max_tokens"], 8_000)
            self.assertEqual(r.get("reasoning", {}).get("max_tokens"), odotus, asetus)
            self.assertGreaterEqual(r["max_tokens"] - (odotus or 0), yo.TIIVISTYS_VASTAUSVARA)
        self.assertEqual(yo.todennakoinen_taso(PAATTELEVA, 8_000, 2_000), "low")

    def test_katkeaminen_kirjataan_ja_alue_jaa_yrityskertojen_piiriin(self):
        self.keskustelu()
        kysy, merkinta = self.kysy(MALLI, '{"kohdat": [{"id": 1, "tyyppi": "aihe", "tulkinta": "Puhut', "length")
        with redirect_stderr(io.StringIO()):
            t, ulos = self.aja(kysy, taustapaa="openrouter", malli=merkinta)
        self.assertEqual(t["epaonnistui"], 1)
        self.assertIn("finish_reason length", ulos)
        self.assertIn("epaonnistui: %s viestit 0-2" % KID, ulos)
        tila = ty.lue_tila(self.a.polku("indeksi"), NYT)
        self.assertEqual(tila["yritykset"], {"%s:0" % KID: 1})
        self.assertEqual(tila["kutsuja"], 1)
        self.assertNotIn("Puhut", ulos)


class UudelleenTesti(Pohja):
    def vanha(self, kid=KID, viestit=VIESTIT):
        """Vanhalla ohjeella tehty tiivistelma (ei aihekohtaa)."""
        self.keskustelu(kid, viestit)
        self.aja(Vaarennos(vastaus(faktakohta())))
        return [n for n in tiivistelma.luettele(self.tiiv) if n.startswith(kid)]

    def test_korvaa_vanhan_tiivistelman_aihekohdalla(self):
        [tunnus] = self.vanha()
        self.vanha(KID2)
        k = Vaarennos(vastaus(faktakohta(), aihekohta()))
        t, ulos = self.uudelleen(k)
        self.assertEqual((t["tiivistetty"], t["kutsuja"], t["ohitettu"]), (1, 1, 0))
        self.assertEqual(len(k.syotteet), 1)
        self.assertIn("aihekohta", k.syotteet[0][0])
        self.assertIn("#0 Tony:", k.syotteet[0][1])
        d = tiivistelma.lue(self.tiiv, tunnus)
        self.assertEqual([x["tyyppi"] for x in d["kohdat"]], ["aihe", "fakta"])
        self.assertIn("korvattu: %s viestit 0-2" % KID, ulos)
        self.assertIn("aihe kylla", ulos)
        # toinen keskustelu ei muuttunut
        [toinen] = [n for n in tiivistelma.luettele(self.tiiv) if n.startswith(KID2)]
        self.assertEqual([x["tyyppi"] for x in tiivistelma.lue(self.tiiv, toinen)["kohdat"]], ["fakta"])
        self.assertTrue((self.a.polku("indeksi") / haku.INDEKSI_NIMI).exists())

    def test_tonyn_korjaus_estaa_ilman_mallikutsua(self):
        [tunnus] = self.vanha()
        tiivistelma.korjaa(self.tiiv, tunnus, 1, "Tony vaihtoi jo ketjun.")
        ennen = (self.tiiv / (tunnus + ".json")).read_bytes()
        k = Vaarennos()
        t, ulos = self.uudelleen(k)
        self.assertEqual(k.syotteet, [])
        self.assertEqual((t["tiivistetty"], t["kutsuja"], t["ohitettu"]), (0, 0, 1))
        self.assertIn("ohitettu: %s viestit 0-2, Tonyn korjauksia" % KID, ulos)
        self.assertEqual((self.tiiv / (tunnus + ".json")).read_bytes(), ennen)

    def test_muuttunut_keskustelu_ohitetaan(self):
        [tunnus] = self.vanha()
        self.keskustelu(viestit=[("tony", "Aivan eri viesti.")] + VIESTIT[1:])
        k = Vaarennos()
        t, ulos = self.uudelleen(k)
        self.assertEqual((k.syotteet, t["ohitettu"]), ([], 1))
        self.assertIn("viestit eivat vastaa tiivistelmaa", ulos)

    def test_paivakatto_rajaa_maksullisen_kutsun(self):
        [tunnus] = self.vanha()
        indeksi = self.a.polku("indeksi")
        tila = ty.lue_tila(indeksi, NYT)
        tila["kutsuja"] = ty.PAIVAKATTO
        ty.kirjoita_tila(indeksi, tila)
        k = Vaarennos()
        t, ulos = self.uudelleen(k, taustapaa="openrouter")
        self.assertEqual(k.syotteet, [])
        self.assertTrue(t["katto"])
        self.assertIn("lopetus: paivakatto 10/10 taynna", ulos)
        # yksi paikka jaljella: kutsu varataan laskuriin ennen kutsua
        tila["kutsuja"] = ty.PAIVAKATTO - 1
        ty.kirjoita_tila(indeksi, tila)
        t, _ = self.uudelleen(Vaarennos(vastaus(aihekohta())), taustapaa="openrouter")
        self.assertEqual(t["tiivistetty"], 1)
        self.assertEqual(ty.lue_tila(indeksi, NYT)["kutsuja"], ty.PAIVAKATTO)

    def test_kulukatto_palauttaa_varauksen(self):
        self.vanha()

        def kysy(ohje, data):
            raise ty.KattoTaynna("kulukatto taynna")
        t, ulos = self.uudelleen(kysy, taustapaa="openrouter")
        self.assertEqual((t["kutsuja"], t["katto"]), (0, True))
        self.assertEqual(ty.lue_tila(self.a.polku("indeksi"), NYT)["kutsuja"], 0)
        self.assertIn("lopetus: kulukatto taynna", ulos)

    def test_virhe_jattaa_vanhan_tiivistelman(self):
        [tunnus] = self.vanha()
        ennen = (self.tiiv / (tunnus + ".json")).read_bytes()
        t, ulos = self.uudelleen(Vaarennos("ei json " + KANARIA))
        self.assertEqual(t["epaonnistui"], 1)
        self.assertIn("vanha tiivistelma ennallaan", ulos)
        self.assertEqual((self.tiiv / (tunnus + ".json")).read_bytes(), ennen)
        self.assertNotIn(KANARIA, ulos + self.loki())

    def test_lukko_estaa_rinnakkaisen_ajon(self):
        import fcntl
        self.vanha()
        fd = os.open(self.a.polku("indeksi") / ty.LUKKO_TIEDOSTO, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            k = Vaarennos()
            with self.assertRaises(ty.TiivistaVirhe):
                self.uudelleen(k)
            self.assertEqual(k.syotteet, [])
        finally:
            os.close(fd)

    def test_virheellinen_tunnus_hylataan(self):
        for kid in ("../x", "20261129-100000-0A1B2C3D", ""):
            with self.assertRaises(ty.TiivistaVirhe):
                self.uudelleen(Vaarennos(), kid=kid)

    def test_cli_valitsin(self):
        self.vanha()
        k = Vaarennos(vastaus(aihekohta()))
        with redirect_stdout(io.StringIO()):
            rc = ty.main(["--juuri", str(self.juuri), "--uudelleen", KID], kysy=k, env={}, nyt=NYT)
        self.assertEqual(rc, 0)
        self.assertEqual(len(k.syotteet), 1)
        err = io.StringIO()
        with redirect_stderr(err):
            rc = ty.main(["--juuri", str(self.juuri), "--uudelleen", KID, "--kuiva"], kysy=k, env={}, nyt=NYT)
        self.assertEqual(rc, 1)
        with redirect_stderr(err):
            rc = ty.main(["--juuri", str(self.juuri), "--uudelleen", "x"], kysy=k, env={}, nyt=NYT)
        self.assertEqual(rc, 1)
        self.assertEqual(len(k.syotteet), 1)


if __name__ == "__main__":
    unittest.main()
