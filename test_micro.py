#!/usr/bin/env python3
"""
Diagnostic du micro pour ARIA : affiche le volume en direct pendant 8 secondes.

    python3 test_micro.py

Tais-toi 1 seconde au début (mesure du bruit de fond), puis parle.
La barre doit dépasser nettement la ligne « seuil » quand tu parles :
c'est ce qu'ARIA utilise pour savoir quand tu commences et quand tu as fini.
"""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from aria_voix import BLOC, FREQUENCE, volume

config = json.loads((Path(__file__).resolve().parent / "config.json").read_text(encoding="utf-8"))
enregistreur = config.get("voix", {}).get("enregistreur", "arecord")

if shutil.which(enregistreur) is None:
    sys.exit(f"✘ « {enregistreur} » est introuvable : sudo apt install alsa-utils")

print("Micros détectés (arecord -l) :")
subprocess.run(["arecord", "-l"])
print("\nTais-toi 1 seconde… puis parle normalement.\n")

p = subprocess.Popen([enregistreur, "-t", "raw", "-f", "S16_LE", "-r", str(FREQUENCE), "-c", "1"],
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
try:
    fond = []
    for _ in range(10):
        bloc = p.stdout.read(BLOC * 2)
        if not bloc:
            break
        fond.append(volume(bloc))
    if not fond:
        erreur = p.stderr.read().decode(errors="replace").strip()
        sys.exit(f"✘ Aucun son reçu du micro.\n  Message de {enregistreur} : {erreur or '(aucun)'}")
    bruit = min(fond)  # le moment le plus calme (comme ARIA)
    seuil = max(400.0, 3 * bruit)
    print(f"Bruit de fond : {bruit:.0f}   →   seuil de détection : {seuil:.0f}\n")
    maxi = 0.0
    fin = time.time() + 8
    while time.time() < fin:
        bloc = p.stdout.read(BLOC * 2)
        if not bloc:
            break
        v = volume(bloc)
        maxi = max(maxi, v)
        largeur = min(60, int(v / max(seuil, 1) * 20))
        repere = "◆ voix" if v > seuil else ""
        print(f"\r{v:7.0f} |{'█' * largeur:<60}| {repere:<7}", end="", flush=True)
    print(f"\n\nVolume le plus fort : {maxi:.0f} (seuil : {seuil:.0f})")
    if maxi < 50:
        print("✘ Le micro ne capte quasiment rien : il est coupé, ou ce n'est pas le bon micro.")
        print("  → Paramètres système KDE › Son › Périphériques d'entrée : choisis le bon micro,")
        print("    vérifie qu'il n'est pas en sourdine et monte son volume.")
    elif maxi < seuil:
        print("✘ Ta voix ne dépasse pas le seuil : monte le volume du micro dans les réglages KDE,")
        print("  ou rapproche-toi du micro.")
    elif maxi < 2 * seuil:
        print("~ Ça passe de justesse : monter un peu le volume du micro rendra ARIA plus fiable.")
    else:
        print("✔ Le micro fonctionne bien : ARIA devrait t'entendre.")
finally:
    p.kill()
