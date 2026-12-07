# Plan d'ARIA : ce qui reste à faire

Les idées notées, dans l'ordre où on les fera (à revoir ensemble).

---

## 1. Comprendre les coquilles et les fautes d'orthographe — ✅ FAIT (v0.28)

Points 1, 2, 3 et 4 faits (`aria_coquilles.py`) ; le point 5 (proposer deux choix) est remplacé par
« on ne choisit pas en cas d'égalité ». Pour encore plus de sûreté : `sudo apt install wfrench`
(dictionnaire français : un vrai mot n'est alors jamais corrigé).

**Le problème** : ARIA reconnaît les commandes par mots-clés exacts. « corbeile 3 », « marqe comme lu »
ou « mes expediteur » partent au modèle, qui invente une réponse.

**Le plan**
1. **Correction douce des mots de commande** : avant de chercher l'intention, chaque mot de la phrase est
   comparé au vocabulaire des commandes (les mots-clés déjà listés dans `self.intentions`), avec une
   distance d'édition (`difflib`, bibliothèque standard, rien à installer). Un mot à 1 faute près
   (2 pour les mots longs) est remplacé : « corbeile » → « corbeille ».
2. **Jamais sur les mots courts** (moins de 4 lettres) ni sur les nombres, pour éviter les faux amis
   (« lis » / « lit », « 3 » / « 8 »).
3. **Transparence** : quand une correction change la commande, ARIA l'affiche en gris
   (« ✎ compris : corbeille 3 »). Pour une action qui modifie quelque chose (corbeille, éteindre…),
   la phrase corrigée est montrée dans la confirmation : rien n'est fait sur un mot deviné sans ton « oui ».
4. **Noms propres** : les expéditeurs, applications et villes sont aussi rapprochés de leur liste
   (« amazn » → Amazon, « firefix » → Firefox), comme le vocabulaire de la voix (v0.19) le fait déjà
   pour Whisper.
5. **Si c'est vraiment flou** (deux commandes possibles), ARIA demande : « Tu veux dire “corbeille”
   ou “courrier” ? ».

Tests : une liste de phrases avec fautes → commande attendue, et des phrases normales qui ne doivent
PAS changer.

---

## 2. Accès au web

### Ce qu'ARIA sait déjà faire (v0.25, lecture seule)
- **Wikipédia** : « c'est quoi un cyberdeck ? », « qui est Ada Lovelace ? ».
- **Recherche** : « cherche sur internet … » : DuckDuckGo (version lite), lit les 3 premières pages et
  répond en citant ses sources [1] [2] [3].
- **Actualités** : « les actus » (flux RSS de `config.json` : France Info, Le Monde, Numerama, JV.com).
- **Résumé de page** : coller une adresse https:// → résumé.
- Garde-fous : textes seulement (3 Mo max), jamais de formulaire, de connexion ni d'achat.

### Ses limites aujourd'hui
- DuckDuckGo bloque parfois les robots (vérification anti-robot) : la recherche échoue alors et ARIA se
  rabat sur Wikipédia. On ne contourne pas ce blocage.
- Le modèle local (gemma3:4b) ne lit qu'environ 4 000 tokens à la fois (réglé en v0.30 : passages
  choisis ou plan de la page, voir l'étape 2).
- Aucune trace des sites consultés (réglé en v0.31 : journal du web, voir l'étape 3).

### Le plan, par étapes
1. ✅ **FAIT (v0.29)** — **Une recherche fiable, à toi** : installer **SearXNG** sur le deck (moteur de recherche libre,
   dans Docker, sans compte ni clé). ARIA l'interroge en local (`http://127.0.0.1:8888`), il interroge
   lui-même plusieurs moteurs. Plus de blocage anti-robot, et rien ne part chez un tiers en ton nom.
   DuckDuckGo reste en secours. **Décidé le 06/12/2026 : SearXNG** (Brave Search écarté : compte et clé).
2. ✅ **FAIT (v0.30)** — **Lire les pages longues** : ARIA lit jusqu'à 40 000 caractères par page.
   Une question → les passages qui en parlent (mots rares pondérés, passages voisins). « Résume » →
   le plan de la page (intro, titres, première phrase des paragraphes) en un seul passage du modèle
   (~ 1 min 30). « Résume en détail » → lecture par morceaux, 4 au plus (~ 4 min : le modèle tourne
   sur le processeur, sans carte graphique).
3. ✅ **FAIT (v0.31)** — **Journal du web** : chaque accès (page, recherche, flux, réussi ou non) est noté
   dans `~/.config/cyberdeck/web.jsonl` (date, adresse, pourquoi = ta demande, résultat ; jamais le
   contenu ; 2 Mo max). « qu'as-tu consulté aujourd'hui ? », « … hier / cette semaine / tout »,
   « efface le journal du web » (confirmé). Désactivable dans `config.json` (web › journal).
   C'est le « niveau 4 : internet surveillé ». La météo (Open-Meteo) et l'agenda iCloud n'y sont pas.
4. ✅ **FAIT (v0.32)** — **Liste de sites** : « interdis le site facebook.com » (le site et ses
   sous-domaines ; ni lu, ni ouvert dans le navigateur, même après une redirection), « autorise le site … »,
   « mes sites interdits » ; liste fixe possible dans `config.json` (web › sites_interdits).
   Mode « demande avant les sites inconnus » / « lis sans demander » (par défaut : sans demander).
   En mode demander, un « oui » est retenu ; tes flux d'actualités, Wikipédia et un lien que tu colles
   toi-même ne demandent rien.
5. ✅ **FAIT (v0.33 à v0.35)** — **Nouvelles lectures utiles**
   - **Surveiller une page** (v0.33) : « surveille le prix de <lien> (sous 300 €) », « préviens-moi si
     cette page change <lien> », « mes surveillances » (relue une fois par jour quand ARIA est ouverte,
     voix + notification) ;
   - **Comparer** (v0.34) : « compare le Steam Deck et la ROG Ally » (2 recherches, tableau, verdict,
     ~ 2 min) ;
   - **Résumé de vidéo YouTube** (v0.35) par ses sous-titres (yt-dlp lit seulement la fiche de la vidéo).
6. ✅ **FAIT (v0.36)** — **Liens cliquables** dans la fenêtre Qt (et dans Konsole) : sources [1] [2]
   d'une recherche ou d'un comparatif, titres des résultats, des actualités, des vidéos, des pages
   surveillées et du journal du web, adresses écrites en clair. Seules les adresses http(s) sont
   cliquables ; elles s'ouvrent dans ton navigateur.

**Le plan web est terminé (étapes 1 à 6).**

Ce qui reste interdit, à toutes les étapes : remplir un formulaire, se connecter, acheter, publier,
télécharger un programme.

---

## 3. Noter et modifier mes rendez-vous (calendrier iCloud) — ✅ FAIT (v0.37 à la voix, v0.38 fenêtre F10)

**Aujourd'hui** (v0.22) : `aria_agenda.py` lit le calendrier Apple en CalDAV, en lecture seule
(« mon agenda », « demain », « prochain rendez-vous », F10). Il réutilise le mot de passe pour app
du compte mail iCloud.

**Le plan**
1. **Écrire dans le calendrier** (`aria_agenda.py`) : CalDAV permet d'ajouter un rendez-vous
   (un fichier `.ics` envoyé par `PUT` dans le calendrier choisi), de le modifier (même `PUT`, avec
   l'`ETag` lu juste avant : si le RDV a changé entre-temps sur ton iPhone, ARIA s'arrête au lieu
   d'écraser) et de le supprimer (`DELETE`, avec le même contrôle). Aucune bibliothèque à installer.
   Un identifiant unique par RDV créé, pour ne jamais toucher à un autre événement par erreur.
2. **À la voix ou au clavier**
   - « note un rendez-vous chez le dentiste mardi à 14h30 » ;
   - « ajoute réunion Katzen le 12 décembre de 10h à 11h30 au bureau » ;
   - « déplace le dentiste à jeudi 16h », « annule le rendez-vous de demain matin » ;
   - « rappelle-moi 1 heure avant » : une alarme dans le RDV, qui sonne aussi sur ton iPhone.
   Les dates sont comprises par des règles (« demain », « mardi prochain », « le 12 », « dans 3 jours »,
   « 14h30 »), comme pour les rappels, pas devinées par le modèle.
3. **Une fenêtre Agenda dans l'interface Qt** (F10, qui aujourd'hui liste seulement) :
   - vue de la semaine / du mois, avec la couleur de chaque calendrier iCloud ;
   - bouton « + Nouveau RDV » : titre, date, heure de début et de fin (ou journée entière), lieu,
     calendrier, rappel, notes ;
   - double-clic sur un RDV pour le modifier, bouton « Supprimer ».
4. **Toujours après confirmation** : ARIA répète le RDV compris (« mardi 9 décembre, 14h30–15h30,
   Dentiste, calendrier Perso. Je l'ajoute ? »). Suppression : confirmation, et le RDV supprimé est
   gardé dans `~/.config/cyberdeck/agenda_corbeille.json` pour pouvoir le recréer.
5. **Garde-fous** : jamais d'invitation envoyée à d'autres personnes (pas de participants) ;
   les RDV partagés par quelqu'un d'autre restent en lecture seule ; rien n'est modifié sans « oui ».

Tests : faux serveur CalDAV local (ajout, modification, conflit d'ETag, suppression), puis un essai
sur ton vrai compte, par toi, avec un RDV de test.

**Reste à faire** : l'essai sur ton vrai compte iCloud (crée un RDV « test », déplace-le, supprime-le,
regarde sur l'iPhone à chaque étape).

---

## 4. Mails : à surveiller
- La 1re boîte Gmail (pas coreljulien95) a refusé un déplacement vers la corbeille.
  **v0.39** : si le déplacement (MOVE) est refusé, ARIA essaie l'autre méthode (copie dans la corbeille
  puis retrait de ces mails seulement) ; une limite du serveur fait attendre 30 s avant de réessayer ;
  chaque refus est noté dans `~/.config/cyberdeck/mail_refus.log`. `python3 diagnostic_mail.py`
  (lecture seule) montre pour chaque boîte la corbeille trouvée, si elle s'ouvre, et les derniers refus.
  **À faire par toi** : lancer le diagnostic, puis retenter un rangement sur cette boîte. Si ça refuse
  encore : Gmail › Paramètres › Libellés › « Afficher dans IMAP » coché pour la Corbeille.

---

## 5. Une mémoire mieux tenue — ✅ FAIT (v0.44 à v0.44.2)
- 🪪 **Ma fiche** : faits sûrs sur toi, écrits par toi, toujours lus ; ils passent avant les souvenirs.
- 🧹 **Ménage de la mémoire** : souvenirs vides, doublons, « retiens que » déjà sur la fiche, anciens noms
  (Néon Rift → Mana-World), corrections proposées par le modèle (à vérifier). Rien sans ton accord ;
  relecture toute seule une fois par semaine.
- Les noms corrigés sur la fiche sont appliqués aux souvenirs donnés au modèle, même avant le ménage.

## 6. Le point du matin — ✅ FAIT (v0.45)
- Au premier démarrage du jour, ou à ton premier message du matin si ARIA est restée ouverte la nuit
  (à partir de 5 h), ou quand tu dis « briefing » / « fais le point ».
- Météo, agenda iCloud du jour, rappels, mails importants (expéditeurs suivis, arnaques), une découverte
  de sa curiosité, appareils Bluetooth à recharger, un titre d'actualité.
- Toutes les sources en même temps (prêt en quelques secondes) ; le détail en tableau à l'écran, un
  résumé d'une trentaine de secondes à la voix. Réglages : `briefing` dans config.json (`auto`,
  `heure_matin`, `voix`, `mails`, `curiosite`, `actualites`…).

---

## 7. Idées pour la suite (à choisir ensemble)

Proposées le 06/12/2026, par ordre d'intérêt :

1. **Tests automatiques dans le dépôt** — regrouper les scripts de test (mails, agenda, coquilles,
   curiosité, ménage, briefing…) dans un dossier `tests/`, lançables d'une commande, avec de faux
   serveurs. Invisible pour toi, mais moins de régressions à chaque nouvelle version.
2. **Mot d'éveil** — dire « ARIA… » sans appuyer sur F5. Petit détecteur qui écoute en permanence
   (openWakeWord, léger sur le processeur). À régler avec la télé allumée (sensibilité, faux réveils).
3. **ARIA ↔ Mana World** — ✅ FAIT (v0.46) : état du dépôt en lecture seule, notes de développement,
   jeu repéré au lancement et à la fin, compiler (avec confirmation) et lancer, fenêtre 🎮.
4. **Écho avec le vrai modèle dans le jeu** — 🔶 EN COURS (branche `echo-modele` du jeu, v0.46.2 d'ARIA) :
   essayé avec gemma3 (bon français, ~20–35 s par réponse sur le processeur), choix automatique du modèle,
   `assets/echo/reglages.txt` (modèle, Ollama d'un autre PC), plus d'invention sur les noms inconnus,
   ARIA en pause pendant les parties. Reste : essai en jeu par toi, puis Windows chez tes amis
   (compilation MinGW non installée ici).
   - Constat : gemma3 ne réutilise pas son cache dès que le prompt change d'un seul mot (attention à
     fenêtre glissante) ; le préchauffage d'ARIA ne lui fait donc gagner que le chargement du modèle.
5. **Alertes sur ton téléphone** — les alertes importantes (batterie, mail de sécurité, rappel, prix
   surveillé) envoyées sur ton iPhone via ntfy (application gratuite, sans compte).
6. **Fenêtre « Veilles »** — dans PARAMÈTRES : pages surveillées (prix, changements), expéditeurs de mails
   suivis et rappels, réunis dans une seule fenêtre pour les voir, les modifier ou les supprimer.
7. **Radio pirate dans Mana World** (idée d'ARIA, retenue par toi) — FAIT (branche radio-pirate du jeu : « Radio Brume », 14 flashs, crépitement en boucle). Reste possible : message codé qui débloque un fragment d'Écho. LuneTube joue de vraies webradios,
   dont on ne contrôle pas le contenu : on intercale donc de courts flashs à nous entre les morceaux.
   - Flashs écrits dans le lore (ex. « Ici Radio Brume… »), lus par une voix Piper déjà installée,
     générés d'avance en fichiers audio : aucune connexion ni modèle pendant la partie.
   - Liés à la partie : indice de quête, rumeur sur le quartier où l'on est, message codé qui débloque
     un fragment de mémoire d'Écho ; Écho peut réagir à un flash (sa « pulsation cyan » vers les Quais).
   - Panneau [03] AUDIO du deck : « ⚠ ÉMISSION PIRATE » à la place du titre pendant un flash.
   - Signal parasite en boucle (ton idée) : un fond de crépitement façon vinyle qui tourne à l'infini
     sous les flashs (et pour annoncer qu'une émission pirate prend l'antenne). Tout en mp3, pour
     la simplicité (LuneTube lit déjà le mp3 avec mpg123).
   - À décider : fréquence des flashs, qui les écrit (toi, ou ARIA propose et tu choisis), branche du jeu.

8. **Le dragon qui rêve sous la ville (Mana World)** (idée d'ARIA, piste n° 2 retenue par toi) — un
   dragon dort sous la Ville des Brumes ; la brume est son rêve, et ses rêves débordent et déforment
   la réalité (rues qui changent de place, escalier qui apparaît au quai est). Rumeurs d'abord
   (Radio Brume : faites), puis une quête sous les quais, des lieux qui changent, et une rencontre
   par le dialogue. Détails : LORE-dragon-de-la-brume.md dans le dépôt du jeu.

Déjà notés plus haut et toujours à faire par toi : le diagnostic Gmail (section 4).
