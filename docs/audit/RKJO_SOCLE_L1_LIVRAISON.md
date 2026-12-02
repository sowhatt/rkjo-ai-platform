# Livraison L1 — 14 novembre 2026

**L1 PRÊT À FUSIONNER sur le périmètre accepté.** La PR reste en brouillon pour
validation humaine. Aucune fusion, aucun déploiement et aucun démarrage de L2.

- Dépôt durable autonome : `/Users/rkjo/Projects/rkjo-ai-platform-l1-delivery`.
- Candidat accepté, conservé sans réécriture : `2820c5a4a7071a6c348602f3f149aa09bbc7cd0a`.
- SHA final : `f86a03d8ef4fc198a13893d88c2c900029b69a89`.
- Branche : `feat/socle-l1-delivery-20261114`.
- PR en brouillon : https://github.com/sowhatt/rkjo-ai-platform/pull/15.
- Cible vérifiée : `feat/platform-consolidation-20261109`, SHA
  `377e0d02221927ac14ebfad48e85a8a873d17210`, inchangé.
- Diff de PR : 3 commits, 36 fichiers, uniquement L1 et sa qualification.

## Conservation et publication

Le clone durable possède ses propres objets Git, sans alternates ni dépendance
aux objets de `/tmp`. Le candidat initial reste ancêtre du SHA final et possède
sa branche locale de conservation. Les trois fichiers WIP du dépôt initial ont
les mêmes empreintes que dans `l1/preserved-local-work.json` ; la branche de ce
dépôt n'a pas changé. Aucun WIP n'a été écrasé.

Dans le dépôt durable, `.git/l1-local-evidence/accepted-2820c5a/` conserve les
trois livrables d'audit, le bilan accepté, l'archive et les 66 fichiers de preuves
vérifiés. `preservation.json` en conserve la provenance. Ces fichiers privés
ne font pas partie de l'arbre Git publié.

Les trois commits du delta ont été scannés par Gitleaks 8.30.1 : zéro détection.
La revue des fichiers publiés n'a identifié ni secret opérationnel ni donnée
métier ; les credentials du banc sont des valeurs synthétiques de test.
Les résumés CI ont aussi été contrôlés : zéro détection, uniquement des noms et
statuts de tests, durées, SHA et versions. Aucun log brut, dump SQL, JUnit brut ou
archive locale n'a été téléversé. Les logs de processus et sorties pytest du
runner restent locaux à son environnement éphémère.

## Qualification réellement exécutée

Run final : https://github.com/sowhatt/rkjo-ai-platform/actions/runs/43618306973.
Conclusion GitHub : **success** sur les trois jobs.

| Contrôle | Résultat vérifié |
| --- | --- |
| Acceptation L1 | 8 réussis, 0 échec, 0 erreur, 0 skip |
| Régression Python, hors `tests/l1` | 1 377 réussis, 0 échec, 0 erreur, 0 skip |
| Dépendances Python | Les 55 versions installées correspondent exactement à `requirements-test-lock.txt`, inchangé |
| Packaging | Installation du kernel sans dépendances puis imports hors dépôt : succès |
| Web | `npm ci`, lint sans warning, audit moderate, build, `node tests/proxy-security.mjs` : succès |

Les résumés portent le candidat final `f86a03d8ef4fc198a13893d88c2c900029b69a89`
et le checkout de test de PR `0f99b2bd63254b33c7d437905a53b6d4bca558ee`.
Ce dernier est la référence de test synthétique GitHub, pas une fusion effectuée
dans la branche de consolidation.

Les sept scénarios processus utilisent PostgreSQL et RabbitMQ dédiés, les
commandes livrées API/worker/outbox/consumer et leurs vraies factories. Le
huitième test vérifie un contrat de bibliothèque à la frontière outil. Le job
exige les huit identifiants attendus et refuse tout skip.

| Critère | Test dans `tests/l1/` | Preuve et résultat |
| --- | --- | --- |
| Workflow neutre à deux étapes, démarré par capacité ; résultat durable | `test_two_steps_restart_and_insert_only` | Deux sorties SQL, passage à la seconde étape, redémarrage des quatre processus, résultat identique et recréation refusée : PASS |
| Starts concurrents ; crash après commit avant publication | `test_concurrent_start_crash_before_publish` | Barrière concurrente, réponses 202/409, une intention avant crash, SIGKILL/reprise et deux intentions finales : PASS |
| Aucun RUNNING orphelin après erreur ou rollback | `test_absent_worker_and_sql_rollback_leave_pending` | Expiration du bail après SIGKILL puis erreur SQL réelle dans la transaction ; 503, PENDING et aucune intention ; succès après retrait du défaut : PASS |
| Refus intertenant et autorités HTTP falsifiées | `test_http_authority_refusals` | Refus 401/403/404/422 adaptés, aucune mutation ni intention pour les appels refusés : PASS |
| Messages et résultats falsifiés ; ID légitime réutilisable | `test_forged_requests_results_then_legitimate_retry` | DLQ réelle, zéro progression falsifiée, HMAC et autorité persistée contrôlés, puis succès du message légitime : PASS |
| Crash après commit avant ACK ; redelivery sans double continuation | `test_commit_before_ack_redelivery_and_duplicate_result` | Consumer suspendu à l'ACK puis SIGKILL, redelivery constatée, deux intentions finales ; replay de requête sans nouvelle exécution : PASS |
| Reprise après échec transactionnel du résultat | `test_legitimate_broker_retry_after_result_transaction_failure` | Trigger PostgreSQL échoue une fois, retry broker 2/3 constaté, COMPLETED sans DLQ : PASS |
| Autorité canonique à la frontière outil | `test_tool_boundary_preserves_server_identity_over_step_metadata` | Contrat de bibliothèque : les métadonnées d'étape n'écrasent pas l'identité serveur : PASS |

