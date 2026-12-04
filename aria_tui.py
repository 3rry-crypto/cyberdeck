#!/usr/bin/env python3
"""
ARIA — interface Textual (plein terminal, souris, état en direct).

Réutilise toute l'intelligence d'aria.py et d'aria_core.py : commandes, mémoire,
journal, modèle local. Seul l'affichage change. aria.py reste utilisable seul, en secours.

Dépendances : sudo apt install python3-textual   (en plus de python3-rich python3-psutil)
Lancement   : python3 aria_tui.py            (effet machine à écrire, Échap pour le passer)
              python3 aria_tui.py --rapide   (texte affiché d'un bloc)

Fonctionnement : un « moteur » (fil d'exécution séparé) fait tourner ARIA comme dans
aria.py ; tout ce qu'elle affiche est redirigé vers la fenêtre de discussion. Ainsi
l'écran reste vivant pendant qu'elle réfléchit.
"""

import queue
import re
import threading
import time

from rich.console import RenderableType
from rich.text import Text

try:
    from textual import on
except ImportError:
    raise SystemExit("Il manque Textual : sudo apt install python3-textual\n"
                     "(en attendant, l'ancienne interface marche toujours : python3 aria.py)")
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Header, Input, RichLog, Static

import aria
import aria_core

# --------------------------------------------------------------------------
# Pont entre le moteur d'ARIA (fil séparé) et l'interface
# --------------------------------------------------------------------------

TEXTE, CAPTEURS = "texte", "capteurs"


class ConsoleTUI:
    """Remplace la console de rich dans aria.py : même méthodes (print, input,
    status, clear), mais tout part dans la fenêtre de discussion."""

    def __init__(self, app: "AriaApp"):
        self.app = app
        self.tampon = Text()  # ligne en cours (print avec end="")

    # -- affichage ------------------------------------------------------
    def print(self, *objets, end: str = "\n", style=None, markup: bool = True,
              highlight: bool = False, **_ignore) -> None:
        for obj in objets:
            if isinstance(obj, str):
                morceau = Text.from_markup(obj) if markup else Text(obj)
                if style:
                    morceau.stylize(style)
                self.tampon.append_text(morceau)
            else:  # tableau, panneau… : écrit tel quel
                self._vider()
                self.app.depuis_moteur(self.app.ecrire, obj)
        if end == "":
            return
        self._vider(force=not objets)

    def _vider(self, force: bool = False) -> None:
        if self.tampon.plain or force:
            ligne, self.tampon = self.tampon, Text()
            self.app.depuis_moteur(self.app.ecrire, ligne)

    def clear(self) -> None:
        self.tampon = Text()
        self.app.depuis_moteur(self.app.effacer)

    # -- saisie : le moteur attend la prochaine phrase tapée ---------------
    def input(self, invite: str = "") -> str:
        # L'invite « TOI › » est inutile ici (la saisie est en bas) : on ne garde que l'indication.
        indication = Text.from_markup(invite).plain.replace("TOI ›", "").strip()
        self._vider()
        if indication:
            self.app.depuis_moteur(self.app.ecrire, Text(indication, style="dim italic"))
        self.app.depuis_moteur(self.app.signaler_attente, True)
        while True:
            genre, contenu = self.app.file.get()
            if genre == TEXTE:
                self.app.depuis_moteur(self.app.signaler_attente, False)
                return contenu

    # -- indicateur d'activité ---------------------------------------------
    def status(self, message: str, **_ignore):
        console = self

        class _Statut:
            def __enter__(self):
                # « (Ctrl+C pour annuler) » n'a pas de sens dans l'interface : on l'enlève.
                propre = re.sub(r"\s*\[dim\]\([^)]*Ctrl\+C[^)]*\)\[/\]", "", message)
                console.app.depuis_moteur(console.app.activite, propre)

            def __exit__(self, *exc):
                console.app.depuis_moteur(console.app.activite, "")
                return False

        return _Statut()


