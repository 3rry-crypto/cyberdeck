"""
Fenêtre Agenda d'ARIA (F10) : ta semaine ou ton mois iCloud, aux couleurs de tes calendriers.

  « + Nouveau RDV » (ou double-clic sur un jour vide), double-clic sur un RDV pour le modifier,
  Suppr pour le supprimer. Toute écriture demande confirmation ; rien n'est jamais envoyé à
  personne (pas de participants). Les lectures et écritures se font dans un fil à part,
  la fenêtre ne gèle pas pendant qu'iCloud répond.
"""

from __future__ import annotations

import re
import threading
from datetime import date, datetime, timedelta

from PySide6.QtCore import QDate, QObject, QTime, Qt, Signal, Slot
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPlainTextEdit, QPushButton, QTimeEdit, QVBoxLayout, QWidget)

import aria_agenda

ALARMES = [("Aucune", None), ("5 min avant", 5), ("15 min avant", 15), ("30 min avant", 30),
           ("1 h avant", 60), ("2 h avant", 120), ("1 jour avant", 1440)]
JOURS_COURTS = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"]
MOIS_COURTS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
CYAN, JAUNE, ROUGE, GRIS = "#3ee6ff", "#ffcb6b", "#ff5370", "#6f8fa0"

STYLE_AGENDA = f"""
QFrame#jour {{ background: #0a121c; border: 1px solid #14303c; border-radius: 6px; }}
QFrame#jour[aujourdhui="true"] {{ border: 1px solid {CYAN}; }}
QFrame#jour[dehors="true"] {{ background: #070b12; }}
QFrame#jour QListWidget {{ border: none; background: transparent; }}
QLabel#entete_jour {{ color: #b8d8dc; font-weight: bold; padding: 2px 4px; }}
QLabel#titre_agenda {{ color: {JAUNE}; font-size: 16px; font-weight: bold; letter-spacing: 1px; }}
QLabel#statut_agenda {{ color: {GRIS}; }}
QPushButton {{ text-align: center; }}
QPushButton#nouveau {{ color: {JAUNE}; }}
QPushButton#supprimer {{ color: {ROUGE}; }}
QDateEdit, QTimeEdit, QComboBox {{ background: #0b1420; color: white; border: 1px solid #1e6f86;
                                  border-radius: 6px; padding: 4px; }}
QComboBox QAbstractItemView {{ background: #0b1420; color: white; selection-background-color: #1e6f86; }}
QLabel#interdit {{ color: {ROUGE}; }}
"""


def couleur_cal(valeur: str | None) -> str:
    """iCloud donne « #RRGGBBAA » ; on garde « #RRGGBB » (cyan si rien)."""
    v = (valeur or "").strip()
    return v[:7] if re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", v) else CYAN


def pastille(couleur: str) -> QIcon:
    image = QPixmap(10, 10)
    image.fill(QColor(couleur))
    return QIcon(image)


def jours_couverts(e: dict) -> list[date]:
    """Les jours où le RDV apparaît (fin exclue pour une journée entière)."""
    premier = e["debut"].date()
    if e.get("journee"):
        dernier = max(premier, e["fin"].date() - timedelta(days=1))
    else:
        dernier = max(premier, (e["fin"] - timedelta(seconds=1)).date())
    n = min((dernier - premier).days, 62)
    return [premier + timedelta(days=i) for i in range(n + 1)]


def raison_non_modifiable(e: dict) -> str | None:
    try:
        aria_agenda._verifier_modifiable(e)
    except aria_agenda.ErreurAgenda as erreur:
        return str(erreur)
    return None


def en_qdate(d: date) -> QDate:
    return QDate(d.year, d.month, d.day)


class _Retour(QObject):
    """Ramène le résultat d'un fil de travail dans le fil de la fenêtre."""
    fini = Signal(object, object, object)

    def __init__(self):
        super().__init__()
        self.fini.connect(self.appeler, Qt.QueuedConnection)

    @Slot(object, object, object)
    def appeler(self, rappel, resultat, erreur) -> None:
        rappel(resultat, erreur)


