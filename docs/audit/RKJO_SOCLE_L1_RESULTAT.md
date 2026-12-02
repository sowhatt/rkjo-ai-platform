# L1 ACCEPTABLE — bilan technique du 14 novembre 2026

Les critères techniques L1 sont satisfaits sur le **candidat local isolé**.
L'acceptation utilisateur reste à prononcer. Aucun push, aucune fusion, aucun
déploiement, aucun autre lot engagé. La consolidation distante reste au SHA audité.

## Référence et livrable de code

| Élément | Valeur vérifiée |
| --- | --- |
| Base | `feat/platform-consolidation-20261109` — `377e0d02221927ac14ebfad48e85a8a873d17210` |
| Copie isolée | `/tmp/rkjo-l1-20261114` — clone indépendant, sans hardlinks |
| Branche locale | `feat/socle-l1-closure-20261114` |
| Commit candidat | **`2820c5a4a7071a6c348602f3f149aa09bbc7cd0a`** |
| Diff | 31 fichiers, 1 670 insertions, 141 suppressions ; code, tests et documentation L1 |
| Références distantes | Consolidation et `education-integrated-core@b947a118` revérifiées, inchangées depuis l'audit |
| Travail utilisateur | Branche MCP et ses trois modifications initiales inchangées, SHA-256 vérifiés ; aucun fichier S1/S1.6 modifié |

Le [patch complet](l1/L1_IMPLEMENTATION.patch) est conservé dans le dépôt utilisateur,
indépendamment de la durée de vie de `/tmp`. Son application a été vérifiée par
`git apply --check` sur l'archive propre du SHA de base. Le [manifeste](l1/manifest.json)
associe les 31 fichiers à leurs SHA-256 et au commit local. Les octets testés
correspondent aux blobs de ce commit, créé après les tests.

## Critères, preuves et résultats

La campagne finale [JUnit complète](l1/full-suite.xml) contient **1 378 tests réussis,
0 échec, 0 erreur, 0 skip**, en **45,46 s**. Les [huit cas L1 extraits](l1/acceptance-from-full.xml)
sont un sous-ensemble de cette même campagne, pas huit tests à additionner.
Sept scénarios utilisent les vrais processus HTTP/worker/consumer/outbox et de vrais
PostgreSQL/RabbitMQ ; le huitième vérifie le contrat bibliothèque vers l'outil local.

