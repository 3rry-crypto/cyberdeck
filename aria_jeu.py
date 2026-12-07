"""
ARIA ↔ ton jeu (Mana World) : elle sait où il en est et t'aide à reprendre le fil.

  - L'état du dépôt, en LECTURE SEULE (git status / log / branch) : branche, derniers commits, fichiers
    modifiés ou nouveaux. Elle ne fait jamais de commit, de checkout ni de push.
  - Tes notes de développement (« note pour mon jeu : finir la quête du marché ») :
    ~/.config/cyberdeck/notes_jeu.json, avec la branche du moment.
  - Elle voit quand le jeu tourne (son exécutable), et à la fin de la partie te propose une note.
  - Compiler (cmake --build, seulement après ton « oui ») et lancer le jeu.

Réglages : config.json › jeu (nom, dossier ; vide = « Moteur de jeu/mana-world » sur Donnees, sinon
sur la clé), executable, dossier_build, cible.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from aria_core import DOSSIER_MEMOIRE

FICHIER_NOTES = DOSSIER_MEMOIRE / "notes_jeu.json"
DEFAUTS = {"nom": "Mana World", "dossier": "", "sous_dossier": "mana-world", "executable": "build/mana",
           "dossier_build": "build", "cible": "mana",
           # les personnages, tels qu'ARIA doit en parler (config.json › jeu › personnages pour changer)
           "personnages": [
               "Écho : un personnage MASCULIN (on dit « il », « Écho », jamais « elle »). C'est le guide "
               "numérique installé dans le cyberdeck du joueur : autrefois un ingénieur de NEXUS qui a conçu "
               "les cyberdecks, mort trahi, dont la conscience vit dans chaque deck. Il tutoie le joueur. Ce "
               "n'est PAS ton opérateur : parle de lui à la 3e personne, jamais avec « tu »."]}


def personnages_texte(r: dict) -> str:
    """Pour le prompt fixe d'ARIA : qui sont les personnages du jeu (évite « elle » pour Écho)."""
    lignes = [p for p in r.get("personnages") or [] if p.strip()]
    if not lignes:
        return ""
    return (f"Les personnages de son jeu {r['nom']} (ce sont des personnages de fiction, pas lui ni toi) :\n"
            + "\n".join(f"- {p}" for p in lignes) + "\n")


class ErreurJeu(Exception):
    pass


def reglages(config: dict | None) -> dict:
    r = dict(DEFAUTS)
    r.update((config or {}).get("jeu", {}))
    # le modèle d'ARIA, transmis à Écho au lancement : un seul modèle chargé dans Ollama
    r.setdefault("modele_echo", ((config or {}).get("ia_locale") or {}).get("modele", ""))
    return r


def dossier(r: dict) -> Path | None:
    """Le dossier du dépôt du jeu (celui qui contient CMakeLists.txt)."""
    if r.get("dossier"):
        d = Path(os.path.expanduser(r["dossier"]))
        return d if d.is_dir() else None
    try:
        import aria_sauvegarde
        for base in aria_sauvegarde.EMPLACEMENTS_JEU:
            d = base / r["sous_dossier"]
            if (d / "CMakeLists.txt").exists():
                return d
    except Exception:
        pass
    return None


def copies(r: dict) -> list[dict]:
    """Le dossier principal et ses autres copies (git worktree) : [{dossier, branche, nom}]."""
    d = dossier(r)
    if d is None:
        return []
    sortie = []
    try:
        for bloc in _git(d, "worktree", "list", "--porcelain").split("\n\n"):
            chemin = re.search(r"^worktree (.+)$", bloc, re.M)
            br = re.search(r"^branch refs/heads/(.+)$", bloc, re.M)
            if chemin:
                p = Path(chemin.group(1))
                sortie.append({"dossier": p, "branche": br.group(1) if br else "?", "nom": p.name})
    except ErreurJeu:
        sortie = [{"dossier": d, "branche": "?", "nom": d.name}]
    sortie.sort(key=lambda c: c["dossier"] != d)          # le dossier principal d'abord
    return sortie


