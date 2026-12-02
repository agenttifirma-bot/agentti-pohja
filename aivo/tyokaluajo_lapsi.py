"""Tyokalukirjaston tyokalun ajo erillisessa prosessissa (lapsi). Kaynnistaja: aivo/tyokalukirjasto.py.

Kaytto (vain tyokalukirjasto.aja kutsuu): python3 -I -S tyokaluajo_lapsi.py <lahde.py> <tyokansio> <aikaraja_s>
  stdin:  syote JSON-oliona
  stdout: yksi JSON-olio {"tila": "ok", "tulos": ...} tai {"tila": "virhe", "tyyppi": "<poikkeuksen tyyppi>"}

Tama tiedosto tuo vain standardikirjastoa, koska -I ei lisaa skriptin kansiota polkuun (tyokansioon istutettu
json.py ei siis lataudu). Rajat ovat apurajoja; varsinainen raja on systemd-yksikko (S1: oma kayttaja,
PrivateNetwork=yes), ks. systemd/aivo-tyokalu-ajo.service.mall.

Kerrokset tassa prosessissa:
1. Resurssirajat (setrlimit): CPU-aika, muisti, tiedostokoko, ei uusia prosesseja.
2. Rajatut builtins: ei eval/exec/compile/getattr/...; __import__ hyvaksyy vain SALLITUT_TUONNIT-nimet; open
   hyvaksyy vain polut, joiden realpath on tyokansion sisalla, ja tarkistaa avatun kuvaajan polun uudelleen.
3. Audit-koukku (sys.addaudithook): estaa verkon, aliprosessit, uudet tuonnit sallitun listan ulkopuolelta ja
   tiedosto-operaatiot tyokansion ulkopuolelle. Koukkua ei voi poistaa prosessin sisalta, ja sen rajat on
   sidottu sulkeumaan, joten moduulin globaalien muuttaminen ei muuta niita.
Tyokalun poikkeuksesta palautetaan vain tyypin nimi (viesti voi sisaltaa dataa).
"""

import builtins
import io
import json
import os
import resource
import sys

# Pidetaan samana kuin tyokalukirjasto.SALLITUT_TUONNIT ja KOKONAISET_MODUULIT (testi tarkistaa).
# Moduulista saa tuoda vain luetellut nimet (from X import n), ei moduulioliota: moduulin attribuuteista paasee
# muihin moduuleihin (esim. fractions.operator, statistics.sys, re.enum). Kokonaisena saa tuoda vain moduulit,
# joiden attribuutit eivat ole moduuleja.
SALLITUT_TUONNIT = {
    "csv": ("reader", "writer", "DictReader", "DictWriter", "Sniffer", "Error", "QUOTE_ALL", "QUOTE_MINIMAL",
            "QUOTE_NONE", "QUOTE_NONNUMERIC", "excel", "excel_tab", "unix_dialect"),
    "json": ("dumps", "loads", "JSONDecodeError"),
    "statistics": ("mean", "fmean", "geometric_mean", "harmonic_mean", "median", "median_low", "median_high",
                   "median_grouped", "mode", "multimode", "quantiles", "pstdev", "pvariance", "stdev", "variance",
                   "StatisticsError"),
    "collections": ("Counter", "OrderedDict", "defaultdict", "deque"),
    "functools": ("reduce", "partial", "lru_cache", "cmp_to_key"),
    "decimal": ("Decimal", "InvalidOperation", "ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_DOWN", "ROUND_UP"),
    "fractions": ("Fraction",),
    "re": ("compile", "match", "fullmatch", "search", "findall", "finditer", "sub", "subn", "split", "escape",
           "IGNORECASE", "MULTILINE", "DOTALL", "error"),
}
KOKONAISET_MODUULIT = ("math", "itertools")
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


def _tee_sisalla(tyokansio, realpath=os.path.realpath, join=os.path.join, fspath=os.fspath,
                 fsdecode=os.fsdecode, sep=os.sep):
    """Polkutarkistin, jonka arvot on sidottu sulkeumaan (tyokalu ei voi vaihtaa niita moduulin globaaleista)."""
    def sisalla(polku):
        if isinstance(polku, int):
            return True                   # tiedostokuvaaja: lapsella on vain 0, 1 ja 2
        if isinstance(polku, bytes):
            polku = fsdecode(polku)
        oikea = realpath(join(tyokansio, fspath(polku)))
        return oikea == tyokansio or oikea.startswith(tyokansio + sep)
    return sisalla


