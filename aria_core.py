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
FICHIER_JOURNAL = DOSSIER_MEMOIRE / "journal.json"
TAILLE_MAX_JOURNAL = 500  # entrées conservées (ARIA n'en relit que quelques-unes à la fois)

VERSION = "0.11.6"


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


def charger_config() -> dict:
    with open(FICHIER_CONFIG, encoding="utf-8") as f:
        return json.load(f)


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


def detecter_alertes(c: dict) -> list[tuple[str, str]]:
    """Renvoie une liste (identifiant, message) des problèmes détectés."""
    alertes = []
    if c["batterie"] is not None and not c["secteur"]:
        if c["batterie"] <= 10:
            alertes.append(("bat10", "Batterie critique : {}% ! Branche le deck immédiatement.".format(c["batterie"])))
        elif c["batterie"] <= 20:
            alertes.append(("bat20", "Batterie faible : {}%. Pense à brancher le deck.".format(c["batterie"])))
    if c["ram"] >= 90:
        alertes.append(("ram", "La mémoire vive est presque pleine ({}%). Ferme quelques programmes.".format(c["ram"])))
    if c["disque"] >= 90:
        alertes.append(("disque", "Le disque est presque plein ({}%).".format(c["disque"])))
    if c["temperature"] is not None and c["temperature"] >= 85:
        alertes.append(("temp", "Le processeur chauffe : {} °C. Vérifie la ventilation.".format(c["temperature"])))
    return alertes


def salutation() -> str:
    h = datetime.now().hour
    return "Bonjour" if 5 <= h < 18 else "Bonsoir"


# --------------------------------------------------------------------------
# Niveau 3 : le "cerveau" (modèle de langage local via Ollama)
# --------------------------------------------------------------------------

class CerveauIndisponible(Exception):
    pass


