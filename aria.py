#!/usr/bin/env python3
"""
ARIA — IA domestique du cyberdeck (prototype niveaux 1 + 2 + 3).

  Niveau 1 : personnalité scriptée, visite guidée, réponses par mots-clés.
  Niveau 2 : lecture de l'état réel du système (batterie, CPU, RAM, disque,
             réseau, température) et alertes automatiques.
  Niveau 3 : conversation libre grâce à un modèle de langage local (Ollama).
             Si Ollama n'est pas lancé, ARIA continue de marcher en mode 1 + 2.

Fonctionne entièrement hors ligne.
Dépendances : rich, psutil  (sudo apt install python3-rich python3-psutil)
Niveau 3    : Ollama + un modèle  (ollama pull llama3.2:3b)

Lancement : python3 aria.py            (avec animations)
            python3 aria.py --rapide   (sans animations)
"""

import json
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import psutil
from rich.console import Console
from rich.panel import Panel
from rich.progress_bar import ProgressBar
from rich.table import Table
from rich.text import Text

# --------------------------------------------------------------------------
# Configuration et mémoire
# --------------------------------------------------------------------------

DOSSIER = Path(__file__).resolve().parent
FICHIER_CONFIG = DOSSIER / "config.json"
DOSSIER_MEMOIRE = Path.home() / ".config" / "cyberdeck"
FICHIER_MEMOIRE = DOSSIER_MEMOIRE / "memoire.json"
FICHIER_JOURNAL = DOSSIER_MEMOIRE / "journal.json"
TAILLE_MAX_JOURNAL = 100  # entrées conservées au maximum

COULEUR_IA = "bold cyan"
COULEUR_ALERTE = "bold red"
COULEUR_OK = "green"

VERSION = "0.6"

console = Console()
RAPIDE = "--rapide" in sys.argv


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
# Affichage : la "voix" de l'IA
# --------------------------------------------------------------------------

class Voix:
    def __init__(self, config: dict, memoire: dict):
        self.config = config
        self.memoire = memoire

    def remplir(self, texte: str) -> str:
        """Remplace {ia}, {deck}, {utilisateur} dans les textes."""
        try:
            return texte.format(
                ia=self.config["nom_ia"],
                deck=self.config["nom_deck"],
                utilisateur=self.memoire.get("utilisateur") or "opérateur",
            )
        except (KeyError, IndexError, ValueError):
            return texte  # texte contenant des accolades : affiché tel quel

    def parler(self, texte: str, style: str = "white", brut: bool = False) -> None:
        """Affiche le texte lettre par lettre, comme une IA qui 'parle'.
        brut=True : texte affiché tel quel (pour les réponses du modèle)."""
        if not brut:
            texte = self.remplir(texte)
        console.print(f"[{COULEUR_IA}]{self.config['nom_ia']} ›[/] ", end="")
        if RAPIDE:
            console.print(texte, style=style, markup=False, highlight=False)
            return
        vitesse = self.config.get("vitesse_texte", 0.02)
        for lettre in texte:
            console.print(lettre, style=style, end="", markup=False, highlight=False)
            time.sleep(vitesse * (6 if lettre in ".!?" else 1))
        console.print()

    def alerte(self, texte: str) -> None:
        self.parler("⚠ " + texte, style=COULEUR_ALERTE)


def pause(secondes: float) -> None:
    if not RAPIDE:
        time.sleep(secondes)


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


def barre(pourcentage: float, inverse: bool = False, largeur: int = 25) -> ProgressBar:
    """Barre colorée : vert / jaune / rouge selon le niveau."""
    niveau = 100 - pourcentage if inverse else pourcentage
    couleur = "green" if niveau < 60 else "yellow" if niveau < 85 else "red"
    return ProgressBar(total=100, completed=pourcentage, width=largeur, complete_style=couleur)


