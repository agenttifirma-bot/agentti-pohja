"""Keskustelun poisto listasta (POST /api/poista, A1154): keskustelu, sen tiivistelmat, indeksi- ja FTS-rivit seka
tiivistyksen yrityskerrat pois. Vain keksittya dataa, ei verkkoa (palvelin loopbackissa)."""
import contextlib
import fcntl
import http.client
import io
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from aivo import chat, haku, keskustelun_poisto, salasana_apu, tiivista_yksityinen, tiivistelma, yksityinen_alue
from aivo.test_chat import SAL, TS, ip

NYT = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
SANA = "kaktuspuutarha"        # keksitty hakusana, jonka pitaa kadota FTS-indeksista


def tee_tiivistelma(juuri, kid, lainaus):
    """Oikea tiivistelma (tiivistelma.tallenna tarkistaa lainauksen keskustelusta) alueelle juuri/{chat,tiivistelmat}."""
    viestit = tiivistelma.lue_keskustelu(juuri / "chat" / (kid + ".jsonl"))
    kohta = {"id": 1, "tyyppi": "fakta", "tony_sanoi": [lainaus], "tulkinta": "Keksitty tulkinta " + SANA,
             "viestit": [0], "tila": "ehdotus"}
    t = tiivista_yksityinen.rakenna(kid, 0, len(viestit) - 1, viestit, [kohta], NYT)
    return tiivistelma.tallenna(juuri / "tiivistelmat", t, viestit)


def paivita_indeksit(juuri):
    a = yksityinen_alue.yksityinen_alue(juuri)
    tiivista_yksityinen.paivita_indeksi(a, NYT)
    haku.rakenna(a)


def fts_tunnukset(juuri):
    db = sqlite3.connect(str(juuri / "indeksi" / haku.INDEKSI_NIMI))
    try:
        return {r[0] for r in db.execute("select tunnus from pala")}
    finally:
        db.close()


class Pohja(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = Path(self.tmp.name)
        self.yks, self.tyo = r / "yks", r / "tyo"
        for juuri in (self.yks, self.tyo):
            for k in ("chat", "tiivistelmat", "indeksi"):
                (juuri / k).mkdir(mode=0o700, parents=True)
            os.chmod(juuri, 0o700)
        (r / "kirjasto").mkdir()
        (self.yks / "muisti").mkdir(mode=0o700)
        self.tila = chat.Tila(salasana_apu.tiiviste(SAL), str(r / "kirjasto"), str(self.tyo / "chat"), [TS],
                              kysy=lambda muisti, historia: "Keksitty vastaus.", julkaise=lambda *a: "ei-gitissa",
                              tiivistelmat=str(self.tyo / "tiivistelmat"),
                              yks_data=str(self.yks / "chat"), yks_muisti=str(self.yks / "muisti"),
                              ydinohjeet=str(r / "ydin"), ehdotukset=str(r / "ehd"),
                              yks_tiivistelmat=str(self.yks / "tiivistelmat"),
                              kysy_yks=lambda muisti, historia, ohjeet: "Keksitty vastaus.")
        self.srv = chat.kaynnista(ip(127, 0, 0, 1), 0, self.tila)
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.ev = self.kirjaudu()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def kirjaudu(self):
        c = http.client.HTTPConnection(ip(127, 0, 0, 1), self.srv.server_address[1], timeout=10)
        c.request("POST", "/kirjaudu", body="salasana=" + SAL, headers={"Content-Type": "application/x-www-form-urlencoded"})
        r = c.getresponse()
        r.read()
        return r.getheader("Set-Cookie").split(";")[0]

    def api(self, polku, olio, ev=None, otsake=True):
        c = http.client.HTTPConnection(ip(127, 0, 0, 1), self.srv.server_address[1], timeout=10)
        h = {"Cookie": ev or self.ev, "Content-Type": "application/json"}
        if otsake:
            h["X-Aivo"] = "1"
        c.request("POST", polku, body=json.dumps(olio), headers=h)
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"{}")

    def uusi(self, tila, *viestit):
        _, d = self.api("/api/uusi", {"tila": tila})
        for t in viestit:
            s, _ = self.api("/api/viesti", {"keskustelu": d["id"], "teksti": t})
            self.assertEqual(s, 200)
        return d["id"]

    def poista(self, nykyinen, kid, vahvistus="kyll\u00e4", **kw):
        runko = {"keskustelu": nykyinen, "poista": kid}
        if vahvistus is not None:
            runko["vahvistus"] = vahvistus
        with contextlib.redirect_stderr(io.StringIO()) as loki:
            s, d = self.api("/api/poista", runko, **kw)
        return s, d, loki.getvalue()


