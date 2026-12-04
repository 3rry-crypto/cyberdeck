#!/usr/bin/env python3
"""
Diagnostic complet de l'écoute d'ARIA : micro → enregistrement → Whisper.

    python3 test_ecoute.py

1. Appuie sur Entrée, dis une phrase (« Quelle heure est-il ? »), appuie sur Entrée.
2. L'outil te fait réécouter l'enregistrement : tu entends ce qu'ARIA a entendu.
3. Whisper transcrit l'enregistrement deux fois : avec et sans son filtre anti-bruit.
L'enregistrement est gardé dans ~/.config/cyberdeck/test_ecoute.wav.
"""

import json
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

from aria_core import DOSSIER_MEMOIRE, utiliser_venv

utiliser_venv()  # Whisper est dans .venv/

import aria_voix  # noqa: E402  (après utiliser_venv)

config = json.loads((Path(__file__).resolve().parent / "config.json").read_text(encoding="utf-8"))
reglages = dict(config.get("voix", {}), mode_ecoute="touche")

print("── 1/4 · Chargement de Whisper…")
ecoute = aria_voix.Ecoute(reglages)
ecoute.charger_en_arriere_plan()
probleme = ecoute.attendre_chargement()
if probleme:
    sys.exit(f"   ✘ {probleme}")
print(f"   ✔ modèle « {ecoute.modele} », enregistreur « {ecoute.enregistreur} »")

print("── 2/4 · Enregistrement")
input("   Appuie sur Entrée, puis dis : « Quelle heure est-il ? »")
resultat = {}
fil = threading.Thread(target=lambda: resultat.update(son=ecoute.enregistrer()), daemon=True)
fil.start()
debut = time.time()
input("   🎙 J'écoute… appuie sur Entrée quand tu as fini. ")
ecoute.arreter()
fil.join(timeout=5)
son = resultat.get("son")
if not son:
    sys.exit("   ✘ Aucun son enregistré (micro ?). Lance d'abord : python3 test_micro.py")
duree = len(son) / (2 * aria_voix.FREQUENCE)
print(f"   ✔ {duree:.1f} s enregistrées, volume le plus fort : {ecoute.dernier_max:.0f}"
      f"{'  ⚠ SATURÉ' if ecoute.sature else ''}")

fichier = DOSSIER_MEMOIRE / "test_ecoute.wav"
DOSSIER_MEMOIRE.mkdir(parents=True, exist_ok=True)
with wave.open(str(fichier), "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(aria_voix.FREQUENCE)
    w.writeframes(son)

print("── 3/4 · Réécoute (ce qu'ARIA a entendu)")
subprocess.run(["aplay", "-q", str(fichier)])
print(f"   (fichier : {fichier})")

print("── 4/4 · Transcription")
import numpy as np  # noqa: E402

audio = np.frombuffer(son, dtype=np.int16).astype(np.float32) / 32768.0
for filtre in (True, False):
    t = time.time()
    segments, _ = ecoute._whisper.transcribe(audio, language="fr", beam_size=1, vad_filter=filtre)
    texte = " ".join(s.text.strip() for s in segments).strip()
    nom = "avec filtre anti-bruit" if filtre else "sans filtre        "
    print(f"   {nom} ({time.time() - t:.1f} s) : « {texte} »")

print("\nCopie ces 4 étapes à Claude : on saura exactement où ça coince.")
