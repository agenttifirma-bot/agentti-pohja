"""Aivo-kokeen tarkistukset yhdella komennolla ja tulos tiedostoon (vain luku). Stdlib.

Kaytto: python3 -m aivo.koekirjaus [--commit ODOTETTU] [--ulos POLKU] [--koodi /opt/agentti-pohja]

Ajaa olemassa olevat vain luku -tarkistukset funktioina:
  asennus  aivo.tarkista_asennus.main (sama kuin `python3 -m aivo.tarkista_asennus COMMIT`)
  agentit  aivo.agentti_ajuri.tarkista_kansiot + tarkista_kulukirjanpito + paattelyrajan tarkistus
           (sama kuin `python3 -m aivo.agentti_ajuri tarkista` ilman --roolit). Ajetaan suoraan, jos komento ajetaan
           samana kayttajana kuin aivo-agentit.service. Rootina ajettuna osa ajetaan erillisessa aliprosessissa
           palvelun kayttajana (runuser -u KAYTTAJA -- python3 -I -c ..., aikaraja AIKARAJA_AGENTIT s), ja
           aliprosessista otetaan vain tila ja tarkistuksen nimi. Aliprosessissa kulukirjanpidon kansion
           kirjoitusoikeus on OHITETTU, koska palvelu saa sen vain yksikon liitoksilla (docs/aivo-agentit.md kohdat 3
           ja 5). Muuna kayttajana: OHITETTU.
  vartija  aivo.vartija_osumat.lue + laske: OK, jos kirjaus luettiin. Osumaprosentti ei ole kytkin, joten se ei
           muuta tilaa eika sita kirjata.

Tiedostoon ja tulosteeseen menee vain tila (OK, VIKA, OHITETTU) ja tarkistuksen nimi. Tarkistusten syyteksteja
ei kopioida, koska niissa voi olla polkuja tai arvoja; nimesta poistetaan polut. Poikkeuksesta kirjataan vain
tyypin nimi. Uusia tarkistuksia, verkkoyhteyksia tai mallikutsuja ei ole. Ainoa kirjoitus on tulostiedosto
(uusi tiedosto, 0600, ei korvaa olemassa olevaa).

Oletuspolku: <tyokalualue.OLETUS_JUURI>/koekirjaus-VVVVKKPP-HHMMSS.md. Paluuarvo 0 vain, jos VIKA-riveja ei ole.
Aliprosessin koodi on sama kuin ajettava (taman tiedoston juuri, ei --koodi), joten palvelun kayttajan pitaa
paasta lukemaan se: aja /opt/agentti-pohjasta. Rootina ajettuna tiedoston omistaa root (0600). Nimi on aikaleimattu, joten myohempi ajo kayttajana aivo kirjoittaa
oman uuden tiedostonsa eika root-tiedosto esta sita (paitsi jos --ulos osoittaa samaan polkuun).
"""
import argparse
import io
import os
import pwd
import re
import signal
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime

from aivo import tarkista_asennus, tyokalualue

OK, VIKA, OHITETTU = "OK", "VIKA", "OHITETTU"
TILAT = (OK, VIKA, OHITETTU)
NIMI_MAX = 80
AIKARAJA_AGENTIT = 60       # sekuntia: aliprosessin enimmaisaika
ALI_RIVEJA_MAX = 20
# Aliprosessin koodi: -I jattaa tyohakemiston, skriptin hakemiston ja PYTHON*-muuttujat pois hakupolusta, joten koodin
# juuri annetaan argumenttina. Muu ymparisto korvataan minimiymparistolla ALI_YMPARISTO (ei rootin muuttujia).
ALI_KOODI = ("import sys; sys.path.insert(0, sys.argv[1]); "
             "from aivo import koekirjaus; sys.exit(koekirjaus.agentit_aliprosessina())")
ALI_YMPARISTO = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"}
_ALI_RIVI = re.compile(r"(OK|VIKA|OHITETTU)\s+agentit(?:: (.*))?")


def puhdista_nimi(nimi):
    """Tarkistuksen nimi ilman polkuja ja erikoismerkkeja: sanat, jotka alkavat /-merkilla tai sisaltavat '=',
    poistetaan, ja jaljelle jaavat merkit rajataan joukkoon [A-Za-z0-9 _./-]."""
    sanat = [s for s in str(nimi).split() if not s.startswith("/") and "=" not in s and "~" not in s]
    puhdas = re.sub(r"[^A-Za-z0-9 _./-]", "", " ".join(sanat)).strip(" ./")
    return puhdas[:NIMI_MAX] or "nimeton"


