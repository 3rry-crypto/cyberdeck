"""
Le ménage de la mémoire : ARIA relit son journal et PROPOSE des corrections. Rien n'est changé sans ton
accord (fenêtre Souvenirs › 🧹 Ménage, ou « fais le ménage de ta mémoire » puis « oui »).

Ce qu'elle repère :
  - les souvenirs vides : rien que l'heure, l'état du deck, « présente-toi », « au revoir »… ;
  - les doublons : deux souvenirs qui disent presque la même chose (on garde le plus récent) ;
  - avec le modèle (un peu plus long, par paquets) : un souvenir qui contredit ta fiche (ancien nom
    d'un projet…), qui se répète, ou qui confond « toi » et « moi » → une version corrigée ;
  - les « retiens que … » qui méritent d'aller sur ta fiche (faits stables sur toi).

Une fois par semaine, quand tu ne lui parles pas, elle prépare ces propositions toute seule et te le
signale d'une ligne discrète.
"""

from __future__ import annotations

import json
import re
from datetime import datetime

import aria_fiche
from aria_core import CerveauIndisponible, normaliser

# morceaux de souvenir qui n'apprennent rien sur toi
VIDES = [
    r"(demande|pose des questions sur|interroge sur|demande quelle est) (l heure|la date|le jour|l etat du deck|"
    r"la meteo du jour)",
    r"(donner|donne|communiquer) l etat du deck",
    r"(de me|de se|me|se) presenter",
    r"(indique|dit|rappele|rappelle) (qu il s appelle|son nom|son prenom|comment il s appelle)",
    r"m a (simplement |seulement )?(dit|ecrit|repondu|demande) \"[^\"]{0,30}\"( et \"[^\"]{0,30}\")?",
    r"(demande de reparler|voulait (discuter|parler)|mentionne qu il voulait (discuter|parler))",
    r"m a (dit|souhaite) (bonjour|bonsoir|au revoir|bonne nuit|merci)",
    r"(test|teste|tester) (le micro|la voix|si je|ma memoire|ta memoire)",
    r"m a demande (si je|ce que je) (me souviens|me rappelle)",
    r"(m a )?repondu que cela irait",
]
TYPES = {"vide": "rien d'utile", "doublon": "doublon", "corriger": "à corriger", "fiche": "pour ta fiche"}


LIAISON = {"les", "des", "questions", "sur", "puis", "aussi", "egalement", "demande", "dit", "ecrit",
           "simplement", "seulement", "lui", "moi", "pose", "que", "cela", "repondu", "nouvelle",
           "personnalite", "avec", "deux", "phrases", "une", "fois", "encore", "ensuite", "indique"}


def est_vide(resume: str, utilisateur: str) -> bool:
    """Le souvenir n'apprend rien : une fois retirés les morceaux sans intérêt (l'heure, « présente-toi »,
    « au revoir »…), il ne reste que des mots de liaison."""
    texte = resume
    for g in "«»“”":
        texte = texte.replace(g, "\"")
    reste = " " + normaliser(texte) + " "
    if utilisateur:
        reste = reste.replace(" " + normaliser(utilisateur) + " ", " ")
    for motif in VIDES:
        reste = re.sub(motif, " ", reste)
    return not [m for m in re.findall(r"[a-z]{3,}", reste) if m not in LIAISON]


def _mots(texte: str) -> set[str]:
    return {m for m in re.findall(r"[a-z]{4,}", normaliser(texte))
            if m not in {"demande", "retenir", "egalement", "aussi", "confirme", "explique"}}


def _proches(a: str, b: str) -> bool:
    x, y = _mots(a), _mots(b)
    return bool(x and y) and len(x & y) / len(x | y) >= 0.7


