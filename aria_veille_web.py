"""Surveiller des pages web : « préviens-moi si le prix baisse », « si cette page change ».

Chaque page surveillée est relue environ une fois par jour, en arrière-plan, quand ARIA est ouverte
(et au démarrage si la dernière lecture date de plus d'un jour). Les lectures passent par aria_web :
journal du web, sites interdits et lecture seule s'appliquent comme pour le reste.

Les surveillances sont gardées dans ~/.config/cyberdeck/surveillances.json (adresse, titre, dernier prix,
phrases de la page pour voir ce qui change), sur le deck seulement.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import aria_web

FICHIER = Path.home() / ".config" / "cyberdeck" / "surveillances.json"
TEXTE_LU = 20000            # caractères lus par page
PHRASES_GARDEES = 400
_VERROU = threading.Lock()


# ---------------------------------------------------------------- stockage

def charger() -> list[dict]:
    try:
        donnees = json.loads(FICHIER.read_text(encoding="utf-8"))
        return donnees if isinstance(donnees, list) else []
    except (OSError, ValueError):
        return []


def sauver(liste: list[dict]) -> None:
    FICHIER.parent.mkdir(parents=True, exist_ok=True)
    tmp = FICHIER.with_suffix(".tmp")
    tmp.write_text(json.dumps(liste, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FICHIER)


# ---------------------------------------------------------------- ce qui change sur une page

def _cle(phrase: str) -> str:
    """Les nombres ne comptent pas (dates, compteurs, « il y a 3 h ») : seules les phrases nouvelles comptent."""
    return re.sub(r"\d+", "#", phrase.lower()).strip()


def phrases_de(texte: str) -> list[str]:
    morceaux = re.split(r"(?<=[.!?…])\s+|\n+", texte)
    vues, phrases = set(), []
    for p in morceaux:
        p = p.strip()
        if len(p) < 30 or _cle(p) in vues:
            continue
        vues.add(_cle(p))
        phrases.append(p[:300])
        if len(phrases) >= PHRASES_GARDEES:
            break
    return phrases


def nouveautes(avant: list[str], apres: list[str]) -> list[str]:
    """Les phrases de la page qui n'y étaient pas (les nombres mis à part)."""
    anciennes = {_cle(p) for p in avant}
    return [p for p in apres if _cle(p) not in anciennes]


def a_change(avant: list[str], apres: list[str]) -> list[str]:
    """Les nouveautés si la page a vraiment changé, sinon [] (une seule phrase nouvelle sur une grande page :
    souvent une pub ou un bandeau)."""
    nouv = nouveautes(avant, apres)
    if len(nouv) >= 2 or (nouv and len(avant) < 15):
        return nouv
    return []


def euros(v: float | None) -> str:
    if v is None:
        return "?"
    return (f"{v:,.2f}".replace(",", " ").replace(".", ",").replace(",00", "")) + " €"


# ---------------------------------------------------------------- ajouter, vérifier, retirer

def ajouter(page: dict, genre: str, seuil: float | None = None) -> dict:
    """page : le résultat de aria_web.lire_page. genre : « prix » ou « page »."""
    with _VERROU:
        liste = charger()
        for e in liste:
            if e["url"] == page["url"] and e["genre"] == genre:
                e.update(seuil=seuil, actif=True)
                sauver(liste)
                return e
        maintenant = datetime.now().isoformat(timespec="minutes")
        entree = {"id": max((e["id"] for e in liste), default=0) + 1, "url": page["url"],
                  "titre": (page["titre"] or aria_web.domaine(page["url"]))[:90], "genre": genre,
                  "prix": page.get("prix"), "prix_depart": page.get("prix"), "seuil": seuil,
                  "phrases": phrases_de(page["texte"]) if genre == "page" else [],
                  "cree": maintenant, "verifie": maintenant, "change": None, "echecs": 0, "actif": True}
        liste.append(entree)
        sauver(liste)
        return entree


def retirer(ids: list[int] | None = None) -> list[dict]:
    """Retire les surveillances indiquées (toutes si ids est None). -> celles retirées."""
    with _VERROU:
        liste = charger()
        retirees = [e for e in liste if ids is None or e["id"] in ids]
        sauver([e for e in liste if e not in retirees])
        return retirees