| Critère | Résultat constaté | Preuve |
| --- | --- | --- |
| Deux étapes neutres, capacité puis nom, factories livrées | **PASS** — `COMPLETED`, deux sorties SQL, sortie 1 transmise à 2 ; aucun `dependency_overrides` | `test_two_steps_restart_and_insert_only`, SQL et chronologie du scénario |
| Résultat durable après redémarrage | **PASS** — API, worker, consumer et publisher redémarrés ; même payload SQL et GET public ; recréation de l'ID refusée | Même scénario ; refus insert-only 422 et égalité complète avant/après |
| Identité canonique et contrôle HTTP | **PASS** — tenant A, `alice`, rôle operator et IDs serveur conservés ; anonyme 401, viewer 403, B 404, non lié 403 ; corps et metadata forgés refusés sans insertion | `test_http_authority_refusals`, `test_two_steps_restart_and_insert_only` |
| Historique sans propriétaire | **PASS** — GET/start 404 ; historique sans contexte canonique complet non démarrable ; aucune adoption implicite | Test HTTP et garde `authorize_workflow_start` |
| Autorités falsifiées sur broker/résultat | **PASS** — tenant, utilisateur, politique, file de retour, contenu, étape, source/cible invalides → DLQ réelle, zéro progression ; même ID légitime ensuite accepté | `test_forged_requests_results_then_legitimate_retry` ; certains faux résultats sont même signés par le banc pour vérifier le contrôle d'autorité au-delà du HMAC |
| Démarrages concurrents | **PASS** — barrière de deux clients : 202 et 409, une seule intention initiale ; deux intentions au total pour deux étapes | `test_concurrent_start_crash_before_publish` |
| Agent absent / rollback sans RUNNING orphelin | **PASS** — SIGKILL worker, expiration du bail, start 503/PENDING sans outbox ; trigger SQL après insertion force rollback intégral ; retrait du défaut puis succès | `test_absent_worker_and_sql_rollback_leave_pending` |
| Crash après commit, avant publication | **PASS** — intention initiale non publiée constatée en SQL, SIGKILL API, redémarrage, démarrage publisher, résultat final complet | `test_concurrent_start_crash_before_publish` |
| Commit résultat puis perte d'ACK | **PASS** — consumer suspendu avant ACK puis SIGKILL ; RabbitMQ fournit **`redelivered=True`** ; une seule continuation durable | `test_commit_before_ack_redelivery_and_duplicate_result`, log du consumer redémarré et deux intentions SQL |
| Replay de requête achevée | **PASS** — deuxième réception broker observée, un seul appel agent observé pour cet ID, payload SQL final inchangé | Même scénario, log worker et assertions de comptage |
| Retry légitime et file de retour canonique | **PASS** — échec SQL transitoire avant inbox, rollback, retry broker **2/3**, `COMPLETED`, aucune DLQ ; garde maintenue | `test_legitimate_broker_retry_after_result_transaction_failure` |
| Identité à la frontière outil | **PASS bibliothèque** — contexte canonique prioritaire sur metadata d'étape ; tenant/mission/trace/principal/politique conservés | `test_tool_boundary_preserves_server_identity_over_step_metadata` ; adaptateur et handler locaux, pas de fournisseur ni d'outil distribué revendiqués |
| Registre partagé et cycle d'instance | **PASS** — vraies factories, restart, expiration après kill ; ancienne instance incapable d'arrêter sa remplaçante ; bootstrap concurrent | Recette et `test_postgres_agent_registry_rolling_deploy.py` |
| Packaging/configuration | **PASS sur ces contrôles** — package installé hors dépôt et imports/hashes du candidat vérifiés ; `docker compose config --quiet` réussi | [Contrôles de livraison](l1/delivery-checks.json) ; ne vaut pas qualification des images applicatives |

Les liens vers les chronologies exactes, les sorties SQL et les logs sont regroupés
en fin de ce bilan. La base est `l1_test`, projet Docker `rkjo-l1-20261114`, volumes
et ports localhost propres. Aucun DSN ni conteneur applicatif partagé utilisé.

## Modifications réalisées et réutilisation

- Reprise du registre PostgreSQL, de la garde d'instance et de l'enregistrement au
  start (`df46bf2`, `a117602`, `6085120`), complétée par un bail et un bootstrap sérialisé.
- Reprise du publisher du worker et du registre du consumer (`a8c8e8e`, `80556e3`).
- Reprise de la factory UoW et du premier dispatch transactionnel (`c59b87c`,
  `a33a4e5`, `b947a11`), **en conservant** les gardes tenant et insert-only de la base.
- Adaptation du principe d'admission S1 (`55681df`/`ada39d0`) aux contrats de la
  consolidation : deux copies metadata, routage par capacité et reply_queue canonique.
  Comparaison à l'intention persistée et HMAC du résultat ; validation avant inbox.
- Autorités HTTP générées côté serveur, identité technique des clés limitée aux
  workflows ; prévention de l'écrasement de l'identité à la frontière outil.
- Services résultat/outbox ajoutés au Compose, configuration explicite, recette
  dédiée et documentation. Aucune route métier importée ou modifiée.

Deux régressions repérées pendant la qualification ont été corrigées : assertion
historique sur les métadonnées devenues canoniques et identité technique de clé API
initialement trop largement appliquée. La seconde a été corrigée à la frontière
workflow, sans assouplir les tests métier. Les assertions des tests de démarrage ont
été adaptées au contrat outbox transactionnel, en vérifiant l'absence de publication directe.

## Limites explicites

