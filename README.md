# ARIA — IA domestique du cyberdeck (prototype v0.6)

## Installation (Kubuntu)

```bash
sudo apt install python3-rich python3-psutil
cd cyberdeck
python3 aria.py            # avec animations
python3 aria.py --rapide   # sans animations
```

## Interface Textual (recommandée)

```bash
sudo apt install python3-textual
python3 aria_tui.py
```

Discussion à gauche, état du deck en direct et programmes cliquables à droite.
Raccourcis : F1 aide, F2 état, F3 journal, Ctrl+L effacer, Ctrl+Q mettre en veille.
`aria.py` reste disponible comme interface de secours (mêmes commandes, même mémoire).

## Niveau 3 : conversation libre (optionnel)

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull llama3.2:3b
```

Au démarrage, ARIA indique si son « module de réflexion » est en ligne.
Tout ce qu'elle ne reconnaît pas par mot-clé est envoyé au modèle.
Réglages dans `config.json` → `ia_locale` : `modele`, `souvenirs` (nombre d'échanges
retenus), `longueur_max` (longueur des réponses), `active` (false pour désactiver).

## Lancer ARIA automatiquement à l'ouverture de session (KDE)

```bash
./demarrage.sh                      # interface classique (aria.py)
./demarrage.sh --tui                # interface Textual (aria_tui.py)
./demarrage.sh --tui --plein-ecran  # Textual en plein écran (Ctrl+Maj+F pour en sortir)
./demarrage.sh --etat         # vérifier si c'est installé
./demarrage.sh --retirer      # désinstaller
```

Le script crée seulement `~/.config/autostart/aria.desktop`. Quand ARIA se met en veille,
le terminal reste ouvert. Au démarrage, ARIA attend jusqu'à 20 s qu'Ollama soit prêt
(réglage `attente_demarrage` dans `ia_locale`).

## Personnaliser (sans toucher au code) : `config.json`

- `nom_ia`, `nom_deck` : noms affichés
- `vitesse_texte` : vitesse de l'effet « machine à écrire »
- `programmes` : programmes lançables (`dans_terminal: true` pour les programmes en mode texte)
- `visite` : étapes de la visite guidée
- `connaissances` : questions/réponses par mots-clés (sans accents ni majuscules ; `{ia}`, `{deck}`, `{utilisateur}` sont remplacés automatiquement)

- `personnalite` : tutoiement, caractère et histoire d'ARIA (ce qu'elle sait d'elle-même)

## Mémoire

- `~/.config/cyberdeck/memoire.json` : ton nom, le nombre de démarrages, la date de première activation
- `~/.config/cyberdeck/journal.json` : le journal d'ARIA. À chaque `quitter`, elle résume la
  conversation en 1 ou 2 phrases. Elle relit ses 5 derniers souvenirs à chaque démarrage
  (réglage `souvenirs_long_terme` dans `ia_locale`).

## Commandes

`aide`, `visite`, `état`, `programmes`, `lancer <nom|n°>`, `batterie`, `température`,
`mémoire`, `disque`, `réseau`, `heure`, `date`, `appelle-moi`, `efface`, `oublie`, `journal`, `efface ton journal`, `quitter`

## Prochaines étapes

- Niveau 4 : accès internet surveillé (lecture seule, validation des sites, journal)
- Interface graphique native : PySide6/Qt (natif KDE), en réutilisant la classe `Aria`