class VoixTUI(aria.Voix):
    """Même voix qu'aria.py, avec l'effet machine à écrire.

    La phrase en cours d'écriture s'affiche dans une ligne « en direct » sous la
    discussion ; une fois terminée, elle rejoint l'historique. Échap affiche la
    suite d'un coup."""

    def __init__(self, config, memoire, app: "AriaApp"):
        super().__init__(config, memoire)
        self.app = app

    def parler(self, texte: str, style: str = "white", brut: bool = False) -> None:
        if not brut:
            texte = self.remplir(texte)
        self.parler_flux([texte], style=style)

    def parler_flux(self, morceaux, style: str = "white") -> str:
        prefixe = (f"{self.config['nom_ia']} › ", aria.COULEUR_IA)
        vitesse = 0 if aria.RAPIDE else self.config.get("vitesse_texte", 0.02)
        self.app.passer_ecriture.clear()
        texte = ""
        phrases = aria.DecoupeurPhrases()   # chaque phrase terminée part tout de suite à la voix
        try:
            for morceau in morceaux:
                for phrase in phrases.ajouter(morceau):
                    self.dire(phrase, style)
                if not vitesse or self.app.passer_ecriture.is_set():
                    texte += morceau
                    self.app.depuis_moteur(self.app.ligne_en_cours, Text.assemble(prefixe, (texte, style)))
                    continue
                for i, lettre in enumerate(morceau):
                    if self.app.passer_ecriture.is_set():  # Échap : le reste d'un coup
                        texte += morceau[i:]
                        break
                    texte += lettre
                    self.app.depuis_moteur(self.app.ligne_en_cours, Text.assemble(prefixe, (texte, style)))
                    time.sleep(vitesse * (6 if lettre in ".!?" else 1))
            for phrase in phrases.fin():
                self.dire(phrase, style)
        finally:
            # La phrase terminée (ou coupée) passe dans l'historique de la discussion.
            self.app.depuis_moteur(self.app.ligne_en_cours, None)
            self.app.depuis_moteur(self.app.ecrire, Text.assemble(prefixe, (texte, style)))
        return texte


class AriaTUI(aria.Aria):
    """ARIA d'aria.py, avec quelques adaptations pour l'interface."""

    def __init__(self, app: "AriaApp"):
        super().__init__()
        self.app = app
        self.voix = VoixTUI(self.config, self.memoire, app)

    def executer_dans_terminal(self, commande: list[str]) -> None:
        # htop, nano… ont besoin du vrai terminal : on suspend l'interface le temps qu'ils tournent.
        self.app.depuis_moteur(self.app.lancer_suspendu, commande)

    navigateur_mails = True

    def cmd_effacer(self, _phrase: str) -> None:
        aria.console.clear()

    def cmd_mails(self, phrase: str) -> None:
        super().cmd_mails(phrase)
        if self.app.ouvrir_mails_apres:   # on avait appuyé sur F8 avant d'avoir la liste
            self.app.ouvrir_mails_apres = False
            if self.derniers_mails:
                self.app.depuis_moteur(self.app.action_parcourir_mails)

    def verifier_transcription(self, texte: str) -> str:
        """Le texte compris est placé dans la zone de saisie : on le corrige, puis Entrée."""
        self.app.depuis_moteur(self.app.preremplir, texte)
        return aria.console.input("✎ Voilà ce que j'ai compris, dans la zone de saisie : "
                                  "corrige si besoin, puis Entrée (Échap pour annuler).").strip()


# --------------------------------------------------------------------------
# Le navigateur de mails (F8) : flèches, Entrée pour lire, R pour résumer
# --------------------------------------------------------------------------

