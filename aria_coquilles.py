#!/usr/bin/env python3
"""
ARIA — comprendre les coquilles et les fautes d'orthographe dans les commandes.

« corbeile 3 », « marqe comme lu », « mes expediateurs » : chaque mot inconnu est rapproché des mots
que les commandes utilisent (distance d'édition : une lettre en trop, en moins, changée ou deux
lettres inversées comptent pour 1).

Prudence, voulue :
  - les mots de moins de 4 lettres et les nombres ne sont jamais touchés ;
  - 1 faute permise jusqu'à 7 lettres, 2 au-delà ;
  - si deux mots sont aussi proches l'un que l'autre, on ne choisit pas ;
  - ARIA n'utilise la phrase corrigée QUE si elle correspond à une commande : une phrase de
    discussion n'est jamais modifiée (voir Aria.repondre).
Aucune bibliothèque à installer.
"""

import unicodedata
from collections.abc import Iterable
from pathlib import Path

# Un vrai mot français n'est jamais « corrigé » (« chat » ne devient pas « chut »).
# Dictionnaire : paquet wfrench (sudo apt install wfrench). Sans lui, une règle de prudence le remplace.
DICTIONNAIRES = (Path("/usr/share/dict/french"), Path("/usr/share/dict/francais"))
_dictionnaire: set[str] | None = None


def _sans_accents(mot: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", mot.lower()) if unicodedata.category(c) != "Mn")


def dictionnaire() -> set[str]:
    """Les mots français connus (sans accents), ou un ensemble vide si aucun dictionnaire n'est installé."""
    global _dictionnaire
    if _dictionnaire is None:
        _dictionnaire = set()
        for chemin in DICTIONNAIRES:
            if chemin.exists():
                with open(chemin, encoding="utf-8", errors="replace") as f:
                    _dictionnaire = {_sans_accents(l.strip()) for l in f if l.strip()}
                break
    return _dictionnaire


def _inversion(a: str, b: str) -> bool:
    """Vrai si b = a avec deux lettres voisines inversées (« mial » / « mail »)."""
    if len(a) != len(b):
        return False
    ecarts = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    return len(ecarts) == 2 and ecarts[1] == ecarts[0] + 1 and a[ecarts[0]] == b[ecarts[1]] and a[ecarts[1]] == b[ecarts[0]]


def distance(a: str, b: str, maxi: int) -> int:
    """Distance de Damerau-Levenshtein (version « transpositions simples »), arrêtée à maxi + 1."""
    if abs(len(a) - len(b)) > maxi:
        return maxi + 1
    avant, ligne = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        nouvelle = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            nouvelle[j] = min(ligne[j] + 1, nouvelle[j - 1] + 1, ligne[j - 1] + (ca != cb))
            if avant is not None and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                nouvelle[j] = min(nouvelle[j], avant[j - 2] + 1)
        if min(nouvelle) > maxi:
            return maxi + 1
        avant, ligne = ligne, nouvelle
    return ligne[-1]


def fautes_permises(mot: str) -> int:
    return 0 if len(mot) < 4 or mot.isdigit() else 1 if len(mot) <= 7 else 2


# Mots courants à ne jamais « corriger », même sans dictionnaire français installé : ils sont à une
# lettre d'un mot de commande (« rappelle » → « appelle » faisait renommer l'utilisateur).
JAMAIS_CORRIGES = {
    "rappelle", "rappelles", "rappeler", "rappel", "rappels", "rappele", "rapelle", "souviens", "souvenir",
    "suggestions", "suggestion", "sugestions", "sugestion", "idees", "conseils", "pourrais", "pourrait",
}


def corriger(phrase: str, vocabulaire: Iterable[str]) -> tuple[str, list[tuple[str, str]]]:
    """phrase déjà normalisée (minuscules, sans accents) -> (phrase corrigée, [(mot tapé, mot compris)])."""
    connus = {v for v in vocabulaire if v}
    francais = dictionnaire() | JAMAIS_CORRIGES
    mots, changements = phrase.split(), []
    for i, mot in enumerate(mots):
        maxi = fautes_permises(mot)
        if not maxi or mot in connus or mot in francais:
            continue
        meilleur, meilleure_d, egalite = None, maxi + 1, False
        for v in connus:
            if len(v) < 4 or abs(len(v) - len(mot)) > maxi:
                continue
            # mots courts, sans dictionnaire : pas de lettre remplacée (« chat » -> « chut »),
            # seulement une lettre en trop / en moins ou deux lettres inversées
            if not francais and len(mot) <= 5 and len(v) == len(mot) and not _inversion(mot, v):
                continue
            d = distance(mot, v, maxi)
            if d < meilleure_d:
                meilleur, meilleure_d, egalite = v, d, False
            elif d == meilleure_d:
                egalite = True
        if meilleur and not egalite:
            mots[i] = meilleur
            changements.append((mot, meilleur))
    return " ".join(mots), changements


def mots_de(textes: Iterable[str]) -> set[str]:
    """Les mots (4 lettres et plus) d'une liste d'expressions : « marque comme lus » -> {marque, comme}."""
    return {m for t in textes for m in str(t).split() if len(m) >= 4 and not m.isdigit()}
