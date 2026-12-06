"""
ARIA — état détaillé du deck : réseau et VPN, stockage, Bluetooth (objets connectés et leurs batteries),
sortie audio, autonomie, programme le plus gourmand.

Tout se lit avec les outils déjà présents sur Kubuntu (nmcli, bluetoothctl, upower, wpctl, psutil).
La seule requête vers internet : l'adresse IP publique et sa localisation (ipinfo.io, sans compte),
au plus toutes les 5 minutes, ou quand un VPN s'allume ou s'éteint. Elle ne transmet rien d'autre
que ce que tout site visité voit déjà : ton adresse IP.
"""

import json
import os
import re
import shutil
import subprocess
import time
import urllib.request

import psutil

SERVICE_IP = "https://ipinfo.io/json"
TYPES_VPN = ("vpn", "wireguard", "tun")
INTERFACES_VPN = re.compile(r"^(tun|tap|wg|ppp|proton|nordlynx|mullvad|tailscale|zt|cscotun|utun)", re.I)


def _cmd(*args: str, delai: float = 4) -> str:
    if not shutil.which(args[0]):
        return ""
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=delai,
                              env={**os.environ, "LC_ALL": "C"}).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


# ---------------------------------------------------------------- réseau et VPN

def _nmcli_champs(ligne: str) -> list[str]:
    return [c.replace("\\:", ":") for c in re.split(r"(?<!\\):", ligne)]


