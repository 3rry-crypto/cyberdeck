"""
Encart PARAMÈTRES d'ARIA (interface Qt) : deux fenêtres en plus de la Personnalité (F9).

  - Web (F11) : le journal du web (~/.config/cyberdeck/web.jsonl) en tableau : recherches et pages
    lues, par période, avec un filtre ; double-clic pour ouvrir la page dans le navigateur.
  - Souvenirs (F12) : le journal d'ARIA (journal.json), à lire, chercher, corriger, compléter ou
    supprimer. Les changements passent par la liste du moteur (celle qu'ARIA utilise en direct),
    puis sont enregistrés ; la recherche par le sens est mise à jour en arrière-plan.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

import aria_core
import aria_web

CYAN, JAUNE, ROUGE, VERT, GRIS = "#3ee6ff", "#ffcb6b", "#ff5370", "#7fe07f", "#6f8fa0"

STYLE_PARAMETRES = f"""
QPushButton {{ text-align: center; }}
QPushButton#danger {{ color: {ROUGE}; }}
QPushButton#principal {{ color: {JAUNE}; }}
QComboBox {{ background: #0b1420; color: white; border: 1px solid #1e6f86; border-radius: 6px; padding: 4px; }}
QComboBox QAbstractItemView {{ background: #0b1420; color: white; selection-background-color: #1e6f86; }}
QLabel#resume {{ color: {GRIS}; }}
QLabel#titre_fenetre {{ color: {CYAN}; font-size: 15px; font-weight: bold; letter-spacing: 1px; }}
"""

PERIODES = [("Aujourd'hui", 0), ("Hier", -1), ("7 derniers jours", 7), ("30 derniers jours", 30), ("Tout", None)]


def _case(texte: str, couleur: str | None = None, info: str | None = None) -> QTableWidgetItem:
    c = QTableWidgetItem(texte)
    if couleur:
        c.setForeground(QColor(couleur))
    if info:
        c.setToolTip(info)
    return c


def _tableau(colonnes: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(colonnes))
    t.setHorizontalHeaderLabels(colonnes)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setAlternatingRowColors(True)
    t.verticalHeader().hide()
    t.setWordWrap(False)
    return t


# --------------------------------------------------------------------------- Web

class DialogueWeb(QDialog):
    """Ce qu'ARIA a consulté sur le web, quand et pourquoi."""

    def __init__(self, parent, journal=None):
        super().__init__(parent)
        self.journal = journal or (lambda _t: None)
        self.setWindowTitle("🌐 Web : ce qu'ARIA a consulté")
        self.setStyleSheet(STYLE_PARAMETRES)
        self.resize(1100, 600)
        self.entrees: list[dict] = []

        self.periode = QComboBox()
        for texte, _ in PERIODES:
            self.periode.addItem(texte)
        self.periode.setCurrentIndex(2)
        self.filtre = QLineEdit(placeholderText="Filtrer (site, recherche, pourquoi…)")
        actualiser = QPushButton("⟳")
        actualiser.setToolTip("Relire le journal du web")
        effacer = QPushButton("Effacer le journal du web…", objectName="danger")
        self.periode.currentIndexChanged.connect(self.charger)
        self.filtre.textChanged.connect(self.afficher)
        actualiser.clicked.connect(self.charger)
        effacer.clicked.connect(self.effacer)

        haut = QHBoxLayout()
        haut.addWidget(self.periode)
        haut.addWidget(self.filtre, 1)
        haut.addWidget(actualiser)
        haut.addWidget(effacer)

        self.table = _tableau(["Quand", "Genre", "Site", "Recherche ou adresse", "Pourquoi", "Résultat"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.doubleClicked.connect(self.ouvrir)
        self.resume = QLabel(objectName="resume")
        self.resume.setWordWrap(True)
        etat = QLabel(objectName="resume")
        etat.setText(("Journal actif" if aria_web.JOURNAL_ACTIF else "⚠ Journal désactivé (config.json › web › journal)")
                     + f"  ·  mode : {'demander avant un site inconnu' if aria_web.MODE == 'demander' else 'libre'}"
                     + (f"  ·  sites interdits : {', '.join(sorted(aria_web.INTERDITS))}" if aria_web.INTERDITS else ""))
        aide = QLabel("Double-clic : ouvrir la page dans le navigateur  ·  Échap : fermer   "
                      "(ARIA lit seulement : jamais de formulaire, de connexion ni d'achat)")
        aide.setObjectName("aide")

        boite = QVBoxLayout(self)
        boite.addLayout(haut)
        boite.addWidget(self.table, 1)
        boite.addWidget(self.resume)
        boite.addWidget(etat)
        boite.addWidget(aide)
        self.charger()

    def charger(self) -> None:
        _, jours = PERIODES[self.periode.currentIndex()]
        minuit = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        if jours is None:
            depuis, jusqua = None, None
        elif jours == 0:
            depuis, jusqua = minuit, None
        elif jours == -1:
            depuis, jusqua = minuit - timedelta(days=1), minuit
        else:
            depuis, jusqua = minuit - timedelta(days=jours - 1), None
        self.entrees = list(reversed(aria_web.lire_journal(depuis, jusqua)))      # les plus récents en haut
        self.afficher()

    def afficher(self) -> None:
        cible = aria_core.normaliser(self.filtre.text())
        visibles = [e for e in self.entrees if not cible or cible in aria_core.normaliser(
            " ".join(str(e.get(k, "")) for k in ("site", "adresse", "pourquoi", "type", "resultat")))]
        self.table.setRowCount(len(visibles))
        aujourd_hui = datetime.now().date()
        for i, e in enumerate(visibles):
            q = e["quand"]
            quand = f"{q:%H:%M}" if q.date() == aujourd_hui else f"{q:%d/%m %H:%M}"
            recherche = e.get("type") == "recherche"
            adresse = e.get("adresse", "")
            if recherche:
                adresse = adresse.replace("SearXNG : ", "« ", 1) + " »"
            ok = e.get("resultat") == "lu"
            self.table.setItem(i, 0, _case(quand))
            self.table.setItem(i, 1, _case("🔎 recherche" if recherche else "📄 page", CYAN if recherche else None))
            self.table.setItem(i, 2, _case(e.get("site", "")))
            case = _case(adresse, None, e.get("adresse", ""))
            case.setData(Qt.UserRole, "" if recherche else e.get("adresse", ""))
            self.table.setItem(i, 3, case)
            self.table.setItem(i, 4, _case(e.get("pourquoi", ""), GRIS, e.get("pourquoi", "")))
            self.table.setItem(i, 5, _case(e.get("resultat", ""), VERT if ok else ROUGE))
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(3, max(self.table.columnWidth(3), 300))
        self.table.setColumnWidth(4, min(self.table.columnWidth(4), 260))
        pages = [e for e in visibles if e.get("type") != "recherche"]
        sites: dict[str, int] = {}
        for e in pages:
            sites[e.get("site", "?")] = sites.get(e.get("site", "?"), 0) + 1
        top = sorted(sites.items(), key=lambda x: -x[1])[:6]
        self.resume.setText(f"{len(visibles) - len(pages)} recherche(s), {len(pages)} page(s)"
                            + (f"  ·  sites les plus lus : " + ", ".join(f"{s} ({n})" for s, n in top) if top else ""))

    def ouvrir(self, index) -> None:
        adresse = self.table.item(index.row(), 3).data(Qt.UserRole) or ""
        if adresse.startswith(("http://", "https://")):
            QDesktopServices.openUrl(QUrl(adresse))

    def effacer(self) -> None:
        if QMessageBox.question(self, "Effacer le journal du web ?",
                                "J'efface tout le journal du web (toutes les dates) ? C'est définitif.",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        n = aria_web.effacer_journal()
        self.journal(f"🌐 Journal du web effacé ({n} entrée(s)).")
        self.charger()


# --------------------------------------------------------------------------- Souvenirs

class DialogueSouvenirs(QDialog):
    """Le journal d'ARIA : lire, chercher, corriger, ajouter, supprimer des souvenirs."""

    def __init__(self, parent, moteur, journal=None):
        super().__init__(parent)
        self.moteur = moteur
        self.journal_discussion = journal or (lambda _t: None)
        self.setWindowTitle("📓 Souvenirs : le journal d'ARIA")
        self.setStyleSheet(STYLE_PARAMETRES)
        self.resize(1050, 640)
        self.courant: dict | None = None
        self.visibles: list[dict] = []

        self.filtre = QLineEdit(placeholderText="Chercher dans les souvenirs…")
        self.filtre.textChanged.connect(self.afficher)
        nouveau = QPushButton("+ Nouveau souvenir", objectName="principal")
        nouveau.clicked.connect(self.nouveau)
        menage = QPushButton("🧹 Ménage…")
        menage.setToolTip("Ses propositions pour ranger sa mémoire")
        menage.clicked.connect(lambda: parent.ouvrir_menage() if hasattr(parent, "ouvrir_menage") else None)
        haut = QHBoxLayout()
        haut.addWidget(self.filtre, 1)
        haut.addWidget(menage)
        haut.addWidget(nouveau)

        self.table = _tableau(["Date", "Origine", "Souvenir"])
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.choisir)

        self.titre_edition = QLabel("Choisis un souvenir à gauche, ou « + Nouveau souvenir ».",
                                    objectName="titre_fenetre")
        self.titre_edition.setWordWrap(True)
        self.texte = QPlainTextEdit()
        self.texte.setPlaceholderText("Écris-le comme ARIA s'en souviendrait, par exemple : "
                                      "« j3rry m'a dit que son jeu s'appelle Mana World. »")
        self.texte.textChanged.connect(self._modifie)
        self.enregistrer = QPushButton("Enregistrer", objectName="principal")
        self.annuler = QPushButton("Annuler les changements")
        self.supprimer = QPushButton("Supprimer…", objectName="danger")
        self.enregistrer.clicked.connect(self.sauver)
        self.annuler.clicked.connect(self.choisir)
        self.supprimer.clicked.connect(self.effacer)
        boutons = QHBoxLayout()
        boutons.addWidget(self.enregistrer)
        boutons.addWidget(self.annuler)
        boutons.addStretch()
        boutons.addWidget(self.supprimer)
        edition = QWidget()
        droite = QVBoxLayout(edition)
        droite.setContentsMargins(6, 0, 0, 0)
        droite.addWidget(self.titre_edition)
        droite.addWidget(self.texte, 1)
        droite.addLayout(boutons)

        separation = QSplitter(Qt.Horizontal)
        separation.addWidget(self.table)
        separation.addWidget(edition)
        separation.setSizes([620, 430])

        self.resume = QLabel(objectName="resume")
        aide = QLabel("ARIA s'appuie sur ces souvenirs pour te répondre : corrige ce qui est faux, supprime ce "
                      "qui ne sert à rien. Les changements comptent tout de suite.  ·  Échap : fermer")
        aide.setObjectName("aide")
        aide.setWordWrap(True)
        boite = QVBoxLayout(self)
        boite.addLayout(haut)
        boite.addWidget(separation, 1)
        boite.addWidget(self.resume)
        boite.addWidget(aide)
        self._edition_active(False)
        self.afficher()

    # -- la liste ---------------------------------------------------------------
    def souvenirs(self) -> list[dict]:
        return self.moteur.journal            # toujours la liste actuelle du moteur

    def afficher(self, garder: dict | None = None) -> None:
        cible = aria_core.normaliser(self.filtre.text())
        tous = self.souvenirs()
        visibles = [e for e in reversed(tous) if not cible or cible in aria_core.normaliser(e.get("resume", ""))]
        self.visibles = visibles             # Qt copierait un dict rangé dans une case : on garde la liste ici
        self.table.blockSignals(True)
        self.table.setRowCount(len(visibles))
        ligne_gardee = -1
        for i, e in enumerate(visibles):
            source = {"dicte": "dicté", "ecrit": "écrit"}.get(e.get("source", ""), "conversation")
            if e.get("modifie_le"):
                source += " ✎"
            self.table.setItem(i, 0, _case(aria_core.date_lisible(e["date"])))
            self.table.setItem(i, 1, _case(source, JAUNE if source.startswith(("dicté", "écrit")) else GRIS,
                                           f"modifié le {aria_core.date_lisible(e['modifie_le'])}"
                                           if e.get("modifie_le") else None))
            self.table.setItem(i, 2, _case(e.get("resume", ""), None, e.get("resume", "")))
            if e is garder:
                ligne_gardee = i
        self.table.resizeColumnToContents(0)
        self.table.resizeColumnToContents(1)
        if ligne_gardee >= 0:
            self.table.selectRow(ligne_gardee)
        else:
            self.table.clearSelection()
        self.table.blockSignals(False)
        self.choisir()                       # l'éditeur suit toujours la ligne choisie
        self.resume.setText(f"{len(tous)} souvenir(s)" + (f", {len(visibles)} affiché(s)" if cible else "")
                            + f"  ·  {aria_core.FICHIER_JOURNAL}")

    def choisir(self) -> None:
        lignes = self.table.selectionModel().selectedRows()
        if not lignes:
            self.courant = None
            self._edition_active(False)
            return
        e = self.visibles[lignes[0].row()]
        self.courant = e
        self.titre_edition.setText(f"Souvenir du {aria_core.date_lisible(e['date'])}")
        self.texte.blockSignals(True)
        self.texte.setPlainText(e.get("resume", ""))
        self.texte.blockSignals(False)
        self._edition_active(True)

    def _edition_active(self, oui: bool, nouveau: bool = False) -> None:
        self.texte.setEnabled(oui)
        self.enregistrer.setEnabled(False)
        self.annuler.setEnabled(False)
        self.supprimer.setEnabled(oui and not nouveau)
        if not oui:
            self.texte.blockSignals(True)
            self.texte.clear()
            self.texte.blockSignals(False)
            self.titre_edition.setText("Choisis un souvenir à gauche, ou « + Nouveau souvenir ».")

    def _modifie(self) -> None:
        texte = self.texte.toPlainText().strip()
        avant = self.courant.get("resume", "") if self.courant else ""
        self.enregistrer.setEnabled(bool(texte) and texte != avant)
        self.annuler.setEnabled(self.courant is not None and texte != avant)

    # -- les changements --------------------------------------------------------
    def nouveau(self) -> None:
        self.table.clearSelection()
        self.courant = None
        self._edition_active(True, nouveau=True)
        self.titre_edition.setText("Nouveau souvenir")
        self.texte.setFocus()

    def _enregistrer_journal(self, entree_a_indexer: dict | None) -> None:
        journal = self.souvenirs()
        aria_core.sauver_journal(journal)
        memoire = getattr(self.moteur, "memoire_longue", None)
        if memoire is None:
            return

        def fil():
            try:
                if entree_a_indexer is not None:
                    memoire.ajouter(entree_a_indexer, journal)   # calcule son vecteur (Ollama)
                else:
                    memoire._sauver_cache(journal)               # retire les vecteurs devenus inutiles
            except Exception:
                pass
        threading.Thread(target=fil, daemon=True).start()

    def sauver(self) -> None:
        texte = " ".join(self.texte.toPlainText().split())
        if not texte:
            return
        journal = self.souvenirs()
        if self.courant is None:
            entree = {"date": datetime.now().isoformat(timespec="minutes"), "resume": texte, "source": "ecrit"}
            journal.append(entree)
            self._enregistrer_journal(entree)
            self.journal_discussion(f"📓 Nouveau souvenir : {texte}")
        else:
            if not any(e is self.courant for e in journal):
                QMessageBox.warning(self, "Souvenirs", "Ce souvenir n'existe plus (ARIA l'a oublié entre-temps).")
                self.afficher()
                return
            entree = self.courant
            entree["resume"] = texte
            entree["modifie_le"] = datetime.now().isoformat(timespec="minutes")
            self._enregistrer_journal(entree)
            self.journal_discussion(f"📓 Souvenir corrigé : {texte}")
        self.filtre.clear()
        self.afficher(garder=entree)
        self.choisir()

    def effacer(self) -> None:
        e = self.courant
        if e is None:
            return
        apercu = e.get("resume", "")
        apercu = apercu if len(apercu) < 220 else apercu[:220] + "…"
        if QMessageBox.question(self, "Supprimer ce souvenir ?",
                                f"J'oublie ce souvenir du {aria_core.date_lisible(e['date'])} ?\n\n« {apercu} »",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        journal = self.souvenirs()
        for i, x in enumerate(journal):
            if x is e:
                del journal[i]
                break
        self._enregistrer_journal(None)
        self.journal_discussion(f"📓 Souvenir oublié : {apercu}")
        self.courant = None
        self.afficher()
        self._edition_active(False)


# --------------------------------------------------------------------------- Curiosité

class DialogueCuriosite(QDialog):
    """Sa curiosité : quand elle explore, sur quels sujets, et ce qu'elle a appris."""

    def __init__(self, parent, moteur, journal=None):
        super().__init__(parent)
        import aria_curiosite
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QCheckBox, QFormLayout, QSpinBox
        self.ac = aria_curiosite
        self.moteur = moteur
        self.journal_discussion = journal or (lambda _t: None)
        self.setWindowTitle("🔭 Curiosité : ce qu'ARIA apprend toute seule")
        self.setStyleSheet(STYLE_PARAMETRES)
        self.resize(1100, 680)
        r = moteur.curiosite.reglages()

        self.active = QCheckBox("Elle va se renseigner toute seule quand tu ne lui parles pas")
        self.active.setChecked(r["active"])
        def nombre(mini, maxi, valeur, suffixe):
            s = QSpinBox()
            s.setRange(mini, maxi)
            s.setValue(int(valeur))
            s.setSuffix(suffixe)
            return s
        self.par_jour = nombre(1, 12, r["par_jour"], " découverte(s) par jour au plus")
        self.inactivite = nombre(2, 240, r["inactivite_minutes"], " min sans que tu lui parles")
        self.debut = nombre(0, 23, r["heure_debut"], " h")
        self.fin = nombre(1, 24, r["heure_fin"], " h")
        self.batterie = nombre(0, 100, r["batterie_min"], " % (sur batterie)")
        heures = QHBoxLayout()
        heures.addWidget(QLabel("de"))
        heures.addWidget(self.debut)
        heures.addWidget(QLabel("à"))
        heures.addWidget(self.fin)
        heures.addStretch()
        self.themes = QPlainTextEdit("\n".join(r["themes"]))
        self.themes.setPlaceholderText("Un sujet par ligne, par exemple : développement de jeux avec raylib")
        self.themes.setFixedHeight(90)
        form = QFormLayout()
        form.addRow("", self.active)
        form.addRow("Combien", self.par_jour)
        form.addRow("Quand", self.inactivite)
        form.addRow("Heures", heures)
        form.addRow("Batterie minimum", self.batterie)
        form.addRow("Tes centres\nd'intérêt", self.themes)
        enregistrer = QPushButton("Enregistrer les réglages", objectName="principal")
        explorer = QPushButton("🔭 Explorer maintenant")
        enregistrer.clicked.connect(self.enregistrer)
        explorer.clicked.connect(self.explorer)
        boutons = QHBoxLayout()
        boutons.addWidget(enregistrer)
        boutons.addWidget(explorer)
        boutons.addStretch()
        self.statut = QLabel(objectName="resume")
        explication = QLabel("Elle choisit un de tes centres d'intérêt ou un de ses souvenirs, cherche sur le web, "
                             "lit une page et note ce qu'elle a appris. Elle t'en parle à ta prochaine discussion. "
                             "Lecture seule ; chaque page est notée dans le journal du web (🌐 Web).")
        explication.setObjectName("aide")
        explication.setWordWrap(True)

        self.table = _tableau(["Quand", "Sujet", "Ce qu'elle a appris", "Source"])
        self.table.setWordWrap(True)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.doubleClicked.connect(self.ouvrir)
        oublier = QPushButton("Oublier cette découverte…", objectName="danger")
        oublier.clicked.connect(self.oublier)
        bas = QHBoxLayout()
        bas.addWidget(QLabel("Double-clic : ouvrir la source", objectName="aide"))
        bas.addStretch()
        bas.addWidget(oublier)

        boite = QVBoxLayout(self)
        boite.addLayout(form)
        boite.addLayout(boutons)
        boite.addWidget(self.statut)
        boite.addWidget(explication)
        boite.addWidget(self.table, 1)
        boite.addLayout(bas)
        self.afficher()
        self.minuterie = QTimer(self, timeout=self.maj_statut)
        self.minuterie.start(2000)
        self.maj_statut()

    def afficher(self) -> None:
        self.liste = list(reversed(self.ac.decouvertes()))
        self.table.setRowCount(len(self.liste))
        for i, d in enumerate(self.liste):
            self.table.setItem(i, 0, _case(aria_core.date_lisible(d["date"])[:5] + " " + d["date"][11:16]))
            self.table.setItem(i, 1, _case(d["question"], CYAN, f"{d.get('origine', '')} : {d.get('sujet', '')}"))
            self.table.setItem(i, 2, _case(d["decouverte"], None, d["decouverte"]))
            self.table.setItem(i, 3, _case(d.get("source_titre") or d["source_url"], GRIS, d["source_url"]))
        self.table.resizeColumnToContents(0)
        self.table.setColumnWidth(1, 220)
        self.table.setColumnWidth(3, 200)
        self.table.resizeRowsToContents()
        for i in range(self.table.rowCount()):             # texte complet dans l'infobulle
            self.table.setRowHeight(i, min(self.table.rowHeight(i), 84))

    def maj_statut(self) -> None:
        c = self.moteur.curiosite
        if c.en_cours:
            texte = "🔭 En ce moment : " + (c.etape or "elle explore…")
        else:
            capteurs = getattr(self.parent(), "derniers_capteurs", None) or aria_core.lire_capteurs()
            raison = c.pourquoi_pas(capteurs, time.time() - self.moteur.derniere_activite)
            texte = "Prête à explorer au prochain moment calme." if raison is None else f"En attente : {raison}."
        nombre = len(self.ac.decouvertes())
        if self.table.rowCount() != nombre:
            self.afficher()
        self.statut.setText(f"{texte}   ·   {nombre} découverte(s) gardée(s)")

    def enregistrer(self) -> None:
        themes = [t.strip() for t in self.themes.toPlainText().splitlines() if t.strip()]
        self.ac.regler(active=self.active.isChecked(), par_jour=self.par_jour.value(),
                       inactivite_minutes=self.inactivite.value(), heure_debut=self.debut.value(),
                       heure_fin=max(self.fin.value(), self.debut.value() + 1),
                       batterie_min=self.batterie.value(), themes=themes)
        self.journal_discussion("🔭 Réglages de curiosité enregistrés.")
        self.maj_statut()

    def explorer(self) -> None:
        m = self.moteur
        if not getattr(m, "web_actif", True) or not getattr(m, "cerveau_pret", False):
            QMessageBox.information(self, "Curiosité", "Il faut le web et son module de réflexion (Ollama).")
            return
        if not m.curiosite.lancer(m.journal, m.memoire.get("utilisateur") or "opérateur", m.prechauffer):
            QMessageBox.information(self, "Curiosité", "Elle est déjà en train d'explorer.")
            return
        self.journal_discussion("🔭 Elle part explorer (une ou deux minutes).")
        self.maj_statut()

    def ouvrir(self, index) -> None:
        url = self.liste[index.row()].get("source_url", "")
        if url.startswith(("http://", "https://")):
            QDesktopServices.openUrl(QUrl(url))

    def oublier(self) -> None:
        lignes = self.table.selectionModel().selectedRows()
        if not lignes:
            return
        d = self.liste[lignes[0].row()]
        if QMessageBox.question(self, "Oublier ?", f"J'oublie la découverte « {d['question']} » ?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        toutes = self.ac.decouvertes()
        for i, x in enumerate(toutes):
            if x.get("date") == d.get("date") and x.get("question") == d.get("question"):
                self.ac.oublier(i)
                break
        self.afficher()


def html_onglet_curiosite(moteur, capteurs: dict | None) -> str:
    """Le petit onglet CURIOSITÉ de la colonne de droite : ce qu'elle fait, ses 3 dernières découvertes."""
    import html as h
    import time as t
    import aria_curiosite
    c = moteur.curiosite
    if c.en_cours:
        etat = f'<span style="color:{JAUNE}">🔭 {h.escape(c.etape or "elle explore…")}</span>'
    elif capteurs is not None:
        raison = c.pourquoi_pas(capteurs, t.time() - moteur.derniere_activite)
        etat = (f'<span style="color:{VERT}">prête au prochain moment calme</span>' if raison is None
                else f'<span style="color:{GRIS}">{h.escape(raison)}</span>')
    else:
        etat = ""
    morceaux = [etat]
    liste = aria_curiosite.decouvertes()[-3:]
    if not liste:
        morceaux.append(f'<span style="color:{GRIS}">Rien encore. « va explorer » pour essayer.</span>')
    for d in reversed(liste):
        texte = d["decouverte"] if len(d["decouverte"]) < 230 else d["decouverte"][:230] + "…"
        morceaux.append(f'<span style="color:{GRIS}">{d["date"][8:10]}/{d["date"][5:7]} {d["date"][11:16]}</span> '
                        f'<span style="color:{CYAN}">{h.escape(d["question"])}</span><br>{h.escape(texte)} '
                        f'<a href="{h.escape(d["source_url"])}" style="color:{GRIS}">source</a>')
    return "<br><br>".join(m for m in morceaux if m)


# --------------------------------------------------------------------------- Ma fiche

class DialogueFiche(QDialog):
    """🪪 Ce qu'ARIA sait de sûr sur toi : une ligne par fait, toujours donnée au modèle."""

    def __init__(self, parent, moteur, journal=None):
        super().__init__(parent)
        import aria_fiche
        self.af = aria_fiche
        self.moteur = moteur
        self.journal_discussion = journal or (lambda _t: None)
        self.setWindowTitle("🪪 Ma fiche : ce qu'ARIA sait de sûr sur toi")
        self.setStyleSheet(STYLE_PARAMETRES)
        self.resize(760, 520)
        titre = QLabel("Une ligne par fait, écrite par toi (« je » = toi).", objectName="titre_fenetre")
        aide = QLabel("Exemples : « Mon jeu vidéo s'appelle Mana World (Néon Rift était un ancien nom). » · "
                      "« J'habite à … » · « J'aime la synthwave. » · « Écho est le guide de mon jeu. »\n"
                      "Elle lit toujours cette fiche, et elle compte plus que ses souvenirs : si un souvenir dit autre "
                      "chose, c'est la fiche qui a raison. Écrire « X était un ancien nom » permet au 🧹 Ménage de "
                      f"corriger ses souvenirs. {aria_fiche.MAXI_LIGNES} lignes au plus, restons courts.")
        aide.setObjectName("aide")
        aide.setWordWrap(True)
        self.texte = QPlainTextEdit("\n".join(aria_fiche.charger()))
        self.texte.setPlaceholderText("Mon jeu vidéo s'appelle Mana World.\nJ'aime la musique synthwave.")
        self.texte.textChanged.connect(self._compter)
        self.compte = QLabel(objectName="resume")
        enregistrer = QPushButton("Enregistrer", objectName="principal")
        enregistrer.clicked.connect(self.enregistrer)
        fermer = QPushButton("Fermer")
        fermer.clicked.connect(self.close)
        boutons = QHBoxLayout()
        boutons.addWidget(enregistrer)
        boutons.addStretch()
        boutons.addWidget(fermer)
        boite = QVBoxLayout(self)
        boite.addWidget(titre)
        boite.addWidget(aide)
        boite.addWidget(self.texte, 1)
        boite.addWidget(self.compte)
        boite.addLayout(boutons)
        self._compter()

    def _lignes(self) -> list[str]:
        return [l for l in self.texte.toPlainText().splitlines() if l.strip()]

    def _compter(self) -> None:
        lignes = self._lignes()
        n = sum(len(l) for l in lignes)
        trop = len(lignes) > self.af.MAXI_LIGNES or n > self.af.MAXI_CARACTERES
        self.compte.setText(f"{len(lignes)} ligne(s), {n} / {self.af.MAXI_CARACTERES} caractères"
                            + ("  ·  trop long : la fin ne sera pas gardée" if trop else ""))

    def enregistrer(self) -> None:
        gardees = self.af.sauver(self._lignes())
        self.texte.setPlainText("\n".join(gardees))
        if hasattr(self.moteur, "prechauffer"):
            self.moteur.prechauffer()          # le prompt système a changé : elle le relit d'avance
        self.journal_discussion(f"🪪 Fiche enregistrée ({len(gardees)} ligne(s)).")


# --------------------------------------------------------------------------- Ménage de la mémoire

class DialogueMenage(QDialog):
    """🧹 Ses propositions pour ranger sa mémoire : tu coches, tu appliques (avec confirmation)."""

    def __init__(self, parent, moteur, journal=None):
        super().__init__(parent)
        import aria_menage_memoire
        from PySide6.QtCore import QTimer
        self.amm = aria_menage_memoire
        self.moteur = moteur
        self.journal_discussion = journal or (lambda _t: None)
        self.setWindowTitle("🧹 Ménage de la mémoire d'ARIA")
        self.setStyleSheet(STYLE_PARAMETRES)
        self.resize(1150, 620)
        self.liste: list[dict] = []
        self.affichees = None

        self.analyser_bouton = QPushButton("🔍 Relire tout le journal (1 à 3 min)")
        self.analyser_bouton.clicked.connect(lambda: self.analyser(True))
        rapide = QPushButton("Relecture rapide (sans le modèle)")
        rapide.clicked.connect(lambda: self.analyser(False))
        self.ancien = QLineEdit(placeholderText="ancien nom (Néon Rift)")
        self.nouveau_nom = QLineEdit(placeholderText="nouveau nom (Mana World)")
        remplacer = QPushButton("Remplacer partout…")
        remplacer.clicked.connect(self.remplacer)
        haut = QHBoxLayout()
        haut.addWidget(self.analyser_bouton)
        haut.addWidget(rapide)
        haut.addStretch()
        haut.addWidget(self.ancien)
        haut.addWidget(QLabel("→"))
        haut.addWidget(self.nouveau_nom)
        haut.addWidget(remplacer)

        self.table = _tableau(["", "Type", "Souvenir actuel", "Proposition (modifiable)", "Pourquoi"])
        self.table.setWordWrap(True)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.statut = QLabel(objectName="resume")
        aide = QLabel("Rien ne change tant que tu n'as pas cliqué « Appliquer ». Les propositions du modèle (en jaune) "
                      "sont décochées : vérifie-les. Double-clic sur une proposition pour la retoucher.")
        aide.setObjectName("aide")
        aide.setWordWrap(True)
        self.appliquer_bouton = QPushButton("Appliquer les propositions cochées…", objectName="principal")
        self.appliquer_bouton.clicked.connect(self.appliquer)
        bas = QHBoxLayout()
        bas.addWidget(self.statut, 1)
        bas.addWidget(self.appliquer_bouton)
        boite = QVBoxLayout(self)
        boite.addLayout(haut)
        boite.addWidget(aide)
        boite.addWidget(self.table, 1)
        boite.addLayout(bas)
        self.minuterie = QTimer(self, timeout=self.suivre)
        self.minuterie.start(700)
        self.suivre()

    def etat(self) -> dict:
        return getattr(self.moteur, "menage", {"en_cours": False, "etape": "", "suggestions": None})

    def suivre(self) -> None:
        e = self.etat()
        self.analyser_bouton.setEnabled(not e["en_cours"])
        if e["en_cours"]:
            self.statut.setText("⏳ " + (e.get("etape") or "je relis mon journal…"))
            return
        if e["suggestions"] is not self.affichees:
            self.affichees = e["suggestions"]
            self.afficher(list(e["suggestions"] or []))
        if e["suggestions"] is None:
            self.statut.setText("Pas encore de relecture : clique « Relire tout le journal ». "
                                "(Elle le fait aussi seule une fois par semaine.)")

    def analyser(self, avec_modele: bool) -> None:
        if hasattr(self.moteur, "lancer_menage"):
            self.moteur.lancer_menage(avec_modele=avec_modele, annoncer=False)
            self.suivre()

    def afficher(self, liste: list[dict]) -> None:
        self.liste = liste                   # gardée ici : Qt copierait un dict rangé dans une case
        self.table.setRowCount(len(liste))
        for i, s in enumerate(liste):
            coche = QTableWidgetItem()
            coche.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            coche.setCheckState(Qt.Unchecked if s.get("par_modele") else Qt.Checked)
            self.table.setItem(i, 0, coche)
            nom = self.amm.TYPES.get(s["type"], s["type"]) + (" · modèle" if s.get("par_modele") else "")
            couleur = JAUNE if s.get("par_modele") else {"vide": GRIS, "doublon": GRIS, "fiche": VERT}.get(s["type"], CYAN)
            self.table.setItem(i, 1, _case(nom, couleur))
            self.table.setItem(i, 2, _case(s["entree"].get("resume", ""), None, s["entree"].get("resume", "")))
            prop = QTableWidgetItem(s["nouveau"] if s["nouveau"] else "(l'oublier)")
            prop.setToolTip(prop.text())
            if not s["nouveau"]:
                prop.setFlags(prop.flags() & ~Qt.ItemIsEditable)
                prop.setForeground(QColor(ROUGE))
            self.table.setItem(i, 3, prop)
            self.table.setItem(i, 4, _case(s["raison"], GRIS, s["raison"]))
        self.table.resizeColumnToContents(0)
        self.table.resizeColumnToContents(1)
        self.table.resizeRowsToContents()
        self.statut.setText(f"{len(liste)} proposition(s)." if liste else "✔ Rien à ranger : le journal est propre.")
        self.appliquer_bouton.setEnabled(bool(liste))

    def choisies(self) -> list[dict]:
        sortie = []
        for i, s in enumerate(self.liste):
            if self.table.item(i, 0).checkState() != Qt.Checked:
                continue
            s = dict(s)                      # même « entree » (le souvenir du journal), texte retouché
            if s["nouveau"]:
                texte = " ".join(self.table.item(i, 3).text().split())
                if not texte:
                    continue
                s["nouveau"] = texte
            sortie.append(s)
        return sortie

    def remplacer(self) -> None:
        ancien, nouveau = self.ancien.text().strip(), self.nouveau_nom.text().strip()
        if not ancien or not nouveau:
            QMessageBox.information(self, "Remplacer", "Écris l'ancien nom et le nouveau.")
            return
        liste = self.amm.remplacements(self.moteur.journal, ancien, nouveau)
        if not liste:
            QMessageBox.information(self, "Remplacer", f"Aucun souvenir ne parle de « {ancien} ».")
            return
        self.afficher(liste)
        self.statut.setText(f"{len(liste)} souvenir(s) à renommer : vérifie, puis « Appliquer ».")

    def appliquer(self) -> None:
        choix = self.choisies()
        if not choix:
            QMessageBox.information(self, "Ménage", "Coche au moins une proposition.")
            return
        compte = {t: sum(1 for s in choix if s["type"] == t) for t in ("vide", "doublon", "corriger", "fiche")}
        texte = (f"J'applique ces {len(choix)} changement(s) ?\n\n"
                 f"• oublier : {compte['vide'] + compte['doublon']} souvenir(s)\n"
                 f"• corriger : {compte['corriger']} souvenir(s)\n"
                 f"• ajouter à ta fiche : {compte['fiche']} fait(s)")
        if QMessageBox.question(self, "Ménage de la mémoire", texte, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        bilan = self.moteur.appliquer_menage(choix)
        phrase = self.moteur.phrase_bilan_menage(bilan)
        self.journal_discussion("🧹 " + phrase)
        restantes = [s for s in self.liste if not any(c["entree"] is s["entree"] for c in choix)
                     and any(e is s["entree"] for e in self.moteur.journal)]
        self.affichees = self.etat().get("suggestions")
        self.afficher(restantes)
        self.statut.setText(phrase)
