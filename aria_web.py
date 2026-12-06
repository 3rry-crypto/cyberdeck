#!/usr/bin/env python3
"""ARIA sur internet, en lecture seule.

Elle lit (Wikipédia, une recherche SearXNG local ou DuckDuckGo, une page, des flux d'actualité) et résume.
Elle n'envoie jamais de formulaire, ne se connecte à aucun compte, n'achète rien,
ne télécharge aucun programme : uniquement des pages texte (HTML, JSON, RSS).

    python3 aria_web.py wiki cyberdeck
    python3 aria_web.py cherche meilleur clavier mécanique
    python3 aria_web.py page https://exemple.fr
    python3 aria_web.py actus
"""
from __future__ import annotations

import html
import json
import re
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from html.parser import HTMLParser

AGENT = "ARIA-cyberdeck/1.0 (assistant personnel, lecture seule)"
TAILLE_MAX = 3 * 2**20        # on ne lit jamais plus de 3 Mo
TYPES_LUS = ("text/html", "application/xhtml", "text/plain", "application/json", "application/rss",
             "application/atom", "application/xml", "text/xml")

FLUX_PAR_DEFAUT = {
    "France Info": "https://www.francetvinfo.fr/titres.rss",
    "Le Monde": "https://www.lemonde.fr/rss/une.xml",
    "Numerama (tech)": "https://www.numerama.com/feed/",
    "Jeuxvideo.com": "https://www.jeuxvideo.com/rss/rss.xml",
}


class ErreurWeb(Exception):
    pass


# ---------------------------------------------------------------- journal du web
# Chaque accès au web (page, recherche, flux) est noté, une ligne JSON par accès, dans
# ~/.config/cyberdeck/web.jsonl : date, adresse, pourquoi (la demande de l'utilisateur), résultat.
# Jamais le contenu des pages. Le fichier reste sur le deck.

JOURNAL = Path.home() / ".config" / "cyberdeck" / "web.jsonl"
JOURNAL_ACTIF = True
JOURNAL_MAXI = 2 * 2**20       # au-delà de 2 Mo, on garde la moitié la plus récente
POURQUOI = ""                  # la demande en cours, posée par ARIA avant chaque commande
_FIL = threading.local()       # un fil de fond (surveillance de pages) a son propre « pourquoi »


def pourquoi_du_fil(texte: str) -> None:
    _FIL.pourquoi = texte


