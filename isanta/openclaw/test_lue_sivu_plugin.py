"""lue-sivu-lisaosan testit: Node-testit (jos node >= 20 on asennettu) ja tiedostojen rakenne. Ei OpenClaw'ta, ei verkkoa."""
import json
import os
import re
import shutil
import subprocess
import unittest

KANSIO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lue-sivu-plugin")


def lue(nimi):
    with open(os.path.join(KANSIO, nimi), encoding="utf-8") as f:
        return f.read()


def node_versio():
    if not shutil.which("node"):
        return 0
    v = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=20).stdout
    m = re.match(r"v(\d+)\.", v)
    return int(m.group(1)) if m else 0


class LueSivuPlugin(unittest.TestCase):
    @unittest.skipIf(node_versio() < 20, "node >= 20 puuttuu")
    def test_node_testit(self):
        r = subprocess.run(["node", "--test", "ydin.test.js"], cwd=KANSIO, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:])

    def test_manifesti_vastaa_koodia(self):
        m, p = json.loads(lue("openclaw.plugin.json")), json.loads(lue("package.json"))
        self.assertEqual(m["contracts"]["tools"], ["lue_sivu"])
        self.assertTrue(m["toolMetadata"]["lue_sivu"]["optional"])
        self.assertEqual(p["openclaw"]["extensions"], ["./index.js"])
        self.assertIn('id: "%s"' % m["id"], lue("index.js"))
        for avain in ("dependencies", "devDependencies", "scripts"):  # ei asennusvaihetta eika riippuvuuksia
            self.assertNotIn(avain, p)

    def test_ainoa_yhteys_on_sovitin(self):
        koodi = lue("ydin.js") + lue("index.js")
        self.assertEqual(koodi.count("http.request("), 1)
        for kielletty in ("fetch(", "node:https", "node:net", "node:tls", "child_process", "node:fs", "process.env"):
            self.assertNotIn(kielletty, koodi)
        self.assertIn('SOVITIN_IP = "127.0.0.1"', koodi)
        self.assertIn("SOVITIN_PORTTI = 8899", koodi)


if __name__ == "__main__":
    unittest.main()