def choisir_copie(r: dict, phrase: str) -> Path | None:
    """« lance mon jeu avec Vi » → la copie dont la branche ou le dossier contient « vi » (sinon None)."""
    mots = [m for m in re.findall(r"[a-z0-9]{2,}", phrase.lower())
            if m not in {"lance", "lancer", "compile", "compiler", "recompile", "mon", "jeu", "le", "la", "avec",
                         "version", "copie", "branche", "mana", "world", "de", "du", "sur", "ouvre", "demarre", "moi"}]
    for c in copies(r)[1:] + copies(r)[:1]:
        noms = re.findall(r"[a-z0-9]+", f"{c['branche']} {c['nom']}".lower())
        if any(m in noms for m in mots):
            return c["dossier"]
    return None


def _git(d: Path, *args: str, delai: float = 10) -> str:
    """Commande git en lecture seule dans le dossier du jeu."""
    try:
        sortie = subprocess.run(["git", "-C", str(d), *args], capture_output=True, text=True, timeout=delai)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ErreurJeu(f"git ne répond pas ({e})") from e
    if sortie.returncode != 0:
        raise ErreurJeu(sortie.stderr.strip()[:200] or "erreur git")
    return sortie.stdout


def il_y_a(iso: str) -> str:
    """« il y a 5 minutes », « il y a 3 h », « hier », « il y a 4 jours », « le 12/11 »."""
    try:
        d = datetime.fromisoformat(iso)
    except ValueError:
        return ""
    maintenant = datetime.now(d.tzinfo) if d.tzinfo else datetime.now()
    s = (maintenant - d).total_seconds()
    if s < 3600:
        return f"il y a {max(1, int(s // 60))} min"
    if s < 86400 and d.date() == maintenant.date():
        return f"il y a {int(s // 3600)} h"
    jours = (maintenant.date() - d.date()).days
    if jours == 1:
        return "hier"
    if jours < 30:
        return f"il y a {jours} jours"
    return f"le {d.day:02d}/{d.month:02d}/{d.year}"


def etat(r: dict) -> dict:
    """{dossier, branche, commits:[{hash, date, quand, message}], modifies:[...], nouveaux:[...], worktrees}"""
    d = dossier(r)
    if d is None:
        raise ErreurJeu("je ne trouve pas le dossier du jeu (Donnees ou la clé sont-elles branchées ?)")
    branche = _git(d, "branch", "--show-current").strip() or "(détachée)"
    commits = []
    for ligne in _git(d, "log", "-8", "--format=%h\x1f%cI\x1f%s").splitlines():
        h, date, message = (ligne.split("\x1f") + ["", "", ""])[:3]
        commits.append({"hash": h, "date": date, "quand": il_y_a(date), "message": message})
    modifies, nouveaux = [], []
    for ligne in _git(d, "status", "--porcelain").splitlines():
        code, chemin = ligne[:2], ligne[3:]
        (nouveaux if code == "??" else modifies).append(chemin.strip('"'))
    worktrees = []
    for bloc in _git(d, "worktree", "list", "--porcelain").split("\n\n"):
        chemin = re.search(r"^worktree (.+)$", bloc, re.M)
        br = re.search(r"^branch refs/heads/(.+)$", bloc, re.M)
        if chemin and Path(chemin.group(1)) != d:
            worktrees.append({"dossier": chemin.group(1), "branche": br.group(1) if br else "?"})
    return {"dossier": str(d), "branche": branche, "commits": commits, "modifies": modifies,
            "nouveaux": nouveaux, "worktrees": worktrees}


# -- notes ---------------------------------------------------------------------

def notes() -> list[dict]:
    try:
        return json.loads(FICHIER_NOTES.read_text(encoding="utf-8")).get("notes", [])
    except (OSError, ValueError, AttributeError):
        return []


def _sauver_notes(liste: list[dict]) -> None:
    FICHIER_NOTES.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_NOTES.write_text(json.dumps({"notes": liste[-200:]}, indent=1, ensure_ascii=False), encoding="utf-8")


