#!/usr/bin/env python3
"""
ARIA — la mémoire à long terme « intelligente » (aucun affichage ici).

Avant, ARIA relisait toujours ses 5 derniers souvenirs, même s'ils n'avaient aucun
rapport avec la question. Maintenant, à chaque question, elle choisit dans son journal :
  - les souvenirs LES PLUS PROCHES de la question (par le sens) ;
  - plus les plus récents (pour garder le fil des derniers jours).
Un petit modèle 3b a peu de place dans sa tête : on ne lui donne que l'utile.

Deux façons de mesurer « proche » :
  1. Les embeddings (si le modèle est installé : ollama pull nomic-embed-text).
     Chaque texte devient une liste de nombres (un « vecteur ») qui représente son
     sens. Deux textes qui parlent de la même chose ont des vecteurs qui pointent
     dans la même direction : on mesure l'angle (similarité cosinus, de -1 à 1).
     « mon jeu vidéo » et « mon RPG » sont proches, même sans mot commun.
  2. Sinon, les mots-clés : on compte les mots importants en commun, en donnant
     plus de poids aux mots rares (un mot présent partout ne veut rien dire).

Les vecteurs sont calculés une seule fois par souvenir et gardés dans
~/.config/cyberdeck/vecteurs.json : le journal lui-même ne change pas de format.
"""

import hashlib
import json
import math

from aria_core import DOSSIER_MEMOIRE, Cerveau, CerveauIndisponible, normaliser

FICHIER_VECTEURS = DOSSIER_MEMOIRE / "vecteurs.json"

# Mots trop courants pour aider à retrouver un souvenir
MOTS_VIDES = set("""
a ai as au aux avec avoir bien bon c ca ce ces cet cette chez comme d dans de des
dis dit du elle elles en encore es est et etait etre eu fait faire fais il ils j je
jour l la le les leur lui m ma mais me meme mes moi mon n ne ni nos notre nous on ou
oui par pas peu peut plus pour pourquoi qu quand que quel quelle quelles quels qui
quoi s sa sans se ses si son suis sur t ta te tes toi ton tous tout tres tu un une
vos votre vous y aujourd hui hier demain ok merci salut bonjour bonsoir stp svp
peux veux sais m a dit demande parle parler souviens rappelle retiens
lire lis montre affiche voir cherche trouve
""".split())


def mots_importants(texte: str) -> list[str]:
    """« Tu te souviens de mes volcans ? » -> ['volca'] (mots tronqués à 5 lettres,
    pour que volcan, volcans et volcanique se retrouvent)."""
    return [m[:5] for m in normaliser(texte).split()
            if len(m) > 2 and m not in MOTS_VIDES and not m.isdigit()]


def cosinus(a: list[float], b: list[float]) -> float:
    produit = sum(x * y for x, y in zip(a, b))
    normes = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return produit / normes if normes else 0.0


