"""
ARIA — lire un dépôt GitHub (v0.48). LECTURE SEULE : ARIA ne pousse, ne crée et ne modifie rien.

« que dit le README de mon dépôt », « lis src/save.cpp sur github », « les derniers commits »,
« les pull requests ouvertes », « cherche SafeArrival dans le dépôt », « liste les fichiers de src ».

Comme pour les outils du deck, ce n'est pas le modèle qui décide : la demande est reconnue ici
avec des règles simples, ce module va chercher le texte sur GitHub, et aria.py le donne au modèle
seulement pour expliquer ou résumer.

Dépôt privé : il faut un jeton (token) GitHub en lecture seule, rangé dans le trousseau :
    secret-tool store --label="GitHub ARIA" service github utilisateur aria
(sur github.com : Settings › Developer settings › Fine-grained tokens › un seul dépôt,
 permission « Contents : Read-only », plus « Pull requests : Read-only » si tu veux les PR).
Sans jeton, seuls les dépôts publics sont lisibles. Le jeton n'est jamais affiché ni écrit.
"""

from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request

import aria_secrets

API = "https://api.github.com"
DEPOT_DEFAUT = "3rry-crypto/jeu-vid-o"
MAX_TEXTE = 12000          # caractères donnés au modèle (Gemma 3 : assez pour un fichier, pas tout le dépôt)


class GithubIndisponible(Exception):
    """Réseau coupé, dépôt introuvable, jeton refusé… (message lisible pour l'utilisateur)."""


def _jeton() -> str | None:
    j = aria_secrets.chercher({"service": "github", "utilisateur": "aria"})
    return j.strip() if j else None      # un espace ou un retour à la ligne collé avec le jeton le rendrait invalide


