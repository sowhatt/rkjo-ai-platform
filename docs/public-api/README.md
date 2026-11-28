# API publique RKJO (`/v1`) et SDK

Point d'entrée unique pour les applications qui utilisent RKJO. La référence
complète (schémas, codes d'erreur) est servie par l'API elle-même :

- `GET /v1/openapi.json` : document OpenAPI limité aux routes publiques ;
- `GET /v1/docs` : Swagger UI.

Les deux sont publics. Les routes historiques (`/rag`, `/workflows`, ...) ne
changent pas.

## Authentification et tenants

Chaque application (site, app mobile, script) est enregistrée une fois et liée
à **un seul tenant**. Elle reçoit une ou plusieurs clés `rk_<id>_<secret>`,
chacune avec un rôle (`viewer`, `operator`, `admin`). Seule une empreinte de la
clé est stockée (HMAC-SHA256 si `RKJO_API_KEY_PEPPER` est défini) ; la clé
n'est affichée qu'à la création.

Envoyer la clé en `X-API-Key: rk_...` ou `Authorization: Bearer rk_...`.
Les utilisateurs d'une interface maison peuvent envoyer leur jeton OIDC en
Bearer comme aujourd'hui. Le tenant vient toujours de l'identifiant, jamais de
la requête : un filtre ou une métadonnée qui vise un autre tenant est refusé.

| Opération | Rôle minimum |
| --- | --- |
| `GET /v1/me`, `POST /v1/ask`, `POST /v1/chat`, lectures (`GET`) | viewer |
| `POST /v1/documents`, `POST /v1/workflows/runs`, `/v1/webhooks` | operator |
| `DELETE /v1/documents/{id}`, `/v1/admin/*` | admin |

### Premier administrateur (aucune clé dans docker-compose)

```bash
docker compose run --rm api python scripts/rkjo_apps.py create-app --name console --tenant platform
docker compose run --rm api python scripts/rkjo_apps.py create-key --app <app_id> --role admin
```

Puis définir `RKJO_PLATFORM_ADMIN_TENANT=platform` : les administrateurs de ce
tenant peuvent créer des apps dans n'importe quel tenant, et chaque nouvelle app
reçoit par défaut son propre tenant `app-<nom>`. Les autres administrateurs ne
gèrent que les apps de leur tenant.

```bash
curl -X POST $RKJO/v1/admin/apps -H "X-API-Key: $ADMIN" -d '{"name": "campus"}' -H 'Content-Type: application/json'
curl -X POST $RKJO/v1/admin/apps/<app_id>/keys -H "X-API-Key: $ADMIN" -d '{"role": "operator"}' -H 'Content-Type: application/json'
```

Les variables `RKJO_API_KEY`, `RKJO_*_API_KEY` restent acceptées (compatibilité)
mais n'ont plus de valeur par défaut dans `docker-compose.yml`.

### Profil de sécurité `distributed`

Avec `RKJO_SECURITY_PROFILE=distributed`, l'autorité de sécurité doit aussi
autoriser chaque couple (application, rôle). C'est volontairement une action
d'opérateur, jamais une action HTTP :

```bash
python scripts/rkjo_apps.py grant-authority --app <app_id> --role operator
python scripts/rkjo_apps.py revoke-authority --app <app_id> --role operator
```

## Répondre : `/v1/ask` et `/v1/chat`

`/v1/ask` prend une question, `/v1/chat` une conversation
(`messages: [{role, content}]`, le dernier message vient de l'utilisateur).
Réponse : `{conversation_id, answer, sources, tool_calls, usage}`.

Le moteur est choisi par `RKJO_ASK_ENGINE` :

- `rag` (défaut) : RAG ancré sur les documents du tenant, sur la dernière question ;
- `harness` : boucle d'agent outillée (`rkjo_kernel.harness.ask_engine:build_ask_engine`),
  qui reçoit tout l'historique.

Le contrat entre l'API et le moteur est `rkjo_kernel.public_api.ask`
(`AskRequest` → `AskResponse`). Si l'agent attend une validation humaine,
l'API répond `409` avec `detail = {code: "approval_required", run_id, approval_id}`.

## Documents

- `POST /v1/documents` (multipart : `file`, `document_id?`, `metadata` JSON) ;
- `GET /v1/documents?limit=&cursor=` → `{items, next_cursor}` ;
- `DELETE /v1/documents/{id}`.

## Workflows

Un administrateur publie un modèle nommé pour son tenant :

```http
PUT /v1/admin/workflows/onboarding
{"description": "...", "steps": [{"step_id": "s1", "name": "Accueil", "agent_name": "assistant"}]}
```

Les applications le lancent par son nom : `POST /v1/workflows/runs {workflow, input}`
répond `202` avec le run. Le run finit de façon asynchrone : interroger
`GET /v1/workflows/runs/{id}` ou, mieux, s'abonner aux webhooks.

## Webhooks

`POST /v1/webhooks {url, events}` renvoie un `secret` (affiché une seule fois).
Événements : `workflow.run.completed`, `workflow.run.failed`,
`workflow.run.cancelled`, `document.ingested`, `webhook.test`
(`POST /v1/webhooks/{id}/test`).

Chaque livraison est un `POST` JSON `{id, type, created_at, tenant_id, data}` avec :

```
X-Rkjo-Event: workflow.run.completed
X-Rkjo-Delivery: <id de l'événement, stable entre les tentatives>
X-Rkjo-Timestamp: <secondes unix>
X-Rkjo-Signature: v1=<hex HMAC-SHA256(secret, "<timestamp>.<corps brut>")>
```

Vérifier la signature et refuser les horodatages de plus de 5 minutes (les SDK
le font). Une réponse 2xx vaut accusé de réception ; sinon le service
`webhooks` réessaie (30 s, 1 min, 2 min, ... jusqu'à 6 h, 8 tentatives). Les
livraisons sont réservées avec `SKIP LOCKED` : plusieurs réplicas sont possibles.
Les URL doivent être en `https` et publiques (protection SSRF) ; pour le
développement local, `RKJO_WEBHOOK_ALLOW_HTTP=1` et `RKJO_WEBHOOK_ALLOW_PRIVATE=1`.

## SDK

- Python : [`sdk/python`](../../sdk/python/README.md) (`pip install ./sdk/python`)
- TypeScript : [`sdk/typescript`](../../sdk/typescript/README.md)

```python
from rkjo import Rkjo
rkjo = Rkjo()  # RKJO_API_KEY, RKJO_BASE_URL
print(rkjo.ask("Quels sont nos délais ?").answer)
doc = rkjo.upload_document("contrat.pdf", metadata={"type": "contrat"})
run = rkjo.run_workflow("onboarding", {"student_id": "s-1"}, wait=True)
```

```ts
import { Rkjo } from "@rkjo/sdk";
const rkjo = new Rkjo({ apiKey: process.env.RKJO_API_KEY!, baseUrl: process.env.RKJO_BASE_URL });
const { answer } = await rkjo.ask("Quels sont nos délais ?");
```

## Variables d'environnement

| Variable | Rôle |
| --- | --- |
| `RKJO_PLATFORM_ADMIN_TENANT` | Tenant dont les admins gèrent toutes les apps |
| `RKJO_API_KEY_PEPPER` | Secret serveur pour l'empreinte des clés (le changer invalide les clés) |
| `RKJO_ASK_ENGINE` | `rag` (défaut) ou `harness` |
| `RKJO_WEBHOOK_POLL_SECONDS`, `RKJO_WEBHOOK_MAX_ATTEMPTS` | Réglages du service `webhooks` |
| `RKJO_WEBHOOK_ALLOW_HTTP`, `RKJO_WEBHOOK_ALLOW_PRIVATE` | Développement local uniquement |

## Limites connues

- Les secrets de webhook sont stockés en clair en base (nécessaires pour signer) ;
  un chiffrement applicatif est une suite possible.
- Le moteur `rag` ne tient pas compte de l'historique de `/v1/chat`.
- Les conversations ne sont pas persistées par l'API : `conversation_id` est
  renvoyé tel quel (le moteur `harness` peut s'en servir).
