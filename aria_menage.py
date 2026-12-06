#!/usr/bin/env python3
"""Assistant de ménage des disques d'ARIA.

Il mesure ce qui prend de la place et propose. Il ne touche jamais à tes fichiers :
- ARIA peut vider elle-même (après ton « oui ») ce qui se régénère tout seul :
  la corbeille, le cache de pip, les miniatures ;
- pour le reste (paquets, journaux, modèles, machines virtuelles…), elle te donne
  la commande ou le dossier, et c'est toi qui décides.

    python3 aria_menage.py      # le rapport dans le terminal
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

MAISON = Path.home()
MEDIAS = Path("/run/media") / os.environ.get("USER", MAISON.name)

# Dossiers souvent énormes qu'on cherche dans les « home » des autres partitions
# (une ancienne installation de Linux, par exemple).
GROS_SUSPECTS = ("VirtualBox VMs", ".lmstudio", ".ollama", ".docker", ".cache", ".local/share/Trash",
                 ".local/share/Steam", "Téléchargements", "Downloads", "snap", ".npm", ".var", ".gradle",
                 ".android", ".nvm", ".cargo", ".rustup", ".conda", "anaconda3", "miniconda3")


@dataclass
class Piste:
    cle: str
    nom: str
    taille: int                      # octets
    explication: str
    chemins: list[Path] = field(default_factory=list)
    auto: bool = False               # ARIA peut le faire elle-même (avec ta permission)
    commande: str = ""               # sinon : ce que tu peux lancer toi-même


def taille_de(chemin: Path, delai: int = 40) -> int:
    """Taille d'un dossier en octets (du), 0 s'il n'existe pas ou si c'est trop long."""
    if not chemin.exists():
        return 0
    if chemin.is_file():
        return chemin.stat().st_size
    try:
        r = subprocess.run(["du", "-sxb", str(chemin)], capture_output=True, text=True, timeout=delai)
        return int(r.stdout.split()[0]) if r.stdout else 0
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return 0


def lisible(octets: float) -> str:
    for unite in ("o", "Ko", "Mo", "Go", "To"):
        if octets < 1024 or unite == "To":
            return (f"{octets:.0f} {unite}" if unite in ("o", "Ko") or octets >= 100
                    else f"{octets:.1f} {unite}".replace(".", ","))
        octets /= 1024
    return ""


def _sortie(commande: list[str], delai: int = 15) -> str:
    if not shutil.which(commande[0]):
        return ""
    try:
        return subprocess.run(commande, capture_output=True, text=True, timeout=delai).stdout
    except (subprocess.TimeoutExpired, OSError):
        return ""


def corbeilles() -> list[Path]:
    trouvees = [MAISON / ".local/share/Trash"]
    if MEDIAS.is_dir():
        for point in MEDIAS.iterdir():
            c = point / f".Trash-{os.getuid()}"
            if c.is_dir():
                trouvees.append(c)
    return [c for c in trouvees if c.exists()]


def partitions_pleines(seuil: float = 90.0) -> list[tuple[Path, float, int]]:
    """(point de montage, % utilisé, octets libres) des partitions remplies à plus de `seuil` %."""
    pleines = []
    vus = set()
    for point in [Path("/"), MAISON] + (sorted(MEDIAS.iterdir()) if MEDIAS.is_dir() else []):
        try:
            st = os.statvfs(point)
        except OSError:
            continue
        if st.f_blocks == 0 or (st.f_fsid if hasattr(st, "f_fsid") else str(point)) in vus:
            continue
        vus.add(st.f_fsid if hasattr(st, "f_fsid") else str(point))
        total, libre = st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize
        pct = 100 * (total - libre) / total
        if pct >= seuil:
            pleines.append((point, pct, libre))
    return pleines


def nom_partition(point: Path) -> str:
    """Un nom parlant : l'étiquette du disque si lsblk la connaît, sinon le dossier."""
    sortie = _sortie(["findmnt", "-no", "LABEL,SOURCE", str(point)])
    if sortie.strip():
        morceaux = sortie.split()
        if len(morceaux) == 2:
            return morceaux[0]
    if point == Path("/"):
        return "le système"
    return point.name if len(point.name) < 20 else point.name[:8] + "…"


