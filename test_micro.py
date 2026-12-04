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

from aria_voix import BLOC, commande_enregistreur, volume

config = json.loads((Path(__file__).resolve().parent / "config.json").read_text(encoding="utf-8"))
enregistreur = sys.argv[1] if len(sys.argv) > 1 else config.get("voix", {}).get("enregistreur", "arecord")

if shutil.which(enregistreur) is None:
    paquet = "pulseaudio-utils" if enregistreur == "parec" else "alsa-utils"
    sys.exit(f"✘ « {enregistreur} » est introuvable : sudo apt install {paquet}")

print(f"Enregistreur testé : {enregistreur}   (autre essai : python3 test_micro.py parec)\n")
if shutil.which("arecord"):
    print("Micros détectés (arecord -l) :")
    subprocess.run(["arecord", "-l"])
print("\nTais-toi 1 seconde… puis parle normalement.\n")

p = subprocess.Popen(commande_enregistreur(enregistreur), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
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
    bruit = sorted(fond)[len(fond) // 2]  # niveau habituel (comme ARIA)
    seuil = min(max(400.0, 3 * bruit), 25000.0)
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
    autre = "parec" if enregistreur == "arecord" else "arecord"
    if bruit > 15000:
        print("✘ Le micro SATURE : même quand tu te tais, il enregistre presque au maximum (32767).")
        print("  → Paramètres système KDE › Son › Périphériques d'entrée : baisse le volume du micro")
        print("    vers 30 %, puis relance ce test. Le bruit de fond doit tomber sous 2000.")
        print("  → Si ça ne change rien : dans un terminal, lance  alsamixer , touche F4 (Capture),")
        print("    et baisse « Capture » et « Internal Mic Boost » (flèches, Échap pour sortir).")
    elif maxi < 50:
        print("✘ Le micro ne capte quasiment rien : il est coupé, ou ce n'est pas le bon micro.")
        print("  → Paramètres système KDE › Son › Périphériques d'entrée : choisis le bon micro,")
        print("    vérifie qu'il n'est pas en sourdine et monte son volume.")
        print(f"  → Essaie aussi l'autre enregistreur : python3 test_micro.py {autre}")
    elif maxi < seuil:
        print("✘ Ta voix ne dépasse pas le seuil : monte le volume du micro dans les réglages KDE,")
        print("  ou rapproche-toi du micro.")
    elif bruit > 2000:
        print("~ La pièce est bruyante (télé, musique…) : ta voix dépasse à peine le bruit de fond.")
        print("  Monter le volume du micro ne servirait à rien : le bruit monterait avec ta voix.")
        print("  → Utilise le mode « touche » (réglage par défaut) : F5, tu parles, F5. Il ne dépend pas")
        print("    du bruit. Pour de meilleurs résultats : baisse la télé, ou utilise un casque-micro.")
    elif maxi < 2 * seuil:
        print("~ Ça passe de justesse : monter un peu le volume du micro rendra ARIA plus fiable.")
    else:
        print("✔ Le micro fonctionne bien : ARIA devrait t'entendre.")
finally:
    p.kill()