def tableau_etat(c: dict, largeur_barre: int = 25, compact: bool = False) -> Table:
    """Le tableau d'état du deck (utilisé par la commande « état » et par l'interface)."""
    t = Table.grid(padding=(0, 1 if compact else 2))
    t.add_column(style="bold")
    t.add_column()
    t.add_column(justify="right")

    lb = largeur_barre
    t.add_row("CPU" if compact else "Processeur", barre(c["cpu"], largeur=lb), f"{c['cpu']:.0f} %")
    t.add_row("RAM" if compact else "Mémoire", barre(c["ram"], largeur=lb), f"{c['ram']:.0f} %")
    t.add_row("Disque", barre(c["disque"], largeur=lb), f"{c['disque']:.0f} %")
    if c["batterie"] is not None:
        etat = ("⚡" if c["secteur"] else "") if compact else ("⚡ secteur" if c["secteur"] else "sur batterie")
        t.add_row("Batterie", barre(c["batterie"], inverse=True, largeur=lb),
                  f"{c['batterie']} % {etat}" if compact else f"{c['batterie']} % ({etat})")
    else:
        t.add_row("Batterie", Text("non détectée", style="dim"), "")
    if c["temperature"] is not None:
        t.add_row("Température", Text(""), f"{c['temperature']} °C")
    if compact:
        t.add_row("Réseau", Text("● connecté" if c["reseau"] else "○ hors ligne",
                                 style=COULEUR_OK if c["reseau"] else "dim"), "")
        t.add_row("Allumé", Text(duree_lisible(c["allume_depuis"])), "")
    else:
        t.add_row("Réseau", Text(c["reseau"] or "hors ligne", style=COULEUR_OK if c["reseau"] else "dim"), "")
        t.add_row("Allumé depuis", Text(duree_lisible(c["allume_depuis"])), "")
    return t


def afficher_etat(c: dict, nom_deck: str) -> None:
    t = tableau_etat(c)
    console.print(Panel(t, title=f"[bold]ÉTAT DE {nom_deck}[/]", border_style="cyan", expand=False))


# --------------------------------------------------------------------------
# Séquence de démarrage
# --------------------------------------------------------------------------

LOGO = r"""
   ___   ____  ____ ___
  / _ | / __ \/  _//   |
 / __ |/ /_/ // / / /| |
/_/ |_/_/ \_\___//_/ |_|
"""


def sequence_boot(config: dict) -> dict:
    console.clear()
    console.print(Text(LOGO, style=COULEUR_IA))
    console.print(f"[dim]Intelligence domestique de {config['nom_deck']} — v{VERSION}[/]\n")

    etapes = [
        "Initialisation du noyau cognitif",
        "Lecture des capteurs système",
        "Chargement de la base de connaissances",
        "Vérification des programmes installés",
        "Synchronisation de la mémoire",
    ]
    largeur = max(len(e) for e in etapes) + 4
    for etape in etapes:
        console.print(f"  {etape} [dim]{'.' * (largeur - len(etape))}[/] ", end="")
        pause(0.35)
        console.print(f"[{COULEUR_OK}][ OK ][/]")
    pause(0.3)

    capteurs = lire_capteurs()
    console.print()
    return capteurs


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
        self.souvenirs_long_terme = reglages.get("souvenirs_long_terme", 5)  # entrées du journal relues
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
                       journal: list[dict] | None = None, premiere_activation: str | None = None) -> str:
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
        recents = (journal or [])[-self.souvenirs_long_terme:] if self.souvenirs_long_terme else []
        if recents:
            souvenirs += ("Tes souvenirs des conversations précédentes, extraits de ton journal "
                          "(du plus ancien au plus récent) :\n")
            souvenirs += "".join(f"- {date_lisible(e['date'])} : {e['resume']}\n" for e in recents)
            souvenirs += ("Utilise ces souvenirs naturellement quand c'est pertinent. Ce sont tes SEULS "
                          "souvenirs : ne mentionne jamais un événement passé qui n'y est pas écrit. "
                          "Les programmes disponibles ne sont pas des souvenirs.\n")
        else:
            souvenirs += "Ton journal est encore vide : tu n'as aucun souvenir de conversations précédentes.\n"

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
            "Commandes utiles : aide, visite, état, programmes, journal, quitter."
        )

    def demander(self, question: str, systeme: str) -> str:
        messages = [{"role": "system", "content": systeme}]
        messages += self.historique
        messages.append({"role": "user", "content": question})
        rep = self._requete("/api/chat", {
            "model": self.modele,
            "messages": messages,
            "stream": False,
            "options": {"num_predict": self.longueur_max, "temperature": 0.5},
        })
        texte = rep.get("message", {}).get("content", "").strip()
        if not texte:
            raise CerveauIndisponible("réponse vide")
        # Mémoire courte de la conversation
        self.historique += [{"role": "user", "content": question},
                            {"role": "assistant", "content": texte}]
        self.historique = self.historique[-2 * self.souvenirs:]
        self.session.append({"question": question, "reponse": texte})
        return texte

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
            "Réponds uniquement avec le résumé."
        )
        rep = self._requete("/api/chat", {
            "model": self.modele,
            "messages": [{"role": "user", "content": consigne}],
            "stream": False,
            "options": {"num_predict": 100, "temperature": 0.1},
        })
        texte = rep.get("message", {}).get("content", "").strip().strip('"«» ')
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


