"""
La fiche « Ce que je sais de toi » : quelques faits sûrs et stables sur l'utilisateur, écrits par lui
(« Mon jeu s'appelle Mana World », « J'habite à … », « J'aime la synthwave »).

Contrairement aux souvenirs (choisis selon la question, parfois mal résumés), la fiche est TOUJOURS
donnée au modèle, dans le prompt système fixe (gardé en cache par Ollama : pas de ralentissement
une fois lue). En cas de désaccord avec un souvenir, c'est la fiche qui a raison.

Fichier : ~/.config/cyberdeck/fiche.json (hors du dépôt : elle est personnelle).
Commandes : « ma fiche », « ajoute à ma fiche : … », « retire le 2 de ma fiche ».
Fenêtre : PARAMÈTRES › 🪪 Ma fiche.
"""

from __future__ import annotations

import json

from aria_core import DOSSIER_MEMOIRE, normaliser

FICHIER = DOSSIER_MEMOIRE / "fiche.json"
MAXI_LIGNES = 25
MAXI_CARACTERES = 1500          # le prompt système doit rester court (contexte du 4b : ~4 000 tokens)


def charger() -> list[str]:
    try:
        lignes = json.loads(FICHIER.read_text(encoding="utf-8")).get("lignes", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [str(l).strip() for l in lignes if str(l).strip()]


def sauver(lignes: list[str]) -> list[str]:
    """Enregistre (lignes vides et doublons retirés, limites appliquées) et renvoie ce qui est gardé."""
    gardees, vues, total = [], set(), 0
    for l in lignes:
        l = " ".join(str(l).split()).lstrip("-•* ").strip()
        cle = normaliser(l)
        if not l or cle in vues:
            continue
        if len(gardees) >= MAXI_LIGNES or total + len(l) > MAXI_CARACTERES:
            break
        gardees.append(l)
        vues.add(cle)
        total += len(l)
    FICHIER.parent.mkdir(parents=True, exist_ok=True)
    FICHIER.write_text(json.dumps({"lignes": gardees}, indent=1, ensure_ascii=False), encoding="utf-8")
    return gardees


def ajouter(ligne: str) -> bool:
    """False si la ligne y est déjà (ou si la fiche est pleine)."""
    lignes = charger()
    if normaliser(ligne) in {normaliser(l) for l in lignes}:
        return False
    return len(sauver(lignes + [ligne])) > len(lignes)


def retirer(index: int) -> str | None:
    lignes = charger()
    if 0 <= index < len(lignes):
        ligne = lignes.pop(index)
        sauver(lignes)
        return ligne
    return None


def contient_deja(texte: str) -> bool:
    """Un fait (ou presque le même) est-il déjà sur la fiche ?"""
    mots = set(normaliser(texte).split())
    for l in charger():
        autres = set(normaliser(l).split())
        if mots and autres and len(mots & autres) / len(mots | autres) >= 0.6:
            return True
    return False


def texte_prompt(utilisateur: str) -> str:
    """Le paragraphe ajouté au prompt système ("" si la fiche est vide)."""
    lignes = charger()
    if not lignes:
        return ""
    return (f"Fiche de {utilisateur}, écrite par lui-même (« je » = {utilisateur}) : ce sont des faits sûrs. "
            "Ils comptent plus que tes souvenirs : si un souvenir dit autre chose, c'est la fiche qui a raison. "
            "Ne la récite pas, sers-t'en quand c'est utile :\n"
            + "\n".join(f"- {l}" for l in lignes) + "\n")
