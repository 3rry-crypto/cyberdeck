#!/usr/bin/env python3
"""
ARIA — les outils : des actions sur le deck, TOUJOURS avec ta confirmation.

ARIA comprend quelques demandes précises (« baisse le son », « luminosité 40 »,
« ouvre mes documents », « verrouille l'écran », « éteins l'ordinateur »…).
Elle ne lance jamais rien d'elle-même : elle annonce ce qu'elle va faire,
demande « Je le fais ? », et n'agit que si tu réponds oui.

Ce n'est PAS le modèle de langage qui décide : la reconnaissance se fait ici,
avec des règles simples. Un petit modèle 3b qui pilote ton ordinateur, ce serait
trop risqué (il peut mal comprendre ou inventer). Le modèle sert à discuter ;
les actions passent par ce fichier, qu'on peut lire et vérifier.

Ce module ne fait aucun affichage : il renvoie une Action (ce qu'il faudrait faire),
et aria.py se charge de demander la confirmation puis d'appeler executer().
"""

import configparser
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable

from aria_core import normaliser
from pathlib import Path

DOSSIER_DECK = Path(__file__).resolve().parent


@dataclass
class Action:
    outil: str                     # nom court : volume, luminosite, dossier, verrouiller, ecran, veille…
    description: str               # ce qu'ARIA annonce : « mettre le son à 40 % »
    commande: list[str] | None     # la commande système (None si l'outil manque)
    critique: bool = False         # éteindre / redémarrer : confirmation obligatoire, toujours
    manque: str | None = None      # outil système absent : comment l'installer
    detache: bool = False          # programme qui reste ouvert (gestionnaire de fichiers)
    fonction: Callable[[], str | None] | None = None   # à la place de la commande (luminosité KDE)


# ---------------------------------------------------------------- petits outils

def _mots(phrase: str) -> set[str]:
    return set(phrase.split())


def _a(phrase: str, *expressions: str) -> bool:
    """Vrai si une des expressions (un ou plusieurs mots entiers) est dans la phrase."""
    bordee = f" {phrase} "
    return any(f" {e} " in bordee for e in expressions)


def _nombre(phrase: str) -> int | None:
    """Le premier nombre de 0 à 100 de la phrase (« mets le son à 40 % » -> 40)."""
    for mot in phrase.replace("%", " ").split():
        if mot.isdigit() and 0 <= int(mot) <= 100:
            return int(mot)
    if _a(phrase, "a fond", "au maximum", "au max", "maximum", "max"):
        return 100
    if _a(phrase, "moitie", "a la moitie"):
        return 50
    return None


def _sens(phrase: str) -> str | None:
    """« plus » ou « moins » d'après le verbe."""
    if _a(phrase, "monte", "montes", "augmente", "augmentes", "plus fort", "plus haut",
          "hausse", "plus", "remonte", "plus clair", "eclaircis",
          "monter", "augmenter", "remonter", "eclaircir"):
        return "plus"
    if _a(phrase, "baisse", "baisses", "diminue", "diminues", "moins fort", "moins",
          "plus bas", "reduis", "assombris", "plus sombre",
          "baisser", "diminuer", "reduire", "assombrir"):
        return "moins"
    return None


# ---------------------------------------------------------------- le son

