"""Tulos: 'ok' tai 'ei_tietoa'. 'En tieda' on aina sallittu ja hyvaksytty lopputulos.

Periaate: agentti saa myontaa, ettei tieda tai ettei data riita. Se on parempi kuin
pakotettu vastaus, joka ei toimi. Koodi ei koskaan rankaise ei_tietoa-vastauksesta.
"""
import json
import re
from dataclasses import dataclass
from typing import Optional

from . import skeema

TILAT = ("ok", "ei_tietoa")


class TulosVirhe(Exception):
    """koodi: llm_vastaus_ei_json | llm_skeema"""

    def __init__(self, koodi):
        super().__init__(koodi)
        self.koodi = koodi


@dataclass
class Tulos:
    tila: str
    sisalto: Optional[dict] = None
    syy: Optional[str] = None


def kuori_skeema(sisalto_skeema):
    """Agentin oma sisaltoskeema + pakollinen tila/syy-kuori."""
    return {
        "type": "object",
        "required": ["tila"],
        "properties": {
            "tila": {"type": "string", "enum": list(TILAT)},
            "syy": {"type": "string", "maxLength": 500},
            "sisalto": sisalto_skeema,
        },
    }


# Ensimmainen ```- tai ```json-aita missa kohtaa tahansa (malli voi kirjoittaa selitysta ennen tai jalkeen).
_AITA = re.compile(r"```[A-Za-z]*[ \t]*\n?(.*?)```", re.DOTALL)


def _jasenna_json(teksti):
    """Kokeilee jarjestyksessa: koko teksti, ensimmaisen aidan sisalto, ensimmainen tasapainoinen {...}-olio.
    Palauttaa jasennetyn arvon tai nostaa ValueErrorin (sisaltoa ei liiteta virheeseen)."""
    teksti = teksti.strip()
    try:
        return json.loads(teksti)
    except ValueError:
        pass
    m = _AITA.search(teksti)
    if m:
        try:
            return json.loads(m.group(1).strip())
        except ValueError:
            pass
    alku = teksti.find("{")
    if alku >= 0:
        try:
            return json.JSONDecoder().raw_decode(teksti, alku)[0]
        except ValueError:
            pass
    raise ValueError("ei_json")


def lue(teksti, sisalto_skeema):
    """Parsii LLM:n tekstivastauksen. Nostaa TulosVirhe, jos muoto ei kelpaa."""
    try:
        data = _jasenna_json(teksti or "")
    except ValueError:
        raise TulosVirhe("llm_vastaus_ei_json")
    try:
        skeema.tarkista(data, kuori_skeema(sisalto_skeema))
    except skeema.SkeemaVirhe:
        raise TulosVirhe("llm_skeema")
    if data["tila"] == "ei_tietoa":
        syy = (data.get("syy") or "").strip()
        if not syy:
            raise TulosVirhe("llm_skeema")  # ei_tietoa vaatii perustelun
        return Tulos("ei_tietoa", None, syy)
    if "sisalto" not in data:
        raise TulosVirhe("llm_skeema")
    return Tulos("ok", data["sisalto"], None)
