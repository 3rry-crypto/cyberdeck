"""
Fenêtre 🎮 de ton jeu (Mana World) dans l'interface Qt d'ARIA :
état du dépôt (lecture seule), notes de développement, compiler (après confirmation), lancer.
"""

from __future__ import annotations

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QPushButton, QSplitter, QVBoxLayout, QWidget)
from PySide6.QtCore import Qt

import aria_core
import aria_jeu
from aria_qt_parametres import CYAN, GRIS, JAUNE, ROUGE, STYLE_PARAMETRES, VERT, _case, _tableau


class DialogueJeu(QDialog):
    def __init__(self, parent, moteur, journal=None):
        super().__init__(parent)
        self.moteur = moteur
        self.journal_discussion = journal or (lambda _t: None)
        self.r = aria_jeu.reglages(moteur.config)
        self.setWindowTitle(f"🎮 {self.r['nom']} : où en est ton jeu")
        self.setStyleSheet(STYLE_PARAMETRES)
        self.resize(1100, 700)
        self.notes_affichees: list[dict] = []

        self.titre = QLabel(objectName="titre_fenetre")
        self.titre.setWordWrap(True)
        self.etat_jeu = QLabel(objectName="resume")
        self.compiler_bouton = QPushButton("🔨 Compiler…", objectName="principal")
        self.lancer_bouton = QPushButton("▶ Lancer le jeu")
        dossier = QPushButton("📂 Ouvrir le dossier")
        actualiser = QPushButton("⟳")
        actualiser.setToolTip("Relire l'état du dépôt")
        self.compiler_bouton.clicked.connect(self.compiler)
        self.lancer_bouton.clicked.connect(self.lancer)
        dossier.clicked.connect(self.ouvrir_dossier)
        actualiser.clicked.connect(self.actualiser)
        from PySide6.QtWidgets import QComboBox
        self.choix_copie = QComboBox()
        self.choix_copie.setToolTip("Quelle copie du jeu compiler et lancer (dossier principal ou autre branche)")
        self.liste_copies = aria_jeu.copies(self.r)
        for c in self.liste_copies:
            self.choix_copie.addItem(f"{c['nom']} — {c['branche']}")
        haut = QHBoxLayout()
        haut.addWidget(QLabel("Copie :"))
        haut.addWidget(self.choix_copie)
        haut.addWidget(self.compiler_bouton)
        haut.addWidget(self.lancer_bouton)
        haut.addWidget(dossier)
        haut.addStretch()
        haut.addWidget(self.etat_jeu)
        haut.addWidget(actualiser)

        # gauche : le dépôt
        self.commits = _tableau(["Quand", "Commit", ""])
        self.commits.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.fichiers = QPlainTextEdit(readOnly=True)
        self.fichiers.setMaximumHeight(150)
        gauche = QWidget()
        g = QVBoxLayout(gauche)
        g.setContentsMargins(0, 0, 6, 0)
        g.addWidget(QLabel("Derniers commits (lecture seule : ARIA ne commit jamais)", objectName="resume"))
        g.addWidget(self.commits, 1)
        g.addWidget(QLabel("Fichiers modifiés / non suivis", objectName="resume"))
        g.addWidget(self.fichiers)

        # droite : les notes
        self.notes = _tableau(["Quand", "Note", "Branche"])
        self.notes.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.notes.setWordWrap(True)
        self.nouvelle = QLineEdit(placeholderText="Nouvelle note : ex. finir la quête du marché, bug du portail…")
        self.nouvelle.returnPressed.connect(self.ajouter)
        ajouter = QPushButton("+ Noter", objectName="principal")
        ajouter.clicked.connect(self.ajouter)
        retirer = QPushButton("Retirer…", objectName="danger")
        retirer.clicked.connect(self.retirer)
        ligne = QHBoxLayout()
        ligne.addWidget(self.nouvelle, 1)
        ligne.addWidget(ajouter)
        ligne.addWidget(retirer)
        droite = QWidget()
        d = QVBoxLayout(droite)
        d.setContentsMargins(6, 0, 0, 0)
        d.addWidget(QLabel("Tes notes de développement (ARIA te les rappelle au lancement du jeu)",
                           objectName="resume"))
        d.addWidget(self.notes, 1)
        d.addLayout(ligne)

        separation = QSplitter(Qt.Horizontal)
        separation.addWidget(gauche)
        separation.addWidget(droite)
        separation.setSizes([560, 540])

        self.journal_compil = QPlainTextEdit(readOnly=True)
        self.journal_compil.setMaximumHeight(130)
        self.journal_compil.setPlaceholderText("Résultat de la dernière compilation…")

        boite = QVBoxLayout(self)
        boite.addWidget(self.titre)
        boite.addLayout(haut)
        boite.addWidget(separation, 1)
        boite.addWidget(self.journal_compil)
        self.actualiser()
        self.dernier_resultat = None
        self.minuterie = QTimer(self, timeout=self.suivre)
        self.minuterie.start(1000)
        self.suivre()

    # -- affichage ----------------------------------------------------------------
    def actualiser(self) -> None:
        try:
            e = aria_jeu.etat(self.r)
        except aria_jeu.ErreurJeu as err:
            self.titre.setText(f"🎮 {self.r['nom']} — {err}")
            self.commits.setRowCount(0)
            self.fichiers.setPlainText("")
            self.afficher_notes()
            return
        self.titre.setText(f"🎮 {self.r['nom']} — branche {e['branche']}")
        self.titre.setToolTip(e["dossier"])
        self.commits.setRowCount(len(e["commits"]))
        for i, c in enumerate(e["commits"]):
            self.commits.setItem(i, 0, _case(c["quand"], GRIS, c["date"]))
            self.commits.setItem(i, 1, _case(c["message"], None, c["message"]))
            self.commits.setItem(i, 2, _case(c["hash"], GRIS))
        self.commits.resizeColumnToContents(0)
        self.commits.resizeColumnToContents(2)
        lignes = [f"✎ {f}" for f in e["modifies"]] + [f"＋ {f}" for f in e["nouveaux"]]
        lignes += [f"↳ autre copie : {w['dossier']} (branche {w['branche']})" for w in e["worktrees"]]
        self.fichiers.setPlainText("\n".join(lignes) or "Rien de modifié : tout est commité.")
        self.afficher_notes()

    def afficher_notes(self) -> None:
        self.notes_affichees = list(reversed(aria_jeu.notes()))
        self.notes.setRowCount(len(self.notes_affichees))
        for i, n in enumerate(self.notes_affichees):
            self.notes.setItem(i, 0, _case(aria_core.date_lisible(n["date"])[:5] + " " + n["date"][11:16], GRIS))
            self.notes.setItem(i, 1, _case(n["texte"], None, n["texte"]))
            self.notes.setItem(i, 2, _case(n.get("branche", ""), GRIS))
        self.notes.resizeColumnToContents(0)
        self.notes.resizeRowsToContents()

    def suivre(self) -> None:
        tourne = aria_jeu.en_cours(self.r)
        c = getattr(self.moteur, "compilation", {"en_cours": False})
        self.lancer_bouton.setEnabled(not tourne)
        self.compiler_bouton.setEnabled(not c.get("en_cours"))
        if c.get("en_cours"):
            self.etat_jeu.setText(f"🔨 {c.get('etape', 'compilation…')}")
        else:
            self.etat_jeu.setText("▶ le jeu tourne" if tourne else "")
        res = c.get("resultat")
        if res is not None and res is not self.dernier_resultat:
            self.dernier_resultat = res
            entete = (f"✔ Compilé en {int(res['duree'])} s." if res["ok"]
                      else f"✘ Échec : {len(res['erreurs'])} erreur(s).")
            self.journal_compil.setPlainText("\n".join([entete] + (res["erreurs"] or res["fin"])))

    # -- actions ------------------------------------------------------------------
    def ajouter(self) -> None:
        texte = " ".join(self.nouvelle.text().split())
        if not texte:
            return
        try:
            branche = aria_jeu.etat(self.r)["branche"]
        except aria_jeu.ErreurJeu:
            branche = ""
        aria_jeu.ajouter_note(texte[:1].upper() + texte[1:], branche)
        self.nouvelle.clear()
        self.afficher_notes()
        self.journal_discussion(f"🎮 Note pour {self.r['nom']} : {texte}")

    def retirer(self) -> None:
        lignes = self.notes.selectionModel().selectedRows()
        if not lignes:
            return
        n = self.notes_affichees[lignes[0].row()]
        if QMessageBox.question(self, "Retirer la note", f"Je retire cette note ?\n\n« {n['texte']} »",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        liste = aria_jeu.notes()
        for i, x in enumerate(liste):
            if x == n:
                aria_jeu.retirer_note(i)
                break
        self.afficher_notes()

    def copie(self):
        i = self.choix_copie.currentIndex()
        return self.liste_copies[i]["dossier"] if 0 <= i < len(self.liste_copies) else None

    def compiler(self) -> None:
        copie = self.copie()
        if QMessageBox.question(self, "Compiler", f"Je compile {self.r['nom']} ?\n\n{copie}\ncmake --build "
                                f"{self.r['dossier_build']} --target {self.r['cible']}",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) != QMessageBox.Yes:
            return
        if self.moteur.lancer_compilation(copie):
            self.journal_compil.setPlainText("Compilation en cours…")
            self.journal_discussion(f"🔨 Compilation de {self.r['nom']} lancée.")
        self.suivre()

    def lancer(self) -> None:
        copie = self.copie()
        try:
            aria_jeu.lancer(self.r, copie=copie)
        except aria_jeu.ErreurJeu as e:
            QMessageBox.warning(self, "Lancer", str(e))
            return
        self.journal_discussion(f"▶ {self.r['nom']} lancé ({copie.name if copie else ''}).")
        self.suivre()

    def ouvrir_dossier(self) -> None:
        d = aria_jeu.dossier(self.r)
        if d:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))
