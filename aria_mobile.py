"""
aria_mobile.py — ARIA sur le téléphone, ARIA restant sur le PC.

Un petit serveur web (bibliothèque standard uniquement) lancé par aria_qt.py :
le téléphone, sur le même Wi-Fi, ouvre une page qui montre le visage animé,
la conversation, et joue la voix de Piper. On peut écrire à ARIA depuis le téléphone.

Sécurité : ARIA a accès aux mails, à l'agenda et au PC. Tout passe donc par un
jeton aléatoire (fichier ~/.local/share/cyberdeck/mobile_jeton, droits 0600) :
l'adresse avec le jeton n'est montrée que dans la fenêtre d'ARIA (texte + QR code),
le téléphone la garde ensuite dans un cookie. C'est du HTTP en clair : à n'utiliser
que sur le Wi-Fi de la maison (ou un VPN), jamais ouvert sur internet.

Réglages dans config.json :  "mobile": {"actif": true, "port": 8765}
"""

from __future__ import annotations

import hmac
import io
import json
import os
import queue
import secrets
import socket
import threading
import time
import wave
from collections import OrderedDict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DOSSIER = Path.home() / ".local" / "share" / "cyberdeck"
FICHIER_JETON = DOSSIER / "mobile_jeton"
DOSSIER_VISAGE = DOSSIER / "visage"
IMAGES_VISAGE = {"bouche_0.png", "bouche_1.png", "bouche_2.png", "bouche_3.png", "cligne.png"}
COOKIE = "aria_mobile"


