# ARIA — IA domestique du cyberdeck (prototype v0.7)

## Organisation du code

| Fichier | Rôle |
|---|---|
| `aria_core.py` | Le « cerveau », sans affichage : config, mémoire, journal, capteurs, alertes, dialogue avec Ollama |
| `aria.py` | Interface terminal classique (rich) et commandes d'ARIA |
| `aria_tui.py` | Interface plein écran (Textual), réutilise `aria.py` |
| `config.json` | Personnalité, programmes, visite, connaissances |
| `demarrage.sh` | Lancement automatique à l'ouverture de session KDE |

Une future interface (Qt, voix…) n'aura qu'à importer `aria_core.py`.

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
Raccourcis : F1 aide, F2 état, F3 journal, Ctrl+L effacer, Ctrl+Q mettre en veille,
Échap pour afficher d'un coup la phrase qu'ARIA est en train d'écrire.
`python3 aria_tui.py --rapide` désactive l'effet machine à écrire.
`aria.py` reste disponible comme interface de secours (mêmes commandes, même mémoire).

## Niveau 3 : conversation libre (optionnel)

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull llama3.2:3b
```

Au démarrage, ARIA indique si son « module de réflexion » est en ligne.
Tout ce qu'elle ne reconnaît pas par mot-clé est envoyé au modèle.
La réponse s'affiche au fur et à mesure que le modèle l'écrit (streaming) : plus besoin
d'attendre la fin de la réflexion. Ctrl+C (interface classique) coupe une réponse en cours.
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

## Historique des versions

- **v0.7** : code séparé en `aria_core.py` (cerveau) + interfaces ; réponses du modèle en
  streaming ; effet machine à écrire dans l'interface Textual (Échap pour passer).
- **v0.6** : interface Textual, journal de mémoire, lancement automatique.

## Prochaines étapes

- Mémoire plus intelligente : ne relire que les souvenirs utiles à la question
- Voix : Piper (synthèse) et faster-whisper (reconnaissance), touche « appuyer pour parler »
- Niveau 4 : accès internet surveillé (lecture seule, validation des sites, journal)
- Interface graphique native : PySide6/Qt (natif KDE), en réutilisant la classe `Aria`