def vpn_actifs() -> list[dict]:
    """Les VPN allumés : connexions NetworkManager (OpenVPN, WireGuard…) et interfaces tunnel."""
    vpns, vues = [], set()
    for ligne in _cmd("nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "con", "show", "--active").splitlines():
        champs = _nmcli_champs(ligne)
        if len(champs) >= 3 and any(t in champs[1] for t in TYPES_VPN):
            vpns.append({"nom": champs[0], "type": "WireGuard" if "wireguard" in champs[1] else "VPN",
                         "interface": champs[2]})
            vues.add(champs[2])
    for nom, stats in psutil.net_if_stats().items():
        if stats.isup and INTERFACES_VPN.match(nom) and nom not in vues:
            vpns.append({"nom": nom, "type": "tunnel", "interface": nom})
    return vpns


def wifi() -> dict | None:
    for ligne in _cmd("nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL,RATE,SECURITY", "dev", "wifi", "list", "--rescan", "no").splitlines():
        champs = _nmcli_champs(ligne)
        if champs and champs[0] in ("yes", "oui") and len(champs) >= 5:
            return {"ssid": champs[1] or "(caché)", "signal": int(champs[2] or 0), "debit": champs[3],
                    "securite": champs[4] or "ouvert"}
    return None


def ip_locale() -> str | None:
    passerelle = psutil.net_if_stats()
    for nom, adresses in psutil.net_if_addrs().items():
        if nom == "lo" or nom.startswith(("docker", "br-", "veth", "virbr")) or not passerelle.get(nom, None):
            continue
        if not passerelle[nom].isup:
            continue
        for a in adresses:
            if a.family.name == "AF_INET" and not a.address.startswith("169.254"):
                return a.address
    return None


class Debit:
    """Débit montant / descendant, calculé entre deux lectures."""

    def __init__(self):
        self.avant = None

    def lire(self) -> tuple[float, float]:
        maintenant = (time.time(), psutil.net_io_counters())
        if self.avant is None:
            self.avant = maintenant
            return 0.0, 0.0
        dt = max(0.5, maintenant[0] - self.avant[0])
        bas = (maintenant[1].bytes_recv - self.avant[1].bytes_recv) / dt
        haut = (maintenant[1].bytes_sent - self.avant[1].bytes_sent) / dt
        self.avant = maintenant
        return max(0.0, bas), max(0.0, haut)


class IPPublique:
    """Adresse IP vue par internet et sa localisation, avec cache (5 min, ou au changement de VPN)."""

    def __init__(self):
        self.infos: dict | None = None
        self.moment = 0.0
        self.cle_vpn = None
        self.erreur = None

    def lire(self, vpns: list[dict], force: bool = False) -> dict | None:
        cle = tuple(sorted(v["interface"] for v in vpns))
        if not force and self.infos is not None and cle == self.cle_vpn and time.time() - self.moment < 300:
            return self.infos
        if not force and self.erreur and time.time() - self.moment < 60:
            return self.infos
        self.moment, self.cle_vpn = time.time(), cle
        try:
            req = urllib.request.Request(SERVICE_IP, headers={"User-Agent": "ARIA-cyberdeck/1.0",
                                                              "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=6) as r:
                d = json.load(r)
            self.infos = {"ip": d.get("ip"), "ville": d.get("city"), "region": d.get("region"),
                          "pays": d.get("country"), "fournisseur": re.sub(r"^AS\d+\s+", "", d.get("org") or "")}
            self.erreur = None
        except (OSError, ValueError) as e:
            self.erreur = str(e)
        return self.infos


# ---------------------------------------------------------------- stockage

def _etiquettes() -> dict[str, str]:
    """/dev/sdb1 -> « Ventoy » (étiquettes des partitions)."""
    noms = {}
    for ligne in _cmd("lsblk", "-rno", "PATH,LABEL").splitlines():
        champs = ligne.split(" ", 1)
        if len(champs) == 2 and champs[1].strip():
            noms[champs[0]] = champs[1].strip().replace("\\x20", " ")
    return noms


def stockage() -> list[dict]:
    etiquettes = _etiquettes()
    disques, vus = [], set()
    for p in psutil.disk_partitions(all=False):
        if p.fstype in ("squashfs", "tmpfs", "devtmpfs", "efivarfs", "overlay") or p.device in vus:
            continue
        if p.mountpoint.startswith(("/snap", "/boot", "/var/snap")):
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except OSError:
            continue
        vus.add(p.device)
        if p.mountpoint == "/":
            nom = "Système"
        elif p.device in etiquettes:
            nom = etiquettes[p.device]
        elif p.fstype in ("ntfs", "ntfs3"):
            nom = "Windows"
        else:
            nom = os.path.basename(p.mountpoint)
            if re.fullmatch(r"[0-9a-fA-F-]{8,}", nom):
                nom = f"Données ({os.path.basename(p.device)})"
        amovible = p.device.startswith("/dev/sd") or "/media/" in p.mountpoint and "nvme" not in p.device
        disques.append({"nom": nom, "point": p.mountpoint, "type": p.fstype, "total": u.total,
                        "libre": u.free, "pourcent": u.percent, "amovible": amovible})
    return disques


# ---------------------------------------------------------------- Bluetooth et audio

ICONES_BT = {"audio-headset": "🎧", "audio-headphones": "🎧", "audio-card": "🔊", "input-mouse": "🖱",
             "input-keyboard": "⌨", "input-gaming": "🎮", "phone": "📱", "computer": "💻",
             "input-tablet": "✎", "watch": "⌚"}


def bluetooth() -> dict:
    """{allume, appareils: [{nom, icone, batterie}]}"""
    infos = _cmd("bluetoothctl", "show")
    allume = "Powered: yes" in infos
    appareils = []
    if allume:
        for ligne in _cmd("bluetoothctl", "devices", "Connected").splitlines():
            m = re.match(r"Device ([0-9A-F:]{17}) (.+)", ligne.strip())
            if not m:
                continue
            detail = _cmd("bluetoothctl", "info", m.group(1))
            icone = re.search(r"Icon: (\S+)", detail)
            batterie = re.search(r"Battery Percentage: \S+ \((\d+)\)", detail)
            appareils.append({"nom": m.group(2).replace("’", "'"),
                              "icone": ICONES_BT.get(icone.group(1) if icone else "", "◉"),
                              "batterie": int(batterie.group(1)) if batterie else None})
    return {"allume": allume, "present": bool(infos), "appareils": appareils}


def sortie_audio() -> dict | None:
    detail = _cmd("wpctl", "inspect", "@DEFAULT_AUDIO_SINK@")
    nom = re.search(r'node\.description = "([^"]+)"', detail)
    volume = re.search(r"Volume: ([\d.]+)( \[MUTED\])?", _cmd("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"))
    if not nom:
        return None
    return {"nom": nom.group(1).replace("’", "'"), "volume": round(float(volume.group(1)) * 100) if volume else None,
            "muet": bool(volume and volume.group(2))}


# ---------------------------------------------------------------- système

def autonomie() -> str | None:
    b = psutil.sensors_battery()
    if b is None or b.power_plugged or b.secsleft in (psutil.POWER_TIME_UNKNOWN, psutil.POWER_TIME_UNLIMITED):
        return None
    h, m = divmod(int(b.secsleft) // 60, 60)
    return f"{h} h {m:02d}" if h else f"{m} min"


def plus_gourmand() -> tuple[str, float, float] | None:
    """Le programme qui prend le plus de mémoire : (nom, % mémoire, Mo)."""
    meilleur = None
    for p in psutil.process_iter(["name", "memory_percent", "memory_info", "cmdline"]):
        try:
            if meilleur is None or (p.info["memory_percent"] or 0) > meilleur[1]:
                nom = p.info["name"]
                if nom.startswith("python") and len(p.info["cmdline"] or []) > 1:   # « python aria_qt.py » -> aria_qt
                    script = next((a for a in p.info["cmdline"][1:] if not a.startswith("-")), "")
                    nom = os.path.splitext(os.path.basename(script))[0] or nom
                meilleur = (nom, p.info["memory_percent"] or 0, p.info["memory_info"].rss / 2**20)
        except (psutil.Error, AttributeError):
            continue
    return meilleur


def taille(octets: float) -> str:
    for unite in ("o", "Ko", "Mo", "Go", "To"):
        if octets < 1024 or unite == "To":
            return f"{octets:.0f} {unite}" if unite in ("o", "Ko") else f"{octets:.1f} {unite}".replace(".", ",")
        octets /= 1024
    return ""


def debit_lisible(octets_s: float) -> str:
    return taille(octets_s) + "/s"


# ---------------------------------------------------------------- mode de charge (Lenovo et autres)

MODES_CHARGE = {"Long_Life": "conservation (charge limitée vers 80 %)", "Standard": "normale",
                "Fast": "rapide", "Adaptive": "adaptative", "Trickle": "lente"}
REGLE_UDEV = "/etc/udev/rules.d/90-aria-charge.rules"


def _fichier_mode_charge():
    from pathlib import Path
    for f in sorted(Path("/sys/class/power_supply").glob("BAT*/charge_types")):
        return f
    return None


def mode_charge() -> tuple[str | None, list[str]]:
    """(mode actuel, modes possibles), ex. ("Fast", ["Fast", "Standard", "Long_Life"]). (None, []) si absent."""
    f = _fichier_mode_charge()
    if not f:
        return None, []
    try:
        texte = f.read_text().split()
    except OSError:
        return None, []
    actuel = next((m.strip("[]") for m in texte if m.startswith("[")), None)
    return actuel, [m.strip("[]") for m in texte]


def regler_mode_charge(mode: str) -> None:
    """Change le mode de charge. PermissionError si la règle udev d'ARIA n'est pas installée."""
    f = _fichier_mode_charge()
    actuel, possibles = mode_charge()
    if not f or mode not in possibles:
        raise ValueError(f"mode « {mode} » non proposé par cette batterie")
    f.write_text(mode)


def commande_droit_charge() -> str:
    """La commande (une seule fois, avec sudo) qui permet à l'utilisateur de changer le mode de charge."""
    import getpass
    groupe = getpass.getuser()
    regle = (f'SUBSYSTEM=="power_supply", KERNEL=="BAT*", ATTR{{charge_types}}=="*", '
             f'RUN+="/bin/chgrp {groupe} /sys%p/charge_types", RUN+="/bin/chmod g+w /sys%p/charge_types"')
    return (f"echo '{regle}' | sudo tee {REGLE_UDEV} && sudo udevadm control --reload "
            f"&& sudo udevadm trigger --subsystem-match=power_supply --action=change")