def ajouter_note(texte: str, branche: str = "") -> dict:
    n = {"date": datetime.now().isoformat(timespec="minutes"), "texte": texte.strip(), "branche": branche}
    liste = notes()
    liste.append(n)
    _sauver_notes(liste)
    return n


def retirer_note(index: int) -> dict | None:
    liste = notes()
    if 0 <= index < len(liste):
        n = liste.pop(index)
        _sauver_notes(liste)
        return n
    return None


# -- le jeu qui tourne -----------------------------------------------------------

def en_cours(r: dict) -> int | None:
    """Le PID du jeu s'il tourne (son exécutable, dans le dossier principal ou une autre copie), sinon None."""
    exes = {str((c["dossier"] / r["executable"]).resolve()) for c in copies(r)}
    if not exes:
        return None
    try:
        import psutil
        for p in psutil.process_iter(["exe", "pid"]):
            if p.info.get("exe") in exes:
                return p.info["pid"]
    except Exception:
        pass
    return None


class Surveillant:
    """Repère le lancement et la fin d'une partie (appelé régulièrement par verifier_alertes)."""

    def __init__(self, config: dict):
        self.r = reglages(config)
        self.pid = None
        self.debut = 0.0
        self.dernier_regard = 0.0

    def evenement(self) -> tuple[str, float] | None:
        """("debut", 0) quand le jeu démarre, ("fin", durée en s) quand il s'arrête, sinon None."""
        if time.time() - self.dernier_regard < 10:
            return None
        self.dernier_regard = time.time()
        pid = en_cours(self.r)
        if pid and not self.pid:
            self.pid, self.debut = pid, time.time()
            return "debut", 0.0
        if self.pid and not pid:
            duree = time.time() - self.debut
            self.pid = None
            return "fin", duree
        return None


# -- compiler et lancer --------------------------------------------------------------

