#!/usr/bin/env python3
"""
ARIA — le lecteur d'e-mails (aucun affichage ici).

Les boîtes sont lues en IMAP, en mode « lecture seule » : lire un mail ne le marque pas comme lu.
Deux seules écritures existent, et ARIA ne les fait qu'après ta confirmation (voir « ranger ») :
  - marquer des mails comme lus ;
  - les mettre à la CORBEILLE (récupérables depuis ta messagerie, jamais effacés définitivement).
ARIA n'envoie jamais de mail.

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
    if compte.get("type") == "icloud":
        lever_pause_icloud()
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
    """Trousseau par défaut, puis KWallet même s'il n'est plus le trousseau par défaut, puis le fichier 600."""
    import aria_secrets
    return (aria_secrets.chercher({"service": SERVICE, "compte": compte["adresse"]})
            or _secrets_fichier().get(compte["adresse"]))


def oublier_mot_de_passe(compte: dict) -> None:
    if shutil.which("secret-tool"):
        subprocess.run(["secret-tool", "clear", "service", SERVICE, "compte", compte["adresse"]],
                       capture_output=True, timeout=30)
    secrets = _secrets_fichier()
    if secrets.pop(compte["adresse"], None) is not None:
        FICHIER_SECRETS.write_text(json.dumps(secrets, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- IMAP

# ---------------------------------------------------------------- pause de sécurité iCloud
# Quand Apple refuse le mot de passe pour app (supprimé, révoqué…), ARIA arrête de réessayer
# pendant 24 h : des dizaines d'échecs d'affilée font bloquer le compte Apple.

FICHIER_PAUSE_ICLOUD = DOSSIER_MEMOIRE / "icloud_pause.json"
DUREE_PAUSE_ICLOUD = 24 * 3600


def pause_icloud() -> float:
    """Secondes restantes de pause iCloud (0 = pas de pause)."""
    try:
        fin = json.loads(FICHIER_PAUSE_ICLOUD.read_text(encoding="utf-8"))["jusqua"]
    except (OSError, ValueError, KeyError, TypeError):
        return 0
    return max(0.0, fin - datetime.now().timestamp())


def mettre_icloud_en_pause() -> None:
    DOSSIER_MEMOIRE.mkdir(parents=True, exist_ok=True)
    FICHIER_PAUSE_ICLOUD.write_text(json.dumps(
        {"jusqua": datetime.now().timestamp() + DUREE_PAUSE_ICLOUD}), encoding="utf-8")


def lever_pause_icloud() -> None:
    try:
        FICHIER_PAUSE_ICLOUD.unlink()
    except OSError:
        pass


def message_pause_icloud() -> str:
    fin = datetime.now() + timedelta(seconds=pause_icloud())
    return ("iCloud : en pause jusqu'à " + fin.strftime("%H:%M") + (" demain" if fin.date() != datetime.now().date()
            else "") + ", car Apple a refusé le mot de passe pour app (je ne réessaie pas pour ne pas faire "
            "bloquer ton compte). Crée un nouveau mot de passe pour app et relance configurer_mail.py")


def connexion(compte: dict, mdp: str | None = None) -> imaplib.IMAP4:
    en_fond = mdp is None            # mot de passe rangé (ARIA) et pas un test de configurer_mail.py
    icloud = compte.get("type") == "icloud"
    if en_fond and icloud and pause_icloud():
        raise ErreurMail(message_pause_icloud())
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
    if en_fond and icloud:
        mettre_icloud_en_pause()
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
    _, repondre = parseaddr(str(msg.get("Reply-To", "")))
    mail = {"compte": compte["nom"], "adresse_compte": compte["adresse"], "uid": uid,
            "de": _entete(nom) or adresse or "inconnu", "adresse": adresse,
            "sujet": _entete(msg.get("Subject", "")) or "(sans sujet)", "date": date,
            "repondre_a": repondre}
    mail["soupcons"] = soupcons(mail)
    return mail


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
                                  "(UID BODY.PEEK[HEADER.FIELDS (FROM REPLY-TO SUBJECT DATE)])")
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
        self.liens: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            lien = dict(attrs).get("href") or ""
            if lien.startswith("http"):
                self.liens.append(lien)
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


def html_en_texte(source: str, liens: list | None = None) -> str:
    """HTML -> texte. Si `liens` est une liste, on y ajoute les adresses des liens (href)."""
    p = _EnTexte()
    try:
        p.feed(source)
    except Exception:
        if liens is not None:
            liens.extend(re.findall(r'href=["\'](https?://[^"\']+)', source, re.I))
        return re.sub(r"<[^>]+>", " ", html.unescape(source))
    if liens is not None:
        liens.extend(p.liens)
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
    texte, liens = "", []
    if corps is not None:
        try:
            texte = corps.get_content()
        except (LookupError, ValueError):
            texte = (corps.get_payload(decode=True) or b"").decode("utf-8", "replace")
        if corps.get_content_type() == "text/html":
            texte = html_en_texte(texte, liens)
        else:
            liens = re.findall(r"https?://[^\s<>\"')\]]+", texte)
    pieces = [p.get_filename() for p in msg.iter_attachments() if p.get_filename()]
    complet = dict(resume, texte=nettoyer(texte), pieces_jointes=pieces, liens=liens)
    complet["soupcons"] = soupcons(complet, liens, pieces)
    return complet


# ---------------------------------------------------------------- les arnaques

# Marques souvent imitées -> leurs vrais domaines (un sous-domaine compte aussi : mail.paypal.fr).
MARQUES = {
    "paypal": ("paypal.com", "paypal.fr", "paypal.de", "paypal-communication.com"),
    "amazon": ("amazon.fr", "amazon.com", "amazon.de", "amazon.co.uk", "amazonses.com", "marketplace.amazon.fr"),
    "apple": ("apple.com", "icloud.com", "me.com", "mac.com", "itunes.com"),
    "icloud": ("apple.com", "icloud.com", "me.com"),
    "google": ("google.com", "gmail.com", "youtube.com", "googlemail.com"),
    "gmail": ("google.com", "gmail.com"),
    "microsoft": ("microsoft.com", "outlook.com", "live.com", "hotmail.com", "office.com", "office365.com"),
    "outlook": ("microsoft.com", "outlook.com", "live.com", "hotmail.com"),
    "netflix": ("netflix.com",),
    "spotify": ("spotify.com",),
    "facebook": ("facebook.com", "facebookmail.com", "meta.com"),
    "instagram": ("instagram.com", "facebookmail.com", "mail.instagram.com"),
    "whatsapp": ("whatsapp.com",),
    "anthropic": ("anthropic.com", "claude.ai", "claude.com"),
    "ameli": ("ameli.fr", "assurance-maladie.fr"),
    "assurance maladie": ("ameli.fr", "assurance-maladie.fr"),
    "impots": ("impots.gouv.fr", "dgfip.finances.gouv.fr"),
    "dgfip": ("impots.gouv.fr", "dgfip.finances.gouv.fr"),
    "antai": ("antai.gouv.fr",),
    "caf": ("caf.fr",),
    "france travail": ("francetravail.fr", "pole-emploi.fr", "francetravail.org"),
    "pole emploi": ("francetravail.fr", "pole-emploi.fr"),
    "mon espace sante": ("monespacesante.fr", "ameli.fr"),
    "la poste": ("laposte.fr", "laposte.net", "lapostemobile.fr"),
    "colissimo": ("laposte.fr", "colissimo.fr", "colissimo.com"),
    "chronopost": ("chronopost.fr", "chronopost.com"),
    "mondial relay": ("mondialrelay.fr", "mondialrelay.com"),
    "dhl": ("dhl.com", "dhl.fr", "dhl.de"),
    "ups": ("ups.com",),
    "fedex": ("fedex.com",),
    "orange": ("orange.fr", "orange.com", "orange-business.com"),
    "sfr": ("sfr.fr", "sfr.com"),
    "free": ("free.fr", "free-mobile.fr", "freebox.fr"),
    "bouygues": ("bouyguestelecom.fr", "bouygues-telecom.fr"),
    "edf": ("edf.fr", "edf.com"),
    "engie": ("engie.fr", "engie.com"),
    "credit agricole": ("credit-agricole.fr", "ca-paris.fr", "credit-agricole.com"),
    "societe generale": ("societegenerale.fr", "socgen.com"),
    "bnp": ("bnpparibas.com", "bnpparibas.fr", "mabanque.bnpparibas"),
    "lcl": ("lcl.fr", "lcl.com"),
    "caisse d epargne": ("caisse-epargne.fr",),
    "banque postale": ("labanquepostale.fr",),
    "credit mutuel": ("creditmutuel.fr", "cic.fr"),
    "boursorama": ("boursorama.com", "boursorama.fr"),
    "revolut": ("revolut.com",),
    "steam": ("steampowered.com", "steamcommunity.com", "valvesoftware.com"),
    "linkedin": ("linkedin.com",),
    "vinted": ("vinted.fr", "vinted.com"),
    "leboncoin": ("leboncoin.fr",),
}

# Mots d'urgence et d'appât typiques d'un hameçonnage (normalisés, sans accents).
APPATS = ("urgent", "action requise", "action immediate", "derniere relance", "dernier avis", "dernier rappel",
          "compte suspendu", "compte bloque", "compte desactive", "compte sera supprime", "compte sera ferme",
          "suspendu", "bloque", "verifiez votre compte", "verifier votre compte", "confirmez votre identite",
          "mettre a jour vos informations", "mise a jour de vos informations", "informations de paiement",
          "paiement refuse", "paiement echoue", "echec de paiement", "carte expiree", "moyen de paiement",
          "remboursement", "vous avez droit", "vous etes eligible", "amende", "avis de contravention",
          "infraction", "majoration", "colis en attente", "colis bloque", "frais de livraison", "frais de douane",
          "livraison echouee", "reprogrammer la livraison", "vous avez gagne", "felicitations", "gagnant",
          "cadeau", "recompense", "carte cadeau", "bitcoin", "crypto", "heritage", "votre abonnement a expire",
          "abonnement expire", "renouveler", "sous 24h", "sous 24 heures", "sous 48h", "dans les 24 heures",
          "immediatement", "account suspended", "verify your account", "payment failed", "unusual activity",
          "update your information", "you have won", "claim your")

# Pièces jointes qui ne doivent jamais arriver par mail.
EXECUTABLES = (".exe", ".scr", ".bat", ".cmd", ".js", ".vbs", ".jar", ".msi", ".ps1", ".lnk", ".hta")
EXTENSIONS_DANGEREUSES = (".exe", ".scr", ".bat", ".cmd", ".js", ".vbs", ".jar", ".msi", ".ps1", ".iso",
                          ".img", ".lnk", ".hta", ".html", ".htm", ".zip", ".rar", ".7z", ".docm", ".xlsm")


def domaine(adresse: str) -> str:
    """« Jean <jean@Mail.Exemple.fr> » ou une URL -> « mail.exemple.fr »."""
    a = (adresse or "").strip().lower()
    if "://" in a:
        a = a.split("://", 1)[1].split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
        a = a.rsplit("@", 1)[-1].split(":", 1)[0]
    else:
        a = a.rsplit("@", 1)[-1]
    return a.strip(".>")


def _du_domaine(dom: str, vrais) -> bool:
    return any(dom == v or dom.endswith("." + v) for v in vrais)


def _racine(dom: str) -> str:
    """mail.news.exemple.co.uk -> exemple.co.uk (approximatif, suffisant ici)."""
    morceaux = dom.split(".")
    if len(morceaux) >= 3 and morceaux[-2] in ("co", "com", "gouv", "org", "net", "ac"):
        return ".".join(morceaux[-3:])
    return ".".join(morceaux[-2:])


def _marque_citee(texte: str) -> str | None:
    t = " " + normaliser(texte) + " "
    for marque in sorted(MARQUES, key=len, reverse=True):
        if f" {marque} " in t:
            return marque
    return None


def soupcons(mail: dict, liens: list | None = None, pieces: list | None = None) -> list[str]:
    """Les raisons de se méfier de ce mail (liste vide : rien de louche).
    Deux raisons ou plus : il est marqué « suspect ». Ce n'est qu'un indice, jamais une certitude."""
    raisons: list[str] = []
    dom = domaine(mail.get("adresse", ""))
    nom, sujet = mail.get("de", ""), mail.get("sujet", "")
    if not dom:
        return raisons
    marque = _marque_citee(nom)
    if marque and not _du_domaine(dom, MARQUES[marque]):
        raisons.append(f"se présente comme « {marque} » mais écrit depuis {dom}")
        marque_usurpee = True
    else:
        marque_usurpee = False
    # Domaine qui ressemble à une marque sans l'être : paypal-securite.com, amaz0n.fr…
    if not marque_usurpee:
        nu = re.sub(r"[^a-z0-9]", "", dom.replace("0", "o").replace("1", "l"))
        for m, vrais in MARQUES.items():
            m_nu = m.replace(" ", "")
            if len(m_nu) >= 5 and m_nu in nu and not _du_domaine(dom, vrais):
                raisons.append(f"adresse qui imite {m} : {dom}")
                marque_usurpee = True
                break
    if re.search(r"(secur|verif|update|login|signin|compte|account|support|service-client)[a-z0-9]*[-.]", dom) \
            and not marque_usurpee and not any(_du_domaine(dom, v) for v in MARQUES.values()):
        raisons.append(f"adresse d'expéditeur douteuse ({dom})")
    # Adresse de réponse sur un autre domaine que l'expéditeur
    repondre = domaine(mail.get("repondre_a", ""))
    if repondre and _racine(repondre) != _racine(dom) and (marque or _marque_citee(sujet)):
        raisons.append(f"la réponse partirait vers un autre domaine ({repondre})")
    t = " " + normaliser(sujet) + " "
    appats = [a for a in APPATS if f" {a} " in t]
    if appats:
        raisons.append("ton pressant ou appât (« " + appats[0] + " »)")
    # Liens du corps : vers où ils mènent vraiment
    if liens:
        marque_mail = marque or _marque_citee(sujet)
        etrangers = []
        for l in liens:
            d = domaine(l)
            if not d:
                continue
            if re.fullmatch(r"[\d.]+", d):
                etrangers.append(d + " (adresse IP)")
            elif marque_mail and not _du_domaine(d, MARQUES[marque_mail]) and _racine(d) != _racine(dom):
                etrangers.append(d)
        if marque_mail and etrangers and len(etrangers) >= max(1, len(liens) // 2):
            raisons.append("les liens mènent ailleurs que chez " + marque_mail + " : " + ", ".join(sorted(set(etrangers))[:3]))
        elif any("(adresse IP)" in e for e in etrangers):
            raisons.append("un lien pointe vers une adresse IP brute")
    for p in pieces or []:
        if p.lower().endswith(EXECUTABLES):
            raisons.append(f"pièce jointe exécutable : {p}")
        elif p.lower().endswith(EXTENSIONS_DANGEREUSES):
            raisons.append(f"pièce jointe à risque : {p}")
    return raisons


def est_suspect(mail: dict) -> bool:
    raisons = mail.get("soupcons") or []
    fortes = ("se présente comme", "adresse qui imite", "pièce jointe exécutable")
    return len(raisons) >= 2 or any(r.startswith(fortes) for r in raisons)


def compte_par_adresse(adresse: str) -> dict | None:
    return next((c for c in charger_comptes() if c["adresse"] == adresse), None)


def tous_les_non_lus(comptes: list[dict] | None = None) -> tuple[list[dict], dict[str, int], list[str], dict[str, int]]:
    """Tous les comptes en parallèle -> (mails du plus récent au plus ancien, total par compte,
    erreurs, non-lus de la semaine par compte)."""
    comptes = charger_comptes() if comptes is None else comptes
    mails, totaux, erreurs, semaine = [], {}, [], {}
    verrou = threading.Lock()

    def un(compte):
        for essai in (1, 2):                   # Gmail met parfois plus de 20 s à répondre : un 2e essai
            try:
                total, recents, liste = non_lus(compte)
                with verrou:
                    totaux[compte["nom"]] = total
                    semaine[compte["nom"]] = recents
                    mails.extend(liste)
                return
            except (socket.timeout, TimeoutError) as e:
                if essai == 2:
                    with verrou:
                        erreurs.append(f"{compte['nom']} : ne répond pas à temps ({e})")
            except (ErreurMail, OSError) as e:
                with verrou:
                    erreurs.append(str(e))
                return

    fils = [threading.Thread(target=un, args=(c,), daemon=True) for c in comptes if c.get("actif", True)]
    for f in fils:
        f.start()
    for f in fils:
        f.join(40)
    mails.sort(key=lambda m: m["date"] or datetime.min, reverse=True)
    return mails, totaux, erreurs, semaine


# ---------------------------------------------------------------- désencombrer

def _desabonnement(valeur: str) -> tuple[str, str]:
    """En-tête List-Unsubscribe -> (lien web, adresse mail). L'un ou l'autre peut être vide."""
    liens = re.findall(r"<([^>]+)>", valeur or "") or [v.strip() for v in (valeur or "").split(",")]
    web = next((l for l in liens if l.lower().startswith("https://")), "")
    mail = next((l[7:].split("?", 1)[0] for l in liens if l.lower().startswith("mailto:")), "")
    return web, mail


def expediteurs_non_lus(compte: dict, par_paquet: int = 500) -> tuple[int, dict[str, dict]]:
    """Tous les non-lus d'une boîte, regroupés par expéditeur (en-têtes seulement, rien n'est marqué lu).
    -> (nombre de non-lus, {adresse: {de, adresse, nombre, dernier, sujet, web, mail_desabo, soupcons}})."""
    imap = connexion(compte)
    groupes: dict[str, dict] = {}
    try:
        imap.select("INBOX", readonly=True)
        _, donnees = imap.uid("search", None, "UNSEEN")
        uids = (donnees[0] or b"").split()
        for i in range(0, len(uids), par_paquet):
            paquet = uids[i:i + par_paquet]
            _, reponse = imap.uid("fetch", b",".join(paquet),
                                  "(UID BODY.PEEK[HEADER.FIELDS (FROM REPLY-TO SUBJECT DATE LIST-UNSUBSCRIBE)])")
            for partie in reponse:
                if not isinstance(partie, tuple):
                    continue
                trouve = re.search(rb"UID (\d+)", partie[0])
                m = _resume_entete(compte, trouve.group(1).decode() if trouve else "?", partie[1])
                cle = (m["adresse"] or m["de"]).lower()
                g = groupes.setdefault(cle, {"de": m["de"], "adresse": m["adresse"], "nombre": 0, "dernier": None,
                                             "sujet": "", "web": "", "mail_desabo": "", "soupcons": [],
                                             "compte": compte["nom"]})
                g["nombre"] += 1
                if m["date"] and (g["dernier"] is None or m["date"] > g["dernier"]):
                    g["dernier"], g["sujet"], g["de"] = m["date"], m["sujet"], m["de"]
                if not g["web"] and not g["mail_desabo"]:
                    entete = email.message_from_bytes(partie[1], policy=policy.default).get("List-Unsubscribe", "")
                    g["web"], g["mail_desabo"] = _desabonnement(str(entete))
                if m["soupcons"] and len(m["soupcons"]) > len(g["soupcons"]):
                    g["soupcons"] = m["soupcons"]
        return len(uids), groupes
    except (OSError, imaplib.IMAP4.error) as e:
        raise ErreurMail(f"{compte['nom']} : {e}") from e
    finally:
        _fermer(imap)


def tri_par_expediteur(comptes: list[dict] | None = None) -> tuple[int, list[dict], list[str]]:
    """Toutes les boîtes -> (total des non-lus, expéditeurs du plus bavard au moins bavard, erreurs)."""
    comptes = charger_comptes() if comptes is None else comptes
    total, tous, erreurs = 0, {}, []
    verrou = threading.Lock()

    def un(compte):
        nonlocal total
        try:
            n, groupes = expediteurs_non_lus(compte)
        except (ErreurMail, socket.timeout, OSError) as e:
            with verrou:
                erreurs.append(str(e))
            return
        with verrou:
            total += n
            for cle, g in groupes.items():
                if cle in tous:
                    tous[cle]["nombre"] += g["nombre"]
                else:
                    tous[cle] = g

    fils = [threading.Thread(target=un, args=(c,), daemon=True) for c in comptes if c.get("actif", True)]
    for f in fils:
        f.start()
    for f in fils:
        f.join(300)
    return total, sorted(tous.values(), key=lambda g: g["nombre"], reverse=True), erreurs


# ---------------------------------------------------------------- ranger (corbeille, marquer lu)
# Les SEULES fonctions qui modifient une boîte. ARIA appelle d'abord preparer() (lecture seule),
# annonce le nombre exact de mails et ne lance appliquer() qu'après ton « oui ».

ACTIONS = ("lu", "corbeille")
NOMS_CORBEILLE = ("trash", "corbeille", "deleted messages", "deleted items", "bin", "elements supprimes")
PAQUET = 300
FICHIER_REFUS = DOSSIER_MEMOIRE / "mail_refus.log"      # les refus des serveurs, pour comprendre après coup
MOTS_LIMITE = ("throttled", "overquota", "limit", "too many", "try again", "unavailable")


def _texte_reponse(donnees) -> str:
    return " ".join(d.decode("utf-8", "replace") if isinstance(d, bytes) else str(d)
                    for d in (donnees or []) if d) or "sans explication"


def _noter_refus(compte: str, commande: str, dossier: str, donnees) -> None:
    """Une ligne par refus (date, boîte, commande, dossier, réponse du serveur). Jamais de mot de passe."""
    try:
        FICHIER_REFUS.parent.mkdir(parents=True, exist_ok=True)
        if FICHIER_REFUS.exists() and FICHIER_REFUS.stat().st_size > 200_000:
            FICHIER_REFUS.write_text("", encoding="utf-8")
        with FICHIER_REFUS.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {compte}  {commande} {dossier}  →  "
                    f"{_texte_reponse(donnees)}\n")
    except OSError:
        pass


def lire_refus(n: int = 10) -> list[str]:
    try:
        return FICHIER_REFUS.read_text(encoding="utf-8").splitlines()[-n:]
    except OSError:
        return []


def _adresses_par_uid(imap: imaplib.IMAP4, uids: list[bytes]) -> dict[bytes, str]:
    """{uid: adresse de l'expéditeur, en minuscules} (en-têtes seulement, rien n'est marqué lu)."""
    trouves = {}
    for i in range(0, len(uids), PAQUET):
        _, reponse = imap.uid("fetch", b",".join(uids[i:i + PAQUET]), "(UID BODY.PEEK[HEADER.FIELDS (FROM)])")
        for partie in reponse or []:
            if isinstance(partie, tuple):
                uid = re.search(rb"UID (\d+)", partie[0])
                if uid:
                    entete = email.message_from_bytes(partie[1], policy=policy.default).get("From", "")
                    trouves[uid.group(1)] = parseaddr(str(entete))[1].lower()
    return trouves


def _dossier_corbeille(imap: imaplib.IMAP4) -> str:
    """Le nom IMAP de la corbeille : le dossier marqué \\Trash, sinon un nom connu."""
    _, lignes = imap.list()
    noms = []
    for ligne in lignes or []:
        if not isinstance(ligne, bytes):
            continue
        m = re.match(r'\((?P<drapeaux>[^)]*)\) (?:"[^"]*"|NIL) (?P<nom>.+)$', ligne.decode("utf-8", "replace"))
        if not m:
            continue
        nom = m.group("nom").strip()
        if "\\trash" in m.group("drapeaux").lower():
            return nom
        noms.append(nom)
    for nom in noms:
        if normaliser(nom.strip('"').split("/")[-1]) in NOMS_CORBEILLE:
            return nom
    raise ErreurMail("je ne trouve pas sa corbeille")


def _guillemets(nom: str) -> str:
    return nom if nom.startswith('"') or " " not in nom else '"' + nom.replace('"', '\\"') + '"'


def preparer(action: str, adresses: set[str] | None = None, comptes: list[dict] | None = None,
             cibles: dict[str, dict[str, str]] | None = None) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Ce qu'il FAUDRAIT faire, sans rien modifier -> (plan {compte: {uid: adresse}}, erreurs).
    - adresses : les mails de ces expéditeurs (adresse exacte). « lu » : seulement les non-lus ;
      « corbeille » : tous ceux de la boîte de réception.
    - adresses None et cibles None : tous les non-lus (pour « lu » seulement).
    - cibles : des mails précis, déjà relevés ({compte: {uid: adresse}}), par ex. les mails suspects."""
    if action not in ACTIONS:
        raise ValueError(action)
    if action == "corbeille" and adresses is None and cibles is None:
        raise ErreurMail("je ne mets jamais toute une boîte à la corbeille")
    comptes = charger_comptes() if comptes is None else comptes
    plan, erreurs, verrou = {}, [], threading.Lock()

    def un(compte):
        if cibles is not None and compte["nom"] not in cibles:
            return
        try:
            imap = connexion(compte)
        except (ErreurMail, socket.timeout, OSError) as e:
            with verrou:
                erreurs.append(str(e))
            return
        try:
            imap.select("INBOX", readonly=True)
            if cibles is not None:
                voulus = cibles[compte["nom"]]
                vus = _adresses_par_uid(imap, [u.encode() for u in voulus])
                choisis = {u.decode(): a for u, a in vus.items() if voulus.get(u.decode()) == a}
            elif adresses is None:
                _, donnees = imap.uid("search", None, "UNSEEN")
                choisis = {u.decode(): "" for u in (donnees[0] or b"").split()}
            else:
                candidats = set()
                for adresse in adresses:
                    critere = (["UNSEEN"] if action == "lu" else []) + ["FROM", '"' + adresse.replace('"', "") + '"']
                    _, donnees = imap.uid("search", None, *critere)
                    candidats.update((donnees[0] or b"").split())
                vus = _adresses_par_uid(imap, sorted(candidats, key=int))
                choisis = {u.decode(): a for u, a in vus.items() if a in adresses}   # adresse exacte
            if choisis:
                with verrou:
                    plan[compte["nom"]] = choisis
        except (OSError, imaplib.IMAP4.error) as e:
            with verrou:
                erreurs.append(f"{compte['nom']} : {e}")
        finally:
            _fermer(imap)

    fils = [threading.Thread(target=un, args=(c,), daemon=True) for c in comptes if c.get("actif", True)]
    for f in fils:
        f.start()
    for f in fils:
        f.join(300)
    return plan, erreurs


