"""Verkkohaun turvaverkko: painike "Hae verkosta", kun Tony pyysi hakua eika malli kirjoittanut hakumerkintaa.

Lauseke tulee aina Tonylta (POST /api/haku/manuaalinen) ja kulkee saman vartijan ja jonon kautta kuin mallin
[[HAKU]]-merkinta. Vain keksittya dataa, ei verkkoa eika oikeita avaimia."""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from aivo import chat, hakukytkenta, salasana_apu, taustaajo, vartija
from aivo.test_keskustelulista import DOM_JS
from aivo.test_verkkohaku import API_AVAIN, LAUSEKE, VARTIJA_EI, VARTIJA_SUURI
from aivo.test_yksityinen_hyvaksynta import LOOP, SAL, TS, Pohja

PYYNTO = "Tee verkkohaku, mik\u00e4 on keksityn kirjaston Fooba viimeisin vakaa versio? Terveisin Keksi Henkil\u00f6"
KIELTAYTYY = "Minulla ei ole verkkoyhteytt\u00e4, joten en voi hakea."


class HakuPohja(Pohja):
    haku = True

    def setUp(self):
        super().setUp()
        self.srv.shutdown()
        self.srv.server_close()
        r = Path(self.tmp.name)
        self.jono = r / "tyot"
        self.vartija_vastaus = VARTIJA_EI
        self.vartijalle = []
        lisa = {"haku_jono": str(self.jono)} if self.haku else {}
        self.tila = chat.Tila(salasana_apu.tiiviste(SAL), str(r / "kirjasto"), str(r / "data"), [TS],
                              kysy=lambda m, h: "ok", julkaise=lambda *a: "ei-gitissa",
                              yks_data=str(r / "yks" / "chat"), yks_muisti=str(r / "yks" / "muisti"),
                              ydinohjeet=str(self.ydin), ehdotukset=str(r / "yks" / "ehd"),
                              kysy_yks=lambda muisti, historia, ohjeet: self.vastaus,
                              vartija_kysy=self._vartija, **lisa)
        self.srv = chat.kaynnista(LOOP, 0, self.tila)
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.ev = self.kirjaudu()

    def _vartija(self, viestit):
        self.vartijalle.append(json.dumps(viestit, ensure_ascii=False))
        return self.vartija_vastaus

    def tyot(self):
        return sorted(self.jono.glob("*.json")) if self.jono.exists() else []

    def viesti(self, kid, teksti=PYYNTO):
        s, d = self.pyynto("POST", "/api/viesti", {"keskustelu": kid, "teksti": teksti})
        self.assertEqual(s, 200, d)
        return d

    def manuaalinen(self, kid, lauseke):
        return self.pyynto("POST", "/api/haku/manuaalinen", {"keskustelu": kid, "lauseke": lauseke})


class TunnistusTesti(unittest.TestCase):
    def test_pyynnot_tunnistetaan(self):
        for t in ("tee verkkohaku: mik\u00e4 on uusin versio", "Hae verkosta uusin versio", "hae netist\u00e4 ohje",
                  "googlaa t\u00e4m\u00e4", "etsi tieto internetist\u00e4", "Voitko tehd\u00e4 verkkohaun?",
                  "please search the web", "tee nettihaku"):
            self.assertTrue(hakukytkenta.pyytaa_hakua(t), t)

    def test_tavallinen_viesti_ei_ole_pyynto(self):
        for t in ("mik\u00e4 on uusin versio?", "hae muistista eilinen", "Hae silti (0123abcd)", "", None, 5):
            self.assertFalse(hakukytkenta.pyytaa_hakua(t), t)


