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

import queue
import re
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
        texte = texte_a_dire(texte)
        if self.prete and self.actif and texte:
            self._file.put((self._generation, texte))

    def taire(self) -> None:
        """Arrête de parler tout de suite (phrase en cours + phrases en attente)."""
        self._generation += 1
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
        for morceau in self._voix.synthesize(texte, syn_config=self._reglage):
            if generation != self._generation:
                return
            if self._processus is None or self._processus.poll() is not None:
                self._processus = subprocess.Popen(
                    [self.lecteur, "-q", "-t", "raw", "-f", "S16_LE",
                     "-r", str(morceau.sample_rate), "-c", str(morceau.sample_channels)],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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


class Ecoute:
    def __init__(self, reglages: dict):
        self.modele = reglages.get("modele_whisper", "small")   # tiny, base, small, medium
        self.enregistreur = reglages.get("enregistreur", "arecord")
        self.silence_fin = reglages.get("silence_fin", 1.2)     # secondes de silence pour s'arrêter
        self.duree_max = reglages.get("duree_max", 20)
        self.attente_max = reglages.get("attente_parole", 6)    # si tu ne dis rien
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
    def enregistrer(self) -> bytes | None:
        """Enregistre jusqu'à un silence. None si personne n'a parlé.
        Lève RuntimeError si le micro n'envoie aucun son (avec le message de l'enregistreur)."""
        p = subprocess.Popen(commande_enregistreur(self.enregistreur),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        son = bytearray()
        self.dernier_max = 0.0
        try:
            # Bruit de fond de la pièce = le moment le PLUS CALME entendu jusqu'ici.
            # (Une moyenne serait faussée si tu commences à parler tout de suite après F5 :
            # ta voix compterait comme du « bruit » et le seuil deviendrait trop haut.)
            premiers = [p.stdout.read(BLOC * 2) for _ in range(3)]
            if not any(premiers):
                p.kill()
                erreur = p.stderr.read().decode(errors="replace").strip().splitlines()
                raise RuntimeError(f"le micro n'envoie aucun son ({self.enregistreur} : "
                                   f"{erreur[-1] if erreur else 'pas de message'})")
            plancher = min(volume(b) for b in premiers)
            son += b"".join(premiers)
            debut = time.time()
            parle = False
            dernier_son = time.time()
            while True:
                bloc = p.stdout.read(BLOC * 2)
                if not bloc:
                    break  # micro débranché, enregistreur arrêté…
                son += bloc
                maintenant = time.time()
                v = volume(bloc)
                plancher = min(plancher, v) if v > 0 else plancher
                seuil = max(400.0, 3 * plancher)
                self.dernier_max = max(self.dernier_max, v)
                self.dernier_seuil = seuil
                if v > seuil:
                    parle = True
                    dernier_son = maintenant
                if not parle and maintenant - debut > self.attente_max:
                    return None
                if parle and maintenant - dernier_son > self.silence_fin:
                    break
                if maintenant - debut > self.duree_max:
                    break
        finally:
            p.kill()
            p.wait()
        return bytes(son) if parle else None

    # -- transcription ------------------------------------------------------------
    def transcrire(self, son: bytes) -> str:
        import numpy as np
        audio = np.frombuffer(son, dtype=np.int16).astype(np.float32) / 32768.0
        segments, _info = self._whisper.transcribe(audio, language="fr", beam_size=1,
                                                   vad_filter=True)
        texte = " ".join(s.text.strip() for s in segments).strip()
        if any(h in texte.lower() for h in HALLUCINATIONS):
            return ""
        return texte

    def ecouter(self) -> str:
        """Enregistre puis transcrit. Chaîne vide si rien de compréhensible."""
        son = self.enregistrer()
        return self.transcrire(son) if son else ""
