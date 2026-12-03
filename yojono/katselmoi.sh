#!/bin/sh
set -eu
REPO="$1"
BUDJETTI="${2:-1.50}"
BASE="${KATSELMOI_PERUS:-/var/lib/yojono}"
AJURI="${YOJONO_AJURI:-/opt/yojono-ajuri}"
PYTHON="${KATSELMOI_PYTHON:-/opt/agentscope/bin/python}"
SKRIPTIT=$(cd "$(dirname "$0")" && pwd)   # osaraportti.py on taman skriptin vieressa
# Rajaus: katselmoidaan vain muutokset edellisen onnistuneen katselmoinnin jalkeen (yojono/rajaus.py); budjetti ei muutu.
set -a; . "${KATSELMOI_ENV:-/etc/yojono/env}"; set +a
export CLAUDE_CONFIG_DIR="$BASE/claude"
mkdir -p "$BASE/tyo" "$BASE/raportit"
cd "$BASE/tyo"
rm -rf "$REPO"
git clone --no-tags "${KATSELMOI_URL_ETUOSA:-https://github.com/tonyweckstrom1987}/$REPO" "$REPO"
cd "$REPO"
PVM=$(date +%F)
# rajaustiedostot klooniin (tyohakemisto, jonka Read-oikeus on jo katselmoijalla); klooni poistetaan seuraavan ajon alussa
RAJAUS="$PWD/.katselmointi-rajaus"
LOKI="$BASE/tyo/$REPO.rajaus.log"
rm -rf "$RAJAUS"
"$PYTHON" -B "$AJURI/yojono/rajaus.py" "$PWD" "$RAJAUS" "$BASE" "$REPO" > "$LOKI" 2>&1 || { cat "$LOKI" >&2; echo "rajaus epaonnistui" >&2; exit 1; }
MUUTTUNEITA=$(sed -n 's/^muuttuneita=//p' "$LOKI")
HEAD_SHA=$(git rev-parse HEAD)
RAP="$BASE/raportit/$PVM-$REPO"
tallenna_commit() { mkdir -p "$BASE/rajaus"; echo "$HEAD_SHA" > "$BASE/rajaus/$REPO.commit"; }
if [ "$MUUTTUNEITA" = "0" ]; then
  # ei muutoksia edellisen katselmoinnin jalkeen: ei claude-kutsua, kulu 0
  { cat "$RAJAUS/otsikko.md"; echo "# Koodikatselmointi: ei muutoksia"; echo; echo "Ei muutoksia edellisen onnistuneen katselmoinnin jälkeen (HEAD ${HEAD_SHA}). Koodia ei katselmoitu uudelleen, eikä uusia löydöksiä ole."; } > "$RAP.md"
  printf '{"subtype":"success","is_error":false,"total_cost_usd":0,"result":"ei muutoksia"}\n' > "$RAP.json"
  tallenna_commit
  echo "kulu USD: 0 (ei muutoksia)"; echo "raportti: $RAP.md"; exit 0