- L'environnement Python local utilisé diffère du lock CI historique. Ses versions
  exactes sont dans [environment-freeze.txt](l1/environment-freeze.txt). L'unique
  avertissement est `Unknown config option: asyncio_default_fixture_loop_scope` ;
  aucun test n'a été skipped. Aucune nouvelle CI distante n'a été déclenchée.
- Le package est qualifié hors dépôt, les commandes applicatives natives sont
  exécutées et Compose est validé syntaxiquement. Construction/déploiement des images
  applicatives, SLO, RLS, PRA et production ne sont pas déclarés qualifiés.
- La base et la clé résultat appartiennent aux services de confiance du profil
  neutre. Révocation dynamique et délégation entre services mutuellement non fiables
  restent hors L1. La clé n'est jamais embarquée dans les messages.
- Le bail de découverte a une fenêtre de 30 s par défaut, 3 s dans la recette.
  Un message peut attendre un worker redémarré ; son intention reste durable.
- Les intentions outbox publiées servent à l'admission/reprise et doivent être
  conservées avec l'exécution. Aucun nettoyage automatique n'est ajouté.
- L'effet du worker est neutre. Aucun effet externe exactement une fois n'est promis.
  L'instrument de panne avant ACK suspend seulement l'ACK dans le vrai consumer :
  il ne remplace pas ses factories, transactions ou communications.

**Aucun prérequis externe manquant pour L1.** Docker, PostgreSQL/pgvector, RabbitMQ,
les dépendances et les binaires nécessaires à la suite étaient accessibles. Les
accès sandbox nécessaires ont été autorisés ; aucune restriction n'a été contournée.

## Matrice actualisée

Seules **`AGT-03`, `MIS-02`, `WF-04`, `WF-07`, `SEC-03`** passent à `TERMINÉ` avec
branche, commit, preuves et limites du candidat. Les 76 autres lignes sont
strictement inchangées. `OPS-01`, production et extensions restent ouverts.

La localisation de ces cinq lignes est **B : candidat local non fusionné**.
Sur ce candidat, le comptage conditionnel V2-C1 est 44/74 (59,5 %) ; le SHA distant
de consolidation n'a pas changé et son état audité demeure 39/74. L'audit initial
et le plan ne sont pas réécrits pour leur attribuer rétroactivement ces corrections.

## Commandes exactes de reproduction

Le [guide livré](l1/L1_EXECUTION.md) documente toutes les variables, les quatre
commandes de service, le contrat de migration et la nature des pannes.

Pour rejouer depuis la copie isolée existante :

```bash
cd /tmp/rkjo-l1-20261114
git rev-parse HEAD
docker compose -p rkjo-l1-20261114 -f compose.l1.yml up -d --wait
/Users/rkjo/Projects/rkjo-ai-platform/.venv/bin/python scripts/l1_test.py --project rkjo-l1-20261114 tests/l1 -q --junitxml=.test-results/l1/acceptance.xml
/Users/rkjo/Projects/rkjo-ai-platform/.venv/bin/python scripts/l1_test.py --project rkjo-l1-20261114 tests -q --junitxml=.test-results/l1/full-suite.xml
```

La commande finale réellement exécutée est celle de la suite complète ; elle inclut
les huit tests L1. Le fichier `acceptance-from-full.xml` est extrait de ce JUnit,
avec les cas et durées inchangés.

Pour reconstituer le candidat sans dépendre de `/tmp`, dans un nouveau répertoire :

```bash
git clone --branch feat/platform-consolidation-20261109 https://github.com/sowhatt/rkjo-ai-platform.git rkjo-l1-review
cd rkjo-l1-review
git switch -c review/l1 377e0d02221927ac14ebfad48e85a8a873d17210
git apply --check /Users/rkjo/Projects/rkjo-ai-platform/docs/audit/l1/L1_IMPLEMENTATION.patch
git apply /Users/rkjo/Projects/rkjo-ai-platform/docs/audit/l1/L1_IMPLEMENTATION.patch
```

