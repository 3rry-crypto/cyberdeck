#!/usr/bin/env python3
"""
ARIA — interface graphique Qt (fenêtre KDE, visage animé, icône dans la barre des tâches).

Comme aria_tui.py, elle réutilise toute l'intelligence d'aria.py et d'aria_core.py :
commandes, mémoire, journal, voix, mails, outils. Seul l'affichage change.

Dépendances : sudo apt install python3-pyside6.qtwidgets python3-pyside6.qtgui python3-pyside6.qtcore
Lancement   : python3 aria_qt.py            (effet machine à écrire, Échap pour le passer)
              python3 aria_qt.py --rapide   (texte affiché d'un bloc)

Le visage : des portraits PNG dans ~/.local/share/cyberdeck/visage/
  bouche_0.png (repos), bouche_1.png à bouche_3.png (bouche de plus en plus ouverte), cligne.png.
  Ils restent HORS du dépôt (images personnelles). Sans eux, ARIA affiche un visage holographique simple.
  La bouche suit le volume de la voix (Piper) ; sans voix, elle bouge pendant l'écriture.

Fermer la fenêtre la met en veille dans la barre des tâches ; Ctrl+Q (ou « quitter ») l'éteint.
"""

import html
import re
import io
import math
import queue
import random
import subprocess
import shutil
import signal
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

try:
    from PySide6.QtCore import QEventLoop, QObject, QRectF, QSize, Qt, QTimer, Signal, Slot
    from PySide6.QtGui import (QAction, QColor, QFont, QIcon, QKeySequence, QPainter, QPen,
                               QPixmap, QRadialGradient, QShortcut, QTextCursor)
    from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                                   QFormLayout, QPlainTextEdit, QSlider, QSpinBox, QGridLayout, QHBoxLayout,
                                   QHeaderView, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem,
                                   QMainWindow, QMenu, QPushButton,
                                   QSizePolicy, QSystemTrayIcon, QTableWidget, QTableWidgetItem, QTabWidget,
                                   QTextBrowser, QVBoxLayout, QWidget)
except ImportError:
    raise SystemExit("Il manque Qt pour Python : sudo apt install python3-pyside6.qtwidgets "
                     "python3-pyside6.qtgui python3-pyside6.qtcore\n"
                     "(en attendant : python3 aria_tui.py, ou python3 aria.py)")

from rich.console import Console
from rich.text import Text

import aria
import aria_core
import aria_etat
import aria_mail

DOSSIER_VISAGE = Path.home() / ".local" / "share" / "cyberdeck" / "visage"
TEXTE, CAPTEURS, SAUVER, BRIEFING = "texte", "capteurs", "sauver", "briefing"

FOND = "#070b12"
CYAN, MAGENTA, JAUNE, VERT, ROUGE = "#3ee6ff", "#c792ea", "#ffcb6b", "#7fe07f", "#ff5370"
TEXTE_DEFAUT = "#d8e0e8"
# noir, rouge, vert, jaune, bleu, magenta, cyan, blanc, puis les versions « bright »
PALETTE_NEON = ["#3a4250", ROUGE, VERT, JAUNE, "#82aaff", MAGENTA, CYAN, "#d8e0e8",
                "#6f7a8a", "#ff7a90", "#a6f0a6", "#ffe08a", "#a8c4ff", "#e0b0ff", "#9cf4ff", "#ffffff"]

# --------------------------------------------------------------------------
# rich -> HTML : aria.py écrit avec rich (couleurs, tableaux) ; Qt affiche du HTML
# --------------------------------------------------------------------------

_console_html = Console(file=io.StringIO(), width=120, color_system="truecolor",
                        force_terminal=True, legacy_windows=False)


def _hex(couleur, defaut: str | None) -> str | None:
    if couleur is None or couleur.is_default:
        return defaut
    if couleur.number is not None and couleur.number < 16:   # couleurs de base : version néon
        return PALETTE_NEON[couleur.number]
    return couleur.get_truecolor().hex


def _melanger(a: str, b: str, t: float) -> str:
    ca, cb = QColor(a), QColor(b)
    return QColor(round(ca.red() + (cb.red() - ca.red()) * t), round(ca.green() + (cb.green() - ca.green()) * t),
                  round(ca.blue() + (cb.blue() - ca.blue()) * t)).name()


_ADRESSE = re.compile(r"https?://[^\s<>\"']+[^\s<>\"'.,;:!?)»]")


def vers_html(objet, largeur: int | None = None) -> str:
    """Texte rich, chaîne avec balises [cyan]…[/] ou tableau -> HTML pour Qt."""
    if isinstance(objet, str):
        objet = Text.from_markup(objet)
    options = _console_html.options.update(width=largeur or 4000)
    lignes = _console_html.render_lines(objet, options, pad=False)
    morceaux_lignes = []
    for ligne in lignes:
        morceaux = []
        for seg in ligne:
            if not seg.text or seg.control:
                continue
            texte = html.escape(seg.text)
            st = seg.style
            lien = st.link if st is not None and st.link and re.match(r"https?://", st.link) else None
            if not lien:                       # une adresse écrite en clair devient cliquable aussi
                texte = _ADRESSE.sub(lambda m: f'<a href="{m.group(0)}" style="color:{CYAN}">{m.group(0)}</a>', texte)
            if st is None:
                morceaux.append(texte)
                continue
            couleur = _hex(st.color, TEXTE_DEFAUT)
            if st.dim:
                couleur = _melanger(couleur, FOND, 0.45)
            css = [f"color:{couleur}"]
            fond = _hex(st.bgcolor, None)
            if fond:
                css.append(f"background-color:{fond}")
            if st.bold:
                css.append("font-weight:bold")
            if st.italic:
                css.append("font-style:italic")
            if st.underline or lien:
                css.append("text-decoration:underline")
            if lien:                           # [link=https://…] de rich : s'ouvre dans le navigateur
                morceaux.append(f'<a href="{html.escape(lien, quote=True)}" style="{";".join(css)}">{texte}</a>')
            else:
                morceaux.append(f'<span style="{";".join(css)}">{texte}</span>')
        morceaux_lignes.append("".join(morceaux).rstrip())
    return "<br>".join(morceaux_lignes)


# --------------------------------------------------------------------------
# Pont entre le moteur d'ARIA (fil séparé) et la fenêtre
# --------------------------------------------------------------------------

def _esp(texte: str, largeur: int) -> str:
    """Aligne une étiquette en police fixe (espaces insécables)."""
    return html.escape(texte).ljust(largeur).replace(" ", "&nbsp;")


def ligne_html(etiquette: str, valeur: str, couleur: str = TEXTE_DEFAUT) -> str:
    return f'<b>{_esp(etiquette, 10)}</b> <span style="color:{couleur}">{valeur}</span>'


def barre_html(pourcent: float | None, largeur: int = 12, inverse: bool = False) -> str:
    """━━━━╺━━━ colorée : vert, jaune, rouge (inverse : une batterie basse est rouge)."""
    if pourcent is None:
        return '<span style="color:#5f7f8f">?</span>'
    v = max(0.0, min(100.0, pourcent))
    critique = (100 - v) if inverse else v
    couleur = VERT if critique < 70 else JAUNE if critique < 88 else ROUGE
    plein = round(v / 100 * largeur)
    return (f'<span style="color:{couleur}">{"━" * plein}</span>'
            f'<span style="color:#2a3440">{"━" * (largeur - plein)}</span>')


def signal_html(signal: int) -> str:
    barres = "▂▄▆█"
    n = 4 if signal >= 75 else 3 if signal >= 50 else 2 if signal >= 25 else 1
    return (f'<span style="color:{VERT if n >= 3 else JAUNE}">{barres[:n]}</span>'
            f'<span style="color:#2a3440">{barres[n:]}</span>')


class Pont(QObject):
    """Fait exécuter une fonction dans le fil de la fenêtre (Qt l'exige pour l'affichage)."""
    appel = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.appel.connect(self.executer, Qt.QueuedConnection)

    @Slot(object, object)
    def executer(self, fonction, args) -> None:
        fonction(*args)


class ConsoleQt:
    """Remplace la console de rich dans aria.py : print, input, status, clear -> la fenêtre."""

    def __init__(self, fenetre: "FenetreAria"):
        self.f = fenetre
        self.tampon = Text()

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
                self.f.depuis_moteur(self.f.ecrire, obj)
        if end == "":
            return
        self._vider(force=not objets)

    def _vider(self, force: bool = False) -> None:
        if self.tampon.plain or force:
            ligne, self.tampon = self.tampon, Text()
            self.f.depuis_moteur(self.f.ecrire, ligne)

    def clear(self) -> None:
        self.tampon = Text()
        self.f.depuis_moteur(self.f.effacer)

    def input(self, invite: str = "") -> str:
        indication = Text.from_markup(invite).plain.replace("TOI ›", "").strip()
        self._vider()
        if indication:
            self.f.depuis_moteur(self.f.ecrire, Text(indication, style="dim italic"))
        self.f.depuis_moteur(self.f.signaler_attente, True)
        while True:
            genre, contenu = self.f.file.get()
            if genre == SAUVER:
                self.f.sauver_memoire()
            elif genre == TEXTE:
                self.f.depuis_moteur(self.f.signaler_attente, False)
                return contenu

    def status(self, message: str, **_ignore):
        console = self

        class _Statut:
            def __enter__(self):
                propre = message.replace("[dim](Ctrl+C pour annuler)[/]", "").strip()
                console.f.depuis_moteur(console.f.activite, propre)

            def __exit__(self, *exc):
                console.f.depuis_moteur(console.f.activite, "")
                return False

        return _Statut()


