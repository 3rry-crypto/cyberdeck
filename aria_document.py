"""Documents Markdown écrits par ARIA, à ta demande (v0.47).

« fais-moi un md sur le lore de Mana World », « mets ta réponse dans un fichier md »,
« résume notre discussion dans un md ». Les fichiers vont dans ~/Documents/ARIA/ : jamais
d'écrasement (un nom déjà pris reçoit « -2 », « -3 »…), rien n'est effacé.
"""

from __future__ import annotations

import re
import subprocess
import unicodedata
from datetime import datetime
from pathlib import Path


def dossier() -> Path:
    """~/Documents/ARIA (le dossier Documents réel, même s'il a un autre nom)."""
    try:
        docs = subprocess.run(["xdg-user-dir", "DOCUMENTS"], capture_output=True, text=True,
                              timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        docs = ""
    base = Path(docs) if docs and docs != str(Path.home()) else Path.home() / "Documents"
    return base / "ARIA"


def nom_fichier(titre: str) -> str:
    """« Le lore de Mana World ! » → « le-lore-de-mana-world.md » (sans accents ni caractères bizarres)."""
    t = unicodedata.normalize("NFKD", titre).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:60].strip("-")
    return (t or f"document-{datetime.now():%Y%m%d-%H%M}") + ".md"


def chemin_libre(d: Path, nom: str) -> Path:
    p = d / nom
    n = 2
    while p.exists():
        p = d / f"{Path(nom).stem}-{n}.md"
        n += 1
    return p


SUJET = re.compile(
    r"\b(?:sur|à propos d(?:e |u |es |')|a propos d(?:e |u |es |')|au sujet d(?:e |u |es |')"
    r"|au niveau d(?:e |u |es |')|concernant|côté|cote)\s*(.+)$", re.I)


# « un md avec tes suggestions pour le jeu » : le sujet, ce sont des idées POUR quelque chose
SUGGESTIONS = re.compile(r"\b(?:tes|des|quelques|vos)\s+(suggestions?|sugestions?|idées|idees|conseils|pistes)"
                         r"\s+(?:pour|sur|concernant|à propos de|a propos de)\s+(.+)$", re.I)


def extraire_sujet(phrase: str) -> str:
    """« fais-moi un md sur X », « le md au niveau du gameplay » → X ; "" s'il n'y a pas de sujet.
    « un md avec tes suggestions pour le jeu » → « suggestions pour le jeu »."""
    s = SUGGESTIONS.search(phrase)
    if s:
        mot = "suggestions" if s.group(1).lower().startswith(("sug", "sugg")) else s.group(1).lower()
        cible = re.sub(r"\s+(dans|en) (un |le )?(fichier )?(md|markdown)\b.*$", "", s.group(2), flags=re.I)
        return f"{mot} pour {cible.strip(' .?!»«\"')}"
    m = SUJET.search(phrase)
    if not m:
        return ""
    sujet = re.sub(r"\s+(dans|en) (un |le )?(fichier )?(md|markdown)\b.*$", "", m.group(1), flags=re.I)
    return sujet.strip(" .?!»«\"")


def nettoyer(texte: str) -> str:
    """Retire l'emballage que les petits modèles ajoutent (```markdown … ```)."""
    t = texte.strip()
    m = re.match(r"^```(?:markdown|md)?\s*\n(.*?)\n```\s*$", t, re.S | re.I)
    t = (m.group(1) if m else t).strip()
    return re.sub(r"A\.R\.I\.A\.?", "ARIA", t) + "\n"      # son nom n'est pas un acronyme


def titre_du_document(texte: str, defaut: str) -> str:
    """Le premier titre « # … » du document, sinon le titre par défaut."""
    for ligne in texte.splitlines():
        if ligne.startswith("# "):
            return ligne[2:].strip(" #*") or defaut
    return defaut


def ecrire(texte: str, titre: str) -> Path:
    d = dossier()
    d.mkdir(parents=True, exist_ok=True)
    p = chemin_libre(d, nom_fichier(titre))
    p.write_text(texte, encoding="utf-8")
    return p


def conversation(session: list[dict], maxi: int = 5000) -> str:
    """Les derniers échanges, du plus ancien au plus récent, sans dépasser ~maxi caractères."""
    morceaux, total = [], 0
    for e in reversed(session):
        bloc = f"Lui : {e.get('question', '')}\nARIA : {e.get('reponse', '')}"
        if total + len(bloc) > maxi and morceaux:
            break
        morceaux.append(bloc)
        total += len(bloc)
    return "\n\n".join(reversed(morceaux))


def _faits(faits: str) -> str:
    return f"\n\nFaits sûrs (utilise-les s'ils concernent le sujet ; ils priment sur la conversation) :\n{faits}" \
        if faits.strip() else ""


def consigne_sujet(sujet: str, echanges: str, utilisateur: str, faits: str = "") -> str:
    return (
        f"Écris en français un document Markdown sur : « {sujet} », demandé par {utilisateur}.\n"
        "Commence par un titre « # … », puis 2 à 5 sections « ## … » avec des paragraphes courts ou des "
        "listes à puces. N'invente rien de précis (noms, chiffres, dates) que tu ne connais pas : si une "
        "information manque, écris « à compléter ». Réponds SEULEMENT par le document, sans phrase autour."
        + _faits(faits)
        + (f"\n\nLa conversation récente (utilise-la si elle parle du sujet) :\n{echanges}" if echanges else ""))


def consigne_resume(echanges: str, utilisateur: str, faits: str = "") -> str:
    return (
        f"Voici une conversation entre {utilisateur} (« Lui ») et ARIA, son IA. Écris en français un compte "
        "rendu Markdown : un titre « # … » qui dit de quoi on a parlé, une section « ## Les idées » "
        "(liste à puces), une section « ## Décisions et choses à faire » (liste à puces, « aucune » s'il n'y "
        "en a pas). Seulement ce qui a été dit, sans rien inventer. Réponds SEULEMENT par le document."
        + _faits(faits) + f"\n\nLa conversation :\n{echanges}")


def ouvrir(p: Path) -> None:
    """Ouvre le fichier dans l'application par défaut, détachée d'ARIA."""
    try:
        subprocess.Popen(["xdg-open", str(p)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass
