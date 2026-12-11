# ARIA — IA domestique du cyberdeck (prototype v0.9)

## Organisation du code

| Fichier | Rôle |
|---|---|
| `aria_core.py` | Le « cerveau », sans affichage : config, mémoire, journal, capteurs, alertes, dialogue avec Ollama |
| `aria_memoire.py` | La mémoire intelligente : choisit les souvenirs utiles à chaque question |
| `aria_voix.py` | La voix : parler (Piper) et écouter (faster-whisper) |
| `aria_outils.py` | Les outils : son, luminosité, dossiers, écran… toujours avec confirmation |
| `aria_rappels.py` | Les rappels et minuteurs (confiés à systemd) |
| `aria_rappel.py` | Lancé par systemd à l'heure d'un rappel : notification + voix |
| `installer_voix.sh` | Installe la voix (une seule fois) |
| `aria.py` | Interface terminal classique (rich) et commandes d'ARIA |
| `aria_tui.py` | Interface plein écran (Textual), réutilise `aria.py` |
| `aria_qt.py` | Interface graphique (Qt) avec visage animé, réutilise `aria.py` |
| `aria_etat.py` | État détaillé : VPN, IP publique et localisation, Wi-Fi, débit, disques, Bluetooth et batteries, son |
| `aria_agenda.py` | Lecture de l'agenda iCloud (CalDAV, lecture seule) |
| `configurer_agenda.py` | Donne à ARIA l'accès à l'agenda iCloud (identifiant Apple + mot de passe pour app) |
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

## Interface graphique Qt (visage animé)

```bash
sudo apt install python3-pyside6.qtwidgets python3-pyside6.qtgui python3-pyside6.qtcore
python3 aria_qt.py
```

Une vraie fenêtre KDE : le visage d'ARIA à gauche, la discussion au centre, l'état du deck,
le bilan et les programmes à droite. Mêmes raccourcis que l'interface Textual (F1 à F8, Échap, Ctrl+L),
F8 ouvre les mails dans un tableau. Fermer la fenêtre la laisse en veille dans la barre des tâches ;
Ctrl+Q (ou « quitter ») l'éteint. `--rapide` désactive l'effet machine à écrire.

Le visage vient de portraits PNG **personnels, hors du dépôt**, dans `~/.local/share/cyberdeck/visage/` :
`bouche_0.png` (repos) à `bouche_3.png` (bouche grande ouverte) et `cligne.png` (yeux fermés).
La bouche suit le volume de la voix Piper (ou bouge pendant l'écriture si la voix est coupée),
les yeux clignent, un halo magenta pulse quand ARIA réfléchit. Sans portraits, un visage
holographique simple est dessiné à la place.

`./demarrage.sh --qt` la lance à l'ouverture de session (sans terminal).

**État du deck en onglets** : SYSTÈME (capteurs, autonomie, programme le plus gourmand, débit),
VPN (actif ou non, IP publique, lieu et fournisseur vus par internet, Wi-Fi et signal, IP locale),
DISQUES (chaque partition et la clé USB, place libre) et BLUETOOTH (objets connectés et leur batterie,
sortie son et volume). Un ⚠ s'affiche sur l'onglet s'il faut y jeter un œil (pas de VPN, disque plein,
batterie d'un appareil faible). L'adresse publique vient d'ipinfo.io, au plus toutes les 5 minutes.
À la voix : « mon VPN », « mon adresse IP », « batterie de mon casque », « mes appareils connectés ».

**Personnalité (F9)** : son nom, son caractère, tutoiement ou vouvoiement, son histoire (une phrase par
ligne, `{ia}`, `{utilisateur}`, `{deck}`), sa créativité, la longueur de ses réponses et la vitesse
d'écriture. Enregistré dans `~/.config/cyberdeck/reglages_perso.json`, **hors du dépôt** (un `git pull`
ne l'écrase jamais), appliqué dès sa réponse suivante. Pour revenir aux réglages d'origine : supprimer ce fichier.

## Agenda iCloud (lecture seule)

ARIA lit ton calendrier Apple en CalDAV, sans bibliothèque à installer. Elle réutilise le « mot de passe
pour app » de ton compte mail iCloud s'il existe ; sinon (ou si ton identifiant Apple n'est pas ton
adresse iCloud) : `python3 configurer_agenda.py`.
« mon agenda », « qu'est-ce que j'ai demain ? », « j'ai quoi cette semaine ? », « mon agenda mercredi »,
« mon prochain rendez-vous ». Au premier démarrage du jour, elle annonce ce qui reste de prévu aujourd'hui.

Elle peut aussi écrire, toujours après ton « oui » : « note un rendez-vous chez le dentiste mardi à 14h30 »,
« déplace le dentiste à jeudi 16h », « annule le rdv de demain matin », « remets le rendez-vous ».
F10 (ou le bouton 📅) ouvre la fenêtre Agenda : semaine ou mois aux couleurs de tes calendriers,
« + Nouveau RDV » (ou double-clic sur un jour vide), double-clic sur un RDV pour le modifier, Suppr pour
le supprimer. Jamais de participants ni d'invitations ; les calendriers partagés en lecture seule (🔒),
les RDV qui se répètent ou avec participants restent intouchables : modifie-les sur l'iPhone.

## Interface Textual

```bash
sudo apt install python3-textual
python3 aria_tui.py
```

Discussion à gauche, état du deck en direct et programmes cliquables à droite.
Raccourcis : F1 aide, F2 état, F3 journal, F4 mes applications, F5 parler au micro, F6 vérification on/off, Ctrl+L effacer, Ctrl+Q mettre en veille,
Échap pour afficher d'un coup la phrase qu'ARIA est en train d'écrire (et la faire taire).
`python3 aria_tui.py --rapide` désactive l'effet machine à écrire.
`aria.py` reste disponible comme interface de secours (mêmes commandes, même mémoire).

## Niveau 3 : conversation libre (optionnel)

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull gemma3:4b
```

Au démarrage, ARIA indique si son « module de réflexion » est en ligne.
Tout ce qu'elle ne reconnaît pas par mot-clé est envoyé au modèle.
La réponse s'affiche au fur et à mesure que le modèle l'écrit (streaming) : plus besoin
d'attendre la fin de la réflexion. Ctrl+C (interface classique) coupe une réponse en cours.
Réglages dans `config.json` → `ia_locale` : `modele`, `souvenirs` (nombre d'échanges
retenus), `longueur_max` (longueur des réponses), `active` (false pour désactiver).

## La voix (optionnelle)

ARIA peut parler à voix haute et t'écouter au micro, entièrement en local (processeur,
sans internet une fois installée).

```bash
./installer_voix.sh
```

Le script installe `python3-venv` et `alsa-utils` si besoin, crée un Python à part dans
`.venv/` (avec Piper et faster-whisper), télécharge la voix française `fr_FR-siwis-medium`
et le modèle de reconnaissance Whisper `small` (environ 600 Mo en tout, dans
`~/.local/share/cyberdeck/voix/`), puis fait parler ARIA pour tester le haut-parleur.
Ensuite, rien ne change : `python3 aria_tui.py` utilise `.venv/` tout seul.

- **Elle parle** pendant qu'elle écrit, phrase par phrase (les messages techniques en gris
  restent silencieux). **Échap** la fait taire ; `tais-toi` la rend muette, `reparle` lui
  rend la voix.
- **Elle écoute** : **F5** (ou le bouton 🎙, ou la commande `écoute`), parle, puis **F5** (ou
  Entrée) quand tu as fini ; ta phrase est traitée comme si tu l'avais tapée. Ce mode
  (`"mode_ecoute": "touche"`) marche même avec la télé allumée. Dans une pièce calme,
  `"mode_ecoute": "silence"` s'arrête tout seul quand tu te tais.
- **Tu vérifies avant d'envoyer** : ce qu'elle a compris s'écrit dans la zone de saisie (bordure
  verte). Corrige si besoin, puis Entrée ; Échap annule. Dans le terminal classique, la phrase
  est pré-remplie sur la ligne. Pour l'activer ou la couper : **F6**, ou la commande
  `vérification on` / `vérification off` (le choix est gardé au prochain démarrage ;
  `"verifier_avant_envoi"` dans config.json ne sert plus que de réglage par défaut).

Réglages (`voix` dans `config.json`) : `active` (false pour tout couper), `voix_piper`,
`vitesse_parole` (1.2 = plus lent), `mode_ecoute` (`touche` ou `silence`), `facteur_seuil`, `modele_whisper` (`base` = plus rapide, `small` =
plus précis), `precision_whisper` (1 = rapide, 5 = précis), `silence_fin` (secondes), `attente_parole`, `lecteur` / `enregistreur`.

**Elle comprend mal ?** `.venv/bin/python test_ecoute.py` enregistre une phrase, te la fait
réécouter et la transcrit avec plusieurs réglages (`--rejouer` pour réutiliser le même son).

**Le micro ne marche pas ?** `.venv/bin/python test_micro.py` affiche le volume en direct et
dit quoi régler. Un bruit de fond au-dessus de 15000 veut dire que le micro **sature** (volume
d'entrée trop fort) : baisse-le vers 30 % dans les réglages son de KDE, ou dans `alsamixer`. Si `arecord` ne capte rien, essaie `parec` (le micro choisi dans les réglages
son de KDE) : `.venv/bin/python test_micro.py parec`, et s'il marche, mets
`"enregistreur": "parec"` dans `config.json` (paquet `pulseaudio-utils`).

Autres voix françaises : `fr_FR-upmc-medium`, `fr_FR-tom-medium`, `fr_FR-gilles-low`…
(`./installer_voix.sh fr_FR-upmc-medium`, puis changer `voix_piper`).
Pour tout désinstaller : `rm -rf .venv ~/.local/share/cyberdeck/voix`.

## Les outils : ARIA agit sur le deck (avec ta permission)

ARIA comprend quelques demandes précises, au clavier ou au micro :

| Tu dis… | Elle fait… |
|---|---|
| « baisse le son », « monte le son de 20 », « volume 40 », « coupe le son », « remets le son » | règle le son (`wpctl`, sinon `pactl` ou `amixer`) |
| « luminosité 50 », « baisse la luminosité », « luminosité au minimum » | règle l'écran (par KDE, sinon `brightnessctl`) |
| « ouvre mes documents » (téléchargements, images, musique, vidéos, bureau, dossier du deck) | ouvre le dossier |
| « lance firefox », « lance claude », « démarre steam », « lance le navigateur » | lance une application installée (celles du menu de KDE ; `mes applications` pour la liste) |
| « ferme firefox », « quitte steam » | ferme une application ouverte (comme la croix de la fenêtre) |
| « coupe le wifi », « active le wifi », « mets le mode avion », « désactive le mode avion » | Wi-Fi (`nmcli`) |
| « coupe le bluetooth », « active le bluetooth » | Bluetooth (`bluetoothctl`) |
| « fais une capture d'écran », « capture de la fenêtre dans 5 secondes » | capture (Spectacle), rangée dans Images › Captures d'écran |
| « pause », « musique suivante », « morceau précédent », « reprends la musique », « quelle chanson ? » | pilote le lecteur ouvert (Spotify, Firefox, VLC, Elisa… ; `playerctl` conseillé) — **sans confirmation** |
| « verrouille l'écran », « éteins l'écran » | verrouille la session, éteint l'écran |
| « mets l'ordinateur en veille », « redémarre le PC », « éteins l'ordinateur » | veille, redémarrage, arrêt |

**Elle demande toujours avant d'agir** : « Je vais baisser le son de 10 %. » puis
« Je le fais ? ». Réponds `oui` / `non` au clavier, ou **F5** pour répondre au micro.
Tout ce qui n'est pas un « oui » clair annule. Éteindre et redémarrer sont annoncés
en rouge, et elle écrit son journal avant.

Ce n'est pas le modèle de langage qui décide : la reconnaissance se fait par des règles
simples dans `aria_outils.py` (un petit modèle pourrait mal comprendre ou inventer).
Une question (« comment baisser le son ? ») ne déclenche rien.

La luminosité passe par KDE, sinon par systemd-logind (aucun droit spécial). En dernier recours,
il faut `brightnessctl` (`sudo apt install brightnessctl`), puis, une seule fois,
`sudo usermod -aG video $USER` et se déconnecter / reconnecter.

Réglages dans `config.json`, section `outils` :
- `actifs` : `false` pour tout désactiver ;
- `pas` : de combien monter ou baisser (10 %) ;
- `sans_confirmation` : outils à lancer sans demander, par exemple `["volume", "luminosite"]`
  (possibles : `volume`, `luminosite`, `dossier`, `application`, `fermer`, `wifi`, `bluetooth`,
  `capture`, `verrouiller`, `ecran`, `veille`).
- `toujours_confirmer` : la musique ne demande pas par défaut ; `["musique"]` pour qu'elle demande.
  Éteindre et redémarrer demandent **toujours** confirmation.

## Rappels et minuteurs

- `rappelle-moi dans 10 minutes de sortir le linge`
- `rappelle-moi à 18h30 d'appeler maman`, `préviens-moi à 7 h de me lever` (demain si l'heure est passée)
- `fais-moi penser dans un quart d'heure à prendre mes médicaments`
- `minuteur 5 minutes`, `mets un minuteur de 3 minutes pour les pâtes`
- `mes rappels` pour la liste, `annule mes rappels` pour en annuler

Le rappel est confié à **systemd** : il arrive **même si ARIA est fermée** (une notification qui reste
à l'écran, et la voix d'ARIA). Un redémarrage de l'ordinateur efface les rappels en attente.

## Le bilan surveillé

L'encart **BILAN** (à droite, sous l'état du deck) affiche en permanence ce qui demande ton
attention, avec un conseil. Il est vert quand tout va bien, orange s'il y a un souci, rouge si c'est urgent.
ARIA le dit aussi à voix haute, avec une notification du bureau, **une seule fois par problème** :

- **Batterie** (sans chargeur) : à 25 % elle te conseille de brancher, à 15 % elle insiste,
  à 8 % c'est critique et elle te le rappelle toutes les 5 minutes. Quand tu branches, elle te remercie.
  À 100 % sur secteur, elle te dit que tu peux débrancher.
- **Mémoire vive** pleine : elle te dit quel programme en prend le plus.
- **Processeur** à plus de 90 % pendant une minute : elle te dit quel programme le fait travailler.
- **Disque** presque plein, **température** trop haute, **hors ligne**.

`bilan` (ou **F7**) donne le point complet. Tous les seuils se règlent dans `config.json`,
section `surveillance` (`"batterie": [25, 15, 8]`, `"notification": false` pour la voix seule,
`"active": false` pour tout couper).

## Les mots anglais et les sites web

Whisper écoute en français : il écorche les noms anglais (« Faillefox », « you tube »).
ARIA lui donne une liste de mots à guetter (YouTube, Firefox, Spotify, Discord, GitHub…, plus
tes applications), puis corrige ce qui reste juste après « lance », « ouvre », « ferme », « sur ».

- `apprends le mot Kdenlive` (à **écrire** au clavier, bien orthographié), `mes mots`,
  `oublie le mot Kdenlive` : ton vocabulaire à toi.
- `ouvre youtube`, `va sur github` : si aucune application ne porte ce nom, ARIA ouvre le site
  dans ton navigateur (YouTube, Gmail, GitHub, Netflix, Twitch, Wikipédia, Deezer, iCloud…).
- `cherche des recettes de crêpes sur youtube`, `mets Daft Punk sur YouTube`,
  `cherche sur google …` : une recherche. (Confirmation demandée, comme les autres outils ;
  ajoute `"site"` à `sans_confirmation` dans `config.json` pour t'en passer.)

## Les e-mails

ARIA lit tes boîtes en IMAP en lecture seule : lire un mail ne le marque pas comme lu, et elle
n'envoie jamais rien. Elle ne modifie ta boîte que sur demande, **après ta confirmation** :

- « corbeille 3 », « mets les mails d'Amazon à la corbeille », « mets les arnaques à la corbeille » :
  les mails vont dans la **corbeille** de ta messagerie (récupérables ~30 jours), jamais effacés
  définitivement ; jamais toute une boîte d'un coup ;
- « marque comme lus le 3 », « marque tout comme lu ».

Les numéros sont ceux de « mes expéditeurs ». ARIA cherche d'abord sans rien toucher, annonce le
nombre exact de mails, et ne fait rien sans ton « oui ».

1. Dans un terminal : `python3 configurer_mail.py` (ou dis « configure mes mails » à ARIA).
   - **Gmail** : il faut un *mot de passe d'application*, avec la validation en 2 étapes activée :
     https://myaccount.google.com/apppasswords
   - **iCloud** : il faut un *mot de passe pour app* : https://account.apple.com › Connexion et sécurité.
   - **Proton** : il faut **Proton Mail Bridge** (offre payante) lancé sur le deck, avec l'adresse
     et le mot de passe affichés par Bridge.
   Le mot de passe est tapé sans s'afficher et rangé dans KWallet (`secret-tool`, paquet
   `libsecret-tools`). S'il n'est pas installé, il va dans `~/.config/cyberdeck/mail_secrets.json`, lisible par toi seul.
2. Ensuite : `mes mails` (10 par page : `suivants`, `précédents`, `page 3`), `mes mails icloud`
   pour une seule boîte, `lis le 2`, `lis le suivant`, `résume le 1` (le résumé est fait par le modèle local :
   rien ne sort du deck), `lis-le`, `résume-le`.