class VoixQt(aria.Voix):
    """Même voix qu'aria.py, avec l'effet machine à écrire dans la fenêtre."""

    def __init__(self, config, memoire, fenetre: "FenetreAria"):
        super().__init__(config, memoire)
        self.f = fenetre

    def parler(self, texte: str, style: str = "white", brut: bool = False) -> None:
        if not brut:
            texte = self.remplir(texte)
        self.parler_flux([texte], style=style)

    def parler_flux(self, morceaux, style: str = "white") -> str:
        prefixe = (f"{self.config['nom_ia']} › ", aria.COULEUR_IA)
        vitesse = 0 if aria.RAPIDE else self.config.get("vitesse_texte", 0.02)
        self.f.passer_ecriture.clear()
        texte = ""
        phrases = aria.DecoupeurPhrases()
        try:
            for morceau in morceaux:
                for phrase in phrases.ajouter(morceau):
                    self.dire(phrase, style)
                if not vitesse or self.f.passer_ecriture.is_set():
                    texte += morceau
                    self.f.depuis_moteur(self.f.ligne_en_cours, Text.assemble(prefixe, (texte, style)))
                    continue
                for i, lettre in enumerate(morceau):
                    if self.f.passer_ecriture.is_set():
                        texte += morceau[i:]
                        break
                    texte += lettre
                    self.f.depuis_moteur(self.f.ligne_en_cours, Text.assemble(prefixe, (texte, style)))
                    time.sleep(vitesse * (6 if lettre in ".!?" else 1))
            for phrase in phrases.fin():
                self.dire(phrase, style)
        finally:
            self.f.depuis_moteur(self.f.ligne_en_cours, None)
            self.f.depuis_moteur(self.f.ecrire, Text.assemble(prefixe, (texte, style)))
        return texte