def _volume(phrase: str, pas: int) -> Action | None:
    if not _a(phrase, "le son", "du son", "ton son", "volume", "le volume", "du volume"):
        return None
    if _a(phrase, "coupe", "couper", "mute", "muet", "eteins", "eteindre", "desactive", "desactiver"):
        reglage, texte = "muet", "couper le son"
    elif _a(phrase, "remets", "remettre", "reactive", "reactiver", "active", "activer",
                      "rallume", "rallumer", "unmute"):
        reglage, texte = "actif", "remettre le son"
    else:
        n, s = _nombre(phrase), _sens(phrase)
        if n is not None and s is not None and _a(phrase, f"de {n}"):   # « baisse le son de 20 »
            pas, n = n, None
        if n is not None:
            reglage, texte = n, f"mettre le son à {n} %"
        elif s is not None:
            reglage = f"+{pas}" if s == "plus" else f"-{pas}"
            texte = f"{'monter' if s == 'plus' else 'baisser'} le son de {pas} %"
        else:
            return None

    if shutil.which("wpctl"):          # PipeWire (Kubuntu récent)
        cible = "@DEFAULT_AUDIO_SINK@"
        if reglage in ("muet", "actif"):
            cmd = ["wpctl", "set-mute", cible, "1" if reglage == "muet" else "0"]
        elif isinstance(reglage, int):
            cmd = ["wpctl", "set-volume", "-l", "1.0", cible, f"{reglage / 100:.2f}"]
        else:
            cmd = ["wpctl", "set-volume", "-l", "1.0", cible, f"{reglage[1:]}%{reglage[0]}"]
    elif shutil.which("pactl"):        # PulseAudio
        cible = "@DEFAULT_SINK@"
        if reglage in ("muet", "actif"):
            cmd = ["pactl", "set-sink-mute", cible, "1" if reglage == "muet" else "0"]
        else:
            cmd = ["pactl", "set-sink-volume", cible, f"{reglage}%"]
    elif shutil.which("amixer"):       # ALSA seul
        if reglage in ("muet", "actif"):
            cmd = ["amixer", "-q", "sset", "Master", "mute" if reglage == "muet" else "unmute"]
        elif isinstance(reglage, int):
            cmd = ["amixer", "-q", "sset", "Master", f"{reglage}%"]
        else:
            cmd = ["amixer", "-q", "sset", "Master", f"{reglage[1:]}%{reglage[0]}"]
    else:
        return Action("volume", texte, None, manque="sudo apt install wireplumber (ou pulseaudio-utils)")
    return Action("volume", texte, cmd)


# ---------------------------------------------------------------- la luminosité

def _luminosite(phrase: str, pas: int) -> Action | None:
    # « humilité » : ce que Whisper entend parfois quand on dit « luminosité » (avec un nombre
    # ou « baisse / monte », sinon on ne fait rien, voir plus bas).
    if not _a(phrase, "luminosite", "luminosites", "lumiere", "lumiere de l ecran", "eclairage",
              "humilite", "luminosite de l ecran"):
        return None
    n, s = _nombre(phrase), _sens(phrase)
    if _a(phrase, "minimum", "au min", "au plus bas"):
        n = 5
    if n is not None and s is not None and _a(phrase, f"de {n}"):       # « baisse la luminosité de 20 »
        pas, n = n, None
    if n is not None:
        n = max(n, 5)  # jamais 0 : l'écran deviendrait noir
        cible, ecart, texte = n, None, f"mettre la luminosité à {n} %"
    elif s is not None:
        cible, ecart = None, (pas if s == "plus" else -pas)
        texte = f"{'augmenter' if s == 'plus' else 'baisser'} la luminosité de {pas} %"
    else:
        return None
    if not shutil.which("busctl") and not shutil.which("brightnessctl"):
        return Action("luminosite", texte, None, manque="sudo apt install brightnessctl")
    return Action("luminosite", texte, ["luminosite", str(cible if cible is not None else ecart)],
                  fonction=lambda: regler_luminosite(cible, ecart))


# Trois façons de régler l'écran, essayées dans l'ordre :
#  1. KDE Plasma 6 (service « ScreenBrightness ») : aucun droit spécial, affiche le curseur de KDE ;
#  2. l'ancien service de KDE (Plasma 5 et premières versions de Plasma 6) ;
#  3. brightnessctl : il faut être dans le groupe « video ».
# On parle à KDE par D-Bus (le « bus de messages » du bureau) avec busctl, fourni par systemd.

_erreur_busctl = ""   # le dernier message d'erreur de busctl (pour expliquer un échec)


