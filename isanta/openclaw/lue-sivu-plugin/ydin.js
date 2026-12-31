// lue_sivu-tyokalun ydin (verkkotila vaihe 1). Ei OpenClaw-riippuvuuksia, joten testit ajetaan pelkalla Nodella.
//
// Kolme rajaa, jotka eivat ole asetuksia eivatka parametreja:
//  1. Yhteys avataan vain osoitteeseen 127.0.0.1:8899 (kontin oma hakusovitin). node:http ei seuraa
//     uudelleenohjauksia eika kayta valityspalvelinta, ja kohde on kiintea literaali.
//  2. Jokainen osoite kysytaan (before_tool_call -> requireApproval): "salli kerran" tai "esta", enintaan 10 min.
//     Koko osoite nakyy kysymyksessa. Liian pitkaa osoitetta ei lyhenneta, vaan se hylataan.
//  3. Suoritus vaatii oman hyvaksynnan: sama kutsun tunniste ja sama osoite, kerran. Jos koukku jaisi jostain
//     syysta ajamatta, sivua ei lueta.
// Sovittimen salli-lista (/etc/hakusovitin/sivu-sallitut, vain Tony) on erillinen raja, jota tama ei voi ohittaa.
import http from "node:http";

export const TYOKALU = "lue_sivu";
export const AGENTTI = "yksityinen";        // vain Varjo; muut agentit eivat saa tyokalua
export const SOVITIN_IP = "127.0.0.1";
export const SOVITIN_PORTTI = 8899;
export const VAHVISTUS_MS = 600_000;        // 10 min (myos OpenClaw'n ylaraja); aikaraja = sivua ei lueta
export const HYVAKSYNTA_VOIMASSA_MS = 60_000; // hyvaksynnasta suorituksen alkuun
export const AIKARAJA_MS = 60_000;          // koko pyynto, myos vastauksen runko (sovittimen oma raja on 50 s)
export const MERKKEJA_MAX = 30_000;
export const URL_MAX = 400;                 // mahtuu kokonaan hyvaksyntakysymykseen (OpenClaw'n raja 512 merkkia)
export const KUVAUS_MAX = 512;             // OpenClaw'n raja hyvaksynnan kuvaukselle
export const VASTAUS_MAX_TAVUA = 512 * 1024;

// Palauttaa osoitteen siina muodossa, jossa se seka naytetaan etta haetaan. Heittaa virheen, jos osoite ei kelpaa.
export function tarkistaOsoite(arvo) {
  if (typeof arvo !== "string" || arvo === "") throw new Error("osoite puuttuu");
  // Vain tulostuva ASCII: ei nakymattomia merkkeja, suunnanvaihtoja eika samannakoisia kirjaimia.
  if (!/^[\x21-\x7e]+$/.test(arvo)) throw new Error("osoitteessa saa olla vain tulostuvia ASCII-merkkeja");
  let u;
  try {
    u = new URL(arvo);
  } catch {
    throw new Error("osoite ei kelpaa");
  }
  if (u.protocol !== "https:") throw new Error("vain https-osoite");
  if (u.username !== "" || u.password !== "" || u.host.includes("@")) throw new Error("osoitteessa ei saa olla tunnuksia");
  if (u.port !== "") throw new Error("vain portti 443");
  u.hash = ""; // ankkuri ei kulje palvelimelle
  if (u.href.length > URL_MAX) throw new Error("osoite on liian pitka (enintaan " + URL_MAX + " merkkia)");
  return u.href;
}

export function hyvaksyntaKuvaus(osoite) {
  const alku = "Osoite: " + osoite;
  const loppu = "\nLuetaan Torin ja Mullvadin kautta.";
  const palvelin = "\nPalvelin: " + new URL(osoite).hostname;
  // Koko osoite mahtuu aina; palvelinrivi jaa pois, jos kuvaus ylittaisi OpenClaw'n rajan.
  return (alku + palvelin + loppu).length <= KUVAUS_MAX ? alku + palvelin + loppu : alku + loppu;
}

