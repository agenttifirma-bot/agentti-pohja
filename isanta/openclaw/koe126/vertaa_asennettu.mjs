// vertaa_asennettu.mjs: OpenClaw'n oma asennetun Gateway-palvelun polkuvertailu (state-dir-gateway-check).
// Kaytto: node vertaa_asennettu.mjs OPENCLAW_PAKETTI CLI_POLUT_JSON < UNIT_POLUT_JSON
// UNIT_POLUT_JSON = koe126_ymparisto.py polut UNIT (sama ymparisto, jonka systemd antaisi palvelulle).
// Korvaa vain systemd-vaylan lukemisen (inspectInstalledGatewayStatePaths); vertailu ja viesti ovat
// OpenClaw'n omaa koodia. Tulostaa rivin "kind=<allow|refuse|warn>" ja viestin.
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const [paketti, cliJson] = process.argv.slice(2);
if (!paketti || !cliJson) { console.error("kaytto: node vertaa_asennettu.mjs PAKETTI CLI_POLUT_JSON < UNIT_POLUT_JSON"); process.exit(2); }
const dist = path.join(paketti, "dist");

async function tuo(lahde, nimi) {
  // Etsii dist-tiedoston, jossa on lahdemerkinta ja export-rivilla "nimi as X", ja palauttaa funktion.
  for (const f of fs.readdirSync(dist).filter((f) => f.endsWith(".mjs")).sort()) {
    const s = fs.readFileSync(path.join(dist, f), "utf8");
    if (!s.includes(`//!${lahde}`)) continue;
    const m = s.match(new RegExp(`export\\{[^}]*\\b${nimi} as ([A-Za-z_$][\\w$]*)`));
    if (!m) continue;
    const mod = await import(pathToFileURL(path.join(dist, f)).href);
    if (typeof mod[m[1]] === "function") return mod[m[1]];
  }
  throw new Error(`OpenClaw-funktiota ei loydy: ${lahde} ${nimi}`);
}

const compare = await tuo("src/cli/state-dir-gateway-check.ts", "compareCliGatewayStateDirs");
const resolveStateDir = await tuo("src/config/paths.ts", "resolveStateDir").catch(() => tuo("src/config/state-dir.ts", "resolveStateDir"));
const resolveConfigPath = await tuo("src/config/paths.ts", "resolveConfigPath");

const unitEnv = JSON.parse(fs.readFileSync(0, "utf8"));
const cliEnv = JSON.parse(cliJson);
// Sama ehto kuin inspectInstalledGatewayStatePaths: ilman polkumuuttujia tulos on "unknown" (= warn).
if (!["OPENCLAW_STATE_DIR", "OPENCLAW_HOME", "HOME", "USERPROFILE"].some((k) => unitEnv[k]?.trim())) {
  console.log("kind=warn\nunit ei kerro polkuja");
  process.exit(0);
}
const tulos = compare({
  cliStateDir: resolveStateDir(cliEnv),
  cliConfigPath: resolveConfigPath(cliEnv),
  gatewayStateDir: resolveStateDir(unitEnv),
  gatewayConfigPath: resolveConfigPath(unitEnv),
  source: "installed Gateway service",
  mode: "refuse",
  command: "openclaw models auth paste-token",
});
console.log(`kind=${tulos.kind}`);
if (tulos.message) console.log(tulos.message);
