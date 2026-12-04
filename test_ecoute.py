#!/usr/bin/env python3
"""
Diagnostic complet de l'écoute d'ARIA : micro → enregistrement → Whisper.

    python3 test_ecoute.py             nouvel enregistrement
    python3 test_ecoute.py --rejouer   retranscrit le dernier enregistrement (pour comparer)
    python3 test_ecoute.py --rejouer --modele medium
                                       essaie un autre modèle Whisper sur le même son
                                       (tiny, base, small, medium ; téléchargé la 1re fois)

1. Appuie sur Entrée, dis une phrase (« Quelle heure est-il ? »), appuie sur Entrée.
2. L'outil te fait réécouter l'enregistrement : tu entends ce qu'ARIA a entendu.
3. Whisper le transcrit avec 3 réglages, du plus rapide au plus précis.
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

if "--modele" in sys.argv:
    autre = sys.argv[sys.argv.index("--modele") + 1]
    if autre != ecoute.modele:
        tailles = {"tiny": "75 Mo", "base": "145 Mo", "small": "480 Mo", "medium": "1,5 Go"}
        print(f"   Chargement de « {autre} » (la 1re fois, téléchargement de ~{tailles.get(autre, '?')} :"
              " ça peut prendre plusieurs minutes sans rien afficher)…")
        import os
        os.environ.setdefault("HF_HUB_VERBOSITY", "error")
        from faster_whisper import WhisperModel
        t = time.time()
        ecoute._whisper = WhisperModel(autre, device="cpu", compute_type="int8",
                                       download_root=str(aria_voix.DOSSIER_MODELES / "whisper"))
        ecoute.modele = autre
        print(f"   ✔ modèle « {autre} » prêt ({time.time() - t:.0f} s)")

fichier = DOSSIER_MEMOIRE / "test_ecoute.wav"
if "--rejouer" in sys.argv:
    if not fichier.exists():
        sys.exit("   ✘ Pas encore d'enregistrement : lance d'abord  python3 test_ecoute.py")
    with wave.open(str(fichier), "rb") as w:
        son = w.readframes(w.getnframes())
    print(f"── 2/4 · Dernier enregistrement relu ({len(son) / (2 * aria_voix.FREQUENCE):.1f} s)")
else:
    print("── 2/4 · Enregistrement")
    input("   Appuie sur Entrée, puis dis : « Quelle heure est-il ? »")
    resultat = {}
    fil = threading.Thread(target=lambda: resultat.update(son=ecoute.enregistrer()), daemon=True)
    fil.start()
    input("   🎙 J'écoute… appuie sur Entrée quand tu as fini. ")
    ecoute.arreter()
    fil.join(timeout=5)
    son = resultat.get("son")
    if not son:
        sys.exit("   ✘ Aucun son enregistré (micro ?). Lance d'abord : python3 test_micro.py")
    duree = len(son) / (2 * aria_voix.FREQUENCE)
    print(f"   ✔ {duree:.1f} s enregistrées, volume le plus fort : {ecoute.dernier_max:.0f}"
          f"{'  ⚠ SATURÉ' if ecoute.sature else ''}")
    DOSSIER_MEMOIRE.mkdir(parents=True, exist_ok=True)
    with wave.open(str(fichier), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(aria_voix.FREQUENCE)
        w.writeframes(son)

print("── 3/4 · Réécoute (ce qu'ARIA a entendu)")
subprocess.run(["aplay", "-q", str(fichier)])
print(f"   (fichier : {fichier})")

print(f"── 4/4 · Transcription avec « {ecoute.modele} » (3 réglages, du plus rapide au plus précis)")
utilisateur = "opérateur"
try:
    utilisateur = json.loads((DOSSIER_MEMOIRE / "memoire.json").read_text(encoding="utf-8")).get("utilisateur") or utilisateur
except (OSError, ValueError):
    pass
contexte = aria_voix.contexte_ecoute(config["nom_ia"], utilisateur, [p["nom"] for p in config["programmes"]])
essais = [
    ("ancien réglage (rapide)      ", 1, ""),
    ("précision 5                  ", 5, ""),
    ("précision 5 + contexte (ARIA)", 5, contexte),
]
for nom, beam, ctx in essais:
    t = time.time()
    texte = ecoute.transcrire(son, beam=beam, contexte=ctx)
    print(f"   {nom} ({time.time() - t:4.1f} s) : « {texte} »")

print("\nCopie ces 4 étapes à Claude : on saura exactement où ça coince.")
