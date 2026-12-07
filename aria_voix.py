#!/usr/bin/env python3
"""
ARIA — la voix : parler (Piper) et écouter (faster-whisper). Aucun affichage ici.

Tout tourne sur le processeur, sans internet (une fois les modèles téléchargés).
Installation : ./installer_voix.sh   (crée .venv/ et télécharge les modèles)

  Parole : le texte est découpé en phrases ; chaque phrase est transformée en son
           par Piper, puis jouée par « aplay ». Tout se passe dans un fil séparé :
           ARIA continue d'écrire à l'écran pendant qu'elle parle.
  Écoute : « arecord » enregistre le micro ; on s'arrête après un silence.
           faster-whisper transforme ensuite l'enregistrement en texte.

Si quelque chose manque (bibliothèque, modèle, micro…), ARIA le dit et continue
de fonctionner au clavier : la voix est un bonus, jamais une obligation.
"""

import difflib
import queue
import re
import unicodedata
from collections import deque
import shutil
import subprocess
import threading
import time
from array import array
from pathlib import Path

DOSSIER_MODELES = Path.home() / ".local" / "share" / "cyberdeck" / "voix"


# --------------------------------------------------------------------------
# Préparer le texte pour la synthèse vocale
# --------------------------------------------------------------------------

REMPLACEMENTS = [
    (r"\s*\([^)]*[:/_][^)]*\)", ""),      # détails techniques : « (llama3.2:3b) » n'est pas lu
    (r"(\d)\s*%", r"\1 pour cent"),
    (r"(\d)\s*°\s*C", r"\1 degrés"),
    (r"(\d)\s*Go\b", r"\1 gigaoctets"),
    (r"(\d)\s*h\s*(\d\d)\s*min", r"\1 heures \2"),
    (r"(\d)\s*min\b", r"\1 minutes"),
    (r"\bstp\b", "s'il te plaît"),
]


LEET = str.maketrans("0134578", "oieastb")


def franciser(mot: str) -> str:
    """Écrit un mot « à la française » pour que la voix (française) le lise bien.
    « Jerry » est reconnu comme de l'anglais et lu avec un r anglais que la voix ne sait pas
    dire (elle bafouille « Djé ») ; « Jéri » est lu avec un vrai r français.
    jerry -> jery (lettres doublées) -> jeri (y final) -> Jéri (e devant consonne + voyelle)."""
    m = mot.lower()
    m = re.sub(r"([bcdfghjklmnpqrstvwxz])\1", r"\1", m)      # rr -> r, ll -> l…
    m = re.sub(r"y$", "i", m)                                # jery -> jeri
    m = re.sub(r"e(?=[bcdfgjklmnpqrstvz][aeiouy])", "é", m)   # jeri -> jéri
    return m.capitalize()


def prononciation_devinee(nom: str) -> str:
    """« j3rry » -> « Jéri » : un pseudo avec des chiffres à la place des lettres,
    réécrit à la française. Un nom sans chiffre (ou fait que de chiffres) est rendu tel quel."""
    if any(c.isdigit() for c in nom) and any(c.isalpha() for c in nom):
        return franciser(nom.translate(LEET))
    return nom


def prononciation_utilisateur(memoire: dict) -> str:
    """Comment la voix doit dire le nom de l'utilisateur (« j3rry » -> « Jéri »)."""
    nom = memoire.get("utilisateur") or "opérateur"
    choisie = memoire.get("prononciation")
    if choisie and choisie.lower().endswith("y"):
        # « Jerry », « Tony »… : lus comme de l'anglais, avec un r que la voix française
        # ne sait pas dire (elle bafouille « Djé »). On les réécrit : Jerry -> Jéri.
        choisie = franciser(choisie)
    return choisie or prononciation_devinee(nom)


def texte_a_dire(texte: str) -> str:
    """Enlève ce qui ne se prononce pas (émojis, symboles) et écrit en toutes lettres
    ce que Piper lirait mal (« 85 % » -> « 85 pour cent »)."""
    for motif, remplacement in REMPLACEMENTS:
        texte = re.sub(motif, remplacement, texte, flags=re.IGNORECASE)
    # On ne garde que les lettres, chiffres, espaces et la ponctuation utile.
    texte = "".join(c for c in texte if c.isalnum() or c.isspace() or c in ".,;:!?'’-()«»\"")
    return " ".join(texte.split())