def appliquer(action: str, plan: dict[str, dict[str, str]],
              comptes: list[dict] | None = None) -> tuple[dict[str, int], list[str]]:
    """Fait ce que preparer() a trouvé, et rien de plus -> ({compte: nombre traité}, erreurs).
    Juste avant d'agir, l'expéditeur de chaque mail est relu : un mail qui ne correspond plus est laissé."""
    if action not in ACTIONS:
        raise ValueError(action)
    comptes = {c["nom"]: c for c in (charger_comptes() if comptes is None else comptes)}
    faits, erreurs = {}, []
    for nom, voulus in plan.items():
        compte = comptes.get(nom)
        if not compte or not voulus:
            continue
        try:
            imap = connexion(compte)
        except (ErreurMail, socket.timeout, OSError) as e:
            erreurs.append(str(e))
            continue
        n = 0
        try:
            imap.select("INBOX")                                 # lecture-écriture, ici seulement
            vus = _adresses_par_uid(imap, [u.encode() for u in voulus])
            uids = [u for u, a in vus.items() if not voulus[u.decode()] or voulus[u.decode()] == a]
            capacites = b""
            if action == "corbeille":
                corbeille = _guillemets(_dossier_corbeille(imap))
                _, capa = imap.capability()
                capacites = b" ".join(capa or []).upper()
                if b"MOVE" not in capacites and b"UIDPLUS" not in capacites:
                    raise ErreurMail("ce serveur ne sait pas déplacer des mails sans risque")
            def copier_retirer(lot):
                # copie dans la corbeille, puis retrait de CES mails seulement (UID EXPUNGE)
                statut, donnees = imap.uid("copy", lot, corbeille)
                if statut == "OK":
                    imap.uid("store", lot, "+FLAGS.SILENT", r"(\Deleted)")
                    statut, donnees = imap.uid("expunge", lot)
                else:
                    _noter_refus(nom, "COPY", corbeille, donnees)
                return statut, donnees

            def un_lot(lot):
                if action == "lu":
                    statut, donnees = imap.uid("store", lot, "+FLAGS.SILENT", r"(\Seen)")
                    if statut != "OK":
                        _noter_refus(nom, "STORE \\Seen", "INBOX", donnees)
                    return statut, donnees
                if b"MOVE" in capacites:
                    statut, donnees = imap.uid("move", lot, corbeille)
                    if statut == "OK":
                        return statut, donnees
                    _noter_refus(nom, "MOVE", corbeille, donnees)
                    if b"UIDPLUS" not in capacites:
                        return statut, donnees
                    # MOVE refusé (vu sur une boîte Gmail) : l'autre méthode, aussi sûre
                return copier_retirer(lot)

            for i in range(0, len(uids), PAQUET):
                lot = b",".join(uids[i:i + PAQUET])
                statut, donnees = un_lot(lot)
                if statut != "OK":            # un serveur trop sollicité refuse parfois : on réessaie
                    limite = any(m in _texte_reponse(donnees).lower() for m in MOTS_LIMITE)
                    time.sleep(30 if limite else 3)
                    statut, donnees = un_lot(lot)
                if statut != "OK":
                    texte = _texte_reponse(donnees)
                    cible = f" vers « {corbeille.strip(chr(34))} »" if action == "corbeille" else ""
                    conseil = (" (limite du serveur : réessaie dans une heure, ce qui est fait reste fait)"
                               if any(m in texte.lower() for m in MOTS_LIMITE) else "")
                    raise ErreurMail(f"le serveur a refusé{cible} : {texte}{conseil}")
                n += len(uids[i:i + PAQUET])
            faits[nom] = n
        except (OSError, imaplib.IMAP4.error, ErreurMail) as e:
            erreurs.append(f"{nom} : {e}")
            faits[nom] = n
        finally:
            _fermer(imap)
    return faits, erreurs