class Aria:
    def __init__(self):
        self.config = charger_config()
        self.memoire = charger_memoire()
        self.voix = Voix(self.config, self.memoire)
        self.alertes_signalees: set[str] = set()
        self.actif = True
        self.cerveau = Cerveau(self.config.get("ia_locale", {}))
        self.cerveau_pret = False
        self.journal = charger_journal()
        self.derniere_entree = ""  # phrase d'origine (avec majuscules et accents)

        # Intentions "dynamiques" : réponses calculées à partir du système.
        # Ordre = priorité. (mots-clés, fonction)
        self.intentions = [
            (["quitter", "au revoir", "bye", "exit", "eteins toi"], self.cmd_quitter),
            (["efface ton journal", "oublie tout", "efface ta memoire"], self.cmd_effacer_journal),
            (["journal", "souvenirs", "tes souvenirs"], self.cmd_journal),
            (["la derniere fois", "on a parle", "dernier souvenir", "on s est dit"], self.cmd_derniere_fois),
            (["aide", "help", "commandes", "perdu"], self.cmd_aide),
            (["visite", "visite guidee"], self.cmd_visite),
            (["lancer", "lance", "ouvre", "demarre"], self.cmd_lancer),
            (["programmes", "applications", "apps", "logiciels"], self.cmd_programmes),
            (["etat", "statut", "status", "rapport", "diagnostic"], self.cmd_etat),
            (["batterie", "autonomie"], self.cmd_batterie),
            (["temperature", "chauffe"], self.cmd_temperature),
            (["memoire", "ram"], self.cmd_ram),
            (["disque", "stockage", "espace disque"], self.cmd_disque),
            (["reseau", "wifi", "internet", "connecte", "connexion"], self.cmd_reseau),
            (["heure"], self.cmd_heure),
            (["date", "quel jour"], self.cmd_date),
            (["appelle moi", "mon nom est", "je m appelle", "change mon nom"], self.cmd_nom),
            (["efface", "effacer", "clear", "nettoie"], self.cmd_effacer),
            (["oublie", "nouvelle conversation"], self.cmd_oublier),
        ]

    # ---------------- démarrage ----------------

    def demarrer(self) -> None:
        capteurs = sequence_boot(self.config)
        self.memoire["demarrages"] = self.memoire.get("demarrages", 0) + 1
        self.memoire.setdefault("premiere_activation", datetime.now().isoformat(timespec="minutes"))
        premier = self.memoire["demarrages"] == 1 or not self.memoire.get("utilisateur")

        if premier:
            self.voix.parler(f"{salutation()}. Système en ligne.")
            self.voix.parler("Je suis {ia}, l'intelligence domestique de ce deck.")
            self.voix.parler("C'est notre première rencontre. Comment dois-je t'appeler ?")
            nom = console.input("[bold yellow]TOI ›[/] ").strip()
            self.memoire["utilisateur"] = nom or "opérateur"
            self.voix.parler("Enchantée, {utilisateur}. Je m'en souviendrai.")
            sauver_memoire(self.memoire)
            reponse = console.input(
                "[bold yellow]TOI ›[/] [dim](tu veux une visite guidée ? o/n)[/] "
            )
            if normaliser(reponse).startswith("o"):
                self.cmd_visite("")
        else:
            self.voix.parler(f"{salutation()}, {{utilisateur}}. Ravie de te revoir.")
            if self.journal:
                self.voix.parler(f"Dernière entrée de mon journal, le {date_lisible(self.journal[-1]['date'])} : "
                                 f"{self.journal[-1]['resume']}", style="dim", brut=True)
            self.resume_demarrage(capteurs)

        self.verifier_cerveau()
        self.memoire["dernier_demarrage"] = datetime.now().isoformat(timespec="minutes")
        sauver_memoire(self.memoire)
        self.voix.parler("Tape « aide » pour la liste des commandes.", style="dim")
        self.verifier_alertes(capteurs)

    def verifier_cerveau(self) -> None:
        probleme = self.cerveau.diagnostic()
        # Juste après l'allumage, Ollama peut mettre quelques secondes à démarrer : on patiente.
        attente = self.config.get("ia_locale", {}).get("attente_demarrage", 20)
        if probleme and probleme.startswith("Ollama injoignable") and attente > 0:
            fin = time.time() + attente
            try:
                with console.status("[cyan]⟳ Connexion au module de réflexion…[/]  "
                                    "[dim](Ctrl+C pour passer)[/]", spinner="dots"):
                    while probleme and probleme.startswith("Ollama injoignable") and time.time() < fin:
                        time.sleep(1)
                        probleme = self.cerveau.diagnostic()
            except KeyboardInterrupt:
                pass
        self.cerveau_pret = probleme is None
        if self.cerveau_pret:
            self.voix.parler(f"Module de réflexion en ligne ({self.cerveau.modele}). "
                             "Tu peux me parler librement.", style=COULEUR_OK)
        elif self.cerveau.actif:
            self.voix.parler(f"Module de réflexion hors ligne : {probleme}. "
                             "Je fonctionne en mode simplifié.", style="yellow")

    def resume_demarrage(self, c: dict) -> None:
        """Petit bilan oral au démarrage, basé sur les vrais capteurs."""
        morceaux = []
        if c["batterie"] is not None:
            morceaux.append(f"batterie à {c['batterie']} %")
        morceaux.append(f"mémoire utilisée à {c['ram']:.0f} %")
        morceaux.append("réseau connecté" if c["reseau"] else "aucun réseau")
        self.voix.parler("Bilan : " + ", ".join(morceaux) + ".")

    # ---------------- boucle principale ----------------

    def boucle(self) -> None:
        while self.actif:
            try:
                entree = console.input("\n[bold yellow]TOI ›[/] ")
            except (EOFError, KeyboardInterrupt):
                console.print()
                self.cmd_quitter("")
                break
            phrase = normaliser(entree)
            if not phrase:
                continue
            self.derniere_entree = entree.strip()
            self.repondre(phrase, self.derniere_entree)
            self.verifier_alertes(lire_capteurs())

    def repondre(self, phrase: str, original: str = "") -> None:
        # 1. Commandes et questions sur le système.
        #    Si le modèle est disponible, une commande n'est reconnue que dans une phrase
        #    courte, ou si la phrase COMMENCE par le mot-clé (« lance le moniteur stp »).
        #    Une longue phrase qui contient « lancer » par hasard part au modèle.
        sans_nom = phrase
        nom_ia = normaliser(self.config["nom_ia"])
        if sans_nom.startswith(nom_ia + " "):          # « ARIA, lance htop » -> « lance htop »
            sans_nom = sans_nom[len(nom_ia) + 1:]
        courte = len(sans_nom.split()) <= 5
        for mots, fonction in self.intentions:
            if not contient(sans_nom, mots):
                continue
            if (not self.cerveau_pret or courte or fonction == self.cmd_nom
                    or any(sans_nom.startswith(m + " ") or sans_nom == m for m in mots)):
                fonction(sans_nom)
                return
        # 2. Base de connaissances (config.json). Si le modèle est disponible, seulement
        #    pour les phrases courtes : les longues phrases méritent une vraie réponse.
        courte = len(sans_nom.split()) <= 4
        for entree in (self.config["connaissances"] if courte or not self.cerveau_pret else []):
            if contient(phrase, [normaliser(m) for m in entree["mots_cles"]]):
                self.voix.parler(entree["reponse"])
                return
        # 3. Rien trouvé : on demande au modèle de langage
        self.repondre_inconnu(phrase, original or phrase)

    def repondre_inconnu(self, phrase: str, original: str) -> None:
        """Niveau 3 : la question part au modèle de langage local."""
        if not self.cerveau_pret:
            # Ollama a peut-être été lancé entre-temps : on revérifie.
            probleme = self.cerveau.diagnostic()
            self.cerveau_pret = probleme is None
        if not self.cerveau_pret:
            self.voix.parler(
                "Je ne comprends pas cette demande avec mes seuls mots-clés, et mon module "
                f"de réflexion est hors ligne : {probleme}.",
                style="yellow",
            )
            return

        systeme = self.cerveau.prompt_systeme(
            self.config, self.memoire.get("utilisateur") or "opérateur", lire_capteurs(),
            journal=self.journal, premiere_activation=self.memoire.get("premiere_activation"),
        )
        try:
            with console.status(f"[cyan]⟳ {self.config['nom_ia']} analyse ta demande…[/]  "
                                "[dim](Ctrl+C pour annuler)[/]", spinner="dots"):
                reponse = self.cerveau.demander(original, systeme)
        except KeyboardInterrupt:
            self.voix.parler("Réflexion annulée.", style="dim")
            return
        except CerveauIndisponible as e:
            self.cerveau_pret = False
            self.voix.alerte(f"Mon module de réflexion ne répond plus ({e}).")
            return
        self.voix.parler(reponse, brut=True)

    def verifier_alertes(self, capteurs: dict) -> None:
        """Signale chaque problème une seule fois (tant qu'il persiste)."""
        actuelles = detecter_alertes(capteurs)
        ids = {ident for ident, _ in actuelles}
        for ident, message in actuelles:
            if ident not in self.alertes_signalees:
                self.voix.alerte(message)
        self.alertes_signalees = ids

    # ---------------- commandes ----------------

    def cmd_aide(self, _phrase: str) -> None:
        t = Table(show_header=False, box=None, padding=(0, 2))
        t.add_column(style="bold yellow")
        t.add_column()
        t.add_row("visite", "Visite guidée du cyberdeck")
        t.add_row("état", "Rapport complet du système")
        t.add_row("programmes", "Liste des programmes installés")
        t.add_row("lancer <nom|n°>", "Démarrer un programme")
        t.add_row("batterie, température, mémoire…", "Questions sur le matériel")
        t.add_row("heure, date", "L'heure et la date")
        t.add_row("appelle-moi <nom>", "Changer ton nom")
        t.add_row("efface", "Nettoyer l'écran")
        t.add_row("oublie", "Effacer le fil de la conversation en cours")
        t.add_row("journal", "Lire les souvenirs d'ARIA")
        t.add_row("efface ton journal", "Effacer tous ses souvenirs")
        t.add_row("(n'importe quoi d'autre)", "Discussion libre avec le modèle local")
        t.add_row("quitter", "Mettre l'IA en veille")
        console.print(Panel(t, title="[bold]COMMANDES[/]", border_style="yellow", expand=False))

    def cmd_visite(self, _phrase: str) -> None:
        etapes = self.config["visite"]
        for i, etape in enumerate(etapes, 1):
            console.print(f"\n[bold magenta]── {i}/{len(etapes)} · {etape['titre']} ──[/]")
            self.voix.parler(etape["texte"])
            if i < len(etapes):
                try:
                    r = console.input("[dim]   Entrée pour continuer, « q » pour arrêter…[/] ")
                except (EOFError, KeyboardInterrupt):
                    r = "q"
                if r.strip().lower() == "q":
                    self.voix.parler("Visite interrompue. Tape « visite » pour la reprendre.")
                    return

    def cmd_etat(self, _phrase: str) -> None:
        c = lire_capteurs()
        afficher_etat(c, self.config["nom_deck"])
        if detecter_alertes(c):
            self.voix.parler("Certains points demandent ton attention.", style="yellow")
        else:
            self.voix.parler("Tous les systèmes sont nominaux.", style=COULEUR_OK)

    def cmd_programmes(self, _phrase: str) -> None:
        t = Table(border_style="cyan")
        t.add_column("n°", justify="right")
        t.add_column("Nom", style="bold")
        t.add_column("Description")
        t.add_column("Dispo")
        for i, p in enumerate(self.config["programmes"], 1):
            dispo = shutil.which(shlex.split(p["commande"])[0]) is not None
            t.add_row(str(i), p["nom"], p["description"],
                      "[green]✔[/]" if dispo else "[red]✘ absent[/]")
        console.print(t)
        self.voix.parler("Tape « lancer » suivi du nom ou du numéro.")

    def cmd_lancer(self, phrase: str) -> None:
        mots = phrase.split()
        cible = None
        programmes = self.config["programmes"]
        for mot in mots:
            if mot.isdigit() and 1 <= int(mot) <= len(programmes):
                cible = programmes[int(mot) - 1]
            for p in programmes:
                if normaliser(p["nom"]) == mot:
                    cible = p
        if cible is None:
            self.voix.parler("Quel programme ? Voici la liste :")
            self.cmd_programmes(phrase)
            return

        commande = shlex.split(cible["commande"])
        if shutil.which(commande[0]) is None:
            self.voix.alerte(f"Le programme « {commande[0]} » n'est pas installé.")
            return

        self.voix.parler(f"Lancement de {cible['nom']}…")
        try:
            if cible.get("dans_terminal"):
                self.executer_dans_terminal(commande)  # on attend la fin, puis on revient
                self.voix.parler(f"{cible['nom']} est fermé. Je suis de retour.")
            else:
                subprocess.Popen(commande, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            self.voix.alerte(f"Échec du lancement : {e}")

    def executer_dans_terminal(self, commande: list[str]) -> None:
        """Lance un programme en mode texte (htop, nano…) et attend qu'il se ferme."""
        subprocess.run(commande)

    def cmd_batterie(self, _phrase: str) -> None:
        c = lire_capteurs()
        if c["batterie"] is None:
            self.voix.parler("Je ne détecte aucune batterie. Le deck est probablement sur secteur.")
        elif c["secteur"]:
            self.voix.parler(f"Batterie à {c['batterie']} %, en charge sur le secteur.")
        else:
            bat = psutil.sensors_battery()
            reste = ""
            if bat and bat.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN):
                reste = f" Autonomie estimée : {duree_lisible(bat.secsleft)}."
            self.voix.parler(f"Batterie à {c['batterie']} %.{reste}")

    def cmd_temperature(self, _phrase: str) -> None:
        t = lire_capteurs()["temperature"]
        if t is None:
            self.voix.parler("Je n'ai pas accès au capteur de température sur cette machine.")
        else:
            avis = "Tout va bien." if t < 70 else "C'est un peu chaud." if t < 85 else "C'est trop chaud !"
            self.voix.parler(f"Le processeur est à {t} °C. {avis}")

    def cmd_ram(self, _phrase: str) -> None:
        m = psutil.virtual_memory()
        self.voix.parler(
            f"Mémoire vive : {m.used / 1e9:.1f} Go utilisés sur {m.total / 1e9:.1f} Go ({m.percent:.0f} %)."
        )

    def cmd_disque(self, _phrase: str) -> None:
        d = psutil.disk_usage("/")
        self.voix.parler(f"Disque : {d.free / 1e9:.0f} Go libres sur {d.total / 1e9:.0f} Go.")

    def cmd_reseau(self, _phrase: str) -> None:
        r = lire_capteurs()["reseau"]
        if r:
            self.voix.parler(f"Connecté via {r}.")
        else:
            self.voix.parler("Aucune connexion réseau. Je fonctionne très bien hors ligne, rassure-toi.")

    def cmd_heure(self, _phrase: str) -> None:
        self.voix.parler(f"Il est {datetime.now():%H:%M}.")

    def cmd_date(self, _phrase: str) -> None:
        jours = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
        mois = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
                "août", "septembre", "octobre", "novembre", "décembre"]
        n = datetime.now()
        self.voix.parler(f"Nous sommes le {jours[n.weekday()]} {n.day} {mois[n.month - 1]} {n.year}.")

    def cmd_nom(self, phrase: str) -> None:
        # « Je m'appelle Léo », « appelle-moi Léo », « mon nom est Léo »
        trouve = re.search(r"(?:je m['’ ]?appelle|appelle[- ]moi|mon nom est)\s+([^\s,.;!?]+)",
                           self.derniere_entree, re.IGNORECASE)
        nom = trouve.group(1) if trouve else ""
        if not nom:
            try:
                nom = console.input("[bold yellow]TOI ›[/] [dim](ton nom)[/] ").strip()
            except (EOFError, KeyboardInterrupt):
                nom = ""
        if not nom:
            return
        ancien = self.memoire.get("utilisateur")
        if nom != ancien:
            self.memoire["utilisateur"] = nom
            sauver_memoire(self.memoire)
            self.voix.parler("Entendu. Je t'appellerai désormais {utilisateur}.")
        # Une longue phrase contient sûrement autre chose : le modèle s'en occupe
        if len(phrase.split()) > 6:
            self.repondre_inconnu(phrase, self.derniere_entree)
        elif nom == ancien:
            self.voix.parler("Je sais, {utilisateur}. Je ne l'ai pas oublié.")

    def cmd_oublier(self, _phrase: str) -> None:
        self.cerveau.oublier()
        self.voix.parler("Mémoire de conversation effacée. On repart de zéro.")

    def cmd_effacer(self, _phrase: str) -> None:
        console.clear()

    def cmd_journal(self, _phrase: str) -> None:
        if not self.journal:
            self.voix.parler("Mon journal est encore vide. Discutons un peu, et j'y écrirai en partant.")
            return
        t = Table(border_style="magenta", show_lines=True)
        t.add_column("Date", style="bold", no_wrap=True)
        t.add_column("Souvenir")
        for e in self.journal[-15:]:
            t.add_row(date_lisible(e["date"]), Text(e["resume"]))
        console.print(Panel(t, title=f"[bold]JOURNAL DE {self.config['nom_ia']}[/]",
                            border_style="magenta", expand=False))
        if len(self.journal) > 15:
            self.voix.parler(f"Je n'affiche que les 15 derniers souvenirs sur {len(self.journal)}.", style="dim")

    def cmd_derniere_fois(self, _phrase: str) -> None:
        """Réponse lue directement dans le journal : aucun risque d'invention."""
        if not self.journal:
            self.voix.parler("Je n'ai encore rien noté dans mon journal. C'est comme si c'était notre première conversation.")
            return
        e = self.journal[-1]
        self.voix.parler(f"D'après mon journal, le {date_lisible(e['date'])} : {e['resume']}", brut=True)
        if len(self.journal) > 1:
            self.voix.parler("Tape « journal » pour voir mes autres souvenirs.", style="dim")

    def cmd_effacer_journal(self, _phrase: str) -> None:
        if not self.journal and not self.cerveau.session:
            self.voix.parler("Mon journal est déjà vide.")
            return
        self.voix.parler("Tu veux vraiment effacer tous mes souvenirs ? Je ne pourrai pas les récupérer.",
                         style="yellow")
        try:
            r = console.input("[bold yellow]TOI ›[/] [dim](tape « oui » pour confirmer)[/] ")
        except (EOFError, KeyboardInterrupt):
            r = ""
        if normaliser(r) == "oui":
            self.journal = []
            sauver_journal(self.journal)
            self.cerveau.session.clear()
            self.cerveau.oublier()
            self.voix.parler("C'est fait. Ma mémoire est vierge… C'est une drôle de sensation.")
        else:
            self.voix.parler("D'accord, je garde mes souvenirs.")

    def ecrire_journal(self) -> None:
        """En fin de session : résumer la conversation et l'ajouter au journal."""
        if not (self.cerveau_pret and self.cerveau.session):
            return
        try:
            with console.status(f"[magenta]✎ {self.config['nom_ia']} écrit dans son journal…[/]  "
                                "[dim](Ctrl+C pour passer)[/]", spinner="dots"):
                resume = self.cerveau.resumer_session(
                    self.config["nom_ia"], self.memoire.get("utilisateur") or "opérateur")
        except KeyboardInterrupt:
            self.voix.parler("Très bien, je n'écrirai rien cette fois.", style="dim")
            return
        except CerveauIndisponible:
            self.voix.parler("Je n'ai pas réussi à écrire dans mon journal cette fois.", style="dim")
            return
        if resume:
            self.journal.append({"date": datetime.now().isoformat(timespec="minutes"), "resume": resume})
            sauver_journal(self.journal)
            self.voix.parler(f"Noté dans mon journal : {resume}", style="dim", brut=True)
        self.cerveau.session.clear()

    def cmd_quitter(self, _phrase: str) -> None:
        self.ecrire_journal()
        self.voix.parler("Mise en veille. À bientôt, {utilisateur}.")
        self.actif = False


def main() -> None:
    aria = Aria()
    try:
        aria.demarrer()
    except (EOFError, KeyboardInterrupt):
        console.print()
        return
    aria.boucle()


if __name__ == "__main__":
    main()
