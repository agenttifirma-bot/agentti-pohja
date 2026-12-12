"""Yhteinen systemd-failed-listan kohinasuodatus (vain luku, ei ajeta komentoja)."""

# LXC-konteissa nama mountit ovat aina failed-tilassa (kohinaa, ei vika)
KOHINA = ("dev-mqueue.mount", "run-lock.mount", "tmp.mount")


def _yksikon_nimi(rivi):
    """Rivin ensimmainen sana, kun mahdollinen alussa oleva `\u25cf`- tai `*`-merkki ohitetaan."""
    sanat = rivi.split()
    if sanat and sanat[0] in ("\u25cf", "*"):
        sanat = sanat[1:]
    return sanat[0] if sanat else ""


def suodata_kohina(teksti):
    """Poistaa `systemctl list-units --failed` -tulosteesta tunnetut LXC-kohinarivit.

    Vertailu koskee yksikon nimea tarkasti: `var-tmp.mount` ei ole `tmp.mount`.
    """
    rivit = [r for r in teksti.splitlines() if _yksikon_nimi(r) not in KOHINA]
    return "\n".join(rivit).strip()