# ---------------------------------------------------------------- offres d'emploi

# Sites d'emploi dont les alertes arrivent par mail (domaine de l'expéditeur).
SITES_EMPLOI = {
    "linkedin.com": "LinkedIn", "indeed.com": "Indeed", "indeed.fr": "Indeed", "indeedemail.com": "Indeed",
    "francetravail.fr": "France Travail", "pole-emploi.fr": "France Travail", "francetravail.org": "France Travail",
    "welcometothejungle.com": "Welcome to the Jungle", "hellowork.com": "HelloWork", "regionsjob.com": "HelloWork",
    "apec.fr": "Apec", "monster.fr": "Monster", "glassdoor.com": "Glassdoor", "glassdoor.fr": "Glassdoor",
    "jobteaser.com": "JobTeaser", "meteojob.com": "Meteojob", "cadremploi.fr": "Cadremploi",
    "malt.fr": "Malt", "free-work.com": "Free-Work", "jobijoba.com": "Jobijoba",
}
MOTS_OFFRE = ("offre", "offres", "emploi", "job", "jobs", "poste", "postes", "alerte", "recrute", "recrutement",
              "candidature", "opportunite", "opportunites", "cdi", "cdd", "stage", "alternance", "freelance",
              "mission", "missions", "hiring", "position", "positions")