Puis reprendre les commandes de recette dans cette nouvelle copie, avec un nom
de projet `rkjo-l1-*` distinct si une autre campagne tourne. N'utiliser aucun `.env`
ni service partagé. Les tests ne doivent pas s'exécuter en parallèle dans la même base.

Contrôles additionnels exécutés :

```bash
git diff --check
RKJO_WORKFLOW_RESULT_SECRET=l1-only-compose-validation-12345678901234567890 docker compose -f docker-compose.yml config --quiet
/Users/rkjo/Projects/rkjo-ai-platform/.venv/bin/python -m pip install --no-deps --no-cache-dir --target /tmp/rkjo-l1-package-2820c5a ./platform/kernel
cd /tmp
PYTHONPATH=/tmp/rkjo-l1-package-2820c5a /Users/rkjo/Projects/rkjo-ai-platform/.venv/bin/python -c 'import rkjo_kernel.harness, rkjo_kernel.tools, rkjo_kernel.voice, rkjo_kernel.omnichannel, rkjo_kernel.registry.postgres_registry, rkjo_kernel.workflow.security_authorization, rkjo_kernel.events.rabbitmq_event_bus'
```

L'installation cible uniquement `/tmp` et ne modifie pas le venv partagé. Les hashes
des modules installés de registre, sécurité et transport ont été comparés au candidat.

## État de sortie

Tous les processus de recette ont été arrêtés par leurs fixtures. Seuls les deux
conteneurs du projet dédié sont arrêtés après conservation des preuves ; leurs
volumes sont conservés. Aucun service partagé n'est arrêté ou supprimé.
Le code reste dans la branche locale isolée et le patch dans `docs/audit/l1/`.
**Arrêt après ce bilan, en attente de validation utilisateur de L1. Aucun L2 engagé.**

## Index des preuves de processus