def _requete(chemin: str, brut: bool = False, params: dict | None = None):
    url = API + chemin + (("?" + urllib.parse.urlencode(params)) if params else "")
    entetes = {"User-Agent": "ARIA-cyberdeck", "X-GitHub-Api-Version": "2022-11-28",
               "Accept": "application/vnd.github.raw+json" if brut else "application/vnd.github+json"}
    jeton = _jeton()
    if jeton:
        entetes["Authorization"] = f"Bearer {jeton}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=entetes), timeout=20) as r:
            donnees = r.read()
    except urllib.error.HTTPError as e:
        try:      # la raison donnée par GitHub (« Bad credentials », « Resource not accessible… »)
            raison = json.loads(e.read().decode("utf-8", "replace")).get("message", "")
        except Exception:
            raison = ""
        detail = f" — GitHub dit : « {raison} »" if raison else ""
        if e.code == 404:
            raise GithubIndisponible(f"introuvable (dépôt privé : le jeton ne couvre pas ce dépôt ?){detail}") from None
        if e.code == 401:
            raise GithubIndisponible(f"jeton refusé (mal copié, expiré ou révoqué){detail}") from None
        if e.code == 403:
            raise GithubIndisponible(f"accès interdit (permission manquante ou limite atteinte){detail}") from None
        raise GithubIndisponible(f"GitHub a répondu {e.code}{detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise GithubIndisponible("GitHub ne répond pas (réseau ?)") from None
    if brut:
        return donnees.decode("utf-8", errors="replace")
    return json.loads(donnees.decode("utf-8"))


def couper(texte: str, autour: str = "", maxi: int = MAX_TEXTE) -> tuple[str, bool]:
    """Le texte, raccourci à ~maxi caractères (centré sur `autour` s'il y figure). (texte, coupé ?)"""
    if len(texte) <= maxi:
        return texte, False
    debut = 0
    if autour:
        i = texte.lower().find(autour.lower())
        if i >= 0:
            debut = max(0, i - maxi // 3)
    return texte[debut:debut + maxi], True


# ---------------------------------------------------------------- lectures

def readme(depot: str) -> str:
    return _requete(f"/repos/{depot}/readme", brut=True)


def fichier(depot: str, chemin: str, branche: str = "") -> str:
    params = {"ref": branche} if branche else None
    chemin = urllib.parse.quote(chemin.strip("/"))
    donnees = _requete(f"/repos/{depot}/contents/{chemin}", brut=True, params=params)
    if donnees.lstrip().startswith("[{"):        # c'est un dossier : la liste de ses fichiers
        return "\n".join(e["path"] + ("/" if e["type"] == "dir" else "") for e in json.loads(donnees))
    return donnees


def arbre(depot: str, branche: str = "") -> list[str]:
    """Tous les chemins de fichiers du dépôt (branche par défaut si vide)."""
    if not branche:
        branche = _requete(f"/repos/{depot}")["default_branch"]
    d = _requete(f"/repos/{depot}/git/trees/{urllib.parse.quote(branche)}", params={"recursive": "1"})
    return [e["path"] for e in d.get("tree", []) if e.get("type") == "blob"]


def commits(depot: str, branche: str = "", n: int = 5) -> list[dict]:
    params = {"per_page": n}
    if branche:
        params["sha"] = branche
    return [{"sha": c["sha"][:7], "date": c["commit"]["author"]["date"][:10],
             "auteur": c["commit"]["author"]["name"], "message": c["commit"]["message"].splitlines()[0]}
            for c in _requete(f"/repos/{depot}/commits", params=params)]


def pull_requests(depot: str, etat: str = "open") -> list[dict]:
    return [{"numero": p["number"], "titre": p["title"], "branche": p["head"]["ref"],
             "vers": p["base"]["ref"], "date": p["created_at"][:10]}
            for p in _requete(f"/repos/{depot}/pulls", params={"state": etat, "per_page": 10})]


def branches(depot: str) -> list[str]:
    return [b["name"] for b in _requete(f"/repos/{depot}/branches", params={"per_page": 50})]


def chercher(depot: str, terme: str, n: int = 8) -> list[str]:
    """Les fichiers du dépôt qui contiennent `terme` (recherche de code GitHub ; demande un jeton)."""
    d = _requete("/search/code", params={"q": f"{terme} repo:{depot}", "per_page": n})
    return [e["path"] for e in d.get("items", [])]


# ---------------------------------------------------------------- comprendre la demande

LIEN = re.compile(r"github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?(?:/(?:blob|tree)/([\w./-]+?)/([^\s?#]+))?(?:[\s?#]|$)")
DEPOT = re.compile(r"\b([\w.-]+/[\w.-]+)\b")
CHEMIN = re.compile(r"(?<![\w/])((?:[\w.-]+/)*[\w-]+\.[A-Za-z0-9]{1,6})(?![\w/])")   # src/save.cpp, README.md
DOSSIER = re.compile(r"\b(?:dossier|repertoire|répertoire|fichiers de|fichiers du dossier)\s+([\w./-]+)", re.I)
BRANCHE = re.compile(r"\b(?:branche|branch)\s+([\w./-]+)", re.I)
TERME = re.compile(r"\b(?:cherche|chercher|trouve|trouver|où est|ou est|où se trouve|ou se trouve)\s+"
                   r"[«\"']?([\w.:<>~-]+)[»\"']?", re.I)


def comprendre(phrase_brute: str, depot_defaut: str = DEPOT_DEFAUT) -> dict:
    """Ce que veut l'utilisateur. phrase_brute = la phrase d'origine (avec points et barres obliques).
    Renvoie {"type": readme|fichier|dossier|arbre|commits|pr|branches|chercher, "depot", "chemin",
    "branche", "terme"}."""
    p = phrase_brute.strip()
    bas = p.lower()
    q = {"type": "readme", "depot": depot_defaut, "chemin": "", "branche": "", "terme": ""}
    lien = LIEN.search(p)
    if lien:
        q["depot"] = lien.group(1)
        if lien.group(3):
            q.update(type="fichier", branche=lien.group(2), chemin=lien.group(3))
            return q
    else:
        for m in DEPOT.finditer(p):
            if "." not in m.group(1).split("/")[-1] and not m.group(1).startswith(("src/", "assets/", "tools/")):
                q["depot"] = m.group(1)
                break
    b = BRANCHE.search(p)
    if b:
        q["branche"] = b.group(1).strip(".")
    if re.search(r"\bcommits?\b|\bhistorique\b|\bmodifications? recentes?\b|derni[eè]res? modif", bas):
        q["type"] = "commits"
    elif re.search(r"\bpull ?requests?\b|\bpr\b|\bdemandes? de fusion\b", bas):
        q["type"] = "pr"
    elif re.search(r"\bbranches\b|quelles branches", bas):
        q["type"] = "branches"
    elif TERME.search(p) and not CHEMIN.search(p.split(TERME.search(p).group(0))[0]):
        q.update(type="chercher", terme=TERME.search(p).group(1))
    elif CHEMIN.search(p) and not re.search(r"\breadme\b", bas):
        chemin = CHEMIN.search(p).group(1)
        if chemin.lower() != q["depot"].lower():
            q.update(type="fichier", chemin=chemin)
    elif DOSSIER.search(p):
        q.update(type="dossier", chemin=DOSSIER.search(p).group(1).strip("/."))
    elif re.search(r"\b(liste|lister|arborescence|tous les fichiers|quels fichiers|structure)\b", bas):
        q["type"] = "arbre"
    return q


def consigne(question: str, titre: str, contenu: str, coupe: bool, utilisateur: str) -> str:
    return (f"{utilisateur} te demande : « {question} ».\n"
            f"Voici {titre}, lu sur GitHub" + (" (extrait : le fichier est plus long)" if coupe else "") + ".\n"
            "Réponds en français, clairement et brièvement, en t'appuyant UNIQUEMENT sur ce contenu. "
            "Si la réponse n'y est pas, dis-le simplement, sans inventer.\n\n"
            f"--- DÉBUT ---\n{contenu}\n--- FIN ---")