def _koukku(tyokansio, exec_sallittu=1):
    tyokansio = os.path.realpath(tyokansio)
    estetyt = tuple(ESTETYT_TAPAHTUMAT)
    sallitut = frozenset(SALLITUT_TUONNIT) | frozenset(KOKONAISET_MODUULIT)
    sisalla = _tee_sisalla(tyokansio)
    jaljella = [exec_sallittu]

    def koukku(tapahtuma, argit, estetyt=estetyt, sallitut=sallitut, sisalla=sisalla, jaljella=jaljella):
        if tapahtuma == "exec":
            if jaljella[0] > 0:
                jaljella[0] -= 1
                return
            raise Estetty("exec")
        if tapahtuma.startswith(estetyt):
            raise Estetty(tapahtuma)
        if tapahtuma == "import":
            nimi = str(argit[0]) if argit else ""
            if nimi.split(".")[0] not in sallitut:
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
                if not sisalla(a):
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
    tyokansio = os.path.realpath(tyokansio)
    turva = {k: v for k, v in vars(builtins).items() if k not in POISTETUT_BUILTINS}
    alkup_import = builtins.__import__
    alkup_open = builtins.open
    sisalla = _tee_sisalla(tyokansio)
    nimet = {m: frozenset(n) for m, n in SALLITUT_TUONNIT.items()}
    kokonaiset = frozenset(KOKONAISET_MODUULIT)
    moduulityyppi = type(sys)
    realpath, readlink, sep, stat, fstat = os.path.realpath, os.readlink, os.sep, os.stat, os.fstat
    proc_fd = os.path.isdir("/proc/self/fd")

    def tuo(nimi, globals=None, locals=None, fromlist=(), level=0):
        if level != 0 or (nimi not in kokonaiset and not (nimi in nimet and fromlist)):
            raise Estetty("import")
        moduuli = alkup_import(nimi, globals, locals, fromlist, level)
        for f in fromlist or ():
            f = str(f)
            if f.startswith("_") or (nimi not in kokonaiset and f not in nimet[nimi]):
                raise Estetty("import")
            if isinstance(moduuli.__dict__.get(f), moduulityyppi):
                raise Estetty("import")
        return moduuli

    join, fspath, kuvaaja_auki = os.path.join, os.fspath, os.open
    ei_seuraa = getattr(os, "O_NOFOLLOW", 0)

    def ei_symlinkkia(polku, liput):
        return kuvaaja_auki(polku, liput | ei_seuraa, 0o600)

    def avaa(tiedosto, *a, **k):
        if isinstance(tiedosto, int) or not sisalla(tiedosto) or "opener" in k:
            raise Estetty("open")
        # O_NOFOLLOW: viimeinen osa ei saa olla symlinkki avaushetkella (vaihto tarkistuksen jalkeen).
        polku = join(tyokansio, fspath(tiedosto))
        f = alkup_open(polku, *a, opener=ei_symlinkkia, **k)
        # Avauksen jalkeen: kuvaajan todellinen polku (Linux /proc). Muualla (macOS) avattu tiedosto verrataan
        # tarkistettuun realpathiin laitteen ja i-solmun perusteella.
        try:
            if proc_fd:
                oikea = readlink("/proc/self/fd/%d" % f.fileno())
                kelpaa = oikea == tyokansio or oikea.startswith(tyokansio + sep)
            else:
                oikea = realpath(polku)
                a1, a2 = fstat(f.fileno()), stat(oikea)
                kelpaa = (oikea == tyokansio or oikea.startswith(tyokansio + sep)) and \
                    (a1.st_dev, a1.st_ino) == (a2.st_dev, a2.st_ino)
        except OSError:
            kelpaa = False
        if not kelpaa:
            f.close()
            raise Estetty("open")
        return f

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
        for nimi in tuple(SALLITUT_TUONNIT) + KOKONAISET_MODUULIT:
            __import__(nimi)              # esituonti ennen koukkua: tyokalun tuonnit loytyvat sys.modulesista
        olio = compile(koodi, "tyokalu.py", "exec")
        _rajat(aikaraja)
        nimiavaruus = {"__builtins__": _turva_builtins(tyokansio), "__name__": "tyokalu"}
        sys.stdout = sys.stderr = _Nielu()
        sys.addaudithook(_koukku(tyokansio, exec_sallittu=1))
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
