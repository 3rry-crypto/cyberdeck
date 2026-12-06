#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Lancement automatique d'ARIA à l'ouverture de la session KDE (Kubuntu).
#
#   ./demarrage.sh               installe (interface classique, fenêtre normale)
#   ./demarrage.sh --tui         installe l'interface Textual (aria_tui.py)
#   ./demarrage.sh --qt          installe l'interface graphique Qt (aria_qt.py, sans terminal)
#   ./demarrage.sh --plein-ecran Konsole en plein écran (combinable avec --tui)
#   ./demarrage.sh --retirer     désinstalle
#   ./demarrage.sh --etat        indique si c'est installé
#
# Rien n'est modifié en dehors de ~/.config/autostart/aria.desktop
# ---------------------------------------------------------------------------
set -euo pipefail

DOSSIER="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AUTOSTART="$HOME/.config/autostart"
RACCOURCI="$AUTOSTART/aria.desktop"

PLEIN_ECRAN=0
PROGRAMME="aria.py"
for option in "$@"; do
  case "$option" in
    --plein-ecran) PLEIN_ECRAN=1 ;;
    --tui)         PROGRAMME="aria_tui.py" ;;
    --qt)          PROGRAMME="aria_qt.py" ;;
    --retirer)
      if [ -f "$RACCOURCI" ]; then
        rm "$RACCOURCI"
        echo "✔ ARIA ne se lancera plus au démarrage."
      else
        echo "ARIA n'était pas installée au démarrage."
      fi
      exit 0
      ;;
    --etat)
      if [ -f "$RACCOURCI" ]; then
        echo "✔ Installée : $RACCOURCI"
        grep '^Exec=' "$RACCOURCI"
      else
        echo "✘ Pas installée au démarrage."
      fi
      exit 0
      ;;
    *)
      echo "Option inconnue : $option"
      echo "Usage : $0 [--tui | --qt] [--plein-ecran] | --retirer | --etat"
      exit 1
      ;;
  esac
done

# --- Vérifications ----------------------------------------------------------
if [ ! -f "$DOSSIER/$PROGRAMME" ]; then
  echo "✘ $PROGRAMME introuvable dans $DOSSIER"
  exit 1
fi
if [ "$PROGRAMME" != "aria_qt.py" ] && ! command -v konsole >/dev/null 2>&1; then
  echo "✘ Konsole n'est pas installé (sudo apt install konsole)"
  exit 1
fi
if ! python3 -c "import rich, psutil" 2>/dev/null; then
  echo "✘ Il manque des bibliothèques : sudo apt install python3-rich python3-psutil"
  exit 1
fi
if [ "$PROGRAMME" = "aria_tui.py" ] && ! python3 -c "import textual" 2>/dev/null; then
  echo "✘ Il manque Textual : sudo apt install python3-textual"
  exit 1
fi

if [ "$PROGRAMME" = "aria_qt.py" ] && ! python3 -c "import PySide6.QtWidgets" 2>/dev/null; then
  echo "✘ Il manque Qt : sudo apt install python3-pyside6.qtwidgets python3-pyside6.qtgui python3-pyside6.qtcore"
  exit 1
fi

OPTIONS="--hide-menubar --hide-tabbar"
[ "$PLEIN_ECRAN" = 1 ] && OPTIONS="$OPTIONS --fullscreen"

# Après la mise en veille d'ARIA, le terminal reste ouvert (exec bash).
COMMANDE="cd '$DOSSIER' && python3 $PROGRAMME; exec bash"

EXEC="konsole $OPTIONS -e bash -c \"$COMMANDE\""
ICONE="utilities-terminal"
if [ "$PROGRAMME" = "aria_qt.py" ]; then   # fenêtre Qt : pas de terminal
  EXEC="bash -c \"cd '$DOSSIER' && python3 aria_qt.py\""
  [ -f "$HOME/.local/share/cyberdeck/visage/bouche_0.png" ] && ICONE="$HOME/.local/share/cyberdeck/visage/bouche_0.png"
fi

# --- Création du raccourci de démarrage -------------------------------------
mkdir -p "$AUTOSTART"
cat > "$RACCOURCI" <<EOF
[Desktop Entry]
Type=Application
Name=ARIA
Comment=Intelligence domestique du cyberdeck
Exec=$EXEC
Icon=$ICONE
Terminal=false
X-KDE-autostart-after=panel
X-GNOME-Autostart-enabled=true
EOF

echo "✔ ARIA se lancera automatiquement à la prochaine ouverture de session."
echo "  Raccourci : $RACCOURCI"
[ "$PLEIN_ECRAN" = 1 ] && echo "  Mode plein écran : Ctrl+Maj+F pour en sortir."
case "$PROGRAMME" in
  aria_tui.py) echo "  Interface : Textual (aria_tui.py)" ;;
  aria_qt.py)  echo "  Interface : graphique Qt (aria_qt.py), en veille dans la barre des tâches" ;;
  *)           echo "  Interface : classique (aria.py)" ;;
esac
echo "  Pour annuler : $0 --retirer"

# --- Ollama : démarre-t-il tout seul ? --------------------------------------
if command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files ollama.service >/dev/null 2>&1; then
  if [ "$(systemctl is-enabled ollama 2>/dev/null || true)" = "enabled" ]; then
    echo "✔ Ollama démarre automatiquement avec l'ordinateur."
  else
    echo "⚠ Ollama ne démarre pas tout seul. Pour l'activer :"
    echo "    sudo systemctl enable --now ollama"
  fi
fi