class EcranMails(ModalScreen):
    CSS = """
    EcranMails { align: center middle; background: #070b12 70%; }
    #boite-mails { width: 92%; height: 85%; border: round #3ee6ff; border-title-color: #3ee6ff;
                   background: #070b12; padding: 0 1; }
    #liste-mails { height: 1fr; background: #070b12; }
    #aide-mails { height: 1; color: #c792ea; }
    """
    BINDINGS = [Binding("escape", "fermer", "Fermer"), Binding("r", "resumer", "Résumer"),
                Binding("l", "lire", "Lire")]

    def __init__(self, mails: list[dict], quand, position: int, ouverts: set):
        super().__init__()
        self.mails, self.quand, self.position, self.ouverts = mails, quand, position, ouverts

    def compose(self) -> ComposeResult:
        with Vertical(id="boite-mails") as boite:
            boite.border_title = f"✉ MAILS NON LUS ({len(self.mails)})"
            yield DataTable(id="liste-mails", cursor_type="row", zebra_stripes=True)
            yield Static("↑ ↓ choisir · Entrée lire · R résumer · Échap fermer   "
                         "(✓ = déjà ouvert ici ; rien n'est marqué comme lu dans ta messagerie)",
                         id="aide-mails")

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.add_columns("n°", "", "Boîte", "De", "Sujet", "Reçu")
        for i, m in enumerate(self.mails, 1):
            vu = "✓" if (m["adresse_compte"], m["uid"]) in self.ouverts else ""
            table.add_row(str(i), vu, m["compte"], Text(m["de"][:26]), Text(m["sujet"][:70]),
                          self.quand(m["date"]))
        table.move_cursor(row=min(self.position, len(self.mails) - 1))
        table.focus()

    @on(DataTable.RowSelected)
    def ligne_choisie(self, event: DataTable.RowSelected) -> None:
        self.dismiss(("lire", event.cursor_row))

    def action_lire(self) -> None:
        self.dismiss(("lire", self.query_one(DataTable).cursor_row))

    def action_resumer(self) -> None:
        self.dismiss(("resumer", self.query_one(DataTable).cursor_row))

    def action_fermer(self) -> None:
        self.dismiss(None)


# --------------------------------------------------------------------------
# L'application
# --------------------------------------------------------------------------

