#!/usr/bin/env python3
"""
ARIA — le lecteur d'e-mails (aucun affichage ici). LECTURE SEULE.

Les boîtes sont lues en IMAP, en mode « lecture seule » : ARIA ne marque rien comme lu,
ne déplace rien, n'efface rien et n'envoie rien.

    Gmail   : imap.gmail.com      + un « mot de passe d'application » Google
    iCloud  : imap.mail.me.com    + un « mot de passe pour app » Apple
    Proton  : Proton Mail Bridge  (127.0.0.1:1143) + le mot de passe donné par Bridge

Les comptes (adresse, serveur) sont dans ~/.config/cyberdeck/mail.json.
Les mots de passe sont dans le trousseau du système (KWallet, via secret-tool),
jamais dans le dépôt git. Pour ajouter un compte : python3 configurer_mail.py
"""

import email
import html
import imaplib
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import threading
import time
from datetime import datetime, timedelta
from email import policy
from email.utils import parseaddr
from html.parser import HTMLParser

from aria_core import DOSSIER_MEMOIRE, normaliser

FICHIER_COMPTES = DOSSIER_MEMOIRE / "mail.json"
FICHIER_SECRETS = DOSSIER_MEMOIRE / "mail_secrets.json"   # seulement si secret-tool est absent
SERVICE = "aria-cyberdeck-mail"

TYPES = {
    "gmail": {"nom": "Gmail", "serveur": "imap.gmail.com", "port": 993, "securite": "ssl",
              "aide": "Il faut un « mot de passe d'application » (16 lettres), pas ton mot de passe "
                      "Google habituel. La validation en 2 étapes doit être activée. Crée-le ici : "
                      "https://myaccount.google.com/apppasswords"},
    "icloud": {"nom": "iCloud", "serveur": "imap.mail.me.com", "port": 993, "securite": "ssl",
               "aide": "Il faut un « mot de passe pour app », pas ton mot de passe Apple. Crée-le sur "
                       "https://account.apple.com › Connexion et sécurité › Mots de passe pour app."},
    "proton": {"nom": "Proton", "serveur": "127.0.0.1", "port": 1143, "securite": "starttls",
               "verifier_certificat": False,
               "aide": "Proton n'ouvre pas l'IMAP directement : il faut Proton Mail Bridge (offre "
                       "payante), lancé sur le deck. Utilise l'adresse et le mot de passe AFFICHÉS "
                       "DANS BRIDGE (pas ton mot de passe Proton)."},
}


class ErreurMail(Exception):
    pass


# ---------------------------------------------------------------- comptes