class PainikeTesti(HakuPohja):
    def test_painike_kun_pyyntoon_ei_haettu(self):
        kid = self.uusi()
        self.vastaus = KIELTAYTYY
        d = self.viesti(kid)
        self.assertIs(d["hae_verkosta"], True)
        self.assertNotIn("haku", d)
        self.assertEqual(self.tyot(), [])                    # painike ei kaynnista mitaan
        self.assertEqual(self.vartijalle, [])                # eika Tonyn viesti mene vartijalle lausekkeena

    def test_ei_painiketta_kun_malli_haki(self):
        kid = self.uusi()
        self.vastaus = "Haen.\n[[HAKU: %s]]" % LAUSEKE
        d = self.viesti(kid)
        self.assertEqual(d["haku"]["tulos"], "turvallinen")
        self.assertNotIn("hae_verkosta", d)

    def test_ei_painiketta_kun_malli_yritti_mutta_vartija_esti(self):
        kid = self.uusi()
        self.vastaus = "[[HAKU: token %s]]" % API_AVAIN
        d = self.viesti(kid)
        self.assertEqual(d["haku"]["tulos"], "esta")
        self.assertNotIn("hae_verkosta", d)

    def test_ei_painiketta_ilman_pyyntoa(self):
        kid = self.uusi()
        self.vastaus = "Vastaus muistista."
        self.assertNotIn("hae_verkosta", self.viesti(kid, "Mik\u00e4 on keksityn kirjaston versio?"))

    def test_jaljitelma_ilman_hakua_saa_painikkeen(self):
        kid = self.uusi()
        self.vastaus = "[Haku: \u201dfooba version\u201d. Verkkohaku on k\u00e4ynnistetty.]"
        d = self.viesti(kid)
        self.assertIs(d["hae_verkosta"], True)
        self.assertEqual(self.tyot(), [])

    def test_tyokalutilassa_ei_painiketta(self):
        kid = self.uusi("tyokalu")
        d = self.viesti(kid)
        self.assertNotIn("hae_verkosta", d)
        s, e = self.manuaalinen(kid, LAUSEKE)
        self.assertEqual(s, 400, e)
        self.assertEqual(self.tyot(), [])


class ManuaalinenTesti(HakuPohja):
    def test_turvallinen_lauseke_jonoon_tonyn_vahvistuksella(self):
        kid = self.uusi()
        self.vastaus = KIELTAYTYY
        self.viesti(kid)
        s, d = self.manuaalinen(kid, "  " + LAUSEKE + " ")
        self.assertEqual(s, 200, d)
        self.assertEqual(d["vastaus"], "[Haku Tonyn vahvistuksella: \u201d%s\u201d. %s]"
                         % (LAUSEKE, taustaajo.HAKU_TULOSSA_TEKSTI))
        self.assertEqual(d["haku"]["tulos"], "turvallinen")
        tyot = self.tyot()
        self.assertEqual(len(tyot), 1)
        tyo = taustaajo.lue_tyo(tyot[0])
        self.assertEqual((tyo["tyyppi"], tyo["tehtava"], tyo["keskustelu"]), ("haku", LAUSEKE, kid))
        self.assertEqual(tyo["vartija"]["tony"], True)
        self.assertEqual(len(self.vartijalle), 1)                       # lauseke kulki vartijamallin kautta
        self.assertIn(LAUSEKE, self.vartijalle[0])
        historia = self.tila.yks.lue(kid)
        self.assertEqual((historia[-1]["rooli"], historia[-1]["teksti"]), ("aivo", d["vastaus"]))
        self.assertEqual(d["vastaus_indeksi"], len(historia) - 1)

    def test_tonyn_raakaa_viestia_ei_kayteta_lausekkeena(self):
        kid = self.uusi()
        self.vastaus = KIELTAYTYY
        self.viesti(kid)
        self.manuaalinen(kid, LAUSEKE)
        tyo = taustaajo.lue_tyo(self.tyot()[0])
        self.assertEqual(tyo["tehtava"], LAUSEKE)
        self.assertNotIn("Keksi Henkil\u00f6", json.dumps(tyo, ensure_ascii=False))
        for v in self.vartijalle:
            self.assertNotIn("Keksi Henkil\u00f6", v)

    def test_estetty_lauseke_ei_jonoon_eika_tallennu(self):
        kid = self.uusi()
        s, d = self.manuaalinen(kid, "token " + API_AVAIN)
        self.assertEqual(s, 200, d)
        self.assertEqual(d["haku"]["tulos"], "esta")
        self.assertIn("vartija esti", d["vastaus"])
        self.assertEqual(self.tyot(), [])
        self.assertEqual(self.vartijalle, [])
        self.assertNotIn(API_AVAIN, json.dumps(d))
        self.assertNotIn(API_AVAIN, json.dumps(self.tila.yks.lue(kid)))

    def test_kysy_vaatii_viela_hae_silti(self):
        kid = self.uusi()
        self.vartija_vastaus = VARTIJA_SUURI
        s, d = self.manuaalinen(kid, LAUSEKE)
        self.assertEqual(d["haku"]["tulos"], "kysy")
        sha8 = vartija.yksityinen.sha(LAUSEKE)[:8]
        self.assertEqual(d["valinnat"], ["Hae silti (%s)" % sha8, "\u00c4l\u00e4 hae"])
        self.assertEqual(self.tyot(), [])
        d2 = self.viesti(kid, "Hae silti (%s)" % sha8)
        self.assertIn("Tonyn vahvistuksella", d2["vastaus"])
        self.assertEqual(len(self.tyot()), 1)

    def test_tyhja_tai_huono_lauseke(self):
        kid = self.uusi()
        for huono in ("", "   ", None, 5):
            self.assertEqual(self.manuaalinen(kid, huono)[0], 400, huono)
        s, d = self.manuaalinen(kid, "x" * 500)
        self.assertEqual((s, d["haku"]["tulos"]), (200, "virhe"))
        self.assertEqual(self.tyot(), [])

    def test_tuntematon_keskustelu(self):
        s, _ = self.manuaalinen("../ei", LAUSEKE)
        self.assertEqual(s, 400)
        self.assertEqual(self.tyot(), [])