def _rivi(tila, osa, nimi=""):
    nimi = puhdista_nimi(nimi) if nimi else ""
    return tila, ("%s: %s" % (osa, nimi)) if nimi else osa


def _poikkeus(osa, e):
    return [(VIKA, "%s: %s" % (osa, type(e).__name__))]


# ------------------------------------------------------------------------------------------------- asennus

def asennus_rivit(commit, koodi, tarkistus=None, ajuri=None):
    """aivo.tarkista_asennus.main. Tulosteesta poimitaan rivin tila ja nimi (ennen ensimmaista ': ')."""
    tarkistus = tarkistus or tarkista_asennus.main
    ajuri = ajuri or tarkista_asennus.aja
    ohita_commit = not commit
    if ohita_commit:
        # Ilman odotettua committia verrataan asennuksen omaan HEADiin, ja commit-rivi kirjataan OHITETTU-tilaan.
        rc, ulos = ajuri(["git", "-C", koodi, "rev-parse", "HEAD"])
        commit = ulos if rc == 0 and ulos else "tuntematon"
    kerattu = []
    rc = tarkistus([commit, "--koodi", koodi], tulosta=kerattu.append)
    rivit = []
    for r in kerattu:
        osat = str(r).split(None, 1)
        tila = osat[0] if osat else ""
        nimi = osat[1].split(": ", 1)[0] if len(osat) > 1 else ""
        if tila not in TILAT or not nimi:
            rivit.append((VIKA, "asennus: tulkitsematon rivi"))
            continue
        if ohita_commit and nimi == "commit":
            tila = OHITETTU
        rivit.append(_rivi(tila, "asennus", nimi))
    if not rivit:
        rivit.append((VIKA, "asennus: ei tulosta"))
    if rc not in (0, 1):
        rivit.append((VIKA, "asennus: paluuarvo"))
    elif rc == 1 and not any(t == VIKA for t, _ in rivit):
        rivit.append((VIKA, "asennus: paluuarvo 1"))
    return rivit


# ------------------------------------------------------------------------------------------------- agentit

def _palvelun_kayttaja(ajuri):
    """(asennettu, uid tai None, kayttajanimi tai None). asennettu: True / None (ei asennettu) / False (rikki),
    kuten tarkista_asennus. Kayttaja luetaan samalla funktiolla kuin tarkista_asennuksessa."""
    on, _ = tarkista_asennus.asennettu(tarkista_asennus.AGENTTI_PALVELU, ajuri)
    if not on:
        return on, None, None
    kayttaja = tarkista_asennus._palvelun_kayttaja(tarkista_asennus.AGENTTI_PALVELU, ajuri)
    try:
        return True, pwd.getpwnam(kayttaja).pw_uid, kayttaja
    except KeyError:
        return True, None, None


def _palvelun_uid(ajuri):
    on, uid, _ = _palvelun_kayttaja(ajuri)
    return on, uid


def agentti_rivit(ajuri=None, euid=None, tarkistus=None, aliprosessi=None):
    """Agenttiajurin ennakkotarkistus. tarkistus() palauttaa listan virheita.
    Palvelun kayttajana tarkistus ajetaan suoraan. Rootina (euid 0) se ajetaan aliprosessissa palvelun kayttajana:
    aliprosessi(kayttaja) palauttaa rivit (oletus agentit_aliprosessissa). aliprosessi=False estaa taman."""
    ajuri = ajuri or tarkista_asennus.aja
    on, uid, kayttaja = _palvelun_kayttaja(ajuri)
    if on is None:
        return [(OHITETTU, "agentit: palvelua ei ole asennettu")]
    if on is False:
        return [(VIKA, "agentit: palvelun asennus rikki")]
    euid = os.geteuid() if euid is None else euid
    if uid is not None and uid != euid and euid == 0 and aliprosessi is not False:
        return (aliprosessi or agentit_aliprosessissa)(kayttaja)
    if uid is None or uid != euid:
        return [(OHITETTU, "agentit: eri kayttaja kuin agenttipalvelulla")]
    virheet = (tarkistus or _agentti_tarkistus)()
    if not virheet:
        return [(OK, "agentit: tarkista")]
    return [_rivi(VIKA, "agentit", str(v).split(":", 1)[0]) for v in virheet]


