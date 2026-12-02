# Agent actu Bénin (newsroom)

L'agent `benin_news_editor` lit les flux RSS de médias béninois, regroupe les
articles par sujet, lit les articles retenus et prépare des **brouillons**
Facebook et TikTok sourcés, avec leurs visuels. **Il ne publie jamais.**
Chaque brouillon attend une validation humaine ; seule la validation (rôle
admin) envoie le post sur Facebook ou TikTok.

```
RSS médias béninois ──► collect_news ──► read_article ──► create_post_draft
                                                              │
                         /newsroom/drafts (en attente) ◄──────┘
                                   │  relecture, modification, rejet
                                   ▼
               POST /newsroom/drafts/{id}/approve (admin)
                     ├─► Facebook : page (photos + texte + sources)
                     └─► TikTok : carrousel photo dans la boîte de brouillons de l'app
```

## Activer l'agent

```sh
RKJO_AGENT_DOMAINS=education,newsroom
RKJO_NEWSROOM_BRAND="Actu Bénin"          # nom affiché sur les visuels
# optionnel : remplacer la liste des médias
RKJO_NEWSROOM_SOURCES='[{"name":"La Nation","feed_url":"https://lanation.bj/feed","homepage":"https://lanation.bj"}]'
```

Les sources par défaut sont dans `domains/newsroom/rkjo_newsroom/sources.py`.
L'agent ne peut lire que des URL de ces sites (liste blanche, redirections
comprises), et un brouillon doit citer au moins un article de ces sites.

Lancer un point d'actualité :

- à la demande : `POST /agents/runs` avec `{"agent": "benin_news_editor", "input": "Point du jour, 4 sujets"}` ;
- chaque jour : `python scripts/newsroom_digest.py --tenant <tenant> --hours 24 --topics 4`
  (service cron Railway, par exemple `0 6 * * *`, soit 7 h à Cotonou).

## Relire et valider

| Action | Route | Rôle |
|---|---|---|
| Lister | `GET /newsroom/drafts?status=pending_review` | viewer |
| Voir | `GET /newsroom/drafts/{id}` | viewer |
| Modifier le texte ou les hashtags | `PATCH /newsroom/drafts/{id}` | operator |
| Rejeter | `POST /newsroom/drafts/{id}/reject` | operator |
| Publier | `POST /newsroom/drafts/{id}/approve` | admin |
| Republier après échec | `POST /newsroom/drafts/{id}/retry` | admin |

La légende publiée est exactement `caption` : texte, hashtags, puis les URL
des sources. Les visuels sont servis sans authentification sur
`/public/newsroom-media/{id}.jpg` (TikTok les télécharge depuis cette URL).

## Brancher Facebook

1. Créer une app sur developers.facebook.com (type Business), produit
   « Facebook Login for Business ».
2. Obtenir un **Page access token** longue durée avec `pages_manage_posts` et
   `pages_read_engagement` pour la page.
3. Variables : `RKJO_FACEBOOK_PAGE_ID`, `RKJO_FACEBOOK_PAGE_TOKEN`
   (`RKJO_FACEBOOK_GRAPH_VERSION`, défaut `v23.0`).

Pour publier sur sa propre page, le mode développement de l'app suffit ; la
revue d'app Meta n'est nécessaire que pour gérer les pages d'autres personnes.

## Brancher TikTok

1. Créer une app sur developers.tiktok.com, produit **Content Posting API**,
   scope `video.upload` (et `video.publish` pour la publication directe).
2. Vérifier le domaine de l'API rkjo (URL prefix) dans le portail TikTok, puis
   `RKJO_NEWSROOM_MEDIA_BASE_URL=https://<api>/public/newsroom-media`.
3. Autoriser le compte TikTok (OAuth) et renseigner
   `RKJO_TIKTOK_CLIENT_KEY`, `RKJO_TIKTOK_CLIENT_SECRET`,
   `RKJO_TIKTOK_REFRESH_TOKEN` (ou `RKJO_TIKTOK_ACCESS_TOKEN`, valable 24 h).

Par défaut (`RKJO_TIKTOK_POST_MODE=MEDIA_UPLOAD`) le carrousel arrive dans la
boîte de réception de l'app TikTok : on choisit la musique et on publie depuis
le téléphone. `DIRECT_POST` publie directement, mais tant que l'app n'a pas
passé l'audit TikTok, les posts restent privés (`SELF_ONLY`).

## Règles éditoriales

Les consignes de l'agent (`rkjo_newsroom/agents.py`) imposent : sources citées
et attribuées, mention « Information à confirmer » si un seul média en parle,
aucune accusation nominative, conditionnel et présomption d'innocence pour les
affaires judiciaires, pas de prise de position politique, pas de citation
inventée. Le Code du numérique béninois réprime la diffusion de fausses
informations en ligne : la validation humaine reste obligatoire.

## Limites connues

- Les flux RSS des médias n'ont pas été testés en réel depuis l'environnement
  de développement (réseau fermé) : un média dont le flux échoue est signalé
  dans `errors` sans bloquer les autres.
- Pas encore de vidéo générée : TikTok reçoit un carrousel photo, et un
  `video_script` de 30 à 45 s est fourni pour tourner face caméra.
- Le refresh token TikTok peut changer à chaque rafraîchissement ; le nouveau
  n'est gardé qu'en mémoire du processus.
