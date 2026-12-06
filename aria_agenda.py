"""
ARIA — lecture de l'agenda iCloud (calendrier Apple), en LECTURE SEULE.

Apple publie ses calendriers en CalDAV (protocole standard) sur caldav.icloud.com.
On s'y connecte avec l'identifiant Apple et un « mot de passe pour app » : le même que pour
les mails iCloud d'ARIA s'il existe déjà (configure mes mails), sinon :
    python3 configurer_agenda.py
Rien n'est jamais modifié dans le calendrier. Aucune bibliothèque à installer.

Les adresses des calendriers (pas les mots de passe) sont gardées dans
~/.config/cyberdeck/agenda.json pour aller plus vite.
"""

import base64
import json
import re
import shutil
import ssl
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

from aria_core import DOSSIER_MEMOIRE

SERVEUR = "https://caldav.icloud.com/"
SERVICE = "aria-cyberdeck-agenda"          # trousseau KWallet (secret-tool)
FICHIER_AGENDA = DOSSIER_MEMOIRE / "agenda.json"
NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav", "cs": "http://calendarserver.org/ns/",
      "ic": "http://apple.com/ns/ical/"}
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
        "octobre", "novembre", "décembre"]


class ErreurAgenda(Exception):
    pass


# ---------------------------------------------------------------- identifiants

