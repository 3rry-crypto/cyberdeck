"""
Le point du matin : météo, agenda, rappels, mails importants, une découverte de sa curiosité, appareils
à recharger, un titre d'actualité.

Toutes les sources sont interrogées EN MÊME TEMPS (chacune dans un fil, avec un délai maximum) : le
briefing est prêt en quelques secondes même si une source est lente ou absente. Le détail s'affiche à
l'écran ; à la voix, un résumé court (une trentaine de secondes) : quelques mots par rubrique.

Ce module ne fait que rassembler et mettre en forme ; aria.py lui donne les sources (fonctions) et
affiche / dit le résultat.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

from aria_core import JOURS_SEMAINE

MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
        "novembre", "décembre"]
# ordre d'affichage et de lecture
ORDRE = ["meteo", "agenda", "rappels", "mails", "curiosite", "appareils", "actualites"]


def collecter(sources: dict, delai: float = 25) -> dict:
    """sources : {nom: fonction()} ; chaque fonction renvoie une rubrique (dict) ou None.
    Renvoie {nom: rubrique} pour celles qui ont répondu à temps sans erreur."""
    resultats: dict = {}

    def lancer(nom, fonction):
        try:
            r = fonction()
            if r:
                resultats[nom] = r
        except Exception:
            pass                               # une source en panne ne gâche pas le briefing

    fils = [threading.Thread(target=lancer, args=(n, f), daemon=True) for n, f in sources.items()]
    for f in fils:
        f.start()
    fin = time.time() + delai
    for f in fils:
        f.join(max(0.0, fin - time.time()))
    return dict(resultats)


def date_du_jour(d: datetime | None = None) -> str:
    d = d or datetime.now()
    return f"{JOURS_SEMAINE[d.weekday()]} {d.day if d.day > 1 else '1er'} {MOIS[d.month - 1]}"


def rubrique(icone: str, titre: str, detail: str, dit: str = "") -> dict:
    """detail : affiché à l'écran ; dit : la version courte lue à la voix ("" = rien à dire)."""
    return {"icone": icone, "titre": titre, "detail": detail, "dit": dit}


def premiere_phrase(texte: str, maxi: int = 160) -> str:
    """La première phrase (pour la voix), raccourcie proprement."""
    t = " ".join(texte.split())
    for fin in (". ", " ! ", " ? "):
        i = t.find(fin)
        if 0 < i < maxi:
            return t[:i + 1].strip()
    if len(t) <= maxi:
        return t
    coupe = t[:maxi].rsplit(" ", 1)[0]
    return coupe.rstrip(",;:") + "…"


def texte_parle(rubriques: dict, salut: str, utilisateur: str) -> str:
    """Le résumé à la voix : « Bonjour j3rry, nous sommes samedi 6 décembre. Il fait 5 °C… »."""
    morceaux = [f"{salut} {utilisateur}, nous sommes {date_du_jour()}."]
    for nom in ORDRE:
        r = rubriques.get(nom)
        if r and r.get("dit"):
            morceaux.append(r["dit"].strip())
    if len(morceaux) == 1:
        morceaux.append("Rien de particulier ce matin.")
    return " ".join(morceaux)


def lignes_ecran(rubriques: dict) -> list[tuple[str, str, str]]:
    """[(icône, titre, détail)] dans l'ordre, pour le tableau affiché."""
    return [(r["icone"], r["titre"], r["detail"]) for nom in ORDRE if (r := rubriques.get(nom))]
