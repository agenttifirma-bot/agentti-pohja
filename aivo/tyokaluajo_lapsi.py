"""Tyokalukirjaston tyokalun ajo erillisessa prosessissa (lapsi). Kaynnistaja: aivo/tyokalukirjasto.py.

Kaytto (vain tyokalukirjasto.aja kutsuu): python3 -I -S tyokaluajo_lapsi.py <lahde.py> <tyokansio> <aikaraja_s>
  stdin:  syote JSON-oliona
  stdout: yksi JSON-olio {"tila": "ok", "tulos": ...} tai {"tila": "virhe", "tyyppi": "<poikkeuksen tyyppi>"}

Tama tiedosto tuo vain standardikirjastoa, koska -I ei lisaa skriptin kansiota polkuun (tyokansioon istutettu
json.py ei siis lataudu). Rajat ovat apurajoja; varsinainen raja on systemd-yksikko (S1: oma kayttaja,
PrivateNetwork=yes), ks. systemd/aivo-tyokalu-ajo.service.mall.

Kerrokset tassa prosessissa:
1. Resurssirajat (setrlimit): CPU-aika, muisti, tiedostokoko, ei uusia prosesseja.
2. Rajatut builtins: ei eval/exec/compile/getattr/...; __import__ hyvaksyy vain SALLITUT_TUONNIT; open hyvaksyy
   vain polut, joiden realpath on tyokansion sisalla.
3. Audit-koukku (sys.addaudithook): estaa verkon, aliprosessit, uudet tuonnit sallitun listan ulkopuolelta ja
   tiedosto-operaatiot tyokansion ulkopuolelle. Koukkua ei voi poistaa prosessin sisalta.
Tyokalun poikkeuksesta palautetaan vain tyypin nimi (viesti voi sisaltaa dataa).
"""

import builtins
import io
import json
import os
import resource
import sys

# Pidetaan samana kuin tyokalukirjasto.SALLITUT_TUONNIT (testi tarkistaa).
SALLITUT_TUONNIT = ("csv", "json", "statistics", "math", "collections", "itertools", "functools",
                    "decimal", "fractions", "string", "re")
POISTETUT_BUILTINS = ("eval", "exec", "compile", "__import__", "globals", "locals", "vars", "getattr", "setattr",
                      "delattr", "breakpoint", "input", "help", "exit", "quit", "open", "memoryview", "__build_class__")
ESTETYT_TAPAHTUMAT = ("socket.", "subprocess.", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.fork",
                      "os.forkpty", "os.kill", "os.killpg", "os.putenv", "os.unsetenv", "os.add_dll_directory",
                      "ctypes.", "_ctypes", "marshal.", "pickle.", "sys._getframe", "sys.settrace", "sys.setprofile",
                      "sys._current_frames", "code.__new__", "function.__new__", "urllib.", "http.", "ftplib.",
                      "smtplib.", "poplib.", "imaplib.", "nntplib.", "telnetlib.", "webbrowser.", "mmap.",
                      "compile", "resource.", "fcntl.", "pty.", "shutil.", "tempfile.", "glob.", "cpython.")
MUISTIRAJA = 512 * 1024 * 1024
TIEDOSTORAJA = 8 * 1024 * 1024


class Estetty(PermissionError):
    pass


def _sisalla(polku, tyokansio):
    if isinstance(polku, int):
        return True                       # tiedostokuvaaja: lapsella on vain 0, 1 ja 2
    if isinstance(polku, bytes):
        polku = os.fsdecode(polku)
    polku = os.fspath(polku)
    oikea = os.path.realpath(os.path.join(tyokansio, polku))
    return oikea == tyokansio or oikea.startswith(tyokansio + os.sep)


def _koukku(tyokansio, tila):
    def koukku(tapahtuma, argit):
        if tapahtuma == "exec":
            if tila["exec_sallittu"] > 0:
                tila["exec_sallittu"] -= 1
                return
            raise Estetty("exec")
        if tapahtuma.startswith(ESTETYT_TAPAHTUMAT):
            raise Estetty(tapahtuma)
        if tapahtuma == "import":
            nimi = str(argit[0]) if argit else ""
            if nimi.split(".")[0] not in SALLITUT_TUONNIT:
                raise Estetty("import")
            return
        if tapahtuma == "open":
            polut = argit[:1]             # open(polku, tila, liput): vain polku tarkistetaan
        elif tapahtuma.startswith("os."):
            polut = argit
        else:
            return
        for a in polut:
            if isinstance(a, (str, bytes)) or hasattr(a, "__fspath__"):
                if not _sisalla(a, tyokansio):
                    raise Estetty(tapahtuma)
    return koukku


class _Nielu(io.TextIOBase):
    """Tyokalun print() ei saa sotkea vastauskanavaa: tuloste hylataan."""
    def write(self, s):
        return len(s)

    def writable(self):
        return True


def _rajat(aikaraja):
    resource.setrlimit(resource.RLIMIT_CPU, (aikaraja + 1, aikaraja + 1))
    resource.setrlimit(resource.RLIMIT_FSIZE, (TIEDOSTORAJA, TIEDOSTORAJA))
    try:
        resource.setrlimit(resource.RLIMIT_AS, (MUISTIRAJA, MUISTIRAJA))
    except (ValueError, OSError):
        pass                              # esim. sanitoija-ajo: muistiraja on silloin yksikon MemoryMax
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))


def _turva_builtins(tyokansio):
    turva = {k: v for k, v in vars(builtins).items() if k not in POISTETUT_BUILTINS}
    alkup_import = builtins.__import__
    alkup_open = builtins.open

    def tuo(nimi, globals=None, locals=None, fromlist=(), level=0):
        if level != 0 or nimi.split(".")[0] not in SALLITUT_TUONNIT:
            raise Estetty("import")
        for f in fromlist or ():
            if str(f).startswith("_"):
                raise Estetty("import")
        return alkup_import(nimi, globals, locals, fromlist, level)

    def avaa(tiedosto, *a, **k):
        if isinstance(tiedosto, int) or not _sisalla(tiedosto, tyokansio):
            raise Estetty("open")
        return alkup_open(os.path.join(tyokansio, os.fspath(tiedosto)), *a, **k)

    turva["__import__"] = tuo
    turva["open"] = avaa
    turva["__build_class__"] = builtins.__build_class__   # class-lauseet toimivat
    return turva


def main(argv):
    vastaus = sys.stdout
    try:
        lahde, tyokansio, aikaraja = argv[1], os.path.realpath(argv[2]), int(argv[3])
        syote = json.loads(sys.stdin.read())
        with open(lahde, encoding="utf-8") as f:
            koodi = f.read()
        for nimi in SALLITUT_TUONNIT:
            __import__(nimi)              # esituonti ennen koukkua: tyokalun tuonnit loytyvat sys.modulesista
        olio = compile(koodi, "tyokalu.py", "exec")
        _rajat(aikaraja)
        nimiavaruus = {"__builtins__": _turva_builtins(tyokansio), "__name__": "tyokalu"}
        tila = {"exec_sallittu": 1}
        sys.stdout = sys.stderr = _Nielu()
        sys.addaudithook(_koukku(tyokansio, tila))
        exec(olio, nimiavaruus)
        tulos = nimiavaruus["aja"](syote, tyokansio)
        teksti = json.dumps({"tila": "ok", "tulos": tulos}, ensure_ascii=False, allow_nan=False)
    except BaseException as e:            # myos SystemExit: tyokalu ei paata paluuarvoa
        teksti = json.dumps({"tila": "virhe", "tyyppi": type(e).__name__})
    vastaus.write(teksti)
    vastaus.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
