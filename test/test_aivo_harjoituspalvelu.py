"""Testit systemd/aivo-harjoitus.service.mall: valitsimet oikealla ajurilla, suojarivit ja rajat samat kuin
agenttipalvelulla, ei hakua eika automaattista kaynnistysta. Ei verkkoa (vain 127.0.0.1), ei mallia, ei avaimia."""
import contextlib
import functools
import io
import json
import os
import re
import shlex
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

JUURI = Path(__file__).resolve().parent.parent
LINUX = sys.platform.startswith("linux")
if LINUX:
    from aivo import agentti_ajuri as aj

MALLI = (JUURI / "systemd" / "aivo-harjoitus.service.mall").read_text(encoding="ascii")
VERTAILU = (JUURI / "systemd" / "aivo-agentit.service.mall").read_text(encoding="ascii")
OHJE = (JUURI / "docs" / "aivo-harjoitus.md").read_text(encoding="utf-8")
YHTEISET = (JUURI / "isanta" / "aivo-harjoitus" / "yhteiset.sh").read_text(encoding="utf-8")
KANSIO = "/var/lib/aivo-agentit"
PERUS = KANSIO + "/harjoitus"
PAIKKA = "http://AJO_IP:VALITTAJA_PORTTI"
# Vain nama [Service]-avaimet saavat erota agenttipalvelusta.
EROT = {"ExecStart", "Restart", "RestartSec", "ReadWritePaths"}
YKSITYISET = {"-/var/lib/aivo-yksityinen", "-/var/lib/aivo", "-/var/lib/aivo-tyokalu"}


def jasenna(teksti):
    """{osio: {avain: [arvot jarjestyksessa]}}. Kommentit ja tyhjat rivit ohitetaan."""
    osiot, nyt = {}, None
    for rivi in teksti.splitlines():
        rivi = rivi.strip()
        if not rivi or rivi[0] in "#;":
            continue
        m = re.fullmatch(r"\[(\w+)\]", rivi)
        if m:
            nyt = osiot.setdefault(m.group(1), {})
            continue
        avain, arvo = rivi.split("=", 1)
        nyt.setdefault(avain, []).append(arvo)
    return osiot


def komento(teksti):
    """ExecStart-rivin valitsimet moduulin nimen jalkeen."""
    argv = shlex.split(jasenna(teksti)["Service"]["ExecStart"][0])
    if argv[:3] != ["/usr/bin/python3", "-m", "aivo.agentti_ajuri"]:
        raise ValueError("ExecStart")
    return argv[3:]


def aja_main(argv, **korvaa):
    """Ajurin oikea main(). Palauttaa (koodi, tuloste); argparsen hylkays antaa koodin 2."""
    ulos = io.StringIO()
    with contextlib.ExitStack() as p:
        p.enter_context(mock.patch.dict(os.environ))
        os.environ.pop("AIVO_HAKU_OSOITE", None)
        for nimi, arvo in korvaa.items():
            p.enter_context(mock.patch.object(aj, nimi, arvo))
        p.enter_context(contextlib.redirect_stdout(ulos))
        p.enter_context(contextlib.redirect_stderr(ulos))
        try:
            koodi = aj.main(argv)
        except SystemExit as e:
            koodi = e.code
    return koodi, ulos.getvalue()


def virheet(teksti):
    """Mallin virheet listana (tyhja = kunnossa)."""
    v = []
    osiot = jasenna(teksti)
    s, vs = osiot["Service"], jasenna(VERTAILU)["Service"]
    if set(osiot) != {"Unit", "Service"}:
        v.append("osiot")
    for avain in sorted((set(s) | set(vs)) - EROT):
        if s.get(avain) != vs.get(avain):
            v.append("eri kuin agenttipalvelu: " + avain)
    if s.get("Restart") != ["no"] or "RestartSec" in s:
        v.append("Restart")
    if s.get("ReadWritePaths") != [PERUS]:
        v.append("ReadWritePaths")
    if not YKSITYISET <= set(" ".join(s.get("InaccessiblePaths", [])).split()):
        v.append("InaccessiblePaths")
    if re.search(r"haku-osoite|AIVO_HAKU", teksti):
        v.append("haku")
    if len(s.get("ExecStart", [])) != 1:
        return v + ["ExecStart"]
    palvelu = mock.Mock(return_value=0)
    koodi, _ = aja_main(komento(teksti.replace(PAIKKA, "http://127.0.0.1:8895")), palvelu=palvelu)
    if koodi != 0 or palvelu.call_count != 1:
        return v + ["valitsimet"]
    (perus, roolit), kw = palvelu.call_args
    try:
        aj.malli.tarkista_roolit(roolit)
        ajo = aj.tarkista_ajoasetus(kw["ajo"], kw["profiili"], kw["haku_osoite"])
    except aj.malli.AgenttiVirhe:
        return v + ["ajoasetus"]
    if perus != PERUS:
        v.append("perus")
    if kw["haku_osoite"]:
        v.append("haku kaytossa")
    if ajo != {"osoite": "http://127.0.0.1:8895", "tunnus": KANSIO + "/komento-avain",
               "nollaus": KANSIO + "/ajoverkko/nollaustunniste", "kaytetyt": PERUS + "/kaytetyt-nollaukset",
               "kohde": "juice-shop"}:
        v.append("ajovalitsimet")
    return v


