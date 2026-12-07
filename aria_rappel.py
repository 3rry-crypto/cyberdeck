#!/usr/bin/env python3
"""
Lancé par systemd à l'heure d'un rappel d'ARIA (voir aria_rappels.py) :
affiche une notification, puis ARIA dit le rappel à voix haute.

    aria_rappel.py "sortir le linge" rappel aria-rappel-123
"""

import json
import shutil
import subprocess
import sys

from aria_core import charger_config, charger_memoire, utiliser_venv

utiliser_venv()  # la voix (Piper) est dans .venv/

import aria_rappels  # noqa: E402
from aria_voix import Parole, prononciation_utilisateur  # noqa: E402

message = sys.argv[1] if len(sys.argv) > 1 else ""
genre = sys.argv[2] if len(sys.argv) > 2 else "rappel"
unite = sys.argv[3] if len(sys.argv) > 3 else ""

config = charger_config()
memoire = charger_memoire()
nom_ia = config.get("nom_ia", "ARIA")

if genre == "minuteur":
    ecrit = f"Le minuteur est terminé{' : ' + message if message else ''} !"
else:
    ecrit = f"C'est l'heure : {message}" if message else "C'est l'heure de ton rappel !"

# 1. La notification (elle reste à l'écran tant que tu ne la fermes pas)
if shutil.which("notify-send"):
    subprocess.run(["notify-send", "-u", "critical", "-a", nom_ia, "-i", "alarm-symbolic",
                    f"⏰ {nom_ia}", ecrit], capture_output=True, timeout=10)
try:   # et sur le téléphone, s'il s'est abonné (même ARIA fermée)
    import aria_push  # noqa: E402
    aria_push.envoyer(f"⏰ {nom_ia}", ecrit, attendre=True)
except Exception:
    pass

# 2. La voix
reglages = config.get("voix", {})
if reglages.get("active", True):
    parole = Parole(dict(reglages, parler=True))
    if parole.charger() is None:
        nom = memoire.get("utilisateur") or ""
        if nom:
            parole.prononciations = {nom: prononciation_utilisateur(memoire)}
        parole.dire(f"{nom}, {ecrit[0].lower()}{ecrit[1:]}" if nom else ecrit)
        parole.attendre(30)

if unite:
    aria_rappels.retirer(unite)