def suggestions_par_regles(journal: list[dict], utilisateur: str) -> list[dict]:
    """Rapide, sans modèle : souvenirs vides, doublons, « retiens que » pour la fiche."""
    sortie, deja = [], set()
    for i, e in enumerate(journal):
        texte = e.get("resume", "")
        if est_vide(texte, utilisateur):
            sortie.append({"type": "vide", "entree": e, "nouveau": None,
                           "raison": "n'apprend rien sur toi (l'heure, une présentation, un au revoir…)"})
            deja.add(id(e))
    for i, e in enumerate(journal):
        if id(e) in deja:
            continue
        for plus_recent in journal[i + 1:]:
            if id(plus_recent) not in deja and _proches(e.get("resume", ""), plus_recent.get("resume", "")):
                sortie.append({"type": "doublon", "entree": e, "nouveau": None,
                               "raison": f"dit presque la même chose que le souvenir du {plus_recent['date'][:10]}"})
                deja.add(id(e))
                break
    for e in journal:
        m = re.search(r"m'a demandé de retenir\s*:\s*(.+)$", e.get("resume", ""), re.I)
        if m and id(e) not in deja:
            fait = m.group(1).strip().rstrip(".")
            fait = fait[:1].upper() + fait[1:]
            if aria_fiche.contient_deja(fait) or any(_meme_fait(fait, l) for l in aria_fiche.charger()):
                # déjà sur la fiche (peut-être corrigé) : le souvenir ne sert plus et pourrait la contredire
                sortie.append({"type": "doublon", "entree": e, "nouveau": None,
                               "raison": "déjà sur ta fiche (c'est la fiche qui compte)"})
                deja.add(id(e))
            elif 6 <= len(fait) <= 200:
                sortie.append({"type": "fiche", "entree": e, "nouveau": fait,
                               "raison": "un fait stable sur toi : sur ta fiche, je ne l'oublierai jamais"})
    return sortie


def suggestions_du_modele(cerveau, journal: list[dict], utilisateur: str, exclus: set[int],
                          progression=None) -> list[dict]:
    """Par paquets de 10 : le modèle propose une version corrigée des souvenirs qui contredisent la fiche,
    se répètent ou confondent les personnes. Chaque proposition est vérifiée avant d'être gardée."""
    fiche = aria_fiche.charger()
    candidats = [e for e in journal if id(e) not in exclus and e.get("resume")]
    sortie = []
    for debut in range(0, len(candidats), 10):
        paquet = candidats[debut:debut + 10]
        if progression:
            progression(f"je relis mes souvenirs {debut + 1} à {debut + len(paquet)} sur {len(candidats)}…")
        liste = "\n".join(f"{n + 1}. {e['resume']}" for n, e in enumerate(paquet))
        consigne = (
            f"Tu es ARIA, l'IA de {utilisateur}. Voici des souvenirs de ton journal, écrits par toi à la 3e "
            f"personne (« {utilisateur} m'a dit… » ; « moi » = toi, ARIA).\n"
            + (f"Fiche de {utilisateur} (faits sûrs et à jour, écrits par lui ; « je » = lui) :\n"
               + "\n".join(f"- {l}" for l in fiche) + "\n" if fiche else "")
            + f"Souvenirs :\n{liste}\n\n"
            "Trouve seulement les souvenirs qui ont un VRAI défaut :\n"
            "- il contredit la fiche (par exemple un ancien nom de projet) ;\n"
            "- il répète deux fois la même information ;\n"
            f"- il confond les personnes (il dit « lui » pour ARIA ou l'inverse).\n"
            "Pour chacun, écris une version corrigée, dans le même style (« "
            f"{utilisateur} m'a dit… »), sans rien ajouter qui ne soit dans le souvenir ou la fiche. "
            "Ne change jamais le sens, ni les mots cités entre guillemets. Un souvenir correct : n'y touche pas.\n"
            "Réponds en JSON : {\"corrections\": [{\"n\": numéro, \"nouveau\": \"texte corrigé\", "
            "\"raison\": \"en quelques mots\"}]}. S'il n'y a rien à corriger : {\"corrections\": []}."
        )
        try:
            rep = cerveau._requete("/api/chat", {
                "model": cerveau.modele, "stream": False, "format": "json",
                "messages": [{"role": "user", "content": consigne}],
                "options": {"num_predict": 500, "temperature": 0.1}}, delai=400)
            donnees = json.loads(rep.get("message", {}).get("content", "") or "{}")
        except (ValueError, CerveauIndisponible):
            continue
        for c in donnees.get("corrections", []) if isinstance(donnees, dict) else []:
            try:
                n = int(c.get("n")) - 1
            except (TypeError, ValueError, AttributeError):
                continue
            if not 0 <= n < len(paquet):
                continue
            avant = paquet[n]["resume"]
            nouveau = " ".join(str(c.get("nouveau", "")).split())
            # garde-fous : vraie différence, longueur raisonnable, même style, pas d'invention massive
            if (not nouveau or normaliser(nouveau) == normaliser(avant) or len(nouveau) > len(avant) * 1.3 + 40
                    or len(nouveau) < 15 or not normaliser(nouveau).startswith(normaliser(utilisateur)[:3])):
                continue
            # pas de mot nouveau (hors fiche et petits mots de reprise), les citations intactes
            nouveaux_mots = _mots(nouveau) - _mots(avant) - _mots(" ".join(fiche)) - REPRISES
            citations = re.findall(r"[\"«“]([^\"»”]+)[\"»”]", avant)
            if nouveaux_mots or any(normaliser(q) not in normaliser(nouveau) for q in citations):
                continue
            sortie.append({"type": "corriger", "entree": paquet[n], "nouveau": nouveau, "par_modele": True,
                           "raison": str(c.get("raison", "")).strip()[:120] or "à corriger"})
    return sortie