def verifier(entree: dict) -> str | None:
    """Relit la page ; met l'entrée à jour ; renvoie l'alerte à donner, ou None."""
    aria_web.pourquoi_du_fil(f"surveillance : {entree['titre']}")
    entree["verifie"] = datetime.now().isoformat(timespec="minutes")
    try:
        page = aria_web.lire_page(entree["url"], TEXTE_LU)
    except aria_web.ErreurWeb as e:
        entree["echecs"] = entree.get("echecs", 0) + 1
        if entree["echecs"] == 3:        # une seule fois, au 3e échec de suite
            return f"Je n'arrive plus à lire « {entree['titre']} » ({e}). Dis « mes surveillances » pour voir."
        return None
    finally:
        aria_web.pourquoi_du_fil("")
    entree["echecs"] = 0
    if entree["genre"] == "prix":
        nouveau, ancien = page.get("prix"), entree.get("prix")
        if nouveau is None:
            return None
        entree["prix"] = nouveau
        if ancien is None or nouveau >= ancien:
            if entree.get("seuil") is not None and nouveau > entree["seuil"]:
                entree["sous_seuil"] = False
            return None
        seuil = entree.get("seuil")
        if seuil is not None:
            if nouveau > seuil or entree.get("sous_seuil"):
                return None
            entree["sous_seuil"] = True
            entree["change"] = entree["verifie"]
            return (f"💶 « {entree['titre']} » est passé sous {euros(seuil)} : {euros(nouveau)} "
                    f"(au lieu de {euros(ancien)}).")
        entree["change"] = entree["verifie"]
        return f"💶 Le prix de « {entree['titre']} » a baissé : {euros(ancien)} → {euros(nouveau)}."
    apres = phrases_de(page["texte"])
    nouv = a_change(entree.get("phrases", []), apres)
    entree["phrases"] = apres
    if not nouv:
        return None
    entree["change"] = entree["verifie"]
    extrait = " / ".join(f"« {p[:120]} »" for p in nouv[:2])
    return f"📄 « {entree['titre']} » a changé. Nouveau : {extrait}"


def verifier_tout(seulement_dues: bool = True, heures: float = 20) -> list[str]:
    """Relit les pages (celles pas relues depuis `heures` heures, ou toutes). -> alertes."""
    with _VERROU:
        liste = charger()
    limite = time.time() - heures * 3600
    alertes = []
    for e in liste:
        if not e.get("actif", True):
            continue
        try:
            derniere = datetime.fromisoformat(e["verifie"]).timestamp()
        except (KeyError, ValueError):
            derniere = 0
        if seulement_dues and derniere > limite:
            continue
        alerte = verifier(e)
        if alerte:
            alertes.append(alerte)
    with _VERROU:              # on réécrit en gardant les ajouts / retraits faits pendant la lecture
        actuelle = {e["id"]: e for e in charger()}
        for e in liste:
            if e["id"] in actuelle:
                actuelle[e["id"]] = e
        sauver(list(actuelle.values()))
    return alertes


class VeilleWeb:
    """Toutes les 30 minutes, regarde (dans un fil) s'il y a des pages à relire (une fois par jour)."""

    def __init__(self, reglages: dict | None = None):
        r = reglages or {}
        self.active = r.get("surveiller", True)
        self.heures = r.get("surveiller_heures", 20)
        self.derniere = 0.0
        self.en_cours = False
        self._alertes: list[str] = []
        self.verrou = threading.Lock()

    def verifier_si_besoin(self) -> None:
        if not self.active or self.en_cours or time.time() - self.derniere < 1800 or not FICHIER.exists():
            return
        self.en_cours, self.derniere = True, time.time()
        threading.Thread(target=self._verifier, daemon=True).start()

    def _verifier(self) -> None:
        try:
            alertes = verifier_tout(True, self.heures)
            with self.verrou:
                self._alertes += alertes
        except Exception:
            pass                    # pas d'internet : on réessaiera
        finally:
            self.en_cours = False

    def alertes(self) -> list[str]:
        with self.verrou:
            a, self._alertes = self._alertes, []
        return a