- [test_absent_worker_and_sql_rollback_leave_pending-251a0c74](l1/test_absent_worker_and_sql_rollback_leave_pending-251a0c74/timeline.json) : chronologie HTTP/PID ; [exécution et outbox SQL](l1/test_absent_worker_and_sql_rollback_leave_pending-251a0c74/sql-final.json) ; [api-0.log](l1/test_absent_worker_and_sql_rollback_leave_pending-251a0c74/api-0.log) · [outbox-4.log](l1/test_absent_worker_and_sql_rollback_leave_pending-251a0c74/outbox-4.log) · [results-3.log](l1/test_absent_worker_and_sql_rollback_leave_pending-251a0c74/results-3.log) · [worker-1.log](l1/test_absent_worker_and_sql_rollback_leave_pending-251a0c74/worker-1.log) · [worker-2.log](l1/test_absent_worker_and_sql_rollback_leave_pending-251a0c74/worker-2.log)
- [test_commit_before_ack_redelivery_and_duplicate_result-933dfc96](l1/test_commit_before_ack_redelivery_and_duplicate_result-933dfc96/timeline.json) : chronologie HTTP/PID ; [exécution et outbox SQL](l1/test_commit_before_ack_redelivery_and_duplicate_result-933dfc96/sql-final.json) ; [api-0.log](l1/test_commit_before_ack_redelivery_and_duplicate_result-933dfc96/api-0.log) · [outbox-3.log](l1/test_commit_before_ack_redelivery_and_duplicate_result-933dfc96/outbox-3.log) · [results-2.log](l1/test_commit_before_ack_redelivery_and_duplicate_result-933dfc96/results-2.log) · [results-4.log](l1/test_commit_before_ack_redelivery_and_duplicate_result-933dfc96/results-4.log) · [worker-1.log](l1/test_commit_before_ack_redelivery_and_duplicate_result-933dfc96/worker-1.log)
- [test_concurrent_start_crash_before_publish-4ba3221b](l1/test_concurrent_start_crash_before_publish-4ba3221b/timeline.json) : chronologie HTTP/PID ; [exécution et outbox SQL](l1/test_concurrent_start_crash_before_publish-4ba3221b/sql-final.json) ; [api-0.log](l1/test_concurrent_start_crash_before_publish-4ba3221b/api-0.log) · [api-2.log](l1/test_concurrent_start_crash_before_publish-4ba3221b/api-2.log) · [outbox-4.log](l1/test_concurrent_start_crash_before_publish-4ba3221b/outbox-4.log) · [results-3.log](l1/test_concurrent_start_crash_before_publish-4ba3221b/results-3.log) · [worker-1.log](l1/test_concurrent_start_crash_before_publish-4ba3221b/worker-1.log)
- [test_forged_requests_results_then_legitimate_retry-9ba3dd6b](l1/test_forged_requests_results_then_legitimate_retry-9ba3dd6b/timeline.json) : chronologie HTTP/PID ; [exécution et outbox SQL](l1/test_forged_requests_results_then_legitimate_retry-9ba3dd6b/sql-final.json) ; [api-0.log](l1/test_forged_requests_results_then_legitimate_retry-9ba3dd6b/api-0.log) · [outbox-3.log](l1/test_forged_requests_results_then_legitimate_retry-9ba3dd6b/outbox-3.log) · [results-2.log](l1/test_forged_requests_results_then_legitimate_retry-9ba3dd6b/results-2.log) · [worker-1.log](l1/test_forged_requests_results_then_legitimate_retry-9ba3dd6b/worker-1.log)
- [test_http_authority_refusals-502047f8](l1/test_http_authority_refusals-502047f8/timeline.json) : chronologie HTTP/PID ; [exécution et outbox SQL](l1/test_http_authority_refusals-502047f8/sql-final.json) ; [api-0.log](l1/test_http_authority_refusals-502047f8/api-0.log) · [worker-1.log](l1/test_http_authority_refusals-502047f8/worker-1.log)
- [test_legitimate_broker_retry_after_result_transaction_failure-a2819aa5](l1/test_legitimate_broker_retry_after_result_transaction_failure-a2819aa5/timeline.json) : chronologie HTTP/PID ; [exécution et outbox SQL](l1/test_legitimate_broker_retry_after_result_transaction_failure-a2819aa5/sql-final.json) ; [api-0.log](l1/test_legitimate_broker_retry_after_result_transaction_failure-a2819aa5/api-0.log) · [outbox-3.log](l1/test_legitimate_broker_retry_after_result_transaction_failure-a2819aa5/outbox-3.log) · [results-2.log](l1/test_legitimate_broker_retry_after_result_transaction_failure-a2819aa5/results-2.log) · [worker-1.log](l1/test_legitimate_broker_retry_after_result_transaction_failure-a2819aa5/worker-1.log)
- [test_two_steps_restart_and_insert_only-faedd530](l1/test_two_steps_restart_and_insert_only-faedd530/timeline.json) : chronologie HTTP/PID ; [exécution et outbox SQL](l1/test_two_steps_restart_and_insert_only-faedd530/sql-final.json) ; [api-0.log](l1/test_two_steps_restart_and_insert_only-faedd530/api-0.log) · [api-4.log](l1/test_two_steps_restart_and_insert_only-faedd530/api-4.log) · [outbox-3.log](l1/test_two_steps_restart_and_insert_only-faedd530/outbox-3.log) · [outbox-7.log](l1/test_two_steps_restart_and_insert_only-faedd530/outbox-7.log) · [results-2.log](l1/test_two_steps_restart_and_insert_only-faedd530/results-2.log) · [results-6.log](l1/test_two_steps_restart_and_insert_only-faedd530/results-6.log) · [worker-1.log](l1/test_two_steps_restart_and_insert_only-faedd530/worker-1.log) · [worker-5.log](l1/test_two_steps_restart_and_insert_only-faedd530/worker-5.log)

[Configuration expurgée](l1/configuration-redacted.json) · [Conteneurs dédiés](l1/containers.json) · [Archive complète des preuves](L1_PREUVES.tar.gz).
