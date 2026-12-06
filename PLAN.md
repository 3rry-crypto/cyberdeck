# Plan d'ARIA : ce qui reste à faire

Les idées notées, dans l'ordre où on les fera (à revoir ensemble).

---

## 1. Comprendre les coquilles et les fautes d'orthographe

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
- Le modèle local (gemma3:4b) ne lit qu'environ 4 000 tokens à la fois : les pages longues sont coupées.
- Aucune trace des sites consultés.

### Le plan, par étapes
1. **Une recherche fiable, à toi** : installer **SearXNG** sur le deck (moteur de recherche libre,
   dans Docker, sans compte ni clé). ARIA l'interroge en local (`http://127.0.0.1:8888`), il interroge
   lui-même plusieurs moteurs. Plus de blocage anti-robot, et rien ne part chez un tiers en ton nom.
   DuckDuckGo reste en secours. *(À décider : SearXNG, ou une clé gratuite Brave Search.)*
2. **Lire les pages longues** : résumé par morceaux (chaque morceau résumé, puis les résumés
   rassemblés), pour ne plus rien couper à cause de la limite du modèle.
3. **Journal du web** : chaque site lu est noté dans `~/.config/cyberdeck/web.jsonl` (date, adresse,
   pourquoi). Commande « qu'as-tu consulté aujourd'hui ? ». C'est le « niveau 4 : internet surveillé ».
4. **Liste de sites** : sites interdits (`config.json`, section web) et, si tu veux, mode « demander
   avant un site inconnu » (aujourd'hui : « lire sans demander », ton choix).
5. **Nouvelles lectures utiles**
   - **Surveiller une page** : « préviens-moi si le prix de … baisse » ou « si cette page change »
     (relue une fois par jour, notification) ;
   - **Comparer** : « compare le Steam Deck et la ROG Ally » (2 recherches, tableau) ;
   - **Résumé de vidéo YouTube** par ses sous-titres, quand ils existent.
6. **Liens cliquables** dans la fenêtre Qt : les sources [1] [2] s'ouvrent dans ton navigateur.

Ce qui reste interdit, à toutes les étapes : remplir un formulaire, se connecter, acheter, publier,
télécharger un programme.

---

## 3. Mails : à surveiller
- La 1re boîte Gmail (pas coreljulien95) a refusé un déplacement vers la corbeille. La v0.27.1 affiche
  maintenant le texte du refus : le noter s'il revient. Piste : Gmail › Paramètres › Libellés ›
  « Afficher dans IMAP » coché pour la Corbeille.
