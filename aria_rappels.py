#!/usr/bin/env python3
"""
ARIA — les rappels et les minuteurs (aucun affichage ici).

    « rappelle-moi dans 10 minutes de sortir le linge »
    « rappelle-moi à 18h30 d'appeler maman »
    « minuteur 5 minutes »

Le rappel est confié à systemd (le gestionnaire du système), avec un « timer » :
il sonne même si ARIA est fermée entre-temps. À l'heure dite, systemd lance
aria_rappel.py, qui affiche une notification et dit le rappel à voix haute.
(Un redémarrage de l'ordinateur efface les rappels en attente.)

La liste des rappels est gardée dans ~/.config/cyberdeck/rappels.json.
"""

import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta

from aria_core import DOSSIER, DOSSIER_MEMOIRE, normaliser

FICHIER_RAPPELS = DOSSIER_MEMOIRE / "rappels.json"
SCRIPT = DOSSIER / "aria_rappel.py"

DECLENCHEURS = ("rappelle moi", "rappelle nous", "rappelles moi", "me rappeler", "fais moi penser",
                "fais moi penser a", "previens moi", "previens nous", "mets un rappel", "met un rappel",
                "ajoute un rappel", "cree un rappel", "un rappel", "rappel", "mets un minuteur",
                "met un minuteur", "lance un minuteur", "un minuteur", "minuteur", "timer",
                "compte a rebours", "chrono", "reveille moi", "alarme")

NOMBRES = {"un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7,
           "huit": 8, "neuf": 9, "dix": 10, "onze": 11, "douze": 12, "quinze": 15, "vingt": 20,
           "trente": 30, "quarante": 40, "quarante cinq": 45, "cinquante": 50, "soixante": 60}
UNITES = {"seconde": 1, "secondes": 1, "sec": 1, "s": 1,
          "minute": 60, "minutes": 60, "min": 60, "mn": 60,
          "heure": 3600, "heures": 3600, "h": 3600}

_NOMBRE = r"(\d+|" + "|".join(sorted(NOMBRES, key=len, reverse=True)) + r")"
_UNITE = r"(secondes?|sec|s|minutes?|min|mn|heures?|h)"


def _valeur(mot: str) -> int:
    return int(mot) if mot.isdigit() else NOMBRES[mot]


def comprendre_delai(phrase: str) -> tuple[datetime, str] | None:
    """phrase normalisée -> (heure du rappel, morceau de phrase qui donnait l'heure), ou None."""
    maintenant = datetime.now()
    # 1. Une heure précise : « à 18h30 », « à 7 h », « a 7 heures 15 », « à midi »
    if re.search(r"\ba midi\b", phrase):
        quand = maintenant.replace(hour=12, minute=0, second=0, microsecond=0)
        return (quand if quand > maintenant else quand + timedelta(days=1)), "a midi"
    m = re.search(r"\ba (\d{1,2}) ?(?:h|heures?) ?(\d{1,2})?\b", phrase)
    if m and int(m.group(1)) < 24 and int(m.group(2) or 0) < 60:
        quand = maintenant.replace(hour=int(m.group(1)), minute=int(m.group(2) or 0), second=0, microsecond=0)
        if quand <= maintenant:
            quand += timedelta(days=1)   # 8 h alors qu'il est 20 h : demain matin
        return quand, m.group(0)
    # 2. Un délai : « dans un quart d'heure », « dans une demi-heure »
    for expression, secondes in (("dans un quart d heure", 900), ("dans une demi heure", 1800),
                                 ("dans trois quarts d heure", 2700)):
        if expression in phrase:
            return maintenant + timedelta(seconds=secondes), expression
    # « dans 1 heure 30 », « dans 10 minutes », « de 3 minutes », « 5 minutes » (minuteur)
    m = re.search(rf"(?:dans |de |d |pour )?{_NOMBRE} ?{_UNITE}(?: et)?(?: {_NOMBRE}(?: ?{_UNITE})?)?\b", phrase)
    if m:
        total = _valeur(m.group(1)) * UNITES[m.group(2)]
        if m.group(3):  # « 1 heure 30 » : le 2e nombre est dans l'unité suivante
            unite2 = m.group(4) or {"h": "minutes", "heure": "minutes", "heures": "minutes",
                                    "minute": "secondes", "minutes": "secondes", "min": "secondes",
                                    "mn": "secondes"}.get(m.group(2), "minutes")
            total += _valeur(m.group(3)) * UNITES[unite2]
        if 0 < total <= 7 * 24 * 3600:
            return maintenant + timedelta(seconds=total), m.group(0)
    return None


def est_demande_de_rappel(phrase: str) -> bool:
    return any(f" {d} " in f" {phrase} " for d in DECLENCHEURS)


# « me lever » -> « te lever » : ARIA te parle, elle ne parle pas d'elle
TOI = {"me": "te", "m'": "t'", "m’": "t’", "moi": "toi", "mon": "ton", "ma": "ta", "mes": "tes",
       "je": "tu", "j'": "tu ", "mien": "tien", "mienne": "tienne"}
LIAISONS = {"de", "d'", "d’", "a", "à", "pour", "que", "qu'", "qu’", "afin", ","}