def analyser() -> list[Piste]:
    pistes: list[Piste] = []

    # --- ce qu'ARIA peut faire elle-même
    cs = corbeilles()
    t = sum(taille_de(c) for c in cs)
    if t > 50 * 2**20:
        pistes.append(Piste("corbeille", "Corbeille", t, "fichiers déjà jetés (toutes les partitions)",
                            cs, auto=True))
    pip = MAISON / ".cache/pip"
    t = taille_de(pip)
    if t > 100 * 2**20:
        pistes.append(Piste("pip", "Cache de pip", t, "paquets Python déjà installés, retéléchargés si besoin",
                            [pip], auto=True))
    mini = MAISON / ".cache/thumbnails"
    t = taille_de(mini)
    if t > 100 * 2**20:
        pistes.append(Piste("miniatures", "Miniatures", t, "aperçus d'images, recréés à l'affichage",
                            [mini], auto=True))

    # --- conseils (droits administrateur ou ton avis nécessaires)
    apt = Path("/var/cache/apt/archives")
    t = taille_de(apt)
    if t > 200 * 2**20:
        pistes.append(Piste("apt", "Paquets téléchargés (apt)", t, "copies des mises à jour déjà installées",
                            [apt], commande="sudo apt clean"))
    sortie = _sortie(["journalctl", "--disk-usage"])
    if "take up" in sortie or "occupent" in sortie:
        import re
        m = re.search(r"([\d.,]+)\s*([KMGT])", sortie)
        if m:
            t = float(m.group(1).replace(",", ".")) * 1024 ** "KMGT".index(m.group(2)) * 1024
            if t > 300 * 2**20:
                pistes.append(Piste("journaux", "Journaux système", int(t), "historique des messages du système",
                                    commande="sudo journalctl --vacuum-size=200M"))
    if shutil.which("flatpak"):
        inutiles = _sortie(["flatpak", "uninstall", "--unused", "--assumeno"], delai=30)
        if "ID" in inutiles or "Ref" in inutiles:
            pistes.append(Piste("flatpak", "Flatpak inutilisés", taille_de(Path("/var/lib/flatpak/runtime")),
                                "bibliothèques Flatpak dont plus aucune appli ne se sert (taille de tous les runtimes)",
                                commande="flatpak uninstall --unused"))
    snaps = [l.split() for l in _sortie(["snap", "list", "--all"]).splitlines() if "disabled" in l]
    if snaps:
        pistes.append(Piste("snap", f"Anciennes versions de snaps ({len(snaps)})", 0,
                            "versions désactivées gardées après une mise à jour",
                            commande="snap list --all  puis  sudo snap remove NOM --revision=N"))
    modeles = Path("/usr/share/ollama/.ollama/models")
    t = taille_de(modeles)
    if t > 2**30:
        liste = [l.split()[0] for l in _sortie(["ollama", "list"]).splitlines()[1:] if l.strip()]
        try:
            import aria_core
            config = aria_core.charger_config()
            utiles = {str(config.get(k, "")).split(":")[0] for k in ("modele", "modele_vecteurs")}
            utiles |= {str(config.get("ia_locale", {}).get(k, "")).split(":")[0] for k in ("modele", "modele_vecteurs")}
        except Exception:
            utiles = set()
        garder = [m for m in liste if m.split(":")[0] in utiles]
        inutiles = [m for m in liste if m not in garder]
        if inutiles:
            pistes.append(Piste("ollama", f"Modèles Ollama non utilisés ({len(inutiles)})", t,
                                "ARIA se sert de " + (", ".join(garder) or "?") + " ; tu peux retirer : "
                                + ", ".join(inutiles), [modeles],
                                commande="ollama rm " + " ".join(inutiles)))
    for dossier in (MAISON / "Téléchargements", MAISON / "Downloads"):
        if dossier.is_dir():
            gros = sorted((f for f in dossier.iterdir() if f.is_file() and f.stat().st_size > 200 * 2**20),
                          key=lambda f: f.stat().st_size, reverse=True)
            if gros:
                pistes.append(Piste("telechargements", f"Gros téléchargements ({dossier.name})",
                                    sum(f.stat().st_size for f in gros),
                                    "plus de 200 Mo : " + ", ".join(f.name for f in gros[:4]),
                                    gros, commande=f"ouvre le dossier {dossier.name} et trie par taille"))
    for moteur in (MEDIAS / "Donnees" / "Moteur de jeu", MEDIAS / "Ventoy" / "Moteur de jeu"):
        if not moteur.is_dir():
            continue
        builds = [p for p in moteur.glob("*/build") if p.is_dir()] + [p for p in moteur.glob("*/*/build") if p.is_dir()]
        t = sum(taille_de(b) for b in builds)
        if t > 200 * 2**20:
            pistes.append(Piste("builds", f"Compilations du moteur de jeu ({moteur.parent.name})", t,
                                "dossiers build/ recréés à la prochaine compilation (plus long la 1re fois)",
                                builds, commande="supprime les dossiers build/ des projets que tu ne compiles plus"))

    # --- les partitions pleines : leurs plus gros dossiers connus
    for point, pct, libre in partitions_pleines():
        if point in (Path("/"), MAISON):
            continue
        racines = [h for h in (point / "home").glob("*") if h.is_dir()] if (point / "home").is_dir() else [point]
        trouves = []
        for racine in racines:
            for nom in GROS_SUSPECTS:
                c = racine / nom
                if c.exists() and not c.is_symlink():
                    t = taille_de(c, delai=60)
                    if t > 2**30:
                        trouves.append((t, c))
        if (point / "swap.img").exists():
            trouves.append(((point / "swap.img").stat().st_size, point / "swap.img"))
        if trouves:
            trouves.sort(reverse=True)
            ancien = (point / "etc").is_dir() and (point / "usr").is_dir()
            pistes.append(Piste(f"partition:{point.name}",
                                f"Partition {nom_partition(point)} pleine à {pct:.0f} % ({lisible(libre)} libres)",
                                sum(t for t, _ in trouves),
                                ("c'est une ancienne installation de Linux. " if ancien else "")
                                + "Gros dossiers : " + ", ".join(f"{c.relative_to(point)} ({lisible(t)})"
                                                                for t, c in trouves[:6]),
                                [c for _, c in trouves],
                                commande="à trier toi-même (machines virtuelles, modèles, caches de l'ancien système…)"))
    pistes.sort(key=lambda p: (not p.auto, -p.taille))
    return pistes