def journaliser(url: str, resultat: str, octets: int = 0) -> None:
    if not JOURNAL_ACTIF:
        return
    try:
        p = urllib.parse.urlsplit(url)
        if p.hostname in ("127.0.0.1", "localhost", "::1"):         # SearXNG local : on note la recherche
            q = urllib.parse.parse_qs(p.query).get("q", [""])[0]
            entree = {"type": "recherche", "adresse": f"SearXNG : {q}", "site": "SearXNG (sur le deck)"}
        else:
            entree = {"type": "page", "adresse": url, "site": domaine(url)}
        entree = {"date": datetime.now().isoformat(timespec="seconds"), **entree,
                  "pourquoi": (getattr(_FIL, "pourquoi", None) or POURQUOI)[:200], "resultat": resultat,
                  "octets": octets}
        JOURNAL.parent.mkdir(parents=True, exist_ok=True)
        with JOURNAL.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entree, ensure_ascii=False) + "\n")
        if JOURNAL.stat().st_size > JOURNAL_MAXI:
            lignes = JOURNAL.read_text(encoding="utf-8").splitlines(keepends=True)
            JOURNAL.write_text("".join(lignes[len(lignes) // 2:]), encoding="utf-8")
    except OSError:
        pass                    # le journal ne doit jamais empêcher de lire une page


def lire_journal(depuis: datetime | None = None, jusqua: datetime | None = None) -> list[dict]:
    """Les accès notés entre deux dates (les plus anciens d'abord)."""
    entrees = []
    try:
        lignes = JOURNAL.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for ligne in lignes:
        try:
            e = json.loads(ligne)
            quand = datetime.fromisoformat(e["date"])
        except (ValueError, KeyError):
            continue
        if (depuis is None or quand >= depuis) and (jusqua is None or quand < jusqua):
            e["quand"] = quand
            entrees.append(e)
    return entrees


def effacer_journal() -> int:
    """Vide le journal du web. -> nombre d'accès effacés."""
    n = len(lire_journal())
    try:
        JOURNAL.unlink()
    except OSError:
        pass
    return n


# ---------------------------------------------------------------- liste de sites
# INTERDITS : jamais lus (le domaine et ses sous-domaines : « facebook.com » bloque aussi m.facebook.com).
# MODE « demander » : un site qui n'est pas dans CONNUS passe d'abord par DEMANDER(site) -> bool,
# posé par ARIA (elle te pose la question) ; sans DEMANDER, un site inconnu est refusé.

INTERDITS: set[str] = set()
CONNUS: set[str] = set()
MODE = "libre"                 # « libre » : lire sans demander ; « demander » : demander avant un site inconnu
DEMANDER = None
TOUJOURS_CONNUS = {"127.0.0.1", "localhost", "wikipedia.org", "duckduckgo.com"}


class SiteRefuse(ErreurWeb):
    pass


def nom_de_site(texte: str) -> str:
    """« https://www.Exemple.fr/page » ou « www.exemple.fr » -> « exemple.fr »."""
    t = texte.strip().lower()
    if "://" not in t:
        t = "http://" + t
    hote = urllib.parse.urlsplit(t).hostname or ""
    return hote[4:] if hote.startswith("www.") else hote


def _dans(site: str, liste) -> bool:
    return any(site == s or site.endswith("." + s) for s in liste if s)


def est_interdit(url: str) -> bool:
    return _dans(nom_de_site(url), INTERDITS)


def a_demander(url: str) -> bool:
    """Vrai si lire cette adresse demandera ton accord (mode « demander », site inconnu, pas interdit)."""
    site = nom_de_site(url)
    return MODE == "demander" and not _dans(site, INTERDITS) and not _dans(site, CONNUS | TOUJOURS_CONNUS)


def verifier_site(url: str) -> None:
    """SiteRefuse si le site est interdit, ou inconnu et refusé (mode « demander »)."""
    site = nom_de_site(url)
    if _dans(site, INTERDITS):
        journaliser(url, "bloqué (site interdit)")
        raise SiteRefuse(f"{site} est dans tes sites interdits")
    if MODE != "demander" or _dans(site, CONNUS | TOUJOURS_CONNUS):
        return
    # on ne pose la question que depuis le fil principal (jamais depuis une vérification en arrière-plan)
    if DEMANDER is not None and threading.current_thread() is threading.main_thread() and DEMANDER(site):
        CONNUS.add(site)
        return
    journaliser(url, "pas lu (site inconnu refusé)")
    raise SiteRefuse(f"tu n'as pas autorisé {site}")


class _Redirections(urllib.request.HTTPRedirectHandler):
    """Une redirection vers un autre site est vérifiée AVANT d'être suivie."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if nom_de_site(newurl) != nom_de_site(req.full_url):
            verifier_site(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OUVREUR = urllib.request.build_opener(_Redirections)


def telecharger(url: str, delai: int = 10) -> tuple[str, str]:
    """(texte, url finale). Refuse ce qui n'est pas du texte et ce qui n'est pas http(s), et les sites
    interdits ou refusés (avant la requête, et encore après une redirection)."""
    if not re.match(r"^https?://", url, re.I):
        raise ErreurWeb("seules les adresses http(s) sont lues")
    verifier_site(url)
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept-Language": "fr,en;q=0.5"})
    try:
        with _OUVREUR.open(req, timeout=delai) as r:
            genre = (r.headers.get("Content-Type") or "").lower()
            if genre and not any(genre.startswith(t) for t in TYPES_LUS):
                journaliser(url, "refusé (pas du texte)")
                raise ErreurWeb(f"ce n'est pas une page de texte ({genre.split(';')[0]})")
            brut = r.read(TAILLE_MAX + 1)[:TAILLE_MAX]
            jeu = r.headers.get_content_charset() or "utf-8"
            journaliser(url, "lu", len(brut))
            return brut.decode(jeu, "replace"), r.geturl()
    except urllib.error.HTTPError as e:
        journaliser(url, f"erreur {e.code}")
        raise ErreurWeb(f"le site a répondu {e.code}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        journaliser(url, "injoignable")
        raise ErreurWeb(f"site injoignable ({getattr(e, 'reason', e)})") from e


def _json(url: str, delai: int = 10):
    texte, _ = telecharger(url, delai)
    try:
        return json.loads(texte)
    except ValueError as e:
        raise ErreurWeb("réponse illisible") from e


# ---------------------------------------------------------------- page -> texte

class _Lecteur(HTMLParser):
    """Le texte principal d'une page : sans menus, scripts, pieds de page ni publicités."""
    CACHES = {"script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg", "iframe",
              "button", "select", "template"}
    BLOCS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr", "section", "article", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.morceaux, self.cache, self.titre, self._dans_titre = [], 0, "", False
        self.article = []          # le texte dans <article>/<main>, s'il y en a
        self._article = 0

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._dans_titre = True
        if tag in self.CACHES:
            self.cache += 1
        if tag in ("article", "main"):
            self._article += 1
        if tag in self.BLOCS:
            self._ajouter("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._dans_titre = False
        if tag in self.CACHES:
            self.cache = max(0, self.cache - 1)
        if tag in ("article", "main"):
            self._article = max(0, self._article - 1)
        if tag in self.BLOCS:
            self._ajouter("\n")

    def _ajouter(self, texte):
        self.morceaux.append(texte)
        if self._article:
            self.article.append(texte)

    def handle_data(self, data):
        if self._dans_titre:
            self.titre += data
        elif not self.cache:
            self._ajouter(data)


def _propre(texte: str) -> str:
    texte = re.sub(r"\[(?:\d+|note \d+|réf\. nécessaire|citation nécessaire)\]", "", texte)   # renvois Wikipédia
    lignes = [re.sub(r"\s+", " ", l).strip() for l in texte.split("\n")]
    lignes = [l for l in lignes if len(l) > 2]
    return "\n".join(lignes)


def lire_page(url: str, maxi: int = 6000) -> dict:
    """{titre, texte, url, prix} d'une page web (texte limité à `maxi` caractères ; prix en euros ou None)."""
    source, finale = telecharger(url)
    if source.lstrip()[:1] in "{[":
        return {"titre": finale, "texte": source[:maxi], "url": finale, "prix": None}
    p = _Lecteur()
    try:
        p.feed(source)
    except Exception:
        texte = _propre(re.sub(r"<[^>]+>", " ", html.unescape(source)))
        return {"titre": finale, "texte": texte[:maxi], "url": finale, "prix": extraire_prix(source, texte)}
    article = _propre("".join(p.article))
    texte = article if len(article) > 400 else _propre("".join(p.morceaux))
    return {"titre": re.sub(r"\s+", " ", p.titre).strip() or finale, "texte": texte[:maxi], "url": finale,
            "prix": extraire_prix(source, _propre("".join(p.morceaux)))}


def _nombre(txt: str) -> float | None:
    """« 1 299,99 » / « 1.299,99 » / « 1,299.99 » / « 349 » -> nombre."""
    t = re.sub(r"[\s  ]", "", txt)
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", t):     # « 1.299 » : un point de milliers
        t = t.replace(".", "")
    try:
        v = float(t)
    except ValueError:
        return None
    return v if 0 < v < 1_000_000 else None


PRIX_TEXTE = re.compile(r"(\d{1,3}(?:[\s  .]\d{3})*(?:[.,]\d{1,2})?)\s?€|€\s?(\d{1,3}(?:[\s  .]\d{3})*"
                        r"(?:[.,]\d{1,2})?)")


def extraire_prix(source: str, texte: str) -> float | None:
    """Le prix principal d'une page produit, en euros : données schema.org (ce que les boutiques donnent
    aux moteurs de recherche), puis balises meta, puis le premier « … € » du texte. None si rien."""
    for bloc in re.findall(r"<script[^>]+ld\+json[^>]*>(.*?)</script>", source, re.S | re.I):
        if "EUR" in bloc or "price" in bloc:
            # « "price": "549,00" » (texte) ou « "lowPrice": 53.99, » (nombre JSON : point décimal)
            m = re.search(r'"(?:price|lowPrice)"\s*:\s*(?:"([\d.,\s ]+)"|(\d+(?:\.\d+)?))', bloc)
            if m and (v := _nombre(m.group(1)) if m.group(1) else float(m.group(2))):
                return v
    for motif in (r'property=["\'](?:product|og):price:amount["\'][^>]*content=["\']([\d.,\s]+)',
                  r'content=["\']([\d.,\s]+)["\'][^>]*property=["\'](?:product|og):price:amount',
                  r'itemprop=["\']price["\'][^>]*content=["\']([\d.,\s]+)',
                  r'content=["\']([\d.,\s]+)["\'][^>]*itemprop=["\']price'):
        m = re.search(motif, source, re.I)
        if m and (v := _nombre(m.group(1))):
            return v
    for m in PRIX_TEXTE.finditer(texte):
        if v := _nombre(m.group(1) or m.group(2)):
            return v
    return None


# ---------------------------------------------------------------- pages longues
# Le modèle local ne lit qu'environ 4 000 tokens d'un coup : une page longue est soit découpée en
# morceaux (résumé par morceaux, dans aria.py), soit réduite à ses passages qui parlent de la question.

MOTS_VIDES = {"le", "la", "les", "un", "une", "des", "de", "du", "et", "ou", "en", "au", "aux", "a", "est",
              "sont", "pour", "par", "sur", "dans", "avec", "que", "qui", "quoi", "quel", "quelle", "quels",
              "quelles", "comment", "pourquoi", "combien", "ce", "cette", "ces", "son", "sa", "ses", "il",
              "elle", "on", "ne", "pas", "plus", "the", "of", "and", "to", "in", "is", "what", "how", "cherche",
              "internet", "dit", "page", "moi", "mon", "ma", "mes", "tu", "je", "nous", "vous", "faut", "fait"}


def _mots(texte: str) -> list[str]:
    import unicodedata
    simple = "".join(c for c in unicodedata.normalize("NFD", texte.lower()) if unicodedata.category(c) != "Mn")
    return re.findall(r"[a-z0-9]+", simple)


def morceaux(texte: str, taille: int = 3200) -> list[str]:
    """Coupe un texte en morceaux d'environ `taille` caractères, aux fins de paragraphe ou de phrase."""
    blocs, courant = [], ""
    for para in re.split(r"(?<=[.!?…])\s+|\n+", texte):
        if len(courant) + len(para) + 1 > taille and courant:
            blocs.append(courant.strip())
            courant = ""
        while len(para) > taille:                       # un paragraphe géant : coupé net
            blocs.append(para[:taille])
            para = para[taille:]
        courant += para + " "
    if courant.strip():
        blocs.append(courant.strip())
    return blocs


def squelette(texte: str, budget: int = 5500) -> str:
    """Le plan d'une page longue, pour la résumer en un seul passage du modèle : l'introduction, les titres
    de section et la première phrase de chaque paragraphe, répartis sur toute la page."""
    if len(texte) <= budget:
        return texte
    paras = [p.strip() for p in texte.split("\n") if p.strip()]
    intro, i = "", 0
    while i < len(paras) and len(intro) < budget // 4:
        intro += paras[i] + "\n"
        i += 1
    elements = []
    suite = paras[i:]
    for j, p in enumerate(suite):
        if "modifier le code" in p or len(p) < 4:
            continue
        if len(p) <= 70:
            # une ligne courte suivie d'un vrai paragraphe : un titre ; sinon une liste ou une fiche technique
            apres = [q for q in suite[j + 1:j + 3] if "modifier le code" not in q]
            if apres and len(apres[0]) > 150 and not p.endswith((".", ",", ";", ":")):
                elements.append("## " + p)
        else:
            phrase = re.split(r"(?<=[.!?])\s", p, 1)[0]
            elements.append(phrase[:220])
    reste = budget - len(intro)
    total = sum(len(e) + 1 for e in elements)
    if total > reste:            # trop long : on en garde un sur n, partout dans la page, titres d'abord
        titres = [e for e in elements if e.startswith("## ")]
        if sum(len(t) + 1 for t in titres) >= reste:
            elements = titres
        else:
            pas = total / max(reste - sum(len(t) + 1 for t in titres), 1)
            gardes, cumul = [], 0.0
            for e in elements:
                if e.startswith("## "):
                    gardes.append(e)
                else:
                    cumul += 1
                    if cumul >= pas:
                        gardes.append(e)
                        cumul -= pas
            elements = gardes
    return (intro + "\n".join(elements))[:budget]


def passages_pertinents(texte: str, question: str, budget: int = 1800) -> str:
    """Les passages du texte qui parlent le plus de la question, dans l'ordre de la page, jusqu'à `budget`
    caractères (le début de la page est toujours gardé : il dit souvent de quoi il s'agit)."""
    if len(texte) <= budget:
        return texte
    mots_q = _mots(question)
    cles = {m for m in mots_q if (len(m) >= 3 or m.isdigit()) and m not in MOTS_VIDES}
    passages = morceaux(texte, 400)
    if not cles or len(passages) < 3:
        return texte[:budget]
    import math
    mots_p = [_mots(p) for p in passages]
    ensembles = [set(m) for m in mots_p]
    # un mot présent partout (le sujet de la page) compte peu ; un mot rare (« 5 », « sortie ») compte beaucoup
    poids = {c: math.log((len(passages) + 1) / (1 + sum(c in e for e in ensembles))) + 0.1 for c in cles}
    paires = {(a, b) for a, b in zip(mots_q, mots_q[1:]) if a in cles or b in cles}   # « pi 5 » ensemble
    def score_de(i):
        mots, present = mots_p[i], ensembles[i]
        s = sum(poids[c] * (1 + 0.3 * min(mots.count(c) - 1, 3)) for c in cles if c in present)
        s += 1.5 * sum(1 for a, b in zip(mots, mots[1:]) if (a, b) in paires)
        return s
    brut = [score_de(i) for i in range(len(passages))]
    # la réponse est souvent à côté des mots de la question (un titre « Pi 5 (2023) », puis le texte) :
    # un passage entouré de passages pertinents remonte
    scores = [s + 0.5 * ((brut[i - 1] if i else 0) + (brut[i + 1] if i + 1 < len(brut) else 0))
              for i, s in enumerate(brut)]
    tete = passages[0][:300]
    reste = budget - len(tete)
    choisis = []
    for i in sorted(range(1, len(passages)), key=lambda i: scores[i], reverse=True):
        if scores[i] <= 0 or reste <= 0:
            break
        choisis.append(i)
        reste -= len(passages[i]) + 5
    if not choisis:
        return texte[:budget]
    return (tete + " […] " + " […] ".join(passages[i] for i in sorted(choisis)))[:budget]


def echantillon(texte: str, budget: int = 5500) -> str:
    """Un texte sans plan (sous-titres) : des passages pris régulièrement du début à la fin."""
    if len(texte) <= budget:
        return texte
    blocs = morceaux(texte, 450)
    garder = max(1, budget // 470)
    pas = len(blocs) / garder
    return " […] ".join(blocs[int(i * pas)] for i in range(garder))[:budget]


# ---------------------------------------------------------------- vidéos YouTube (sous-titres)
# yt-dlp (paquet Ubuntu) ne sert qu'à lire la fiche de la vidéo (titre, liste des sous-titres) ; rien
# n'est téléchargé d'autre que le texte des sous-titres, qui passe par telecharger() (journal, sites
# interdits) comme le reste.

def est_youtube(url: str) -> bool:
    return bool(re.match(r"https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch|shorts/|live/)|youtu\.be/)", url, re.I))


def _choisir_piste(fiche: dict) -> tuple[str, str] | None:
    """(url json3, description) : sous-titres écrits en français, puis en anglais, puis automatiques dans
    la langue de la vidéo, puis automatiques en français ou en anglais."""
    subs, auto = fiche.get("subtitles") or {}, fiche.get("automatic_captions") or {}
    langue = (fiche.get("language") or "").split("-")[0]
    choix = [(subs, k, "sous-titres") for pref in ("fr", "en") for k in subs if k.split("-")[0] == pref]
    choix += [(auto, k, "transcription automatique") for k in (f"{langue}-orig", langue, "fr-orig", "en-orig")
              if k in auto]
    choix += [(auto, k, "transcription automatique traduite") for k in ("fr", "en") if k in auto]
    for source, cle, genre in choix:
        for f in source.get(cle, []):
            if f.get("ext") == "json3" and f.get("url"):
                return f["url"], f"{genre} ({cle.replace('-orig', '')})"
    return None


def video_youtube(url: str) -> dict:
    """{titre, chaine, duree (s), texte, piste, url} d'après les sous-titres. ErreurWeb sinon."""
    import shutil
    import subprocess
    verifier_site(url)
    if not shutil.which("yt-dlp"):
        raise ErreurWeb("yt-dlp n'est pas installé (sudo apt install yt-dlp)")
    try:
        r = subprocess.run(["yt-dlp", "-J", "--skip-download", "--no-warnings", "--no-playlist", url],
                           capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired as e:
        raise ErreurWeb("YouTube ne répond pas") from e
    if r.returncode != 0:
        journaliser(url, "fiche de la vidéo illisible")
        derniere = (r.stderr.strip().splitlines() or ["erreur inconnue"])[-1]
        raise ErreurWeb(f"yt-dlp n'a pas pu lire la vidéo ({derniere[:160]})")
    try:
        fiche = json.loads(r.stdout)
    except ValueError as e:
        raise ErreurWeb("réponse de yt-dlp illisible") from e
    journaliser(url, "fiche de la vidéo lue")
    piste = _choisir_piste(fiche)
    if not piste:
        raise ErreurWeb("cette vidéo n'a pas de sous-titres, je ne peux pas savoir ce qu'elle dit")
    brut, _ = telecharger(piste[0], delai=20)
    try:
        evenements = json.loads(brut).get("events", [])
    except ValueError as e:
        raise ErreurWeb("sous-titres illisibles") from e
    texte = " ".join(s.get("utf8", "") for ev in evenements for s in (ev.get("segs") or []))
    texte = re.sub(r"\[[^\]]{1,20}\]", " ", texte)          # [Musique], [Applaudissements]
    texte = re.sub(r"\s+", " ", texte).strip()
    if len(texte) < 50:
        raise ErreurWeb("les sous-titres de cette vidéo sont vides")
    return {"titre": fiche.get("title") or "vidéo", "chaine": fiche.get("channel") or fiche.get("uploader") or "",
            "duree": fiche.get("duration") or 0, "texte": texte, "piste": piste[1],
            "url": fiche.get("webpage_url") or url}


# ---------------------------------------------------------------- Wikipédia

def wikipedia(sujet: str, langue: str = "fr") -> dict | None:
    """Le résumé de l'article le plus proche : {titre, resume, url}, ou None."""
    base = f"https://{langue}.wikipedia.org"
    q = urllib.parse.urlencode({"action": "query", "list": "search", "srsearch": sujet, "format": "json",
                                "srlimit": 1, "srprop": ""})
    trouves = _json(f"{base}/w/api.php?{q}").get("query", {}).get("search", [])
    if not trouves:
        return None
    titre = trouves[0]["title"]
    d = _json(f"{base}/api/rest_v1/page/summary/{urllib.parse.quote(titre.replace(' ', '_'))}")
    resume = d.get("extract") or ""
    if not resume or d.get("type") == "disambiguation":
        return None
    return {"titre": d.get("title", titre), "resume": resume,
            "url": d.get("content_urls", {}).get("desktop", {}).get("page", f"{base}/wiki/{titre}")}


def premieres_phrases(texte: str, n: int = 3, maxi: int = 450) -> str:
    phrases = re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý0-9«])", texte.strip())
    sortie = ""
    for ph in phrases[:n]:
        if sortie and len(sortie) + len(ph) > maxi:
            break
        sortie = f"{sortie} {ph}".strip()
    return sortie


# ---------------------------------------------------------------- recherche

# SearXNG : le moteur de recherche installé sur le deck (Docker, 127.0.0.1 seulement), qui interroge
# lui-même plusieurs moteurs. Réglable dans config.json : "web": {"searxng": "http://127.0.0.1:8888"}
# ("" pour ne plus s'en servir). Installation : voir README, section Internet.
SEARXNG = "http://127.0.0.1:8888"


def rechercher_searxng(requete: str, n: int = 5, adresse: str | None = None) -> list[dict]:
    """Résultats de SearXNG (local) : [{titre, url, extrait, moteur}]. ErreurWeb s'il ne répond pas."""
    adresse = (SEARXNG if adresse is None else adresse).rstrip("/")
    if not adresse:
        raise ErreurWeb("SearXNG n'est pas configuré")
    url = adresse + "/search?" + urllib.parse.urlencode({"q": requete, "format": "json", "language": "fr-FR"})
    try:
        donnees = _json(url, delai=12)
    except ErreurWeb as e:
        raise ErreurWeb(f"SearXNG ne répond pas ({e})") from e
    resultats, vus = [], set()
    for r in donnees.get("results", []):
        lien = r.get("url") or ""
        if not lien.startswith("http") or lien in vus:
            continue
        vus.add(lien)
        resultats.append({"titre": re.sub(r"\s+", " ", r.get("title") or domaine(lien)).strip(), "url": lien,
                          "extrait": re.sub(r"\s+", " ", r.get("content") or "").strip(), "moteur": "SearXNG"})
        if len(resultats) >= n:
            break
    return resultats


def rechercher(requete: str, n: int = 5) -> list[dict]:
    """[{titre, url, extrait, moteur}] : SearXNG local d'abord, DuckDuckGo en secours."""
    probleme = None
    if SEARXNG:
        try:
            resultats = rechercher_searxng(requete, n)
            if resultats:
                return resultats
        except ErreurWeb as e:
            probleme = e
    try:
        return rechercher_duckduckgo(requete, n)
    except ErreurWeb as e:
        raise ErreurWeb(f"{probleme} ; et {e}" if probleme else str(e)) from e


def rechercher_duckduckgo(requete: str, n: int = 5) -> list[dict]:
    """Résultats DuckDuckGo (version « lite », sans pisteur ni publicité gardée) : [{titre, url, extrait}].
    Si DuckDuckGo demande une vérification anti-robot, on n'insiste pas (ErreurWeb)."""
    source, _ = telecharger("https://lite.duckduckgo.com/lite/?" + urllib.parse.urlencode({"q": requete, "kl": "fr-fr"}))
    if "result-link" not in source:
        if "anomaly" in source.lower() or "challenge" in source.lower():
            raise ErreurWeb("DuckDuckGo demande une vérification anti-robot ; réessaie plus tard")
        return []
    nettoie = lambda t: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", t or ""))).strip()
    resultats, courant = [], None
    for m in re.finditer(r"""<a[^>]*href="([^"]+)"[^>]*class=['"]result-link['"][^>]*>(.*?)</a>"""
                         r"""|<td class=['"]result-snippet['"]>(.*?)</td>""", source, re.S):
        if m.group(1):
            url = html.unescape(m.group(1))
            if "uddg=" in url:
                url = urllib.parse.unquote(re.search(r"uddg=([^&]+)", url).group(1))
            if url.startswith("//"):
                url = "https:" + url
            if "duckduckgo.com" in url or not url.startswith("http"):
                courant = None          # publicité ou lien d'aide
                continue
            courant = {"titre": nettoie(m.group(2)), "url": url, "extrait": "", "moteur": "DuckDuckGo"}
            resultats.append(courant)
        elif courant is not None and not courant["extrait"]:
            courant["extrait"] = nettoie(m.group(3))
        if len(resultats) >= n and resultats[-1]["extrait"]:
            break
    return resultats[:n]


def domaine(url: str) -> str:
    return urllib.parse.urlparse(url).netloc.removeprefix("www.")


# ---------------------------------------------------------------- actualités

def lire_flux(url: str, n: int = 5) -> list[dict]:
    """Les `n` derniers titres d'un flux RSS ou Atom : [{titre, lien, date, resume}]."""
    source, _ = telecharger(url)
    try:
        racine = ET.fromstring(source.encode("utf-8"))
    except ET.ParseError as e:
        raise ErreurWeb("flux illisible") from e
    articles = []
    atom = "{http://www.w3.org/2005/Atom}"
    for item in list(racine.iter("item")) + list(racine.iter(atom + "entry")):
        titre = (item.findtext("title") or item.findtext(atom + "title") or "").strip()
        lien = item.findtext("link") or ""
        if not lien:
            l = item.find(atom + "link")
            lien = l.get("href", "") if l is not None else ""
        date_txt = item.findtext("pubDate") or item.findtext(atom + "updated") or ""
        try:
            date = parsedate_to_datetime(date_txt) if "," in date_txt else None
        except (TypeError, ValueError):
            date = None
        resume = item.findtext("description") or item.findtext(atom + "summary") or ""
        resume = html.unescape(re.sub(r"<[^>]+>", " ", resume))
        if titre:
            articles.append({"titre": re.sub(r"\s+", " ", html.unescape(titre)).strip(), "lien": lien.strip(), "date": date,
                             "resume": re.sub(r"\s+", " ", resume).strip()[:300]})
        if len(articles) >= n:
            break
    return articles


def actualites(flux: dict[str, str] | None = None, n: int = 3) -> tuple[dict[str, list[dict]], list[str]]:
    """{source: titres} pour chaque flux, et les erreurs. Les flux sont lus en parallèle."""
    import threading
    flux = flux or FLUX_PAR_DEFAUT
    sortie, erreurs, verrou = {}, [], threading.Lock()

    def un(nom, url):
        try:
            titres = lire_flux(url, n)
            with verrou:
                sortie[nom] = titres
        except ErreurWeb as e:
            with verrou:
                erreurs.append(f"{nom} : {e}")

    fils = [threading.Thread(target=un, args=kv, daemon=True) for kv in flux.items()]
    for f in fils:
        f.start()
    for f in fils:
        f.join(15)
    return {nom: sortie[nom] for nom in flux if nom in sortie}, erreurs


if __name__ == "__main__":
    ordre, reste = (sys.argv[1] if len(sys.argv) > 1 else "actus"), " ".join(sys.argv[2:])
    if ordre == "wiki":
        print(wikipedia(reste))
    elif ordre == "cherche":
        for r in rechercher(reste):
            print(r)
    elif ordre == "page":
        p = lire_page(reste)
        print(p["titre"], "\n", p["texte"][:1500])
    else:
        sources, erreurs = actualites()
        for nom, titres in sources.items():
            print(f"== {nom}")
            for t in titres:
                print("  -", t["titre"])
        print(erreurs)