REPRISES = {"derniers", "dernieres", "ceux", "celles", "cela", "egalement", "aussi", "ainsi"}
NOM = r"[A-ZÉÈ][\w'’-]*(?: [A-ZÉÈ][\w'’-]*)*"


def _noms(texte: str) -> set[str]:
    """Les noms propres d'une phrase (sauf le 1er mot, toujours en majuscule, et les mots d'une lettre)."""
    noms = set()
    for m in re.finditer(NOM, texte):
        nom = m.group(0)
        if m.start() == 0 or texte[:m.start()].rstrip().endswith((".", ":", "!", "?", "«")):
            nom = " ".join(nom.split()[1:])       # « Je code… » : « Je » n'est pas un nom
        if len(nom) > 1:
            noms.add(nom.strip())
    return {n for n in noms if n}


def _sans_noms(texte: str) -> set[str]:
    reste = texte
    for n in _noms(texte):
        reste = reste.replace(n, " ")
    return _mots(reste)


def _meme_fait(a: str, b: str) -> bool:
    """Même phrase, aux noms propres près (« …jeu vidéo, Néon Rift, en C++… » / « …Mana-World… »)."""
    x, y = _sans_noms(a), _sans_noms(b)
    return bool(x and y) and len(x & y) / len(x | y) >= 0.6


def renommages_par_comparaison(journal: list[dict]) -> list[tuple[str, str]]:
    """Un « retiens que » et une ligne de la fiche qui disent la même chose avec UN nom différent :
    tu as corrigé le nom sur la fiche → ("Néon Rift", "Mana-World")."""
    paires = []
    fiche = aria_fiche.charger()
    for e in journal:
        m = re.search(r"m'a demandé de retenir\s*:\s*(.+)$", e.get("resume", ""), re.I)
        if not m:
            continue
        fait = m.group(1)[:1].upper() + m.group(1)[1:]
        for ligne in fiche:
            if not _meme_fait(fait, ligne):
                continue
            avant, apres = _noms(fait) - _noms(ligne), _noms(ligne) - _noms(fait)
            if len(avant) == 1 and len(apres) == 1:
                paire = (avant.pop(), apres.pop())
                if paire not in paires:
                    paires.append(paire)
    return paires