def lire_jeton() -> str:
    """Jeton du téléphone : créé au premier lancement, lisible par toi seul."""
    DOSSIER.mkdir(parents=True, exist_ok=True)
    if FICHIER_JETON.exists():
        jeton = FICHIER_JETON.read_text().strip()
        if len(jeton) >= 32:
            return jeton
    jeton = secrets.token_urlsafe(32)
    fd = os.open(FICHIER_JETON, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(jeton)
    return jeton


def adresse_locale() -> str:
    """Adresse du PC sur le réseau de la maison (sans rien envoyer dehors)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.1.1", 9))   # UDP : aucun paquet n'est envoyé, on lit juste l'interface choisie
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def adresse_tailscale() -> tuple[str | None, str | None]:
    """(nom HTTPS du PC sur Tailscale ou None, adresse 100.x ou None). Rien si Tailscale est absent."""
    import shutil
    import subprocess
    if not shutil.which("tailscale"):
        return None, None
    try:
        sortie = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=4)
        etat = json.loads(sortie.stdout or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, None
    if etat.get("BackendState") != "Running":
        return None, None
    certificats = etat.get("CertDomains") or []
    ips = [ip for ip in (etat.get("Self") or {}).get("TailscaleIPs", []) if "." in ip]
    return (certificats[0] if certificats else None), (ips[0] if ips else None)


def en_wav(donnees: bytes, frequence: int, canaux: int) -> bytes:
    tampon = io.BytesIO()
    with wave.open(tampon, "wb") as w:
        w.setnchannels(canaux)
        w.setsampwidth(2)
        w.setframerate(frequence)
        w.writeframes(donnees)
    return tampon.getvalue()


class ServeurMobile:
    def __init__(self, reglages: dict, nom_ia: str, recevoir, transcrire=None):
        """recevoir(texte) : appelé quand le téléphone envoie un message.
        transcrire(pcm_int16_16khz) -> texte : la reconnaissance vocale du PC (Whisper), ou None."""
        self.transcrire = transcrire
        self._verrou_micro = threading.Lock()
        self.au_connexion = None   # appelé (dans un fil) à chaque ouverture de la page sur le téléphone
        self.port = int(reglages.get("port", 8765))
        self.nom_ia = nom_ia
        self.recevoir = recevoir
        self.jeton = lire_jeton()
        self.hote = adresse_locale()
        self._clients: list[queue.Queue] = []
        self._verrou = threading.Lock()
        self._historique: deque = deque(maxlen=150)
        self._audios: OrderedDict[int, bytes] = OrderedDict()
        self._num_audio = 0
        self._etat = {"encours": None, "activite": ""}
        self._serveur: ThreadingHTTPServer | None = None

    # -- adresse à montrer dans la fenêtre d'ARIA ------------------------------
    def url(self) -> str:
        """Partout via Tailscale si possible : HTTPS (« sudo tailscale serve --bg 8765 », le micro marche),
        sinon l'adresse 100.x de Tailscale ; à défaut, le Wi-Fi de la maison."""
        nom_https, ip_tailscale = adresse_tailscale()
        if nom_https:
            return f"https://{nom_https}/?t={self.jeton}"
        if ip_tailscale:
            return f"http://{ip_tailscale}:{self.port}/?t={self.jeton}"
        return f"http://{self.hote}:{self.port}/?t={self.jeton}"

    def qr_png(self) -> bytes | None:
        try:
            import segno
        except ImportError:
            return None
        tampon = io.BytesIO()
        segno.make(self.url(), error="m").save(tampon, kind="png", scale=4, border=2,
                                               dark="#000", light="#fff")
        return tampon.getvalue()

    # -- ce que dit ARIA (appelé depuis aria_qt / aria_voix) -------------------
    def _diffuser(self, evenement: dict, garder: bool = False, dernier_seulement: bool = False) -> None:
        donnees = json.dumps(evenement, ensure_ascii=False)
        with self._verrou:
            if garder:
                self._historique.append(donnees)
            # La voix ne va qu'à la page ouverte en dernier : deux pages (onglet Safari + icône) = son doublé.
            for q in (self._clients[-1:] if dernier_seulement else list(self._clients)):
                try:
                    q.put_nowait(donnees)
                except queue.Full:
                    pass

    def ligne(self, html_ligne: str) -> None:
        self._diffuser({"t": "ligne", "html": html_ligne}, garder=True)

    def en_cours(self, html_ligne: str | None) -> None:
        self._etat["encours"] = html_ligne
        self._diffuser({"t": "encours", "html": html_ligne})

    def activite(self, message: str) -> None:
        self._etat["activite"] = message
        self._diffuser({"t": "activite", "texte": message})

    def effacer(self) -> None:
        with self._verrou:
            self._historique.clear()
        self._diffuser({"t": "effacer"})

    def connecte(self) -> bool:
        """Une page est ouverte sur le téléphone en ce moment."""
        return bool(self._clients)

    def audio(self, donnees: bytes, frequence: int, canaux: int, generation: int) -> None:
        """Un morceau de voix de Piper : le téléphone le joue s'il est connecté."""
        if not self._clients:
            return
        with self._verrou:
            self._num_audio += 1
            num = self._num_audio
            self._audios[num] = en_wav(donnees, frequence, canaux)
            while len(self._audios) > 40:
                self._audios.popitem(last=False)
        self._diffuser({"t": "audio", "id": num, "gen": generation}, dernier_seulement=True)

    def transcrire_enregistrement(self, son: bytes) -> tuple[str, str]:
        """(texte, erreur) : décode l'enregistrement du téléphone avec ffmpeg, puis Whisper."""
        import subprocess
        import tempfile
        if self.transcrire is None:
            return "", "La reconnaissance vocale du PC n'est pas prête."
        with tempfile.NamedTemporaryFile(suffix=".audio") as f:
            f.write(son)
            f.flush()
            try:
                pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", f.name, "-f", "s16le",
                                      "-ac", "1", "-ar", "16000", "pipe:1"],
                                     capture_output=True, timeout=30).stdout
            except (OSError, subprocess.SubprocessError):
                return "", "ffmpeg n'a pas pu lire l'enregistrement."
        if len(pcm) < 16000:   # moins d'une demi-seconde
            return "", "Je n'ai rien entendu."
        with self._verrou_micro:   # une transcription à la fois
            try:
                texte = (self.transcrire(pcm) or "").strip()
            except Exception as e:
                return "", f"Erreur de transcription : {e}"
        return texte, "" if texte else "Je n'ai pas compris."

    # -- serveur ---------------------------------------------------------------
    def demarrer(self) -> None:
        mobile = self

        class Gestion(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _cookie_ok(self) -> bool:
                for morceau in self.headers.get("Cookie", "").split(";"):
                    nom, _, valeur = morceau.strip().partition("=")
                    if nom == COOKIE and hmac.compare_digest(valeur, mobile.jeton):
                        return True
                return False

            def _repondre(self, code: int, corps: bytes, type_: str, entetes: dict | None = None):
                self.send_response(code)
                self.send_header("Content-Type", type_)
                self.send_header("Content-Length", str(len(corps)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                for k, v in (entetes or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(corps)

            def _refus(self):
                self._repondre(403, "Accès refusé : scanne le QR code affiché par ARIA.".encode(),
                               "text/plain; charset=utf-8")

            def do_GET(self):
                url = urlparse(self.path)
                if url.path == "/":
                    t = parse_qs(url.query).get("t", [""])[0]
                    if t and hmac.compare_digest(t, mobile.jeton):
                        # Le jeton passe dans un cookie et disparaît de l'adresse.
                        self._repondre(303, b"", "text/plain", {
                            "Location": "/",
                            "Set-Cookie": f"{COOKIE}={mobile.jeton}; Path=/; HttpOnly; SameSite=Strict; "
                                          "Max-Age=31536000"})
                        return
                    if not self._cookie_ok():
                        return self._refus()
                    page = PAGE.replace("__NOM__", json.dumps(mobile.nom_ia)).encode()
                    return self._repondre(200, page, "text/html; charset=utf-8")
                # Fichiers techniques sans rien de personnel : servis sans cookie
                # (le navigateur les relit parfois tout seul, hors de la page).
                if url.path == "/sw.js":
                    return self._repondre(200, SERVICE_WORKER.encode(), "text/javascript; charset=utf-8",
                                          {"Service-Worker-Allowed": "/"})
                if url.path == "/manifest.webmanifest":
                    manifeste = {"name": mobile.nom_ia, "short_name": mobile.nom_ia, "start_url": "/",
                                 "display": "standalone", "background_color": "#05080d", "theme_color": "#05080d",
                                 "icons": [{"src": "/visage/bouche_0.png", "sizes": "512x512", "type": "image/png"}]}
                    return self._repondre(200, json.dumps(manifeste).encode(), "application/manifest+json")
                if not self._cookie_ok():
                    return self._refus()
                if url.path == "/push/cle":
                    try:
                        import aria_push
                        cle = aria_push.cle_publique()
                    except Exception:
                        cle = ""
                    return self._repondre(200, json.dumps({"cle": cle}).encode(), "application/json")
                if url.path.startswith("/visage/"):
                    nom = url.path[len("/visage/"):]
                    fichier = DOSSIER_VISAGE / nom
                    if nom in IMAGES_VISAGE and fichier.is_file():
                        return self._repondre(200, fichier.read_bytes(), "image/png")
                    return self._repondre(404, b"", "text/plain")
                if url.path.startswith("/audio/"):
                    try:
                        num = int(url.path[len("/audio/"):].removesuffix(".wav"))
                    except ValueError:
                        num = -1
                    donnees = mobile._audios.get(num)
                    if donnees is None:
                        return self._repondre(404, b"", "text/plain")
                    return self._repondre(200, donnees, "audio/wav")
                if url.path == "/evenements":
                    return self._flux()
                self._repondre(404, b"", "text/plain")

            def do_POST(self):
                if not self._cookie_ok():
                    return self._refus()
                if urlparse(self.path).path == "/ecoute":
                    return self._ecoute()
                if urlparse(self.path).path == "/push/abonnement":
                    taille = min(int(self.headers.get("Content-Length", 0) or 0), 4000)
                    try:
                        import aria_push
                        ok = aria_push.abonner(json.loads(self.rfile.read(taille) or b"{}"))
                        if ok:
                            aria_push.envoyer(mobile.nom_ia, "Les notifications sont activées. "
                                              "Je te préviendrai ici même page fermée.")
                    except Exception:
                        ok = False
                    return self._repondre(200 if ok else 400, json.dumps({"ok": ok}).encode(), "application/json")
                if urlparse(self.path).path != "/dire":
                    return self._refus()
                taille = min(int(self.headers.get("Content-Length", 0) or 0), 4000)
                try:
                    texte = json.loads(self.rfile.read(taille) or b"{}").get("texte", "")
                except (ValueError, AttributeError):
                    texte = ""
                texte = str(texte).strip()[:2000]
                if texte:
                    mobile.recevoir(texte)
                self._repondre(204, b"", "text/plain")

            def _ecoute(self):
                """Le micro du téléphone : un enregistrement (mp4/webm) -> texte par le Whisper du PC."""
                taille = int(self.headers.get("Content-Length", 0) or 0)
                if not 0 < taille <= 8_000_000:
                    return self._repondre(413, b"{}", "application/json")
                son = self.rfile.read(taille)
                texte, erreur = mobile.transcrire_enregistrement(son)
                if texte:
                    mobile.recevoir(texte)
                corps = json.dumps({"texte": texte, "erreur": erreur}, ensure_ascii=False).encode()
                self._repondre(200, corps, "application/json; charset=utf-8")

            def _flux(self):
                q: queue.Queue = queue.Queue(maxsize=500)
                with mobile._verrou:
                    passe = list(mobile._historique)
                    mobile._clients.append(q)
                if mobile.au_connexion:   # ex. le point du matin quand le téléphone s'ouvre
                    threading.Thread(target=mobile.au_connexion, daemon=True).start()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()
                    debut = [json.dumps({"t": "effacer"})] + passe + [
                        json.dumps({"t": "encours", "html": mobile._etat["encours"]}),
                        json.dumps({"t": "activite", "texte": mobile._etat["activite"]})]
                    for d in debut:
                        self.wfile.write(f"data: {d}\n\n".encode())
                    self.wfile.flush()
                    while True:
                        try:
                            d = q.get(timeout=15)
                            self.wfile.write(f"data: {d}\n\n".encode())
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")   # garde la connexion ouverte
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    with mobile._verrou:
                        if q in mobile._clients:
                            mobile._clients.remove(q)
                    self.close_connection = True

        ThreadingHTTPServer.daemon_threads = True
        self._serveur = ThreadingHTTPServer(("0.0.0.0", self.port), Gestion)
        threading.Thread(target=self._serveur.serve_forever, daemon=True).start()

    def arreter(self) -> None:
        if self._serveur:
            self._serveur.shutdown()


SERVICE_WORKER = r"""
// Notifications d'ARIA, même page fermée (Web Push).
self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) { d = {texte: e.data ? e.data.text() : ''}; }
  e.waitUntil(self.registration.showNotification(d.titre || 'ARIA',
    {body: d.texte || '', icon: '/visage/bouche_0.png', tag: 'aria-' + Date.now()}));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(clients.matchAll({type: 'window'}).then(fenetres => {
    for (const f of fenetres) if ('focus' in f) return f.focus();
    return clients.openWindow('/');
  }));
});
"""

PAGE = r"""<!DOCTYPE html>
<html lang="fr"><head>
<meta charset="utf-8">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="apple-touch-icon" href="/visage/bouche_0.png">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="theme-color" content="#05080d">
<title>ARIA</title>
<style>
  :root { --cyan:#3ee6ff; --fond:#05080d; --texte:#d7e3ea; }
  * { box-sizing:border-box; }
  html,body { margin:0; height:100%; background:var(--fond); color:var(--texte);
    font:15px/1.4 -apple-system, "SF Mono", Menlo, monospace; }
  body { display:flex; flex-direction:column; height:100dvh;
    padding:env(safe-area-inset-top) 0 env(safe-area-inset-bottom); }
  #haut { position:relative; flex:0 0 auto; display:flex; justify-content:center; padding:8px 0 4px; }
  #visage { width:min(62vw, 34vh); aspect-ratio:1; border-radius:50%; overflow:hidden;
    box-shadow:0 0 24px rgba(62,230,255,.35); background:#000; position:relative; }
  #visage img { position:absolute; inset:0; width:100%; height:100%; object-fit:cover; visibility:hidden; }
  #visage img.on { visibility:visible; }
  #son { position:absolute; right:10px; top:10px; background:#10202a; color:var(--cyan);
    border:1px solid var(--cyan); border-radius:16px; padding:6px 10px; font:inherit; }
  #cloche { position:absolute; left:10px; top:10px; background:#10202a; color:var(--cyan);
    border:1px solid var(--cyan); border-radius:16px; padding:6px 10px; font:inherit; }
  #cloche.actif { opacity:.45; }
  #son.attend { background:var(--cyan); color:#001; animation:pulse 1.2s infinite; }
  #activite { text-align:center; color:#7f97a5; min-height:1.4em; font-size:13px; }
  #discussion { flex:1 1 auto; overflow-y:auto; padding:6px 12px; -webkit-overflow-scrolling:touch; }
  #discussion div { white-space:pre-wrap; word-wrap:break-word; margin:2px 0; }
  #encours { color:var(--cyan); }
  form { flex:0 0 auto; display:flex; gap:6px; padding:8px; border-top:1px solid #12303c; }
  #saisie { flex:1; background:#0b141b; color:var(--texte); border:1px solid #1d4352; border-radius:18px;
    padding:9px 14px; font:16px -apple-system, sans-serif; }
  button[type=submit] { background:var(--cyan); color:#001; border:0; border-radius:18px; padding:0 16px;
    font-weight:bold; }
  #micro { background:#10202a; color:var(--cyan); border:1px solid var(--cyan); border-radius:18px;
    padding:0 14px; font-size:18px; }
  #micro.ecoute { background:#ff3b6b; color:#fff; border-color:#ff3b6b; animation:pulse 1s infinite; }
  #micro.attente { opacity:.5; }
  @keyframes pulse { 50% { box-shadow:0 0 0 8px rgba(255,59,107,.25); } }
  a { color:var(--cyan); }
</style></head>
<body>
<div id="haut">
  <div id="visage">
    <img id="b0" class="on" src="/visage/bouche_0.png" alt="">
    <img id="b1" src="/visage/bouche_1.png" alt="">
    <img id="b2" src="/visage/bouche_2.png" alt="">
    <img id="b3" src="/visage/bouche_3.png" alt="">
    <img id="cl" src="/visage/cligne.png" alt="">
  </div>
  <button id="son">🔇 Son</button>
  <button id="cloche" title="Notifications">🔔</button>
</div>
<div id="activite"></div>
<div id="discussion"><div id="encours"></div></div>
<form id="f"><button type="button" id="micro" title="Parler">🎤</button>
<input id="saisie" autocomplete="off" placeholder="Parle à ARIA…">
<button type="submit">➤</button></form>
<script>
const NOM = __NOM__;
document.title = NOM;
const disc = document.getElementById('discussion'), encours = document.getElementById('encours');
const imgs = ['b0','b1','b2','b3'].map(id => document.getElementById(id));
const cligne = document.getElementById('cl'), btnSon = document.getElementById('son');
let ctx = null, analyseur = null, prochain = 0, genCourante = -1, sources = [];

function enBas() { disc.scrollTop = disc.scrollHeight; }
function ajouter(html) {
  const d = document.createElement('div'); d.innerHTML = html;
  disc.insertBefore(d, encours); enBas();
}

// --- le son : sur iPhone il faut un premier toucher pour l'autoriser ---------
function activerSon() {
  if (!ctx) {
    ctx = new (window.AudioContext || window.webkitAudioContext)();
    analyseur = ctx.createAnalyser(); analyseur.fftSize = 512;
    analyseur.connect(ctx.destination);
  }
  ctx.resume();
  const b = ctx.createBuffer(1, 1, 22050), s = ctx.createBufferSource();   // débloque iOS
  s.buffer = b; s.connect(ctx.destination); s.start(0);
  btnSon.textContent = '🔊'; btnSon.style.opacity = .5; btnSon.classList.remove('attend');
  const enAttente = enAttenteSon.splice(0);   // ce qu'ARIA a dit avant le premier toucher (le point du matin)
  enAttente.forEach(([id, gen]) => jouer(id, gen));
}
btnSon.onclick = activerSon;
const enAttenteSon = [];

const dejaJoues = new Set();   // un même morceau de voix n'est jamais joué deux fois
async function jouer(id, gen) {
  if (dejaJoues.has(id)) return;
  if (ctx) dejaJoues.add(id);
  if (!ctx) {                          // iPhone : le son attend un premier toucher
    enAttenteSon.push([id, gen]);
    if (enAttenteSon.length > 30) enAttenteSon.shift();
    btnSon.textContent = '🔇 Touche pour écouter'; btnSon.classList.add('attend');
    return;
  }
  if (gen !== genCourante) {          // « tais-toi » sur le PC : on coupe ce qui reste
    if (genCourante !== -1 && gen > genCourante) { sources.forEach(s => { try { s.stop(); } catch(e){} }); sources = []; prochain = 0; }
    genCourante = gen;
  }
  try {
    const r = await fetch('/audio/' + id + '.wav', {credentials:'same-origin'});
    if (!r.ok) return;
    const buf = await ctx.decodeAudioData(await r.arrayBuffer());
    const s = ctx.createBufferSource(); s.buffer = buf; s.connect(analyseur);
    const debut = Math.max(ctx.currentTime + 0.05, prochain);
    s.start(debut); prochain = debut + buf.duration;
    sources.push(s); s.onended = () => { sources = sources.filter(x => x !== s); };
  } catch (e) {}
}

// --- la bouche suit le volume, comme sur le PC -------------------------------
const donnees = new Uint8Array(512);
function niveau() {
  if (!analyseur) return 0;
  analyseur.getByteTimeDomainData(donnees);
  let somme = 0; for (const v of donnees) { const x = (v - 128) / 128; somme += x * x; }
  return Math.min(1, Math.sqrt(somme / donnees.length) * 3.2);
}
let clignement = 0, prochainCligne = performance.now() + 3000;
function image() {
  const n = niveau(), t = performance.now();
  const b = n < 0.06 ? 0 : n < 0.2 ? 1 : n < 0.42 ? 2 : 3;
  if (t > prochainCligne) { clignement = t + 140; prochainCligne = t + 2500 + Math.random() * 4000; }
  const cl = t < clignement && b === 0;
  imgs.forEach((im, i) => im.classList.toggle('on', !cl && i === b));
  cligne.classList.toggle('on', cl);
  requestAnimationFrame(image);
}
requestAnimationFrame(image);

// --- ce que dit ARIA ----------------------------------------------------------
function connecter() {
  const es = new EventSource('/evenements');
  es.onmessage = m => {
    const e = JSON.parse(m.data);
    if (e.t === 'ligne') ajouter(e.html);
    else if (e.t === 'encours') { encours.innerHTML = e.html ? NOM + ' › ' + e.html : ''; enBas(); }
    else if (e.t === 'activite') document.getElementById('activite').innerHTML = e.texte || '';
    else if (e.t === 'effacer') { [...disc.children].forEach(c => { if (c !== encours) c.remove(); }); }
    else if (e.t === 'audio') jouer(e.id, e.gen);
  };
  es.onerror = () => { es.close(); setTimeout(connecter, 3000); };
}
connecter();

document.getElementById('f').onsubmit = ev => {
  ev.preventDefault();
  if (!ctx) activerSon();
  const champ = document.getElementById('saisie'), texte = champ.value.trim();
  if (!texte) return;
  champ.value = '';
  fetch('/dire', {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json'},
                  body: JSON.stringify({texte})});
};

// --- notifications, même page fermée (iPhone : depuis l'icône d'écran d'accueil) ---
const cloche = document.getElementById('cloche');
let inscription = null;
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').then(r => {
    inscription = r;
    return r.pushManager ? r.pushManager.getSubscription() : null;
  }).then(a => { if (a && Notification.permission === 'granted') cloche.classList.add('actif'); })
    .catch(() => {});
}
function b64(cle) {
  const s = (cle + '='.repeat((4 - cle.length % 4) % 4)).replace(/-/g, '+').replace(/_/g, '/');
  return Uint8Array.from(atob(s), c => c.charCodeAt(0));
}
cloche.onclick = async () => {
  const autonome = window.navigator.standalone || matchMedia('(display-mode: standalone)').matches;
  if (!('Notification' in window) || !inscription || !inscription.pushManager) {
    dire(autonome ? 'Notifications indisponibles sur cet appareil (iOS 16.4 minimum).'
                  : 'Ouvre ARIA depuis son icône d’écran d’accueil pour activer les notifications.');
    return;
  }
  if (await Notification.requestPermission() !== 'granted') {
    dire('Notifications refusées : Réglages › Notifications › ' + NOM + '.'); return;
  }
  try {
    const {cle} = await (await fetch('/push/cle', {credentials: 'same-origin'})).json();
    const abonnement = await inscription.pushManager.subscribe({userVisibleOnly: true,
                                                                 applicationServerKey: b64(cle)});
    const r = await fetch('/push/abonnement', {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify(abonnement)});
    if ((await r.json()).ok) { cloche.classList.add('actif'); dire('Notifications activées.'); }
    else dire('Abonnement refusé.');
  } catch (e) { dire('Abonnement impossible : ' + e.message); }
};

// --- le micro : un toucher pour parler, un second pour envoyer (HTTPS obligatoire) ---
const micro = document.getElementById('micro');
let enregistreur = null, morceaux = [], flux = null;
function etatMicro(e) { micro.className = e; micro.textContent = e === 'attente' ? '…' : '🎤'; }
function dire(msg) { document.getElementById('activite').textContent = msg; }
micro.onclick = async () => {
  if (!ctx) activerSon();
  if (enregistreur && enregistreur.state === 'recording') { enregistreur.stop(); return; }
  if (micro.className === 'attente') return;
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    dire('Micro indisponible : ouvre ARIA par son adresse https.'); return;
  }
  try {
    flux = flux || await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true}});
  } catch (e) { dire('Micro refusé : autorise-le dans les réglages de Safari.'); return; }
  const type = ['audio/mp4', 'audio/webm;codecs=opus', 'audio/webm'].find(t => MediaRecorder.isTypeSupported(t)) || '';
  enregistreur = new MediaRecorder(flux, type ? {mimeType: type} : undefined);
  morceaux = [];
  enregistreur.ondataavailable = e => { if (e.data.size) morceaux.push(e.data); };
  enregistreur.onstop = async () => {
    // on rend le micro tout de suite : micro ouvert, iOS bascule en mode appel (écho, son bizarre)
    flux.getTracks().forEach(t => t.stop()); flux = null;
    etatMicro('attente'); dire('Je transcris…');
    try {
      const r = await fetch('/ecoute', {method:'POST', credentials:'same-origin',
                                        body: new Blob(morceaux, {type: enregistreur.mimeType})});
      const j = await r.json();
      if (j.erreur) dire(j.erreur);
    } catch (e) { dire('Envoi impossible.'); }
    etatMicro('');
  };
  enregistreur.start();
  etatMicro('ecoute'); dire('Je t’écoute… touche 🎤 pour envoyer.');
  setTimeout(() => { if (enregistreur.state === 'recording') enregistreur.stop(); }, 30000);
};
</script>
</body></html>
"""