class IlmanHakuaTesti(HakuPohja):
    haku = False

    def test_ei_painiketta_eika_manuaalista_hakua(self):
        kid = self.uusi()
        self.vastaus = KIELTAYTYY
        self.assertNotIn("hae_verkosta", self.viesti(kid))
        s, d = self.manuaalinen(kid, LAUSEKE)
        self.assertEqual(s, 400, d)
        self.assertFalse(self.jono.exists())


AJO_JS = r"""
const kaikki = e => [e].concat(...e.children.map(kaikki));
;(async () => {
  const odota = async ehto => { for (let i = 0; i < 200 && !ehto(); i++) await new Promise(f => setTimeout(f, 25)); };
  await odota(() => kid);
  await laheta(process.argv[4]);
  const painikkeet = kaikki(V).filter(e => e.className === 'haeverkosta');
  const tulos = {painikkeita: painikkeet.length};
  if (painikkeet.length) {
    const b = painikkeet[0];
    const g = b.parent.children[b.parent.children.indexOf(b) + 1];
    tulos.piilossa = g.hidden;
    b.onclick();
    tulos.nakyy = !g.hidden;
    const kentta = g.children.find(e => e.tag === 'input');
    tulos.kentta_alussa = kentta.value;
    kentta.value = process.argv[5];
    await g.children.find(e => e.tag === 'button').onclick();
    tulos.viimeinen = V.children[V.children.length - 1]._t;
    tulos.painike_poistui = !kaikki(V).some(e => e.className === 'haeverkosta');
  }
  console.log(JSON.stringify(tulos));
})().catch(e => { console.error(e && e.stack); process.exit(2); });
"""


@unittest.skipUnless(shutil.which("node"), "node puuttuu")
class SelainTesti(HakuPohja):
    """Sivun oma laheta()/haeVerkosta() Nodessa elavaa palvelinta vasten."""

    def aja(self, viesti, lauseke=LAUSEKE):
        h = chat.HTML
        skripti = h[h.index("<script>") + len("<script>"):h.index("</script>")]
        for k, v in (("{VIESTI_YLARAJA}", "8000"), ("{LUOVUTUS_YLARAJA}", "8000"), ("{KORJAUS_YLARAJA}", "800"),
                     ("{KORJAUSLUOKAT}", "[]")):
            skripti = skripti.replace(k, v)
        with tempfile.TemporaryDirectory() as hak:
            polku = os.path.join(hak, "sivu.js")
            with open(polku, "w", encoding="utf-8") as f:
                f.write(DOM_JS + skripti + AJO_JS)
            r = subprocess.run(["node", polku, "http://%s:%d" % (LOOP, self.srv.server_address[1]), self.ev,
                                viesti, lauseke],
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_painike_kentta_tyhja_ja_haku_jonoon(self):
        self.vastaus = KIELTAYTYY
        t = self.aja(PYYNTO)
        self.assertEqual(t["painikkeita"], 1)
        self.assertTrue(t["piilossa"])
        self.assertTrue(t["nakyy"])
        self.assertEqual(t["kentta_alussa"], "")                       # Tonyn viestia ei esitayteta
        self.assertTrue(t["painike_poistui"])
        self.assertTrue(t["viimeinen"].startswith("[Haku Tonyn vahvistuksella: \u201d%s\u201d" % LAUSEKE))
        tyot = self.tyot()
        self.assertEqual(len(tyot), 1)
        self.assertEqual(taustaajo.lue_tyo(tyot[0])["tehtava"], LAUSEKE)

    def test_ei_painiketta_ilman_pyyntoa(self):
        self.vastaus = "Vastaus muistista."
        self.assertEqual(self.aja("Mik\u00e4 on keksityn kirjaston versio?")["painikkeita"], 0)
        self.assertEqual(self.tyot(), [])


if __name__ == "__main__":
    unittest.main()