Artefacts publics filtrés, également conservés localement sous
`.git/l1-local-evidence/ci/43618306973/` :

- `l1-acceptance-summary`, ID `14122019850`, digest d'archive GitHub
  `sha256:cfecaa79c73ce5567993dccaa7d6328262cd120380cb8478145edb54de425743`.
- `regression-summary`, ID `14123150710`, digest d'archive GitHub
  `sha256:2fba3a77eec1e731c362a1b8a4a446c7f6387533d1a9fbe0ec00087a766ee15a`.

## Changements de livraison et échec corrigé

Le commit accepté `2820c5a` n'a pas été réécrit. `13315ed` ajoute la qualification
CI verrouillée, les contrôles d'exécution et les résumés publiables. Le premier
run `43617414946` a passé 1 374 régressions et le web, mais a échoué sur les sept
fixtures processus L1 ; il n'a pas été présenté comme une qualification réussie.

`f86a03d` sélectionne explicitement les ports publiés PostgreSQL 5432 et AMQP 5672
sur localhost, au lieu du premier port retourné par Compose. Il couvre les
réponses JSON tableau et NDJSON ainsi que le rejet d'une exposition non locale,
et détecte plus tôt un processus arrêté pendant l'attente de disponibilité.
Le run final passe intégralement après ce correctif. Les résumés du premier run
sont conservés séparément, sans masquer son échec. Aucun critère d'acceptation
n'a été supprimé ou transformé en skip.

Les sept tests ciblés du filtre de publication et du lanceur passent également
localement. Le venv local produit un warning de configuration pytest et n'est
pas la preuve de verrouillage ; cette preuve vient des deux jobs CI ci-dessus.

## Recette reproductible

La recette CI exacte est dans `.github/workflows/platform-consolidation.yml` au
SHA final. Python 3.12, Docker Compose et, pour toutes les régressions, Poppler,
Tesseract et le modèle français sont requis. Utiliser un venv neuf et un projet
Compose dédié sans autre campagne simultanée. Le dépôt ne doit pas contenir de
`.env`.

Exemple local depuis le dépôt durable, avec un nom de projet réservé à cette
reproduction ; ces commandes sont une recette, pas une nouvelle campagne lancée
après qualification :

```bash
cd /Users/rkjo/Projects/rkjo-ai-platform-l1-delivery
git rev-parse HEAD
python3.12 -m venv .venv-l1-delivery
.venv-l1-delivery/bin/python -m pip install -r requirements-test-lock.txt
.venv-l1-delivery/bin/python -m pip install --no-deps ./platform/kernel
docker compose -p rkjo-l1-delivery-recipe -f compose.l1.yml up -d --wait
export L1_CANDIDATE_SHA=f86a03d8ef4fc198a13893d88c2c900029b69a89
.venv-l1-delivery/bin/python scripts/l1_test.py --project rkjo-l1-delivery-recipe tests/l1 -q --junitxml=.test-results/l1-acceptance.xml
.venv-l1-delivery/bin/python scripts/l1_ci_summary.py --suite l1 --junit .test-results/l1-acceptance.xml --output .test-results/l1-summary.json
.venv-l1-delivery/bin/python scripts/l1_test.py --project rkjo-l1-delivery-recipe tests --ignore=tests/l1 -q --junitxml=.test-results/regression.xml
.venv-l1-delivery/bin/python scripts/l1_ci_summary.py --suite regression --junit .test-results/regression.xml --output .test-results/regression-summary.json
docker compose -p rkjo-l1-delivery-recipe -f compose.l1.yml stop
```

Le runner configure les DSN de test à partir des ports réels, efface les valeurs
héritées et lance les vrais processus. `stop` conserve les volumes et les preuves.
En CI uniquement, les projets éphémères sont nettoyés dans le job dédié.

Contrôles web inchangés, dans `apps/web` avec Node 24 :

```bash
npm ci --no-fund
npm run lint -- --max-warnings=0
npm audit --audit-level=moderate
npm run build
node tests/proxy-security.mjs
```

## Limites et arrêt

La qualification porte sur le parcours neutre accepté et ses pannes injectées.
Elle ne garantit pas l'unicité de tout effet externe arbitraire, ne qualifie pas
un déploiement de production ni toutes les frontières d'autorisation. La matrice
de l'audit n'est pas reclassée comme intégrée dans la consolidation : la PR
reste non fusionnée. Aucun autre lot ni développement métier n'a été engagé.

Intitulé exact du prochain lot dans le plan :
**L2 — frontières d’autorisation restantes**. Non commencé.