def _identifiants_propres() -> tuple[str, str] | None:
    """Identifiants enregistrés par configurer_agenda.py (trousseau du système)."""
    try:
        reglages = json.loads(FICHIER_AGENDA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        reglages = {}
    ident = reglages.get("identifiant")
    if not ident or not shutil.which("secret-tool"):
        return None
    try:
        r = subprocess.run(["secret-tool", "lookup", "service", SERVICE, "compte", ident],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return (ident, r.stdout.rstrip("\n")) if r.returncode == 0 and r.stdout else None


def identifiants() -> tuple[str, str] | None:
    """L'identifiant Apple et le mot de passe pour app : d'abord ceux de l'agenda, sinon ceux
    du compte mail iCloud déjà configuré dans ARIA."""
    propres = _identifiants_propres()
    if propres:
        return propres
    try:
        import aria_mail
        for compte in aria_mail.charger_comptes():
            if compte.get("type") == "icloud":
                mdp = aria_mail.mot_de_passe(compte)
                if mdp:
                    return compte.get("identifiant") or compte["adresse"], mdp
    except Exception:
        pass
    return None


def enregistrer_identifiants(ident: str, mdp: str) -> None:
    if not shutil.which("secret-tool"):
        raise ErreurAgenda("Il faut le trousseau du système : sudo apt install libsecret-tools")
    r = subprocess.run(["secret-tool", "store", f"--label=ARIA : agenda iCloud ({ident})",
                        "service", SERVICE, "compte", ident], input=mdp, text=True, capture_output=True)
    if r.returncode != 0:
        raise ErreurAgenda(f"Le trousseau a refusé : {r.stderr.strip()}")
    reglages = _lire_reglages()
    reglages.update({"identifiant": ident, "calendriers": []})
    _sauver_reglages(reglages)


def _lire_reglages() -> dict:
    try:
        return json.loads(FICHIER_AGENDA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _sauver_reglages(reglages: dict) -> None:
    DOSSIER_MEMOIRE.mkdir(parents=True, exist_ok=True)
    FICHIER_AGENDA.write_text(json.dumps(reglages, indent=2, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- CalDAV

def _requete(methode: str, url: str, corps: str, auth: tuple[str, str], profondeur: str = "0") -> ET.Element:
    jeton = base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
    req = urllib.request.Request(url, data=corps.encode(), method=methode, headers={
        "Authorization": f"Basic {jeton}", "Depth": profondeur,
        "Content-Type": "application/xml; charset=utf-8", "User-Agent": "ARIA-cyberdeck/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20, context=ssl.create_default_context()) as r:
            return ET.fromstring(r.read())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise ErreurAgenda("iCloud refuse la connexion : il faut ton identifiant Apple et un « mot de "
                               "passe pour app ». Lance : python3 configurer_agenda.py") from e
        raise ErreurAgenda(f"iCloud répond une erreur {e.code}.") from e
    except (urllib.error.URLError, OSError) as e:
        raise ErreurAgenda("Je n'arrive pas à joindre iCloud (pas d'internet ?).") from e


def _href(element: ET.Element | None, base: str) -> str | None:
    if element is None:
        return None
    lien = element.find("d:href", NS)
    return urllib.parse.urljoin(base, lien.text.strip()) if lien is not None and lien.text else None


def decouvrir(auth: tuple[str, str]) -> list[dict]:
    """Trouve les calendriers de l'utilisateur (principal -> dossier des calendriers -> calendriers)."""
    rep = _requete("PROPFIND", SERVEUR, '<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop>'
                   "<d:current-user-principal/></d:prop></d:propfind>", auth)
    principal = _href(rep.find(".//d:current-user-principal", NS), SERVEUR)
    if not principal:
        raise ErreurAgenda("iCloud n'a pas donné l'adresse de ton compte.")
    rep = _requete("PROPFIND", principal, '<?xml version="1.0"?><d:propfind xmlns:d="DAV:" '
                   'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><c:calendar-home-set/></d:prop></d:propfind>',
                   auth)
    maison = _href(rep.find(".//c:calendar-home-set", NS), principal)
    if not maison:
        raise ErreurAgenda("iCloud n'a pas donné le dossier de tes calendriers.")
    rep = _requete("PROPFIND", maison, '<?xml version="1.0"?><d:propfind xmlns:d="DAV:" '
                   'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><d:resourcetype/><d:displayname/>'
                   "<c:supported-calendar-component-set/></d:prop></d:propfind>", auth, profondeur="1")
    calendriers = []
    for reponse in rep.findall("d:response", NS):
        if reponse.find(".//d:resourcetype/c:calendar", NS) is None:
            continue
        composants = [c.get("name") for c in reponse.findall(".//c:supported-calendar-component-set/c:comp", NS)]
        if composants and "VEVENT" not in composants:
            continue   # listes de rappels, pas des événements
        nom = reponse.findtext(".//d:displayname", default="", namespaces=NS) or "Calendrier"
        calendriers.append({"nom": nom, "url": _href(reponse, maison)})
    return calendriers


def _depli(ics: str) -> list[str]:
    return re.sub(r"\r?\n[ \t]", "", ics).splitlines()


def _date_ics(valeur: str, params: str) -> tuple[datetime, bool]:
    """« 20261207T140000Z » / « 20261207 » (journée entière) -> (date locale, journée entière ?)."""
    valeur = valeur.strip()
    if "VALUE=DATE" in params.upper() or re.fullmatch(r"\d{8}", valeur):
        return datetime.strptime(valeur[:8], "%Y%m%d"), True
    if valeur.endswith("Z"):
        utc = datetime.strptime(valeur, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        return utc.astimezone().replace(tzinfo=None), False
    return datetime.strptime(valeur[:15], "%Y%m%dT%H%M%S"), False   # heure locale (TZID ignoré)


def _texte_ics(v: str) -> str:
    return v.replace("\\n", " ").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\").strip()


def lire_evenements(ics: str, calendrier: str) -> list[dict]:
    evenements, courant = [], None
    for ligne in _depli(ics):
        if ligne == "BEGIN:VEVENT":
            courant = {"calendrier": calendrier}
        elif ligne == "END:VEVENT" and courant is not None:
            if "debut" in courant:
                courant.setdefault("titre", "(sans titre)")
                courant.setdefault("fin", courant["debut"])
                evenements.append(courant)
            courant = None
        elif courant is not None and ":" in ligne:
            cle, valeur = ligne.split(":", 1)
            nom, _, params = cle.partition(";")
            if nom == "SUMMARY":
                courant["titre"] = _texte_ics(valeur)
            elif nom == "LOCATION" and valeur.strip():
                courant["lieu"] = _texte_ics(valeur)
            elif nom == "DTSTART":
                courant["debut"], courant["journee"] = _date_ics(valeur, params)
            elif nom == "DTEND":
                courant["fin"], _ = _date_ics(valeur, params)
            elif nom == "STATUS" and valeur.strip().upper() == "CANCELLED":
                courant["annule"] = True
    return [e for e in evenements if not e.get("annule")]


def evenements(debut: datetime, fin: datetime) -> list[dict]:
    """Les événements entre deux dates, tous calendriers, triés. Lève ErreurAgenda si besoin."""
    auth = identifiants()
    if not auth:
        raise ErreurAgenda("Je n'ai pas encore accès à ton agenda iCloud. Lance : python3 configurer_agenda.py")
    reglages = _lire_reglages()
    calendriers = reglages.get("calendriers") or []
    if not calendriers:
        calendriers = decouvrir(auth)
        reglages["calendriers"] = calendriers
        _sauver_reglages(reglages)
    a = debut.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    b = fin.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    requete = ('<?xml version="1.0"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
               f'<d:prop><c:calendar-data><c:expand start="{a}" end="{b}"/></c:calendar-data></d:prop>'
               '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
               f'<c:time-range start="{a}" end="{b}"/></c:comp-filter></c:comp-filter></c:filter>'
               "</c:calendar-query>")
    tous = []
    for cal in calendriers:
        try:
            rep = _requete("REPORT", cal["url"], requete, auth, profondeur="1")
        except ErreurAgenda:
            reglages["calendriers"] = []   # adresses périmées : on les redécouvrira la prochaine fois
            _sauver_reglages(reglages)
            raise
        for donnees in rep.iter("{urn:ietf:params:xml:ns:caldav}calendar-data"):
            if donnees.text:
                tous += lire_evenements(donnees.text, cal["nom"])
    debut_local, fin_local = debut.replace(tzinfo=None), fin.replace(tzinfo=None)
    tous = [e for e in tous if e["fin"] > debut_local and e["debut"] < fin_local]
    vus, uniques = set(), []
    for e in sorted(tous, key=lambda e: (not e["journee"], e["debut"])):
        cle = (e["titre"], e["debut"])
        if cle not in vus:
            vus.add(cle)
            uniques.append(e)
    return uniques


# ---------------------------------------------------------------- en français

def jour_lisible(d: date, aujourd_hui: date | None = None) -> str:
    aujourd_hui = aujourd_hui or date.today()
    ecart = (d - aujourd_hui).days
    if ecart == 0:
        return "aujourd'hui"
    if ecart == 1:
        return "demain"
    if ecart == 2:
        return "après-demain"
    if 0 < ecart < 7:
        return JOURS[d.weekday()]
    return f"le {JOURS[d.weekday()]} {d.day} {MOIS[d.month - 1]}"


def heure_lisible(h: datetime) -> str:
    return f"{h.hour} h" if h.minute == 0 else f"{h.hour} h {h.minute:02d}"


def decrire(e: dict) -> str:
    texte = e["titre"] if e["journee"] else f"{heure_lisible(e['debut'])} : {e['titre']}"
    return texte + (f" ({e['lieu']})" if e.get("lieu") else "")


def periode_demandee(phrase: str, maintenant: datetime | None = None) -> tuple[datetime, datetime, str]:
    """« demain », « cette semaine », « lundi »… -> (début, fin, description)."""
    maintenant = maintenant or datetime.now()
    minuit = maintenant.replace(hour=0, minute=0, second=0, microsecond=0)
    if re.search(r"\bapres demain\b", phrase):
        d = minuit + timedelta(days=2)
        return d, d + timedelta(days=1), "après-demain"
    if re.search(r"\bdemain\b", phrase):
        d = minuit + timedelta(days=1)
        return d, d + timedelta(days=1), "demain"
    if re.search(r"\bsemaine prochaine\b", phrase):
        lundi = minuit + timedelta(days=7 - minuit.weekday())
        return lundi, lundi + timedelta(days=7), "la semaine prochaine"
    if re.search(r"\b(cette semaine|la semaine|7 jours|sept jours)\b", phrase):
        return maintenant, minuit + timedelta(days=8), "ces 7 prochains jours"
    if re.search(r"\b(ce week end|ce weekend|le week end|le weekend)\b", phrase):
        if minuit.weekday() == 6:   # on est dimanche : le reste du week-end, c'est aujourd'hui
            return maintenant, minuit + timedelta(days=1), "ce week-end"
        samedi = minuit + timedelta(days=(5 - minuit.weekday()) % 7)
        return max(samedi, maintenant), samedi + timedelta(days=2), "ce week-end"
    for i, jour in enumerate(JOURS):
        if re.search(rf"\b{jour}\b", phrase):
            d = minuit + timedelta(days=(i - minuit.weekday()) % 7 or (7 if i != minuit.weekday() else 0))
            return d, d + timedelta(days=1), jour_lisible(d.date(), minuit.date())
    if re.search(r"\b(prochain|prochaine|suivant)\b", phrase):
        return maintenant, maintenant + timedelta(days=60), "prochain"
    return maintenant, minuit + timedelta(days=1), "aujourd'hui"