def nettoyer(piste: Piste) -> tuple[int, str]:
    """Vide une piste « auto ». Renvoie (octets libérés, erreur éventuelle). Rien d'autre n'est jamais effacé."""
    if not piste.auto:
        return 0, "je ne fais pas ça moi-même"
    avant = sum(taille_de(c) for c in piste.chemins)
    erreur = ""
    if piste.cle == "corbeille":
        if shutil.which("gio"):
            r = subprocess.run(["gio", "trash", "--empty"], capture_output=True, text=True, timeout=600)
            erreur = r.stderr.strip()
        else:
            for c in piste.chemins:
                for sous in ("files", "info", "expunged"):
                    d = c / sous
                    if d.is_dir():
                        shutil.rmtree(d, ignore_errors=True)
                        d.mkdir(exist_ok=True)
    elif piste.cle in ("pip", "miniatures"):
        for c in piste.chemins:
            # sécurité : uniquement dans ~/.cache
            if c.resolve().is_relative_to((MAISON / ".cache").resolve()):
                shutil.rmtree(c, ignore_errors=True)
    apres = sum(taille_de(c) for c in piste.chemins)
    return max(0, avant - apres), erreur


if __name__ == "__main__":
    for i, p in enumerate(analyser(), 1):
        print(f"{i:2}. {'[auto] ' if p.auto else ''}{p.nom} — {lisible(p.taille)}\n    {p.explication}"
              + (f"\n    → {p.commande}" if p.commande else ""))