Dans l'interface, **F8** (ou le bouton « ✉ Mes mails ») ouvre le navigateur : flèches pour
choisir, Entrée pour lire, R pour résumer, Échap pour fermer (jusqu'à 60 mails par boîte).

ARIA vérifie tes boîtes toutes les 5 minutes et annonce les nouveaux mails ; l'encart BILAN
affiche le nombre de non-lus. Section `mail` dans `config.json` : `verifier_minutes`,
`annoncer` (false pour ne plus les annoncer), `actif`.

### Mails d'arnaque

Chaque mail relevé est examiné (`aria_mail.soupcons`) : nom d'une marque (PayPal, Ameli, impôts, Colissimo, banques…)
envoyé depuis un domaine qui n'est pas le sien, adresse qui imite une marque, réponse détournée vers un autre domaine,
sujet pressant (« compte suspendu », « colis en attente »…), liens qui mènent ailleurs ou vers une adresse IP,
pièce jointe exécutable. Un mail suspect est marqué ⚠ (en rouge, avec les raisons en info-bulle dans la fenêtre Qt),
annoncé avec une mise en garde, et ARIA prévient avant de le lire ou le résumer.
« Est-ce que le 3 est une arnaque ? » donne les raisons. Ce n'est qu'un indice : rien n'est supprimé ni déplacé.

## Sauvegarde

`aria_sauvegarde.py` copie avec rsync (sans jamais rien effacer dans la copie), dans `~/Sauvegardes` :
la mémoire d'ARIA (sans les mots de passe), le visage, et le dossier `Moteur de jeu` de la clé (sans `build/`, `_deps/`).

```bash
python3 aria_sauvegarde.py              # une sauvegarde maintenant
python3 aria_sauvegarde.py --installer  # chaque semaine (minuteur systemd utilisateur)
python3 aria_sauvegarde.py --etat       # date et taille de la dernière
python3 aria_sauvegarde.py --retirer    # arrête la sauvegarde automatique
```

À ARIA : « fais une sauvegarde », « dernière sauvegarde ». Le bilan prévient si la dernière a plus de 10 jours.

## Ménage des disques

« Fais le ménage » (ou « mon disque est plein ») : ARIA mesure (`aria_menage.py`) et affiche un tableau numéroté.
Elle ne vide **elle-même** que ce qui se régénère : la corbeille (toutes les partitions), le cache de pip,
les miniatures — et seulement après ton « oui » (« nettoie le 1 », « nettoie tout », « vide la corbeille »).
Pour le reste (paquets apt, journaux, Flatpak, modèles Ollama non utilisés, builds du jeu, gros téléchargements,
partitions pleines), elle donne la commande ou le dossier : c'est toi qui décides.

## Internet (lecture seule)

ARIA lit le web elle-même, sans demander, et affiche toujours les liens consultés (`aria_web.py`) :

| Tu dis… | Elle fait… |
|---|---|
| « c'est quoi un cyberdeck ? », « qui est Ada Lovelace ? » | résumé de l'article Wikipédia (sinon, une recherche web) |
| « cherche sur internet le meilleur clavier silencieux » | recherche avec SearXNG (local) ou DuckDuckGo, lit les 3 premières pages, répond en citant [1] [2] [3] |
| « les actus », « les actus jeux vidéo » | derniers titres des flux RSS (`config.json` › `web` › `flux`) |
| un lien collé (« résume https://… », ou une question + le lien) | lit la page et la résume |

Elle n'envoie aucun formulaire, ne se connecte à aucun compte, n'achète rien et ne télécharge que du texte.
Le contenu des pages est donné au modèle comme une simple donnée (il doit ignorer les instructions qu'il contient).
« … sur Google » ou « … sur YouTube » ouvre toujours le navigateur. `"web": {"actif": false}` coupe tout.

### SearXNG : le moteur de recherche du deck

Les recherches passent d'abord par **SearXNG**, un moteur libre installé sur le deck dans Docker : il
interroge lui-même plusieurs moteurs (Google, Bing, DuckDuckGo…), sans compte, sans clé, sans
blocage anti-robot. Il n'écoute que sur `127.0.0.1:8888` (invisible depuis le réseau) et redémarre
avec le deck. S'il ne répond pas, ARIA se rabat sur DuckDuckGo.

- Installer ou réinstaller : `bash installer_searxng.sh` (réglages dans `~/.config/searxng/`,
  clé secrète générée sur place, jamais dans le dépôt).
- Voir s'il tourne : `docker ps --filter name=searxng` ; l'ouvrir dans le navigateur : http://127.0.0.1:8888
- Arrêter / relancer : `docker stop searxng` / `docker start searxng`.
- Ne plus s'en servir : `"web": {"searxng": ""}` dans `config.json`.

## Briefing du matin

Au premier démarrage de la journée : météo, agenda, rappels du jour, appareils Bluetooth à recharger, un titre
d'actualité par source. Sur demande (« mon briefing », « fais-moi le point ») : tout ça plus les mails non lus de la
semaine, ceux que tu surveilles et les arnaques repérées. Réglages : `config.json` › `briefing`.

## Désencombrer les mails

« Qui m'envoie le plus de mails ? » : tous les non-lus regroupés par expéditeur (en-têtes seulement), avec ceux qui
proposent un désabonnement. « Désabonne-moi du 3 » ouvre la page de désabonnement (c'est toi qui confirmes), et
jamais pour un mail suspect : se désabonner d'une arnaque confirme que ton adresse existe. Rien n'est supprimé.

## La météo

`ma ville est Lyon` (ou `j'habite à Lyon`) une seule fois, puis : `météo`, `météo demain`,
`va-t-il pleuvoir ?`, `météo à Paris`… ARIA ajoute ses conseils (parapluie, verglas, froid, chaleur).
Au premier démarrage de la journée, elle te donne la météo en deux phrases
(`"meteo": {"au_demarrage": false}` dans `config.json` pour l'en empêcher).
Les données viennent d'[Open-Meteo](https://open-meteo.com) (gratuit, sans compte) ; seules les
coordonnées de ta ville sont envoyées.

## Santé de la batterie

`santé de la batterie` : capacité actuelle comparée à celle d'origine, nombre de cycles, autonomie
moyenne de la semaine, et les 7 derniers jours. ARIA note chaque décharge quand elle est allumée
(`~/.config/cyberdeck/batterie.json`) ; après quelques semaines, elle compare ton autonomie du début
à celle d'aujourd'hui. Si la batterie passe sous 80 % de santé (`"usure"` dans la section
`surveillance`), elle te prévient (au plus une fois par mois) et l'encart BILAN le signale.

### Mode de charge (conservation)

« Mode conservation » : la batterie s'arrête vers 80 % (réglage `charge_types` = `Long_Life` des Lenovo IdeaPad),
idéal quand le deck reste branché. « Charge complète » avant de partir, « charge rapide », « mode de charge » pour
savoir où on en est. ARIA remet le mode choisi à chaque démarrage. La première fois, elle affiche une commande
à lancer avec sudo (une règle udev qui lui donne le droit de changer ce seul réglage).

## Offres d'emploi

« Mes offres d'emploi » (« … de la semaine », « … du jour ») : ARIA lit les alertes reçues de LinkedIn, Indeed,
France Travail, Welcome to the Jungle, HelloWork, Apec… et le modèle en sort un tableau Poste / Entreprise / Lieu.
Les messages et invitations LinkedIn sont ignorés. Rien n'est marqué comme lu.

## Lancer ARIA automatiquement à l'ouverture de session (KDE)

```bash
./demarrage.sh                      # interface classique (aria.py)
./demarrage.sh --qt                 # interface graphique Qt (aria_qt.py), sans terminal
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
- `~/.config/cyberdeck/journal.json` : le journal d'ARIA. Elle résume la conversation en 1 ou
  2 phrases **en cours de route** : tous les 6 échanges avec le modèle (`journal_tous_les`),
  après 2 minutes sans message dans l'interface Textual (`journal_apres_inactivite`, en
  secondes), et en quittant. Si le deck s'éteint d'un coup, presque rien n'est perdu. Tu peux aussi lui dicter un souvenir mot pour mot :
  `retiens que mon jeu s'appelle Neon Rift`.
- `~/.config/cyberdeck/vecteurs.json` : l'index de recherche du journal (recalculé si besoin).

### Oublier un souvenir précis

- `oublie le dernier souvenir`
- `oublie le souvenir sur l'humilité` : elle montre les souvenirs trouvés, numérotés ; tu choisis
  (`1`, `1 3`, `tous` ou `non`). S'il n'y en a qu'un, elle demande « J'oublie ce souvenir ? ».

### Prononciation de ton nom

Un pseudo comme « j3rry » est lu « Jéri » (les chiffres deviennent des lettres, puis le mot est
écrit à la française). Pour une autre prononciation : `mon nom se prononce Djéri`. Écris-le **à la
française** : « Jerry » est lu comme de l'anglais, avec un r que la voix française ne sait pas dire. `prononce mon nom`
pour l'entendre. Le nom affiché à l'écran ne change pas.

### Mémoire intelligente

À chaque message envoyé au modèle, ARIA ne relit pas tout son journal : elle choisit les
souvenirs **liés à la question** (3 au maximum) et les **2 plus récents**. Une ligne
`📖 souvenirs relus : …` montre lesquels.

Pour qu'elle retrouve les souvenirs par le sens (« mon jeu vidéo » retrouve « mon RPG ») :

```bash
ollama pull nomic-embed-text    # petit modèle (~270 Mo), rapide sur processeur
```

Sans lui, elle cherche par mots-clés, ce qui marche déjà bien pour les noms précis.
Un mot rare en commun avec la question compte toujours, même avec les embeddings.

`souvenirs <sujet>` affiche ce qu'elle trouve, avec un score de **proximité** par le sens
(même pour un « mot exact »). Un souvenir trouvé par le sens doit passer deux filtres :
au moins `seuil_pertinence` (0,6), et pas plus de `ecart_pertinence` (0,05) sous le
meilleur score. En français, `nomic-embed-text` donne souvent 55-65 % à tout : c'est
l'écart qui fait le tri. Pour un modèle plus à l'aise en français, essaie
`ollama pull bge-m3` puis `"modele_vecteurs": "bge-m3"` (plus gros : ~1,2 Go).

Réglages (`ia_locale` dans `config.json`) : `modele_vecteurs` (`""` pour désactiver),
`souvenirs_pertinents`, `souvenirs_recents`, `seuil_pertinence` (0 à 1), `ecart_pertinence`,
`afficher_souvenirs` (`false` pour cacher la ligne 📖).

## Commandes

`aide`, `visite`, `état`, `programmes`, `lancer <nom|n°>`, `batterie`, `température`,
`mémoire`, `disque`, `réseau`, `heure`, `date`, `appelle-moi`, `efface`, `oublie`, `journal`,
`souvenirs <sujet>`, `retiens que <…>`, `efface ton journal`, `écoute`, `tais-toi`, `reparle`, `quitter`

## Historique des versions

- **v0.46** : ARIA ↔ Mana World (`aria_jeu.py`, fenêtre 🎮 dans PROGRAMMES : `aria_qt_jeu.py`).
  - « où en est mon jeu ? » : branche, derniers commits, fichiers modifiés ou non suivis, autres copies
    (worktrees) — en lecture seule : ARIA ne fait jamais de commit, de checkout ni de push.
  - Notes de développement : « note pour mon jeu : … », « mes notes du jeu », « retire la note 2 du jeu »
    (`~/.config/cyberdeck/notes_jeu.json`, avec la branche du moment).
  - Elle voit quand le jeu tourne : au lancement, elle rappelle ta dernière note ; à la fin d'une session,
    elle propose d'en noter une.
  - « compile mon jeu » (cmake --build, après ton « oui », en arrière-plan, erreurs affichées) et
    « lance mon jeu » (`./build/mana` depuis le dossier du jeu).
  - Quand tu lui parles du jeu, le modèle reçoit son état réel (commits, notes) : elle sait où tu en étais.
  - Réglages : config.json › `jeu` (dossier vide = « Moteur de jeu/mana-world » sur Donnees ou la clé).
- **v0.46.2** : ARIA laisse Ollama à Écho pendant une partie.
  - Curiosité et ménage automatique en pause tant que Mana World tourne (gemma3 ne traite qu'une
    demande à la fois : sinon Écho attendait jusqu'à 2 min).
  - Au lancement du jeu, ARIA transmet son modèle à Écho (`MANA_ECHO_MODELE`) : un seul modèle en mémoire.
- **v0.46.3** : ARIA moins enthousiaste. Règle TON (pas de « je suis contente que », « excellente idée »,
  un avis honnête avec ses réserves) ; les exemples d'accord au féminin ne sont plus « ravie, contente ».
- **v0.47** : documents Markdown (`aria_document.py`), rangés dans `~/Documents/ARIA/` et ouverts aussitôt.
  - « fais-moi un md sur … » : le modèle écrit le document (titre, sections, « à compléter » s'il ne sait pas).
  - « mets ta réponse dans un md » : sa dernière réponse, telle quelle (sans le modèle).
  - « résume notre discussion dans un md » : compte rendu (idées, décisions et choses à faire).
  - Jamais d'écrasement : un nom déjà pris reçoit « -2 », « -3 »…
- **v0.47.1** : elle faisait semblant d'écrire le md (« je lance la création… ») et « montre-moi le
  markdown… Documents » ouvrait le dossier. Le md passe maintenant avant le jeu et les dossiers, accepte
  « le markdown », « ce md »… ; un « oui » juste après sa proposition écrit le compte rendu ; le prompt
  lui interdit d'annoncer un fichier. Un document qui parle du jeu reçoit les personnages, l'état du
  dépôt et les notes. Personnages du jeu dans le prompt fixe (config.json › jeu › personnages) :
  Écho est un homme (« il ») et ce n'est pas toi.
- **v0.47.2** : « fais un md au niveau du gameplay » et « résume tes suggestions dans un md » répondaient « Sur quel sujet ? » : le sujet se lit aussi après « au niveau de », « concernant », « côté »…, et « tes suggestions / tes idées » donne le compte rendu. Les idées de jeu notées dans PLAN.md (radio pirate…) lui sont données quand on parle du jeu, pour qu'elle n'invente plus. Elle ne dit plus avoir « mis en place » ou testé quoi que ce soit. Accord avec toi : config.json › personnalite › genre_operateur (« m », « f » ou vide = tournures neutres, plus de « tu es sûre »).
- **v0.47.3** : quand ARIA lance Mana World, ce que le jeu écrit (raylib, lignes « [Écho] … ») va dans `~/.local/share/cyberdeck/journaux/jeu.log` au lieu d'être jeté ; la partie précédente est gardée en `jeu.log.1`.
- **v0.51.2** : « mets tous mes mails (non lus) en lus », « mets-les tous en mails lus », « passe le 3 en lu » sont compris comme « marque comme lu » (avec confirmation) au lieu de réafficher la liste ou de partir au modèle.
- **v0.51.3** : pause de sécurité iCloud. Si Apple refuse le mot de passe pour app, ARIA arrête d'essayer les mails et l'agenda iCloud pendant 24 h (au lieu de réessayer toutes les 5 min, ce qui fait bloquer le compte Apple). La pause se lève dès qu'un nouveau mot de passe est enregistré avec configurer_mail.py.
- **v0.51.1** : mails plus robustes. Une boîte qui met plus de 20 s à répondre (Gmail) est réessayée une fois, et une erreur nomme la boîte au lieu de « The read operation timed out ». « efface / supprime / jette tous mes mails (non lus) » vise toute la liste affichée par « mes mails » (avec confirmation), au lieu de la réafficher.
- **v0.51.0** : notifications sur le téléphone, même page fermée (Web Push, `aria_push.py`). Sur la page mobile ouverte depuis l'icône d'écran d'accueil (iOS 16.4+), bouton 🔔 : les rappels et minuteurs (même ARIA fermée) et les alertes d'ARIA (mails suivis, prix, compilation, batterie) arrivent sur le téléphone. Contenu chiffré de bout en bout ; clé et abonnements dans `~/.local/share/cyberdeck/` (droits 600). Dépendance : `pip install "pywebpush<2.1"` (compatible avec la version de cryptography déjà installée).
- **v0.50.0** : la voix suit l'appareil. Un message envoyé depuis le téléphone (clavier ou micro) : ARIA répond à voix haute sur le téléphone seulement, le PC se tait ; depuis le PC, le PC parle seul (le téléphone affiche toujours le texte). Page fermée sur le téléphone : le PC reprend la parole. La voix ne va qu'à la page ouverte en dernier, un morceau n'est jamais joué deux fois, et le micro de l'iPhone est rendu dès la fin de l'enregistrement (plus d'écho).
- **v0.49.1** : le point du matin sur le téléphone. À la première ouverture de la page mobile dans la journée (mêmes règles que sur le PC : briefing › auto, heure_matin, une fois par jour), ARIA dit le point du jour sur le téléphone. Le son reçu avant le premier toucher (Safari l'exige) est gardé : le bouton « 🔇 Touche pour écouter » clignote et rejoue tout.
- **v0.49.0** : le micro du téléphone. Sur la page mobile ouverte en HTTPS (Tailscale), un bouton 🎤 : un toucher pour parler, un second pour envoyer (30 s au plus). L'enregistrement est décodé par ffmpeg et transcrit par le même Whisper que le micro du PC, puis envoyé à ARIA comme une phrase tapée. Rien ne sort du PC.
- **v0.48.1** : ARIA sur le téléphone hors de la maison, via Tailscale. Si Tailscale tourne avec le HTTPS activé (console Tailscale › DNS › MagicDNS + HTTPS Certificates, puis `sudo tailscale serve --bg 8765`), le code QR donne l'adresse `https://<pc>.<tailnet>.ts.net` : privée (tes appareils seulement, pas Funnel), jeton toujours exigé, aucun port à ouvrir. Sinon l'adresse 100.x de Tailscale, sinon le Wi-Fi. Sur iPhone, si Safari dit « serveur introuvable », désactiver le relais privé iCloud / « Limiter le suivi de l'adresse IP ».
- **v0.48.0** : ARIA sur le téléphone (`aria_mobile.py`). Avec `"mobile": {"actif": true, "port": 8765}` dans config.json, ARIA lance un petit serveur web : sur le même Wi-Fi, le téléphone scanne le code QR affiché au démarrage (ou sur « téléphone ») et voit le visage animé, la conversation, entend la voix de Piper et peut écrire à ARIA. Accès protégé par un jeton (`~/.local/share/cyberdeck/mobile_jeton`, droits 600) gardé ensuite dans un cookie ; HTTP en clair : réseau local ou VPN uniquement, jamais ouvert sur internet (pare-feu : `sudo ufw allow from 192.168.1.0/24 to any port 8765 proto tcp`). Les images du visage ne sont servies qu'avec le jeton. QR code : `pip install segno`. Mails : « supprime les mails de 1 à 17 » (plages, même « 1 à17 »), « supprime tous les mails non lus » et « supprime-les tous » juste après « mes mails » visent la liste affichée (toujours avec confirmation, corbeille seulement).
- **v0.47.6** : filtre en plus de la consigne : la réponse passe phrase par phrase, et une phrase qui promet de télécharger, d'enregistrer dans un dossier ou d'explorer des sites est retirée (et oubliée de la mémoire courte) ; une seule précision honnête la remplace à la fin.
- **v0.47.5** : ARIA ne promet plus de télécharger des fichiers ni de « faire des recherches » entre deux messages (elle ne lit que des pages de texte) : elle propose « cherche sur internet … » et donne des liens, l'utilisateur télécharge et vérifie les licences.
- **v0.47.4** : « rappelle-moi tes suggestions » était « corrigé » en « appelle-moi… » et la renommait « tes » : sans dictionnaire français installé, une liste de mots courants n'est plus jamais corrigée, et un mot courant (tes, mes, moi…) ne devient jamais ton nom. « mon nom est j3rry, prononcé Djéri » règle aussi la prononciation. « un md avec tes suggestions pour le jeu » écrit ses idées (et non un compte rendu vide).

- **v0.45** : le point du matin (`aria_briefing.py`). Au premier démarrage du jour, ou à ton premier
  message du matin si ARIA est restée ouverte la nuit, ou sur « briefing » : météo, agenda du jour,
  rappels, mails importants, une découverte de sa curiosité, appareils à recharger, un titre d'actualité.
  Les sources sont interrogées en même temps ; tableau à l'écran, résumé d'environ 30 s à la voix.
  Réglages dans config.json › `briefing`. Les idées pour la suite sont notées dans PLAN.md (section 7).

- **v0.44** : sa mémoire mieux tenue.
  - **🪪 Ma fiche** (`aria_fiche.py`, PARAMÈTRES › Ma fiche, « ma fiche », « ajoute à ma fiche : … ») :
    quelques faits sûrs sur toi, écrits par toi, toujours donnés au modèle (dans le prompt fixe, donc
    sans ralentir) ; ils comptent plus que les souvenirs. Fichier `~/.config/cyberdeck/fiche.json`.
  - **🧹 Ménage de la mémoire** (`aria_menage_memoire.py`, PARAMÈTRES › Ménage ou 📓 Souvenirs › Ménage,
    « fais le ménage de ta mémoire ») : souvenirs vides (l'heure, « présente-toi », « au revoir »),
    doublons, « retiens que … » à mettre sur ta fiche, anciens noms (« Néon Rift était un ancien nom »
    sur la fiche, ou « remplace Néon Rift par Mana World dans tes souvenirs »), et propositions du
    modèle (décochées : à vérifier). Rien ne change sans ta confirmation. Une fois par semaine, quand
    tu ne lui parles pas, elle prépare ces propositions et te le signale d'une ligne.
  - Curiosité : elle saute les PDF et les sites qui lui ont déjà répondu « erreur 403 ».

- **v0.43.1** : elle ne parle plus de toi à la 3e personne en te répondant (« il m'avait demandé… »).
  Ses souvenirs, écrits « j3rry m'a dit qu'il… », lui sont donnés réécrits à la 2e personne
  (« tu m'as dit que tu… », tes mots cités restent entre guillemets). Le résumé du journal ne
  transforme plus ton « toi » (= ARIA) en « lui ».

- **v0.43** : curiosité plus variée. Les thèmes tournent (jamais celui de la dernière fois, d'abord les
  moins explorés), en alternance avec ses souvenirs ; un souvenir proche des dernières recherches est
  écarté. Elle vise un aspect précis (technique, outil, projet…) au lieu des « dernières nouveautés ».
  Une requête qui s'éloigne du sujet ou qui ressemble à une ancienne (mots comme « innovations, 2026 »
  ignorés) est refusée. Elle ne relit jamais une page déjà utilisée, passe les pages d'accueil en dernier
  et saute les pages qui ne parlent pas de la recherche (pub, agence…). Les outils publics (Docker,
  SearXNG…) ne sont plus retirés des requêtes ; `curiosite.mots_prives` dans config.json liste les noms
  qui ne doivent jamais partir (Mana World, Écho…).

- **v0.42** : curiosité (`aria_curiosite.py`). Quand tu ne lui parles plus depuis 10 minutes (entre 9 h et
  23 h, branchée ou batterie au-dessus de 40 %, 3 fois par jour au plus), elle choisit un de tes centres
  d'intérêt ou un de ses souvenirs, cherche sur le web, lit une page et note ce qu'elle a appris. À ta
  prochaine discussion, elle peut t'en parler (une fois par découverte). Rien de personnel ne part vers
  les moteurs de recherche : ton nom et les noms propres de ses souvenirs sont retirés de la requête.
  Onglet 🔭 dans la colonne de droite, bouton 🔭 Curiosité dans PARAMÈTRES (réglages, sujets, explorer
  maintenant, découvertes). À la voix : « tes découvertes », « intéresse-toi à … », « va explorer »,
  « curiosité off ». Pages notées dans le journal du web (pourquoi : curiosité).

- **v0.41** : elle répond vite et parle davantage. Le prompt système reste fixe ; l'heure, l'état du deck
  (seulement s'il en est question ou en cas de problème) et les souvenirs utiles passent dans un
  « [Contexte…] » au début de chaque message. Ollama garde alors la conversation en cache : la première
  phrase est dite en 4 à 6 s au lieu de ~20 s (mesuré avec gemma3:4b sur le processeur). Préchauffage en
  arrière-plan au démarrage et après chaque écriture du journal ; mémoire courte taillée par blocs.
  Nouveau dans la fenêtre Personnalité (F9) : Bavardage (Concise / Normale / Bavarde) et « Elle relance la
  conversation » ; par défaut Normale, avec relance (`ia_locale › bavardage`, `relance` dans config.json).

- **v0.40** : encart PARAMÈTRES dans la fenêtre Qt, avec trois boutons. 🎭 Personnalité (F9, comme avant).
  🌐 Web (F11) : tout ce qu'ARIA a consulté (recherches, pages, quand, pourquoi, résultat), par période
  et avec un filtre ; double-clic pour ouvrir la page ; effacer le journal du web après confirmation.
  📓 Souvenirs (F12) : son journal en tableau, à chercher, corriger, compléter (« + Nouveau souvenir »)
  ou supprimer (après confirmation) ; les changements comptent tout de suite et la recherche par le sens
  est mise à jour (`aria_qt_parametres.py`).

- **v0.39.1** : mots de passe retrouvés même quand KWallet n'est plus le trousseau par défaut
  (`aria_secrets.py`). Proton VPN a installé gnome-keyring, qui a pris la place de KWallet : les mots de
  passe des mails, rangés dans KWallet, n'étaient plus trouvés. ARIA regarde maintenant les deux.

- **v0.39** : mise à la corbeille plus robuste. Si un serveur refuse le déplacement (vu sur une boîte
  Gmail), ARIA passe par une copie dans la corbeille puis retire ces mails seulement ; si le serveur
  dit qu'il est trop sollicité, elle attend 30 s et réessaie. Les refus sont notés dans
  `~/.config/cyberdeck/mail_refus.log`. Nouveau : `python3 diagnostic_mail.py` (lecture seule, aucun
  mot de passe affiché) pour voir, boîte par boîte, la connexion, la corbeille et les derniers refus.

- **v0.38** : fenêtre Agenda (F10, `aria_qt_agenda.py`) : vue semaine / mois avec les couleurs des
  calendriers iCloud, « + Nouveau RDV » (titre, date, début et fin ou journée entière, lieu, calendrier,
  alarme, notes), double-clic pour modifier (horaire, titre, lieu, notes), Suppr pour supprimer ; chaque
  écriture passe par une boîte de confirmation et s'affiche dans la discussion d'ARIA. Lecture et écriture
  dans un fil à part : la fenêtre ne gèle pas. RDV verrouillés (🔒) affichés avec la raison.

- **v0.37** : agenda iCloud en écriture, toujours après « oui ». « note un rendez-vous chez le dentiste
  mardi à 14h30 », « ajoute réunion Katzen le 12 décembre de 10h à 11h30 au bureau », « … rappelle-moi
  1 heure avant » (alarme, qui sonne aussi sur l'iPhone), « déplace le dentiste à jeudi 16h », « annule le
  rdv de demain matin », « remets le rendez-vous ». Dates comprises par des règles. Si le RDV a changé
  sur l'iPhone entre-temps, rien n'est écrasé (ETag). Jamais de participants ; calendriers partagés en
  lecture seule, RDV répétés ou avec participants non modifiés. RDV supprimés gardés dans
  `~/.config/cyberdeck/agenda_corbeille.json`. Calendrier par défaut : `agenda › calendrier` dans
  `config.json` (sinon Domicile / Personnel, ou le premier modifiable).

- **v0.36** : liens cliquables dans la fenêtre Qt (et dans Konsole) : sources [1] [2] sous les réponses
  web et les comparatifs, titres des résultats, actualités, vidéos, pages surveillées, journal du web,
  et toute adresse http(s) écrite en clair. Ils s'ouvrent dans ton navigateur.

- **v0.35** : vidéos YouTube. Un lien YouTube collé (« résume <lien> », ou une question avec le lien)
  est résumé d'après ses sous-titres : écrits en français ou en anglais, sinon la transcription
  automatique. `yt-dlp` (paquet Ubuntu) lit seulement la fiche de la vidéo ; les sous-titres passent
  par le journal du web et la liste de sites. Une vidéo longue est résumée d'après des passages pris
  tout du long (~ 1 min 10 pour une conférence d'1 h 30).

- **v0.34** : « compare le Steam Deck et la ROG Ally » (aussi « différence entre … et … », « lequel
  choisir entre … ou … ») : une recherche par produit, les 2 meilleures pages lues pour chacun, un
  tableau de critères et un verdict (~ 2 min avec le modèle local ; chiffres à vérifier dans les sources).

- **v0.33** : surveiller des pages (`aria_veille_web.py`). « surveille le prix de <lien> » (option
  « sous 300 € »), « préviens-moi si cette page change <lien> », « mes surveillances »,
  « vérifie mes surveillances », « arrête de surveiller le 2 ». Pages relues une fois par jour quand
  ARIA est ouverte ; alerte à la voix + notification. Le prix est lu dans les données que les boutiques
  donnent aux moteurs de recherche (schema.org), sinon dans le texte. Gardé dans
  `~/.config/cyberdeck/surveillances.json`.

- **v0.32** : liste de sites. « interdis le site facebook.com » / « autorise le site … » /
  « mes sites interdits » (aussi `sites_interdits` dans la section `web` de `config.json`) : un site
  interdit n'est jamais lu ni ouvert, même via une redirection. « demande avant les sites inconnus » :
  ARIA demande la première fois qu'elle veut lire un site (un oui est retenu) ; « lis sans demander »
  pour revenir au mode par défaut.

- **v0.31** : journal du web. Chaque page lue, recherche ou flux est noté dans
  `~/.config/cyberdeck/web.jsonl` (date, site, pourquoi, résultat ; jamais le contenu).
  « qu'as-tu consulté aujourd'hui ? » (ou hier, cette semaine, tout), « efface le journal du web ».
  Se coupe avec `"journal": false` dans la section `web` de `config.json`.

- **v0.30** : pages longues. ARIA lit jusqu'à 40 000 caractères ; pour une question (lien collé ou
  recherche), elle garde les passages qui en parlent au lieu du seul début ; « résume <lien> » résume
  le plan de la page ; « résume en détail <lien> » la lit par morceaux (plus lent).

- **v0.29** : recherche web avec **SearXNG** installé sur le deck (Docker, 127.0.0.1:8888 ;
  `installer_searxng.sh`), DuckDuckGo en secours ; le moteur utilisé est affiché sous les sources.
- **v0.28** : ARIA comprend les coquilles dans les commandes (« corbeile 3 », « mes expediateurs »,
  « meteo demian » ; `aria_coquilles.py`). La phrase n'est corrigée que si la version corrigée est une
  commande, la correction est affichée (« ✎ compris : … »), et une commande qui modifie quelque chose
  demande « Tu veux dire … ? ». Avec le paquet `wfrench`, un vrai mot français n'est jamais corrigé.
- **v0.27.1** : phrases à plusieurs actions (« marque comme lus le 1 2, efface le 5 et marque comme lus
  les autres » : récapitulatif, un seul « oui », la corbeille d'abord) ; « le 3 » suit la dernière
  liste affichée (mails ou expéditeurs) ; numéro hors liste = question, jamais deviné ; refus du
  serveur affiché en clair, avec un 2e essai.
- **v0.27** : ranger les mails après confirmation : corbeille par expéditeur ou pour les arnaques,
  marquer comme lus (par expéditeur ou tout) ; « mes expéditeurs » reconnu.
- **v0.26** : résumé des offres d'emploi reçues par mail ; mode de charge de la batterie (conservation à 80 %).
- **v0.25** : ARIA lit internet (Wikipédia, recherche résumée avec sources, actualités RSS, résumé d'une page) ; briefing du matin ; mails regroupés par expéditeur et désabonnement.
- **v0.24** : sauvegarde automatique (mémoire d'ARIA, visage, moteur de jeu) avec minuteur hebdomadaire ; repérage des mails d'arnaque (⚠, mise en garde, « est-ce une arnaque ? ») ; assistant de ménage des disques.
- **v0.23** : état du deck en onglets (système, VPN, disques, Bluetooth) avec IP publique et localisation, Wi-Fi, débit, partitions, objets Bluetooth et leurs batteries, sortie son ; commandes « mon VPN » et « batterie de mon casque ».
- **v0.22** : agenda iCloud en lecture seule (`aria_agenda.py`, `configurer_agenda.py`, « mon agenda », « demain », « prochain rendez-vous », annonce du jour) ; éditeur de personnalité dans l'interface Qt (F9), réglages dans `~/.config/cyberdeck/reglages_perso.json` ; créativité du modèle réglable.
- **v0.21.1** : catégories surveillées par sujet : « préviens-moi des alertes de sécurité » (nouvel appareil, connexion, mot de passe…) et « préviens-moi des livraisons et des achats » (commande, colis, expédié, facture… ; les publicités sont écartées).
- **v0.21** : expéditeurs suivis : « préviens-moi des mails de LinkedIn » (voix + notification à l'arrivée, même annonces coupées), « mes alertes mail », « ne me préviens plus des mails de … » (liste dans memoire.json).
- **v0.20.9** : ARIA sait qu'elle connaît déjà son opérateur (plus de « enchantée » quand son journal a des souvenirs).
- **v0.20.8** : trier ses mails par expéditeur ou sujet : « que ceux de Marmiton », « mes mails de la part de Google », « les mails qui parlent de colis » (parmi les non-lus relevés).
- **v0.20.7** : garde-fou de la mémoire dans l'interface Qt : la croix met en veille ET écrit le journal (ou éteint proprement s'il n'y a pas de barre des tâches) ; fin de session KDE et arrêt du système (SIGTERM/SIGHUP) enregistrent journal et mémoire avant de partir.
- **v0.20.6** : interface Qt : « mes mails » ouvre directement la fenêtre des mails, sans tableau dans la discussion ; « suivants » / « page N » y font défiler la liste.
- **v0.20.5** : plus de doublon « Tu as N mails non lus… » juste après « mes mails » ; la fenêtre Qt s'ouvre agrandie (tableaux à pleine largeur dès le départ).
- **v0.20.4** : interface Qt : les fenêtres « Mes applications » et « Mes mails » ne bloquent plus ARIA ; elles restent ouvertes à côté et la saisie revient à ARIA après un choix.
- **v0.20.3** : « suivant » / « précédent » seuls = musique, sauf juste après un mail ; interface Qt : « Mes applications » (F4) en grille d'icônes avec recherche (double-clic pour lancer, ARIA confirme), tableaux à la largeur de la fenêtre.
- **v0.20.2** : interface Qt : visage en haut de sa colonne, halo qui s'illumine avec la voix (cyan), pulse quand ARIA réfléchit (magenta) et respire au repos ; onde de voix et état (veille, réfléchit, écrit, parle) sous le nom.
- **v0.20.1** : modèle par défaut `gemma3:4b` (Google) au lieu de `llama3.2:3b` : meilleur français, réponses plus sensées (~8,5 tokens/s sur le deck contre ~11). Pour revenir en arrière : `"modele": "llama3.2:3b"` dans `config.json`.
- **v0.20** : interface graphique Qt (`aria_qt.py`) avec visage animé synchronisé sur la voix, veille dans la barre des tâches, `demarrage.sh --qt`.
- **v0.19** : vocabulaire de l'écoute (mots anglais, applis, « apprends le mot … ») avec correction, sites web et recherches YouTube / Google.
- **v0.18** : parcourir les mails : pages, « lis le suivant », une seule boîte, navigateur F8 (flèches + Entrée).
- **v0.17.1** : on compte surtout les non-lus de la semaine ; message plus clair quand le mot de passe est refusé.
- **v0.17** : lecteur d'e-mails en lecture seule (Gmail, iCloud, Proton Bridge) : liste, lecture, résumé local, annonce des nouveaux.
- **v0.16** : la météo (Open-Meteo, conseils, bulletin du matin) et la santé / l'historique de la batterie.
- **v0.15** : le bilan surveillé (encart BILAN, F7) : batterie par paliers avec conseils, mémoire, processeur, disque, température.
- **v0.14.1** : la musique vise le lecteur qui joue vraiment.
- **v0.14** : la musique (pause, suivante, quelle chanson ?), les rappels et minuteurs (systemd).
- **v0.13.1** : bouton « Mes applications » (F4) dans l'encart PROGRAMMES.
- **v0.13** : fermer une application, Wi-Fi et mode avion, Bluetooth, capture d'écran.
- **v0.12** : lancer les applications installées (fiches .desktop du menu KDE), avec confirmation ;
  commande « mes applications ».
- **v0.11.1** : luminosité par systemd-logind (sans droits spéciaux), « quel est mon nom ? »
  répondu directement, le journal ne note plus les échanges sans intérêt.
- **v0.11** : oublier un souvenir précis, prononciation du nom, ARIA ne confond plus « tu » et
  « je » en relisant son journal.
- **v0.10.2** : luminosité réglée par KDE (plus besoin du groupe « video »).
- **v0.10.1** : Whisper connaît les mots des outils (« luminosité » n'est plus compris « humilité »),
  message clair si le réglage de luminosité n'a pas les droits.
- **v0.10** : les outils (son, luminosité, dossiers, écran, veille, arrêt), toujours avec
  confirmation, au clavier ou au micro.
- **v0.9.5** : F6 ou « vérification on / off » pour activer ou couper la relecture de la phrase dictée.
- **v0.9.4** : correction de l'écoute dans l'interface sous Python 3.14 (« bad value(s) in fds_to_keep »).
- **v0.9.3** : vérifier (et corriger) la phrase dictée avant de l'envoyer.
- **v0.9.2** : Whisper plus précis (compare 5 transcriptions, phrase de contexte avec le nom
  d'ARIA, ton prénom et ses commandes) ; `test_ecoute.py`.
- **v0.9.1** : écoute « touche » (F5 / F5) insensible à la télé, détection d'un micro saturé,
  bruit de fond mesuré en continu en mode « silence ».
- **v0.9** : la voix ! Piper (parole, phrase par phrase pendant l'écriture) et
  faster-whisper (écoute au micro, F5), installation par `./installer_voix.sh`.
- **v0.8.3** : tri relatif des souvenirs (écart au meilleur score), proximité toujours affichée.
- **v0.8.2** : une seule ARIA à la fois (deux ARIA s'effaçaient le journal l'une de l'autre).
- **v0.8.1** : le journal s'écrit pendant la discussion, plus seulement en quittant.
- **v0.8** : mémoire intelligente (souvenirs choisis selon la question, embeddings ou
  mots-clés), commandes `retiens que …` et `souvenirs <sujet>`, journal jusqu'à 500 entrées.
- **v0.7** : code séparé en `aria_core.py` (cerveau) + interfaces ; réponses du modèle en
  streaming ; effet machine à écrire dans l'interface Textual (Échap pour passer).
- **v0.6** : interface Textual, journal de mémoire, lancement automatique.

## Prochaines étapes

- Outils : en ajouter d'autres (météo hors ligne ? agenda ?)
- Niveau 4 : accès internet surveillé (lecture seule, validation des sites, journal)
- Interface graphique native : PySide6/Qt (natif KDE), en réutilisant la classe `Aria`