def renommages_de_la_fiche() -> list[tuple[str, str]]:
    """« Mon jeu s'appelle Mana World (Néon Rift était un ancien nom) » → [("Néon Rift", "Mana World")]."""
    paires = []
    for ligne in aria_fiche.charger():
        nouveau = re.search(rf"(?:s'appelle|s’appelle|se nomme|nom est)\s+({NOM})", ligne)
        ancien = (re.search(rf"({NOM})\s+(?:était|c'était|est)\s+(?:un |son |l'|l’)?ancien nom", ligne)
                  or re.search(rf"(?:anciennement|ancien nom\s*:?|avant\s*:)\s*({NOM})", ligne))
        if nouveau and ancien and ancien.group(1) != nouveau.group(1):
            paires.append((ancien.group(1), nouveau.group(1)))
    return paires


def remplacements(journal: list[dict], ancien: str, nouveau: str) -> list[dict]:
    """Propositions pour remplacer partout un nom (sans le modèle : sûr)."""
    motif = re.compile(rf"\b{re.escape(ancien)}\b", re.I)
    sortie = []
    for e in journal:
        texte = e.get("resume", "")
        if motif.search(texte):
            sortie.append({"type": "corriger", "entree": e, "nouveau": motif.sub(nouveau, texte),
                           "raison": f"« {ancien} » → « {nouveau} »"})
    return sortie


def analyser(cerveau, journal: list[dict], utilisateur: str, avec_modele: bool = True,
             progression=None) -> list[dict]:
    """Toutes les propositions (rien n'est modifié ici)."""
    regles = suggestions_par_regles(journal, utilisateur)
    exclus = {id(s["entree"]) for s in regles if s["type"] in ("vide", "doublon")}
    for ancien, nouveau in renommages_de_la_fiche() + renommages_par_comparaison(journal):
        for s in remplacements(journal, ancien, nouveau):
            if id(s["entree"]) not in exclus:
                regles.append(s)
                exclus.add(id(s["entree"]))
    # une proposition « pour ta fiche » reprend le texte déjà renommé
    renomme = {id(s["entree"]): s["nouveau"] for s in regles if s["type"] == "corriger"}
    for s in regles:
        if s["type"] == "fiche" and id(s["entree"]) in renomme:
            m = re.search(r"m'a demandé de retenir\s*:\s*(.+)$", renomme[id(s["entree"])], re.I)
            if m:
                s["nouveau"] = m.group(1).strip().rstrip(".")
                s["nouveau"] = s["nouveau"][:1].upper() + s["nouveau"][1:]
    modele = []
    if avec_modele and cerveau is not None:
        modele = suggestions_du_modele(cerveau, journal, utilisateur, exclus, progression)
    return regles + modele


def appliquer(journal: list[dict], choisies: list[dict]) -> dict:
    """Applique les propositions choisies DANS la liste du journal (celle du moteur).
    Renvoie les comptes et les entrées modifiées (à réindexer pour la recherche par le sens)."""
    bilan = {"supprimes": 0, "corriges": 0, "fiche": 0, "a_indexer": []}
    a_supprimer = {id(s["entree"]) for s in choisies if s["type"] in ("vide", "doublon")}
    for s in choisies:
        if s["type"] == "corriger" and id(s["entree"]) not in a_supprimer and any(e is s["entree"] for e in journal):
            s["entree"]["resume"] = s["nouveau"]
            s["entree"]["modifie_le"] = datetime.now().isoformat(timespec="minutes")
            bilan["corriges"] += 1
            bilan["a_indexer"].append(s["entree"])
        elif s["type"] == "fiche" and aria_fiche.ajouter(s["nouveau"]):
            bilan["fiche"] += 1
    avant = len(journal)
    journal[:] = [e for e in journal if id(e) not in a_supprimer]
    bilan["supprimes"] = avant - len(journal)
    return bilan


def description(s: dict) -> str:
    if s["type"] == "corriger":
        return f"corriger en : « {s['nouveau']} »"
    if s["type"] == "fiche":
        return f"ajouter à ta fiche : « {s['nouveau']} »"
    return "l'oublier"
