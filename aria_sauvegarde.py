#!/usr/bin/env python3
"""
ARIA — sauvegarde de la mémoire d'ARIA et du jeu vers ~/Sauvegardes (disque interne).

    python3 aria_sauvegarde.py              sauvegarde maintenant
    python3 aria_sauvegarde.py --installer  sauvegarde automatique chaque semaine (minuterie systemd)
    python3 aria_sauvegarde.py --retirer    arrête la sauvegarde automatique
    python3 aria_sauvegarde.py --etat       date et contenu de la dernière sauvegarde

Ce qui est copié :
  - la mémoire d'ARIA : ~/.config/cyberdeck (journal, souvenirs, réglages… sans aucun mot de passe) ;
  - ses portraits : ~/.local/share/cyberdeck/visage ;
  - le jeu : « Moteur de jeu » sur la partition Donnees (ou, à défaut, sur la clé Ventoy si elle
    est branchée), sans les dossiers build/, qui se reconstruisent.
La copie est incrémentale (rsync : seuls les fichiers changés sont recopiés) et ne SUPPRIME
jamais rien dans la sauvegarde, même si un fichier disparaît de la clé.
"""

import json
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent
DESTINATION = Path.home() / "Sauvegardes"
ETAT = Path.home() / ".config" / "cyberdeck" / "sauvegarde.json"
UNITES = Path.home() / ".config" / "systemd" / "user"

MEDIAS = Path("/run/media") / Path.home().name
EMPLACEMENTS_JEU = [MEDIAS / "Donnees" / "Moteur de jeu", MEDIAS / "Ventoy" / "Moteur de jeu"]


def dossier_jeu() -> Path:
    """Le dossier « Moteur de jeu » : sur Donnees depuis le déménagement, sinon sur la clé."""
    for p in EMPLACEMENTS_JEU:
        if p.is_dir():
            return p
    return EMPLACEMENTS_JEU[0]


SOURCES = [
    {"nom": "Mémoire d'ARIA", "source": Path.home() / ".config" / "cyberdeck", "cible": "aria-memoire",
     "exclus": ["aria.lock", "mail_secrets.json", "test_ecoute.wav", "sauvegarde.json"]},
    {"nom": "Visage d'ARIA", "source": Path.home() / ".local" / "share" / "cyberdeck" / "visage",
     "cible": "aria-visage", "exclus": []},
    {"nom": "Jeu (Moteur de jeu)", "source": dossier_jeu(),
     "cible": "moteur-de-jeu", "exclus": ["build/", "_deps/", "*.o", ".cache/"]},
]


def lire_etat() -> dict:
    try:
        return json.loads(ETAT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def jours_depuis_derniere() -> float | None:
    etat = lire_etat()
    if not etat.get("date"):
        return None
    return (time.time() - datetime.fromisoformat(etat["date"]).timestamp()) / 86400


def taille_dossier(chemin: Path) -> int:
    total = 0
    for f in chemin.rglob("*"):
        try:
            if f.is_file() and not f.is_symlink():
                total += f.stat().st_size
        except OSError:
            pass
    return total


def sauvegarder(afficher=print) -> dict:
    if not shutil.which("rsync"):
        raise SystemExit("Il faut rsync : sudo apt install rsync")
    DESTINATION.mkdir(exist_ok=True)
    resultats, absents = [], []
    for s in SOURCES:
        if not s["source"].is_dir():
            absents.append(s["nom"])
            afficher(f"  – {s['nom']} : introuvable ({s['source']}), ignoré")
            continue
        afficher(f"  ⟳ {s['nom']}…")
        cible = DESTINATION / s["cible"]
        commande = ["rsync", "-a", "--info=stats2", *[f"--exclude={e}" for e in s["exclus"]],
                    f"{s['source']}/", f"{cible}/"]
        r = subprocess.run(commande, capture_output=True, text=True)
        if r.returncode not in (0, 23, 24):   # 23/24 : quelques fichiers illisibles ou disparus
            afficher(f"  ✘ {s['nom']} : {r.stderr.strip()[-300:]}")
            resultats.append({"nom": s["nom"], "ok": False})
            continue
        transferes = next((l.split(":")[1].strip() for l in r.stdout.splitlines()
                           if "Number of regular files transferred" in l or "fichiers normaux transférés" in l), "?")
        afficher(f"  ✔ {s['nom']} : {transferes} fichier(s) recopié(s)")
        resultats.append({"nom": s["nom"], "ok": True, "copies": transferes})
    etat = {"date": datetime.now().isoformat(timespec="minutes"), "destination": str(DESTINATION),
            "resultats": resultats, "absents": absents, "taille": taille_dossier(DESTINATION)}
    ETAT.parent.mkdir(parents=True, exist_ok=True)
    ETAT.write_text(json.dumps(etat, indent=2, ensure_ascii=False), encoding="utf-8")
    return etat


def installer() -> None:
    UNITES.mkdir(parents=True, exist_ok=True)
    (UNITES / "aria-sauvegarde.service").write_text(
        "[Unit]\nDescription=ARIA : sauvegarde de sa mémoire et du jeu\n\n[Service]\nType=oneshot\n"
        f"ExecStart=/usr/bin/python3 {DOSSIER / 'aria_sauvegarde.py'}\nNice=10\nIOSchedulingClass=idle\n",
        encoding="utf-8")
    (UNITES / "aria-sauvegarde.timer").write_text(
        "[Unit]\nDescription=ARIA : sauvegarde chaque semaine\n\n[Timer]\nOnCalendar=weekly\n"
        "Persistent=true\nRandomizedDelaySec=1h\n\n[Install]\nWantedBy=timers.target\n", encoding="utf-8")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    subprocess.run(["systemctl", "--user", "enable", "--now", "aria-sauvegarde.timer"], check=False)
    print("✔ Sauvegarde automatique chaque semaine (si l'ordinateur était éteint, elle se fait au démarrage).")
    print("  Pour l'arrêter : python3 aria_sauvegarde.py --retirer")


def retirer() -> None:
    subprocess.run(["systemctl", "--user", "disable", "--now", "aria-sauvegarde.timer"], check=False)
    for nom in ("aria-sauvegarde.service", "aria-sauvegarde.timer"):
        (UNITES / nom).unlink(missing_ok=True)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    print("✔ Sauvegarde automatique arrêtée (les sauvegardes déjà faites restent dans ~/Sauvegardes).")


def automatique_active() -> bool:
    r = subprocess.run(["systemctl", "--user", "is-enabled", "aria-sauvegarde.timer"],
                       capture_output=True, text=True)
    return r.stdout.strip() == "enabled"


def main() -> None:
    if "--installer" in sys.argv:
        installer()
    elif "--retirer" in sys.argv:
        retirer()
    elif "--etat" in sys.argv:
        etat = lire_etat()
        if not etat:
            print("Aucune sauvegarde pour l'instant.")
        else:
            print(f"Dernière sauvegarde : {etat['date']} → {etat['destination']} ({etat['taille'] / 2**30:.1f} Go)")
            for r in etat["resultats"]:
                print(f"  {'✔' if r['ok'] else '✘'} {r['nom']}")
            for a in etat.get("absents", []):
                print(f"  – {a} : absent ce jour-là")
        print("Automatique chaque semaine :", "oui" if automatique_active() else "non")
    else:
        print(f"Sauvegarde vers {DESTINATION}")
        etat = sauvegarder()
        print(f"✔ Terminé : {etat['taille'] / 2**30:.1f} Go dans {DESTINATION}")


if __name__ == "__main__":
    main()
