# Déploiement en production

Ce guide décrit comment rkjo tourne en production, où vivent les secrets,
comment les sauvegardes fonctionnent et comment une version part de `main`
vers la prod.

## Vue d'ensemble

| Processus | Commande | Rôle du garde-fou |
|---|---|---|
| Migration (avant chaque déploiement) | `python -m rkjo_kernel.workflow.schema_bootstrap` | `migrate` |
| API | `uvicorn rkjo_api.main:app` | `api` |
| Worker | `python -m rkjo_worker.main` | `worker` |
| Consommateur de résultats | `python -m rkjo_worker.workflow_result_consumer` | `results` |
| Outbox | `python -m rkjo_worker.outbox_worker` | `outbox` |
| Sauvegarde Postgres | `rkjo-backup` (image `deploy/backup`) | — |

Les cinq processus Python partagent une seule image (`Dockerfile`). Ils
dépendent de PostgreSQL 16 avec pgvector et de RabbitMQ 3.

## Les secrets restent hors du dépôt

- Aucun secret de production n'est dans git. `.env.production.example` liste
  les variables attendues, sans valeur. Le fichier rempli (`.env.production`)
  est ignoré par git.
- Sur Railway, les secrets sont des variables de service. Sur une VM, ils sont
  dans `.env.production`, lisible par root uniquement (`chmod 600`).
- `compose.prod.yml` n'a **aucune valeur par défaut** pour un secret : compose
  refuse de démarrer s'il en manque un.
- Chaque processus lance `production_guard` avant de démarrer (variable
  `RKJO_GUARD_ROLE`). Avec `APP_ENV=production`, il refuse de démarrer si un
  secret manque, fait moins de 32 caractères, reprend une valeur de
  développement (`rkjo_password`, `docker-development-…`, `rkjo-admin-key`…),
  si deux clés d'API sont identiques, si `DEBUG` est vrai, ou si une URL de base
  ou de broker n'a pas de mot de passe. Il n'affiche jamais les valeurs.

Générer un secret :

```sh
openssl rand -base64 48 | tr -d '\n=+/'
```

Tester une configuration sans rien démarrer :

```sh
APP_ENV=production python -m rkjo_kernel.config.production_guard --role api
```

## Dépendances figées

`requirements-prod.lock` fige chaque paquet, avec ses empreintes, aux versions
que la CI teste (`requirements-test-lock.txt`). L'image l'installe avec
`pip --require-hashes`, donc un paquet modifié ou une version non prévue fait
échouer le build. `requirements-prod.txt` reste la liste des dépendances
directes. Après l'avoir modifiée, ou après une mise à jour du lock de test :

```sh
uv pip compile requirements-prod.txt -c requirements-test-lock.txt \
  --python-version 3.12 --universal --generate-hashes --no-header \
  -o requirements-prod.lock
```

## Option A : Railway (recommandée)

Un projet `rkjo-education-staging` existe déjà. Il n'y a pas encore de projet
de production. Pour le créer :

1. Créer un projet Railway `rkjo-production`, avec les services
   **Postgres** (modèle pgvector) et **RabbitMQ**.