class DecoupeurPhrases:
    """Reçoit le texte morceau par morceau (streaming) et rend les phrases complètes :
    ARIA peut commencer à prononcer la première phrase pendant que le modèle écrit la suite."""

    FIN = re.compile(r"[.!?…]+[»\"']?\s+")

    def __init__(self):
        self.tampon = ""

    def ajouter(self, morceau: str) -> list[str]:
        self.tampon += morceau
        phrases = []
        while True:
            m = self.FIN.search(self.tampon)
            if not m:
                return phrases
            phrases.append(self.tampon[:m.end()].strip())
            self.tampon = self.tampon[m.end():]

    def fin(self) -> list[str]:
        reste, self.tampon = self.tampon.strip(), ""
        return [reste] if reste else []


# --------------------------------------------------------------------------
# Parler (Piper)
# --------------------------------------------------------------------------

class Parole:
    # Autres endroits où jouer la voix (le téléphone, aria_mobile) : f(octets_int16, frequence, canaux, generation)
    ecouteurs: list = []
    # La voix suit l'appareil : renvoie faux quand on parle depuis le téléphone (réglé par aria_qt).
    joue_sur_pc = staticmethod(lambda: True)

    def __init__(self, reglages: dict):
        self.nom_voix = reglages.get("voix_piper", "fr_FR-siwis-medium")
        self.vitesse = reglages.get("vitesse_parole", 1.0)   # 1.2 = plus lent, 0.8 = plus rapide
        self.lecteur = reglages.get("lecteur", "aplay")
        self.actif = reglages.get("parler", True)            # « tais-toi » / « reparle »
        self._voix = None
        self._file: queue.Queue = queue.Queue()
        self._generation = 0             # augmente à chaque « tais-toi » : les phrases en cours sont abandonnées
        self._processus = None
        self._occupee = threading.Event()
        # Comment dire certains mots : {"j3rry": "Jerry"} (réglé par ARIA, commande « prononce mon nom »)
        self.prononciations: dict[str, str] = {}
        # Volume de ce qui est joué, tranche par tranche de 40 ms : (heure de lecture, niveau 0-1).
        # Sert au visage de l'interface Qt (lèvres synchronisées) ; inutile ailleurs.
        self._enveloppe: deque = deque(maxlen=3000)
        self._fin_enveloppe = 0.0

    def niveau(self) -> float:
        """Volume de la voix à cet instant (0 = silence, 1 = fort)."""
        maintenant = time.time()
        while self._enveloppe and self._enveloppe[0][0] < maintenant - 0.04:
            self._enveloppe.popleft()
        if self._enveloppe and self._enveloppe[0][0] <= maintenant:
            return self._enveloppe[0][1]
        return 0.0

    def _noter_enveloppe(self, donnees: bytes, frequence: int, canaux: int) -> None:
        echantillons = array("h")
        echantillons.frombytes(donnees[: len(donnees) // 2 * 2])
        pas = max(1, int(frequence * canaux * 0.04))
        debut = max(time.time() + 0.08, self._fin_enveloppe)   # ~80 ms de latence d'aplay
        for i in range(0, len(echantillons), pas):
            bloc = echantillons[i:i + pas]
            moyenne = (sum(x * x for x in bloc) / len(bloc)) ** 0.5 if bloc else 0.0
            self._enveloppe.append((debut, min(1.0, moyenne / 5000.0)))
            debut += pas / (frequence * canaux)
        self._fin_enveloppe = debut

    def charger(self) -> str | None:
        """Charge la voix. None si tout va bien, sinon la raison."""
        try:
            try:
                from piper_tts import PiperVoice, SynthesisConfig
            except ImportError:
                from piper import PiperVoice, SynthesisConfig
        except ImportError:
            return "Piper n'est pas installé (./installer_voix.sh)"
        if shutil.which(self.lecteur) is None:
            return f"lecteur audio « {self.lecteur} » absent (sudo apt install alsa-utils)"
        modele = DOSSIER_MODELES / f"{self.nom_voix}.onnx"
        if not modele.exists():
            return f"voix « {self.nom_voix} » absente (./installer_voix.sh)"
        try:
            self._voix = PiperVoice.load(modele)
        except Exception as e:  # modèle abîmé, onnxruntime incompatible…
            return f"impossible de charger la voix ({e})"
        self._reglage = SynthesisConfig(length_scale=self.vitesse)
        threading.Thread(target=self._boucle, daemon=True).start()
        return None

    @property
    def prete(self) -> bool:
        return self._voix is not None

    def dire(self, texte: str) -> None:
        """Ajoute une phrase à dire (sans attendre : ARIA continue pendant qu'elle parle)."""
        for ecrit, dit in self.prononciations.items():
            if ecrit and dit:
                texte = re.sub(rf"(?<!\w){re.escape(ecrit)}(?!\w)", dit, texte, flags=re.IGNORECASE)
        texte = texte_a_dire(texte)
        if self.prete and self.actif and texte:
            self._file.put((self._generation, texte))

    def taire(self) -> None:
        """Arrête de parler tout de suite (phrase en cours + phrases en attente)."""
        self._generation += 1
        self._enveloppe.clear()
        self._fin_enveloppe = 0.0
        while not self._file.empty():
            try:
                self._file.get_nowait()
            except queue.Empty:
                break
        p = self._processus
        if p and p.poll() is None:
            p.kill()

    def parle(self) -> bool:
        return self._occupee.is_set() or not self._file.empty()

    def attendre(self, delai: float = 10) -> None:
        """Attend la fin de ce qu'elle est en train de dire (par exemple avant de quitter)."""
        fin = time.time() + delai
        while self.parle() and time.time() < fin:
            time.sleep(0.1)

    def _boucle(self) -> None:
        while True:
            generation, texte = self._file.get()
            if generation != self._generation:
                continue  # phrase annulée par « tais-toi »
            self._occupee.set()
            try:
                self._prononcer(texte, generation)
            except Exception:
                pass  # un souci de son ne doit jamais faire planter ARIA
            finally:
                self._occupee.clear()

    def _prononcer(self, texte: str, generation: int) -> None:
        try:
            ici = Parole.joue_sur_pc()   # faux : on parle au téléphone, le PC se tait
        except Exception:
            ici = True
        for morceau in self._voix.synthesize(texte, syn_config=self._reglage):
            if generation != self._generation:
                return
            if not ici:
                for ecouteur in self.ecouteurs:
                    try:
                        ecouteur(morceau.audio_int16_bytes, morceau.sample_rate, morceau.sample_channels, generation)
                    except Exception:
                        pass
                continue
            if self._processus is None or self._processus.poll() is not None:
                self._processus = subprocess.Popen(
                    [self.lecteur, "-q", "-t", "raw", "-f", "S16_LE",
                     "-r", str(morceau.sample_rate), "-c", str(morceau.sample_channels)],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._noter_enveloppe(morceau.audio_int16_bytes, morceau.sample_rate, morceau.sample_channels)
            # La voix ne part au téléphone que lorsqu'on lui parle depuis le téléphone (plus de son doublé).
            try:
                self._processus.stdin.write(morceau.audio_int16_bytes)
                self._processus.stdin.flush()
            except (BrokenPipeError, OSError):
                return  # le lecteur a été arrêté (tais-toi)
        # Fin de la phrase : on ferme le lecteur et on attend qu'il ait tout joué.
        p, self._processus = self._processus, None
        if p:
            try:
                p.stdin.close()
            except OSError:
                pass
            while p.poll() is None:
                if generation != self._generation:
                    p.kill()
                    return
                time.sleep(0.05)


# --------------------------------------------------------------------------
# Écouter (arecord + faster-whisper)
# --------------------------------------------------------------------------

# Phrases que Whisper « entend » parfois dans le silence ou le bruit : on les ignore.
HALLUCINATIONS = ("sous-titres", "sous-titrage", "amara.org", "merci d'avoir regardé",
                  "abonnez-vous", "transcription", "♪")

FREQUENCE = 16000          # Whisper travaille en 16 kHz, mono
BLOC = FREQUENCE // 10     # on analyse le son par blocs de 0,1 s

# Comment demander du son brut 16 bits / 16 kHz / mono à chaque enregistreur :
#   arecord : ALSA, le plus courant ;
#   parec   : passe par le serveur de son de KDE (PipeWire/PulseAudio), utilise le micro
#             choisi dans Paramètres système › Son (paquet pulseaudio-utils).
OPTIONS_ENREGISTREUR = {
    "arecord": ["-q", "-t", "raw", "-f", "S16_LE", "-r", str(FREQUENCE), "-c", "1"],
    "parec": ["--raw", "--format=s16le", f"--rate={FREQUENCE}", "--channels=1"],
}


def commande_enregistreur(nom: str) -> list[str]:
    return [nom, *OPTIONS_ENREGISTREUR.get(nom, OPTIONS_ENREGISTREUR["arecord"])]


def volume(bloc: bytes) -> float:
    """Volume moyen (RMS) d'un bloc de son 16 bits."""
    echantillons = array("h", bloc)
    if not echantillons:
        return 0.0
    return (sum(e * e for e in echantillons) / len(echantillons)) ** 0.5


def ecretes(bloc: bytes) -> int:
    """Nombre d'échantillons « écrêtés » : collés au maximum possible (±32767).
    C'est la vraie signature d'un micro qui sature : le son est coupé net."""
    return sum(1 for e in array("h", bloc) if e >= 32000 or e <= -32000)


# Whisper écoute en français : les mots anglais (noms d'applis, de sites) sont écorchés.
# On lui donne ce vocabulaire (« hotwords » + phrase d'introduction), puis on corrige ce qui reste.
VOCABULAIRE_DE_BASE = ["YouTube", "Firefox", "Chrome", "Google", "Gmail", "iCloud", "Spotify",
                       "Discord", "Steam", "GitHub", "Claude", "Ollama", "Kubuntu", "Bluetooth",
                       "Wi-Fi", "Netflix", "Twitch", "VLC", "Konsole", "Dolphin", "Thunderbird",
                       "Proton", "WhatsApp", "Telegram", "Deezer", "Wikipédia", "cyberdeck"]

# Ce que Whisper (en français) entend souvent à la place
CORRECTIONS = [
    (r"\by(?:ou|ou)[ -]?t(?:u|ou)b(?:e|es)?\b|\byoutoub\w*|\bil?ou ?tube\b|\byou tub\b", "YouTube"),
    (r"\bf(?:aille|aïe|ail|aye|ay|ai|e|i|a|ie)(?:r|re)?[ -]?f(?:o|au)(?:x|ks|kse|xe)\b|\bfirefoxe\b", "Firefox"),
    (r"\bspoti ?f(?:aille|ail|aï|ay|i)\b", "Spotify"),
    (r"\bdis ?cor(?:de|d)\b(?=\s*$)", "Discord"),
    (r"\bgu?[iî]t ?(?:hub|heub|eub|up|ub)\b", "GitHub"),
    (r"\bblou?[ -]?t(?:ou|u)(?:th|sse|se|s)\b", "Bluetooth"),
    (r"\b(?:dj|g)i ?mail\b", "Gmail"),
    (r"\b(?:a[iï]e|i) ?cloud\b|\baï cloud\b", "iCloud"),
    (r"\bnet ?flix(?:e)?\b", "Netflix"),
    (r"\btw?itch(?:e)?\b", "Twitch"),
    (r"\bwhat(?:s| s|ce) ?app\b|\bwatsap\b|\bwatsapp\b", "WhatsApp"),
    (r"\bthunder ?bird\b", "Thunderbird"),
]

VERBES_AVANT_NOM = {"lance", "lancer", "ouvre", "ouvrir", "ferme", "fermer", "quitte", "sur", "demarre",
                    "va", "mets", "affiche", "regarde"}


def _sans_accents(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte.lower()) if unicodedata.category(c) != "Mn")


def corriger_vocabulaire(texte: str, vocabulaire: list[str]) -> str:
    """« Lance Faillefox » -> « Lance Firefox ». 1) erreurs connues ; 2) juste après « lance »,
    « ouvre », « ferme », « sur »…, un mot qui ressemble beaucoup à un nom connu est remplacé.
    (Seulement là : « un discours » ne doit pas devenir « un Discord ».)"""
    for motif, bon in CORRECTIONS:
        texte = re.sub(motif, bon, texte, flags=re.IGNORECASE)
    connus = {_sans_accents(v).replace("-", ""): v for v in vocabulaire if v and " " not in v}
    mots = re.findall(r"[\w'’-]+|[^\w\s]+|\s+", texte)
    precedent = ""
    for i, mot in enumerate(mots):
        if not mot.strip() or not re.match(r"\w", mot):
            continue
        brut = _sans_accents(mot).replace("-", "")
        if precedent in VERBES_AVANT_NOM and len(brut) >= 4 and brut not in connus:
            proche = difflib.get_close_matches(brut, connus, n=1, cutoff=0.78)
            if proche:
                mots[i] = connus[proche[0]]
        if brut not in ("le", "la", "l", "les", "mon", "ma", "mes", "moi", "un", "une"):
            precedent = brut   # « lance le Faillefox » : on regarde après l'article
    return "".join(mots)


def contexte_ecoute(nom_ia: str, utilisateur: str, programmes: list[str],
                    vocabulaire: list[str] | None = None) -> str:
    """La phrase d'introduction donnée à Whisper : le genre de phrases qu'il va entendre."""
    mots = ", ".join((vocabulaire or VOCABULAIRE_DE_BASE)[:30])
    return (f"Conversation en français entre {utilisateur} et {nom_ia}, l'intelligence artificielle "
            f"de son cyberdeck. Quelle heure est-il ? Quelle est la date ? Donne-moi l'état du deck. "
            f"Batterie, température, mémoire, disque, réseau. Lance le {', le '.join(programmes[:4])}. "
            f"Retiens que… Tu te souviens de… Montre-moi ton journal. Raconte-moi une histoire. "
            f"Baisse le son, volume 40. Luminosité 50, baisse la luminosité. Ouvre mes documents. "
            f"Ouvre YouTube. Lance Firefox. Ferme Discord. Mes mails. "
            f"Verrouille l'écran. Oui, vas-y. Non. Mots anglais possibles : {mots}.")


class Ecoute:
    def __init__(self, reglages: dict):
        self.modele = reglages.get("modele_whisper", "small")   # tiny, base, small, medium
        self.beam = reglages.get("precision_whisper", 5)         # 1 = rapide, 5 = précis
        self.contexte = ""  # rempli par ARIA : son nom, ton prénom, ses commandes (voir contexte_ecoute)
        self.vocabulaire: list[str] = list(VOCABULAIRE_DE_BASE)   # noms anglais, applis, tes mots
        self.enregistreur = reglages.get("enregistreur", "arecord")
        self.silence_fin = reglages.get("silence_fin", 1.2)     # secondes de silence pour s'arrêter
        self.duree_max = reglages.get("duree_max", 30)
        self.attente_max = reglages.get("attente_parole", 6)    # si tu ne dis rien
        # « touche » : F5 pour commencer, F5 (ou Entrée) pour finir — insensible à la télé.
        # « silence » : s'arrête tout seul quand tu te tais (pièce calme).
        self.mode = reglages.get("mode_ecoute", "touche")
        self.facteur_seuil = reglages.get("facteur_seuil", 3.0)  # ta voix = X fois le bruit de fond
        self.en_cours = False
        self.sature = False
        self._arret = threading.Event()
        self._whisper = None
        self.probleme: str | None = "pas encore chargée"
        self.dernier_max = 0.0     # volume le plus fort de la dernière écoute (diagnostic)
        self.dernier_seuil = 0.0
        self._chargement = None

    # -- chargement en arrière-plan (Whisper met quelques secondes) -------------
    def charger_en_arriere_plan(self) -> None:
        self._chargement = threading.Thread(target=self._charger, daemon=True)
        self._chargement.start()

    def _charger(self) -> None:
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            self.probleme = "faster-whisper n'est pas installé (./installer_voix.sh)"
            return
        if shutil.which(self.enregistreur) is None:
            self.probleme = f"enregistreur « {self.enregistreur} » absent (sudo apt install alsa-utils)"
            return
        try:
            self._whisper = WhisperModel(self.modele, device="cpu", compute_type="int8",
                                         download_root=str(DOSSIER_MODELES / "whisper"),
                                         local_files_only=True)
            self.probleme = None
        except Exception:
            self.probleme = f"modèle Whisper « {self.modele} » absent (./installer_voix.sh)"

    def attendre_chargement(self) -> str | None:
        if self._chargement:
            self._chargement.join()
        return self.probleme

    @property
    def prete(self) -> bool:
        return self._whisper is not None

    # -- enregistrement ---------------------------------------------------------
    def arreter(self) -> None:
        """Termine l'enregistrement en cours (mode « touche » : F5 ou Entrée)."""
        self._arret.set()

    def enregistrer(self) -> bytes | None:
        """Enregistre le micro. None si personne n'a parlé.

        Mode « touche » : jusqu'à ce qu'on appelle arreter() (F5 ou Entrée), quel que soit
                          le bruit autour. Le plus fiable avec la télé ou de la musique.
        Mode « silence » : jusqu'à ce que tu te taises (le son redescend au niveau du bruit de fond).

        Lève RuntimeError si le micro n'envoie aucun son (avec le message de l'enregistreur)."""
        self._arret.clear()
        self.en_cours = True
        p = subprocess.Popen(commande_enregistreur(self.enregistreur),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        son = bytearray()
        self.dernier_max = 0.0
        parle = False
        n_ecretes = n_total = 0
        self.sature = False
        try:
            premiers = [p.stdout.read(BLOC * 2) for _ in range(3)]
            if not any(premiers):
                p.kill()
                erreur = p.stderr.read().decode(errors="replace").strip().splitlines()
                raise RuntimeError(f"le micro n'envoie aucun son ({self.enregistreur} : "
                                   f"{erreur[-1] if erreur else 'pas de message'})")
            son += b"".join(premiers)
            # Bruit de fond = niveau « habituel » (médiane) des 3 dernières secondes AVANT que
            # tu parles. Avec la télé allumée, c'est le niveau de la télé :
            # ta voix doit nettement dépasser ce niveau pour compter.
            fond = deque((volume(b) for b in premiers), maxlen=30)
            debut = time.time()
            dernier_son = debut
            while not self._arret.is_set():
                bloc = p.stdout.read(BLOC * 2)
                if not bloc:
                    break  # micro débranché, enregistreur arrêté…
                son += bloc
                maintenant = time.time()
                v = volume(bloc)
                if not parle:
                    fond.append(v)
                plancher = sorted(fond)[len(fond) // 2]
                # Un son 16 bits ne dépasse jamais 32767 : au-delà, le seuil serait inatteignable.
                seuil = min(max(400.0, self.facteur_seuil * plancher), 25000.0)
                n_ecretes += ecretes(bloc)
                n_total += len(bloc) // 2
                # Saturé si plus de 2 % du son est écrêté (une voix forte ne suffit pas).
                self.sature = n_ecretes > 0.02 * n_total
                self.dernier_max = max(self.dernier_max, v)
                self.dernier_seuil = seuil
                if v > seuil:
                    parle = True
                    dernier_son = maintenant
                if maintenant - debut > self.duree_max:
                    break
                if self.mode == "silence":
                    if not parle and maintenant - debut > self.attente_max:
                        return None
                    if parle and maintenant - dernier_son > self.silence_fin:
                        break
        finally:
            self.en_cours = False
            p.kill()
            p.wait()
        if self.mode == "touche":
            # C'est toi qui as dit quand arrêter : Whisper décidera s'il y avait des paroles.
            return bytes(son) if len(son) > FREQUENCE else None   # au moins une demi-seconde
        return bytes(son) if parle else None

    # -- transcription ------------------------------------------------------------
    def transcrire(self, son: bytes, beam: int | None = None, contexte: str | None = None) -> str:
        """Transforme le son en texte.
        beam : nombre de transcriptions que Whisper compare avant de choisir (1 = la plus
               rapide, 5 = plus précise mais un peu plus lente).
        contexte : phrase d'introduction qui dit à Whisper à quoi s'attendre (vocabulaire,
                   noms propres). Ça l'aide énormément avec un micro moyen ou du bruit."""
        import numpy as np
        audio = np.frombuffer(son, dtype=np.int16).astype(np.float32) / 32768.0
        contexte = self.contexte if contexte is None else contexte
        options = dict(language="fr", beam_size=beam or self.beam, vad_filter=True,
                       initial_prompt=contexte or None, condition_on_previous_text=False)
        try:   # « hotwords » : les mots à guetter (faster-whisper récent)
            segments, _info = self._whisper.transcribe(audio, hotwords=" ".join(self.vocabulaire[:40]),
                                                       **options)
        except TypeError:
            segments, _info = self._whisper.transcribe(audio, **options)
        texte = " ".join(s.text.strip() for s in segments).strip()
        if any(h in texte.lower() for h in HALLUCINATIONS):
            return ""
        # Dans le silence, Whisper recopie parfois un long morceau de sa phrase d'introduction :
        # on l'ignore. (Une phrase courte comme « Quelle heure est-il ? » est une vraie question.)
        if (contexte and len(texte.split()) >= 8
                and texte.lower().strip(" .?!") in contexte.lower()):
            return ""
        return texte

    def ecouter(self) -> str:
        """Enregistre puis transcrit. Chaîne vide si rien de compréhensible."""
        son = self.enregistrer()
        return self.transcrire(son) if son else ""