class ListeJour(QListWidget):
    double_clic_vide = Signal()

    def mouseDoubleClickEvent(self, e) -> None:
        if self.itemAt(e.position().toPoint()) is None:
            self.double_clic_vide.emit()
        else:
            super().mouseDoubleClickEvent(e)


# --------------------------------------------------------------------------- le formulaire d'un RDV

class DialogueRdv(QDialog):
    """Nouveau RDV (evt=None) ou modification d'un RDV existant."""

    def __init__(self, parent, cals: list[dict], evt: dict | None = None, jour: date | None = None,
                 calendrier_defaut: dict | None = None):
        super().__init__(parent)
        self.evt = evt
        self.cals = [c for c in cals if c.get("ecriture", True)]
        self.setWindowTitle("✎ Modifier le rendez-vous" if evt else "+ Nouveau rendez-vous")
        self.setStyleSheet(STYLE_AGENDA)
        self.resize(460, 0)

        self.titre = QLineEdit(placeholderText="Dentiste, réunion Katzen…")
        self.journee = QCheckBox("Toute la journée")
        self.date_debut = QDateEdit(calendarPopup=True, displayFormat="ddd d MMM yyyy")
        self.heure_debut = QTimeEdit(displayFormat="HH:mm")
        self.date_fin = QDateEdit(calendarPopup=True, displayFormat="ddd d MMM yyyy")
        self.heure_fin = QTimeEdit(displayFormat="HH:mm")
        self.lieu = QLineEdit(placeholderText="(facultatif)")
        self.calendrier = QComboBox()
        self.alarme = QComboBox()
        self.notes = QPlainTextEdit()
        self.notes.setFixedHeight(80)

        if evt:
            debut, fin, toute = evt["debut"], evt["fin"], bool(evt.get("journee"))
            if toute:
                fin = max(debut, fin - timedelta(days=1))     # affichée « jusqu'au » (inclus)
            self.titre.setText(evt.get("titre", ""))
            self.lieu.setText(evt.get("lieu", ""))
            self.notes.setPlainText(evt.get("notes", ""))
            self.calendrier.addItem(pastille(couleur_cal(evt.get("couleur"))), evt.get("calendrier", "?"))
            self.calendrier.setEnabled(False)
            self.calendrier.setToolTip("Changer de calendrier : sur l'iPhone pour l'instant.")
            self.alarme.addItem("(inchangée)")
            self.alarme.setEnabled(False)
        else:
            jour = jour or date.today()
            maintenant = datetime.now()
            heure = 9 if jour != maintenant.date() else min(maintenant.hour + 1, 23)
            debut = datetime.combine(jour, datetime.min.time()).replace(hour=heure)
            fin, toute = debut + timedelta(hours=1), False
            for c in self.cals:
                self.calendrier.addItem(pastille(couleur_cal(c.get("couleur"))), c["nom"])
            if calendrier_defaut in self.cals:
                self.calendrier.setCurrentIndex(self.cals.index(calendrier_defaut))
            for texte, _ in ALARMES:
                self.alarme.addItem(texte)
        self.journee.setChecked(toute)
        self.date_debut.setDate(en_qdate(debut.date()))
        self.heure_debut.setTime(QTime(debut.hour, debut.minute))
        self.date_fin.setDate(en_qdate(fin.date()))
        self.heure_fin.setTime(QTime(fin.hour, fin.minute))
        self._ecart_dates = self.date_debut.date().daysTo(self.date_fin.date())
        self._ecart_heures = self.heure_debut.time().secsTo(self.heure_fin.time())

        # garder la durée quand on change le début
        self.date_debut.dateChanged.connect(self._debut_change)
        self.heure_debut.timeChanged.connect(self._debut_change)
        self.date_fin.dateChanged.connect(self._retenir_ecart)
        self.heure_fin.timeChanged.connect(self._retenir_ecart)
        self.journee.toggled.connect(self._afficher_heures)

        ligne_debut, ligne_fin = QHBoxLayout(), QHBoxLayout()
        ligne_debut.addWidget(self.date_debut, 1)
        ligne_debut.addWidget(self.heure_debut)
        ligne_fin.addWidget(self.date_fin, 1)
        ligne_fin.addWidget(self.heure_fin)
        form = QFormLayout()
        form.addRow("Titre", self.titre)
        form.addRow("", self.journee)
        form.addRow("Début", ligne_debut)
        self.libelle_fin = QLabel("Fin")
        form.addRow(self.libelle_fin, ligne_fin)
        form.addRow("Lieu", self.lieu)
        form.addRow("Calendrier", self.calendrier)
        form.addRow("Alarme", self.alarme)
        form.addRow("Notes", self.notes)

        boite = QVBoxLayout(self)
        boite.addLayout(form)
        self.boutons = QDialogButtonBox()
        self.boutons.addButton("Enregistrer…" if evt else "Ajouter…", QDialogButtonBox.AcceptRole)
        self.boutons.addButton("Annuler", QDialogButtonBox.RejectRole)
        self.boutons.accepted.connect(self._valider)
        self.boutons.rejected.connect(self.reject)

        raison = raison_non_modifiable(evt) if evt else (None if self.cals else
                                                         "Aucun de tes calendriers ne m'autorise à écrire.")
        if raison:
            interdit = QLabel("🔒 " + raison)
            interdit.setObjectName("interdit")
            interdit.setWordWrap(True)
            boite.addWidget(interdit)
            for champ in (self.titre, self.journee, self.date_debut, self.heure_debut, self.date_fin,
                          self.heure_fin, self.lieu, self.notes):
                champ.setEnabled(False)
            self.boutons.clear()
            self.boutons.addButton("Fermer", QDialogButtonBox.RejectRole)
        boite.addWidget(self.boutons)
        self._afficher_heures(toute)
        self.titre.setFocus()

    def _debut_change(self, *_):
        for champ in (self.date_fin, self.heure_fin):
            champ.blockSignals(True)
        self.date_fin.setDate(self.date_debut.date().addDays(self._ecart_dates))
        self.heure_fin.setTime(self.heure_debut.time().addSecs(self._ecart_heures))
        for champ in (self.date_fin, self.heure_fin):
            champ.blockSignals(False)

    def _retenir_ecart(self, *_):
        self._ecart_dates = self.date_debut.date().daysTo(self.date_fin.date())
        self._ecart_heures = self.heure_debut.time().secsTo(self.heure_fin.time())

    def _afficher_heures(self, toute: bool) -> None:
        self.heure_debut.setVisible(not toute)
        self.heure_fin.setVisible(not toute)
        self.libelle_fin.setText("Jusqu'au" if toute else "Fin")

    def valeurs(self) -> dict:
        toute = self.journee.isChecked()
        j1, j2 = self.date_debut.date().toPython(), self.date_fin.date().toPython()
        if toute:
            debut = datetime.combine(j1, datetime.min.time())
            fin = datetime.combine(max(j1, j2) + timedelta(days=1), datetime.min.time())
        else:
            debut = datetime.combine(j1, self.heure_debut.time().toPython().replace(second=0, microsecond=0))
            fin = datetime.combine(j2, self.heure_fin.time().toPython().replace(second=0, microsecond=0))
        v = {"titre": self.titre.text().strip(), "debut": debut, "fin": fin, "journee": toute,
             "lieu": self.lieu.text().strip(), "notes": self.notes.toPlainText().strip()}
        if not self.evt:
            v["calendrier"] = self.cals[self.calendrier.currentIndex()] if self.cals else None
            v["alarme"] = ALARMES[self.alarme.currentIndex()][1]
        return v

    def _valider(self) -> None:
        v = self.valeurs()
        if not v["titre"]:
            QMessageBox.warning(self, "Il manque le titre", "Donne un titre au rendez-vous.")
            self.titre.setFocus()
            return
        if not v["journee"] and v["fin"] <= v["debut"]:
            QMessageBox.warning(self, "Horaire impossible", "La fin doit être après le début.")
            return
        self.accept()