def _retirer_sequence(jetons: list[str], normes: list[str], sequence: list[str]) -> bool:
    """Retire la 1re apparition de la suite de mots (normalisés) ; vrai si trouvée."""
    mots = [i for i, n in enumerate(normes) if n]   # positions des vrais mots (pas la ponctuation)
    for k in range(len(mots) - len(sequence) + 1):
        if [normes[mots[k + j]] for j in range(len(sequence))] == sequence:
            for i in range(mots[k], mots[k + len(sequence) - 1] + 1):
                jetons[i], normes[i] = "", ""
            return True
    return False


def message_du_rappel(original: str, phrase: str, morceau_heure: str) -> str:
    """Ce qu'il faudra rappeler, pris dans la phrase d'origine (avec accents) :
    « Rappelle-moi dans 10 minutes de sortir le linge » -> « sortir le linge »."""
    jetons = re.findall(r"\w+['’]?|[^\w\s]", original)
    normes = [normaliser(j).replace(" ", "") for j in jetons]
    for declencheur in sorted(DECLENCHEURS, key=len, reverse=True):
        if _retirer_sequence(jetons, normes, declencheur.split()):
            break
    _retirer_sequence(jetons, normes, morceau_heure.split())
    _retirer_sequence(jetons, normes, ["s", "il", "te", "plait"])
    for mot in ("stp", "svp", "aria"):
        _retirer_sequence(jetons, normes, [mot])
    reste = [j for j in jetons if j]
    # On enlève la ponctuation et les petits mots de liaison au début et à la fin.
    while reste and (reste[0].lower() in LIAISONS or re.fullmatch(r"[^\w]+", reste[0])):
        reste.pop(0)
    while reste and re.fullmatch(r"[^\w]+", reste[-1]):
        reste.pop()
    reste = [TOI.get(j.lower(), j) for j in reste]
    texte = " ".join(reste)
    texte = re.sub(r"(\w['’]) ", r"\1", texte)            # « d' appeler » -> « d'appeler »
    texte = re.sub(r" ([,.;:!?)])", r"\1", texte)
    return texte.strip()


def de_ou_d(message: str) -> str:
    """« de sortir le linge », « d'appeler maman »."""
    return ("d'" if re.match(r"[aeiouyhéèêàâîôû]", message, re.IGNORECASE) else "de ") + message


# ---------------------------------------------------------------- la liste

def lire_rappels() -> list[dict]:
    """Les rappels encore à venir (ceux qui sont passés sont oubliés)."""
    try:
        rappels = json.loads(FICHIER_RAPPELS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    maintenant = time.time()
    return [r for r in rappels if r.get("quand", 0) > maintenant - 5]


def _sauver(rappels: list[dict]) -> None:
    DOSSIER_MEMOIRE.mkdir(parents=True, exist_ok=True)
    FICHIER_RAPPELS.write_text(json.dumps(rappels, indent=2, ensure_ascii=False), encoding="utf-8")


def retirer(unite: str) -> None:
    """Appelé par aria_rappel.py une fois le rappel sonné, ou quand on l'annule."""
    _sauver([r for r in lire_rappels() if r.get("unite") != unite])


def heure_lisible(quand: datetime) -> str:
    """« 18 h 40 », « demain à 8 h 00 »."""
    jour = ""
    if quand.date() != datetime.now().date():
        jour = "demain à " if quand.date() == (datetime.now() + timedelta(days=1)).date() \
            else f"le {quand:%d/%m} à "
    return f"{jour}{quand.hour} h {quand:%M}"


def quand_lisible(quand: datetime) -> str:
    """Pour une phrase : « à 20 h 16 », « demain à 7 h 00 »."""
    heure = heure_lisible(quand)
    return heure if heure.startswith(("demain", "le ")) else f"à {heure}"


# ---------------------------------------------------------------- systemd

def programmer(quand: datetime, message: str, minuteur: bool) -> str | None:
    """Confie le rappel à systemd. None si c'est fait, sinon l'erreur."""
    if not shutil.which("systemd-run"):
        return "systemd-run est introuvable : je ne peux pas programmer de rappel"
    secondes = max(1, int((quand - datetime.now()).total_seconds()))
    unite = f"aria-rappel-{int(time.time() * 1000)}"
    python = DOSSIER / ".venv" / "bin" / "python"
    commande = ["systemd-run", "--user", "--quiet", f"--unit={unite}", f"--on-active={secondes}s",
                "--timer-property=AccuracySec=1s", f"--description=Rappel d'ARIA : {message[:60]}"]
    # La notification et le son ont besoin de savoir où est l'écran et la session.
    for variable in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR",
                     "PULSE_SERVER", "HOME", "LANG"):
        if os.environ.get(variable):
            commande.append(f"--setenv={variable}={os.environ[variable]}")
    commande += [str(python if python.exists() else "/usr/bin/python3"), str(SCRIPT),
                 message, "minuteur" if minuteur else "rappel", unite]
    try:
        r = subprocess.run(commande, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    if r.returncode != 0:
        lignes = (r.stderr or r.stdout).strip().splitlines()
        return lignes[-1] if lignes else "systemd a refusé"
    rappels = lire_rappels()
    rappels.append({"unite": unite, "quand": quand.timestamp(), "message": message, "minuteur": minuteur})
    _sauver(sorted(rappels, key=lambda r: r["quand"]))
    return None


def annuler(rappel: dict) -> None:
    subprocess.run(["systemctl", "--user", "stop", f"{rappel['unite']}.timer"],
                   stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
    retirer(rappel["unite"])