def _agentti_tarkistus(kulukirjanpito=True):
    """Samat funktiot kuin `aivo.agentti_ajuri tarkista` ilman --roolit-valintaa."""
    from aivo import agentti_ajuri
    virheet = agentti_ajuri.tarkista_kansiot(agentti_ajuri.OLETUS_PERUS)
    if kulukirjanpito:
        virheet += agentti_ajuri.tarkista_kulukirjanpito()
    try:
        agentti_ajuri.paattely_max_ymparistosta()
    except agentti_ajuri.malli.AgenttiVirhe:
        virheet.append(agentti_ajuri.PAATTELY_MUUTTUJA + ": kelvoton")
    return virheet


def _koodin_juuri():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def aja_aliprosessi(komento, aikaraja, cwd):
    """Oletusajuri aliprosessille: (paluukoodi, stdout). stderr hylataan, ymparisto on ALI_YMPARISTO. Prosessi saa
    oman istunnon, jotta aikarajan ylittyessa koko ryhma (runuser ja python) lopetetaan eika orpoa jaa.
    Poikkeukset (esim. TimeoutExpired, FileNotFoundError) nousevat kutsujalle, joka kirjaa vain tyypin nimen."""
    p = subprocess.Popen(komento, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         cwd=cwd, env=dict(ALI_YMPARISTO), start_new_session=True)
    try:
        ulos, _ = p.communicate(timeout=aikaraja)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.communicate()
        raise
    return p.returncode, ulos.decode("utf-8", "replace")


def agentit_aliprosessissa(kayttaja, komentoajuri=None, aikaraja=None, koodi=None):
    """Agenttiosa erillisessa prosessissa palvelun kayttajana. Tulosteesta hyvaksytaan vain rivit
    'TILA agentit[: nimi]'; nimi puhdistetaan. Kaatuminen, aikaraja tai outo tuloste -> VIKA ilman tulostetta."""
    koodi = koodi or _koodin_juuri()
    komento = ["runuser", "-u", kayttaja, "--", sys.executable, "-I", "-c", ALI_KOODI, koodi]
    try:
        rc, ulos = (komentoajuri or aja_aliprosessi)(komento, aikaraja or AIKARAJA_AGENTIT, koodi)
    except Exception as e:     # vain tyypin nimi
        return _poikkeus("agentit", e)
    rivit = []
    kaikki = str(ulos).splitlines()
    for r in kaikki[:ALI_RIVEJA_MAX]:
        m = _ALI_RIVI.fullmatch(r.strip())
        if not m:
            rivit.append((VIKA, "agentit: tulkitsematon rivi"))
            continue
        rivit.append(_rivi(m.group(1), "agentit", m.group(2) or ""))
    if len(kaikki) > ALI_RIVEJA_MAX:
        rivit.append((VIKA, "agentit: liikaa riveja"))
    if rc != 0:
        rivit.append((VIKA, "agentit: aliprosessi kaatui (paluuarvo %d)" % rc))
    elif not rivit:
        rivit.append((VIKA, "agentit: aliprosessi ei tulostanut"))
    return rivit


def _kulukansio_kirjoitettava():
    from aivo import agentti_ajuri
    return os.access(agentti_ajuri.malli.openrouter_kulut.OLETUS_TILA, os.W_OK)


def agentit_aliprosessina(tulosta=print, ajuri=None, tarkistus=None, kulukansio_kirjoitettava=None):
    """Aliprosessin paaohjelma (ajetaan palvelun kayttajana runuserilla, ei yksikon liitoksilla). Tulostaa vain
    rivit 'TILA agentit: nimi'. Oikeassa asennuksessa kulukirjanpidon kansio ei ole palvelun ulkopuolella
    kirjoitettavissa (yksikko antaa sen liitoksilla; docs/aivo-agentit.md kohta 3), joten kulukirjanpito on silloin
    OHITETTU. Jos kansio on kirjoitettavissa, asennus on vaarin (kohta 3: pysahdy): VIKA, ja kirjanpidon
    tiedostot tarkistetaan lisaksi. Muut tarkistukset ajetaan kuten suorassa ajossa."""
    ajettu = []

    def osa():
        kirjoitettava = (kulukansio_kirjoitettava or _kulukansio_kirjoitettava)()

        def tark():
            ajettu.append(True)
            return (tarkistus or _agentti_tarkistus)(kulukirjanpito=kirjoitettava)
        rivit = agentti_rivit(ajuri=ajuri, tarkistus=tark, aliprosessi=False)
        if ajettu and not kirjoitettava:
            rivit.append((OHITETTU, "agentit: kulukirjanpito vain palvelun liitoksilla"))
        elif ajettu:
            rivit.append((VIKA, "agentit: kulukansio kirjoitettavissa palvelun ulkopuolella"))
        return rivit
    for r in aja_osat([("agentit", osa)]):
        tulosta("%-8s %s" % r)
    return 0


