"""
ARIA — l'agenda iCloud (calendrier Apple) : lecture, et écriture APRÈS CONFIRMATION.

Apple publie ses calendriers en CalDAV (protocole standard) sur caldav.icloud.com.
On s'y connecte avec l'identifiant Apple et un « mot de passe pour app » : le même que pour
les mails iCloud d'ARIA s'il existe déjà (configure mes mails), sinon :
    python3 configurer_agenda.py
Aucune bibliothèque à installer.

Écriture (v0.37) : ajouter un RDV (PUT d'un fichier .ics, avec un identifiant unique), le déplacer
(PUT avec l'ETag lu juste avant : si le RDV a changé entre-temps sur l'iPhone, on s'arrête au lieu
d'écraser) ou le supprimer (DELETE, même contrôle ; une copie est gardée dans agenda_corbeille.json).
Garde-fous : jamais de participants (donc jamais d'invitation envoyée), les calendriers partagés en
lecture seule et les RDV avec participants ou répétés ne sont pas modifiés.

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
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

from aria_core import DOSSIER_MEMOIRE, normaliser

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
    if not ident:
        return None
    import aria_secrets
    mdp = aria_secrets.chercher({"service": SERVICE, "compte": ident})
    return (ident, mdp) if mdp else None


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
    import aria_mail
    aria_mail.lever_pause_icloud()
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

def _verifier_pause() -> None:
    import aria_mail
    if aria_mail.pause_icloud():
        raise ErreurAgenda(aria_mail.message_pause_icloud().replace("configurer_mail.py",
                           "configurer_mail.py (il met aussi l'agenda à jour)"))


def _refus_401() -> None:
    import aria_mail
    aria_mail.mettre_icloud_en_pause()


def _requete(methode: str, url: str, corps: str, auth: tuple[str, str], profondeur: str = "0") -> ET.Element:
    _verifier_pause()
    jeton = base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
    req = urllib.request.Request(url, data=corps.encode(), method=methode, headers={
        "Authorization": f"Basic {jeton}", "Depth": profondeur,
        "Content-Type": "application/xml; charset=utf-8", "User-Agent": "ARIA-cyberdeck/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20, context=ssl.create_default_context()) as r:
            return ET.fromstring(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 401:
            _refus_401()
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
                   'xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:ic="http://apple.com/ns/ical/">'
                   "<d:prop><d:resourcetype/><d:displayname/><c:supported-calendar-component-set/>"
                   "<d:current-user-privilege-set/><ic:calendar-color/></d:prop></d:propfind>",
                   auth, profondeur="1")
    calendriers = []
    for reponse in rep.findall("d:response", NS):
        if reponse.find(".//d:resourcetype/c:calendar", NS) is None:
            continue
        composants = [c.get("name") for c in reponse.findall(".//c:supported-calendar-component-set/c:comp", NS)]
        if composants and "VEVENT" not in composants:
            continue   # listes de rappels, pas des événements
        nom = reponse.findtext(".//d:displayname", default="", namespaces=NS) or "Calendrier"
        droits = reponse.find(".//d:current-user-privilege-set", NS)
        if droits is None or not list(droits):
            ecriture = True                      # le serveur ne dit rien : on suppose que oui
        else:
            ecriture = any(droits.find(f".//d:privilege/d:{p}", NS) is not None
                           for p in ("write", "write-content", "all"))
        couleur = (reponse.findtext(".//ic:calendar-color", default="", namespaces=NS) or "").strip()[:7]
        calendriers.append({"nom": nom, "url": _href(reponse, maison), "ecriture": ecriture,
                            "couleur": couleur if re.fullmatch(r"#[0-9a-fA-F]{6}", couleur) else ""})
    return calendriers


def calendriers(auth: tuple[str, str] | None = None) -> list[dict]:
    """Les calendriers (gardés dans agenda.json ; redécouverts s'ils datent d'avant l'écriture)."""
    auth = auth or identifiants()
    if not auth:
        raise ErreurAgenda("Je n'ai pas encore accès à ton agenda iCloud. Lance : python3 configurer_agenda.py")
    reglages = _lire_reglages()
    cals = reglages.get("calendriers") or []
    if not cals or any("ecriture" not in c for c in cals):
        cals = decouvrir(auth)
        reglages["calendriers"] = cals
        _sauver_reglages(reglages)
    return cals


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
            elif nom == "UID":
                courant["uid"] = valeur.strip()
            elif nom == "DESCRIPTION" and valeur.strip():
                courant["notes"] = _texte_ics(valeur.replace("\\n", "\n"))
    return [e for e in evenements if not e.get("annule")]


def evenements(debut: datetime, fin: datetime) -> list[dict]:
    """Les événements entre deux dates, tous calendriers, triés. Lève ErreurAgenda si besoin."""
    auth = identifiants()
    if not auth:
        raise ErreurAgenda("Je n'ai pas encore accès à ton agenda iCloud. Lance : python3 configurer_agenda.py")
    cals = calendriers(auth)
    a = debut.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    b = fin.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    requete = ('<?xml version="1.0"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
               f'<d:prop><d:getetag/><c:calendar-data><c:expand start="{a}" end="{b}"/></c:calendar-data></d:prop>'
               '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
               f'<c:time-range start="{a}" end="{b}"/></c:comp-filter></c:comp-filter></c:filter>'
               "</c:calendar-query>")
    tous = []
    for cal in cals:
        try:
            rep = _requete("REPORT", cal["url"], requete, auth, profondeur="1")
        except ErreurAgenda:
            reglages = _lire_reglages()
            reglages["calendriers"] = []   # adresses périmées : on les redécouvrira la prochaine fois
            _sauver_reglages(reglages)
            raise
        for reponse in rep.findall("d:response", NS):
            donnees = reponse.find(".//c:calendar-data", NS)
            if donnees is None or not donnees.text:
                continue
            brut = donnees.text
            for e in lire_evenements(brut, cal["nom"]):
                # de quoi le modifier ou le supprimer plus tard (et savoir si on a le droit)
                e.update(href=_href(reponse, cal["url"]),
                         etag=(reponse.findtext(".//d:getetag", default="", namespaces=NS) or "").strip(),
                         calendrier_url=cal["url"], couleur=cal.get("couleur", ""),
                         repete="RRULE" in brut or "RECURRENCE-ID" in brut,
                         participants="ATTENDEE" in brut, ecriture=cal.get("ecriture", True))
                tous.append(e)
    debut_local, fin_local = debut.replace(tzinfo=None), fin.replace(tzinfo=None)
    tous = [e for e in tous if e["fin"] > debut_local and e["debut"] < fin_local]
    vus, uniques = set(), []
    for e in sorted(tous, key=lambda e: (not e["journee"], e["debut"])):
        cle = (e["titre"], e["debut"])
        if cle not in vus:
            vus.add(cle)
            uniques.append(e)
    return uniques


# ---------------------------------------------------------------- écriture (après confirmation, dans aria.py)

FICHIER_CORBEILLE = DOSSIER_MEMOIRE / "agenda_corbeille.json"


class ConflitAgenda(ErreurAgenda):
    """Le RDV a changé ailleurs (iPhone, Mac) depuis qu'ARIA l'a lu : on n'écrase rien."""


def _http(methode: str, url: str, auth: tuple[str, str], corps: str | None = None,
          entetes: dict | None = None) -> tuple[int, dict, str]:
    _verifier_pause()
    jeton = base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
    h = {"Authorization": f"Basic {jeton}", "User-Agent": "ARIA-cyberdeck/1.0", **(entetes or {})}
    req = urllib.request.Request(url, data=corps.encode() if corps is not None else None, method=methode, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=20, context=ssl.create_default_context()) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code == 412:
            raise ConflitAgenda("Ce rendez-vous a changé ailleurs (iPhone, Mac…) depuis que je l'ai lu : je n'ai "
                                "rien modifié. Redemande-moi, je relirai l'agenda.") from e
        if e.code == 401:
            _refus_401()
        if e.code in (401, 403):
            raise ErreurAgenda("iCloud refuse : ce calendrier est peut-être en lecture seule pour toi, ou le mot "
                               "de passe pour app a changé.") from e
        if e.code == 404:
            raise ErreurAgenda("Ce rendez-vous n'existe plus dans l'agenda.") from e
        raise ErreurAgenda(f"iCloud répond une erreur {e.code}.") from e
    except (urllib.error.URLError, OSError) as e:
        raise ErreurAgenda("Je n'arrive pas à joindre iCloud (pas d'internet ?).") from e


def _echapper(texte: str) -> str:
    return (texte.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r", "").replace("\n", "\\n"))


def _plier(ligne: str) -> str:
    """Les lignes .ics font au plus 75 octets : la suite passe à la ligne, précédée d'une espace."""
    sortie, courant = [], ""
    for c in ligne:
        if len((courant + c).encode()) > 74:
            sortie.append(courant)
            courant = " "
        courant += c
    return "\r\n".join(sortie + [courant])


def _utc(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _lignes_dates(debut: datetime, fin: datetime, journee: bool) -> list[str]:
    if journee:                    # la fin d'une journée entière est le lendemain (exclue)
        fin_j = max(fin.date(), debut.date() + timedelta(days=1))
        return [f"DTSTART;VALUE=DATE:{debut:%Y%m%d}", f"DTEND;VALUE=DATE:{fin_j:%Y%m%d}"]
    return [f"DTSTART:{_utc(debut)}", f"DTEND:{_utc(fin)}"]


def fabriquer_ics(uid: str, titre: str, debut: datetime, fin: datetime, journee: bool = False,
                  lieu: str = "", notes: str = "", alarme: int | None = None) -> str:
    """Un RDV au format iCalendar. Jamais d'ORGANIZER ni d'ATTENDEE : rien n'est envoyé à personne."""
    maintenant = _utc(datetime.now())
    lignes = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//ARIA cyberdeck//FR", "CALSCALE:GREGORIAN",
              "BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{maintenant}", f"CREATED:{maintenant}",
              f"LAST-MODIFIED:{maintenant}", "SEQUENCE:0", f"SUMMARY:{_echapper(titre)}",
              *_lignes_dates(debut, fin, journee)]
    if lieu:
        lignes.append(f"LOCATION:{_echapper(lieu)}")
    if notes:
        lignes.append(f"DESCRIPTION:{_echapper(notes)}")
    if alarme:
        lignes += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_echapper(titre)}",
                   f"TRIGGER:-PT{int(alarme)}M", "END:VALARM"]
    lignes += ["END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_plier(l) for l in lignes) + "\r\n"


def calendrier_par_defaut(cals: list[dict], nom: str | None = None) -> dict:
    """Le calendrier où ajouter : celui nommé (réglage agenda › calendrier), sinon le premier modifiable."""
    modifiables = [c for c in cals if c.get("ecriture", True)]
    if not modifiables:
        raise ErreurAgenda("Aucun de tes calendriers iCloud ne m'autorise à écrire.")
    if nom:
        for c in modifiables:
            if normaliser(c["nom"]) == normaliser(nom):
                return c
    for prefere in ("domicile", "personnel", "perso", "home", "calendrier", "calendar"):
        for c in modifiables:
            if normaliser(c["nom"]) == prefere:
                return c
    return modifiables[0]


def creer(calendrier: dict, titre: str, debut: datetime, fin: datetime, journee: bool = False,
          lieu: str = "", notes: str = "", alarme: int | None = None) -> dict:
    """Ajoute le RDV. -> {uid, href, etag}. If-None-Match: * : on ne remplace jamais un RDV existant."""
    auth = identifiants()
    if not auth:
        raise ErreurAgenda("Je n'ai pas encore accès à ton agenda iCloud. Lance : python3 configurer_agenda.py")
    if not calendrier.get("ecriture", True):
        raise ErreurAgenda(f"Le calendrier « {calendrier['nom']} » est en lecture seule pour toi.")
    uid = f"aria-{uuid.uuid4()}@cyberdeck"
    href = calendrier["url"].rstrip("/") + "/" + uid + ".ics"
    _, entetes, _ = _http("PUT", href, auth, fabriquer_ics(uid, titre, debut, fin, journee, lieu, notes, alarme),
                          {"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"})
    return {"uid": uid, "href": href, "etag": entetes.get("etag", "")}


def _verifier_modifiable(evt: dict) -> None:
    if not evt.get("href"):
        raise ErreurAgenda("Je ne sais pas où se trouve ce rendez-vous dans l'agenda.")
    if not evt.get("ecriture", True):
        raise ErreurAgenda(f"« {evt['titre']} » est dans un calendrier partagé en lecture seule : je n'y touche pas.")
    if evt.get("participants"):
        raise ErreurAgenda(f"« {evt['titre']} » a des participants : le modifier leur enverrait une mise à jour. "
                           "Fais-le sur ton iPhone.")
    if evt.get("repete"):
        raise ErreurAgenda(f"« {evt['titre']} » est un rendez-vous qui se répète : modifie-le sur ton iPhone "
                           "(je ne sais pas encore changer une seule occurrence).")


def _lire_ics(evt: dict, auth) -> tuple[str, str]:
    """Le .ics actuel du RDV et son ETag ; ConflitAgenda s'il a changé depuis la lecture."""
    _, entetes, ics = _http("GET", evt["href"], auth)
    etag = entetes.get("etag", "")
    if evt.get("etag") and etag and etag != evt["etag"]:
        raise ConflitAgenda("Ce rendez-vous a changé ailleurs (iPhone, Mac…) depuis que je l'ai lu : je n'ai rien "
                            "modifié. Redemande-moi, je relirai l'agenda.")
    if "RRULE" in ics or "RECURRENCE-ID" in ics or "ATTENDEE" in ics:
        _verifier_modifiable({**evt, "repete": "RRULE" in ics or "RECURRENCE-ID" in ics,
                              "participants": "ATTENDEE" in ics})
    return ics, etag or evt.get("etag", "")


def modifier(evt: dict, debut: datetime | None = None, fin: datetime | None = None,
             titre: str | None = None, lieu: str | None = None, notes: str | None = None,
             journee: bool | None = None) -> dict:
    """Déplace / renomme le RDV, en gardant tout le reste du .ics (alarmes…). PUT avec If-Match.
    None = inchangé ; lieu="" ou notes="" les efface."""
    _verifier_modifiable(evt)
    auth = identifiants()
    ics, etag = _lire_ics(evt, auth)
    journee = evt.get("journee", False) if journee is None else journee
    lignes, dans_evt, sortie, sequence = _depli(ics), False, [], 0
    for ligne in lignes:
        nom = ligne.split(":", 1)[0].split(";", 1)[0]
        if ligne == "BEGIN:VEVENT":
            dans_evt = True
        elif ligne == "END:VEVENT":
            if debut is not None:
                sortie += _lignes_dates(debut, fin or debut + timedelta(hours=1), journee)
            if titre is not None:
                sortie.append(f"SUMMARY:{_echapper(titre)}")
            if lieu is not None and lieu:
                sortie.append(f"LOCATION:{_echapper(lieu)}")
            if notes is not None and notes:
                sortie.append(f"DESCRIPTION:{_echapper(notes)}")
            sortie += [f"SEQUENCE:{sequence + 1}", f"DTSTAMP:{_utc(datetime.now())}",
                       f"LAST-MODIFIED:{_utc(datetime.now())}"]
            dans_evt = False
        elif dans_evt and not ligne.startswith((" ", "\t")):
            if nom == "SEQUENCE":
                sequence = int(re.sub(r"\D", "", ligne.split(":", 1)[1]) or 0)
                continue
            if nom in ("DTSTAMP", "LAST-MODIFIED"):
                continue
            if debut is not None and nom in ("DTSTART", "DTEND", "DURATION"):
                continue
            if (titre is not None and nom == "SUMMARY") or (lieu is not None and nom == "LOCATION") \
                    or (notes is not None and nom == "DESCRIPTION"):
                continue
        sortie.append(ligne)
    corps = "\r\n".join(_plier(l) for l in sortie) + "\r\n"
    entetes = {"Content-Type": "text/calendar; charset=utf-8"}
    if etag:
        entetes["If-Match"] = etag
    _, rep, _ = _http("PUT", evt["href"], auth, corps, entetes)
    return {"href": evt["href"], "etag": rep.get("etag", "")}


def supprimer(evt: dict) -> None:
    """Supprime le RDV (DELETE avec If-Match) ; une copie est gardée dans agenda_corbeille.json."""
    _verifier_modifiable(evt)
    auth = identifiants()
    ics, etag = _lire_ics(evt, auth)
    corbeille = lire_corbeille()
    corbeille.append({"supprime": datetime.now().isoformat(timespec="seconds"), "titre": evt["titre"],
                      "debut": evt["debut"].isoformat(), "href": evt["href"], "ics": ics})
    FICHIER_CORBEILLE.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_CORBEILLE.write_text(json.dumps(corbeille[-50:], ensure_ascii=False, indent=1), encoding="utf-8")
    _http("DELETE", evt["href"], auth, entetes={"If-Match": etag} if etag else None)


def lire_corbeille() -> list[dict]:
    try:
        return json.loads(FICHIER_CORBEILLE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def restaurer_dernier() -> dict | None:
    """Remet dans l'agenda le dernier RDV supprimé par ARIA (même adresse, If-None-Match). -> son entrée."""
    corbeille = lire_corbeille()
    if not corbeille:
        return None
    entree = corbeille[-1]
    _http("PUT", entree["href"], identifiants(), entree["ics"],
          {"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"})
    FICHIER_CORBEILLE.write_text(json.dumps(corbeille[:-1], ensure_ascii=False, indent=1), encoding="utf-8")
    return entree


# ---------------------------------------------------------------- comprendre une phrase de RDV
# Par des règles, pas par le modèle : « mardi à 14h30 », « le 12 décembre de 10h à 11h30 »,
# « demain matin », « dans 3 jours », « pendant 2 heures », « rappelle-moi 1 heure avant ».

MOIS_N = ["janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre", "octobre",
          "novembre", "decembre"]
_JOURS = "lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche"
_MOIS = "|".join(MOIS_N)
_NOMBRES = {"un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8,
            "neuf": 9, "dix": 10, "quinze": 15, "vingt": 20, "trente": 30, "quarante cinq": 45}
_NB = r"(\d+|" + "|".join(sorted(_NOMBRES, key=len, reverse=True)) + r")"
MOMENTS = {"matin": 9, "apres midi": 14, "soir": 19}
DECLENCHEURS_RDV = ["note un rendez vous", "note moi un rendez vous", "ajoute un rendez vous", "mets un rendez vous",
                    "cree un rendez vous", "programme un rendez vous", "planifie un rendez vous",
                    "prends un rendez vous", "note un rdv", "ajoute un rdv", "mets un rdv", "note dans mon agenda",
                    "ajoute dans mon agenda", "ajoute a mon agenda", "mets dans mon agenda", "note dans l agenda",
                    "ajoute au calendrier", "ajoute dans mon calendrier", "inscris dans mon agenda",
                    "un rendez vous", "rendez vous", "un rdv", "rdv", "note", "ajoute", "mets", "programme",
                    "planifie", "inscris", "dans mon agenda", "dans l agenda", "a mon agenda", "a l agenda",
                    "dans mon calendrier", "au calendrier", "a mon calendrier", "s il te plait", "stp", "svp", "aria"]


def _nb(m: str) -> int:
    return int(m) if m.isdigit() else _NOMBRES.get(m, 0)


def _heure(h: str, mn: str | None, apres: str = "") -> tuple[int, int] | None:
    heure, minute = int(h), int(mn or 0)
    if re.match(r"\s*(?:du soir|de l apres midi|de l aprem)", apres) and heure < 12:
        heure += 12
    return (heure, minute) if heure < 24 and minute < 60 else None


def comprendre_quand(n: str, maintenant: datetime | None = None) -> dict:
    """phrase normalisée -> {jour, debut (h, mn), fin (h, mn), duree (min), journee, moment, alarme (min),
    morceaux (textes reconnus, à retirer du titre)}."""
    maintenant = maintenant or datetime.now()
    aujourd_hui = maintenant.date()
    r = {"jour": None, "debut": None, "fin": None, "duree": None, "journee": False, "moment": None,
         "alarme": None, "morceaux": []}
    reste = f" {n} "

    def prendre(m):
        nonlocal reste
        r["morceaux"].append(m.group(0).strip())
        reste = reste[:m.start()] + " " + reste[m.end():]

    # l'alarme d'abord (« rappelle-moi 1 heure avant », « la veille ») : ses nombres ne sont pas l'heure du RDV
    m = re.search(rf"\b(?:et )?(?:rappelle moi|rappelle le moi|avec un rappel|avec une alerte|un rappel|une alerte|"
                  rf"alerte moi|previens moi|alarme|rappel|alerte)? ?{_NB} ?(minutes?|min|mn|h|heures?|jours?) ?(\d{{2}})? avant\b",
                  reste)
    if m:
        unite = {"h": 60, "heure": 60, "heures": 60, "jour": 1440, "jours": 1440}.get(m.group(2), 1)
        r["alarme"] = _nb(m.group(1)) * unite + (int(m.group(3)) if m.group(3) and unite == 60 else 0)
        prendre(m)
    else:
        m = re.search(r"\b(?:et )?(?:rappelle moi|previens moi|avec un rappel) la veille\b", reste)
        if m:
            r["alarme"] = 1440
            prendre(m)
    # la durée (« pendant 2 heures », « pendant 1h30 », « pendant une demi heure »)
    m = re.search(r"\b(?:pendant|durant|pour une duree de) une demi heure\b", reste)
    if m:
        r["duree"] = 30
        prendre(m)
    m = re.search(rf"\b(?:pendant|durant|pour une duree de) {_NB} ?(h|heures?|minutes?|min|mn) ?(\d{{2}})?\b", reste)
    if m:
        r["duree"] = _nb(m.group(1)) * (60 if m.group(2).startswith("h") else 1) + int(m.group(3) or 0)
        prendre(m)
    # la journée entière
    m = re.search(r"\b(?:toute la journee|la journee entiere|journee entiere|toute la journee entiere)\b", reste)
    if m:
        r["journee"] = True
        prendre(m)
    # une plage horaire (« de 10h à 11h30 », « entre 14h et 15h »)
    m = re.search(r"\b(?:de|entre) (\d{1,2}) ?h(?:eures?)?(?: ?(\d{2}))? (?:a|et|jusqu a) (\d{1,2}) ?h(?:eures?)?"
                  r"(?: ?(\d{2}))?"
                  r"((?: du soir| de l apres midi| de l aprem)?)", reste)
    if m:
        r["debut"] = _heure(m.group(1), m.group(2), m.group(5))
        r["fin"] = _heure(m.group(3), m.group(4), m.group(5))
        if r["debut"] and r["fin"] and r["fin"] < r["debut"] and r["fin"][0] < 12:
            r["fin"] = (r["fin"][0] + 12, r["fin"][1])        # « de 11h à 2h » : 14 h
        prendre(m)
    else:
        m = re.search(r"\b(?:a |vers |pour |des )?midi(?: et demi)?\b", reste)
        if m:
            r["debut"] = (12, 30 if "demi" in m.group(0) else 0)
            prendre(m)
        else:
            m = re.search(r"\b(?:a |vers |pour |des )?(\d{1,2}) ?h(?:eures?)?(?: ?(\d{2}))?\b"
                          r"((?: du soir| de l apres midi| de l aprem| du matin)?)", reste)
            if m and _heure(m.group(1), m.group(2), m.group(3)):
                r["debut"] = _heure(m.group(1), m.group(2), m.group(3))
                prendre(m)
    # le moment de la journée (« demain matin », « ce soir »)
    m = re.search(r"\b(?:ce |le |dans la |en )?(matin|apres midi|soir)(?:ee)?\b", reste)
    if m:
        r["moment"] = m.group(1)
        if m.group(0).strip().startswith("ce ") and r["jour"] is None:
            r["jour"] = aujourd_hui
        prendre(m)
    # la date
    m = re.search(rf"\b(?:(?:{_JOURS}) )?(?:le )?(1er|premier|\d{{1,2}}) ({_MOIS})(?: (\d{{4}}))?\b", reste)
    if m:
        jour = 1 if m.group(1) in ("1er", "premier") else int(m.group(1))
        mois = MOIS_N.index(m.group(2)) + 1
        annee = int(m.group(3)) if m.group(3) else aujourd_hui.year
        try:
            d = date(annee, mois, jour)
            if not m.group(3) and d < aujourd_hui:
                d = date(annee + 1, mois, jour)
            r["jour"] = d
        except ValueError:
            pass
        prendre(m)
    else:
        m = re.search(r"\b(?:le )?(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", reste)
        if m:
            annee = int(m.group(3)) if m.group(3) else aujourd_hui.year
            annee += 2000 if annee < 100 else 0
            try:
                d = date(annee, int(m.group(2)), int(m.group(1)))
                if not m.group(3) and d < aujourd_hui:
                    d = date(annee + 1, d.month, d.day)
                r["jour"] = d
            except ValueError:
                pass
            prendre(m)
    if r["jour"] is None:
        for motif, ecart in ((r"\bapres demain\b", 2), (r"\bdemain\b", 1), (r"\baujourd hui\b", 0),
                             (r"\bce jour\b", 0)):
            m = re.search(motif, reste)
            if m:
                r["jour"] = aujourd_hui + timedelta(days=ecart)
                prendre(m)
                break
    if r["jour"] is None:
        m = re.search(rf"\bdans {_NB} (jours?|semaines?)\b", reste)
        if m:
            r["jour"] = aujourd_hui + timedelta(days=_nb(m.group(1)) * (7 if m.group(2).startswith("s") else 1))
            prendre(m)
    if r["jour"] is None:
        m = re.search(rf"\b({_JOURS})( prochain| d apres)?\b", reste)
        if m:
            cible = JOURS.index(m.group(1))
            ecart = (cible - aujourd_hui.weekday()) % 7
            if m.group(2) and ecart == 0:
                ecart = 7
            r["jour"] = aujourd_hui + timedelta(days=ecart)
            prendre(m)
    if r["jour"] is None:
        m = re.search(r"\b(?:le )(1er|premier|\d{1,2})\b", reste)
        if m and (m.group(1) in ("1er", "premier") or 1 <= int(m.group(1)) <= 31):
            jour = 1 if m.group(1) in ("1er", "premier") else int(m.group(1))
            annee, mois = aujourd_hui.year, aujourd_hui.month
            for _ in range(13):
                try:
                    d = date(annee, mois, jour)
                    if d >= aujourd_hui:
                        r["jour"] = d
                        break
                except ValueError:
                    pass
                mois, annee = (1, annee + 1) if mois == 12 else (mois + 1, annee)
            prendre(m)
    return r


def _titre_et_lieu(original: str, morceaux: list[str]) -> tuple[str, str]:
    """Ce qui reste de la phrase d'origine une fois enlevés les mots de commande, la date et l'heure."""
    from aria_rappels import _retirer_sequence
    jetons = re.findall(r"\w+['’]?|[^\w\s]", original)
    # la ponctuation (« / » de 20/01) ne compte pas comme un mot : elle n'empêche pas de retrouver « le 20/01 »
    normes = [n if re.search(r"\w", n) else "" for n in (normaliser(j).replace(" ", "") for j in jetons)]
    for morceau in sorted(morceaux, key=len, reverse=True):
        _retirer_sequence(jetons, normes, re.findall(r"\w+", morceau))
    for declencheur in DECLENCHEURS_RDV:
        while _retirer_sequence(jetons, normes, declencheur.split()):
            pass
    mots = [(j, n) for j, n in zip(jetons, normes) if j and not re.fullmatch(r"[^\w€]+", j)]
    vides = {"le", "la", "les", "de", "du", "des", "d", "et", "pour", "a", "au", "un", "une", "l", "ce", "cette"}
    while mots and mots[0][1].rstrip("'’") in vides:
        mots.pop(0)
    while mots and mots[-1][1].rstrip("'’") in vides:
        mots.pop()
    # le lieu : « … au bureau », « … à la maison », « … à Lyon » en fin de phrase
    lieu = ""
    for i in range(len(mots) - 1, 0, -1):
        n = mots[i][1].rstrip("'’")
        if n in ("au", "aux", "a", "chez") and i > 0:
            suite = mots[i + 1:]
            if suite and suite[0][1].rstrip("'’") in ("la", "l") and n == "a":
                suite = suite[1:]
            if suite and n != "chez" and not any(c.isdigit() for j, _ in suite for c in j):
                lieu = " ".join(j for j, _ in suite)
                mots = mots[:i]
            break
    titre = " ".join(j for j, _ in mots)
    titre = re.sub(r"(\w['’]) ", r"\1", titre)
    m = re.match(r"(?i)chez (?:le |la |les |l['’])(.+)", titre)       # « chez le dentiste » -> « Dentiste »
    if m:
        titre = m.group(1)
    if re.match(r"(?i)avec\b", titre):                                # « avec Marc » -> « Rendez-vous avec Marc »
        titre = "Rendez-vous " + titre
    titre = titre.strip(" ,.;:")
    return (titre[:1].upper() + titre[1:]) if titre else "", lieu.strip(" ,.;:")


def comprendre_rdv(original: str, maintenant: datetime | None = None, duree_defaut: int = 60) -> dict | None:
    """« note un rendez-vous chez le dentiste mardi à 14h30 » -> {titre, debut, fin, journee, lieu, alarme}.
    None si la phrase ne dit ni le jour ni l'heure."""
    maintenant = maintenant or datetime.now()
    n = normaliser(original.replace("’", "'"))
    q = comprendre_quand(n, maintenant)
    if q["jour"] is None and q["debut"] is None and q["moment"] is None:
        return None
    titre, lieu = _titre_et_lieu(original, q["morceaux"])
    jour = q["jour"]
    if q["debut"] is None and q["moment"] and not q["journee"]:
        q["debut"] = (MOMENTS[q["moment"]], 0)
    if q["debut"] is None or q["journee"]:
        jour = jour or maintenant.date()
        debut = datetime.combine(jour, datetime.min.time())
        return {"titre": titre, "debut": debut, "fin": debut + timedelta(days=1), "journee": True,
                "lieu": lieu, "alarme": q["alarme"]}
    if jour is None:                 # une heure sans jour : aujourd'hui si c'est encore à venir, sinon demain
        jour = maintenant.date()
        if datetime.combine(jour, datetime.min.time()).replace(hour=q["debut"][0], minute=q["debut"][1]) <= maintenant:
            jour += timedelta(days=1)
    debut = datetime.combine(jour, datetime.min.time()).replace(hour=q["debut"][0], minute=q["debut"][1])
    if q["fin"]:
        fin = datetime.combine(jour, datetime.min.time()).replace(hour=q["fin"][0], minute=q["fin"][1])
        if fin <= debut:
            fin += timedelta(days=1)
    else:
        fin = debut + timedelta(minutes=q["duree"] or duree_defaut)
    return {"titre": titre, "debut": debut, "fin": fin, "journee": False, "lieu": lieu, "alarme": q["alarme"]}


def alarme_lisible(minutes: int) -> str:
    """30 -> « 30 min avant », 60 -> « 1 h avant », 90 -> « 1 h 30 avant », 1440 -> « la veille »."""
    if minutes == 1440:
        return "la veille"
    if minutes < 60:
        return f"{minutes} min avant"
    h, mn = divmod(minutes, 60)
    return f"{h} h avant" if not mn else f"{h} h {mn:02d} avant"


def decrire_rdv(r: dict, calendrier: str = "") -> str:
    """« mardi 9 décembre, 14 h 30 – 15 h 30 : Dentiste (au cabinet), calendrier Perso, rappel 1 h avant »."""
    d = r["debut"]
    jour = f"{JOURS[d.weekday()]} {d.day} {MOIS[d.month - 1]}" + (f" {d.year}" if d.year != date.today().year else "")
    if r["journee"]:
        quand = f"{jour}, toute la journée"
    else:
        quand = f"{jour}, {heure_lisible(d)} – {heure_lisible(r['fin'])}"
    texte = f"{quand} : {r['titre'] or '(sans titre)'}"
    if r.get("lieu"):
        texte += f" ({r['lieu']})"
    if calendrier:
        texte += f", calendrier {calendrier}"
    if r.get("alarme"):
        texte += ", rappel " + alarme_lisible(r["alarme"])
    return texte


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
