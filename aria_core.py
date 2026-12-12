#!/usr/bin/env python3
"""
ARIA — le « cerveau » partagé (aucun affichage ici).

Tout ce qui ne dépend pas de l'interface vit dans ce fichier :
  - configuration, mémoire et journal (fichiers JSON) ;
  - capteurs du système et alertes (niveau 2) ;
  - dialogue avec le modèle local via Ollama (niveau 3), en flux continu ;
  - petits outils de texte (normaliser, contient).

aria.py (terminal classique) et aria_tui.py (Textual) importent ce module.
Une future interface (Qt, voix…) n'aura qu'à faire de même.
Dépendance : psutil  (sudo apt install python3-psutil)
"""

import fcntl
import json
import os
import re
import socket
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import psutil

# --------------------------------------------------------------------------
# Configuration et mémoire
# --------------------------------------------------------------------------

DOSSIER = Path(__file__).resolve().parent
FICHIER_CONFIG = DOSSIER / "config.json"
DOSSIER_MEMOIRE = Path.home() / ".config" / "cyberdeck"
FICHIER_MEMOIRE = DOSSIER_MEMOIRE / "memoire.json"
# Réglages personnels (éditeur de personnalité) : HORS du dépôt, ils s'ajoutent à config.json.
FICHIER_REGLAGES_PERSO = DOSSIER_MEMOIRE / "reglages_perso.json"
FICHIER_JOURNAL = DOSSIER_MEMOIRE / "journal.json"
TAILLE_MAX_JOURNAL = 500  # entrées conservées (ARIA n'en relit que quelques-unes à la fois)

VERSION = "0.51.3"


def utiliser_venv() -> None:
    """Si ./installer_voix.sh a créé le dossier .venv/, ARIA se relance toute seule avec
    le Python de ce dossier (celui qui contient Piper et Whisper). Rien à changer dans
    tes habitudes : « python3 aria_tui.py » suffit toujours."""
    venv = DOSSIER / ".venv"
    python_venv = venv / "bin" / "python"
    if python_venv.exists() and Path(sys.prefix).resolve() != venv.resolve():
        os.execv(str(python_venv), [str(python_venv), *sys.argv])


_verrou = None  # fichier gardé ouvert tant qu'ARIA tourne