def compiler(r: dict, progression=None, copie: Path | None = None) -> dict:
    """cmake --build (la cible du jeu). {ok, duree, erreurs:[lignes], fin:[dernières lignes]}."""
    d = copie or dossier(r)
    if d is None:
        raise ErreurJeu("dossier du jeu introuvable")
    build = d / r["dossier_build"]
    if not (build / "CMakeCache.txt").exists():
        raise ErreurJeu(f"le dossier {build} n'est pas configuré (cmake -B {r['dossier_build']})")
    commande = ["cmake", "--build", str(build), "--target", r["cible"], "-j", str(max(1, (os.cpu_count() or 2) - 2))]
    debut = time.time()
    lignes: list[str] = []
    try:
        proc = subprocess.Popen(commande, cwd=d, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    except OSError as e:
        raise ErreurJeu(f"cmake introuvable ({e})") from e
    for ligne in proc.stdout:
        lignes.append(ligne.rstrip())
        m = re.search(r"\[\s*(\d+)%\]", ligne)
        if progression and m:
            progression(f"compilation {m.group(1)} %")
    proc.wait()
    erreurs = [l for l in lignes if re.search(r"\berror\b|erreur", l, re.I)]
    return {"ok": proc.returncode == 0, "duree": time.time() - debut, "erreurs": erreurs[:12], "fin": lignes[-15:]}


def lancer(r: dict, arguments: list[str] | None = None, copie: Path | None = None) -> int:
    """Lance le jeu depuis son dossier (comme ./build/mana), détaché d'ARIA. Renvoie le PID."""
    d = copie or dossier(r)
    if d is None:
        raise ErreurJeu("dossier du jeu introuvable")
    exe = d / r["executable"]
    if not exe.exists():
        raise ErreurJeu(f"{r['executable']} n'existe pas : compile d'abord")
    env = dict(os.environ)
    if r.get("modele_echo"):
        env["MANA_ECHO_MODELE"] = r["modele_echo"]   # lu par Écho (assets/echo/reglages.txt sinon)
    # Ce que le jeu écrit (raylib, lignes « [Écho] … ») va dans un journal, pour diagnostiquer après
    # coup. Un fichier par partie ; la partie d'avant est gardée en jeu.log.1.
    JOURNAL_JEU.parent.mkdir(parents=True, exist_ok=True)
    if JOURNAL_JEU.exists():
        JOURNAL_JEU.replace(JOURNAL_JEU.with_suffix(".log.1"))
    with open(JOURNAL_JEU, "wb") as journal:
        p = subprocess.Popen([str(exe), *(arguments or [])], cwd=d, stdin=subprocess.DEVNULL,
                             stdout=journal, stderr=subprocess.STDOUT, start_new_session=True, env=env)
    return p.pid


JOURNAL_JEU = Path.home() / ".local" / "share" / "cyberdeck" / "journaux" / "jeu.log"


# -- pour le modèle et pour toi ---------------------------------------------------

def resume(e: dict, liste_notes: list[dict], court: bool = False) -> str:
    """« Branche lunetube-externe. Dernier commit il y a 5 heures : « … ». 2 fichiers modifiés. »"""
    morceaux = [f"Branche {e['branche']}."]
    if e["commits"]:
        c = e["commits"][0]
        morceaux.append(f"Dernier commit {c['quand']} : « {c['message']} ».")
    if e["modifies"]:
        morceaux.append(f"{len(e['modifies'])} fichier(s) modifié(s) pas encore commités.")
    if not court and e["nouveaux"]:
        morceaux.append(f"{len(e['nouveaux'])} fichier(s) nouveau(x) non suivi(s).")
    if liste_notes:
        morceaux.append(f"Ta dernière note : « {liste_notes[-1]['texte']} ».")
    return " ".join(morceaux)


def idees_du_plan(maxi: int = 450) -> list[str]:
    """Les idées notées pour le jeu dans PLAN.md (« 7. **Radio pirate dans Mana World** — … »), résumées."""
    try:
        lignes = (Path(__file__).parent / "PLAN.md").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    idees, courante = [], None
    for ligne in lignes:
        m = re.match(r"^\d+\. \*\*(.+?)\*\*(.*)$", ligne)
        if m:
            # seulement les idées de jeu à venir : pas les chantiers faits ou en cours (notes de travail)
            courante = [m.group(1), m.group(2).lstrip(" —-:")] \
                if (re.search(r"mana world|écho|echo|jeu", m.group(1), re.I)
                    and not re.search(r"FAIT|EN COURS", m.group(2))) else None
            if courante:
                idees.append(courante)
        elif courante is not None and ligne.startswith("   "):
            courante.append(ligne.strip(" -"))
        elif not ligne.strip() or not ligne.startswith(" "):
            courante = None
    def vers_lui(t: str) -> str:   # le plan est écrit pour lui (« ton idée ») ; pour ARIA, « toi » = elle-même
        for avant, apres in (("par toi", "par lui"), ("ton idée", "son idée"), ("tes amis", "ses amis"),
                             ("chez toi", "chez lui"), ("à toi", "à lui"), ("ton jeu", "son jeu"),
                             ("ton deck", "son deck"), ("ton ", "son "), ("tes ", "ses "), ("toi", "lui")):
            t = re.sub(rf"\b{avant}\b" if avant.strip() == avant else rf"\b{avant}", apres, t)
        return t
    return [vers_lui(f"{i[0]} : {' '.join(i[1:]).replace('**', '')}")[:maxi] for i in idees]


def contexte_modele(r: dict) -> str:
    """Une ligne pour le contexte du modèle quand tu parles de ton jeu ("" si indisponible)."""
    try:
        e = etat(r)
    except ErreurJeu:
        return ""
    commits = " ; ".join(f"« {c['message']} »" for c in e["commits"][:3])
    n = notes()[-3:]
    texte = (f"État réel de son jeu {r['nom']} (dépôt git) : branche {e['branche']}, derniers commits : {commits}"
             f"{', ' + str(len(e['modifies'])) + ' fichier(s) modifié(s) non commités' if e['modifies'] else ''}.")
    if n:
        texte += " Ses notes de développement : " + " ; ".join(f"« {x['texte']} »" for x in n) + "."
    idees = idees_du_plan()
    if idees:
        texte += (" Idées notées dans le plan (c'est tout ce que tu en sais ; ne leur ajoute rien) : "
                  + " | ".join(idees))
    return texte