def charger_comptes() -> list[dict]:
    try:
        return json.loads(FICHIER_COMPTES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def sauver_comptes(comptes: list[dict]) -> None:
    DOSSIER_MEMOIRE.mkdir(parents=True, exist_ok=True)
    FICHIER_COMPTES.write_text(json.dumps(comptes, indent=2, ensure_ascii=False), encoding="utf-8")


def _secrets_fichier() -> dict:
    try:
        return json.loads(FICHIER_SECRETS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def enregistrer_mot_de_passe(compte: dict, mot_de_passe: str) -> str:
    """Range le mot de passe ; renvoie où il a été rangé."""
    if shutil.which("secret-tool"):
        r = subprocess.run(["secret-tool", "store", f"--label=ARIA : {compte['nom']} ({compte['adresse']})",
                            "service", SERVICE, "compte", compte["adresse"]],
                           input=mot_de_passe, text=True, capture_output=True, timeout=60)
        if r.returncode == 0:
            return "le trousseau du système (KWallet)"
    secrets = _secrets_fichier()
    secrets[compte["adresse"]] = mot_de_passe
    DOSSIER_MEMOIRE.mkdir(parents=True, exist_ok=True)
    FICHIER_SECRETS.touch(mode=0o600, exist_ok=True)
    os.chmod(FICHIER_SECRETS, 0o600)          # lisible par toi seul
    FICHIER_SECRETS.write_text(json.dumps(secrets, indent=2), encoding="utf-8")
    return f"{FICHIER_SECRETS} (lisible par toi seul ; installe libsecret-tools pour utiliser KWallet)"


def mot_de_passe(compte: dict) -> str | None:
    if shutil.which("secret-tool"):
        try:
            r = subprocess.run(["secret-tool", "lookup", "service", SERVICE, "compte", compte["adresse"]],
                               capture_output=True, text=True, timeout=30)
            if r.returncode == 0 and r.stdout:
                return r.stdout.rstrip("\n")
        except (OSError, subprocess.SubprocessError):
            pass
    return _secrets_fichier().get(compte["adresse"])


def oublier_mot_de_passe(compte: dict) -> None:
    if shutil.which("secret-tool"):
        subprocess.run(["secret-tool", "clear", "service", SERVICE, "compte", compte["adresse"]],
                       capture_output=True, timeout=30)
    secrets = _secrets_fichier()
    if secrets.pop(compte["adresse"], None) is not None:
        FICHIER_SECRETS.write_text(json.dumps(secrets, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- IMAP

def connexion(compte: dict, mdp: str | None = None) -> imaplib.IMAP4:
    mdp = mdp or mot_de_passe(compte)
    if not mdp:
        raise ErreurMail(f"je n'ai pas le mot de passe de {compte['nom']} (relance configurer_mail.py)")
    contexte = ssl.create_default_context()
    if not compte.get("verifier_certificat", True):   # Proton Bridge : certificat maison, en local
        contexte.check_hostname = False
        contexte.verify_mode = ssl.CERT_NONE
    try:
        if compte.get("securite") == "starttls":
            imap = imaplib.IMAP4(compte["serveur"], compte["port"], timeout=20)
            imap.starttls(ssl_context=contexte)
        else:
            imap = imaplib.IMAP4_SSL(compte["serveur"], compte["port"], ssl_context=contexte, timeout=20)
    except (OSError, imaplib.IMAP4.error) as e:
        if compte.get("serveur") == "127.0.0.1":
            raise ErreurMail(f"{compte['nom']} : Proton Mail Bridge ne répond pas (est-il lancé ?)") from e
        raise ErreurMail(f"{compte['nom']} : serveur injoignable ({e})") from e
    identifiants = [compte.get("identifiant") or compte["adresse"]]
    if compte.get("type") == "icloud" and "@" in identifiants[0]:
        identifiants.append(identifiants[0].split("@")[0])   # iCloud accepte parfois seulement le nom
    for ident in identifiants:
        try:
            imap.login(ident, mdp)
            return imap
        except imaplib.IMAP4.error as e:
            erreur = e
    try:
        imap.logout()
    except (OSError, imaplib.IMAP4.error):
        pass
    raise ErreurMail(f"{compte['nom']} : connexion refusée ({erreur}). Le mot de passe d'application a "
                     "peut-être été supprimé ou changé : crées-en un nouveau et relance configurer_mail.py")


def _fermer(imap: imaplib.IMAP4) -> None:
    try:
        imap.logout()
    except (OSError, imaplib.IMAP4.error):
        pass


def _entete(texte: str) -> str:
    return re.sub(r"\s+", " ", str(texte or "")).strip()


def _resume_entete(compte: dict, uid: str, brut: bytes) -> dict:
    msg = email.message_from_bytes(brut, policy=policy.default)
    nom, adresse = parseaddr(str(msg.get("From", "")))
    try:
        date = msg["Date"].datetime if msg["Date"] else None
    except (AttributeError, TypeError, ValueError):
        date = None
    if date and date.tzinfo:
        date = date.astimezone().replace(tzinfo=None)
    return {"compte": compte["nom"], "adresse_compte": compte["adresse"], "uid": uid,
            "de": _entete(nom) or adresse or "inconnu", "adresse": adresse,
            "sujet": _entete(msg.get("Subject", "")) or "(sans sujet)", "date": date}


MOIS_IMAP = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def non_lus(compte: dict, maxi: int = 60) -> tuple[int, int, list[dict]]:
    """(nombre total de non-lus, non-lus des 7 derniers jours, les `maxi` plus récents).
    Ne marque rien comme lu."""
    imap = connexion(compte)
    try:
        imap.select("INBOX", readonly=True)
        _, donnees = imap.uid("search", None, "UNSEEN")
        uids = (donnees[0] or b"").split()
        il_y_a = datetime.now() - timedelta(days=7)
        depuis = f"{il_y_a.day}-{MOIS_IMAP[il_y_a.month - 1]}-{il_y_a.year}"
        try:
            _, donnees = imap.uid("search", None, "UNSEEN", "SINCE", depuis)
            semaine = len((donnees[0] or b"").split())
        except imaplib.IMAP4.error:
            semaine = len(uids)
        mails = []
        choisis = uids[-maxi:]
        if choisis:   # une seule requête pour tous les en-têtes (bien plus rapide)
            _, reponse = imap.uid("fetch", b",".join(choisis),
                                  "(UID BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
            for partie in reponse:
                if isinstance(partie, tuple):
                    trouve = re.search(rb"UID (\d+)", partie[0])
                    if trouve:
                        mails.append(_resume_entete(compte, trouve.group(1).decode(), partie[1]))
        return len(uids), semaine, mails
    except (OSError, imaplib.IMAP4.error) as e:
        raise ErreurMail(f"{compte['nom']} : {e}") from e
    finally:
        _fermer(imap)


class _EnTexte(HTMLParser):
    """HTML -> texte lisible (sans styles ni scripts)."""
    BLOCS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "table", "section"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.morceaux, self.cache = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "head"):
            self.cache += 1
        elif tag in self.BLOCS:
            self.morceaux.append("\n")

    def handle_endtag(self, tag):
        if tag in ("style", "script", "head"):
            self.cache = max(0, self.cache - 1)
        elif tag in self.BLOCS:
            self.morceaux.append("\n")

    def handle_data(self, data):
        if not self.cache:
            self.morceaux.append(data)


def html_en_texte(source: str) -> str:
    p = _EnTexte()
    try:
        p.feed(source)
    except Exception:
        return re.sub(r"<[^>]+>", " ", html.unescape(source))
    return "".join(p.morceaux)


def nettoyer(texte: str) -> str:
    """Enlève les citations d'anciens messages, les espaces en trop, les liens très longs."""
    lignes = []
    for ligne in texte.replace("\r", "").split("\n"):
        l = ligne.strip()
        if re.match(r"^(le .+ a écrit ?:|on .+ wrote:|-----+ ?(original|message d'origine))", l, re.I):
            break
        if l.startswith(">"):
            continue
        lignes.append(re.sub(r"https?://\S{60,}", "[lien]", re.sub(r"[ \t ‌]+", " ", l)))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lignes)).strip()


def lire(compte: dict, uid: str) -> dict:
    """Le mail complet (en-têtes + texte). Toujours sans le marquer comme lu (BODY.PEEK)."""
    imap = connexion(compte)
    try:
        imap.select("INBOX", readonly=True)
        _, reponse = imap.uid("fetch", uid, "(BODY.PEEK[])")
        brut = next((p[1] for p in reponse if isinstance(p, tuple)), None)
    except (OSError, imaplib.IMAP4.error) as e:
        raise ErreurMail(f"{compte['nom']} : {e}") from e
    finally:
        _fermer(imap)
    if not brut:
        raise ErreurMail("ce mail n'existe plus (déplacé ou effacé ?)")
    msg = email.message_from_bytes(brut, policy=policy.default)
    resume = _resume_entete(compte, uid, brut)
    corps = msg.get_body(preferencelist=("plain", "html"))
    texte = ""
    if corps is not None:
        try:
            texte = corps.get_content()
        except (LookupError, ValueError):
            texte = (corps.get_payload(decode=True) or b"").decode("utf-8", "replace")
        if corps.get_content_type() == "text/html":
            texte = html_en_texte(texte)
    pieces = [p.get_filename() for p in msg.iter_attachments() if p.get_filename()]
    return dict(resume, texte=nettoyer(texte), pieces_jointes=pieces)


def compte_par_adresse(adresse: str) -> dict | None:
    return next((c for c in charger_comptes() if c["adresse"] == adresse), None)


def tous_les_non_lus(comptes: list[dict] | None = None) -> tuple[list[dict], dict[str, int], list[str], dict[str, int]]:
    """Tous les comptes en parallèle -> (mails du plus récent au plus ancien, total par compte,
    erreurs, non-lus de la semaine par compte)."""
    comptes = charger_comptes() if comptes is None else comptes
    mails, totaux, erreurs, semaine = [], {}, [], {}
    verrou = threading.Lock()

    def un(compte):
        try:
            total, recents, liste = non_lus(compte)
            with verrou:
                totaux[compte["nom"]] = total
                semaine[compte["nom"]] = recents
                mails.extend(liste)
        except (ErreurMail, socket.timeout, OSError) as e:
            with verrou:
                erreurs.append(str(e))

    fils = [threading.Thread(target=un, args=(c,), daemon=True) for c in comptes if c.get("actif", True)]
    for f in fils:
        f.start()
    for f in fils:
        f.join(40)
    mails.sort(key=lambda m: m["date"] or datetime.min, reverse=True)
    return mails, totaux, erreurs, semaine


# ---------------------------------------------------------------- la veille

# Catégories surveillées au sujet du mail (et à l'expéditeur), mots normalisés.
CATEGORIES_MAIL = {
    "securite": {
        "nom": "alertes de sécurité",
        "annonce": "une alerte de sécurité",
        "mots": ("security alert", "alerte de securite", "alerte securite", "nouvel appareil", "new device",
                 "trusted device", "appareil de confiance", "nouvelle connexion", "new sign in", "new login",
                 "sign in attempt", "tentative de connexion", "connexion inhabituelle", "connexion suspecte",
                 "activite inhabituelle", "activite suspecte", "unusual activity", "suspicious activity",
                 "mot de passe modifie", "mot de passe a ete modifie", "password changed", "password was changed",
                 "reinitialisation du mot de passe", "reinitialiser votre mot de passe", "password reset",
                 "compte bloque", "compte suspendu", "account locked", "account suspended", "acces a votre compte",
                 "double authentification", "two factor", "2fa"),
        "exclus": (),
    },
    "livraisons": {
        "nom": "livraisons et achats",
        "annonce": "un mail de livraison ou d'achat",
        "mots": ("votre commande", "commande confirmee", "confirmation de commande", "commande n", "commande no",
                 "order confirmation", "your order", "order shipped", "a ete expedie", "a ete expediee",
                 "expedie", "expediee", "en cours de livraison", "en cours d acheminement", "livraison prevue",
                 "sera livre", "a ete livre", "a ete livree", "livre aujourd hui", "votre colis", "colis",
                 "numero de suivi", "suivi de votre", "shipped", "out for delivery", "delivered", "point relais",
                 "a retirer", "disponible en relais", "colissimo", "chronopost", "mondial relay", "relais colis",
                 "ups", "dhl", "dpd", "gls", "recu de paiement", "votre recu", "receipt", "facture", "invoice",
                 "merci pour votre achat", "merci pour votre commande", "paiement confirme", "paiement accepte"),
        "exclus": ("livraison gratuite", "livraison offerte", "frais de port offerts", "code promo", "promo",
                   "soldes", "black friday", "cyber monday", "dans votre panier", "votre panier", "reduction",
                   "jusqu a", "offre speciale", "derniere chance", "nouveautes", "nouveaute"),
    },
}


def categorie_du_mail(mail: dict, categorie: str) -> bool:
    regles = CATEGORIES_MAIL.get(categorie)
    if not regles:
        return False
    texte = " " + normaliser(f"{mail.get('sujet', '')} {mail.get('de', '')} {mail.get('adresse', '')}") + " "
    if any(f" {m} " in texte for m in regles["exclus"]):
        return False
    return any(f" {m} " in texte for m in regles["mots"])


class VeilleMail:
    """Regarde les boîtes toutes les N minutes (dans un fil, sans rien bloquer)
    et prépare les annonces des nouveaux mails."""

    def __init__(self, reglages: dict | None = None):
        r = reglages or {}
        self.active = r.get("actif", True)
        self.intervalle = max(1, r.get("verifier_minutes", 5)) * 60
        self.annoncer = r.get("annoncer", True)
        self.derniere = 0.0
        self.en_cours = False
        self.vus: set[tuple[str, str]] | None = None   # None : pas encore regardé
        self.total = 0
        self._annonces: list[str] = []
        self._alertes_suivis: list[str] = []
        self.suivis: list[str] = []   # expéditeurs suivis (« préviens-moi des mails de LinkedIn »)
        self.verrou = threading.Lock()

    def verifier_si_besoin(self) -> None:
        if (not self.active or self.en_cours or time.time() - self.derniere < self.intervalle
                or not FICHIER_COMPTES.exists()):
            return
        self.en_cours, self.derniere = True, time.time()
        threading.Thread(target=self._verifier, daemon=True).start()

    def _verifier(self) -> None:
        try:
            mails, totaux, erreurs, semaine = tous_les_non_lus()
            if erreurs and not totaux:
                return   # pas d'internet, ou aucun compte joignable : on réessaiera plus tard
            cles = {(m["adresse_compte"], m["uid"]) for m in mails}
            with self.verrou:
                premier = self.vus is None
                nouveaux = [] if premier else [m for m in mails if (m["adresse_compte"], m["uid"]) not in self.vus]
                self.vus = cles | (self.vus or set())
                self.total = sum(semaine.values())   # on compte les non-lus de la semaine
                for m in nouveaux:   # expéditeurs suivis : prévenu même si les annonces sont coupées
                    qui = self.suivi_correspondant(m)
                    if qui:
                        self._alertes_suivis.append(f"Nouveau mail de {m['de']} : « {m['sujet']} ».")
                if not self.annoncer:
                    return
                if premier and self.total:
                    self._annonces.append(f"Tu as {self.total} mail{'s' if self.total > 1 else ''} non "
                                          f"lu{'s' if self.total > 1 else ''} cette semaine. "
                                          "Dis « mes mails » pour les voir.")
                for m in nouveaux[:3]:
                    self._annonces.append(f"Nouveau mail de {m['de']} : « {m['sujet']} ».")
                if len(nouveaux) > 3:
                    self._annonces.append(f"Et {len(nouveaux) - 3} autres nouveaux mails.")
        finally:
            self.en_cours = False

    def suivi_correspondant(self, mail: dict) -> str | None:
        """Le suivi qui concerne ce mail : un expéditeur (« linkedin ») ou une catégorie (« categorie:securite »)."""
        texte = normaliser(f"{mail.get('de', '')} {mail.get('adresse', '')}")
        for s in self.suivis:
            if s.startswith("categorie:"):
                if categorie_du_mail(mail, s.split(":", 1)[1]):
                    return s
            elif s and s in texte:
                return s
        return None

    def alertes_suivis(self) -> list[str]:
        with self.verrou:
            sortie, self._alertes_suivis = self._alertes_suivis, []
        return sortie

    def annonces(self) -> list[str]:
        with self.verrou:
            sortie, self._annonces = self._annonces, []
        return sortie

    def marquer_vus(self, mails: list[dict]) -> None:
        """Après « mes mails » : inutile d'annoncer ensuite ceux qu'on vient de voir.
        On jette aussi les annonces déjà prêtes (« Tu as N mails non lus… », « Nouveau mail de… ») :
        la liste vient de s'afficher, les répéter ferait doublon."""
        with self.verrou:
            self.vus = (self.vus or set()) | {(m["adresse_compte"], m["uid"]) for m in mails}
            self._annonces = []
            self._alertes_suivis = []

    def points(self, _c: dict) -> list[dict]:
        if self.active and self.total:
            return [{"cle": "mail", "niveau": "info",
                     "titre": f"{self.total} mail{'s' if self.total > 1 else ''} non lu{'s' if self.total > 1 else ''} (7 jours)",
                     "conseil": "« mes mails » pour les voir."}]
        return []