def site_emploi(mail: dict) -> str | None:
    """Le nom du site d'emploi si ce mail en est une alerte d'offres (pas une notification de message)."""
    dom = domaine(mail.get("adresse", ""))
    site = next((nom for d, nom in SITES_EMPLOI.items() if _du_domaine(dom, (d,))), None)
    if not site:
        return None
    sujet = " " + normaliser(mail.get("sujet", "")) + " "
    if site == "LinkedIn" and not any(f" {m} " in sujet for m in MOTS_OFFRE):
        return None        # LinkedIn envoie aussi des messages, des invitations, des publications…
    return site


def alertes_emploi(jours: int = 3, maxi: int = 8, comptes: list[dict] | None = None) -> tuple[list[dict], list[str]]:
    """Les mails d'offres d'emploi des `jours` derniers jours (lus ou non), les plus récents d'abord,
    avec leur texte (`maxi` au plus). Ne marque rien comme lu."""
    comptes = charger_comptes() if comptes is None else comptes
    il_y_a = datetime.now() - timedelta(days=jours)
    depuis = f"{il_y_a.day}-{MOIS_IMAP[il_y_a.month - 1]}-{il_y_a.year}"
    trouves, erreurs = [], []
    for compte in comptes:
        if not compte.get("actif", True):
            continue
        try:
            imap = connexion(compte)
        except (ErreurMail, OSError) as e:
            erreurs.append(str(e))
            continue
        try:
            imap.select("INBOX", readonly=True)
            _, donnees = imap.uid("search", None, "SINCE", depuis)
            uids = (donnees[0] or b"").split()[-400:]
            candidats = []
            if uids:
                _, reponse = imap.uid("fetch", b",".join(uids), "(UID BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
                for partie in reponse:
                    if isinstance(partie, tuple):
                        uid = re.search(rb"UID (\d+)", partie[0])
                        m = _resume_entete(compte, uid.group(1).decode() if uid else "?", partie[1])
                        m["site"] = site_emploi(m)
                        if m["site"]:
                            candidats.append(m)
            candidats.sort(key=lambda m: m["date"] or datetime.min, reverse=True)
            for m in candidats[:maxi]:
                _, reponse = imap.uid("fetch", m["uid"], "(BODY.PEEK[])")
                brut = next((x[1] for x in reponse if isinstance(x, tuple)), None)
                if not brut:
                    continue
                msg = email.message_from_bytes(brut, policy=policy.default)
                corps = msg.get_body(preferencelist=("plain", "html"))
                texte = ""
                if corps is not None:
                    try:
                        texte = corps.get_content()
                    except (LookupError, ValueError):
                        texte = (corps.get_payload(decode=True) or b"").decode("utf-8", "replace")
                    if corps.get_content_type() == "text/html":
                        texte = html_en_texte(texte)
                m["texte"] = nettoyer(texte)
                trouves.append(m)
        except (OSError, imaplib.IMAP4.error) as e:
            erreurs.append(f"{compte['nom']} : {e}")
        finally:
            _fermer(imap)
    trouves.sort(key=lambda m: m["date"] or datetime.min, reverse=True)
    return trouves[:maxi], erreurs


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
                    if est_suspect(m):
                        self._annonces.append(f"Attention, nouveau mail suspect au nom de {m['de']} : "
                                              f"{m['soupcons'][0]}. N'ouvre pas ses liens.")
                    else:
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