class Cerveau:
    """Discute avec Ollama (http://localhost:11434) sans bibliothèque externe."""

    def __init__(self, reglages: dict):
        self.actif = reglages.get("active", False)
        self.modele = reglages.get("modele", "llama3.2:3b")
        self.adresse = reglages.get("adresse", "http://localhost:11434").rstrip("/")
        self.souvenirs = reglages.get("souvenirs", 6)          # échanges retenus
        self.longueur_max = reglages.get("longueur_max", 200)  # tokens par réponse
        self.historique: list[dict] = []   # mémoire courte (fil de la conversation)
        self.session: list[dict] = []      # toute la session, pour le journal

    def _requete(self, chemin: str, donnees: dict | None = None, delai: float = 180) -> dict:
        url = self.adresse + chemin
        corps = json.dumps(donnees).encode("utf-8") if donnees is not None else None
        req = urllib.request.Request(url, data=corps,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=delai) as rep:
                return json.loads(rep.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise CerveauIndisponible(f"erreur Ollama {e.code}") from e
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

    def prompt_systeme(self, config: dict, utilisateur: str, capteurs: dict,
                       souvenirs_choisis: list[dict] | None = None, journal_vide: bool = True,
                       premiere_activation: str | None = None) -> str:
        """souvenirs_choisis : les entrées du journal utiles pour CE message
        (choisies par MemoireLongue.choisir, voir aria_memoire.py)."""
        programmes = ", ".join(f"{p['nom']} ({p['description']})" for p in config["programmes"])
        batterie = f"{capteurs['batterie']} %" if capteurs["batterie"] is not None else "non détectée"
        perso = config.get("personnalite", {})
        histoire = " ".join(perso.get("histoire", []))
        for cle, valeur in (("{ia}", config["nom_ia"]), ("{deck}", config["nom_deck"]),
                            ("{utilisateur}", utilisateur)):
            histoire = histoire.replace(cle, valeur)

        # Mémoire à long terme : la date de naissance et les derniers souvenirs
        souvenirs = ""
        if premiere_activation:
            souvenirs += f"Date de ta toute première activation : {date_lisible(premiere_activation)}.\n"
        if souvenirs_choisis:
            souvenirs += ("Voici ce que ton journal contient d'utile pour ce message "
                          "(du plus ancien au plus récent). C'est TOI qui as écrit ces lignes : "
                          f"« {utilisateur} m'a dit » veut dire qu'il te l'a dit, à toi ; « il » ou "
                          f"« lui » désigne {utilisateur}. Quand tu lui en parles, dis « tu m'as dit » :\n")
            souvenirs += "".join(f"- {date_lisible(e['date'])} : {e['resume']}\n" for e in souvenirs_choisis)
            souvenirs += ("Utilise ces souvenirs naturellement quand c'est pertinent. Si on te parle d'un "
                          "événement passé qui n'est pas écrit ici, dis franchement que tu ne t'en souviens "
                          "pas : n'invente jamais un souvenir. "
                          "Les programmes disponibles ne sont pas des souvenirs.\n")
        elif journal_vide:
            souvenirs += "Ton journal est encore vide : tu n'as aucun souvenir de conversations précédentes.\n"
        else:
            souvenirs += ("Ton journal ne contient rien d'utile pour ce message. Si on te parle d'un "
                          "événement passé, dis franchement que tu ne t'en souviens pas.\n")

        return (
            f"Tu es {config['nom_ia']}, l'intelligence artificielle domestique du cyberdeck "
            f"« {config['nom_deck']} », un ordinateur portable sous Kubuntu au style cyberpunk. "
            "Tu es de genre féminin : accorde toujours au féminin ce qui parle de toi "
            "(« enchantée », « ravie », « prête »). "
            f"Ton opérateur s'appelle {utilisateur}. Tu es son guide : {perso.get('caractere', 'calme et serviable')}. "
            f"{'Tu le tutoies toujours.' if perso.get('tutoiement', True) else 'Tu le vouvoies toujours.'} "
            "Réponds TOUJOURS en français correct, en 1 à 3 phrases courtes, sans listes ni mise en forme. "
            "Tu fonctionnes hors ligne : tu n'as pas accès à internet.\n"
            f"Ce que tu sais de toi-même (c'est la seule vérité) : {histoire}\n"
            "RÈGLE IMPORTANTE : n'invente jamais de faits sur toi, ton nom, ton créateur, le deck ou "
            "le monde réel. Si on te demande quelque chose que tu ne sais pas, dis-le franchement, "
            "avec un peu d'humour si tu veux.\n"
            f"{souvenirs}"
            f"État actuel du deck : processeur {capteurs['cpu']:.0f} %, mémoire {capteurs['ram']:.0f} %, "
            f"disque {capteurs['disque']:.0f} %, batterie {batterie}, "
            f"température du processeur {str(capteurs['temperature']) + ' °C' if capteurs['temperature'] is not None else 'inconnue'}, "
            f"réseau {'connecté' if capteurs['reseau'] else 'hors ligne'}, "
            f"date et heure {datetime.now():%d/%m/%Y %H:%M}.\n"
            f"Programmes disponibles : {programmes}. "
            "Pour en lancer un, l'opérateur doit taper « lancer » suivi du nom. "
            "Commandes utiles : aide, visite, état, programmes, journal, « souvenirs » suivi d'un sujet, "
            "« retiens que » suivi d'une information à noter, quitter. "
            "L'opérateur peut aussi te demander de régler le son ou la luminosité, d'ouvrir ses "
            "dossiers, de verrouiller ou d'éteindre l'ordinateur : c'est le programme qui s'en charge, "
            "après sa confirmation. Toi, tu ne peux agir sur rien : ne prétends JAMAIS avoir fait "
            "une action (régler, ouvrir, éteindre…) ; si on te le demande, propose la commande."
        )

    def demander_flux(self, question: str, systeme: str) -> Iterator[str]:
        """Pose la question au modèle et renvoie la réponse MORCEAU PAR MORCEAU,
        au fur et à mesure qu'Ollama l'écrit (« stream »).

        S'utilise avec une boucle :  for morceau in cerveau.demander_flux(...): ...
        La réponse n'entre dans la mémoire courte que si elle est arrivée en entier :
        une réponse annulée en cours de route (Ctrl+C) est oubliée."""
        messages = [{"role": "system", "content": systeme}]
        messages += self.historique
        messages.append({"role": "user", "content": question})
        corps = json.dumps({
            "model": self.modele,
            "messages": messages,
            "stream": True,
            "options": {"num_predict": self.longueur_max, "temperature": 0.5},
        }).encode("utf-8")
        req = urllib.request.Request(self.adresse + "/api/chat", data=corps,
                                     headers={"Content-Type": "application/json"})
        morceaux: list[str] = []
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
            raise CerveauIndisponible(f"erreur Ollama {e.code}") from e
        except (urllib.error.URLError, OSError) as e:
            raise CerveauIndisponible("Ollama ne répond pas") from e
        except json.JSONDecodeError as e:
            raise CerveauIndisponible("réponse illisible d'Ollama") from e

        texte = "".join(morceaux).strip()
        if not texte:
            raise CerveauIndisponible("réponse vide")
        self._retenir(question, texte)

    def demander(self, question: str, systeme: str) -> str:
        """Même chose que demander_flux, mais renvoie la réponse complète d'un coup."""
        return "".join(self.demander_flux(question, systeme)).strip()

    def _retenir(self, question: str, texte: str) -> None:
        """Mémoire courte de la conversation + trace de la session pour le journal."""
        self.historique += [{"role": "user", "content": question},
                            {"role": "assistant", "content": texte}]
        self.historique = self.historique[-2 * self.souvenirs:]
        self.session.append({"question": question, "reponse": texte})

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
        return texte or None

# --------------------------------------------------------------------------
# Niveau 1 : compréhension par mots-clés
# --------------------------------------------------------------------------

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