# --------------------------------------------------------------------------- la fenêtre

class DialogueAgenda(QDialog):
    """Semaine ou mois. `journal(texte)` écrit une ligne dans la discussion d'ARIA."""

    def __init__(self, parent, config: dict, journal=None):
        super().__init__(parent)
        self.config = config
        self.journal = journal or (lambda _t: None)
        self.setWindowTitle("📅 Mon agenda")
        self.setStyleSheet(STYLE_AGENDA)
        self.resize(1100, 640)
        self.mode = "semaine"
        self.reference = date.today()
        self.cals: list[dict] = []
        self.evts: list[dict] = []
        self.selection: dict | None = None
        self.generation = 0
        self.occupe = False
        self.listes: list[ListeJour] = []
        self.retour = _Retour()

        precedent = QPushButton("◀")
        suivant = QPushButton("▶")
        aujourdhui = QPushButton("Aujourd'hui")
        self.bouton_mode = QPushButton("Mois")
        actualiser = QPushButton("⟳")
        actualiser.setToolTip("Relire l'agenda iCloud")
        nouveau = QPushButton("+ Nouveau RDV")
        nouveau.setObjectName("nouveau")
        self.bouton_supprimer = QPushButton("Supprimer")
        self.bouton_supprimer.setObjectName("supprimer")
        self.bouton_supprimer.setEnabled(False)
        self.titre = QLabel()
        self.titre.setObjectName("titre_agenda")
        precedent.clicked.connect(lambda: self.decaler(-1))
        suivant.clicked.connect(lambda: self.decaler(1))
        aujourdhui.clicked.connect(self.aller_aujourdhui)
        self.bouton_mode.clicked.connect(self.changer_mode)
        actualiser.clicked.connect(self.charger)
        nouveau.clicked.connect(lambda: self.nouveau_rdv())
        self.bouton_supprimer.clicked.connect(self.supprimer_selection)

        haut = QHBoxLayout()
        for b in (precedent, suivant, aujourdhui):
            haut.addWidget(b)
        haut.addSpacing(12)
        haut.addWidget(self.titre, 1)
        for b in (self.bouton_mode, actualiser, nouveau, self.bouton_supprimer):
            haut.addWidget(b)

        self.grille_widget = QWidget()
        self.grille = QGridLayout(self.grille_widget)
        self.grille.setSpacing(4)
        self.grille.setContentsMargins(0, 0, 0, 0)

        self.statut = QLabel()
        self.statut.setObjectName("statut_agenda")
        self.legende = QLabel()
        self.legende.setObjectName("statut_agenda")
        aide = QLabel("Double-clic sur un RDV : modifier  ·  double-clic sur un jour vide : nouveau  ·  Suppr : "
                      "supprimer  ·  PgPréc/PgSuiv : naviguer  ·  Échap : fermer   (tout passe par une confirmation)")
        aide.setObjectName("aide")
        bas = QHBoxLayout()
        bas.addWidget(self.legende, 1)
        bas.addWidget(self.statut)

        boite = QVBoxLayout(self)
        boite.addLayout(haut)
        boite.addWidget(self.grille_widget, 1)
        boite.addLayout(bas)
        boite.addWidget(aide)
        self.dessiner()
        self.charger()

    # -- fils de travail -----------------------------------------------------
    def en_fond(self, travail, rappel) -> None:
        def fil():
            try:
                resultat, erreur = travail(), None
            except Exception as e:          # ErreurAgenda, réseau… : affiché, jamais fatal
                resultat, erreur = None, e
            self.retour.fini.emit(rappel, resultat, erreur)
        threading.Thread(target=fil, daemon=True).start()

    def occuper(self, texte: str | None) -> None:
        self.occupe = texte is not None
        self.statut.setStyleSheet("")
        self.statut.setText(texte or "")

    def erreur(self, texte: str) -> None:
        self.statut.setStyleSheet(f"color: {ROUGE}")
        self.statut.setText("⚠ " + texte)

    # -- période affichée ----------------------------------------------------
    def periode(self) -> tuple[date, date]:
        """(premier jour affiché, lendemain du dernier)."""
        if self.mode == "semaine":
            lundi = self.reference - timedelta(days=self.reference.weekday())
            return lundi, lundi + timedelta(days=7)
        premier = self.reference.replace(day=1)
        lundi = premier - timedelta(days=premier.weekday())
        return lundi, lundi + timedelta(days=42)

    def decaler(self, sens: int) -> None:
        if self.mode == "semaine":
            self.reference += timedelta(days=7 * sens)
        else:
            m = self.reference.month - 1 + sens
            self.reference = date(self.reference.year + m // 12, m % 12 + 1, 1)
        self.dessiner()
        self.charger()

    def aller_aujourdhui(self) -> None:
        self.reference = date.today()
        self.dessiner()
        self.charger()

    def changer_mode(self) -> None:
        self.mode = "mois" if self.mode == "semaine" else "semaine"
        self.bouton_mode.setText("Semaine" if self.mode == "mois" else "Mois")
        self.dessiner()
        self.charger()

    # -- lecture -------------------------------------------------------------
    def charger(self) -> None:
        self.generation += 1
        generation = self.generation
        debut, fin = self.periode()
        a = datetime.combine(debut, datetime.min.time()).astimezone()
        b = datetime.combine(fin, datetime.min.time()).astimezone()
        self.occuper("Lecture de l'agenda iCloud…")

        def travail():
            return aria_agenda.calendriers(), aria_agenda.evenements(a, b)

        def rappel(resultat, erreur):
            if generation != self.generation:     # on a changé de semaine entre-temps
                return
            self.occuper(None)
            if erreur:
                self.erreur(str(erreur))
                return
            self.cals, self.evts = resultat
            self.statut.setText(f"{len(self.evts)} rendez-vous · lu à {datetime.now():%H:%M}")
            self.remplir()
        self.en_fond(travail, rappel)

    # -- affichage -----------------------------------------------------------
    def dessiner(self) -> None:
        while self.grille.count():
            w = self.grille.takeAt(0).widget()
            if w:
                w.deleteLater()
        for i in range(7):
            self.grille.setColumnStretch(i, 1)
        for i in range(6):
            self.grille.setRowStretch(i, 0)
        self.listes, self.selection = [], None
        self.bouton_supprimer.setEnabled(False)
        debut, fin = self.periode()
        mois = aria_agenda.MOIS
        if self.mode == "semaine":
            dernier = fin - timedelta(days=1)
            if debut.month == dernier.month:
                self.titre.setText(f"Semaine du {debut.day} au {dernier.day} {mois[dernier.month - 1]} {dernier.year}")
            else:
                self.titre.setText(f"Semaine du {debut.day} {mois[debut.month - 1]} au {dernier.day} "
                                   f"{mois[dernier.month - 1]} {dernier.year}")
        else:
            self.titre.setText(f"{mois[self.reference.month - 1].capitalize()} {self.reference.year}")
        aujourd_hui = date.today()
        nb = (fin - debut).days
        for i in range(nb):
            jour = debut + timedelta(days=i)
            cadre = QFrame()
            cadre.setObjectName("jour")
            cadre.setProperty("aujourdhui", jour == aujourd_hui)
            cadre.setProperty("dehors", self.mode == "mois" and jour.month != self.reference.month)
            entete = QLabel(f"{JOURS_COURTS[jour.weekday()]} {jour.day}" + (
                f" {MOIS_COURTS[jour.month - 1]}" if self.mode == "semaine" or jour.day == 1 else ""))
            entete.setObjectName("entete_jour")
            if jour == aujourd_hui:
                entete.setStyleSheet(f"color: {CYAN}")
            elif cadre.property("dehors"):
                entete.setStyleSheet(f"color: {GRIS}")
            liste = ListeJour()
            liste.jour = jour
            liste.setWordWrap(True)
            liste.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            if self.mode == "mois":
                liste.setStyleSheet("font-size: 11px;")
            liste.itemDoubleClicked.connect(self.modifier_rdv)
            liste.double_clic_vide.connect(lambda j=jour: self.nouveau_rdv(j))
            liste.itemClicked.connect(self.choisir)
            liste.currentItemChanged.connect(lambda courant, _a, l=liste: courant and self.choisir(courant, l))
            couche = QVBoxLayout(cadre)
            couche.setContentsMargins(2, 2, 2, 2)
            couche.setSpacing(0)
            couche.addWidget(entete)
            couche.addWidget(liste, 1)
            self.grille.addWidget(cadre, i // 7, i % 7)
            self.grille.setRowStretch(i // 7, 1)
            self.listes.append(liste)

    def remplir(self) -> None:
        debut, _ = self.periode()
        for liste in self.listes:
            liste.clear()
        for e in sorted(self.evts, key=lambda e: (not e.get("journee"), e["debut"])):
            couleur = couleur_cal(e.get("couleur"))
            for jour in jours_couverts(e):
                k = (jour - debut).days
                if not 0 <= k < len(self.listes):
                    continue
                if e.get("journee"):
                    texte = "▬ " + e["titre"]
                elif jour == e["debut"].date():
                    texte = f"{e['debut']:%H:%M} {e['titre']}"
                else:
                    texte = "→ " + e["titre"]
                item = QListWidgetItem(pastille(couleur), texte)
                item.setForeground(QColor(couleur))
                item.setData(Qt.UserRole, e)
                item.setToolTip(self.bulle(e))
                self.listes[k].addItem(item)
        noms = {}
        for c in self.cals:
            noms[c["nom"]] = couleur_cal(c.get("couleur")), c.get("ecriture", True)
        self.legende.setText("  ".join(
            f'<span style="color:{coul}">●</span> {nom}{"" if ecr else " 🔒"}' for nom, (coul, ecr) in noms.items()))

    def bulle(self, e: dict) -> str:
        lignes = [e["titre"], aria_agenda.decrire_rdv({**e, "alarme": None}).split(" : ")[0],
                  "Calendrier : " + e.get("calendrier", "?")]
        if e.get("lieu"):
            lignes.append("Lieu : " + e["lieu"])
        if e.get("notes"):
            lignes.append("Notes : " + e["notes"][:300])
        raison = raison_non_modifiable(e)
        if raison:
            lignes.append("🔒 " + raison)
        return "\n".join(lignes)

    def choisir(self, item, liste=None) -> None:
        liste = liste or item.listWidget()
        for autre in self.listes:
            if autre is not liste:
                autre.blockSignals(True)
                autre.clearSelection()
                autre.setCurrentItem(None)
                autre.blockSignals(False)
        self.selection = item.data(Qt.UserRole)
        self.bouton_supprimer.setEnabled(not self.occupe)

    # -- écriture (toujours après confirmation) --------------------------------
    def confirmer(self, titre: str, texte: str) -> bool:
        return QMessageBox.question(self, titre, texte, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) == QMessageBox.Yes

    def apres_ecriture(self, message: str):
        def rappel(_resultat, erreur):
            self.occuper(None)
            if erreur:
                QMessageBox.warning(self, "Agenda", str(erreur))
                self.erreur(str(erreur))
            else:
                self.journal(message)
            self.charger()                    # relire : l'iPhone et ARIA voient la même chose
        return rappel

    def nouveau_rdv(self, jour: date | None = None) -> None:
        if self.occupe:
            return
        if not self.cals:
            QMessageBox.information(self, "Agenda", "Je n'ai pas encore pu lire tes calendriers.")
            return
        try:
            defaut = aria_agenda.calendrier_par_defaut(self.cals, self.config.get("agenda", {}).get("calendrier"))
        except aria_agenda.ErreurAgenda:
            defaut = None
        form = DialogueRdv(self, self.cals, jour=jour or self.reference, calendrier_defaut=defaut)
        if form.exec() != QDialog.Accepted:
            return
        v = form.valeurs()
        cal = v.pop("calendrier")
        if cal is None:
            return
        deja = [e for e in self.evts if e["fin"] > v["debut"] and e["debut"] < v["fin"]
                and not e.get("journee") and not v["journee"]]
        texte = aria_agenda.decrire_rdv(v, cal["nom"]) + "."
        if deja:
            texte += "\n\n⚠ Déjà prévu à ce moment-là : " + " ; ".join(aria_agenda.decrire(e) for e in deja)
        if not self.confirmer("Ajouter ce rendez-vous ?", texte + "\n\nJe l'ajoute à ton agenda iCloud ?"):
            return
        self.occuper("Ajout dans iCloud…")
        self.en_fond(lambda: aria_agenda.creer(cal, v["titre"], v["debut"], v["fin"], v["journee"], v["lieu"],
                                               v["notes"], v["alarme"]),
                     self.apres_ecriture(f"📅 Ajouté : {aria_agenda.decrire_rdv(v, cal['nom'])}"))

    def modifier_rdv(self, item) -> None:
        if self.occupe:
            return
        evt = item.data(Qt.UserRole)
        form = DialogueRdv(self, self.cals, evt=evt)
        if form.exec() != QDialog.Accepted:
            return
        v = form.valeurs()
        avant_fin = evt["fin"]
        changes, details = {}, []
        if (v["debut"], v["fin"], v["journee"]) != (evt["debut"], avant_fin, bool(evt.get("journee"))):
            changes.update(debut=v["debut"], fin=v["fin"], journee=v["journee"])
            details.append("• quand : " + aria_agenda.decrire_rdv({**evt, "alarme": None}).split(" : ")[0]
                           + "  →  " + aria_agenda.decrire_rdv({**evt, **v, "alarme": None}).split(" : ")[0])
        if v["titre"] != evt.get("titre", ""):
            changes["titre"] = v["titre"]
            details.append(f"• titre : « {evt.get('titre', '')} » → « {v['titre']} »")
        if v["lieu"] != evt.get("lieu", ""):
            changes["lieu"] = v["lieu"]
            details.append(f"• lieu : {v['lieu'] or '(effacé)'}")
        if v["notes"] != evt.get("notes", "").strip():
            changes["notes"] = v["notes"]
            details.append("• notes modifiées" if v["notes"] else "• notes effacées")
        if not changes:
            return
        if not self.confirmer("Modifier ce rendez-vous ?",
                              f"Je modifie « {evt['titre']} » :\n" + "\n".join(details) + "\n\nD'accord ?"):
            return
        self.occuper("Modification dans iCloud…")
        self.en_fond(lambda: aria_agenda.modifier(evt, **changes),
                     self.apres_ecriture(f"📅 Modifié : « {v['titre']} »"))

    def supprimer_selection(self) -> None:
        evt = self.selection
        if evt is None or self.occupe:
            return
        raison = raison_non_modifiable(evt)
        if raison:
            QMessageBox.information(self, "Agenda", raison)
            return
        quand = aria_agenda.decrire_rdv({**evt, "alarme": None}).split(" : ")[0]
        if not self.confirmer("Supprimer ce rendez-vous ?",
                              f"Je supprime « {evt['titre']} » ({quand}) de ton agenda iCloud ?\n\n"
                              "Une copie reste chez moi : dis « remets le rendez-vous » pour l'annuler."):
            return
        self.occuper("Suppression dans iCloud…")
        self.en_fond(lambda: aria_agenda.supprimer(evt),
                     self.apres_ecriture(f"📅 Supprimé : « {evt['titre']} » ({quand}) — "
                                         "« remets le rendez-vous » pour le récupérer"))

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Delete:
            self.supprimer_selection()
        elif e.key() == Qt.Key_PageUp:
            self.decaler(-1)
        elif e.key() == Qt.Key_PageDown:
            self.decaler(1)
        elif e.key() == Qt.Key_N and e.modifiers() & Qt.ControlModifier:
            self.nouveau_rdv()
        else:
            super().keyPressEvent(e)
