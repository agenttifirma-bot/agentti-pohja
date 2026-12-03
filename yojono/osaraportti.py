"""Osittainen raportti claude-virrasta (claude -p --output-format stream-json --verbose).

Tausta (2.12.2026): kun --max-budget-usd loppuu, claude-tulos on {"subtype": "error_max_budget_usd"} ilman `result`-kenttaa.
Pelkalla --output-format json agentin valitekstit katoavat, joten maksettu ajo ei tuottanut raporttia lainkaan.
Virrassa jokainen assistentin viesti on oma rivinsa: valitekstit saadaan talteen myos silloin, kun lopullista vastausta ei tule.
Budjettia, tyokaluja tai rajoja tama ei muuta: vain tuloste luetaan toisessa muodossa.

Kaytto (katselmoi.sh, kehitys.sh):
  osaraportti.py pura <virta> <json-ulos> <osittainen-ulos>
    - <json-ulos>: virran viimeinen {"type": "result"} -objekti (sama sisalto kuin --output-format json). Jos tulosobjektia ei ole,
      virta kopioidaan sellaisenaan (ajuri ei saa siita kulua ja laskuttaa koko budjetin, kuten ennenkin).
    - <osittainen-ulos>: assistentin tekstiosat jarjestyksessa (enintaan RAJA merkkia lopusta), tyhja jos tekstia ei ole.
    - paluukoodi 0, jos tuloksessa on lopullinen vastaus (`result` on merkkijono), muuten 3.
Vanha muoto (yksi JSON-objekti, esim. testien tekoclaude) kelpaa myos: silloin valiteksteja ei ole.
"""
import json
import sys
from pathlib import Path

RAJA = 30000          # osittaisen raportin enimmaiskoko merkkeina (lopusta: uusimmat havainnot ovat arvokkaimmat)
EI_LOPPUTULOSTA = 3


def lue_virta(teksti):
    """Palauttaa (tulos-dict tai None, [tekstiosat]). Rivit, jotka eivat ole JSON-objekteja, ohitetaan."""
    tulos, tekstit, rivit_ok = None, [], 0
    for rivi in teksti.splitlines():
        rivi = rivi.strip()
        if not rivi:
            continue
        try:
            d = json.loads(rivi)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        rivit_ok += 1
        if d.get("type") == "result" or "type" not in d:   # tyyppiton objekti = vanha yksirivinen muoto (testien tekoclaude)
            tulos = d
        elif d.get("type") == "assistant":
            viesti = d.get("message")
            sisalto = viesti.get("content") if isinstance(viesti, dict) else None
            for osa in sisalto if isinstance(sisalto, list) else []:
                if isinstance(osa, dict) and osa.get("type") == "text" and isinstance(osa.get("text"), str) and osa["text"].strip():
                    tekstit.append(osa["text"].strip())
    if tulos is None and rivit_ok == 0:
        try:  # vanha muoto: koko tiedosto on yksi (monirivinen) JSON-objekti
            d = json.loads(teksti)
            if isinstance(d, dict):
                tulos = d
        except ValueError:
            pass
    return tulos, tekstit


def osittainen(tekstit, raja=RAJA):
    """Tekstiosat yhteen. Yli rajan menevasta otetaan loppu ja merkitaan katkaisu."""
    koko = "\n\n".join(tekstit)
    if len(koko) <= raja:
        return koko
    return "[alku katkaistu]\n\n" + koko[-raja:]


def pura(virta, json_ulos, osa_ulos):
    try:
        teksti = Path(virta).read_text(encoding="utf-8", errors="replace")
    except OSError:
        teksti = ""
    tulos, tekstit = lue_virta(teksti)
    if tulos is not None:
        Path(json_ulos).write_text(json.dumps(tulos, ensure_ascii=False) + "\n", encoding="utf-8")
    else:
        Path(json_ulos).write_text(teksti, encoding="utf-8")
    Path(osa_ulos).write_text(osittainen(tekstit), encoding="utf-8")
    return 0 if tulos is not None and isinstance(tulos.get("result"), str) else EI_LOPPUTULOSTA


def main(argv):
    if len(argv) != 5 or argv[1] != "pura":
        print("kaytto: osaraportti.py pura <virta> <json-ulos> <osittainen-ulos>", file=sys.stderr)
        return 2
    return pura(argv[2], argv[3], argv[4])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