class PoistoTesti(Pohja):
    def test_poisto_vie_keskustelun_tiivistelmat_indeksit_ja_tila_avaimet(self):
        kid = self.uusi("yksityinen", "Keksitty muistettava asia yksi")
        muu = self.uusi("yksityinen", "Toinen keksitty asia kaksi")
        nyt = self.uusi("yksityinen")
        t1 = tee_tiivistelma(self.yks, kid, "Keksitty muistettava asia yksi")
        t_muu = tee_tiivistelma(self.yks, muu, "Toinen keksitty asia kaksi")
        # toinen tiivistelma samasta keskustelusta (eri alue) Tonyn korjauksella: ei esta poistoa
        self.tila.yks.lisaa(kid, "tony", "Jatko keksitty")
        viestit = tiivistelma.lue_keskustelu(self.yks / "chat" / (kid + ".jsonl"))
        kohta = {"id": 1, "tyyppi": "ohje", "tony_sanoi": ["Jatko keksitty"], "tulkinta": "Keksitty " + SANA,
                 "viestit": [2], "tila": "ehdotus"}
        t2 = tiivistelma.tallenna(self.yks / "tiivistelmat",
                                  tiivista_yksityinen.rakenna(kid, 2, 2, viestit, [kohta], NYT), viestit)
        tiivistelma.korjaa(self.yks / "tiivistelmat", t2, 1, "Tonyn keksitty korjaus")
        paivita_indeksit(self.yks)
        tilatiedosto = self.yks / "indeksi" / "tiivista-tila.json"
        tilatiedosto.write_text(json.dumps({"versio": 1, "yritykset": {kid + ":0": 1, kid + ":4": 2, muu + ":0": 1},
                                            "paiva": "2026-11-30", "kutsuja": 3, "katto_kirjattu": ""}))
        (self.yks / "tiivistelmat" / tiivistelma.POISTETUT).write_text(
            json.dumps({"tunnus": kid + "-5-6", "keskustelu": kid, "alku": 5, "loppu": 6}) + "\n"
            + json.dumps({"tunnus": muu + "-5-6", "keskustelu": muu, "alku": 5, "loppu": 6}) + "\n")
        self.assertEqual(fts_tunnukset(self.yks), {t1, t2, t_muu})
        self.tila.yks.aseta_malli(kid, "keksitty/malli")
        self.assertTrue((self.yks / "chat" / (kid + ".meta.json")).exists())

        s, d, loki = self.poista(nyt, kid)
        self.assertEqual((s, d["tiivistelmia"], d["nykyinen"]), (200, 2, False))
        self.assertFalse((self.yks / "chat" / (kid + ".jsonl")).exists())
        self.assertFalse((self.yks / "chat" / (kid + ".meta.json")).exists())
        self.assertEqual(tiivistelma.luettele(self.yks / "tiivistelmat"), [t_muu])
        rivit = json.loads((self.yks / "indeksi" / "indeksi.json").read_text())["tiivistelmat"]
        self.assertEqual([r["tunnus"] for r in rivit], [t_muu])
        self.assertEqual(fts_tunnukset(self.yks), {t_muu})
        osumat = haku.hae(yksityinen_alue.yksityinen_alue(self.yks), "muistettava " + SANA)
        self.assertEqual([o["tunnus"] for o in osumat], [t_muu])   # vain toisen keskustelun tiivistelma loytyy
        tila = json.loads(tilatiedosto.read_text())
        self.assertEqual(tila["yritykset"], {muu + ":0": 1})
        self.assertEqual(tila["kutsuja"], 3)                      # paivalaskuri ennallaan
        poistetut = (self.yks / "tiivistelmat" / tiivistelma.POISTETUT).read_text()
        self.assertNotIn(kid, poistetut)
        self.assertIn(muu, poistetut)
        self.assertTrue((self.yks / "chat" / (muu + ".jsonl")).exists())
        # loki: vain maara, ei tunnistetta eika sisaltoa
        self.assertEqual(loki.strip(), "keskustelun poisto: 2 tiivistelmaa")
        # lista ei enaa nayta poistettua
        c = http.client.HTTPConnection(ip(127, 0, 0, 1), self.srv.server_address[1], timeout=10)
        c.request("GET", "/api/keskustelut?keskustelu=" + nyt, headers={"Cookie": self.ev, "X-Aivo": "1"})
        lista = json.loads(c.getresponse().read())["keskustelut"]
        self.assertEqual([k["id"] for k in lista], [muu])

    def test_puuttuva_tiivistelma_ja_indeksi_eivat_kaada(self):
        for tila in ("yksityinen", "tyokalu"):
            with self.subTest(tila=tila):
                kid = self.uusi(tila, "Keksitty ilman muistia")
                nyt = self.uusi(tila)
                s, d, loki = self.poista(nyt, kid)
                self.assertEqual((s, d["tiivistelmia"], d["tila"]), (200, 0, tila))
                juuri = self.yks if tila == "yksityinen" else self.tyo
                self.assertFalse((juuri / "chat" / (kid + ".jsonl")).exists())
                self.assertFalse(os.path.exists(juuri / "indeksi" / haku.INDEKSI_NIMI))   # puuttuvaa ei luoda

    def test_tyokalutilan_tiivistelmat_poistuvat_myos(self):
        kid = self.uusi("tyokalu", "Keksitty ty\u00f6kaluasia")
        nyt = self.uusi("tyokalu")
        t = tee_tiivistelma(self.tyo, kid, "Keksitty ty\u00f6kaluasia")
        paivita_indeksit(self.tyo)
        s, d, _ = self.poista(nyt, kid)
        self.assertEqual((s, d["tiivistelmia"]), (200, 1))
        self.assertEqual(tiivistelma.luettele(self.tyo / "tiivistelmat"), [])
        self.assertNotIn(t, fts_tunnukset(self.tyo))

    def test_tilaraja(self):
        yks = self.uusi("yksityinen", "Yksityinen keksitty salaisuus")
        tyo = self.uusi("tyokalu", "Ty\u00f6kalu keksitty")
        tee_tiivistelma(self.yks, yks, "Yksityinen keksitty salaisuus")
        s, d, _ = self.poista(tyo, yks)                           # tyokalutilasta yksityinen: kuin puuttuva
        self.assertEqual((s, d), (404, {"virhe": "ei loydy"}))
        s, d2, _ = self.poista(tyo, "20000101-000000-0123abcd")
        self.assertEqual((s, d2), (404, d))                       # sama vastaus kuin puuttuvalla
        s, _, _ = self.poista(yks, tyo)
        self.assertEqual(s, 404)
        self.assertTrue((self.yks / "chat" / (yks + ".jsonl")).exists())
        self.assertTrue((self.tyo / "chat" / (tyo + ".jsonl")).exists())
        self.assertEqual(len(tiivistelma.luettele(self.yks / "tiivistelmat")), 1)

    def test_tila_ei_tule_pyynnosta(self):
        yks = self.uusi("yksityinen", "Yksityinen keksitty")
        tyo = self.uusi("tyokalu", "Ty\u00f6kalu keksitty")
        s, _ = self.api("/api/poista", {"keskustelu": tyo, "poista": yks, "vahvistus": "kyll\u00e4",
                                         "tila": "yksityinen"})
        self.assertEqual(s, 404)
        self.assertTrue((self.yks / "chat" / (yks + ".jsonl")).exists())

    def test_virheellinen_tunniste_hylataan(self):
        nyt = self.uusi("yksityinen", "Keksitty")
        for huono in ("../tyo/chat/x", "20261130-073500-zzzzzzzz", "", None, 5, "20261130-073500-0123abcd.jsonl"):
            with self.subTest(huono=huono):
                s, _, _ = self.poista(nyt, huono)
                self.assertEqual(s, 400)
                s, _, _ = self.poista(huono, nyt)
                self.assertEqual(s, 400)
        self.assertTrue((self.yks / "chat" / (nyt + ".jsonl")).exists())

    def test_vahvistus_vaaditaan(self):
        kid = self.uusi("yksityinen", "Keksitty")
        nyt = self.uusi("yksityinen")
        for v in (None, "", "kylla", "ei", True):
            with self.subTest(v=v):
                s, d, _ = self.poista(nyt, kid, vahvistus=v)
                self.assertEqual(s, 400)
        self.assertTrue((self.yks / "chat" / (kid + ".jsonl")).exists())

    def test_kirjautuminen_ja_otsake_vaaditaan(self):
        kid = self.uusi("yksityinen", "Keksitty")
        nyt = self.uusi("yksityinen")
        s, _, _ = self.poista(nyt, kid, ev="aivo=vaara")
        self.assertEqual(s, 401)
        s, _, _ = self.poista(nyt, kid, otsake=False)
        self.assertEqual(s, 403)
        self.assertTrue((self.yks / "chat" / (kid + ".jsonl")).exists())

    def test_nykyisen_poisto_kerrotaan(self):
        kid = self.uusi("yksityinen", "Keksitty nykyinen")
        s, d, _ = self.poista(kid, kid)
        self.assertEqual((s, d["nykyinen"]), (200, True))
        self.assertFalse((self.yks / "chat" / (kid + ".jsonl")).exists())

    def test_kaynnissa_oleva_tiivistys_estaa_eika_mitaan_poisteta(self):
        kid = self.uusi("yksityinen", "Keksitty lukittu")
        nyt = self.uusi("yksityinen")
        tee_tiivistelma(self.yks, kid, "Keksitty lukittu")
        fd = os.open(self.yks / "indeksi" / "tiivista.lukko", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with mock.patch.object(keskustelun_poisto, "LUKKO_ODOTUS_S", 0.0):
                s, d, _ = self.poista(nyt, kid)
        finally:
            os.close(fd)
        self.assertEqual(s, 409)
        self.assertTrue((self.yks / "chat" / (kid + ".jsonl")).exists())
        self.assertEqual(len(tiivistelma.luettele(self.yks / "tiivistelmat")), 1)
        s, _, _ = self.poista(nyt, kid)                           # lukko vapaa: onnistuu
        self.assertEqual(s, 200)

    def test_puuttuva_indeksikansio_antaa_virheen_eika_poista_mitaan(self):
        kid = self.uusi("yksityinen", "Keksitty indeksiton asia")
        nyt = self.uusi("yksityinen")
        tee_tiivistelma(self.yks, kid, "Keksitty indeksiton asia")
        shutil.rmtree(self.yks / "indeksi")
        s, d, loki = self.poista(nyt, kid)
        self.assertEqual((s, d), (500, {"virhe": "poisto ep\u00e4onnistui (PoistoVirhe)"}))
        self.assertIn("keskustelun poisto epaonnistui (PoistoVirhe)", loki)
        self.assertNotIn(kid, loki)
        self.assertTrue((self.yks / "chat" / (kid + ".jsonl")).exists())
        self.assertEqual(len(tiivistelma.luettele(self.yks / "tiivistelmat")), 1)


class SivuTesti(unittest.TestCase):
    def test_sivulla_poistopainike_vahvistus_ja_kapea_naytto(self):
        html = chat.sivu_html("loopback")
        self.assertIn("/api/poista", html)
        self.assertIn("Poista keskustelu ja sen muisti pysyv\u00e4sti?", html)
        self.assertIn("#lista .rivi{display:flex", html)
        self.assertIn("min-width:0", html)                        # pitka rivi rivittyy kapealla naytolla


# Sivun oma skripti Nodessa (DOM-korvike test_keskustelulista.py:sta): confirm=false ei laheta mitaan,
# confirm=true poistaa ja nykyisen poisto aloittaa uuden keskustelun.
AJO_JS = r"""
;(async () => {
  const odota = async ehto => { for (let i = 0; i < 200 && !ehto(); i++) await new Promise(f => setTimeout(f, 25)); };
  await odota(() => kid);
  const alku = kid;
  await laheta('Keksitty nykyinen aihe');
  document.getElementById('lista').hidden = true;
  await keskustelut();
  const L = document.getElementById('lista');
  const rivit = L.children.map(r => [r.className, r.children.map(c => c.className + ':' + c.textContent)]);
  const kysymykset = [];
  globalThis.confirm = t => { kysymykset.push(t); return false; };
  const muu = L.children.find(r => r.children[0].className !== 'nyt');
  await poistaKeskustelu(MUU, muu, muu.children[1]);
  const peruttu = L.children.length;
  globalThis.confirm = t => { kysymykset.push(t); return true; };
  await poistaKeskustelu(MUU, muu, muu.children[1]);
  const muunJalkeen = L.children.length;
  const nykyinen = L.children[0];
  await poistaKeskustelu(alku, nykyinen, nykyinen.children[1]);
  await odota(() => kid !== alku);
  console.log(JSON.stringify({alku, kid, rivit, kysymykset, peruttu, muunJalkeen, viestit: V.children.length}));
})().catch(e => { console.error(e && e.stack); process.exit(2); });
"""


@unittest.skipUnless(shutil.which("node"), "node puuttuu")
class SelainPoistoTesti(Pohja):
    def test_vahvistus_poisto_ja_nykyisen_poisto_aloittaa_uuden(self):
        from aivo.test_keskustelulista import DOM_JS
        muu = self.uusi("yksityinen", "Keksitty vanha aihe")
        tee_tiivistelma(self.yks, muu, "Keksitty vanha aihe")
        h = chat.HTML
        skripti = h[h.index("<script>") + len("<script>"):h.index("</script>")]
        for k, v in (("{VIESTI_YLARAJA}", "8000"), ("{LUOVUTUS_YLARAJA}", "8000"), ("{KORJAUS_YLARAJA}", "800"),
                     ("{KORJAUSLUOKAT}", "[]")):
            skripti = skripti.replace(k, v)
        with tempfile.TemporaryDirectory() as hak:
            polku = os.path.join(hak, "sivu.js")
            with open(polku, "w", encoding="utf-8") as f:
                f.write(DOM_JS + skripti + "\nconst MUU = %s;\n" % json.dumps(muu) + AJO_JS)
            r = subprocess.run(["node", polku, "http://%s:%d" % (ip(127, 0, 0, 1), self.srv.server_address[1]), self.ev],
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        tulos = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(len(tulos["rivit"]), 2)
        self.assertTrue(all(c == "rivi" and osat[1] == "poista:Poista" for c, osat in tulos["rivit"]))
        self.assertEqual(tulos["kysymykset"], ["Poista keskustelu ja sen muisti pysyv\u00e4sti?"] * 3)
        self.assertEqual((tulos["peruttu"], tulos["muunJalkeen"]), (2, 1))   # peruttu ei poistanut
        self.assertFalse((self.yks / "chat" / (muu + ".jsonl")).exists())
        self.assertEqual(tiivistelma.luettele(self.yks / "tiivistelmat"), [])
        self.assertFalse((self.yks / "chat" / (tulos["alku"] + ".jsonl")).exists())
        self.assertNotEqual(tulos["kid"], tulos["alku"])                  # uusi keskustelu aloitettiin
        self.assertTrue((self.yks / "chat" / (tulos["kid"] + ".jsonl")).exists())
        self.assertEqual(tulos["viestit"], 0)


class YksikkoTesti(unittest.TestCase):
    def test_tiivistelmakansio_ei_arvaa(self):
        self.assertEqual(keskustelun_poisto.tiivistelmakansio("/x/data"), None)
        self.assertEqual(keskustelun_poisto.tiivistelmakansio("/x/chat"), Path("/x/tiivistelmat"))
        self.assertEqual(keskustelun_poisto.tiivistelmakansio("/x/chat", "/y/t"), Path("/y/t"))

    def test_rikkinainen_poistettujen_rivi_sailyy(self):
        with tempfile.TemporaryDirectory() as d:
            juuri = Path(d)
            for k in ("chat", "tiivistelmat", "indeksi"):
                (juuri / k).mkdir(mode=0o700)
            ks = chat.Keskustelut(juuri / "chat")
            kid = ks.uusi()
            loki = juuri / "tiivistelmat" / tiivistelma.POISTETUT
            loki.write_text("{rikki\n" + json.dumps({"tunnus": kid + "-0-1"}) + "\n")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(keskustelun_poisto.poista(ks, kid), 0)
            self.assertEqual(loki.read_text(), "{rikki\n")
            self.assertFalse((juuri / "chat" / (kid + ".jsonl")).exists())


class OsittaispoistoTesti(unittest.TestCase):
    """Tarkastajan loydos (#511, 2d5d3aa): jos tiivistelmakansio on olemassa mutta indeksikansiota ei loydy
    turvallisesti, poisto ei saa poistaa tiivistelmia eika keskustelua (fail-closed)."""

    def valmistele(self, tiiv_nimi="tiivistelmat"):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        juuri = Path(self.d.name) / "alue"
        for k in ("chat", tiiv_nimi, "indeksi"):
            (juuri / k).mkdir(mode=0o700, parents=True)
        os.chmod(juuri, 0o700)
        ks = chat.Keskustelut(juuri / "chat")
        kid = ks.uusi()
        ks.lisaa(kid, "tony", "Keksitty osittaispoistoasia")
        viestit = tiivistelma.lue_keskustelu(juuri / "chat" / (kid + ".jsonl"))
        kohta = {"id": 1, "tyyppi": "fakta", "tony_sanoi": ["Keksitty osittaispoistoasia"],
                 "tulkinta": "Keksitty " + SANA, "viestit": [0], "tila": "ehdotus"}
        tiivistelma.tallenna(juuri / tiiv_nimi, tiivista_yksityinen.rakenna(kid, 0, 0, viestit, [kohta], NYT), viestit)
        return juuri, ks, kid

    def assertMitaanEiPoistettu(self, juuri, ks, kid, tiiv_nimi="tiivistelmat"):
        self.assertTrue((juuri / "chat" / (kid + ".jsonl")).exists())
        self.assertEqual(len(tiivistelma.luettele(juuri / tiiv_nimi)), 1)

    def test_indeksikansio_puuttuu(self):
        juuri, ks, kid = self.valmistele()
        os.rmdir(juuri / "indeksi")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(keskustelun_poisto.PoistoVirhe):
                keskustelun_poisto.poista(ks, kid)
        self.assertMitaanEiPoistettu(juuri, ks, kid)

    def test_indeksi_on_linkki(self):
        juuri, ks, kid = self.valmistele()
        muualla = Path(self.d.name) / "muualla"
        os.rename(juuri / "indeksi", muualla)
        os.symlink(muualla, juuri / "indeksi")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(keskustelun_poisto.PoistoVirhe):
                keskustelun_poisto.poista(ks, kid)
        self.assertMitaanEiPoistettu(juuri, ks, kid)

    def test_tiivistelmakansio_nimetty_toisin(self):
        juuri, ks, kid = self.valmistele("muistot")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(keskustelun_poisto.PoistoVirhe):
                keskustelun_poisto.poista(ks, kid, str(juuri / "muistot"))
        self.assertMitaanEiPoistettu(juuri, ks, kid, "muistot")

    def test_tiivistelmakansio_puuttuu_kokonaan_keskustelu_poistuu(self):
        juuri, ks, kid = self.valmistele()
        shutil.rmtree(juuri / "tiivistelmat")
        shutil.rmtree(juuri / "indeksi")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(keskustelun_poisto.poista(ks, kid), 0)
        self.assertFalse((juuri / "chat" / (kid + ".jsonl")).exists())
        self.assertFalse(os.path.lexists(juuri / "indeksi"))      # puuttuvaa ei luoda

    def test_tiivistelmakansio_linkki_hylataan_ennen_poistoa(self):
        juuri, ks, kid = self.valmistele()
        muualla = Path(self.d.name) / "tiiv-muualla"
        os.rename(juuri / "tiivistelmat", muualla)
        os.symlink(muualla, juuri / "tiivistelmat")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(keskustelun_poisto.PoistoVirhe):
                keskustelun_poisto.poista(ks, kid)
        self.assertTrue((juuri / "chat" / (kid + ".jsonl")).exists())
        self.assertEqual(len(tiivistelma.luettele(muualla)), 1)


class RakennusTesti(unittest.TestCase):
    """Loydos L3: poiston uudelleenrakennus (Alue('poisto', ...)) tuottaa saman FTS-sisallon kuin tiivistysajon
    alueen oma maarittely (yksityinen_alue / tyokalualue)."""

    def test_poiston_rakennus_vastaa_tiivistysajon_rakennusta(self):
        from aivo import tyokalualue
        for nimi, tee_alue in (("yksityinen", yksityinen_alue.yksityinen_alue), ("tyokalu", tyokalualue.tyokalualue)):
            with self.subTest(alue=nimi), tempfile.TemporaryDirectory() as d:
                juuri = Path(d) / "alue"
                a = tee_alue(juuri)
                a.valmista()
                ks = chat.Keskustelut(juuri / "chat")
                kid = ks.uusi()
                ks.lisaa(kid, "tony", "Keksitty rakennusasia")
                tee_tiivistelma(juuri, kid, "Keksitty rakennusasia")

                def sisalto():
                    db = sqlite3.connect(str(juuri / "indeksi" / haku.INDEKSI_NIMI))
                    try:
                        return sorted(db.execute("select teksti, tunnus, nro from pala"))
                    finally:
                        db.close()
                haku.rakenna(a)
                odotettu = sisalto()
                self.assertTrue(odotettu)
                keskustelun_poisto._rakenna_haku(juuri / "tiivistelmat", juuri / "indeksi")
                self.assertEqual(sisalto(), odotettu)


if __name__ == "__main__":
    unittest.main()