// Hyvaksynnat muistissa: kutsun tunniste -> osoite. Kukin kelpaa kerran ja vain hetken.
export class Hyvaksynnat {
  #lista = new Map();
  constructor(nyt = () => performance.now()) {
    this.nyt = nyt;
  }
  lisaa(tunniste, osoite) {
    for (const [k, v] of this.#lista) if (v.loppuu < this.nyt()) this.#lista.delete(k);
    this.#lista.set(tunniste, { osoite, loppuu: this.nyt() + HYVAKSYNTA_VOIMASSA_MS });
  }
  kayta(tunniste, osoite) {
    const h = this.#lista.get(tunniste);
    this.#lista.delete(tunniste);
    return h !== undefined && h.osoite === osoite && h.loppuu >= this.nyt();
  }
}

// before_tool_call-koukku: kysyy Tonylta jokaisesta osoitteesta.
export function teeKoukku(hyvaksynnat) {
  return (event, ctx) => {
    if (event.toolName !== TYOKALU) return undefined;
    if (ctx?.agentId !== AGENTTI) return { block: true, blockReason: "lue_sivu on vain agentille " + AGENTTI };
    const tunniste = event.toolCallId;
    if (typeof tunniste !== "string" || tunniste === "") return { block: true, blockReason: "kutsun tunniste puuttuu" };
    let osoite;
    try {
      osoite = tarkistaOsoite(event.params?.url);
    } catch (e) {
      return { block: true, blockReason: "sivua ei luettu: " + e.message };
    }
    return {
      requireApproval: {
        title: "Varjo haluaa lukea verkkosivun",
        description: hyvaksyntaKuvaus(osoite),
        severity: "warning",
        allowedDecisions: ["allow-once", "deny"],
        timeoutMs: VAHVISTUS_MS,
        onResolution: (paatos) => {
          if (paatos === "allow-once") hyvaksynnat.lisaa(tunniste, osoite);
        },
      },
    };
  };
}

// GET http://127.0.0.1:8899/sivu?url=... Palauttaa {tila, data}. Aikaraja ja keskeytys koskevat myos runkoa.
export function kutsuSovitinta(osoite, signaali) {
  return new Promise((ok, virhe) => {
    const aikaraja = AbortSignal.timeout(AIKARAJA_MS);
    const yhdistetty = signaali ? AbortSignal.any([aikaraja, signaali]) : aikaraja;
    const kaadu = (oletus) => {
      if (signaali?.aborted) virhe(new Error("sivunluku keskeytettiin"));
      else if (aikaraja.aborted) virhe(new Error("hakusovitin ei vastannut ajoissa"));
      else virhe(new Error(oletus));
    };
    if (yhdistetty.aborted) return kaadu("sivunluku keskeytettiin");
    const pyynto = http.request(
      {
        host: SOVITIN_IP,
        port: SOVITIN_PORTTI,
        method: "GET",
        path: "/sivu?url=" + encodeURIComponent(osoite),
        headers: { Accept: "application/json" },
        agent: false,
        signal: yhdistetty,
      },
      (v) => {
        const palat = [];
        let tavuja = 0;
        v.on("data", (p) => {
          tavuja += p.length;
          if (tavuja > VASTAUS_MAX_TAVUA) {
            virhe(new Error("hakusovittimen vastaus on liian suuri"));
            pyynto.destroy();
          } else palat.push(p);
        });
        v.on("error", () => kaadu("hakusovittimen vastaus katkesi"));
        v.on("end", () => {
          let data = null;
          try {
            data = JSON.parse(Buffer.concat(palat).toString("utf8"));
          } catch {
            // kasitellaan alla: data jaa tyhjaksi
          }
          ok({ tila: v.statusCode, data: data !== null && typeof data === "object" ? data : {} });
        });
      },
    );
    pyynto.on("error", () => kaadu("hakusovitin ei vastaa (127.0.0.1:8899)"));
    pyynto.end();
  });
}

// Virhekoodi mallille vain tunnetussa muodossa, ei vapaata tekstia vastauksesta.
function koodi(arvo, tila) {
  return typeof arvo === "string" && /^[a-z_]{1,40}$/.test(arvo) ? arvo : "virhe_" + tila;
}

// Suorittaa hyvaksytyn luvun. merkitse = OpenClaw'n wrapWebContent (epaluotettavan sisallon merkinta).
export async function lueSivu({ tunniste, url, signaali, hyvaksynnat, merkitse }) {
  const osoite = tarkistaOsoite(url);
  if (!hyvaksynnat.kayta(tunniste, osoite)) throw new Error("osoitetta ei ole hyvaksytty, sivua ei luettu");
  const { tila, data } = await kutsuSovitinta(osoite, signaali);
  if (tila !== 200) {
    const k = koodi(data.error, tila);
    if (k === "odottaa_vahvistusta") {
      throw new Error(
        "odottaa_vahvistusta: osoite ei ole Tonyn sallittujen listalla, sivua ei luettu. " +
          "Vain Tony voi lisata sen isannalla (sivu-salli). Ala yrita uudelleen ennen kuin Tony kertoo lisanneensa sen.",
      );
    }
    throw new Error("sivunluku epaonnistui: " + k);
  }
  if (typeof data.teksti !== "string") throw new Error("hakusovittimen vastaus ei kelpaa");
  const teksti = data.teksti.slice(0, MERKKEJA_MAX);
  const loppu = typeof data.url === "string" && /^https:\/\/[\x21-\x7e]{1,2040}$/.test(data.url) ? data.url : null;
  const tiedot = {
    pyydetty: osoite,
    lopullinen: loppu,
    ohjauksia: Number.isInteger(data.ohjauksia) ? data.ohjauksia : null,
    merkkeja: teksti.length,
    katkaistu: data.katkaistu === true || data.teksti.length > MERKKEJA_MAX,
  };
  // Lopullinen osoite on sivuston valitsema, joten sekin on merkinnan sisalla.
  const runko =
    "Lopullinen osoite: " + (loppu ?? "ei tiedossa") + "\nUudelleenohjauksia: " + (tiedot.ohjauksia ?? "ei tiedossa") +
    (tiedot.katkaistu ? "\nTeksti on katkaistu." : "") + "\n\n" + teksti;
  return { content: [{ type: "text", text: merkitse(runko, "web_fetch") }], details: tiedot };
}