class MemoireLongue:
    def __init__(self, cerveau: Cerveau, reglages: dict):
        self.cerveau = cerveau
        self.modele_vecteurs = reglages.get("modele_vecteurs", "nomic-embed-text")
        self.nb_pertinents = reglages.get("souvenirs_pertinents", 3)
        self.nb_recents = reglages.get("souvenirs_recents", 2)
        self.seuil = reglages.get("seuil_pertinence", 0.6)   # similarité minimale (0 à 1)
        # Écart maximal avec le MEILLEUR score. En français, nomic-embed-text donne souvent
        # 55-65 % à tous les souvenirs, même hors sujet : seuls ceux qui se détachent comptent.
        self.ecart = reglages.get("ecart_pertinence", 0.05)
        self.vecteurs_ok = False  # devient vrai si le modèle d'embeddings répond
        self.derniers_sens: dict[int, float] = {}
        self._cache: dict[str, list[float]] = self._charger_cache()

    # ---------------- le cache des vecteurs ----------------

    def _charger_cache(self) -> dict:
        try:
            return json.loads(FICHIER_VECTEURS.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _sauver_cache(self, journal: list[dict]) -> None:
        # On ne garde que les vecteurs des souvenirs encore présents dans le journal.
        utiles = {self._cle(e["resume"]) for e in journal}
        self._cache = {k: v for k, v in self._cache.items() if k in utiles}
        DOSSIER_MEMOIRE.mkdir(parents=True, exist_ok=True)
        FICHIER_VECTEURS.write_text(json.dumps(self._cache), encoding="utf-8")

    def _cle(self, texte: str) -> str:
        return hashlib.sha1(f"{self.modele_vecteurs}|{texte}".encode("utf-8")).hexdigest()

    def oublier_tout(self) -> None:
        self._cache = {}
        FICHIER_VECTEURS.unlink(missing_ok=True)

    # ---------------- les embeddings (via Ollama) ----------------

    def verifier(self) -> str | None:
        """None si la recherche par le sens est disponible, sinon la raison."""
        self.vecteurs_ok = False
        if not self.modele_vecteurs:
            return "recherche par le sens désactivée dans config.json"
        try:
            installes = [m["name"] for m in self.cerveau._requete("/api/tags", delai=5).get("models", [])]
        except CerveauIndisponible:
            return "Ollama injoignable"
        if self.modele_vecteurs not in installes and f"{self.modele_vecteurs}:latest" not in installes:
            return f"pour chercher par le sens : ollama pull {self.modele_vecteurs}"
        self.vecteurs_ok = True
        return None

    def _vecteur(self, texte: str, question: bool = False) -> list[float] | None:
        # nomic-embed-text veut savoir si le texte est une question ou un document.
        prefixe = ""
        if self.modele_vecteurs.startswith("nomic"):
            prefixe = "search_query: " if question else "search_document: "
        try:
            rep = self.cerveau._requete("/api/embed", {"model": self.modele_vecteurs,
                                                       "input": prefixe + texte}, delai=60)
            return rep["embeddings"][0]
        except (CerveauIndisponible, KeyError, IndexError):
            self.vecteurs_ok = False  # on passe aux mots-clés pour la suite de la session
            return None

    def indexer(self, journal: list[dict]) -> int:
        """Calcule les vecteurs des souvenirs qui n'en ont pas encore.
        Renvoie le nombre de souvenirs indexés. À appeler au démarrage."""
        if not self.vecteurs_ok:
            return 0
        nouveaux = 0
        for e in journal:
            cle = self._cle(e["resume"])
            if cle not in self._cache:
                v = self._vecteur(e["resume"])
                if v is None:
                    break
                self._cache[cle] = v
                nouveaux += 1
        if nouveaux:
            self._sauver_cache(journal)
        return nouveaux

    # ---------------- le choix des souvenirs ----------------

    def _scores_mots(self, question: str, journal: list[dict]) -> list[float]:
        """Score par mots-clés : somme des poids des mots en commun (mots rares = gros poids).
        Un mot présent dans plus de la moitié des souvenirs (ton prénom, par exemple)
        ne compte pas : il ne permet pas de distinguer un souvenir d'un autre."""
        mots_q = set(mots_importants(question))
        if not mots_q:
            return [0.0] * len(journal)
        docs = [set(mots_importants(e["resume"])) for e in journal]
        n = len(docs)
        frequence = {m: sum(1 for d in docs if m in d) for m in mots_q}
        utiles = {m for m in mots_q if frequence[m] and (n < 4 or frequence[m] <= n / 2)}
        # idf : log(1 + n / nombre de souvenirs qui contiennent le mot)
        return [sum(math.log(1 + n / frequence[m]) for m in utiles & d) for d in docs]

    def chercher(self, question: str, journal: list[dict], nombre: int) -> list[tuple[float, int]]:
        """Les souvenirs les plus proches de la question : liste (score, position dans le journal),
        du plus proche au moins proche. Seuls ceux qui dépassent le seuil sont gardés."""
        if not journal or nombre <= 0:
            return []
        scores: dict[int, float] = {}
        self.derniers_sens = {}  # proximité par le sens de chaque souvenir (pour l'affichage)
        # 1. Par le sens (si le modèle d'embeddings est là)
        vq = self._vecteur(question, question=True) if self.vecteurs_ok else None
        if vq is not None:
            self.indexer(journal)  # au cas où un souvenir n'aurait pas encore son vecteur
            for i, e in enumerate(journal):
                v = self._cache.get(self._cle(e["resume"]))
                if v is not None:
                    s = cosinus(vq, v)
                    self.derniers_sens[i] = s
            if self.derniers_sens:
                meilleur = max(self.derniers_sens.values())
                for i, s in self.derniers_sens.items():
                    if s >= self.seuil and s >= meilleur - self.ecart:
                        scores[i] = s
        # 2. Par mots-clés, toujours : un mot rare en commun (« Neon Rift ») est un indice
        #    très sûr, que les embeddings ratent parfois (surtout en français).
        #    Score 1 + … : ces souvenirs passent devant ceux trouvés par le sens.
        for i, s in enumerate(self._scores_mots(question, journal)):
            if s > 0:
                scores[i] = max(scores.get(i, 0.0), 1 + s / 100)
        resultats = sorted(((s, i) for i, s in scores.items()), reverse=True)
        return resultats[:nombre]

    def choisir(self, question: str, journal: list[dict]) -> list[dict]:
        """Les souvenirs à donner au modèle : les plus pertinents + les plus récents,
        sans doublon, remis dans l'ordre chronologique."""
        n = len(journal)
        positions = {i for _, i in self.chercher(question, journal, self.nb_pertinents)}
        positions |= set(range(max(0, n - self.nb_recents), n))
        return [journal[i] for i in sorted(positions)]

    def ajouter(self, entree: dict, journal: list[dict]) -> None:
        """À appeler quand un souvenir vient d'être écrit : on calcule son vecteur tout de suite."""
        if self.vecteurs_ok:
            v = self._vecteur(entree["resume"])
            if v is not None:
                self._cache[self._cle(entree["resume"])] = v
                self._sauver_cache(journal)