class AriaApp(App):
    TITLE = "ARIA"
    CSS = """
    Screen { background: #070b12; }
    Header { background: #0d1a26; color: #3ee6ff; }
    Footer { background: #0d1a26; }

    #discussion-zone { width: 1fr; }
    #discussion {
        border: round #1e6f86;
        border-title-color: #3ee6ff;
        background: #070b12;
        scrollbar-size-vertical: 1;
        padding: 0 1;
    }
    #en-cours { height: auto; padding: 0 2; display: none; }
    #activite { height: 1; color: #c792ea; padding: 0 2; }
    #saisie { border: tall #1e6f86; background: #0b1420; }
    #saisie:focus { border: tall #3ee6ff; }
    #saisie.attente { border: tall #ffcb6b; }
    #saisie.dictee { border: tall #7fe07f; }

    #cote { width: 44; }
    #etat {
        border: round #c792ea;
        border-title-color: #c792ea;
        height: auto;
        padding: 0 1;
    }
    #bilan {
        border: round #7fe07f;
        border-title-color: #7fe07f;
        height: auto;
        padding: 0 1;
    }
    #bilan.attention { border: round #ffcb6b; border-title-color: #ffcb6b; }
    #bilan.critique { border: round #ff5370; border-title-color: #ff5370; }
    #programmes {
        border: round #c792ea;
        border-title-color: #c792ea;
        height: auto;
        padding: 0 1;
    }
    #programmes Button {
        width: 1fr;
        height: 1;
        min-width: 10;
        border: none;
        margin: 1 0 0 0;
        background: #0d1a26;
        color: #3ee6ff;
        text-style: bold;
    }
    #programmes Button:hover { background: #1e6f86; color: #ffffff; }
    #cmd-mes-applications { background: #10202a; color: #9ad7a8; }
    #parcourir-mails { background: #10202a; color: #82aaff; }
    #raccourcis { height: auto; margin: 1 0; }
    #ecouter { width: 1fr; height: 1; border: none; margin: 0 0 1 0;
        background: #0d2a1a; color: #7fe07f; text-style: bold; }
    #ecouter:hover { background: #2a6a3a; color: #ffffff; }
    #raccourcis Button { width: 1fr; min-width: 8; height: 1; border: none; margin: 0 1 0 0;
        background: #1a1030; color: #c792ea; text-style: bold; }
    #raccourcis Button:hover { background: #5a3d8a; color: #ffffff; }
    """

    BINDINGS = [
        Binding("ctrl+q", "quitter", "Mettre en veille", priority=True),
        Binding("ctrl+l", "effacer", "Effacer l'écran"),
        Binding("escape", "passer", "Passer l'animation", show=False),
        Binding("f5", "ecouter", "Parler"),
        Binding("f6", "verification", "Vérif. on/off"),
        Binding("f1", "commande('aide')", "Aide"),
        Binding("f2", "commande('état')", "État"),
        Binding("f3", "commande('journal')", "Journal"),
        Binding("f4", "commande('mes applications')", "Applications"),
        Binding("f7", "commande('bilan')", "Bilan"),
        Binding("f8", "parcourir_mails", "Mails"),
    ]

    def __init__(self):
        super().__init__()
        self.file: queue.Queue = queue.Queue()
        self.passer_ecriture = threading.Event()  # Échap : finir la phrase d'un coup
        self.ecoute_demandee = False  # F5 appuyé, l'écoute n'a pas encore commencé
        self.verification = False     # une phrase dictée attend d'être relue dans la saisie
        self.fil_principal = threading.get_ident()
        aria.console = ConsoleTUI(self)       # aria.py écrit désormais dans l'interface
        self.moteur = AriaTUI(self)
        self.sub_title = self.moteur.config["nom_deck"]
        self.capteurs_en_cours = False
        self.ouvrir_mails_apres = False

    # -- construction de l'écran ------------------------------------------
    def compose(self) -> ComposeResult:
        nom = self.moteur.config["nom_ia"]
        yield Header(show_clock=True, icon="◆")
        with Horizontal():
            with Vertical(id="discussion-zone"):
                journal = RichLog(id="discussion", wrap=True, markup=False, highlight=False)
                journal.border_title = nom
                yield journal
                yield Static("", id="en-cours")
                yield Static("", id="activite")
                yield Input(placeholder=f"Écris à {nom}…  (Entrée pour envoyer)", id="saisie")
            with Vertical(id="cote"):
                etat = Static("Lecture des capteurs…", id="etat")
                etat.border_title = "ÉTAT DU DECK"
                yield etat
                bilan = Static("…", id="bilan")
                bilan.border_title = "BILAN"
                yield bilan
                with Vertical(id="programmes") as boite:
                    boite.border_title = "PROGRAMMES"
                    for i, p in enumerate(self.moteur.config["programmes"], 1):
                        yield Button(f"{i}. {p['nom']}", id=f"prog-{i}", tooltip=p["description"])
                    yield Button("▦ Mes applications (F4)", id="cmd-mes-applications",
                                 tooltip="Toutes les applications installées que je peux lancer")
                    yield Button("✉ Mes mails (F8)", id="parcourir-mails",
                                 tooltip="Parcourir tes mails non lus (lecture seule)")
                    with Horizontal(id="raccourcis"):
                        yield Button("Visite", id="cmd-visite")
                        yield Button("Journal", id="cmd-journal")
                        yield Button("Aide", id="cmd-aide")
                    yield Button("🎙 Parler (F5)", id="ecouter")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#saisie", Input).focus()
        threading.Thread(target=self.boucle_moteur, daemon=True).start()
        self.rafraichir_capteurs()
        self.set_interval(2, self.rafraichir_capteurs)
        if self.moteur.voix_active:
            self._surveillance_ecoute = self.set_interval(0.5, self.annoncer_ecoute_prete)

    def annoncer_ecoute_prete(self) -> None:
        """Whisper se charge en arrière-plan (quelques secondes) : on prévient quand c'est prêt."""
        ecoute = self.moteur.ecoute
        if ecoute.prete or (ecoute.probleme and ecoute.probleme != "pas encore chargée"):
            self._surveillance_ecoute.stop()
            if ecoute.prete:
                self.ecrire(Text("🎙 Écoute prête : F5 pour me parler, F5 (ou Entrée) quand tu as fini.",
                                 style="green"))

    # -- appels depuis le moteur (autre fil) ---------------------------------
    def depuis_moteur(self, fonction, *args) -> None:
        if threading.get_ident() == self.fil_principal:
            fonction(*args)
        else:
            try:
                self.call_from_thread(fonction, *args)
            except RuntimeError:
                pass  # l'application est en train de se fermer

    def ecrire(self, contenu: RenderableType) -> None:
        self.query_one("#discussion", RichLog).write(contenu)

    def ligne_en_cours(self, contenu: Text | None) -> None:
        """La phrase qu'ARIA est en train d'écrire (None : plus rien en cours)."""
        ligne = self.query_one("#en-cours", Static)
        ligne.display = contenu is not None
        ligne.update(contenu or "")
        if contenu is not None:
            self.query_one("#discussion", RichLog).scroll_end(animate=False)

    def effacer(self) -> None:
        self.query_one("#discussion", RichLog).clear()

    def activite(self, message: str) -> None:
        self.query_one("#activite", Static).update(Text.from_markup(message) if message else "")

    def signaler_attente(self, attend: bool) -> None:
        """La saisie devient jaune quand ARIA attend une réponse précise (o/n, oui…)."""
        self.query_one("#saisie", Input).set_class(attend, "attente")

    def lancer_suspendu(self, commande: list[str]) -> None:
        import subprocess
        try:
            with self.suspend():
                subprocess.run(commande)
        except Exception as e:  # suspend() indisponible (ex. terminal non interactif)
            self.ecrire(Text(f"Impossible de lancer {commande[0]} ici : {e}", style="red"))

    # -- le moteur : ARIA d'aria.py qui tourne en arrière-plan ---------------
    def boucle_moteur(self) -> None:
        try:
            self.moteur.demarrer()
            inactivite = self.moteur.config.get("ia_locale", {}).get("journal_apres_inactivite", 120)
            dernier_message = time.time()
            while self.moteur.actif:
                genre, contenu = self.file.get()
                if genre == CAPTEURS:  # arrive toutes les 2 secondes
                    self.moteur.verifier_alertes(contenu)
                    # Personne n'a rien écrit depuis un moment : ARIA en profite pour
                    # noter la conversation dans son journal (sans gêner personne).
                    if (inactivite and self.moteur.cerveau.session
                            and time.time() - dernier_message >= inactivite):
                        self.moteur.ecrire_journal()
                    continue
                dernier_message = time.time()
                phrase = aria_core.normaliser(contenu)
                if not phrase:
                    continue
                self.moteur.derniere_entree = contenu
                self.moteur.repondre(phrase, contenu)
                self.ecoute_demandee = False
                self.moteur.verifier_alertes(aria_core.lire_capteurs())
        except Exception as e:  # une erreur ne doit pas figer l'interface
            self.depuis_moteur(self.ecrire, Text(f"Erreur interne : {e!r}", style="bold red"))
            time.sleep(5)
        finally:
            time.sleep(1.2)
            self.depuis_moteur(self.exit)

    def envoyer(self, texte: str, afficher: bool = True) -> None:
        if afficher:
            self.ecrire(Text(""))
            self.ecrire(Text.assemble(("TOI › ", "bold yellow"), texte))
        self.file.put((TEXTE, texte))

    # -- capteurs, toutes les 2 secondes (dans un fil pour ne rien figer) -------
    def rafraichir_capteurs(self) -> None:
        if self.capteurs_en_cours:
            return
        self.capteurs_en_cours = True

        def travail():
            try:
                c = aria_core.lire_capteurs()
                points = self.moteur.surveillance.points(c)
                self.depuis_moteur(self.afficher_capteurs, c, points)
                self.file.put((CAPTEURS, c))   # alertes, même quand on ne tape rien
            finally:
                self.capteurs_en_cours = False

        threading.Thread(target=travail, daemon=True).start()

    def afficher_capteurs(self, c: dict, points: list[dict]) -> None:
        self.query_one("#etat", Static).update(aria.tableau_etat(c, largeur_barre=14, compact=True))
        bilan = self.query_one("#bilan", Static)
        bilan.display = self.moteur.surveillance.active
        bilan.update(aria.tableau_bilan(points, detail=False))
        couleur = aria.couleur_bilan(points)
        bilan.set_class(couleur == "yellow", "attention")
        bilan.set_class(couleur == "red", "critique")

    # -- événements ------------------------------------------------------------
    @on(Input.Submitted, "#saisie")
    def saisie_envoyee(self, event: Input.Submitted) -> None:
        texte = event.value.strip()
        event.input.value = ""
        if self.verification:          # phrase dictée, relue et corrigée
            self.verification = False
            event.input.remove_class("dictee")
            if texte:
                self.ecrire(Text(""))
                self.ecrire(Text.assemble(("TOI 🎙 › ", "bold yellow"), texte))
            self.file.put((TEXTE, texte))
            return
        if texte:
            self.envoyer(texte)
        elif event.input.has_class("attente"):
            self.envoyer("", afficher=False)  # Entrée vide = « continuer » (visite guidée)

    @on(Button.Pressed)
    def bouton(self, event: Button.Pressed) -> None:
        ident = event.button.id or ""
        if ident.startswith("prog-"):
            self.envoyer(f"lancer {ident.split('-')[1]}")
        elif ident.startswith("cmd-"):
            self.envoyer(ident[4:].replace("-", " "))   # cmd-mes-applications -> « mes applications »
        elif ident == "ecouter":
            self.action_ecouter()
        elif ident == "parcourir-mails":
            self.action_parcourir_mails()
            return
        self.query_one("#saisie", Input).focus()

    def action_commande(self, texte: str) -> None:
        self.envoyer(texte)

    def action_parcourir_mails(self) -> None:
        moteur = self.moteur
        if isinstance(self.screen, EcranMails):
            return
        if not moteur.derniers_mails:   # pas encore de liste : on relève le courrier, puis on ouvre
            self.ouvrir_mails_apres = True
            self.envoyer("mes mails")
            return

        def choix(resultat) -> None:
            self.query_one("#saisie", Input).focus()
            if resultat:
                genre, i = resultat
                self.envoyer(f"{'lis' if genre == 'lire' else 'résume'} le {i + 1}")

        position = max(0, getattr(moteur, "mail_courant", 1) - 1)
        self.push_screen(EcranMails(moteur.derniers_mails, moteur.quand_mail, position,
                                    getattr(moteur, "mails_ouverts", set())), choix)

    def action_passer(self) -> None:
        """Échap : finir la phrase à l'écran d'un coup, et faire taire la voix.
        Pendant la vérification d'une phrase dictée : l'annuler."""
        self.passer_ecriture.set()
        self.moteur.parole.taire()
        if self.verification:
            self.verification = False
            saisie = self.query_one("#saisie", Input)
            saisie.value = ""
            saisie.remove_class("dictee")
            self.file.put((TEXTE, ""))

    def preremplir(self, texte: str) -> None:
        """Place la phrase dictée dans la zone de saisie, prête à être corrigée."""
        self.verification = True
        saisie = self.query_one("#saisie", Input)
        saisie.value = texte
        saisie.cursor_position = len(texte)
        saisie.add_class("dictee")
        saisie.focus()

    def action_ecouter(self) -> None:
        """F5 : commence à écouter… et, en mode « touche », un 2e appui termine."""
        if self.moteur.ecoute.en_cours:
            self.envoyer("", afficher=False)   # = Entrée : fin de l'enregistrement
            return
        if self.ecoute_demandee:
            # Déjà demandé, mais l'écoute n'a pas encore commencé (Whisper se charge,
            # ou ARIA finit sa phrase) : on le dit au lieu d'ignorer la touche.
            self.activite("[yellow]⟳ Patiente : l'écoute n'a pas encore commencé. "
                          "Parle quand tu vois « 🎙 Je t'écoute ».[/]")
            return
        self.ecoute_demandee = True
        self.passer_ecriture.set()
        self.moteur.parole.taire()
        self.envoyer("écoute", afficher=False)

    def action_verification(self) -> None:
        """F6 : active ou désactive la vérification des phrases dictées."""
        if self.verification or self.moteur.ecoute.en_cours or self.ecoute_demandee:
            self.activite("[yellow]⟳ Finis d'abord la phrase en cours, puis F6.[/]")
            return
        self.envoyer("vérification", afficher=False)

    def action_effacer(self) -> None:
        self.effacer()

    def action_quitter(self) -> None:
        if self.moteur.actif:
            self.envoyer("quitter")
        else:
            self.exit()


def main() -> None:
    aria_core.utiliser_venv()   # Python de .venv/ (Piper, Whisper) s'il existe
    if not aria_core.verrouiller_instance():   # avant d'ouvrir l'interface
        raise SystemExit(aria_core.MESSAGE_DEJA_LANCEE)
    demarrer_suivi_ressources()
    AriaApp().run()


def demarrer_suivi_ressources() -> None:
    """Depuis Python 3.14, Whisper (via sa barre de progression tqdm) démarre un petit
    processus de « suivi des ressources » de multiprocessing. Celui-ci reçoit le numéro de
    la sortie d'erreur… que Textual remplace par -1 pendant que l'interface tourne :
    d'où l'erreur « bad value(s) in fds_to_keep » à l'écoute. On le démarre donc AVANT
    d'ouvrir l'interface, tant que la vraie sortie d'erreur est en place."""
    try:
        from multiprocessing import resource_tracker
        resource_tracker.ensure_running()
    except Exception:
        pass  # sans lui, seule l'écoute pourrait coincer : ARIA démarre quand même


if __name__ == "__main__":
    main()
