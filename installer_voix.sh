#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Installe la voix d'ARIA : Piper (elle parle) + faster-whisper (elle écoute).
# Tout tourne en local, sur le processeur. À lancer une seule fois :
#
#   ./installer_voix.sh                 voix française par défaut (fr_FR-siwis-medium)
#   ./installer_voix.sh fr_FR-upmc-medium   une autre voix (liste : voir LISEZMOI / README)
#
# Ce qui est créé :
#   .venv/                              un Python à part pour ARIA (ne touche pas au système)
#   ~/.local/share/cyberdeck/voix/      les modèles de voix et de reconnaissance (~600 Mo)
# Pour tout enlever : rm -rf .venv ~/.local/share/cyberdeck/voix
# ---------------------------------------------------------------------------
set -euo pipefail

DOSSIER="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODELES="$HOME/.local/share/cyberdeck/voix"
VOIX="${1:-fr_FR-siwis-medium}"
WHISPER="$(python3 -c "import json;print(json.load(open('$DOSSIER/config.json')).get('voix',{}).get('modele_whisper','small'))")"
cd "$DOSSIER"

echo "── 1/5 · Outils du système"
MANQUE=()
python3 -c "import venv, ensurepip" 2>/dev/null || MANQUE+=(python3-venv)
command -v aplay  >/dev/null || MANQUE+=(alsa-utils)
command -v arecord >/dev/null || MANQUE+=(alsa-utils)
if [ ${#MANQUE[@]} -gt 0 ]; then
  echo "   Installation de : ${MANQUE[*]} (mot de passe demandé)"
  sudo apt install -y "${MANQUE[@]}"
else
  echo "   ✔ python3-venv, aplay et arecord sont là"
fi

echo "── 2/5 · Environnement Python d'ARIA (.venv)"
if [ ! -x .venv/bin/python ]; then
  # --system-site-packages : ARIA garde rich, psutil et Textual installés avec apt
  python3 -m venv --system-site-packages .venv
fi
.venv/bin/python -m pip install --upgrade --quiet pip
echo "   Téléchargement de Piper et faster-whisper (quelques minutes)…"
.venv/bin/python -m pip install --upgrade --quiet piper-tts faster-whisper
echo "   ✔ bibliothèques installées"

echo "── 3/5 · Voix de synthèse : $VOIX"
mkdir -p "$MODELES"
if [ -f "$MODELES/$VOIX.onnx" ]; then
  echo "   ✔ déjà téléchargée"
else
  .venv/bin/python -m piper_tts.download_voices --download-dir "$MODELES" "$VOIX" 2>/dev/null \
    || .venv/bin/python -m piper.download_voices --download-dir "$MODELES" "$VOIX"
  echo "   ✔ voix téléchargée"
fi

echo "── 4/5 · Reconnaissance vocale : Whisper « $WHISPER »"
echo "   Téléchargement depuis Hugging Face (~250 Mo pour base, ~480 Mo pour small)."
echo "   Ça peut prendre plusieurs minutes sans rien afficher : laisse tourner."
# Hugging Face affiche sinon un avertissement sur HF_TOKEN : inutile ici, aucun compte n'est nécessaire.
HF_HUB_VERBOSITY=error HF_HUB_DISABLE_TELEMETRY=1 .venv/bin/python - "$MODELES/whisper" "$WHISPER" <<'PY'
import sys
from faster_whisper import WhisperModel
WhisperModel(sys.argv[2], device="cpu", compute_type="int8", download_root=sys.argv[1])
print("   ✔ modèle prêt")
PY

echo "── 5/5 · Essai du haut-parleur"
.venv/bin/python - "$MODELES" "$VOIX" <<'PY'
import sys, time
sys.path.insert(0, ".")
import aria_voix
aria_voix.DOSSIER_MODELES = __import__("pathlib").Path(sys.argv[1])
p = aria_voix.Parole({"voix_piper": sys.argv[2]})
probleme = p.charger()
if probleme:
    sys.exit(f"   ✘ {probleme}")
p.dire("Bonjour. Ma voix est installée. Je suis prête à te parler.")
time.sleep(0.5); p.attendre(20)
print("   ✔ tu as dû entendre ARIA (sinon : vérifie le volume et la sortie son)")
PY

echo
echo "✔ Voix installée. Lance ARIA comme d'habitude : python3 aria_tui.py"
echo "  (elle utilisera automatiquement .venv). F5 ou « écoute » pour lui parler."