class AriaQt(aria.Aria):
    """ARIA d'aria.py, avec quelques adaptations pour la fenêtre."""

    navigateur_mails = True

    def __init__(self, fenetre: "FenetreAria"):
        super().__init__()
        self.f = fenetre
        self.voix = VoixQt(self.config, self.memoire, fenetre)

    def executer_dans_terminal(self, commande: list[str]) -> None:
        # htop, nano… ont besoin d'un terminal : on leur ouvre une fenêtre Konsole.
        terminal = shutil.which("konsole") or shutil.which("x-terminal-emulator")
        if not terminal:
            aria.console.print(f"[red]Pas de terminal pour lancer {commande[0]}.[/]")
            return
        subprocess.Popen([terminal, "-e", *commande], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def cmd_effacer(self, _phrase: str) -> None:
        aria.console.clear()

    def cmd_applications(self, _phrase: str) -> None:
        apps = self.outils.applications(relire=True)
        if not apps:
            self.voix.parler("Je ne trouve aucune application installée.")
            return
        self.f.depuis_moteur(self.f.ouvrir_applications, apps)
        self.voix.parler(f"Voici tes {len(apps)} applications. Double-clic sur l'une d'elles, "
                         "ou dis « lance », suivi du nom : je te demanderai toujours avant.")

    def afficher_page_mails(self, page: int) -> bool:
        """Dans la fenêtre Qt, la liste des mails s'ouvre dans sa propre fenêtre (pas de tableau dans
        la discussion). « suivants », « page 3 »… y font défiler la liste."""
        mails = self.derniers_mails
        pages = max(1, -(-len(mails) // self.PAGE_MAILS))
        if not 0 <= page < pages:
            return False
        self.page_mails = page
        self.f.depuis_moteur(self.f.parcourir_mails, page * self.PAGE_MAILS)
        return True

    def verifier_transcription(self, texte: str) -> str:
        self.f.depuis_moteur(self.f.preremplir, texte)
        return aria.console.input("✎ Voilà ce que j'ai compris, dans la zone de saisie : "
                                  "corrige si besoin, puis Entrée (Échap pour annuler).").strip()


# --------------------------------------------------------------------------
# Le visage
# --------------------------------------------------------------------------

class Visage(QWidget):
    """Portrait animé, en haut de la colonne : la bouche suit la voix (ou l'écriture), les yeux
    clignent. Le halo respire au repos, s'illumine en cyan avec la voix et pulse en magenta quand
    ARIA réfléchit. Dessous : le nom, une onde de voix et l'état (veille, réfléchit, écrit, parle)."""

    HISTORIQUE = 48   # barres de l'onde

    def __init__(self, fenetre: "FenetreAria"):
        super().__init__()
        self.f = fenetre
        self.setMinimumSize(260, 380)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.images = {}
        for nom in ("bouche_0", "bouche_1", "bouche_2", "bouche_3", "cligne"):
            chemin = DOSSIER_VISAGE / f"{nom}.png"
            if chemin.exists():
                self.images[nom] = QPixmap(str(chemin))
        self._cache: dict[tuple, QPixmap] = {}
        self.image = "bouche_0"
        self.niveau = 0.0          # volume de la voix, lissé (0 à 1)
        self.onde = deque([0.0] * self.HISTORIQUE, maxlen=self.HISTORIQUE)
        self.prochain_cligne = time.time() + random.uniform(2.5, 5.5)
        self.fin_cligne = 0.0
        self.minuterie = QTimer(self)
        self.minuterie.timeout.connect(self.animer)
        self.minuterie.start(33)

    def parle(self) -> bool:
        parole = getattr(self.f.moteur, "parole", None)
        return parole is not None and hasattr(parole, "niveau") and parole.parle()

    def volume(self, maintenant: float) -> float:
        if self.parle():
            return self.f.moteur.parole.niveau()
        if self.f.ecrit:   # pas de voix : petit mouvement pendant l'écriture
            return 0.15 + 0.2 * abs(math.sin(maintenant * 11)) * random.random()
        return 0.0

    def animer(self) -> None:
        maintenant = time.time()
        brut = self.volume(maintenant)
        self.niveau += (brut - self.niveau) * (0.6 if brut > self.niveau else 0.25)
        self.onde.append(brut)
        if maintenant >= self.prochain_cligne:
            self.fin_cligne = maintenant + 0.13
            self.prochain_cligne = maintenant + random.uniform(2.5, 6.0)
        if maintenant < self.fin_cligne:
            self.image = "cligne"
        elif self.parle():
            v = self.f.moteur.parole.niveau()
            self.image = f"bouche_{0 if v < 0.06 else 1 if v < 0.2 else 2 if v < 0.42 else 3}"
        elif self.f.ecrit:
            self.image = f"bouche_{(0, 2, 1, 3, 1, 0, 2, 1)[int(maintenant * 9) % 8]}"
        else:
            self.image = "bouche_0"
        self.update()   # 30 images/s : halo et onde bougent en continu

    def _pixmap(self, nom: str, taille: int) -> QPixmap | None:
        source = self.images.get(nom) or self.images.get("bouche_0")
        if source is None:
            return None
        cle = (nom, taille)
        if cle not in self._cache:
            if len(self._cache) > 24:
                self._cache.clear()
            self._cache[cle] = source.scaled(taille, taille, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        return self._cache[cle]

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        cote = max(120, min(w - 40, h - 150))
        x0, y0 = (w - cote) / 2, 14.0
        cx, cy = w / 2, y0 + cote / 2
        t = time.time()

        # --- halo -------------------------------------------------------------
        if self.f.reflechit:
            couleur, force = QColor(MAGENTA), 0.35 + 0.25 * math.sin(t * 5)
            rayon = cote * (0.74 + 0.04 * math.sin(t * 5))
        elif self.niveau > 0.02:
            couleur, force = QColor(CYAN), 0.24 + 0.32 * min(1.0, self.niveau * 1.6)
            rayon = cote * (0.72 + 0.12 * min(1.0, self.niveau * 1.6))
        else:   # repos : respiration lente
            couleur, force = QColor(CYAN), 0.16 + 0.07 * math.sin(t * 1.3)
            rayon = cote * 0.72
        halo = QRadialGradient(cx, cy, rayon)
        c1 = QColor(couleur); c1.setAlphaF(max(0.0, min(1.0, force)))
        c2 = QColor(couleur); c2.setAlphaF(0.0)
        halo.setColorAt(0.5, c1)
        halo.setColorAt(1.0, c2)
        p.fillRect(QRectF(0, max(0, cy - rayon), w, rayon * 2), halo)

        # --- portrait ---------------------------------------------------------
        pix = self._pixmap(self.image, int(cote))
        if pix is not None:
            p.drawPixmap(int(x0 + (cote - pix.width()) / 2), int(y0 + (cote - pix.height()) / 2), pix)
        else:   # pas de portraits : visage holographique simple
            p.setPen(QPen(QColor(CYAN), 2))
            p.drawEllipse(QRectF(x0 + cote * 0.2, y0 + cote * 0.12, cote * 0.6, cote * 0.76))
            ouvert = int(self.image[-1]) if self.image[-1].isdigit() else 0
            yeux = 2 if self.image == "cligne" else cote * 0.04
            for dx in (-0.12, 0.12):
                p.drawEllipse(QRectF(x0 + cote * (0.5 + dx) - cote * 0.05, y0 + cote * 0.42, cote * 0.1, yeux))
            p.drawRoundedRect(QRectF(x0 + cote * 0.42, y0 + cote * 0.66, cote * 0.16, 3 + ouvert * cote * 0.025),
                              3, 3)

        # lignes de balayage + barre qui descend lentement
        p.setPen(QColor(0, 0, 0, 34))
        for y in range(int(y0), int(y0 + cote), 3):
            p.drawLine(int(x0), y, int(x0 + cote), y)
        cb = QColor(CYAN); cb.setAlpha(28)
        p.fillRect(QRectF(x0, y0 + (t * 0.25 % 1.0) * cote, cote, 6), cb)

        # cadre (couleur du halo) et coins
        cadre = QColor(couleur); cadre.setAlphaF(0.6 + 0.4 * min(1.0, max(0.0, force)))
        p.setPen(QPen(cadre, 1.5))
        p.drawRect(QRectF(x0, y0, cote, cote))
        p.setPen(QPen(QColor("#e8fbff"), 2))
        n = 16
        for ax, ay, sx, sy in ((x0, y0, 1, 1), (x0 + cote, y0, -1, 1), (x0, y0 + cote, 1, -1),
                               (x0 + cote, y0 + cote, -1, -1)):
            p.drawLine(int(ax), int(ay), int(ax + sx * n), int(ay))
            p.drawLine(int(ax), int(ay), int(ax), int(ay + sy * n))

        # --- nom --------------------------------------------------------------
        y = y0 + cote + 12
        police = QFont("DejaVu Sans", 18, QFont.Bold)
        police.setLetterSpacing(QFont.AbsoluteSpacing, 7)
        p.setFont(police)
        p.setPen(QColor(CYAN))
        p.drawText(QRectF(0, y, w, 32), Qt.AlignCenter, self.f.moteur.config["nom_ia"].upper())

        # --- onde de voix : barres en miroir --------------------------------
        y += 44
        haut = 44
        largeur_onde = cote
        pas = largeur_onde / self.HISTORIQUE
        milieu = y + haut / 2
        teinte = QColor(MAGENTA if self.f.reflechit else CYAN)
        for i, v in enumerate(self.onde):
            if self.f.reflechit:   # réflexion : vague lente
                v = 0.12 + 0.1 * math.sin(t * 4 + i * 0.35)
            amplitude = max(1.5, min(1.0, v * 1.8) * haut / 2)
            c = QColor(teinte); c.setAlphaF(0.25 + 0.75 * (i / self.HISTORIQUE))   # le plus récent à droite
            p.fillRect(QRectF(x0 + i * pas + 1, milieu - amplitude, max(1.0, pas - 2), amplitude * 2), c)
        ligne = QColor(teinte); ligne.setAlpha(60)
        p.setPen(QPen(ligne, 1))
        p.drawLine(int(x0), int(milieu), int(x0 + largeur_onde), int(milieu))

        # --- état -------------------------------------------------------------
        y += haut + 8
        if self.f.reflechit:
            etat, c = "◆ RÉFLÉCHIT", MAGENTA
        elif self.parle():
            etat, c = "◆ PARLE", CYAN
        elif self.f.ecrit:
            etat, c = "◆ ÉCRIT", CYAN
        else:
            etat, c = "◇ EN VEILLE", "#5f7f8f"
        p.setFont(QFont("DejaVu Sans Mono", 10, QFont.Bold))
        p.setPen(QColor(c))
        p.drawText(QRectF(0, y, w, 20), Qt.AlignCenter, etat)
        p.end()


# --------------------------------------------------------------------------
# Les mails (F8) : tableau, Entrée lire, R résumer, Échap fermer
# --------------------------------------------------------------------------

def preparer_icones() -> None:
    """Hors de KDE (ou si Qt n'a pas l'intégration Plasma), on lui indique où sont les icônes."""
    dossiers = [str(Path.home() / ".local/share/icons"), "/usr/share/icons", "/usr/share/pixmaps"]
    QIcon.setThemeSearchPaths(list(dict.fromkeys(QIcon.themeSearchPaths() + dossiers)))
    QIcon.setFallbackSearchPaths(["/usr/share/pixmaps"])
    if not QIcon.themeName():
        QIcon.setThemeName("breeze-dark")
    QIcon.setFallbackThemeName("hicolor")


def icone_application(fiche: Path) -> QIcon:
    """L'icône indiquée dans la fiche .desktop (nom du thème KDE ou chemin d'image)."""
    try:
        for ligne in fiche.read_text(errors="ignore").splitlines():
            if ligne.startswith("Icon="):
                nom = ligne[5:].strip()
                icone = QIcon(nom) if nom.startswith("/") else QIcon.fromTheme(nom)
                if not icone.isNull():
                    return icone
                break
    except OSError:
        pass
    return QIcon.fromTheme("application-x-executable")


class DialogueApplications(QDialog):
    """Grille d'icônes : recherche en haut, double-clic ou Entrée pour lancer (ARIA confirme).
    Fenêtre indépendante : elle reste ouverte et n'empêche pas de parler à ARIA."""
    choisi = Signal(str)

    def __init__(self, parent, apps):
        super().__init__(parent)
        self.setWindowTitle(f"▦ Mes applications ({len(apps)})")
        self.resize(980, 640)
        self.choix = None
        self.recherche = QLineEdit(placeholderText="Rechercher une application…")
        self.recherche.textChanged.connect(self.filtrer)
        self.liste = QListWidget()
        self.liste.setViewMode(QListView.IconMode)
        self.liste.setResizeMode(QListView.Adjust)
        self.liste.setMovement(QListView.Static)
        self.liste.setIconSize(QSize(48, 48))
        self.liste.setGridSize(QSize(132, 104))
        self.liste.setWordWrap(True)
        self.liste.setTextElideMode(Qt.ElideNone)
        self.liste.setSpacing(4)
        for app in apps:
            item = QListWidgetItem(icone_application(app.fiche), app.nom)
            item.setToolTip(app.description or app.nom)
            item.setSizeHint(QSize(124, 100))
            self.liste.addItem(item)
        self.liste.itemActivated.connect(self.lancer)
        aide = QLabel("Double-clic ou Entrée : lancer (réponds à ARIA dans sa fenêtre)  ·  tape pour filtrer  ·  "
                      "Échap : fermer")
        aide.setObjectName("aide")
        boite = QVBoxLayout(self)
        boite.addWidget(self.recherche)
        boite.addWidget(self.liste, 1)
        boite.addWidget(aide)
        self.recherche.setFocus()

    def filtrer(self, texte: str) -> None:
        cible = aria_core.normaliser(texte)
        premier = None
        for i in range(self.liste.count()):
            item = self.liste.item(i)
            visible = not cible or cible in aria_core.normaliser(item.text() + " " + item.toolTip())
            item.setHidden(not visible)
            if visible and premier is None:
                premier = item
        if premier is not None:
            self.liste.setCurrentItem(premier)

    def lancer(self, item) -> None:
        self.choisi.emit(item.text())

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.liste.currentItem() \
                and not self.liste.currentItem().isHidden():
            self.lancer(self.liste.currentItem())
        elif e.key() in (Qt.Key_Down, Qt.Key_Up) and self.recherche.hasFocus():
            self.liste.setFocus()
        else:
            super().keyPressEvent(e)


class DialoguePersonnalite(QDialog):
    """Programmer la personnalité d'ARIA. Les réglages vont dans ~/.config/cyberdeck/reglages_perso.json
    (hors du dépôt : « git pull » ne les écrase jamais) et s'appliquent tout de suite."""
    enregistre = Signal(bool)   # True : « Enregistrer et tester »

    def __init__(self, parent, config: dict):
        super().__init__(parent)
        self.setWindowTitle("🎭 Personnalité d'ARIA")
        self.resize(820, 720)
        perso = config.get("personnalite", {})
        ia = config.get("ia_locale", {})

        self.nom = QLineEdit(config.get("nom_ia", "ARIA"))
        self.deck = QLineEdit(config.get("nom_deck", "CYBERDECK-01"))
        self.caractere = QLineEdit(perso.get("caractere", "calme et serviable"))
        self.caractere.setPlaceholderText("ex. : calme, serviable, un peu mystérieuse, avec une touche d'humour")
        self.tutoiement = QCheckBox("Elle te tutoie (décoché : vouvoiement)")
        self.tutoiement.setChecked(perso.get("tutoiement", True))
        self.histoire = QPlainTextEdit("\n".join(perso.get("histoire", [])))
        self.histoire.setPlaceholderText("Une phrase par ligne. {ia} = son nom, {utilisateur} = toi, {deck} = le deck.")
        self.histoire.setMinimumHeight(220)

        self.creativite = QSlider(Qt.Horizontal)
        self.creativite.setRange(0, 100)
        self.creativite.setValue(round(ia.get("creativite", 0.5) * 100))
        self.etiquette_creativite = QLabel()
        self.creativite.valueChanged.connect(self._maj_creativite)
        self._maj_creativite(self.creativite.value())
        self.longueur = QSpinBox()
        self.longueur.setRange(60, 600)
        self.longueur.setSingleStep(20)
        self.longueur.setValue(ia.get("longueur_max", 200))
        self.longueur.setSuffix(" jetons (≈ mots)")
        self.longueur.setToolTip("Limite de longueur d'une réponse (le niveau de bavardage peut la relever)")
        self.bavardage = QComboBox()
        self.niveaux = [("concise", "Concise — 1 à 3 phrases, la plus rapide"),
                        ("normale", "Normale — 3 à 5 phrases, elle développe un peu"),
                        ("bavarde", "Bavarde — un ou deux paragraphes, elle donne son avis")]
        for _, texte in self.niveaux:
            self.bavardage.addItem(texte)
        cles = [c for c, _ in self.niveaux]
        self.bavardage.setCurrentIndex(cles.index(ia.get("bavardage", "concise"))
                                       if ia.get("bavardage", "concise") in cles else 0)
        self.relance = QCheckBox("Elle relance la conversation (finit parfois par une question ou une "
                                 "remarque sur ce qu'elle sait de toi)")
        self.relance.setChecked(ia.get("relance", False))
        self.vitesse = QSlider(Qt.Horizontal)
        self.vitesse.setRange(0, 50)   # millisecondes par lettre
        self.vitesse.setValue(round(config.get("vitesse_texte", 0.02) * 1000))
        self.etiquette_vitesse = QLabel()
        self.vitesse.valueChanged.connect(self._maj_vitesse)
        self._maj_vitesse(self.vitesse.value())

        def ligne(curseur, etiquette):
            boite = QHBoxLayout()
            boite.addWidget(curseur, 1)
            etiquette.setMinimumWidth(190)
            boite.addWidget(etiquette)
            return boite

        formulaire = QFormLayout()
        formulaire.addRow("Son nom", self.nom)
        formulaire.addRow("Nom du deck", self.deck)
        formulaire.addRow("Caractère", self.caractere)
        formulaire.addRow("", self.tutoiement)
        formulaire.addRow("Son histoire\n(ce qu'elle sait\nd'elle-même)", self.histoire)
        formulaire.addRow("Créativité", ligne(self.creativite, self.etiquette_creativite))
        formulaire.addRow("Bavardage", self.bavardage)
        formulaire.addRow("", self.relance)
        formulaire.addRow("Longueur maximale", self.longueur)
        formulaire.addRow("Vitesse d'écriture", ligne(self.vitesse, self.etiquette_vitesse))

        aide = QLabel("Ces réglages restent sur ton deck (~/.config/cyberdeck/reglages_perso.json) et passent "
                      "avant config.json. Elle les applique dès sa prochaine réponse ; le nom affiché dans la "
                      "fenêtre change au prochain démarrage.")
        aide.setObjectName("aide")
        aide.setWordWrap(True)
        boutons = QDialogButtonBox()
        tester = boutons.addButton("Enregistrer et lui parler", QDialogButtonBox.AcceptRole)
        enregistrer = boutons.addButton("Enregistrer", QDialogButtonBox.AcceptRole)
        annuler = boutons.addButton("Annuler", QDialogButtonBox.RejectRole)
        tester.clicked.connect(lambda: self.enregistre.emit(True))
        enregistrer.clicked.connect(lambda: self.enregistre.emit(False))
        annuler.clicked.connect(self.reject)

        boite = QVBoxLayout(self)
        boite.addLayout(formulaire)
        boite.addWidget(aide)
        boite.addWidget(boutons)

    def _maj_creativite(self, v: int) -> None:
        mot = "précise, prévisible" if v < 30 else "équilibrée" if v < 65 else "imaginative, surprenante"
        self.etiquette_creativite.setText(f"{v / 100:.2f} — {mot}")

    def _maj_vitesse(self, v: int) -> None:
        self.etiquette_vitesse.setText("instantanée" if v == 0 else f"{v} ms par lettre")

    def reglages(self) -> dict:
        return {
            "nom_ia": self.nom.text().strip() or "ARIA",
            "nom_deck": self.deck.text().strip() or "CYBERDECK-01",
            "vitesse_texte": self.vitesse.value() / 1000,
            "personnalite": {
                "caractere": self.caractere.text().strip() or "calme et serviable",
                "tutoiement": self.tutoiement.isChecked(),
                "histoire": [l.strip() for l in self.histoire.toPlainText().splitlines() if l.strip()],
            },
            "ia_locale": {"creativite": self.creativite.value() / 100, "longueur_max": self.longueur.value(),
                          "bavardage": self.niveaux[self.bavardage.currentIndex()][0],
                          "relance": self.relance.isChecked()},
        }


class DialogueMails(QDialog):
    """Tableau des mails, fenêtre indépendante (ARIA reste accessible)."""
    choisi = Signal(object)
    def __init__(self, parent, mails: list[dict], quand, position: int, ouverts: set):
        super().__init__(parent)
        self.setWindowTitle(f"✉ Mails non lus ({len(mails)})")
        self.resize(1000, 560)
        self.choix = None
        self.table = QTableWidget(len(mails), 6)
        self.table.setHorizontalHeaderLabels(["n°", "", "Boîte", "De", "Sujet", "Reçu"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        for i, m in enumerate(mails):
            vu = "✓" if (m["adresse_compte"], m["uid"]) in ouverts else ""
            suspect = aria_mail.est_suspect(m)
            if suspect:
                vu = "⚠" + vu
            for j, v in enumerate((str(i + 1), vu, m["compte"], m["de"][:40], m["sujet"][:90], quand(m["date"]))):
                case = QTableWidgetItem(v)
                if suspect:
                    case.setForeground(QColor("#ff5577"))
                    case.setToolTip("Mail suspect :\n• " + "\n• ".join(m.get("soupcons") or []))
                self.table.setItem(i, j, case)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.resizeColumnsToContents()
        self.table.selectRow(min(position, len(mails) - 1))
        self.table.scrollToItem(self.table.item(min(position, len(mails) - 1), 0), QAbstractItemView.PositionAtTop)
        self.table.doubleClicked.connect(lambda _i: self.fermer("lire"))
        aide = QLabel("Entrée ou double-clic : lire  ·  R : résumer  ·  Échap : fermer   "
                      "(✓ = déjà ouvert ici, ⚠ = arnaque probable ; rien n'est marqué comme lu)")
        aide.setObjectName("aide")
        boite = QVBoxLayout(self)
        boite.addWidget(self.table)
        boite.addWidget(aide)

    def fermer(self, genre: str) -> None:
        ligne = self.table.currentRow()
        if ligne < 0:
            return
        ancien = self.table.item(ligne, 1)
        marque = (ancien.text() if ancien else "").replace("✓", "") + "✓"
        case = QTableWidgetItem(marque)
        if "⚠" in marque:
            case.setForeground(QColor("#ff5577"))
        self.table.setItem(ligne, 1, case)
        self.choisi.emit((genre, ligne))

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.fermer("lire")
        elif e.key() == Qt.Key_R:
            self.fermer("resumer")
        else:
            super().keyPressEvent(e)


# --------------------------------------------------------------------------
# La fenêtre
# --------------------------------------------------------------------------

STYLE = f"""
QMainWindow, QWidget#racine, QDialog {{ background: {FOND}; }}
QLabel {{ color: {TEXTE_DEFAUT}; }}
QLabel#titre {{ color: {CYAN}; font-size: 15px; font-weight: bold; letter-spacing: 2px; }}
QLabel#horloge {{ color: #b8d8dc; font-size: 14px; }}
QLabel#nom {{ color: {CYAN}; font-size: 22px; font-weight: bold; letter-spacing: 6px; }}
QLabel#activite {{ color: {MAGENTA}; padding: 2px 6px; }}
QLabel#aide, QLabel#pied {{ color: #6f8fa0; font-size: 11px; }}
QTextBrowser {{ background: {FOND}; color: {TEXTE_DEFAUT}; border: 1px solid #1e6f86;
               border-radius: 6px; padding: 6px; selection-background-color: #1e6f86; }}
QLabel#encours {{ background: #0a121c; border: 1px dashed #1e6f86; border-radius: 4px; padding: 4px 8px; }}
QLabel.encart {{ background: #0a121c; border: 1px solid {MAGENTA}; border-radius: 6px; padding: 6px; }}
QLabel#bilan[niveau="ok"] {{ border-color: {VERT}; }}
QLabel#bilan[niveau="attention"] {{ border-color: {JAUNE}; }}
QLabel#bilan[niveau="critique"] {{ border-color: {ROUGE}; }}
QLabel.titreencart {{ color: {MAGENTA}; font-size: 11px; font-weight: bold; letter-spacing: 2px; }}
QLineEdit {{ background: #0b1420; color: white; border: 2px solid #1e6f86; border-radius: 6px;
            padding: 7px; font-size: 14px; }}
QLineEdit:focus {{ border-color: {CYAN}; }}
QLineEdit[etat="attente"] {{ border-color: {JAUNE}; }}
QLineEdit[etat="dictee"] {{ border-color: {VERT}; }}
QPushButton {{ background: #0d1a26; color: {CYAN}; border: 1px solid #1e6f86; border-radius: 4px;
              padding: 5px 8px; font-weight: bold; text-align: left; }}
QPushButton:hover {{ background: #1e6f86; color: white; }}
QPushButton#applis {{ color: #9ad7a8; }}
QPushButton#mails {{ color: #82aaff; }}
QPushButton#agenda {{ color: {JAUNE}; }}
QPushButton#perso {{ color: {MAGENTA}; text-align: center; }}
QPushButton#web {{ color: {CYAN}; text-align: center; }}
QPushButton#souvenirs {{ color: {VERT}; text-align: center; }}
QPushButton#curiosite {{ color: {JAUNE}; text-align: center; }}
QPlainTextEdit, QSpinBox {{ background: #0b1420; color: white; border: 1px solid #1e6f86; border-radius: 6px;
                           padding: 4px; }}
QCheckBox, QFormLayout QLabel {{ color: {TEXTE_DEFAUT}; }}
QPushButton.raccourci {{ background: #1a1030; color: {MAGENTA}; border-color: #5a3d8a; text-align: center; }}
QPushButton#ecouter {{ background: #0d2a1a; color: {VERT}; border-color: #2a6a3a; text-align: center; }}
QTableWidget {{ background: {FOND}; color: {TEXTE_DEFAUT}; gridline-color: #14303c;
               alternate-background-color: #0a121c; selection-background-color: #1e6f86; }}
QListWidget {{ background: {FOND}; color: {TEXTE_DEFAUT}; border: 1px solid #1e6f86; border-radius: 6px; }}
QListWidget::item {{ border-radius: 6px; }}
QListWidget::item:hover {{ background: #0d1a26; }}
QListWidget::item:selected {{ background: #1e6f86; color: white; }}
QTabWidget::pane {{ background: #0a121c; border: 1px solid {MAGENTA}; border-radius: 6px; padding: 6px; }}
QTabWidget#onglets QLabel {{ background: transparent; }}
QTabBar::tab {{ background: #0d1a26; color: #7f9fb0; padding: 4px 8px; margin-right: 2px;
               border-top-left-radius: 4px; border-top-right-radius: 4px; font-size: 10px; font-weight: bold; }}
QTabBar::tab:selected {{ background: #1a1030; color: {MAGENTA}; }}
QTabBar::tab:hover {{ color: white; }}
QHeaderView::section {{ background: #0d1a26; color: {CYAN}; border: none; padding: 4px; }}
QScrollBar:vertical {{ background: {FOND}; width: 8px; }}
QScrollBar::handle:vertical {{ background: #1e6f86; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
"""


class FenetreAria(QMainWindow):
    def __init__(self):
        super().__init__()
        self.pont = Pont()
        self.mobile = None        # serveur du téléphone (aria_mobile), lancé avec le moteur
        self.voix_au_telephone = False   # dernier message venu du téléphone : la voix y part, le PC se tait
        self.fil_principal = threading.get_ident()
        self.file: queue.Queue = queue.Queue()
        self.passer_ecriture = threading.Event()
        self.ecoute_demandee = False
        self.verification = False
        self.capteurs_en_cours = False
        self.ecrit = False        # une phrase s'écrit (la bouche bouge sans voix)
        self.reflechit = False    # « ARIA réfléchit… » : halo magenta
        self.quitter_vraiment = False
        self.sauvegarde_finie = threading.Event()
        self.sauvegarde_finie.set()
        aria.console = ConsoleQt(self)
        self.moteur = AriaQt(self)
        nom = self.moteur.config["nom_ia"]

        self.setWindowTitle(f"{nom} — {self.moteur.config['nom_deck']}")
        self.resize(1360, 800)
        icone = DOSSIER_VISAGE / "bouche_0.png"
        self.icone = QIcon(str(icone)) if icone.exists() else QIcon.fromTheme("user-available")
        self.setWindowIcon(self.icone)
        self.setStyleSheet(STYLE)
        police_mono = QFont("DejaVu Sans Mono", 11)

        racine = QWidget(objectName="racine")
        self.setCentralWidget(racine)
        general = QVBoxLayout(racine)
        general.setContentsMargins(12, 8, 12, 6)

        # bandeau
        bandeau = QHBoxLayout()
        bandeau.addWidget(QLabel(f"◆ {nom.upper()}  //  {self.moteur.config['nom_deck']}", objectName="titre"))
        bandeau.addStretch()
        self.horloge = QLabel(objectName="horloge")
        bandeau.addWidget(self.horloge)
        general.addLayout(bandeau)

        corps = QHBoxLayout()
        general.addLayout(corps, 1)

        # gauche : le visage
        gauche = QVBoxLayout()
        self.visage = Visage(self)
        gauche.addWidget(self.visage, 1)
        boite_gauche = QWidget()
        boite_gauche.setLayout(gauche)
        boite_gauche.setFixedWidth(360)
        corps.addWidget(boite_gauche)

        # centre : la discussion
        centre = QVBoxLayout()
        self.discussion = QTextBrowser()
        self.discussion.setFont(police_mono)
        self.discussion.setOpenExternalLinks(True)
        centre.addWidget(self.discussion, 1)
        self.encours = QLabel(objectName="encours")
        self.encours.setFont(police_mono)
        self.encours.setWordWrap(True)
        self.encours.setTextFormat(Qt.RichText)
        self.encours.hide()
        centre.addWidget(self.encours)
        self.ligne_activite = QLabel(objectName="activite")
        self.ligne_activite.setTextFormat(Qt.RichText)
        centre.addWidget(self.ligne_activite)
        self.saisie = QLineEdit(placeholderText=f"Écris à {nom}…  (Entrée pour envoyer)")
        self.saisie.returnPressed.connect(self.saisie_envoyee)
        centre.addWidget(self.saisie)
        corps.addLayout(centre, 1)

        # droite : état, bilan, programmes
        droite = QVBoxLayout()
        droite.addWidget(self._titre_encart("ÉTAT DU DECK"))
        self.onglets = QTabWidget(objectName="onglets")
        self.pages = {}
        for cle, titre in (("systeme", "SYSTÈME"), ("vpn", "VPN"), ("disques", "DISQUES"),
                           ("bluetooth", "BLUETOOTH")):
            page = QLabel("Lecture…")
            page.setFont(QFont("DejaVu Sans Mono", 10))
            page.setTextFormat(Qt.RichText)
            page.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            page.setWordWrap(True)
            page.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.pages[cle] = page
            self.onglets.addTab(page, titre)
        curiosite = QLabel("…")                    # ce qu'elle apprend toute seule (liens cliquables)
        curiosite.setTextFormat(Qt.RichText)
        curiosite.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        curiosite.setWordWrap(True)
        curiosite.setOpenExternalLinks(True)
        curiosite.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.pages["curiosite"] = curiosite
        self.onglets.addTab(curiosite, "🔭")
        self.onglets.setTabToolTip(self.onglets.count() - 1, "Curiosité : ce qu'elle apprend toute seule")
        self.derniers_capteurs = None
        self.etat = self.pages["systeme"]
        self.details = {}
        self.debit = aria_etat.Debit()
        self.ip_publique = aria_etat.IPPublique()
        self.details_en_cours = False
        droite.addWidget(self.onglets)
        self.titre_bilan = self._titre_encart("BILAN")
        droite.addWidget(self.titre_bilan)
        self.bilan = QLabel("…", objectName="bilan")
        self.bilan.setProperty("class", "encart")
        self.bilan.setFont(QFont("DejaVu Sans Mono", 10))
        droite.addWidget(self.bilan)
        droite.addWidget(self._titre_encart("PROGRAMMES"))
        grille = QGridLayout()
        for i, prog in enumerate(self.moteur.config["programmes"], 1):
            b = QPushButton(f"{i}. {prog['nom']}")
            b.setToolTip(prog["description"])
            b.clicked.connect(lambda _c=False, n=i: self.envoyer(f"lancer {n}"))
            grille.addWidget(b, (i - 1) // 2, (i - 1) % 2)
        droite.addLayout(grille)
        for texte, nom_objet, action in (("🎮 Mana World", "jeu", self.ouvrir_jeu),
                                          ("📅 Mon agenda (F10)", "agenda", self.ouvrir_agenda),
                                          ("▦ Mes applications (F4)", "applis", lambda: self.envoyer("mes applications")),
                                          ("✉ Mes mails (F8)", "mails", lambda: self.parcourir_mails())):
            b = QPushButton(texte, objectName=nom_objet)
            b.clicked.connect(action)
            droite.addWidget(b)
        droite.addWidget(self._titre_encart("PARAMÈTRES"))
        parametres = QGridLayout()
        for i, (texte, nom_objet, action, info) in enumerate((
                ("🎭 Personnalité", "perso", self.ouvrir_personnalite, "Sa personnalité, son bavardage (F9)"),
                ("🔭 Curiosité", "curiosite", self.ouvrir_curiosite, "Ce qu'elle apprend toute seule sur le web"),
                ("🌐 Web", "web", self.ouvrir_web, "Ses recherches et les pages lues (F11)"),
                ("📓 Souvenirs", "souvenirs", self.ouvrir_souvenirs, "Lire et corriger son journal (F12)"),
                ("🪪 Ma fiche", "fiche", self.ouvrir_fiche, "Ce qu'elle sait de sûr sur toi (toujours lu)"),
                ("🧹 Ménage", "menage_memoire", self.ouvrir_menage,
                 "Ses propositions pour ranger sa mémoire (doublons, souvenirs vides, anciens noms)"))):
            b = QPushButton(texte, objectName=nom_objet)
            b.setToolTip(info)
            b.clicked.connect(action)
            parametres.addWidget(b, i // 2, i % 2)
        droite.addLayout(parametres)
        raccourcis = QHBoxLayout()
        for texte in ("Visite", "Journal", "Aide"):
            b = QPushButton(texte)
            b.setProperty("class", "raccourci")
            b.clicked.connect(lambda _c=False, t=texte.lower(): self.envoyer(t))
            raccourcis.addWidget(b)
        droite.addLayout(raccourcis)
        ecouter = QPushButton("🎙 Parler (F5)", objectName="ecouter")
        ecouter.clicked.connect(self.ecouter)
        droite.addWidget(ecouter)
        droite.addStretch()
        boite_droite = QWidget()
        boite_droite.setLayout(droite)
        boite_droite.setFixedWidth(380)
        corps.addWidget(boite_droite)

        pied = QLabel("F1 aide · F2 état · F3 journal · F4 applications · F5 parler · F6 vérif. · "
                      "F7 bilan · F8 mails · F9 personnalité · F10 agenda · F11 web · F12 souvenirs · Échap passer · Ctrl+L effacer · Ctrl+Q éteindre · "
                      "fermer la fenêtre = veille dans la barre des tâches", objectName="pied")
        general.addWidget(pied)

        # raccourcis clavier
        for touche, action in (("Ctrl+Q", self.quitter), ("Ctrl+L", self.effacer), ("Escape", self.passer),
                               ("F5", self.ecouter), ("F6", self.basculer_verification),
                               ("F1", lambda: self.envoyer("aide")), ("F2", lambda: self.envoyer("état")),
                               ("F3", lambda: self.envoyer("journal")),
                               ("F4", lambda: self.envoyer("mes applications")),
                               ("F7", lambda: self.envoyer("bilan")), ("F8", lambda: self.parcourir_mails()),
                               ("F9", self.ouvrir_personnalite), ("F10", self.ouvrir_agenda),
                               ("F11", self.ouvrir_web), ("F12", self.ouvrir_souvenirs)):
            QShortcut(QKeySequence(touche), self, activated=action)

        self._preparer_icone_veille()
        self.minuterie_horloge = QTimer(self, timeout=self._tic_horloge)
        self.minuterie_horloge.start(1000)
        self._tic_horloge()
        self.minuterie_capteurs = QTimer(self, timeout=self.rafraichir_capteurs)
        self.minuterie_capteurs.start(2000)
        self.minuterie_details = QTimer(self, timeout=self.rafraichir_details)
        self.minuterie_details.start(10000)
        QTimer.singleShot(500, self.rafraichir_details)
        self.saisie.setFocus()

    def _titre_encart(self, texte: str) -> QLabel:
        l = QLabel(texte)
        l.setProperty("class", "titreencart")
        return l

    def _tic_horloge(self) -> None:
        self.horloge.setText(time.strftime("%H:%M:%S"))

    # -- icône dans la barre des tâches --------------------------------------
    def _preparer_icone_veille(self) -> None:
        self.icone_veille = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.icone_veille = QSystemTrayIcon(self.icone, self)
        self.icone_veille.setToolTip(self.moteur.config["nom_ia"])
        menu = QMenu()
        menu.addAction(QAction("Afficher / masquer", self, triggered=self.basculer_fenetre))
        menu.addAction(QAction("Éteindre ARIA", self, triggered=self.quitter))
        self.icone_veille.setContextMenu(menu)
        self.icone_veille.activated.connect(
            lambda raison: self.basculer_fenetre() if raison == QSystemTrayIcon.Trigger else None)
        self.icone_veille.show()

    def basculer_fenetre(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()
            self.saisie.setFocus()

    def closeEvent(self, event) -> None:
        """Garde-fou : la croix ne fait jamais perdre la mémoire de la conversation."""
        if self.quitter_vraiment or not self.moteur.actif:
            event.accept()
            return
        event.ignore()
        if self.icone_veille is None:   # pas de barre des tâches : extinction propre (journal + au revoir)
            self.envoyer("quitter")
            return
        self.hide()   # fermer = veille, et ARIA note tout de suite la conversation dans son journal
        self.demander_sauvegarde()
        self.icone_veille.showMessage(self.moteur.config["nom_ia"], "Je reste en veille ici et je note notre "
                                      "conversation dans mon journal. Clic sur l'icône pour me rouvrir, "
                                      "Ctrl+Q pour m'éteindre.", self.icone, 5000)

    # -- garde-fou de la mémoire -------------------------------------------------
    def demander_sauvegarde(self) -> None:
        self.sauvegarde_finie.clear()
        self.file.put((SAUVER, None))

    def sauver_memoire(self) -> None:
        """Dans le fil du moteur : batterie, journal (échanges pas encore notés) et mémoire."""
        try:
            self.moteur.historique_batterie.sauver()
            self.moteur.ecrire_journal()
            aria_core.sauver_memoire(self.moteur.memoire)
        except Exception as e:
            self.depuis_moteur(self.ecrire, Text(f"Mémoire : enregistrement incomplet ({e!r})", style="red"))
        finally:
            self.sauvegarde_finie.set()

    def fin_de_session(self, _gestionnaire=None) -> None:
        """KDE ferme la session (ou éteint l'ordinateur) : on enregistre avant de partir (30 s max)."""
        if not self.moteur.actif or self.quitter_vraiment:
            return
        self.demander_sauvegarde()
        limite = time.time() + 30
        while not self.sauvegarde_finie.is_set() and time.time() < limite:
            QApplication.processEvents(QEventLoop.AllEvents, 100)
            time.sleep(0.05)

    def arret_demande(self) -> None:
        """Signal d'arrêt du système (SIGTERM, SIGHUP) : vraie extinction, journal compris."""
        if self.moteur.actif and not self.quitter_vraiment:
            self.envoyer("quitter", afficher=False)
        else:
            self.fermer_vraiment()

    # -- appels depuis le moteur (autre fil) -----------------------------------
    def depuis_moteur(self, fonction, *args) -> None:
        if threading.get_ident() == self.fil_principal:
            fonction(*args)
        else:
            self.pont.appel.emit(fonction, args)

    def ecrire(self, contenu) -> None:
        largeur = self.colonnes() if not isinstance(contenu, (str, Text)) else None
        bloc = vers_html(contenu, largeur)
        self.discussion.append(f'<div style="white-space:pre-wrap">{bloc}</div>')
        self.discussion.moveCursor(QTextCursor.End)
        if self.mobile:
            self.mobile.ligne(bloc)

    def _ouvrir_a_cote(self, attribut: str, dialogue: QDialog) -> None:
        """Ouvre une sous-fenêtre sans bloquer ARIA (remplace la précédente du même genre)."""
        ancien = getattr(self, attribut, None)
        if ancien is not None:
            ancien.close()
            ancien.deleteLater()
        setattr(self, attribut, dialogue)
        dialogue.setModal(False)
        dialogue.show()
        dialogue.raise_()
        dialogue.activateWindow()

    def ouvrir_agenda(self) -> None:
        """La fenêtre Agenda (semaine / mois, nouveau RDV, modifier, supprimer ; tout après confirmation)."""
        import aria_qt_agenda
        if getattr(self, "dialogue_agenda", None) is not None and self.dialogue_agenda.isVisible():
            self.dialogue_agenda.raise_()
            self.dialogue_agenda.activateWindow()
            return
        journal = lambda texte: self.ecrire(Text(texte, style="yellow"))
        self._ouvrir_a_cote("dialogue_agenda", aria_qt_agenda.DialogueAgenda(self, self.moteur.config, journal))

    def _ouvrir_unique(self, attribut: str, fabriquer) -> None:
        ancien = getattr(self, attribut, None)
        if ancien is not None and ancien.isVisible():
            ancien.raise_()
            ancien.activateWindow()
            return
        self._ouvrir_a_cote(attribut, fabriquer())

    def ouvrir_web(self) -> None:
        """Ce qu'ARIA a consulté sur le web (journal du web), en tableau."""
        import aria_qt_parametres
        journal = lambda texte: self.ecrire(Text(texte, style="cyan"))
        self._ouvrir_unique("dialogue_web", lambda: aria_qt_parametres.DialogueWeb(self, journal))

    def ouvrir_curiosite(self) -> None:
        """Sa curiosité : réglages, sujets, et tout ce qu'elle a appris."""
        import aria_qt_parametres
        journal = lambda texte: self.ecrire(Text(texte, style="cyan"))
        self._ouvrir_unique("dialogue_curiosite",
                            lambda: aria_qt_parametres.DialogueCuriosite(self, self.moteur, journal))

    def ouvrir_souvenirs(self) -> None:
        """Le journal d'ARIA : lire, corriger, ajouter, supprimer des souvenirs."""
        import aria_qt_parametres
        journal = lambda texte: self.ecrire(Text(texte, style="green"))
        self._ouvrir_unique("dialogue_souvenirs",
                            lambda: aria_qt_parametres.DialogueSouvenirs(self, self.moteur, journal))

    def ouvrir_jeu(self) -> None:
        """🎮 Ton jeu : état du dépôt, notes de développement, compiler, lancer."""
        import aria_qt_jeu
        journal = lambda texte: self.ecrire(Text(texte, style="cyan"))
        self._ouvrir_unique("dialogue_jeu", lambda: aria_qt_jeu.DialogueJeu(self, self.moteur, journal))

    def ouvrir_fiche(self) -> None:
        """🪪 Ce qu'ARIA sait de sûr sur toi (toujours donné au modèle)."""
        import aria_qt_parametres
        journal = lambda texte: self.ecrire(Text(texte, style="green"))
        self._ouvrir_unique("dialogue_fiche",
                            lambda: aria_qt_parametres.DialogueFiche(self, self.moteur, journal))

    def ouvrir_menage(self) -> None:
        """🧹 Ses propositions pour ranger sa mémoire."""
        import aria_qt_parametres
        journal = lambda texte: self.ecrire(Text(texte, style="green"))
        self._ouvrir_unique("dialogue_menage",
                            lambda: aria_qt_parametres.DialogueMenage(self, self.moteur, journal))

    def ouvrir_personnalite(self) -> None:
        dialogue = DialoguePersonnalite(self, self.moteur.config)
        dialogue.enregistre.connect(lambda tester: self.appliquer_personnalite(dialogue, tester))
        self._ouvrir_a_cote("dialogue_perso", dialogue)

    def appliquer_personnalite(self, dialogue: "DialoguePersonnalite", tester: bool) -> None:
        nouveaux = dialogue.reglages()
        perso = aria_core.lire_reglages_perso()
        aria_core._fusionner(perso, nouveaux)
        aria_core.sauver_reglages_perso(perso)
        aria_core._fusionner(self.moteur.config, nouveaux)        # appliqué tout de suite
        cerveau = self.moteur.cerveau
        cerveau.creativite = nouveaux["ia_locale"]["creativite"]
        cerveau.longueur_max = nouveaux["ia_locale"]["longueur_max"]
        cerveau.bavardage = nouveaux["ia_locale"]["bavardage"]
        cerveau.relance = nouveaux["ia_locale"]["relance"]
        dialogue.accept()
        if not tester:
            self.moteur.prechauffer()       # nouveau prompt : Ollama le relit d'avance
        self.ecrire(Text("🎭 Personnalité enregistrée (~/.config/cyberdeck/reglages_perso.json).", style="magenta"))
        if tester:
            self.envoyer("Présente-toi en deux phrases, avec ta nouvelle personnalité.")
        self._revenir_a_aria()

    def _revenir_a_aria(self) -> None:
        self.raise_()
        self.activateWindow()
        self.saisie.setFocus()

    def ouvrir_applications(self, apps) -> None:
        dialogue = DialogueApplications(self, apps)
        dialogue.choisi.connect(lambda nom: (self.envoyer(f"lance {nom}"), self._revenir_a_aria()))
        self._ouvrir_a_cote("dialogue_applis", dialogue)

    def colonnes(self) -> int:
        """Nombre de caractères qui tiennent dans la discussion (pour les tableaux)."""
        largeur = self.discussion.viewport().width() - 24
        return max(50, largeur // max(1, self.discussion.fontMetrics().horizontalAdvance("M")))

    def ligne_en_cours(self, contenu) -> None:
        self.ecrit = contenu is not None
        if contenu is None:
            self.encours.hide()
            self.encours.clear()
            if self.mobile:
                self.mobile.en_cours(None)
            return
        bloc = vers_html(contenu)
        self.encours.setText(bloc)
        self.encours.show()
        if self.mobile:
            self.mobile.en_cours(bloc)

    def effacer(self) -> None:
        self.discussion.clear()
        if self.mobile:
            self.mobile.effacer()

    def activite(self, message: str) -> None:
        self.reflechit = bool(message)
        bloc = vers_html(message) if message else ""
        self.ligne_activite.setText(bloc)
        if self.mobile:
            self.mobile.activite(bloc)

    def _etat_saisie(self, etat: str) -> None:
        self.saisie.setProperty("etat", etat)
        self.saisie.style().unpolish(self.saisie)
        self.saisie.style().polish(self.saisie)

    def signaler_attente(self, attend: bool) -> None:
        if not self.verification:
            self._etat_saisie("attente" if attend else "")

    # -- le moteur : ARIA d'aria.py qui tourne en arrière-plan ---------------
    def demarrer_moteur(self) -> None:
        threading.Thread(target=self.boucle_moteur, daemon=True).start()
        self.rafraichir_capteurs()
        self.demarrer_mobile()

    # -- ARIA sur le téléphone (aria_mobile.py), même Wi-Fi --------------------
    def demarrer_mobile(self) -> None:
        reglages = self.moteur.config.get("mobile", {})
        if not reglages.get("actif"):
            return
        try:
            import aria_mobile
            self.mobile = aria_mobile.ServeurMobile(
                reglages, self.moteur.config["nom_ia"],
                lambda texte: self.depuis_moteur(self.envoyer, texte, True, True),
                self._transcrire_mobile)
            self.mobile.au_connexion = self._telephone_ouvert
            self.mobile.demarrer()
        except Exception as e:
            self.mobile = None
            self.ecrire(Text(f"Téléphone : serveur non lancé ({e})", style="red"))
            return
        import aria_voix
        aria_voix.Parole.ecouteurs.append(self.mobile.audio)   # la voix est chargée plus tard, dans le moteur
        # Le PC se tait quand on parle depuis le téléphone, tant que la page y est ouverte.
        aria_voix.Parole.joue_sur_pc = staticmethod(
            lambda: not (self.voix_au_telephone and self.mobile and self.mobile.connecte()))
        # Après l'écran de démarrage (qui efface la discussion) ; « téléphone » le remontre ensuite.
        QTimer.singleShot(6000, self.montrer_qr_mobile)

    def _telephone_ouvert(self) -> None:
        """Le téléphone ouvre la page : au premier contact du matin, ARIA y dit le point du jour
        (mêmes règles qu'au démarrage : config briefing › auto et heure_matin, une fois par jour)."""
        reglages = self.moteur.config.get("briefing", {})
        maintenant = datetime.now()
        if (reglages.get("auto", True) and maintenant.hour >= reglages.get("heure_matin", 5)
                and self.moteur.memoire.get("briefing_du") != maintenant.date().isoformat()):
            time.sleep(1.5)   # le temps que la page s'affiche
            self.voix_au_telephone = True   # le point du matin se dit sur le téléphone
            self.file.put((BRIEFING, None))

    def _transcrire_mobile(self, pcm: bytes) -> str | None:
        """Le micro du téléphone passe par le même Whisper que le micro du PC."""
        ecoute = self.moteur.ecoute
        if not ecoute.prete:
            return None
        return ecoute.transcrire(pcm)

    def montrer_qr_mobile(self) -> None:
        if not self.mobile:
            self.ecrire(Text("Téléphone : désactivé (config.json › mobile › actif).", style="yellow"))
            return
        # L'adresse contient le jeton : affichée ici seulement, jamais envoyée au téléphone.
        png = self.mobile.qr_png()
        bloc = (f'<div style="color:#7f97a5">📱 Téléphone (même Wi-Fi) : scanne ce code avec l\'appareil '
                f'photo, puis « Partager › Sur l\'écran d\'accueil ».</div>')
        if png:
            import base64
            bloc += f'<img src="data:image/png;base64,{base64.b64encode(png).decode()}">'
        else:
            bloc += f'<div>{html.escape(self.mobile.url())}</div>'
        self.discussion.append(bloc)

    def boucle_moteur(self) -> None:
        try:
            self.moteur.demarrer()
            inactivite = self.moteur.config.get("ia_locale", {}).get("journal_apres_inactivite", 120)
            dernier_message = time.time()
            while self.moteur.actif:
                genre, contenu = self.file.get()
                if genre == SAUVER:
                    self.sauver_memoire()
                    continue
                if genre == BRIEFING:   # le téléphone vient de s'ouvrir : le point du matin, s'il n'est pas fait
                    self.moteur.briefing()
                    dernier_message = time.time()
                    continue
                if genre == CAPTEURS:
                    self.moteur.verifier_alertes(contenu)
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
        except Exception as e:
            self.depuis_moteur(self.ecrire, Text(f"Erreur interne : {e!r}", style="bold red"))
            time.sleep(5)
        finally:
            time.sleep(1.2)
            self.depuis_moteur(self.fermer_vraiment)

    def fermer_vraiment(self) -> None:
        self.quitter_vraiment = True
        if self.icone_veille:
            self.icone_veille.hide()
        QApplication.quit()

    def envoyer(self, texte: str, afficher: bool = True, depuis_telephone: bool = False) -> None:
        # La voix suit l'appareil : ARIA répond là où on vient de lui parler.
        self.voix_au_telephone = depuis_telephone
        if aria_core.normaliser(texte) in ("telephone", "mon telephone", "qr code", "qr", "iphone", "mobile"):
            self.montrer_qr_mobile()
            self.saisie.setFocus()
            return
        if afficher:
            self.ecrire(Text(""))
            self.ecrire(Text.assemble(("TOI › ", "bold yellow"), texte))
        self.file.put((TEXTE, texte))
        self.saisie.setFocus()

    # -- capteurs, toutes les 2 secondes ---------------------------------------
    def rafraichir_capteurs(self) -> None:
        if self.capteurs_en_cours:
            return
        self.capteurs_en_cours = True

        def travail():
            try:
                c = aria_core.lire_capteurs()
                points = self.moteur.surveillance.points(c)
                self.depuis_moteur(self.afficher_capteurs, c, points)
                self.file.put((CAPTEURS, c))
            finally:
                self.capteurs_en_cours = False

        threading.Thread(target=travail, daemon=True).start()

    def afficher_capteurs(self, c: dict, points: list[dict]) -> None:
        self.derniers_capteurs = c
        texte = vers_html(aria.tableau_etat(c, largeur_barre=14, compact=True), 44)
        d = self.details
        extra = []
        if d.get("autonomie"):
            extra.append(ligne_html("Autonomie", f"≈ {d['autonomie']}", JAUNE))
        if d.get("gourmand"):
            nom, pct, mo = d["gourmand"]
            extra.append(ligne_html("Gourmand", f"{html.escape(nom)} ({aria_etat.taille(mo * 2**20)}, {pct:.0f} %)"))
        if d.get("debit"):
            bas, haut = d["debit"]
            extra.append(ligne_html("Débit", f"↓ {aria_etat.debit_lisible(bas)}  ↑ {aria_etat.debit_lisible(haut)}"))
        self.etat.setText(texte + ("<br>" + "<br>".join(extra) if extra else ""))
        actif = self.moteur.surveillance.active
        self.bilan.setVisible(actif)
        self.titre_bilan.setVisible(actif)
        self.bilan.setText(vers_html(aria.tableau_bilan(points, detail=False), 44))
        couleur = aria.couleur_bilan(points)
        self.bilan.setProperty("niveau", {"yellow": "attention", "red": "critique"}.get(couleur, "ok"))
        self.bilan.style().unpolish(self.bilan)
        self.bilan.style().polish(self.bilan)

    # -- détails du deck (VPN, disques, Bluetooth), toutes les 10 secondes -------
    def rafraichir_details(self) -> None:
        if self.details_en_cours:
            return
        self.details_en_cours = True

        def travail():
            try:
                vpns = aria_etat.vpn_actifs()
                d = {"vpns": vpns, "wifi": aria_etat.wifi(), "ip_locale": aria_etat.ip_locale(),
                     "debit": self.debit.lire(), "ip": self.ip_publique.lire(vpns),
                     "disques": aria_etat.stockage(), "bluetooth": aria_etat.bluetooth(),
                     "audio": aria_etat.sortie_audio(), "autonomie": aria_etat.autonomie(),
                     "gourmand": aria_etat.plus_gourmand()}
                self.depuis_moteur(self.afficher_details, d)
            finally:
                self.details_en_cours = False

        threading.Thread(target=travail, daemon=True).start()

    def afficher_details(self, d: dict) -> None:
        self.details = d
        try:
            import aria_qt_parametres
            self.pages["curiosite"].setText(aria_qt_parametres.html_onglet_curiosite(self.moteur,
                                                                                    self.derniers_capteurs))
        except Exception:
            pass
        # VPN et réseau
        lignes = []
        if d["vpns"]:
            for v in d["vpns"]:
                lignes.append(ligne_html("VPN", f"● ACTIF — {html.escape(v['nom'])} ({v['type']})", VERT))
        else:
            lignes.append(ligne_html("VPN", "● AUCUN — ton adresse est visible", ROUGE))
        ip = d.get("ip")
        if ip:
            lieu = ip.get("ville") or ip.get("region") or "?"
            lignes.append(ligne_html("IP publique", html.escape(ip.get("ip") or "?"), CYAN))
            lignes.append(ligne_html("Lieu vu", f"{html.escape(lieu)} ({html.escape(ip.get('pays') or '?')})"))
            if ip.get("fournisseur"):
                lignes.append(ligne_html("Fournisseur", html.escape(ip["fournisseur"])))
        else:
            lignes.append(ligne_html("IP publique", "inconnue (pas d'internet ?)", JAUNE))
        w = d.get("wifi")
        if w:
            lignes.append(ligne_html("Wi-Fi", f"{html.escape(w['ssid'])} {signal_html(w['signal'])} {w['signal']} %"))
            lignes.append(ligne_html("", f"{html.escape(w['securite'])} · {html.escape(w['debit'])}", "#8fa8b8"))
        if d.get("ip_locale"):
            lignes.append(ligne_html("IP locale", d["ip_locale"]))
        bas, haut = d["debit"]
        lignes.append(ligne_html("Débit", f"↓ {aria_etat.debit_lisible(bas)}  ↑ {aria_etat.debit_lisible(haut)}"))
        self.pages["vpn"].setText("<br>".join(lignes))
        self.onglets.setTabText(1, "🔒 VPN" if d["vpns"] else "⚠ VPN")

        # disques
        lignes = []
        for x in d["disques"]:
            nom = ("⏏ " if x["amovible"] else "") + x["nom"]
            lignes.append(f'<b>{html.escape(nom)}</b> <span style="color:#6f8fa0">{html.escape(x["type"])} · '
                          f'{x["total"] / 2**30:.0f} Go</span>')
            lignes.append(f'{barre_html(x["pourcent"], 10)} {x["pourcent"]:.0f} % · '
                          f'<span style="color:{ROUGE if x["libre"] < 2**30 else TEXTE_DEFAUT}">'
                          f'{aria_etat.taille(x["libre"])} libres</span>')
        self.pages["disques"].setText("<br>".join(lignes) or "Aucun disque lu.")
        plein = any(x["pourcent"] >= 95 for x in d["disques"])
        self.onglets.setTabText(2, "⚠ DISQUES" if plein else "DISQUES")

        # Bluetooth et audio
        bt = d["bluetooth"]
        lignes = []
        if not bt["present"]:
            lignes.append(ligne_html("Bluetooth", "absent", "#6f8fa0"))
        elif not bt["allume"]:
            lignes.append(ligne_html("Bluetooth", "○ éteint", "#6f8fa0"))
        else:
            lignes.append(ligne_html("Bluetooth", f"● allumé · {len(bt['appareils'])} connecté(s)", CYAN))
            for a in bt["appareils"]:
                lignes.append(f'{a["icone"]} <b>{html.escape(a["nom"])}</b>')
                if a["batterie"] is not None:
                    lignes.append(f'&nbsp;&nbsp;🔋 {barre_html(a["batterie"], 12, inverse=True)} {a["batterie"]} %')
        audio = d.get("audio")
        if audio:
            vol = "muet" if audio["muet"] else f"{audio['volume']} %"
            lignes.append("")
            lignes.append(ligne_html("Son", html.escape(audio["nom"])))
            lignes.append(ligne_html("Volume", f"{barre_html(audio['volume'] or 0, 12)} {vol}"))
        self.pages["bluetooth"].setText("<br>".join(lignes))
        batteries = [a["batterie"] for a in bt["appareils"] if a["batterie"] is not None]
        self.onglets.setTabText(3, "⚠ BLUETOOTH" if batteries and min(batteries) <= 15 else "BLUETOOTH")

    # -- saisie et actions -------------------------------------------------------
    def saisie_envoyee(self) -> None:
        texte = self.saisie.text().strip()
        self.saisie.clear()
        if self.verification:
            self.verification = False
            self._etat_saisie("")
            if texte:
                self.ecrire(Text(""))
                self.ecrire(Text.assemble(("TOI 🎙 › ", "bold yellow"), texte))
            self.file.put((TEXTE, texte))
            return
        if texte:
            self.envoyer(texte)
        elif self.saisie.property("etat") == "attente":
            self.envoyer("", afficher=False)   # Entrée vide = « continuer » (visite guidée)

    def preremplir(self, texte: str) -> None:
        self.verification = True
        self.saisie.setText(texte)
        self.saisie.setCursorPosition(len(texte))
        self._etat_saisie("dictee")
        self.showNormal()
        self.saisie.setFocus()

    def passer(self) -> None:
        self.passer_ecriture.set()
        self.moteur.parole.taire()
        if self.verification:
            self.verification = False
            self.saisie.clear()
            self._etat_saisie("")
            self.file.put((TEXTE, ""))

    def ecouter(self) -> None:
        if self.moteur.ecoute.en_cours:
            self.envoyer("", afficher=False)   # 2e appui : fin de l'enregistrement
            return
        if self.ecoute_demandee:
            self.activite("[yellow]⟳ Patiente : l'écoute n'a pas encore commencé. "
                          "Parle quand tu vois « 🎙 Je t'écoute ».[/]")
            return
        self.ecoute_demandee = True
        self.passer_ecriture.set()
        self.moteur.parole.taire()
        self.envoyer("écoute", afficher=False)

    def basculer_verification(self) -> None:
        if self.verification or self.moteur.ecoute.en_cours or self.ecoute_demandee:
            self.activite("[yellow]⟳ Finis d'abord la phrase en cours, puis F6.[/]")
            return
        self.envoyer("vérification", afficher=False)

    def parcourir_mails(self, position: int | None = None) -> None:
        moteur = self.moteur
        if not moteur.derniers_mails:
            self.envoyer("mes mails")   # ARIA relève les boîtes, puis cette fenêtre s'ouvre
            return
        if position is None:
            position = max(0, getattr(moteur, "mail_courant", 1) - 1)
        dialogue = DialogueMails(self, moteur.derniers_mails, moteur.quand_mail, position,
                                 getattr(moteur, "mails_ouverts", set()))
        dialogue.choisi.connect(lambda choix: (
            self.envoyer(f"{'lis' if choix[0] == 'lire' else 'résume'} le {choix[1] + 1}"), self._revenir_a_aria()))
        self._ouvrir_a_cote("dialogue_mails", dialogue)

    def quitter(self) -> None:
        if self.moteur.actif:
            self.showNormal()
            self.envoyer("quitter")
        else:
            self.fermer_vraiment()


def demarrer_suivi_ressources() -> None:
    """Voir aria_tui.py : le suivi des ressources de multiprocessing (utilisé par Whisper)
    doit démarrer tant que la vraie sortie d'erreur est en place."""
    try:
        from multiprocessing import resource_tracker
        resource_tracker.ensure_running()
    except Exception:
        pass


def main() -> None:
    aria_core.utiliser_venv()
    if not aria_core.verrouiller_instance():
        raise SystemExit(aria_core.MESSAGE_DEJA_LANCEE)
    demarrer_suivi_ressources()
    app = QApplication([])
    app.setApplicationName("ARIA")
    app.setDesktopFileName("aria")
    app.setQuitOnLastWindowClosed(False)   # fermer la fenêtre = veille, pas extinction
    preparer_icones()
    fenetre = FenetreAria()
    fenetre.showMaximized()   # les tableaux prennent la largeur de la fenêtre au moment où ils s'affichent
    fenetre.demarrer_moteur()
    # garde-fous : fin de session KDE, arrêt du système
    app.commitDataRequest.connect(fenetre.fin_de_session)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: QTimer.singleShot(0, fenetre.arret_demande))
    app.exec()


if __name__ == "__main__":
    main()