fi
PROMPT='Tee koodikatselmointi vain tämän repon MUUTOKSILLE edellisen katselmoinnin jälkeen, älä koko repoa. Muutokset: lue ensin '"$RAJAUS"'/muutokset.md (tiedostolista ja mitä jäi pois rajan takia) ja sitten '"$RAJAUS"'/diff.patch (git diff). Voit lukea muuttuneiden tiedostojen koko sisällön ymmärtääksesi kontekstin, mutta raportoi vain löydökset, jotka liittyvät diffin muutoksiin. Tehtävä on vain lukea: älä muuta tiedostoja. Etsi oikeita bugeja, turvallisuusriskejä ja virheenkäsittelyn aukkoja. Jokaisesta löydöksestä kirjoita: vakavuus (korkea, keskitaso, matala), tiedosto ja rivi, lyhyt perustelu ja miten ongelma toistetaan. Raportoi vain se, minkä olet todennut lukemalla koodin. Jos et ole varma, kirjoita epävarma ja miksi. Jos löydöksiä ei ole, sano se suoraan. Enintään 10 löydöstä, tärkeimmät ensin. Tarkista lisäksi erikseen: käyttääkö muuttunut koodi MCP initialize-kättelyä, Mcp-Session-Id-otsaketta tai Sampling-ominaisuutta (MCP-spesifikaatio 2026-07-28 poistaa tai vanhentaa nämä) ja kerro mitkä kohdat se koskee. Kirjoita suomeksi. Budjetti voi loppua kesken, joten raportti rakennetaan vaiheittain: kirjoita ensimmäiseksi viestiksi ennen yhtään työkalukutsua raportin runko (otsikkorivi "# Koodikatselmointi: '"$REPO"' (kesken)", rivi "- Syy: kesken" ja yhden rivin suunnitelma). Kirjoita sen jälkeen jokainen varmistettu löydös heti omaksi lyhyeksi viestikseen (vakavuus, tiedosto ja rivi, perustelu), jotta se tallentuu, vaikka ajo katkeaisi. Lue isoista tiedostoista vain diffin kannalta tarpeelliset kohdat. Kun olet valmis, kirjoita koko raportti vielä kerran yhteen viimeiseen viestiin: vain viimeinen viesti on lopullinen raportti. Aloita lopullinen raportti otsikkorivillä, joka alkaa merkeillä "# Koodikatselmointi:".'
# Raportti ei saa kadota, vaikka budjetti loppuu (2.12.2026: 2,63 USD ilman raporttia). Runko kirjoitetaan heti ennen claude-kutsua,
# ja claude ajetaan virtamuodossa (stream-json), jotta agentin valitekstit (runko, loydokset) saadaan talteen myos ilman lopullista vastausta.
# Budjetti, mallit ja tyokalut ovat ennallaan. Virta jaa tyohakemistoon (ei raportit/: peilaus ei vie sita), seuraava ajo korvaa sen.
# Olemassa olevan virran oikeudet eivat muutu umaskilla, joten vanha poistetaan ensin.
VIRTA="$BASE/tyo/$REPO.virta.jsonl"
OSA="$BASE/tyo/$REPO.osittainen.txt"
rm -f "$VIRTA"
{ cat "$RAJAUS/otsikko.md"; echo "KESKEN: katselmointi on käynnissä tai katkesi ennen lopullista raporttia (budjetti $BUDJETTI USD)."; } > "$RAP.md"
# umask 077: virta sisaltaa tyokalutulokset (luettujen tiedostojen sisallon), joten se on vain omistajan luettavissa
( umask 077; "${KATSELMOI_CLAUDE:-/root/.local/bin/claude}" -p "$PROMPT" --model sonnet --max-budget-usd "$BUDJETTI" --allowedTools "Read,Grep,Glob" --output-format stream-json --verbose > "$VIRTA" ) || true
LOPPUTULOS=0
"$PYTHON" -B "$SKRIPTIT/osaraportti.py" pura "$VIRTA" "$RAP.json" "$OSA" || LOPPUTULOS=$?
if [ "$LOPPUTULOS" != "0" ]; then
  # Ei lopullista vastausta (esim. error_max_budget_usd): osittainen raportti agentin valiteksteista. Ensimmainen ei-">"-rivi on KESKEN eika
  # "# "-otsikko, joten rajaus.py ei laske tata katselmoinniksi eika pohja siirry. Poistumiskoodi 1: ajuri kirjaa epaonnistumisen ja raportin polun.
  TILA=$("$PYTHON" -c "import sys,json
try:
    d=json.load(open(sys.argv[1])); print('subtype %s, kulu %s USD' % (str(d.get('subtype'))[:40], d.get('total_cost_usd')))
except Exception:
    print('claude-tulos ei luettavissa')" "$RAP.json")
  {
    cat "$RAJAUS/otsikko.md"
    echo "KESKEN: lopullista raporttia ei syntynyt ($TILA). Alla agentin välitekstit sellaisinaan; katselmointi jäi kesken, eikä pohjaa siirretty."
    echo
    if [ -s "$OSA" ]; then echo "## Agentin välitekstit ennen katkeamista"; echo; cat "$OSA"; echo; else echo "Agentti ei ehtinyt kirjoittaa välitekstejä."; fi
  } > "$RAP.md"
  echo "EI RAPORTTIA: $TILA; osittainen raportti: $RAP.md" >&2
  exit 1
fi
"$PYTHON" -c "import sys,json; d=json.load(open(sys.argv[1])); open(sys.argv[2],'w').write(d['result']); print('kulu USD:', d.get('total_cost_usd'))" "$RAP.json" "$RAP.md"
# rajauksen yhteenveto raportin alkuun (koodi, ei mallin kirjoittama) ja onnistunut ajo pohjaksi seuraavalle
# pohja siirtyy vasta, kun raportti on ehja: claude ei palauttanut virhetta (is_error/subtype), mallin tuloksen ensimmainen ei-tyhja rivi on "# "-otsikko
# ja koko raportti on vahintaan 200 tavua (sama raja kuin ajurin RAPORTTI_MIN_KOKO). Muuten ajuri merkitsee raportin vajaaksi tai tyhjaksi,
# ja seuraavan ajon pitaa katselmoida samat muutokset uudelleen.
EHJA=0
"$PYTHON" -c "import sys,json; d=json.load(open(sys.argv[1])); r=d.get('result') or ''; eka=next((x.strip() for x in r.splitlines() if x.strip()), ''); sys.exit(0 if d.get('is_error') is not True and d.get('subtype') in (None, 'success') and eka.startswith('# ') else 1)" "$RAP.json" && EHJA=1
cat "$RAJAUS/otsikko.md" "$RAP.md" > "$RAP.md.uusi" && mv "$RAP.md.uusi" "$RAP.md"
[ "$(wc -c < "$RAP.md")" -ge 200 ] || EHJA=0
if [ "$EHJA" = "1" ]; then tallenna_commit; else echo "raportti vajaa tai virheellinen: pohjaa ei siirretty, seuraava ajo katselmoi samat muutokset uudelleen" >&2; fi
echo "raportti: $BASE/raportit/$PVM-$REPO.md"