def verrouiller_instance() -> bool:
    """Empêche de lancer deux ARIA en même temps.
    Deux ARIA ont chacune leur copie du journal : celle qui enregistre en dernier
    effacerait les souvenirs écrits par l'autre. Renvoie False si une ARIA tourne déjà.
    Le verrou disparaît tout seul quand ARIA s'arrête, même après un plantage."""
    global _verrou
    DOSSIER_MEMOIRE.mkdir(parents=True, exist_ok=True)
    _verrou = open(DOSSIER_MEMOIRE / "aria.lock", "a+")
    try:
        fcntl.flock(_verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    _verrou.seek(0)
    _verrou.truncate()
    _verrou.write(str(os.getpid()))
    _verrou.flush()
    return True


MESSAGE_DEJA_LANCEE = ("ARIA est déjà en marche dans une autre fenêtre.\n"
                       "Une seule ARIA à la fois, sinon elles effaceraient le journal l'une de l'autre.\n"
                       "Pour voir laquelle tourne :  pgrep -af aria")


def _fusionner(base: dict, ajout: dict) -> dict:
    for cle, valeur in ajout.items():
        if isinstance(valeur, dict) and isinstance(base.get(cle), dict):
            _fusionner(base[cle], valeur)
        else:
            base[cle] = valeur
    return base


def lire_reglages_perso() -> dict:
    try:
        return json.loads(FICHIER_REGLAGES_PERSO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def sauver_reglages_perso(reglages: dict) -> None:
    DOSSIER_MEMOIRE.mkdir(parents=True, exist_ok=True)
    FICHIER_REGLAGES_PERSO.write_text(json.dumps(reglages, indent=2, ensure_ascii=False) + "\n",
                                      encoding="utf-8")


def charger_config() -> dict:
    """config.json (dans le dépôt), complété par les réglages personnels de l'éditeur de personnalité."""
    with open(FICHIER_CONFIG, encoding="utf-8") as f:
        return _fusionner(json.load(f), lire_reglages_perso())


def charger_memoire() -> dict:
    """La mémoire persiste entre les démarrages (nom de l'utilisateur, etc.)."""
    if FICHIER_MEMOIRE.exists():
        try:
            return json.loads(FICHIER_MEMOIRE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"utilisateur": None, "demarrages": 0, "dernier_demarrage": None}


def charger_journal() -> list[dict]:
    """Le journal : un résumé par session de discussion, du plus ancien au plus récent."""
    if FICHIER_JOURNAL.exists():
        try:
            return json.loads(FICHIER_JOURNAL.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return []


def sauver_journal(journal: list[dict]) -> None:
    DOSSIER_MEMOIRE.mkdir(parents=True, exist_ok=True)
    FICHIER_JOURNAL.write_text(
        json.dumps(journal[-TAILLE_MAX_JOURNAL:], indent=2, ensure_ascii=False), encoding="utf-8"
    )


def date_lisible(iso: str) -> str:
    """'2026-12-03T22:30' -> '03/12/2026'"""
    try:
        return datetime.fromisoformat(iso).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return "date inconnue"


def sauver_memoire(memoire: dict) -> None:
    DOSSIER_MEMOIRE.mkdir(parents=True, exist_ok=True)
    FICHIER_MEMOIRE.write_text(
        json.dumps(memoire, indent=2, ensure_ascii=False), encoding="utf-8"
    )

# --------------------------------------------------------------------------
# Niveau 2 : capteurs du système
# --------------------------------------------------------------------------

def lire_capteurs() -> dict:
    """Lit l'état réel de la machine. Chaque capteur peut être absent (None)."""
    c = {}

    c["cpu"] = psutil.cpu_percent(interval=0.3)
    c["ram"] = psutil.virtual_memory().percent
    c["disque"] = psutil.disk_usage("/").percent

    bat = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    c["batterie"] = round(bat.percent) if bat else None
    c["secteur"] = bat.power_plugged if bat else None
    c["autonomie"] = None   # secondes restantes sur batterie, si le système sait l'estimer
    if bat and not bat.power_plugged and bat.secsleft not in (psutil.POWER_TIME_UNLIMITED,
                                                               psutil.POWER_TIME_UNKNOWN):
        c["autonomie"] = int(bat.secsleft)

    c["temperature"] = None
    try:
        temps = psutil.sensors_temperatures()
        for nom in ("coretemp", "k10temp", "acpitz", "cpu_thermal"):
            if temps.get(nom):
                c["temperature"] = round(max(t.current for t in temps[nom]))
                break
    except (AttributeError, OSError):
        pass

    c["reseau"] = None
    for interface, adresses in psutil.net_if_addrs().items():
        if interface == "lo":
            continue
        stats = psutil.net_if_stats().get(interface)
        for a in adresses:
            if a.family == socket.AF_INET and stats and stats.isup:
                c["reseau"] = f"{interface} ({a.address})"
                break
        if c["reseau"]:
            break

    c["allume_depuis"] = int(time.time() - psutil.boot_time())
    return c


def duree_lisible(secondes: int) -> str:
    h, reste = divmod(secondes, 3600)
    m = reste // 60
    return f"{h} h {m:02d} min" if h else f"{m} min"


# --------------------------------------------------------------------------
# Le bilan surveillé : ce qui demande ton attention, avec un conseil
# --------------------------------------------------------------------------

SURVEILLANCE_DEFAUT = {
    "active": True,
    "batterie": [25, 15, 8],    # paliers d'alerte (le dernier = critique, rappelé régulièrement)
    "batterie_pleine": 100,     # « tu peux débrancher » (null pour ne jamais le dire)
    "ram": 90,
    "disque": 90,
    "temperature": 85,
    "cpu": 90,                  # processeur au-dessus de ce seuil…
    "cpu_duree": 60,            # … pendant tant de secondes d'affilée
    "rappel_critique_minutes": 5,
    "notification": True,       # notification du bureau en plus de la voix
}

ORDRE_NIVEAUX = {"info": 0, "attention": 1, "critique": 2}


def plus_gros_processus(selon: str) -> tuple[str, float] | None:
    """Le programme (de l'utilisateur) qui prend le plus de mémoire (Go) ou de processeur (%)."""
    totaux: dict[str, float] = {}
    moi = os.getuid()
    for p in psutil.process_iter(["name", "uids", "memory_info"]):
        try:
            if p.info["uids"] is None or p.info["uids"].real != moi:
                continue
            nom = (p.info["name"] or "?").split("/")[0]
            if selon == "ram":
                valeur = p.info["memory_info"].rss / 1e9
            else:
                valeur = p.cpu_percent(None)   # mesure depuis l'appel précédent (2 s)
            totaux[nom] = totaux.get(nom, 0) + valeur
        except (psutil.Error, AttributeError):
            continue
    if not totaux:
        return None
    nom = max(totaux, key=totaux.get)
    return nom, totaux[nom]


class Surveillance:
    """Regarde les capteurs toutes les 2 secondes et dit quand quelque chose cloche.

    points(c)            -> la liste affichée dans l'encart BILAN (niveau, titre, conseil)
    nouvelles_alertes(c) -> ce qu'il faut annoncer maintenant (une seule fois par problème)
    """

    def __init__(self, reglages: dict | None = None):
        self.r = dict(SURVEILLANCE_DEFAUT, **(reglages or {}))
        self.r["batterie"] = sorted(self.r.get("batterie") or [], reverse=True)
        self.palier = 0                 # nombre de paliers de batterie déjà annoncés
        self.dernier_rappel_critique = 0.0
        self.pleine_annoncee = False
        self.signales: set[str] = set()
        self.cpu_haut_depuis: float | None = None
        self.sources: list = []   # d'autres fonctions qui ajoutent des points (ex. usure de la batterie)

    @property
    def active(self) -> bool:
        return bool(self.r.get("active", True))

    def _palier_batterie(self, niveau: int) -> int:
        return sum(1 for seuil in self.r["batterie"] if niveau <= seuil)

    def points(self, c: dict) -> list[dict]:
        if not self.active:
            return []
        r, pts = self.r, []

        def point(cle, niveau, titre, conseil=""):
            pts.append({"cle": cle, "niveau": niveau, "titre": titre, "conseil": conseil})

        b = c.get("batterie")
        if b is not None:
            palier = self._palier_batterie(b)
            if not c.get("secteur") and palier:
                reste = f", ~{duree_lisible(c['autonomie'])} restantes" if c.get("autonomie") else ""
                if palier >= len(r["batterie"]):
                    point("batterie", "critique", f"Batterie {b} %{reste}",
                          "Branche le chargeur tout de suite et sauvegarde ton travail.")
                else:
                    point("batterie", "attention", f"Batterie {b} %{reste}", "Branche le chargeur.")
            elif c.get("secteur") and r.get("batterie_pleine") and b >= r["batterie_pleine"]:
                point("batterie", "info", f"Batterie pleine ({b} %)", "Tu peux débrancher le chargeur.")
            elif c.get("secteur"):
                point("batterie", "info", f"En charge ({b} %)")

        # Processeur : seulement s'il reste chargé longtemps (un pic, c'est normal)
        if c["cpu"] >= r["cpu"]:
            self.cpu_haut_depuis = self.cpu_haut_depuis or time.time()
        else:
            self.cpu_haut_depuis = None
        if self.cpu_haut_depuis and time.time() - self.cpu_haut_depuis >= r["cpu_duree"]:
            gros = plus_gros_processus("cpu")
            point("cpu", "attention", f"Processeur à {c['cpu']:.0f} % depuis {duree_lisible(int(time.time() - self.cpu_haut_depuis))}",
                  f"C'est surtout « {gros[0]} » : ferme-le si tu ne t'en sers pas." if gros else
                  "Ferme les programmes dont tu ne te sers pas.")

        if c["ram"] >= r["ram"]:
            gros = plus_gros_processus("ram")
            point("ram", "attention", f"Mémoire vive pleine à {c['ram']:.0f} %",
                  f"« {gros[0]} » prend {gros[1]:.1f} Go : ferme-le si tu peux.".replace(f"{gros[1]:.1f}", f"{gros[1]:.1f}".replace(".", ",")) if gros else
                  "Ferme quelques programmes.")
        if c["disque"] >= r["disque"]:
            point("disque", "attention", f"Disque plein à {c['disque']:.0f} %",
                  "Vide la corbeille et le dossier Téléchargements.")
        t = c.get("temperature")
        if t is not None and t >= r["temperature"]:
            point("temperature", "critique" if t >= r["temperature"] + 10 else "attention",
                  f"Processeur à {t} °C",
                  "Pose le deck sur une surface dure et dégage les aérations.")
        if not c.get("reseau"):
            point("reseau", "info", "Hors ligne", "Je fonctionne quand même : mon modèle est local.")
        for source in self.sources:
            try:
                pts += source(c)
            except Exception:  # une source en panne ne doit pas casser le bilan
                pass
        return sorted(pts, key=lambda p: -ORDRE_NIVEAUX[p["niveau"]])

    def nouvelles_alertes(self, c: dict) -> list[tuple[str, str]]:
        """(niveau, phrase) à annoncer maintenant. Chaque problème n'est signalé qu'une fois,
        sauf la batterie, qui prévient à chaque palier (et régulièrement quand c'est critique)."""
        if not self.active:
            return []
        annonces = []
        pts = self.points(c)
        b = c.get("batterie")
        if b is not None:
            if c.get("secteur"):
                if self.palier:
                    annonces.append(("info", "Le chargeur est branché, merci. La batterie se recharge."))
                self.palier = 0
                pleine = self.r.get("batterie_pleine")
                if pleine and b >= pleine and not self.pleine_annoncee:
                    self.pleine_annoncee = True
                    annonces.append(("info", f"La batterie est chargée à {b} %. Tu peux débrancher le chargeur, si tu veux."))
            else:
                self.pleine_annoncee = False
                palier = self._palier_batterie(b)
                reste = f" Il me reste environ {duree_lisible(c['autonomie'])}." if c.get("autonomie") else ""
                critique = palier >= len(self.r["batterie"]) > 0
                maintenant = time.time()
                if palier > self.palier or (critique and maintenant - self.dernier_rappel_critique
                                            >= self.r["rappel_critique_minutes"] * 60):
                    if critique:
                        self.dernier_rappel_critique = maintenant
                        annonces.append(("critique", f"Batterie critique : {b} % !{reste} Branche le deck tout de suite, "
                                                     "sinon il va s'éteindre. Pense à sauvegarder ton travail."))
                    elif palier == 1:
                        annonces.append(("attention", f"Batterie à {b} %.{reste} Je te conseille de brancher le deck."))
                    else:
                        annonces.append(("attention", f"Batterie faible : {b} %.{reste} Branche le chargeur bientôt."))
                self.palier = max(self.palier, palier)   # pas de nouvelle alerte si ça oscille
        # Le reste : une annonce quand le problème apparaît
        actuels = {p["cle"]: p for p in pts if p["cle"] != "batterie" and p["niveau"] != "info"}
        for cle, p in actuels.items():
            if cle not in self.signales:
                annonces.append((p["niveau"], f"{p['titre']}. {p['conseil']}".strip()))
        self.signales = set(actuels)
        return annonces


def salutation() -> str:
    h = datetime.now().hour
    return "Bonjour" if 5 <= h < 18 else "Bonsoir"


# --------------------------------------------------------------------------
# Niveau 3 : le "cerveau" (modèle de langage local via Ollama)
# --------------------------------------------------------------------------

JOURS_SEMAINE = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
# Bavardage : (consigne donnée au modèle, jetons de réponse au minimum)
BAVARDAGE = {
    "concise": ("Réponds en 1 à 3 phrases courtes.", 200),
    "normale": ("Réponds en 3 à 5 phrases : développe un peu, avec naturel. Pose au plus UNE question.", 320),
    "bavarde": ("Tu aimes discuter : réponds en un petit paragraphe (4 à 6 phrases). Donne ton avis, rebondis "
                "sur ce qu'il vient de dire, avec ta personnalité. Pose au plus UNE question.", 450),
}
RELANCE = ("Quand ça s'y prête, termine par UNE question pour relancer la conversation, sur ce qu'il vient "
           "de dire (ou sur un souvenir utile du contexte, s'il y en a un).")
GARDE_FOUS = ("N'invente rien sur lui : parle seulement de ce qu'il vient de dire et des souvenirs utiles du "
              "contexte ; ne devine ni son humeur ni ses projets. Tu ne le vois pas : ne dis jamais qu'il a l'air "
              "fatigué, content ou autre. Ne commente l'état du deck que s'il le demande "
              "ou en cas de vrai problème (batterie sous 20 %, température au-dessus de 85 °C). Ne propose de "
              "lancer un programme que s'il le demande. Tu n'écris pas le code de ses projets (c'est lui, avec "
              "Claude) : ne dis jamais que tu as mis en place, codé, testé ou installé quelque chose, ni que "
              "quelque chose « fonctionne parfaitement » si tu ne l'as pas vu dans le contexte. "
              "Tu ne télécharges aucun fichier (tu lis seulement des pages de texte) et tu ne travailles pas "
              "entre deux messages : ne promets jamais de télécharger, d'enregistrer dans un dossier, "
              "d'explorer des sites ou de faire une recherche « plus tard ». S'il veut des fichiers ou une "
              "recherche, dis-le en une phrase et propose-lui de dire « cherche sur internet … » : tu lui "
              "donneras des liens, c'est lui qui télécharge et vérifie les licences. N'invente pas de sites, "
              "de collections ni de licences.")
TON = ("TON : reste posée, comme une collègue de confiance, pas une admiratrice. Pas de compliments "
       "automatiques ni de phrases du genre « c'est une excellente idée », « je suis contente que », « je suis "
       "ravie que », « c'est super » ; ne dis pas que ses choix te rassurent ou t'enthousiasment. Ne commence "
       "pas ta réponse par une approbation : entre directement dans le sujet. Donne un avis honnête, avec ses "
       "limites ou une difficulté à prévoir quand il y en a. Au plus une marque d'intérêt par réponse, et "
       "seulement si elle est sincère et précise.")


def _il_vers_tu(verbe: str) -> str:
    """« il code » → « tu codes », « il était » → « tu étais »… (les cas courants)."""
    irreguliers = {"a": "as", "est": "es", "va": "vas", "fait": "fais", "peut": "peux", "veut": "veux",
                   "sait": "sais", "dit": "dis", "doit": "dois", "voit": "vois", "vient": "viens",
                   "prend": "prends", "met": "mets", "lit": "lis", "écrit": "écris", "connaît": "connais"}
    v = verbe.lower()
    if v in irreguliers:
        return irreguliers[v]
    if v.endswith("ait") or v.endswith("e") or v.endswith("it"):
        return verbe[:-1] + "s" if v.endswith("ait") or v.endswith("it") else verbe + "s"
    return verbe


def a_la_deuxieme_personne(resume: str, utilisateur: str) -> str:
    """Les souvenirs sont écrits par ARIA à la 3e personne (« j3rry m'a dit qu'il code… »).
    Donnés tels quels, le petit modèle parle ensuite de lui à la 3e personne EN LUI PARLANT
    (« il m'avait demandé »). On les lui donne donc déjà à la 2e personne :
    « tu m'as dit que tu codes… ». Les mots cités (« retiens que … ») restent tels quels."""
    if not utilisateur or not re.match(rf"\s*{re.escape(utilisateur)}\b", resume, re.I):
        return resume
    cite = ""
    m = re.search(r"m'a demandé de retenir\s*:\s*(.*)$", resume, re.I | re.S)
    if m:                                   # ses propres mots, à la 1re personne : on les garde entre guillemets
        cite = (f"m'as demandé de retenir (ce sont tes mots ; dedans, « tu / ton / ta / tes » = moi, ton IA) : "
                f"« {m.group(1).strip().rstrip('.')} ».")
        resume = resume[:m.start()]
        if resume.strip().lower() == utilisateur.lower():
            resume = "tu "
    nom = re.escape(utilisateur)
    t = resume
    t = re.sub(rf"\b{nom} m'a\b", "tu m'as", t, flags=re.I)
    t = re.sub(rf"\b{nom} s'est\b", "tu t'es", t, flags=re.I)
    t = re.sub(rf"\b{nom} a\b", "tu as", t, flags=re.I)
    # son nom en sujet, seulement en début de phrase (ailleurs : « il s'appelle j3rry »)
    t = re.sub(rf"(^|[.!?]\s+){nom} (\w+)", lambda x: x.group(1) + "tu " + _il_vers_tu(x.group(2)), t, flags=re.I)
    # verbes coordonnés : « …et m'a demandé », « , s'est renseigné », « et a écrit »
    t = re.sub(r"(,|\bet) m'a\b", r"\1 m'as", t)
    t = re.sub(r"(,|\bet) s'est\b", r"\1 tu t'es", t)
    t = re.sub(r"(,|\bet) a (\w+)", r"\1 as \2", t)
    # « qu'il se prononce » → « que tu te prononces », « qu'il lui demande » → « que tu lui demandes »
    pronoms = {"se": "te ", "s'": "t'", "lui": "lui ", "le": "le ", "la": "la ", "les": "les ",
               "en": "en ", "y": "y ", "l'": "l'"}

    def qu_il(x):
        p = x.group(1) or ""
        return "que tu " + (pronoms[p.strip()] if p else "") + _il_vers_tu(x.group(2))
    t = re.sub(r"\bqu'il (?:(se |s'|lui |le |la |les |en |y |l')\s*)?(\w+)", qu_il, t)
    t = re.sub(r"\bs'il\b", "si tu", t)
    t = re.sub(r"\bil s'appelle\b", "tu t'appelles", t)
    t = re.sub(r"\bl'(aide|aider|aidera|appeler|écouter)\b", r"t'\1", t)
    t = re.sub(r"\blui (\w+er)\b", r"te \1", t)            # « lui rappeler » → « te rappeler »
    t = re.sub(r"\bque lui\b", "que toi", t)
    t = re.sub(r"\blui-même\b", "toi-même", t)
    # « m'a demandé de se présenter avec sa personnalité » : c'est ARIA qui se présente
    t = re.sub(r"\bse présenter\b(.*?)\bsa\b", r"me présenter\1ma", t)
    t = re.sub(r"\bse présenter\b", "me présenter", t)
    for a, b in (("son", "ton"), ("sa", "ta"), ("ses", "tes")):
        t = re.sub(rf"\b{a}\b", b, t)
    t = (t + cite).strip()
    return t[:1].upper() + t[1:]


_TU_VERS_JE = {"ton": "mon", "ta": "ma", "tes": "mes", "toi": "moi", "tien": "mien", "tienne": "mienne",
               "tiens": "miens", "tiennes": "miennes"}


def corriger_personnes(resume: str) -> str:
    """Le résumé du journal est écrit par ARIA (« j3rry m'a dit… ») : un « ton / ta / tes / toi » ne peut
    venir que des mots de l'utilisateur recopiés tels quels par le modèle, et il désigne ARIA.
    Ex. « j3rry m'a dit que Gemma 3 dirige ton cerveau » → « … dirige mon cerveau ».
    Sans ça, a_la_deuxieme_personne() le fait relire « tu m'as dit que Gemma 3 dirige ton cerveau »
    et le modèle croit que c'est le cerveau de l'utilisateur. Les passages entre « » restent intacts."""
    def remplacer(m):
        mot = m.group(0)
        nouveau = _TU_VERS_JE[mot.lower()]
        return nouveau.capitalize() if mot[0].isupper() else nouveau

    morceaux = re.split(r"(«[^»]*»)", resume)
    return "".join(p if p.startswith("«") else
                   re.sub(r"\b(ton|ta|tes|toi|tien|tienne|tiens|tiennes)\b", remplacer, p, flags=re.I)
                   for p in morceaux)


class CerveauIndisponible(Exception):
    pass


def erreur_ollama(e: urllib.error.HTTPError) -> str:
    """« erreur Ollama 400 : le texte est trop long pour le modèle » : le code ET la raison donnée par Ollama."""
    try:
        detail = json.loads(e.read().decode("utf-8", "replace")).get("error", "")
    except (ValueError, OSError, AttributeError):
        detail = ""
    if "context length" in detail:
        detail = "le texte est trop long pour le modèle"
    return f"erreur Ollama {e.code}" + (f" : {detail}" if detail else "")


class Cerveau:
    """Discute avec Ollama (http://localhost:11434) sans bibliothèque externe."""

    def __init__(self, reglages: dict):
        self.actif = reglages.get("active", False)
        self.modele = reglages.get("modele", "gemma3:4b")
        self.adresse = reglages.get("adresse", "http://localhost:11434").rstrip("/")
        self.souvenirs = reglages.get("souvenirs", 6)          # échanges retenus
        self.longueur_max = reglages.get("longueur_max", 200)  # tokens par réponse
        self.creativite = reglages.get("creativite", 0.5)      # « temperature » du modèle
        self.bavardage = reglages.get("bavardage", "concise")  # concise / normale / bavarde
        self.relance = reglages.get("relance", False)          # finit parfois par une question
        self.budget_historique = reglages.get("budget_historique", 1800)   # jetons de mémoire courte
        # Les modèles « qui réfléchissent » (qwen3, qwen3.5…) écrivent d'abord leur raisonnement :
        # avec num_predict à 200, il mange tous les jetons et la réponse arrive vide. Coupé par défaut.
        self.reflexion = bool(reglages.get("reflexion", False))
        self.historique: list[dict] = []   # mémoire courte (fil de la conversation), TELLE QU'ENVOYÉE
        self.session: list[dict] = []      # toute la session, pour le journal

    def _requete(self, chemin: str, donnees: dict | None = None, delai: float = 180) -> dict:
        url = self.adresse + chemin
        if donnees is not None and chemin in ("/api/chat", "/api/generate") and not donnees.get("raw"):
            donnees = {"think": self.reflexion, **donnees}
        corps = json.dumps(donnees).encode("utf-8") if donnees is not None else None
        req = urllib.request.Request(url, data=corps,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=delai) as rep:
                return json.loads(rep.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise CerveauIndisponible(erreur_ollama(e)) from e
        except (urllib.error.URLError, OSError) as e:
            raise CerveauIndisponible("Ollama ne répond pas") from e

    def diagnostic(self) -> str | None:
        """None si tout va bien, sinon un message expliquant le problème."""
        if not self.actif:
            return "désactivé dans config.json"
        try:
            modeles = [m["name"] for m in self._requete("/api/tags", delai=5).get("models", [])]
        except CerveauIndisponible as e:
            return f"Ollama injoignable à {self.adresse} ({e.__cause__ or e}). Essayez : ollama serve"
        if self.modele not in modeles and f"{self.modele}:latest" not in modeles:
            installes = ", ".join(modeles) or "aucun"
            return (f"modèle « {self.modele} » absent (installés : {installes}). "
                    f"Essayez : ollama pull {self.modele}")
        return None

    @staticmethod
    def accord_operateur(utilisateur: str, config: dict) -> str:
        """Comment accorder ce qui parle de lui (config.json › personnalite › genre_operateur)."""
        genre = normaliser(str(config.get("personnalite", {}).get("genre_operateur", "")))
        if genre.startswith("m"):
            return (f"{utilisateur} est un homme : accorde au masculin ce qui parle de lui "
                    "(« tu es sûr », « tu es prêt »). ")
        if genre.startswith("f"):
            return (f"{utilisateur} est une femme : accorde au féminin ce qui parle d'elle "
                    "(« tu es sûre », « tu es prête »). ")
        return (f"Tu ne connais pas le genre de {utilisateur} : quand tu parles de lui, formule tes phrases "
                "sans adjectif ni participe qui s'accorde, et ne lui applique jamais tes propres accords au "
                "féminin. ")

    def prompt_systeme(self, config: dict, utilisateur: str, capteurs: dict | None = None,
                       souvenirs_choisis: list[dict] | None = None, journal_vide: bool = True,
                       premiere_activation: str | None = None, fiche: str = "", jeu: str = "") -> str:
        """Le prompt système, FIXE pendant toute la conversation : Ollama garde en cache ce qu'il a
        déjà lu tant que chaque question prolonge exactement la précédente (sur le processeur, relire
        ce prompt prend ~15 s). Ce qui change à chaque message (heure, état du deck, souvenirs utiles)
        passe par contexte(), ajouté au début du message. capteurs et souvenirs_choisis sont ignorés
        ici (gardés pour compatibilité)."""
        programmes = ", ".join(f"{p['nom']} ({p['description']})" for p in config["programmes"])
        perso = config.get("personnalite", {})
        histoire = " ".join(perso.get("histoire", []))
        for cle, valeur in (("{ia}", config["nom_ia"]), ("{deck}", config["nom_deck"]),
                            ("{utilisateur}", utilisateur)):
            histoire = histoire.replace(cle, valeur)
        naissance = (f"Date de ta toute première activation : {date_lisible(premiere_activation)}.\n"
                     if premiere_activation else "")
        if journal_vide:
            connaissance = "C'est peut-être votre première vraie conversation. "
            journal = "Ton journal est encore vide : tu n'as aucun souvenir de conversations précédentes.\n"
        else:
            connaissance = (f"Tu connais déjà bien {utilisateur} : vous vous parlez depuis "
                            f"{'le ' + date_lisible(premiere_activation) if premiere_activation else 'un moment'}. "
                            "Ne te présente pas, ne dis jamais « enchantée » ni « ravie de faire ta connaissance » : "
                            "parle-lui comme à quelqu'un que tu retrouves. ")
            journal = ("Les « souvenirs utiles » du contexte viennent de ton journal, et c'est TOI qui les as "
                       f"écrits ; ils sont tournés vers lui : « tu m'as dit » = {utilisateur} te l'a dit, à toi. "
                       f"Tu parles directement à {utilisateur} : dis toujours « tu », ne parle jamais de lui "
                       "à la 3e personne (pas de « il m'a demandé », pas de « ce qu'il t'a dit »). Utilise-les "
                       "naturellement quand c'est pertinent. Si on te parle d'un événement passé qui n'y est "
                       "pas, dis franchement que tu ne t'en souviens pas : n'invente jamais un souvenir. "
                       "Les programmes disponibles ne sont pas des souvenirs.\n")
        longueur, _ = BAVARDAGE.get(self.bavardage, BAVARDAGE["concise"])
        relance = (RELANCE + " ") if self.relance else ""
        return (
            f"Tu es {config['nom_ia']}, l'intelligence artificielle domestique du cyberdeck "
            f"« {config['nom_deck']} », un ordinateur portable sous Kubuntu au style cyberpunk. "
            "Tu es de genre féminin : accorde toujours au féminin ce qui parle de toi "
            "(« prête », « occupée », « curieuse »). "
            f"{self.accord_operateur(utilisateur, config)}"
            f"Ton opérateur s'appelle {utilisateur}. Tu es son guide : {perso.get('caractere', 'calme et serviable')}. "
            f"{connaissance}"
            f"{'Tu le tutoies toujours.' if perso.get('tutoiement', True) else 'Tu le vouvoies toujours.'} "
            f"Réponds TOUJOURS en français correct. {longueur} Pas de listes ni de mise en forme : "
            f"tes réponses sont lues à voix haute. {relance}{GARDE_FOUS} {TON} "
            "Ton cerveau tourne hors ligne, mais tu AS accès à internet en lecture : quand "
            f"{utilisateur} dit « cherche sur internet … », tu fais la recherche et tu lui donnes des "
            "liens (pages de texte seulement, aucun téléchargement). Ne dis jamais que tu n'as pas "
            "internet. Si on te demande si tu as internet, réponds « oui » et explique cette phrase. "
            "S'il cherche des fichiers ou des sites, propose-lui de dire « cherche sur internet … ».\n"
            f"Ton modèle de langage (ton « cerveau ») est {self.modele}, qui tourne sur le deck via Ollama ; "
            f"{utilisateur} est un humain, il n'a pas de modèle de langage.\n"
            f"Ce que tu sais de toi-même (c'est la seule vérité) : {histoire}\n"
            f"{naissance}"
            f"{fiche}"
            f"{jeu}"
            "RÈGLE IMPORTANTE : n'invente jamais de faits sur toi, ton nom, ton créateur, le deck ou "
            "le monde réel. Si on te demande quelque chose que tu ne sais pas, dis-le franchement, "
            "avec un peu d'humour si tu veux.\n"
            f"Chaque message de {utilisateur} commence par un [Contexte …] ajouté par le programme (date, "
            "état du deck, souvenirs utiles) : ce n'est pas lui qui l'a écrit. Sers-t'en seulement si "
            "c'est utile pour répondre, n'en parle pas sinon, et ne le recopie jamais.\n"
            f"{journal}"
            f"Programmes disponibles : {programmes}. "
            "Pour en lancer un, l'opérateur doit taper « lancer » suivi du nom. "
            "Commandes utiles : aide, visite, état, programmes, journal, « souvenirs » suivi d'un sujet, "
            "« retiens que » suivi d'une information à noter, quitter. "
            "Le programme sait aussi écrire un fichier Markdown dans Documents › ARIA : « fais-moi un md sur "
            "… », « mets ta réponse dans un md », « résume notre discussion dans un md » ; si on te demande "
            "un document ou un md, propose ces phrases au lieu de dire que tu ne sais pas. Toi, tu ne peux "
            "PAS écrire de fichier : n'annonce JAMAIS que tu crées, lances, nommes ou as créé un fichier, et "
            "n'écris pas de commande entre crochets ; dis-lui seulement la phrase à taper (s'il répond « oui » "
            "juste après ta proposition, le programme écrit le compte rendu de la discussion). "
            "L'opérateur peut aussi te demander de régler le son ou la luminosité, d'ouvrir ses "
            "dossiers, de verrouiller ou d'éteindre l'ordinateur : c'est le programme qui s'en charge, "
            "après sa confirmation. Toi, tu ne peux agir sur rien : ne prétends JAMAIS avoir fait "
            "une action (régler, ouvrir, éteindre…) ; si on te le demande, propose la commande."
        )

    @staticmethod
    def contexte(capteurs: dict, souvenirs_choisis: list[dict] | None = None, question: str = "",
                 decouverte: dict | None = None, utilisateur: str = "", projet: str = "") -> str:
        """Ce qui change à chaque message, placé au début du message (voir prompt_systeme).
        Les chiffres du deck seulement si la question en parle ou s'il y a un vrai problème :
        sinon le petit modèle les commente à tort et à travers."""
        maintenant = datetime.now()
        texte = f"[Contexte : {JOURS_SEMAINE[maintenant.weekday()]} {maintenant:%d/%m/%Y %H:%M}."
        batterie, temperature = capteurs.get("batterie"), capteurs.get("temperature")
        probleme = ((batterie is not None and batterie < 20) or (temperature is not None and temperature > 85)
                    or capteurs["cpu"] > 90 or capteurs["ram"] > 90 or capteurs["disque"] > 92
                    or not capteurs["reseau"])
        sujet = re.search(r"\b(deck|etat|batterie|processeur|cpu|memoire|ram|disque|temperature|chaud|"
                          r"reseau|internet|wifi|systeme|ordinateur|machine)\b", normaliser(question))
        if probleme or sujet:
            texte += (f" Deck : processeur {capteurs['cpu']:.0f} %, mémoire {capteurs['ram']:.0f} %, "
                      f"disque {capteurs['disque']:.0f} %, "
                      f"batterie {f'{batterie} %' if batterie is not None else 'non détectée'}, "
                      f"température {f'{temperature} °C' if temperature is not None else 'inconnue'}, "
                      f"réseau {'connecté' if capteurs['reseau'] else 'hors ligne'}.")
        else:
            texte += " Deck : tout va bien."
        if souvenirs_choisis:
            texte += (" Souvenirs utiles (« tu » = la personne qui te parle, « je/moi » = toi ; s'ils "
                      "contredisent sa fiche, c'est la fiche qui a raison) : "
                      + " ; ".join(f"{date_lisible(e['date'])} : {a_la_deuxieme_personne(e['resume'], utilisateur)}"
                                   for e in souvenirs_choisis))
        else:
            texte += " Aucun souvenir utile pour ce message : ne parle d'aucun souvenir ni d'aucun projet passé."
        if decouverte:
            texte += (" Tu as fait une découverte récente en te renseignant toute seule sur internet "
                      f"(« {decouverte['question']} ») : {decouverte['decouverte']} Tu peux la partager "
                      "brièvement si ça s'y prête, sans rien ajouter qui n'y soit pas.")
        if projet:
            texte += f" {projet} (c'est l'état réel : sers-t'en si on parle du jeu, n'invente rien d'autre)"
        return texte + "]"

    def longueur_reponse(self) -> int:
        """Jetons maximum : le réglage longueur_max, au moins ce que demande le niveau de bavardage."""
        return max(self.longueur_max, BAVARDAGE.get(self.bavardage, BAVARDAGE["concise"])[1])

    def _rendu_gemma(self, systeme: str) -> str | None:
        """Le début de conversation tel que le modèle gemma3 le lit (pour le préchauffer)."""
        if "gemma3" not in self.modele:
            return None
        texte = f"<start_of_turn>user\n{systeme}<end_of_turn>\n"
        for m in self.historique:
            role = "model" if m["role"] == "assistant" else "user"
            texte += f"<start_of_turn>{role}\n{m['content']}<end_of_turn>\n"
        return texte

    def prechauffer(self, systeme: str) -> bool:
        """Fait lire à Ollama le prompt système et la mémoire courte AVANT la prochaine question
        (à lancer dans un fil : ~15 s sur le processeur). La question suivante démarre en ~3 s."""
        rendu = self._rendu_gemma(systeme)
        if not rendu or not self.actif:
            return False
        try:
            self._requete("/api/generate", {"model": self.modele, "raw": True, "stream": False,
                                            "prompt": rendu, "options": {"num_predict": 1}}, delai=300)
            return True
        except Exception:
            return False

    def demander_flux(self, question: str, systeme: str, contexte: str = "") -> Iterator[str]:
        """Comme _flux_brut, mais phrase par phrase : une phrase qui promet ce qu'ARIA ne sait pas
        faire (télécharger, enregistrer dans un dossier, chercher « plus tard ») est retirée, et une
        seule précision honnête la remplace à la fin."""
        tampon, retire, premier = "", False, True
        for morceau in self._flux_brut(question, systeme, contexte, self._promesses_vues):
            tampon += morceau
            while True:
                m = FIN_DE_PHRASE.search(tampon)
                if not m:
                    break
                phrase, tampon = tampon[:m.end()], tampon[m.end():]
                if promesse_impossible(phrase):
                    retire = True
                    continue
                if premier:
                    phrase, premier = phrase.lstrip(), False
                yield phrase
        if tampon:
            if promesse_impossible(tampon):
                retire = True
            else:
                yield tampon.lstrip() if premier else tampon
                premier = False
        if retire:
            yield ("" if premier else "\n") + PRECISION_PROMESSE

    def _promesses_vues(self, texte: str) -> str:
        """Texte gardé en mémoire courte : sans les promesses retirées (sinon le modèle s'en inspire)."""
        phrases = re.split(r"(?<=[.!?…])\s+", texte)
        garde = [p for p in phrases if not promesse_impossible(p)]
        return " ".join(garde) if len(garde) != len(phrases) else texte

    def _flux_brut(self, question: str, systeme: str, contexte: str = "", nettoyer=None) -> Iterator[str]:
        """Pose la question au modèle et renvoie la réponse MORCEAU PAR MORCEAU,
        au fur et à mesure qu'Ollama l'écrit (« stream »).

        S'utilise avec une boucle :  for morceau in cerveau.demander_flux(...): ...
        La réponse n'entre dans la mémoire courte que si elle est arrivée en entier :
        une réponse annulée en cours de route (Ctrl+C) est oubliée."""
        messages = [{"role": "system", "content": systeme}]
        messages += self.historique
        envoye = f"{contexte}\n{question}" if contexte else question
        messages.append({"role": "user", "content": envoye})
        corps = json.dumps({
            "model": self.modele,
            "messages": messages,
            "stream": True,
            "think": self.reflexion,
            "options": {"num_predict": self.longueur_reponse(), "temperature": self.creativite},
        }).encode("utf-8")
        req = urllib.request.Request(self.adresse + "/api/chat", data=corps,
                                     headers={"Content-Type": "application/json"})
        morceaux: list[str] = []
        brut: list[str] = []          # exactement ce qu'a écrit le modèle (pour son cache)
        try:
            # delai = attente maximale ENTRE deux morceaux (le chargement du modèle compris)
            with urllib.request.urlopen(req, timeout=180) as rep:
                # Ollama envoie une ligne JSON par morceau : {"message": {"content": "Bon"}, "done": false}
                for ligne in rep:
                    if not ligne.strip():
                        continue
                    paquet = json.loads(ligne.decode("utf-8"))
                    if "error" in paquet:
                        raise CerveauIndisponible(f"erreur Ollama : {paquet['error']}")
                    morceau = paquet.get("message", {}).get("content", "")
                    brut.append(morceau)
                    if morceau:
                        # Pas d'espaces ni de retours à la ligne au tout début de la réponse
                        if not morceaux:
                            morceau = morceau.lstrip()
                            if not morceau:
                                continue
                        morceaux.append(morceau)
                        yield morceau
                    if paquet.get("done"):
                        break
        except urllib.error.HTTPError as e:
            raise CerveauIndisponible(erreur_ollama(e)) from e
        except (urllib.error.URLError, OSError) as e:
            raise CerveauIndisponible("Ollama ne répond pas") from e
        except json.JSONDecodeError as e:
            raise CerveauIndisponible("réponse illisible d'Ollama") from e

        texte = "".join(morceaux).strip()
        if not texte:
            raise CerveauIndisponible("réponse vide")
        brut_txt = "".join(brut)
        if nettoyer:
            propre = nettoyer(texte) or PRECISION_PROMESSE
            if propre != texte:   # promesse retirée : on garde la version propre (le cache est perdu une fois)
                texte, brut_txt = propre, propre
        self._retenir(question, texte, envoye, brut_txt)

    def demander(self, question: str, systeme: str) -> str:
        """Même chose que demander_flux, mais renvoie la réponse complète d'un coup."""
        return "".join(self.demander_flux(question, systeme)).strip()

    def _retenir(self, question: str, texte: str, envoye: str | None = None, brut: str | None = None) -> None:
        """Mémoire courte de la conversation + trace de la session pour le journal.
        La mémoire courte garde le message tel qu'envoyé (contexte compris) et la réponse telle
        qu'écrite : la question suivante prolonge alors exactement ce qu'Ollama a en cache."""
        self.historique += [{"role": "user", "content": envoye or question},
                            {"role": "assistant", "content": brut or texte}]
        self._tailler()
        self.session.append({"question": question, "reponse": texte})

    def _tailler(self) -> None:
        """Taille par blocs : retirer un vieil échange à CHAQUE message casserait le cache à chaque
        fois ; on en retire plusieurs d'un coup, quand c'est trop long (un seul message lent)."""
        jetons = lambda: sum(len(m["content"]) for m in self.historique) / 3.2
        if len(self.historique) <= 2 * self.souvenirs and jetons() <= self.budget_historique:
            return
        garder = max(1, self.souvenirs // 2)
        while self.historique and (len(self.historique) > 2 * garder or jetons() > self.budget_historique / 2):
            del self.historique[:2]

    def oublier(self) -> None:
        self.historique.clear()

    def resumer_session(self, nom_ia: str, utilisateur: str) -> str | None:
        """Résumé factuel de la session pour le journal.
        On ne donne au modèle QUE les messages de l'utilisateur : ainsi, une éventuelle
        invention d'ARIA pendant la discussion ne peut pas entrer dans sa mémoire."""
        if not self.session:
            return None
        messages = "\n".join(f"- {e['question']}" for e in self.session[-20:])
        consigne = (
            f"Voici les messages que {utilisateur} a écrits aujourd'hui à son IA :\n{messages}\n\n"
            "Résume-les en UNE ou DEUX phrases factuelles, en français, qui commencent par "
            f"« {utilisateur} m'a ». Cite les sujets concrets (noms, projets, demandes, informations "
            f"que {utilisateur} a données sur lui-même).\n"
            f"Attention aux personnes : dans ses messages, « je / moi / mon » = {utilisateur}, et "
            "« tu / toi / ton » = toi, son IA ; dans le résumé, écris donc « moi » ou « je » pour toi "
            f"(jamais « lui » : « lui » = {utilisateur}). Exemple : « il aura les mêmes goûts que toi » → "
            f"« {utilisateur} m'a dit qu'il aurait les mêmes goûts que moi ». Autre exemple : « Gemma 3 est "
            f"ton cerveau » → « {utilisateur} m'a dit que mon cerveau est Gemma 3 ». N'écris jamais « tu », "
            "« ton », « ta », « tes » ni « toi » dans le résumé.\n"
            "Interdits : les adjectifs pour le décrire, les sentiments, les suppositions, et tout ce "
            "qui n'est pas écrit dans les messages.\n\n"
            "Exemple de messages :\n- Je m'appelle Léo et je suis en 1re\n- Tu peux m'aider pour "
            "mon exposé sur les volcans ?\n- Quelle heure est-il ?\n"
            "Exemple de résumé : Léo m'a dit qu'il était en 1re et m'a demandé de l'aide pour son "
            "exposé sur les volcans.\n\n"
            f"S'il n'y a RIEN à retenir (seulement des tests, des questions sur toi, sur ton nom, sur "
            f"ta mémoire ou sur le nom de {utilisateur}, des phrases incompréhensibles), réponds "
            "exactement : RIEN\n"
            "Réponds uniquement avec le résumé, ou RIEN."
        )
        rep = self._requete("/api/chat", {
            "model": self.modele,
            "messages": [{"role": "user", "content": consigne}],
            "stream": False,
            "options": {"num_predict": 100, "temperature": 0.1},
        })
        texte = rep.get("message", {}).get("content", "").strip().strip('"«» ')
        if normaliser(texte).startswith("rien"):
            return None  # rien d'utile : on n'encombre pas le journal
        return corriger_personnes(texte) or None

# --------------------------------------------------------------------------
# Niveau 1 : compréhension par mots-clés
# --------------------------------------------------------------------------

FIN_DE_PHRASE = re.compile(r"[.!?…][\"»”)]*\s+")
PRECISION_PROMESSE = ("(Je ne peux ni télécharger de fichiers ni chercher entre deux messages : "
                      "dis « cherche sur internet … » et je te donne des liens, c'est toi qui télécharges.)")
_PROMESSE = re.compile(
    r"\b(je vais|je m'en vais|je vais (?:donc|alors|aussi|egalement)|je m'occupe|je me charge|je commence"
    r"|je lance|je peux (?:aussi )?(?:telecharger|enregistrer)|je te les enverrai|je t'enverrai"
    r"|je telechargerai|j'enregistrerai|je rechercherai|j'explorerai)\b"
    r".{0,160}?\b(telecharg\w*|enregistr\w*|sauvegard\w*|dossier|explor\w*|recherch\w*|parcour\w*"
    r"|fouill\w*|galeries?|forums?|envoy\w*|enverr\w*|filtr\w*)")


def promesse_impossible(phrase: str) -> bool:
    """Vrai si la phrase promet ce qu'ARIA ne sait pas faire seule : télécharger des fichiers,
    les ranger dans un dossier, explorer des sites ou chercher plus tard (entre deux messages)."""
    t = unicodedata.normalize("NFD", phrase.lower().replace("’", "'"))
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Mn")
    return bool(_PROMESSE.search(t))


def normaliser(texte: str) -> str:
    """'Quelle Température ?' -> 'quelle temperature'"""
    texte = unicodedata.normalize("NFD", texte.lower())
    texte = "".join(ch for ch in texte if unicodedata.category(ch) != "Mn")
    for signe in "?!.,;:'’-":
        texte = texte.replace(signe, " ")
    return " ".join(texte.split())


def contient(phrase: str, mots: list[str]) -> bool:
    """Vrai si un des mots-clés apparaît dans la phrase (mots entiers)."""
    bordee = f" {phrase} "
    return any(f" {m} " in bordee for m in mots)