# ------------------------------------------------------------------------------------------------- vartija

def vartija_rivit(hakemisto=None):
    """Vartijan osumakirjauksen luku. Puuttuva kirjaus -> OHITETTU, lukuvirhe -> VIKA, muuten OK."""
    from aivo import luovutus, vartija_osumat
    hakemisto = hakemisto or os.environ.get("AIVO_LUOVUTUKSET") or luovutus.OLETUS_LUOVUTUKSET
    try:
        os.stat(os.path.join(hakemisto, vartija_osumat.TIEDOSTO))
    except FileNotFoundError:
        return [(OHITETTU, "vartija: osumat (ei kirjauksia)")]
    vartija_osumat.laske(vartija_osumat.lue(hakemisto))
    return [(OK, "vartija: osumat")]


# ------------------------------------------------------------------------------------------------- koonti

def aja_osat(osat):
    """osat: [(nimi, funktio)]. Funktio palauttaa [(tila, nimi)]. Kaatuminen -> VIKA nimi: Tyyppi.
    Tarkistusten oma stdout ja stderr kaapataan ja hylataan, jottei raakatulostetta paady minnekaan."""
    rivit = []
    for nimi, f in osat:
        try:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                tulos = list(f())
        except Exception as e:     # vain tyypin nimi, viesti voi sisaltaa polkuja tai arvoja
            tulos = _poikkeus(nimi, e)
        for tila, n in tulos:
            rivit.append((tila if tila in TILAT else VIKA, n))
    return rivit


def muotoile(rivit, aika):
    maarat = {t: sum(1 for r in rivit if r[0] == t) for t in TILAT}
    ulos = ["# Aivo-koe: tarkistukset", "",
            "Aika: %s" % aika.isoformat(timespec="seconds"),
            "Yhteensa: OK %d, VIKA %d, OHITETTU %d" % (maarat[OK], maarat[VIKA], maarat[OHITETTU]),
            "Paluuarvo: %d" % (1 if maarat[VIKA] else 0),
            "Tiedostossa on vain tila ja tarkistuksen nimi. Syyt: aja tarkistus erikseen (docs/aivo-chat.md).", "",
            "```"]
    ulos += ["%-8s %s" % r for r in rivit]
    ulos += ["```", ""]
    return "\n".join(ulos)


def oletuspolku(aika):
    return os.path.join(tyokalualue.OLETUS_JUURI, aika.strftime("koekirjaus-%Y%m%d-%H%M%S.md"))


def kirjoita(polku, teksti):
    """Uusi tiedosto (O_EXCL, 0600): olemassa olevaa ei korvata."""
    fd = os.open(polku, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(teksti)


def oletusosat(a):
    return [("asennus", lambda: asennus_rivit(a.commit, a.koodi)),
            ("agentit", agentti_rivit),
            ("vartija", vartija_rivit)]


def main(argv=None, osat=None, nyt=None, tulosta=print):
    ap = argparse.ArgumentParser(prog="python3 -m aivo.koekirjaus", description=__doc__.splitlines()[0])
    ap.add_argument("--commit", default="", help="odotettu commit; puuttuessa commit-rivi on OHITETTU")
    ap.add_argument("--ulos", default="", help="tulostiedosto (oletus %s/koekirjaus-<aika>.md)" % tyokalualue.OLETUS_JUURI)
    ap.add_argument("--koodi", default=tarkista_asennus.OLETUS_KOODI)
    a = ap.parse_args(argv)
    aika = nyt or datetime.now().astimezone()
    rivit = aja_osat(oletusosat(a) if osat is None else osat)
    teksti = muotoile(rivit, aika)
    polku = a.ulos or oletuspolku(aika)
    for r in rivit:
        tulosta("%-8s %s" % r)
    try:
        kirjoita(polku, teksti)
    except OSError as e:
        tulosta("VIKA     tulostiedosto: %s" % type(e).__name__)
        return 1
    tulosta("kirjoitettu: %s" % polku)
    return 1 if any(t == VIKA for t, _ in rivit) else 0


if __name__ == "__main__":
    sys.exit(main())