2. Créer quatre services depuis le dépôt `sowhatt/rkjo-ai-platform`, branche
   `main`, builder **Dockerfile**, en **désactivant le déploiement
   automatique** (c'est la CI qui déploie) :

   | Service | Commande de démarrage | `RKJO_GUARD_ROLE` |
   |---|---|---|
   | `rkjo-api` | `rkjo-entrypoint /bin/sh -c "exec uvicorn rkjo_api.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips '*'"` | `api` |
   | `rkjo-worker` | `rkjo-entrypoint python -m rkjo_worker.main` | `worker` |
   | `rkjo-results` | `rkjo-entrypoint python -m rkjo_worker.workflow_result_consumer` | `results` |
   | `rkjo-outbox` | `rkjo-entrypoint python -m rkjo_worker.outbox_worker` | `outbox` |

   Sur Railway, la commande de démarrage remplace l'`ENTRYPOINT` de l'image :
   elle doit donc commencer par `rkjo-entrypoint` pour que le garde-fou tourne.
   Sur `rkjo-api`, ajouter la commande de pré-déploiement
   `python -m rkjo_kernel.workflow.schema_bootstrap`, le healthcheck `/health`
   et un domaine public. Les autres services n'ont pas de domaine public.
3. Variables (par référence pour les URL, jamais recopiées) :
   - toutes : `APP_ENV=production`, `DEBUG=false`,
     `DATABASE_URL=${{Postgres.DATABASE_URL}}`,
     `RKJO_DATABASE_URL=${{Postgres.DATABASE_URL}}`,
     `RABBITMQ_URL=${{RabbitMQ.RABBITMQ_PRIVATE_URL}}` (selon le modèle),
     `RKJO_SECURITY_PROFILE`, les réglages LLM et embeddings ;
   - `rkjo-api` : `RKJO_JWT_SECRET`, `RKJO_ADMIN_API_KEY`, et si besoin
     `RKJO_OPERATOR_API_KEY`, `RKJO_VIEWER_API_KEY` ;
   - `rkjo-worker` et `rkjo-results` : le même `RKJO_WORKFLOW_RESULT_SECRET`
     (une variable partagée du projet).
4. Sauvegardes : activer les sauvegardes du volume Postgres dans Railway
   (onglet *Backups* du service, planification quotidienne et hebdomadaire). En
   plus, pour une copie hors de Railway, créer un service `rkjo-backup` depuis
   ce dépôt avec le Dockerfile `deploy/backup/Dockerfile`, une planification
   cron (`0 3 * * *`), et les variables `DATABASE_URL=${{Postgres.DATABASE_URL}}`,
   `BACKUP_S3_BUCKET`, `BACKUP_S3_ENDPOINT`, `AWS_ACCESS_KEY_ID`,
   `AWS_SECRET_ACCESS_KEY` (un bucket Railway, Cloudflare R2 ou S3).
5. Créer un **jeton de projet** Railway pour l'environnement production.

## Option B : une VM avec Docker

```sh
git clone https://github.com/sowhatt/rkjo-ai-platform && cd rkjo-ai-platform
cp .env.production.example .env.production && chmod 600 .env.production
# remplir .env.production
docker compose -f compose.prod.yml --env-file .env.production pull
docker compose -f compose.prod.yml --env-file .env.production up -d --wait
```

Postgres et RabbitMQ ne sont pas exposés sur l'hôte. L'API écoute sur
`127.0.0.1:8000` : placer un reverse proxy avec TLS devant (Caddy, nginx).
Le service `postgres-backup` fait un `pg_dump` chaque jour à `BACKUP_HOUR`
(UTC), garde `BACKUP_RETENTION_DAYS` jours dans le volume `postgres_backups`,
et copie chaque sauvegarde vers `BACKUP_S3_BUCKET` s'il est défini.

## Sauvegardes et restauration

`rkjo-backup` (`deploy/backup/pg_backup.sh`) fait un dump au format custom,
vérifie qu'il est lisible avec `pg_restore --list` avant de le garder, écrit son
empreinte SHA-256, l'envoie vers S3 si configuré, puis supprime les copies plus
anciennes que la rétention. Il sort en erreur au moindre échec.

Restaurer, **toujours d'abord dans une base vide** :

```sh
# VM
docker compose -f compose.prod.yml --env-file .env.production exec postgres \
  psql -U rkjo -c 'CREATE DATABASE rkjo_restore'
docker compose -f compose.prod.yml --env-file .env.production exec postgres-backup \
  sh -c 'DATABASE_URL=${DATABASE_URL%/*}/rkjo_restore rkjo-restore /backups/rkjo-<date>.dump'
```

Vérifier les données dans `rkjo_restore`, puis seulement basculer. Faire un
essai de restauration au moins une fois par mois.

## Livraison : de `main` à la production

1. Une PR est fusionnée dans `main`.
2. Le workflow *Platform consolidation qualification* tourne sur `main`
   (tests, L1, L2, web, et le job `prod-image` qui construit l'image depuis le
   lock et vérifie que le garde-fou et `compose.prod.yml` refusent les secrets
   faibles ou absents).
3. S'il réussit, *Deploy production* publie
   `ghcr.io/sowhatt/rkjo-ai-platform:<sha>` et `:latest` (et l'image
   `-backup`).
4. Si la variable `RAILWAY_DEPLOY_ENABLED` vaut `true`, il déploie ce commit sur
   chaque service listé dans `RAILWAY_SERVICES`, via l'environnement GitHub
   `production`.

Réglages GitHub à faire une fois (Settings) :

- *Environments* > `production` : ajouter des relecteurs obligatoires pour
  valider chaque mise en prod, et limiter l'environnement à la branche `main`.
- *Secrets and variables* > *Actions* : secret `RAILWAY_TOKEN`, variables
  `RAILWAY_DEPLOY_ENABLED=true` et
  `RAILWAY_SERVICES=rkjo-api rkjo-worker rkjo-results rkjo-outbox`.
- *Branches* : protéger `main` (PR obligatoire, checks de qualification
  requis, pas de push forcé). Le dépôt est public, c'est indispensable.

Retour arrière : dans Railway, ouvrir le service, onglet *Deployments*, et
redéployer le déploiement précédent. Corriger ensuite sur `main` par une PR
(par exemple un `git revert`), qui repartira en prod par le même chemin.