@unittest.skipUnless(LINUX, "ajuri ja systemd: vain Linux")
class MalliTesti(unittest.TestCase):
    def test_malli_kunnossa(self):
        self.assertEqual(virheet(MALLI), [])

    def test_rikottu_malli_huomataan(self):
        """Jokainen rikkominen antaa nimetyn virheen, joten tarkistus ei ole tyhja."""
        for vanha, uusi, odotettu in (
                ("--profiili harjoitus ", "", "ajoasetus"),
                ("--profiili harjoitus", "--profiili muu", "valitsimet"),
                ("--ajo-kohde juice-shop", "", "ajoasetus"),
                ("--ajo-kohde", "--ajo-kohdde", "valitsimet"),
                ("--perus /var/lib/aivo-agentit/harjoitus", "--perus /var/lib/aivo-agentit", "perus"),
                (KANSIO + "/komento-avain", KANSIO + "/openrouter-avain", "ajovalitsimet"),
                ("--ajo-kohde juice-shop", "--ajo-kohde juice-shop --haku-osoite http://127.0.0.1:1", "haku"),
                ("UMask=0077", "UMask=0077\nEnvironment=AIVO_HAKU_OSOITE=http://127.0.0.1:1", "haku"),
                ("NoNewPrivileges=yes\n", "", "eri kuin agenttipalvelu: NoNewPrivileges"),
                ("User=aivo-agentti", "User=root", "eri kuin agenttipalvelu: User"),
                ("MemoryMax=512M", "MemoryMax=2G", "eri kuin agenttipalvelu: MemoryMax"),
                ("CPUQuota=50%", "CPUQuota=100%", "eri kuin agenttipalvelu: CPUQuota"),
                ("TasksMax=32\n", "", "eri kuin agenttipalvelu: TasksMax"),
                (" /var/lib/claude-jono/openrouter-katto.jsonl", "", "eri kuin agenttipalvelu: BindPaths"),
                ("-/var/lib/aivo-yksityinen ", "", "InaccessiblePaths"),
                ("ReadWritePaths=" + PERUS, "ReadWritePaths=/var/lib", "ReadWritePaths"),
                ("Restart=no", "Restart=on-failure", "Restart"),
                ("TasksMax=32", "TasksMax=32\n[Install]\nWantedBy=multi-user.target", "osiot")):
            with self.subTest(uusi=uusi, vanha=vanha):
                self.assertIn(vanha, MALLI)
                self.assertIn(odotettu, virheet(MALLI.replace(vanha, uusi)))

    def test_osoite_on_paikanpitaja_ja_estaa_kaynnistyksen(self):
        self.assertEqual(MALLI.count(PAIKKA), 1)
        self.assertIsNone(re.search(r"\d+\.\d+\.\d+\.\d+", MALLI))
        koodi, ulos = aja_main(komento(MALLI))
        self.assertEqual((koodi, ulos), (2, "aivo-agentit: asetusvirhe: --ajo-osoite ei kelpaa\n"))

    def test_polut_samat_kuin_muualla(self):
        self.assertIn("TUNNISTE_122:-" + KANSIO + "/ajoverkko/nollaustunniste}", YHTEISET)
        self.assertEqual(aj.malli.OLETUS_AVAIN, KANSIO + "/openrouter-avain")   # ei riipu --perus-valitsimesta
        for polku in (KANSIO + "/komento-avain", KANSIO + "/openrouter-avain", PERUS):
            self.assertIn(polku, OHJE)


@unittest.skipUnless(LINUX, "ajuri ja systemd: vain Linux")
class KaynnistysTesti(unittest.TestCase):
    """Mallin komento main():n kautta: oikea jono, aliprosessi ja tulos valiaikaisessa kansiossa. Valittajan portti on
    kiinni, joten istunnon aloitus kaatuu ennen mallikutsua eika avainta tai mallia tarvita."""

    def test_ajo_valiaikaisessa_kansiossa(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        perus = os.path.join(t.name, "harjoitus")
        os.mkdir(perus)
        os.chown(perus, -1, os.getegid())
        os.chmod(perus, 0o750)
        for nimi, tila in ((aj.JONO, 0o2770), (aj.TULOKSET, 0o2750), (aj.TYO, 0o700), (aj.KASITELLYT, 0o700)):
            p = os.path.join(perus, nimi)
            os.mkdir(p)
            os.chown(p, -1, os.getegid())
            os.chmod(p, tila)
        tunnus = os.path.join(t.name, "komento-avain")
        with open(os.open(tunnus, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
            f.write("testi-" * 8)
        with open(os.path.join(perus, aj.JONO, "0123456789ab.json"), "w") as f:
            json.dump({"versio": 1, "teksti": "testi"}, f)
        varattu = socket.socket()           # sidottu mutta ei kuuntele: yhteys hylataan
        self.addCleanup(varattu.close)
        varattu.bind(("127.0.0.1", 0))
        teksti = (MALLI.replace(PAIKKA, "http://127.0.0.1:%d" % varattu.getsockname()[1])
                  .replace(PERUS, perus).replace(KANSIO, t.name))
        rajattu = functools.partial(aj.palvelu, kierroksia=1, odotus_s=0)
        # kulukirjanpidon omistajatarkistus vaatii toisen kayttajan tiedostot: vain se korvataan
        koodi, ulos = aja_main(komento(teksti), palvelu=rajattu, tarkista_kulukirjanpito=lambda tila=None: [])
        self.assertEqual(koodi, 0, ulos)
        with open(os.path.join(perus, aj.TULOKSET, "0123456789ab.json"), encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual((d["tila"], d["syy"], d["kutsuja"]),
                         ("virhe", "komentoistunto: yhteysvirhe (URLError)", 0))
        self.assertEqual(d["rajat"], aj.malli.PROFIILIT["harjoitus"])
        self.assertFalse(os.path.exists(os.path.join(perus, "kaytetyt-nollaukset")))   # tunnistetta ei kulunut


if __name__ == "__main__":
    unittest.main()