def _busctl(*args: str, systeme: bool = False) -> str | None:
    """Envoie un message D-Bus (au bureau KDE, ou au système si systeme=True).
    Renvoie la réponse (« i 255 »…), ou None en cas d'échec."""
    if not shutil.which("busctl"):
        return None
    try:
        r = subprocess.run(["busctl", "--system" if systeme else "--user", *args], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        global _erreur_busctl
        lignes = (r.stderr or r.stdout).strip().splitlines()
        _erreur_busctl = lignes[-1] if lignes else ""
        return None
    return r.stdout.strip()


def _entier(reponse: str | None) -> int | None:
    """« i 255 » -> 255"""
    if reponse:
        morceaux = reponse.split()
        if len(morceaux) >= 2 and morceaux[1].lstrip("-").isdigit():
            return int(morceaux[1])
    return None


def _calculer(actuel: int, maxi: int, cible: int | None, ecart: int | None) -> int:
    pourcent = cible if cible is not None else round(actuel * 100 / maxi) + ecart
    pourcent = min(100, max(5, pourcent))  # jamais 0 : l'écran deviendrait noir
    return max(1, round(maxi * pourcent / 100))


def _luminosite_kde6(cible, ecart) -> bool:
    service = "org.kde.ScreenBrightness"
    ecrans = re.findall(r'"([^"]+)"', _busctl("get-property", service, "/org/kde/ScreenBrightness",
                                              service, "DisplaysDBusNames") or "")
    reussi = False
    for ecran in ecrans:
        chemin, interface = f"/org/kde/ScreenBrightness/{ecran}", f"{service}.Display"
        maxi = _entier(_busctl("get-property", service, chemin, interface, "MaxBrightness"))
        actuel = _entier(_busctl("get-property", service, chemin, interface, "Brightness"))
        if not maxi or actuel is None:
            continue
        valeur = _calculer(actuel, maxi, cible, ecart)
        if _busctl("call", service, chemin, interface, "SetBrightness", "iu", str(valeur), "0") is not None:
            reussi = True
    return reussi


def _luminosite_kde5(cible, ecart) -> bool:
    service = "org.kde.Solid.PowerManagement"
    chemin = "/org/kde/Solid/PowerManagement/Actions/BrightnessControl"
    interface = "org.kde.Solid.PowerManagement.Actions.BrightnessControl"
    maxi = _entier(_busctl("call", service, chemin, interface, "brightnessMax"))
    actuel = _entier(_busctl("call", service, chemin, interface, "brightness"))
    if not maxi or actuel is None:
        return False
    valeur = _calculer(actuel, maxi, cible, ecart)
    return _busctl("call", service, chemin, interface, "setBrightness", "i", str(valeur)) is not None


DOSSIER_RETROECLAIRAGE = Path("/sys/class/backlight")


def _retroeclairage() -> Path | None:
    """Le réglage de l'écran fourni par le noyau (/sys/class/backlight/intel_backlight…).
    S'il y en a plusieurs, on préfère « firmware », puis « platform », puis « raw »."""
    try:
        appareils = [a for a in DOSSIER_RETROECLAIRAGE.iterdir() if (a / "max_brightness").exists()]
    except OSError:
        return None
    ordre = {"firmware": 0, "platform": 1, "raw": 2}

    def rang(a: Path) -> int:
        try:
            return ordre.get((a / "type").read_text().strip(), 3)
        except OSError:
            return 3
    return min(appareils, key=rang) if appareils else None


_erreur_logind = ""


def _session_graphique() -> list[str]:
    """Les sessions logind à essayer, la session graphique (celle qui a l'écran) en premier.
    « session/auto » ne suffit pas : depuis Konsole, elle tombe parfois sur une session
    sans écran (« Your session has no seat »)."""
    chemins = []
    # 1. Mes sessions qui ont un poste (« seat0 » : un vrai écran et un clavier).
    #    Une session de bureau à distance (Chrome Remote Desktop…) n'en a pas.
    liste = _busctl("call", "org.freedesktop.login1", "/org/freedesktop/login1",
                    "org.freedesktop.login1.Manager", "ListSessions", systeme=True) or ""
    # réponse : a(susso) 3 "1" 1000 "j3rry" "" "/org/…/session/_31" "16" 1000 "j3rry" "seat0" "/org/…/session/_316" …
    for _id, uid, _nom, poste, chemin in re.findall(
            r'"([^"]*)" (\d+) "([^"]*)" "([^"]*)" "(/org/freedesktop/login1/session/[^"]+)"', liste):
        if poste and int(uid) == os.getuid():
            chemins.append(chemin)
    # 2. La session « d'affichage » de l'utilisateur, puis celle du programme lui-même.
    reponse = _busctl("get-property", "org.freedesktop.login1", "/org/freedesktop/login1/user/self",
                      "org.freedesktop.login1.User", "Display", systeme=True) or ""
    chemins += re.findall(r'"(/org/freedesktop/login1/session/[^"]+)"', reponse)
    chemins.append("/org/freedesktop/login1/session/auto")
    return list(dict.fromkeys(chemins))   # sans doublon, dans l'ordre


def _luminosite_logind(cible, ecart) -> bool:
    """Par systemd-logind : il autorise la personne connectée à régler son écran,
    sans mot de passe ni groupe spécial (c'est ce qu'utilise brightnessctl quand il le peut)."""
    appareil = _retroeclairage()
    if appareil is None:
        return False
    try:
        maxi = int((appareil / "max_brightness").read_text())
        actuel = int((appareil / "brightness").read_text())
    except (OSError, ValueError):
        return False
    if maxi <= 0:
        return False
    valeur = _calculer(actuel, maxi, cible, ecart)
    global _erreur_logind
    for session in _session_graphique():
        if _busctl("call", "org.freedesktop.login1", session, "org.freedesktop.login1.Session",
                   "SetBrightness", "ssu", "backlight", appareil.name, str(valeur),
                   systeme=True) is not None:
            _erreur_logind = ""
            return True
    _erreur_logind = _erreur_busctl or "refus sans message"
    return False


def regler_luminosite(cible: int | None, ecart: int | None) -> str | None:
    """cible : pourcentage voulu (40), ou ecart : +10 / -10. None si c'est fait, sinon l'erreur."""
    if _luminosite_kde6(cible, ecart) or _luminosite_kde5(cible, ecart) or _luminosite_logind(cible, ecart):
        return None
    if _retroeclairage() is None:
        return ("je ne trouve aucun réglage de luminosité pour cet écran (rien dans "
                "/sys/class/backlight) : le noyau ne le propose pas")
    systemd = f" ; systemd a refusé : « {_erreur_logind} »" if _erreur_logind else ""
    if not shutil.which("brightnessctl"):
        return f"KDE ne répond pas{systemd}, et brightnessctl n'est pas installé"
    reglage = f"{cible}%" if cible is not None else (f"+{ecart}%" if ecart > 0 else f"{-ecart}%-")
    try:
        r = subprocess.run(["brightnessctl", "-q", "set", reglage], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    if r.returncode == 0:
        return None
    message = (r.stderr or r.stdout).strip()
    if "permission" in message.lower():
        return (f"KDE ne répond pas{systemd}, et brightnessctl n'a pas le droit. Solution : une seule "
                "fois, dans un terminal : sudo usermod -aG video $USER  puis déconnecte-toi et reconnecte-toi")
    lignes = message.splitlines()
    return lignes[-1] if lignes else f"code de sortie {r.returncode}"


# ---------------------------------------------------------------- les dossiers

# mot dit -> (nom XDG, dossier par défaut, nom affiché)
DOSSIERS = {
    "documents": ("DOCUMENTS", "Documents", "tes documents"),
    "telechargements": ("DOWNLOAD", "Téléchargements", "tes téléchargements"),
    "images": ("PICTURES", "Images", "tes images"),
    "photos": ("PICTURES", "Images", "tes images"),
    "musique": ("MUSIC", "Musique", "ta musique"),
    "musiques": ("MUSIC", "Musique", "ta musique"),
    "videos": ("VIDEOS", "Vidéos", "tes vidéos"),
    "bureau": ("DESKTOP", "Bureau", "ton bureau"),
}


def _dossier_xdg(nom: str, defaut: str) -> Path:
    """Le vrai dossier (« Téléchargements », « Downloads »… selon la langue du système)."""
    if shutil.which("xdg-user-dir"):
        try:
            sortie = subprocess.run(["xdg-user-dir", nom], capture_output=True, text=True,
                                    stdin=subprocess.DEVNULL, timeout=3).stdout.strip()
            if sortie:
                return Path(sortie)
        except (OSError, subprocess.SubprocessError):
            pass
    return Path.home() / defaut


def _dossier(phrase: str) -> Action | None:
    if not _a(phrase, "ouvre", "ouvrir", "montre", "affiche", "va dans"):
        return None
    chemin = texte = None
    for mot, (xdg, defaut, affiche) in DOSSIERS.items():
        if _a(phrase, mot):
            chemin, texte = _dossier_xdg(xdg, defaut), affiche
            break
    if chemin is None and _a(phrase, "dossier du deck", "dossier d aria", "dossier cyberdeck",
                             "dossier du cyberdeck"):
        chemin, texte = DOSSIER_DECK, "le dossier du deck"
    if chemin is None and _a(phrase, "dossier personnel", "mon dossier", "ma maison", "home"):
        chemin, texte = Path.home(), "ton dossier personnel"
    if chemin is None:
        return None
    description = f"ouvrir {texte} ({chemin})"
    if not shutil.which("xdg-open"):
        return Action("dossier", description, None, manque="sudo apt install xdg-utils")
    if not chemin.is_dir():
        return Action("dossier", description, None, manque=f"le dossier {chemin} n'existe pas")
    return Action("dossier", description, ["xdg-open", str(chemin)], detache=True)


# ---------------------------------------------------------------- l'écran et l'alimentation

OBJETS_MACHINE = ("ordinateur", "ordi", "pc", "deck", "cyberdeck", "machine", "portable", "systeme")


def _ecran(phrase: str) -> Action | None:
    if _a(phrase, "verrouille", "verrouiller", "verrouilles", "bloque l ecran", "lock"):
        if shutil.which("loginctl"):
            return Action("verrouiller", "verrouiller la session", ["loginctl", "lock-session"])
        return Action("verrouiller", "verrouiller la session", None, manque="loginctl introuvable (systemd)")
    if _a(phrase, "l ecran", "ecran") and _a(phrase, "eteins", "eteindre", "coupe", "en veille"):
        if shutil.which("kscreen-doctor"):     # KDE Plasma (Wayland ou X11)
            return Action("ecran", "éteindre l'écran (une touche le rallume)",
                          ["kscreen-doctor", "--dpms", "off"])
        if shutil.which("xset"):               # X11
            return Action("ecran", "éteindre l'écran (une touche le rallume)",
                          ["xset", "dpms", "force", "off"])
        return Action("ecran", "éteindre l'écran", None, manque="kscreen-doctor introuvable")
    return None


def _alimentation(phrase: str) -> Action | None:
    if not _a(phrase, *OBJETS_MACHINE):
        return None
    if _a(phrase, "redemarre", "redemarrer", "redemarres", "relance", "relancer", "reboot"):
        return Action("redemarrer", "REDÉMARRER l'ordinateur (les programmes ouverts seront fermés)",
                      ["systemctl", "reboot"], critique=True)
    if _a(phrase, "eteins", "eteindre", "eteint", "arrete", "arreter", "shutdown"):
        return Action("eteindre", "ÉTEINDRE l'ordinateur (les programmes ouverts seront fermés)",
                      ["systemctl", "poweroff"], critique=True)
    if _a(phrase, "veille", "suspend", "endors"):
        return Action("veille", "mettre l'ordinateur en veille", ["systemctl", "suspend"])
    return None


# ---------------------------------------------------------------- les applications installées

# Chaque application installée a une fiche « .desktop » (celle qu'utilise le menu de KDE) :
# son nom, son nom en français, sa description et la commande pour la lancer.
# ARIA ne lance QUE des applications qui ont une fiche : jamais une commande inventée.

def _dossiers_applications() -> list[Path]:
    maison = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    systeme = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    dossiers = [maison] + [Path(d) for d in systeme.split(":") if d]
    dossiers += [maison / "flatpak/exports/share", Path("/var/lib/flatpak/exports/share")]
    resultat = [d / "applications" for d in dossiers]
    resultat.append(Path("/var/lib/snapd/desktop/applications"))
    return list(dict.fromkeys(resultat))


@dataclass
class Application:
    nom: str             # « Firefox », ou le nom français s'il existe
    description: str     # « Navigateur web »
    fiche: Path
    mots: set[str]       # tous les noms possibles, normalisés : {"firefox", "firefox web browser"…}
    exec_: str


def lister_applications() -> list[Application]:
    """Toutes les applications visibles dans le menu, sans doublon (une fiche de ~/.local
    remplace celle du système qui porte le même nom de fichier)."""
    vues: dict[str, Application] = {}
    for dossier in _dossiers_applications():
        try:
            fiches = sorted(dossier.rglob("*.desktop"))
        except OSError:
            continue
        for fiche in fiches:
            identifiant = fiche.name
            if identifiant in vues:
                continue
            lecteur = configparser.RawConfigParser(interpolation=None, strict=False)
            lecteur.optionxform = str  # garder « Name[fr] » tel quel
            try:
                lecteur.read(fiche, encoding="utf-8")
                e = lecteur["Desktop Entry"]
            except (configparser.Error, KeyError, OSError, UnicodeDecodeError):
                continue
            if (e.get("Type") != "Application" or e.get("NoDisplay", "").lower() == "true"
                    or e.get("Hidden", "").lower() == "true" or e.get("Terminal", "").lower() == "true"
                    or not e.get("Exec")):
                vues[identifiant] = None  # masquée : elle cache aussi les fiches du même nom
                continue
            nom = e.get("Name[fr]") or e.get("Name") or fiche.stem
            mots = {normaliser(n) for n in (e.get("Name"), e.get("Name[fr]"), fiche.stem.split(".")[-1])
                    if n}
            description = e.get("GenericName[fr]") or e.get("Comment[fr]") or e.get("GenericName") or ""
            vues[identifiant] = Application(nom, description, fiche, mots, e.get("Exec"))
    return sorted((a for a in vues.values() if a), key=lambda a: normaliser(a.nom))


# Mots à enlever autour du nom : « tu peux lancer l'application Firefox stp »
MOTS_AUTOUR = {"le", "la", "l", "les", "un", "une", "mon", "ma", "mes", "moi", "nous", "stp", "svp",
               "s", "il", "te", "plait", "application", "appli", "app", "logiciel", "programme",
               "jeu", "please", "maintenant", "vite", "aria", "tu", "peux", "pourrais", "veux", "bien"}
VERBES_LANCER = ("lance", "lancer", "lances", "demarre", "demarrer", "demarres", "execute", "executer")
VERBES_OUVRIR = ("ouvre", "ouvrir", "ouvres")   # « ouvre ton journal » n'est pas une application


def cible_a_lancer(phrase: str) -> tuple[str, str]:
    """« tu peux lancer firefox stp » -> ("lancer", "firefox") ; ("", "") sans verbe de lancement."""
    mots = phrase.split()
    for i, mot in enumerate(mots):
        if mot in VERBES_LANCER or mot in VERBES_OUVRIR:
            reste = [m for m in mots[i + 1:] if m not in MOTS_AUTOUR]
            return mot, " ".join(reste)
    return "", ""


def trouver_application(cible: str, applications: list[Application]) -> list[Application]:
    """Les applications qui correspondent, les meilleures d'abord :
    nom exact > nom qui commence par la cible > un mot du nom > la description."""
    if not cible:
        return []
    classees = []
    for a in applications:
        if cible in a.mots:
            score = 4
        elif any(m.startswith(cible) for m in a.mots):
            score = 3
        elif any(cible in m.split() for m in a.mots):
            score = 2
        elif len(cible) > 3 and cible in normaliser(a.description).split():
            score = 1
        else:
            continue
        classees.append((score, a))
    if not classees:
        return []
    meilleur = max(s for s, _ in classees)
    return [a for s, a in sorted(classees, key=lambda x: (-x[0], len(x[1].nom))) if s == meilleur]


def commande_application(app: Application) -> list[str]:
    """gio lance la fiche exactement comme le menu ; sinon, on lit la ligne Exec nous-mêmes."""
    if shutil.which("gio"):
        return ["gio", "launch", str(app.fiche)]
    morceaux = [m for m in shlex.split(app.exec_) if not re.fullmatch(r"%[a-zA-Z]", m)]
    return [re.sub(r"%[a-zA-Z]", "", m) for m in morceaux]


# ---------------------------------------------------------------- l'ensemble

class Outils:
    def __init__(self, reglages: dict):
        self.actifs = reglages.get("actifs", True)
        self.pas = int(reglages.get("pas", 10))
        # Outils qu'on accepte de lancer sans demander (ex. ["volume"]). Jamais éteindre/redémarrer.
        self.sans_confirmation = set(reglages.get("sans_confirmation", []))
        self.programmes_config: set[str] = set()   # gérés par la commande « lancer » de config.json
        self._applications: list[Application] | None = None

    def applications(self, relire: bool = False) -> list[Application]:
        if self._applications is None or relire:
            self._applications = lister_applications()
        return self._applications

    def _application(self, phrase: str) -> Action | None:
        verbe, cible = cible_a_lancer(phrase)
        if not cible or cible in self.programmes_config or cible.isdigit():
            return None   # « lance le moniteur », « lance 2 » : les programmes de config.json
        trouvees = trouver_application(cible, self.applications())
        if not trouvees:   # installée depuis le démarrage d'ARIA ?
            trouvees = trouver_application(cible, self.applications(relire=True))
        if not trouvees:
            if verbe in VERBES_OUVRIR:
                return None   # « ouvre ton journal » : pas une application, on laisse les commandes
            return Action("application", f"lancer « {cible} »", None,
                          manque=f"je ne trouve aucune application « {cible} » installée "
                                 "(dis « mes applications » pour voir la liste)")
        app = trouvees[0]
        autres = ""
        if len(trouvees) > 1:
            autres = f" ; j'ai aussi trouvé : {', '.join(a.nom for a in trouvees[1:4])}"
        description = f"lancer {app.nom}" + (f" ({app.description})" if app.description else "") + autres
        return Action("application", description, commande_application(app), detache=True)

    def comprendre(self, phrase: str) -> Action | None:
        """phrase : déjà normalisée (minuscules, sans accents). None si ce n'est pas une action."""
        if not self.actifs:
            return None
        if phrase.startswith(("comment ", "pourquoi ", "est ce que tu sais ")):
            return None  # « comment baisser le son ? » : une question, pas un ordre
        for lire in (lambda p: _alimentation(p), lambda p: _ecran(p),
                     lambda p: _volume(p, self.pas), lambda p: _luminosite(p, self.pas),
                     lambda p: _dossier(p), lambda p: self._application(p)):
            action = lire(phrase)
            if action:
                return action
        return None

    def faut_confirmer(self, action: Action) -> bool:
        return action.critique or action.outil not in self.sans_confirmation

    @staticmethod
    def executer(action: Action) -> str | None:
        """Lance la commande. None si tout va bien, sinon le message d'erreur."""
        if action.commande is None:
            return action.manque or "outil indisponible"
        if action.fonction is not None:
            return action.fonction()
        try:
            if action.detache:
                subprocess.Popen(action.commande, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
                return None
            r = subprocess.run(action.commande, stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as e:
            return str(e)
        if r.returncode != 0:
            lignes = (r.stderr or r.stdout).strip().splitlines()
            return lignes[-1] if lignes else f"code de sortie {r.returncode}"
        return None


# Réponses acceptées comme « oui » (déjà normalisées)
OUI = {"o", "oui", "ouais", "ouai", "ok", "okay", "yes", "y", "go", "confirme", "confirmer",
       "vas y", "va y", "d accord", "daccord", "fais le", "c est bon", "bien sur", "oui vas y",
       "oui oui", "oui stp", "oui merci", "carrement", "absolument", "exactement", "parfait"}


def est_oui(reponse: str) -> bool:
    """reponse : normalisée. Dans le doute, c'est non."""
    if not reponse or _a(reponse, "non", "pas", "annule", "stop", "attends", "surtout pas"):
        return False
    return reponse in OUI or reponse.split()[0] in {"oui", "ok", "o", "ouais", "yes", "go"} \
        or reponse.startswith(("vas y", "d accord", "fais le"))
