1. **Ce qui est réellement terminé.** 39 fonctionnalités sur leur périmètre explicite : package kernel installable, contrats agents/missions, sélection d’agents, moteur de workflow, création insert-only, protection tenant des workflows HTTP, transactions de résultats/inbox/outbox, transport RabbitMQ, stores mémoire/checkpoints, outils autorisés, MCP stdio, chaîne documentaire textuelle et OCR, ainsi que plusieurs contrats voix et omnicanaux. « Terminé » pour une bibliothèque signifie utilisable par son API Python documentée et testée ; cela ne signifie pas que le service public correspondant est raccordé. La liste exhaustive figure plus bas et dans le CSV.
2. **Ce qui empêche de terminer le socle.** Les assemblages livrés ne correspondent pas aux assemblages de tests : registre API vide, premier dispatch non transactionnel, worker sans publication de résultat, services de résultat/outbox absents de Compose. Identité de mission, autorisation worker, gateway LLM, Harness, voix et webhook restent partiellement raccordés. Des correctifs existent déjà ailleurs. Les écritures RAG acceptent encore des identités non liées à un tenant. Images/tableaux restent des ports et la vidéo n’a pas de pipeline.
3. **Pourcentage et dénominateur.** **39 / 74 = 52,7 %**, sans pondération, conditionnel à la cible **SOCLE-V2-C1** proposée ici. Répartition : **39 TERMINÉ, 31 PARTIEL, 1 ABSENT, 3 NON VÉRIFIÉ**. Les 5 lignes de qualification de production et les 2 lignes GraphRAG du CSV sont exclues de ce calcul. Ce chiffre ne mesure ni le volume de code ni l’effort restant.
4. **Premier lot recommandé.** **L1 — workflow neutre authentifié, de la création HTTP au résultat durable**. Il ferme la colonne vertébrale réutilisable API → registre → outbox → RabbitMQ → worker → résultat → PostgreSQL. Les correctifs de registre/dispatch/résultat sont déjà présents dans `feat/education-integrated-core` ; l’identité et les gardes S1 apportent d’autres éléments réutilisables. Aucun développement Éducation n’est requis.
5. **Recette de clôture de L1.** Avec PostgreSQL et RabbitMQ isolés, démarrer les vrais processus via la configuration livrée, créer un workflow neutre à deux étapes pour A, le démarrer par capacité, attendre `COMPLETED`, redémarrer et relire ses sorties. Vérifier B/anonyme/rôle insuffisant/champs d’autorité falsifiés sans effet ; deux starts concurrents donnent une seule intention initiale ; crash après commit avant publication et redelivery ne perdent ni étape ni résultat ; worker absent laisse une erreur maîtrisée et aucun `RUNNING` orphelin. Conserver SHA, configuration sans secrets, JUnit, IDs de messages, états SQL et traces corrélées. Le détail et l’unique prompt d’exécution sont dans [le plan](RKJO_SOCLE_PLAN_FINALISATION.md).

# Audit du socle RKJO-AI — 14 novembre 2026

Audit en lecture seule du code, des références et des preuves. Seuls les trois fichiers `docs/audit/RKJO_SOCLE_*` sont livrés. Aucune fonctionnalité modifiée, aucun commit, aucune fusion, aucun déploiement, aucune relance CI et aucun appel payant à un fournisseur. Les essais locaux sont limités à des contrats sans infrastructure partagée.

## Référence réelle et préservation du travail

| Élément | Constat vérifié |
| --- | --- |
| Dépôt | `https://github.com/sowhatt/rkjo-ai-platform.git` |
| Répertoire de départ | `/Users/rkjo/Projects/rkjo-ai-platform` |
| Branche de départ | `feat/v2-tool-mcp-hardening-v1` |
| SHA de départ | `6b3e49dbf95a48e328dd47284c013f10470d4462` |
| Modifications initiales | `platform/kernel/rkjo_kernel/tools/mcp/stdio_transport.py`, `tests/api/test_rag_answer.py`, `tests/api/test_rag_metadata_answer_api.py` ; 107 insertions, 82 suppressions |
| Référence auditée A | `feat/platform-consolidation-20261109` au SHA **`377e0d02221927ac14ebfad48e85a8a873d17210`** |
| État PR #14 consulté | Ouverte, brouillon, non fusionnée ; head ci-dessus, base `main` |
| `main` distant consulté | `92c69f922dd39f9cd2eb567ecf2e8a3a34c8f974` |
| Écart `main...référence` | **0 commit propre à main, 395 propres à la consolidation** ; 344 fichiers changés, 31 008 insertions, 803 suppressions |
| Dernier commit de référence | 10 novembre 2026, `test(qualification): configure isolated API authentication for restart scenario` |
| Copie d’examen | Clone bare distant dans `/tmp/rkjo-audit-20261114.git`, archive du SHA dans `/tmp/rkjo-audit-ref` ; aucun checkout dans le dépôt utilisateur |

La [PR #14](https://github.com/sowhatt/rkjo-ai-platform/pull/14) confirme le point de départ historique. Il est encore actuel pour cette branche, mais ne décrit pas tout le travail local ni les autres branches.

Les instructions ont été recherchées depuis les parents du dépôt jusqu’aux sous-répertoires concernés. Aucun `AGENTS.md` racine/parent ou sous `docs/` n’a été trouvé. `apps/web/AGENTS.md` demande de consulter la documentation locale Next avant de coder ; aucun code web n’a été écrit. Les deux ADR disponibles, les documents de consolidation, OCR/RAG et omnicanaux, ainsi que les rapports S1 locaux ont été consultés. Les README racine/kernel de la référence sont vides ; les contrats Python et les tests documentent davantage de comportement que ces fichiers.

Le diff local stdio essaie une session SDK mais diffère du correctif consolidé : `anyio.fail_after` entoure `anyio.run` dans le code local, tandis que la consolidation place le timeout dans la coroutine, gère l’hôte async et limite l’environnement hérité. Il n’a pas été remplacé. Les deux modifications de doubles RAG ajoutent `execution_context=None` et signalent précisément une divergence de contrat avec la branche LLM. Elles n’ont pas été comptées comme un raccordement du socle.

## Méthode et définition préalable de « terminé »

Le périmètre officiel de release n’est pas suffisamment stabilisé : la consolidation se déclare branche de qualification et mélange conditions socle et parcours Éducation ; GraphRAG y est conditionnel. L’audit propose **V2-C1**, une version de socle technique sans application métier : bibliothèque installable, exécution durable multi-tenant, contexte/mémoire/Harness, outils/MCP, LLM/RAG documentaire, voix via une entrée authentifiée, multimodal documentaire minimal et un canal omnicanal pilote. La vidéo visée est l’analyse différée d’un fichier avec provenance temporelle, pas une conférence temps réel. Le canal pilote proposé est WhatsApp, car l’adaptateur concret existe ; les autres canaux ne deviennent pas des chantiers automatiques.

Une ligne est `TERMINÉ` si son comportement borné est défini, implémenté, raccordé à **son point d’usage prévu**, sécurisé sur cette frontière, doté de la gestion d’erreurs nécessaire et de tests adaptés, avec un contrat d’utilisation accessible et sans défaut bloquant connu pour ce contrat. Pour une bibliothèque, l’API Python, ses docstrings et ses exemples exécutables de tests peuvent remplir le besoin de documentation technique. Pour un service public, il faut le bootstrap, la route et sa configuration : un constructeur appelé uniquement dans un test ne suffit pas.

La granularité suit les contrats observables, non les classes ou le nombre de tests. Le cycle documentaire textuel reste une ligne groupée ; la voix a plusieurs lignes car réception/authentification, transcription, transmission et interruption ont des résultats et défaillances distincts. Les tâches nouvelles, corrections mineures et tests supplémentaires ne créent pas de nouvelles lignes pour augmenter le taux.

Les quatre statuts sont utilisés ainsi :

- **TERMINÉ** : contrat clos à la frontière explicitement décrite, preuves appropriées disponibles.
- **PARTIEL** : comportement ou composants présents, mais un manque identifié empêche sa clôture sur la référence.
- **ABSENT** : comportement recherché non retrouvé dans le périmètre de code examiné ; un enum ou un titre n’est pas une implémentation.
- **NON VÉRIFIÉ** : les accès/preuves ne permettent pas de conclure. Cela ne signifie ni succès ni échec de fonctionnement.

La localisation est indépendante du statut : **A** dans le SHA de référence ; **B** seulement dans une autre branche ou un WIP explicitement identifié ; **C** mention documentaire non retrouvée comme implémentation ; **D** non vérifiable avec les preuves accessibles. `A+B` signifie que le composant A est incomplet et que des corrections sont disponibles ailleurs. Un correctif B réussi ne ferme pas une ligne A.

Les prérequis transverses ne sont comptés qu’une fois : `SEC-02` pour la fermeture des mutations RAG legacy, `SEC-03` pour la confiance worker/résultat, `SEC-04` pour la révocation, `OPS-01` pour l’installation, et `PRD-*` pour la qualification opérationnelle. Les autres lignes les référencent sans transformer chaque test bibliothèque réussi en échec de production. Cela n’autorise pas à présenter le parcours complet comme livré tant que ses dépendances restent ouvertes.

## Preuves consultées et limites des tests

**CI-01 — campagne distante vérifiée.** Le [run 42844091309](https://github.com/sowhatt/rkjo-ai-platform/actions/runs/42844091309) retourné pour le SHA de référence est terminé avec succès. Job Python `129926763129`, job web `129926763775`. Les logs Python indiquent **`1368 passed in 42.35s`**, sans échec ni skip. PostgreSQL 16/pgvector et RabbitMQ sont de vrais conteneurs ; Poppler/Tesseract sont installés. L’import hors dépôt réussit. Le job web réalise installation verrouillée, lint strict, audit, build et `proxy-security.mjs`.

Nuance importante : checkout de **`28a3fa193c2d6c676721e8271fdb80602ca16270`**, commit de fusion synthétique de PR, entre le head `377e0d...` et la base `92c69f...`. `main` est ancêtre du head d’après le graphe Git. Ce run qualifie la combinaison PR/base, sans signifier qu’une fusion a été réalisée. La description de PR cite aussi le run historique `42844074436` ; l’audit s’appuie sur le run dont les étapes et logs ont été effectivement lus.

Les 1 368 tests incluent des tests métier. Ils ne deviennent pas 1 368 fonctionnalités du socle et ne constituent pas un parcours complet utilisateur. Les contrôles web ne sont pas une dépendance de clôture d’un composant kernel.

**AUD-01 — exécution locale ciblée sur l’archive de référence.** **90 passed, 1 warning, aucun skip/échec**, Python 3.12 existant, sans installation de dépendances ni lecture du `.env` du répertoire utilisateur. Avertissement : option pytest `asyncio_default_fixture_loop_scope` inconnue dans cet interpréteur. La campagne n’est donc pas une reproduction de l’environnement CI verrouillé. Commande utilisée depuis `/tmp/rkjo-audit-ref` :

```bash
PYTHONDONTWRITEBYTECODE=1 /Users/rkjo/Projects/rkjo-ai-platform/.venv/bin/python -m pytest -q -p no:cacheprovider \
  tests/kernel/test_agent_discovery.py tests/kernel/test_orchestrator.py \
  tests/kernel/mission tests/kernel/harness/test_reliability.py \
  tests/kernel/harness/test_checkpoint.py tests/kernel/memory/test_context_engine.py \
  tests/kernel/memory/test_runtime_integration.py tests/kernel/memory/test_security_isolation.py \
  tests/kernel/tools/test_tool_invoker_authorization.py tests/kernel/test_mcp_server_security_e2e.py \
  tests/api/test_start_execution.py tests/api/test_workflow_tenant_authorization.py \
  tests/api/test_voice_barge_in_e2e.py tests/kernel/rag/test_visual_evidence.py \
  --junitxml=/tmp/rkjo-audit-tests.xml
```

**AUD-02 — sondes d’assemblage sans réseau ni base.** Avec les vraies factories de A : résolution `platform_task` → `LookupError`; runtime par défaut avec bus injecté → `result_publisher=None`, `retry_policy=None`, `context_runtime=None`; aucune route voix dans `app.routes`. `bind_workflow_metadata` conserve `user_id=mallory` et `policy_context.api_role=admin` fournis à une identité `alice/operator/tenant A`. `bind_identity_tenant` retourne `None` pour une identité non liée et `bind_identity_metadata_tenant` conserve son `tenant_id=B` fourni.

**AUD-03 — reproduction du démarrage orphelin en mémoire.** Appel direct du vrai `start_execution` avec moteur/repository mémoire et routeur réel vide : `LookupError`, puis exécution persistée `running`, `current_step_id=s1`, aucune publication. Cette sonde démontre l’ordre des opérations sans toucher à une base ; elle ne prétend pas reproduire une panne réseau réelle.

**S1-01 — preuve historique locale distincte.** Dans `/Users/rkjo/Projects/rkjo-ai-platform-s1/.test-results/s15/full-suite-final.xml` : **1 632 tests, 0 erreur/échec/skip**, durée 162,417 s, horodatage 21 octobre 2026. SHA-256 XML **`9558a5a49f511df1e988d2fd09f3ebfd21286ceae90d5b3431bc1afba1741d04`**, conforme au manifeste. Les **28 fichiers candidats S1.5** du manifeste `tested-sha256.json` correspondent tous aux blobs du commit `ada39d0`. Les tests de processus lus lancent réellement des enfants, SQL/RabbitMQ et HTTP local ; le fournisseur externe reste simulé localement. Ce résultat ne qualifie pas A ni le WIP S1.6 actuel. Les requêtes du connecteur CI pour les branches candidates n’ont retourné aucun run de PR ; ce résultat filtré ne prouve pas l’absence de toute CI historique.

**S16-01 — préparation locale non commitée.** `docs/sprints/s16b-preparation.json` et sa preuve `b4936e1199d7423ba934cf098b33c906/artifact/proof.json` donnent **814 réussites non destructives**, `qualified=false`, 986 cas différés dont trois tests de restauration réelle. `s16-priority-unblock.json` rapporte ensuite **82 réussites ciblées**, dont sept tests PostgreSQL historiques corrigés, sans qualification globale. Ne pas additionner 814, 82, 1 632 et 1 368 : ce sont des sélections et versions différentes. Les scénarios réels de restauration restent préparés, non exécutés. Aucun laboratoire n’a été activé par cet audit.

| Test lu | Ce qu’il exécute | Ce qu’il ne prouve pas |
| --- | --- | --- |
| `tests/e2e/test_postgres_rabbitmq_multi_agent_workflow.py` | SQL et broker réels, agents déterministes, publication de résultats et services assemblés par le test | Bootstrap Compose/API réel ; autorisation des messages ; effets externes uniques |
| `tests/api/test_start_execution.py` | TestClient, mémoire, FakeEventBus, remplacement du routeur | Registre réel partagé, concurrence SQL, outbox initiale |
| `tests/kernel/harness/test_crash_resume_e2e.py` | PostgreSQL réel, checkpoints finis puis suppression/recréation d’objets | Kill pendant l’effet, atomisation effet/checkpoint |
| `tests/e2e/test_workflow_real_stdio_mcp_tool_execution.py` | Processus MCP SDK local réel | Serveur MCP entrant distant, fournisseur externe |
| `tests/e2e/test_workflow_http_mcp_tool_execution.py` | `opener` injecté et `FakeResponse` | Connexion HTTP ou conformité avec un serveur réel |
| `tests/kernel/test_mcp_server_security_e2e.py` | Façade Python, mapping credential/principal, handler local | Serveur MCP monté sur un transport |
| `tests/api/test_rag_ocr_real_e2e_integration.py` | PDF raster synthétique, Poppler/Tesseract/SQL réels ; dépendances API remplacées ; embeddings/réponse déterministes | Qualité d’un LLM, pipeline de versioning OCR, image Docker fournie |
| `tests/api/test_voice_barge_in_e2e.py` | VAD scripté, STT/TTS doubles, callback collectant les événements | Audio entendu puis interrompu sur une connexion réelle |
| `tests/kernel/voice/test_voice_live_round_trip.py` | Fichier temporaire, SDK factice retournant `generated-audio` | Appel fournisseur, qualité acoustique |
| `tests/worker/test_omnichannel_rabbitmq_live.py` | Outbox SQL vers vrai broker et `basic_get` | Démarrage de l’agent ou réponse fournisseur |
| `tests/worker/test_multimodal_autonomous_recovery.py` | Vrai broker/SQL, réinjection du message après succès, vérification déduplication/DLQ | Crash de processus exactement avant ACK |
| S1 `tests/distributed_security/test_processes.py` | Enfants indépendants, crash et révocation, fournisseur HTTP local | Disponibilité de Meta/OIDC réels, déploiement production |

## Frontières d’intégration : défauts précis et réutilisation

Les chemins ci-dessous sont ceux du **SHA A**, pas nécessairement ceux présents dans le répertoire de départ. Pour une lecture immuable, utiliser `git show 377e0d...:chemin` dans la copie audit ou l’URL GitHub `/blob/377e0d.../chemin`.

**F-01 — découverte non partagée et résultat non publié (`AGT-03`, `WF-07`).** `rkjo_api.dependencies.get_agent_registry()` renvoie un nouvel `AgentRegistry()` vide. `get_workflow_agent_router()` l’utilise. `rkjo_worker.main.build_runtime()` enregistre le worker dans un autre registre privé et ne passe pas `AgentResultPublisher`. Le consommateur de résultats utilise encore son propre catalogue avec statut `AVAILABLE`. Correction existante : `df46bf2`, `a117602`, `6085120`, `a8c8e8e`, `80556e3` dans `feat/education-integrated-core`. Réutiliser les changements socle et leurs tests, pas les routes Éducation de cette branche.

**F-02 — première publication hors transaction (`WF-04`).** `main.start_execution → engine.start → engine.start_next_step → router.resolve → dispatcher.dispatch`. Les sauvegardes précèdent la résolution et la publication. Un défaut laisse `RUNNING` sans intention récupérable. Par capacité, `dispatch` omet `target_agent_name=route.agent_name` ; `prepare` prend alors `step.routing_target`, tandis que `BaseAgent._handle_message` exige le nom de l’agent. Le correctif `a33a4e5` utilise déjà UoW/outbox et `b947a11` fixe la cible. **Leur endpoint source n’a pas la garde tenant de A** : les copier intégralement serait une régression. Les préserver ensemble et tester concurrence SQL.

**F-03 — identité déclarée confondue avec autorité (`MIS-02`, `SEC-03`, `SEC-04`).** HTTP ne fixe que le tenant des métadonnées. Le runtime fait confiance au message ; le handler de résultat charge par ID sans vérifier sa provenance/tenant par rapport à une autorité. Les gardes S1 comparent contexte et entrée avec l’exécution persistée, mais attendent `owner_tenant_id`, `tenant_scope`, un `agent_name` explicite et un `reply_queue` nul. A utilise deux copies de metadata et une file de résultat. Il faut adapter le contrat, conserver la création insert-only et sécuriser aussi les résultats. Une autorité SQL ou des droits broker ne doivent pas être présumés par simple présence d’un fichier.

**F-04 — anciennes mutations RAG non liées (`SEC-02`).** `/rag/search` et `/rag/answer` passent maintenant `require_tenant=True` : le blocage historique de la doc MM-RAG-02.6 est corrigé pour ces lectures. En revanche `replace_document` et `delete_document` appellent le helper sans cette option ; `ingest_document` accepte la metadata fournie si identité non liée. La fonction de bibliothèque tenant-scopée peut être correcte tandis que l’entrée HTTP permet un filtre non borné. Corriger ce garde une fois, tester tous ses dépendants, conserver les moteurs/versioning existants.

**F-05 — LLM et contexte présents, non raccordés (`LLM-01/02/03`, `MEM-03`, `KRN-02`).** Les modules `llm/` sont dans A ; la factory RAG construit toujours `OpenAIAnswerGenerator`, lequel appelle directement le SDK. La branche LLM possède `LLMAnswerGenerator`, la signature `execution_context` et sa composition (`541626c`, `e752e45`, `c531ce4`). La branche S1 contient aussi une composition kernel. A n’injecte pas `AgentContextRuntime` au worker. Ne pas reconstruire un nouveau gateway ; rapprocher ces appels et ajouter les tests absents de A. Le budget actuel vérifié après réponse n’empêche pas une dépense déjà effectuée.

**F-06 — Harness sans chemin d’exploitation (`HAR-03/04`).** `AgentHarness` est exporté et testé, mais non construit par les bootstraps API/worker. `run_iteration` checkpoint `RUNNING`, appelle l’exécuteur puis checkpoint le résultat : un crash au milieu peut rejouer un effet. La bonne preuve actuelle est « reprise après checkpoint terminé », pas « exactement une fois après toute panne ». Les mécanismes omnicanaux d’état incertain sont réutilisables comme principe, sans promettre exactement une fois auprès d’un fournisseur qui ne le supporte pas.

**F-07 — voix : façade et signal d’interruption (`VOI-01/06/07/08`).** `VoiceWebSocketGateway` reçoit son tenant au constructeur ; il ne valide pas un token lui-même et aucune route ne le monte. `VoiceLiveBridge.on_audio` appelle synchroniquement l’orchestrateur. `StreamingAudioPlayback.play` découpe un audio complet et pousse tous les chunks ; `AsyncWebSocketAudioSink.interrupt` ajoute un événement en queue sans purger les anciens chunks. Son test « e2e » vérifie que cet événement arrive en dernier. Il reste à prouver réception concurrente, interruption effective et fermeture en erreur via l’entrée réelle.

**F-08 — multimodal : types, jobs et extraction sont distincts (`MM-02/05/06/07/08`, `RAG-06`).** Le port visuel valide provenance et limites mais n’analyse aucun octet sans adaptateur. `ArtifactGraph` est en mémoire, y compris dans S1 : le titre `durable artifacts` de `303cef8` concerne notamment la persistance des jobs/inbox, pas une preuve de stockage de tous les assets. La vidéo est un enum et une décision ASYNC. Le publisher OCR remplace directement les chunks sans le cycle de snapshots documentaires. Réutiliser extraction OCR, modèles et stores de jobs ; développer seulement les adaptateurs et raccords effectivement manquants.

**F-09 — omnicanal non exposé dans A (`OMN-05/07`).** Les routers montés sont cockpit/interne, pas webhook. `build_pipeline` injecte un agent/transport et demande explicitement des workers supervisés. La pile HTTP/worker/livraison contrôlée existe sur S1 (`96c3758`, `34c6845`, `dc09f4d`, `ada39d0`) avec des tests locaux réels. Les contrats divergent des messages A : S1 ajoute `omnichannel.execute.v1` et `omnichannel.deliver.v1`. La reprise doit conserver anti-rejeu incertain, version de propriété et contrôle destinataire déjà présents, pas inventer un nouveau connecteur métier.

**F-10 — installation différente de la CI (`OPS-01`, `OBS-02`, `PRD-*`).** Compose ne lance que migration/API/worker parmi les services applicatifs ; l’image installe `curl` mais pas les binaires OCR que la CI utilise. `requirements-prod.txt` n’est pas verrouillé et n’installe pas l’extra MCP. Les métriques A sont principalement locales au processus. S1.6 WIP fournit déjà pinning/qualification, `DurableMetrics`, route `/metrics/durable`, règles Prometheus et scénarios de reprise préparés. Leur SQL attend notamment le modèle `owner_tenant_id` et les tables S1 : ils ne peuvent pas être activés aveuglément sur A.

## Pourquoi le projet reste partiel : faits et hypothèses

| Cause | Faits observables | Conséquence / degré de conclusion |
| --- | --- | --- |
| Sources dispersées | La consolidation intègre les historiques voix/omni/Harness/MCP, mais pas les corrections workflow d’`education-integrated-core`, la composition LLM ni S1 | Fait établi : l’état total du code disponible dépasse celui de la référence |
| Tests d’assemblage plus complets que les factories livrées | API avec routeur remplacé ; multi-agent avec publisher explicitement injecté ; Compose incomplet | Fait établi : CI verte n’implique pas parcours livré vert |
| Contrats parallèles | Deux copies metadata dans A contre propriétaire/scoping S1 ; signature `execution_context` différente ; messages omnicanaux différents | Fait établi : fusion de fichiers entière risquerait pertes de sécurité ou incompatibilités |
| Critères de clôture hétérogènes | ADR incrémentaux, docs par sous-lot, parfois titres « live/e2e/durable » plus larges que preuve | Fait établi : pas de matrice unique de release retrouvée ; certains lots possèdent pourtant des critères précis |
| Frontières de confiance incomplètes | Tenant HTTP protégé pour workflow, mais worker/résultat non autorisés et mutations RAG legacy non liées | Fait établi : sécurité transversale incomplète malgré tests unitaires de sécurité |
| Périmètre mélangé | Documents de consolidation conditionnent la release au login/parcours Éducation et mentionnent GraphRAG conditionnel | Fait établi ; ces dépendances métier sont retirées de V2-C1 |
| Travail d’exploitation restant local | S1.6 non commité, preuves partielles explicites, restauration réelle non exécutée | Fait établi : ne pas réécrire ni considérer qualifié |
| Développement nouveau avant fermeture | Nombreuses branches/extensions et composants non raccordés coexistent | Hypothèse organisationnelle plausible, pas preuve d’une décision ou d’un comportement individuel ; le remède proposé est une limite d’un lot actif |

Aucun jugement sur les personnes, la vitesse ou l’organisation ne peut être déduit du nombre de branches. L’audit démontre des frontières techniques ouvertes et propose des règles de clôture vérifiables.

## Comptage et cible conditionnelle

La matrice CSV est la source du calcul : **81 lignes distinctes**, dont **74 `SOCLE-V2-C1`**, **5 `PRODUCTION`** et **2 `EXTENSION`**. Pas de poids, pas de crédit partiel, pas de remplacement de `NON VÉRIFIÉ` par `TERMINÉ`. Les fonctionnalités terminées ne sont pas nécessairement toutes utilisables ensemble via le bootstrap actuel.

```python
import csv
from collections import Counter
with open('docs/audit/RKJO_SOCLE_MATRICE_CLOTURE.csv', encoding='utf-8', newline='') as f:
    rows = list(csv.DictReader(f))
core = [r for r in rows if r['perimetre'] == 'SOCLE-V2-C1']
counts = Counter(r['statut'] for r in core)
assert len(core) == 74 and len({r['id'] for r in rows}) == 81
print(counts, counts['TERMINÉ'] / len(core))
# TERMINÉ 39, PARTIEL 31, ABSENT 1, NON VÉRIFIÉ 3; 0.527027027...
```

Le taux reste conditionnel jusqu’à acceptation de V2-C1. Toute réduction/extension de périmètre doit être versionnée avec les IDs entrants/sortants et le taux précédent ; pas de déplacement de lignes vers « extension » pour améliorer artificiellement le chiffre. Les applications Éducation, LexIA, Family, Meeting, Whatzabi, Fraud et AssurGov n’appartiennent pas au dénominateur. Leurs branches sont examinées uniquement pour récupérer des corrections génériques.

La qualification production est distincte : `PRD-01/02/03` non vérifiés, `PRD-04/05` partiels. Aucun GO production. `GRF-01` reste une décision de périmètre non vérifiée ; `GRF-02` est absent. Le graphe de provenance d’artefacts **n’est pas GraphRAG**. Proposition : conserver GraphRAG hors V2-C1 jusqu’à décision explicite et benchmark justifiant son coût.

<!-- AUDIT_GENERATED_APPENDIX -->

## Liste exhaustive des éléments comptés

| ID | Fonction observable | Statut |
| --- | --- | --- |
| KRN-01 | Installer et importer le kernel hors du dépôt, extra MCP optionnel. | TERMINÉ |
| KRN-02 | Composer explicitement registre, outils, mémoire et LLM dans un point d’entrée commun. | PARTIEL |
| AGT-01 | Déclarer et enregistrer un agent, ses capacités, son état et retrouver son descripteur en mémoire. | TERMINÉ |
| AGT-02 | Sélectionner un agent disponible par capacité et contraintes puis préparer/router une mission. | TERMINÉ |
| AGT-03 | Faire découvrir à l’API et au consommateur de résultats les workers réellement enregistrés. | PARTIEL |
| AGT-04 | Encadrer le cycle start/stop, l’état et l’exécution des agents dans AgentRuntime. | TERMINÉ |
| MIS-01 | Porter mission, trace, tenant et identifiants dérivés sans perdre les champs canoniques. | TERMINÉ |
| MIS-02 | Créer depuis l’identité authentifiée un contexte canonique conservé API → message → worker → outil. | PARTIEL |
| WF-01 | Valider les étapes et transitions, transmettre les sorties et terminer/échouer une exécution. | TERMINÉ |
| WF-02 | Créer une exécution sans pouvoir écraser un identifiant existant, même en concurrence. | TERMINÉ |
| WF-03 | Autoriser création, lecture et démarrage HTTP uniquement dans le tenant authentifié. | TERMINÉ |
| WF-04 | Démarrer une fois et enregistrer atomiquement le premier message adressé à l’agent résolu. | PARTIEL |
| WF-05 | Appliquer un résultat une seule fois et préparer l’étape suivante dans la même transaction. | TERMINÉ |
| WF-06 | Publier les intentions outbox confirmées et conserver les intentions après panne du broker. | TERMINÉ |
| WF-07 | Livrer un démarrage reproductible API, worker, consommateur de résultats et publisher outbox. | PARTIEL |
| MSG-01 | Sérialiser et transporter un AgentMessage durable avec confirmation et ACK après traitement. | TERMINÉ |
| MSG-02 | Borner les retries puis placer les échecs permanents en DLQ. | TERMINÉ |
| HAR-01 | Exécuter des itérations bornées avec suspension, annulation et erreurs checkpointées. | TERMINÉ |
| HAR-02 | Persister/recharger un checkpoint versionné et isolé par tenant. | TERMINÉ |
| HAR-03 | Brancher le Harness durable sur le runtime de mission prévu et exposer la reprise technique. | PARTIEL |
| HAR-04 | Reprendre après crash entre effet externe et checkpoint sans perte ni répétition silencieuse. | PARTIEL |
| MEM-01 | Stocker et relire mémoires mission/entité par tenant après recréation du store. | TERMINÉ |
| MEM-02 | Sélectionner mémoire et connaissances en un contexte borné pour le LLM. | TERMINÉ |
| MEM-03 | Charger le contexte durable automatiquement avant exécution d’une mission du worker. | PARTIEL |
| TLS-01 | Résoudre et invoquer uniquement les outils déclarés par la capacité avec contexte canonique. | TERMINÉ |
| TLS-02 | Conserver une approbation d’effet sensible, authentifier le décideur et empêcher son rejeu hors autorisation. | PARTIEL |
| TLS-03 | Exécuter un serveur MCP stdio réel avec initialize, timeout et fermeture. | TERMINÉ |
| TLS-04 | Interagir en HTTP avec un serveur MCP compatible, authentifié et vérifié au protocole. | PARTIEL |
| TLS-05 | Autoriser une façade MCP entrante par principal lié au tenant et capacités permises. | TERMINÉ |
| TLS-06 | Exposer la façade RKJO via un point d’entrée MCP avec authentification imposée. | PARTIEL |
| TLS-07 | Choisir les credentials tenant/serveur et produire un événement d’audit d’exécution. | TERMINÉ |
| LLM-01 | Appliquer routage local/externe, fallback et budget selon contexte authentifié. | PARTIEL |
| LLM-02 | Configurer et appeler OpenAI ou Ollama via le port commun avec erreurs bornées. | PARTIEL |
| LLM-03 | Faire passer la réponse RAG par le gateway commun et le contexte d’exécution. | PARTIEL |
| LLM-04 | Vérifier un appel réel au fournisseur choisi avec identité, modèle et usage enregistrés sans données sensibles. | NON VÉRIFIÉ |
| RAG-01 | Charger TXT/PDF, assainir, découper, dédupliquer et indexer un document au tenant explicitement fourni. | TERMINÉ |
| RAG-02 | Rechercher par vecteur ou hybride avec filtres appliqués avant classement et limite. | TERMINÉ |
| RAG-03 | Construire un contexte borné et restituer sources/citations avec page et provenance disponibles. | TERMINÉ |
| RAG-04 | Remplacer, historiser, consulter, restaurer et supprimer un document dans un tenant explicite. | TERMINÉ |
| RAG-05 | Extraire texte natif/OCR de PDF mixte et publier atomiquement les preuves recherchables. | TERMINÉ |
| RAG-06 | Conserver versions et provenance OCR lors du remplacement et de la restauration. | PARTIEL |
| RAG-07 | Démontrer la pertinence et la fidélité des réponses/citations avec le modèle et embeddings configurés. | NON VÉRIFIÉ |
| VOI-01 | Recevoir un flux audio via une entrée WebSocket authentifiée et liée à un tenant serveur. | PARTIEL |
| VOI-02 | Valider tenant/session/mission/trace et séquence des chunks au niveau bibliothèque. | TERMINÉ |
| VOI-03 | Transcrire un AudioInput via l’adaptateur fournisseur en conservant les identifiants. | TERMINÉ |
| VOI-04 | Transmettre transcription à l’agent et conserver le contexte du tour. | TERMINÉ |
| VOI-05 | Synthétiser une réponse audio à partir du texte avec format et identité conservés. | TERMINÉ |
| VOI-06 | Transmettre progressivement les chunks audio sur une connexion réelle sans bloquer la réception. | PARTIEL |
| VOI-07 | Interrompre la lecture effectivement en cours et supprimer les chunks devenus obsolètes. | PARTIEL |
| VOI-08 | Fermer session/tâches et borner timeout, déconnexion, erreur fournisseur et mémoire tampon. | PARTIEL |
| MM-01 | Décrire artefacts et relations de provenance en refusant cycles et liens intertenant. | TERMINÉ |
| MM-02 | Persister artefacts, liens et accès aux octets avec autorisation tenant après redémarrage. | PARTIEL |
| MM-03 | Accepter un job multimodal une fois et persister transitions avec événement outbox atomique. | TERMINÉ |
| MM-04 | Transformer les événements de jobs en notifications persistées, dédupliquées et reprises. | TERMINÉ |
| MM-05 | Analyser une image autorisée et publier des preuves citables. | PARTIEL |
| MM-06 | Extraire un tableau en préservant cellules/en-têtes et citer sa zone source. | PARTIEL |
| MM-07 | Ingérer un audio documentaire en job durable, transcrire et citer les segments temporels. | PARTIEL |
| MM-08 | Extraire d’une vidéo un texte/segments et images clés horodatés consultables et citables. | ABSENT |
| OMN-01 | Vérifier une enveloppe fournisseur, lier le compte au tenant et insérer une inbox dédupliquée. | TERMINÉ |
| OMN-02 | Router une conversation vers agent ou opérateur et verrouiller la propriété/version du canal. | TERMINÉ |
| OMN-03 | Réconcilier accusés fournisseur et états incertains sans renvoyer automatiquement un message potentiellement accepté. | TERMINÉ |
| OMN-04 | Publier les routes omnicanales persistées vers RabbitMQ et superviser workers/incidents. | TERMINÉ |
| OMN-05 | Exposer une entrée webhook et exécuter une réponse d’agent de bout en bout avec persistance. | PARTIEL |
| OMN-06 | Qualifier réception/envoi/accusé sur un compte réel du canal retenu. | NON VÉRIFIÉ |
| OMN-07 | Appliquer politique d’envoi et consentement courant avant chaque livraison externe. | PARTIEL |
| SEC-01 | Authentifier API key/JWT local et appliquer les rôles des endpoints protégés. | TERMINÉ |
| SEC-02 | Interdire toutes mutations documentaires publiques par identité non liée à un tenant. | PARTIEL |
| SEC-03 | Autoriser messages et résultats worker contre l’exécution persistée et empêcher identité/permissions forgées. | PARTIEL |
| SEC-04 | Réévaluer les autorisations/révocations courantes sur processus indépendants et tâches en attente. | PARTIEL |
| SEC-05 | Mapper une identité OIDC vérifiée à un tenant de confiance utilisable par le socle. | PARTIEL |
| OBS-01 | Exposer santé, métriques de composants et états opérationnels du socle. | TERMINÉ |
| OBS-02 | Suivre une mission de l’API au résultat avec traces corrélées et erreurs assainies. | PARTIEL |
| OPS-01 | Installer et configurer une pile socle reproductible avec tous les services activés nécessaires. | PARTIEL |
| OPS-02 | Exécuter une qualification CI répétable Python/services réels et checks web séparés. | TERMINÉ |

### Totaux par domaine

| Domaine | Terminées | Partielles | Absentes | Non vérifiées | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Kernel | 1 | 1 | 0 | 0 | 2 |
| Agents | 3 | 1 | 0 | 0 | 4 |
| Missions | 1 | 1 | 0 | 0 | 2 |
| Workflows | 5 | 2 | 0 | 0 | 7 |
| Messagerie | 2 | 0 | 0 | 0 | 2 |
| Harness | 2 | 1 | 0 | 0 | 3 |
| Reprise | 0 | 1 | 0 | 0 | 1 |
| Mémoire | 2 | 1 | 0 | 0 | 3 |
| Outils | 1 | 1 | 0 | 0 | 2 |
| MCP | 3 | 2 | 0 | 0 | 5 |
| LLM | 0 | 3 | 0 | 1 | 4 |
| RAG | 5 | 1 | 0 | 1 | 7 |
| Voix | 4 | 4 | 0 | 0 | 8 |
| Multimodal | 3 | 4 | 1 | 0 | 8 |
| Omnicanal | 4 | 2 | 0 | 1 | 7 |
| Sécurité | 1 | 4 | 0 | 0 | 5 |
| Observabilité | 1 | 1 | 0 | 0 | 2 |
| Installation | 0 | 1 | 0 | 0 | 1 |
| Livraison | 1 | 0 | 0 | 0 | 1 |

## Branches et travaux à rapprocher

Le clone distant contient 58 branches ; quatre références locales supplémentaires ont été importées **dans la copie temporaire seulement** pour comparer leurs objets Git. La comparaison ci-dessous utilise `rev-list --left-right --count A...branche` : colonne A = commits seulement dans la référence, colonne branche = commits seulement dans cette branche. Ces nombres mesurent l’histoire, pas le nombre de corrections manquantes. Des patches équivalents peuvent exister avec des SHAs différents. Les branches métier ont fait l’objet d’un inventaire des modifications de chemins socle, pas d’une certification de leur application.

Les branches voix, multimodal, omnicanal, MCP, Harness, mémoire, mission et capability listées avec zéro commit propre sont déjà ancêtres de A. Leurs seuls noms ne sont donc pas des fonctionnalités à intégrer une seconde fois. `feat/worker-capability-discovery` est aussi ancêtre ; le correctif plus récent de registre partagé est bien sur `feat/education-integrated-core`.

| Source prioritaire | Éléments utiles | Incompatibilité/limite |
| --- | --- | --- |
| `feat/education-integrated-core` | Registre PostgreSQL partagé, publication de résultats, première outbox transactionnelle et cible résolue | Route start source sans garde tenant A ; branche contient aussi Éducation ; résultats de tests à requalifier après adaptation |
| `feat/platform-llm-port-v1` | Générateur RAG via gateway, factory fournisseur, contexte et tests LLM | Signature `execution_context` et contrats de filtres différents ; ne pas reprendre le domaine Éducation |
| `feat/rkjo-v2-s1-reference` local | Propriétaire workflow/tenant_scope, identité serveur, ingress/exécution/livraison contrôlés, autorité persistante | 266 commits propres à A / 111 à S1 ; bases de fusion multiples ; messages et schémas différents ; ne pas interpréter un unique diff trois points comme réconciliation suffisante |
| `feat/rkjo-v2-core` / `feat/rkjo-v2-integration` locaux | Compositions kernel et contexte | Anciens chemins déjà recoupés par S1 ; analyser contenu et tests plutôt que fusionner les deux |
| `feat/lexia-shared-ai-integration` local/distant | Frontières JWT/RAG/SQL illustrant des contrats sécurisés | Dossiers/review quatre yeux métier exclus ; pas dépendance de clôture socle |
| WIP S1.6 | Métriques SQL durables, alertes, pinning, fixtures isolées et préparation de récupération | Non commité, `qualified=false`, tables/SHA distincts ; réexécution nécessaire après rapprochement |

| Branche inventoriée | SHA | A seulement | Branche seulement | Traitement |
| --- | --- | ---: | ---: | --- |
| `docs/edu-health-streams-revision-v1` | `c7c1b2a683a19e05a8ee19b836d4f511af92160c` | 378 | 108 | Inventaire des écarts socle ; métier exclu |
| `domain/education` | `8abb9130bca9bc432ba3d36feb8726dcd3fdf62f` | 395 | 25 | Inventaire des écarts socle ; métier exclu |
| `domain/family` | `ea14048c199a0931b1081cf832c9d8def024cd9d` | 395 | 18 | Inventaire des écarts socle ; métier exclu |
| `domain/meeting` | `b8576b82cd2da5ff3ff3e205fc0ec44b04e695c1` | 395 | 3 | Inventaire des écarts socle ; métier exclu |
| `feat/assurgov-sante-foundation` | `3242525bc3c729b00361a0779811b0b839e48e7e` | 395 | 3 | Inventaire des écarts socle ; métier exclu |
| `feat/capability-tool-runtime` | `0a1df5a582425c8e7540331d6c08bb8dca86d63a` | 352 | 0 | A ou ancêtre de A ; pas une source de commits non intégrés |
| `feat/edu-be-classroom-controls-v1` | `890b64b7148a99599279b38e4d2e8d15595a02d2` | 378 | 87 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-ce1-acg-integration-v1` | `ae8cff5a41e8a92028367151df50f67a442049fc` | 378 | 78 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-ce1-interactive-class-v1` | `a91fe868b3799b9bbe66a655752bb73da53e9af8` | 378 | 62 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-ce1-interactive-class-v2` | `4e4dbe516f48a32e94cf5bf56ec52a40487164b6` | 378 | 67 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-ce1-supervision-contracts-v1` | `ae0640dedc6db16b2ada3f64878482a40134089e` | 378 | 84 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-ce1-two-browser-pilot-v4` | `0224e2dcdf63da5f0325ee8bcd6cb8070cfca110` | 378 | 101 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-cf-durable-session-v1` | `99fe277736f4b43235018f7c4eab3be7b72c27b3` | 378 | 86 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-cf-session-api-v3` | `0f7775b252dcb339f47474adda0ea7a8ca557b38` | 378 | 93 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-cf-session-store-v2` | `99dd78eb22027db540952afb0c862889e171367d` | 378 | 88 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-curriculum-learning-link-v1` | `90f5f4117912f71135efaec640685bae3a8b90c0` | 378 | 103 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-health-specializations-v1` | `36b7a5cf572a568de1f489a9dcc93e31df8793ff` | 378 | 105 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-health-student-home-revision-tools-v1` | `92d930449425efec26611e4b308fdff21ff2e2d7` | 378 | 107 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-health-study-pipeline-v1` | `3cd94f19422f494f9bbf6d6fdad2340585d42b02` | 378 | 251 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-learning-parallel-v1` | `84b7b026b8a60edce6ed24cfd690714b59b578ef` | 378 | 336 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-model-gateway-parallel-v1` | `73db7931574ae56de76af07450441cdfdac01b6a` | 378 | 337 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-st-alert-outbox-v2` | `d153a794e2a57aafeece69bd4fab247f64f89ab4` | 378 | 88 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-st-alert-routing-v1` | `bdc98f59ae0c6b0a7ff00d1b9d243558a2f52710` | 378 | 86 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-teacher-parallel-v1` | `0301463d8ccf7c5061b6c6b8d070ee5cf285d394` | 378 | 336 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-ux-learning-lab-v1` | `54341bbeaa2fe0de85237fe8fea3ed7f40846343` | 378 | 58 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-ux-parallel-v1` | `2fa2f7e3d5dc478dfadf97ab338e57f10d37b64f` | 378 | 54 | Inventaire des écarts socle ; métier exclu |
| `feat/edu-ux-security-next164` | `ffc124ab0cc1a40f1bae4953828798e2ab3752a7` | 378 | 55 | Inventaire des écarts socle ; métier exclu |
| `feat/education-alignment-v23` | `9c3543c6660453aec12b156cdcecec6e39f91a59` | 378 | 266 | Inventaire des écarts socle ; métier exclu |
| `feat/education-courses` | `ff7301c4c866ddee5e0e247b263d96af2b6791dc` | 396 | 0 | A ou ancêtre de A ; pas une source de commits non intégrés |
| `feat/education-ingestion-alignment-v23` | `963dc41a79f1f5fa06d2d4f3551809cd65f17686` | 378 | 332 | Inventaire des écarts socle ; métier exclu |
| `feat/education-ingestion-v23` | `582eb18a984ef56675ab401416ec24c23287f370` | 378 | 266 | Inventaire des écarts socle ; métier exclu |
| `feat/education-integrated-core` | `b947a118566db423e6f1eea03076226f07508c39` | 395 | 38 | B prioritaire : corrections workflow lues |
| `feat/education-learner-core` | `107f34792214117b7fbdca4d0c0f6d233c2a52fa` | 401 | 17 | Inventaire des écarts socle ; métier exclu |
| `feat/education-practice-v23` | `a89e1f77c7bceb104ff32c835b7d0b8e72cc79d4` | 378 | 322 | Inventaire des écarts socle ; métier exclu |
| `feat/education-proof-v23` | `1f49e084890b8177f5b71b293a9959f6c265e6f8` | 378 | 323 | Inventaire des écarts socle ; métier exclu |
| `feat/education-pwa-ux-v1` | `e24761b0e14547c85991e27cbaa0b6c1f0a64844` | 378 | 53 | Inventaire des écarts socle ; métier exclu |
| `feat/education-supervision-events-v1` | `517e53d45dd1c9571160f5d36f60955a4a591de5` | 378 | 260 | Inventaire des écarts socle ; métier exclu |
| `feat/education-today-hardening-v23` | `86675f3bbb66aa4b6c71e95d4cb230ac0754afcd` | 378 | 321 | Inventaire des écarts socle ; métier exclu |
| `feat/family-sprint-0` | `4de51dca87e2280fabcdb079ad1a985d9deeab3a` | 395 | 11 | Inventaire des écarts socle ; métier exclu |
| `feat/family-sprint-1` | `ea14048c199a0931b1081cf832c9d8def024cd9d` | 395 | 18 | Inventaire des écarts socle ; métier exclu |
| `feat/lexia-shared-ai-integration` | `21ee6fce59eb5009dbd6b53878423b6e17eb0a69` | 395 | 29 | Contrats génériques inspectés ; finalisation métier exclue |
| `feat/meeting-audio` | `964f7575aa5cfc6d50f73533ec78a8f72ab7bcd7` | 395 | 17 | Inventaire des écarts socle ; métier exclu |
| `feat/meeting-intelligence` | `b8576b82cd2da5ff3ff3e205fc0ec44b04e695c1` | 395 | 3 | Inventaire des écarts socle ; métier exclu |
| `feat/meeting-postgres` | `2abd53e2fdcc3dd6d1c3b6e47778c06c9c67ad82` | 395 | 9 | Inventaire des écarts socle ; métier exclu |
| `feat/meeting-transcription` | `256d1577cfb9ac659a279dd70c45175291ca3eaf` | 395 | 30 | Inventaire des écarts socle ; métier exclu |
| `feat/memory-context-runtime-v1` | `fd58dd1b2eff708044e245ae918fff03b4a43724` | 332 | 0 | A ou ancêtre de A ; pas une source de commits non intégrés |
| `feat/mission-execution-context-v1` | `8d8cf9e42a03866b35b44b57cc30cf930047503b` | 378 | 0 | A ou ancêtre de A ; pas une source de commits non intégrés |
| `feat/platform-consolidation-20261109` | `377e0d02221927ac14ebfad48e85a8a873d17210` | 0 | 0 | A ou ancêtre de A ; pas une source de commits non intégrés |
| `feat/platform-llm-port-v1` | `189a3e4beca635b41e05517b66e31c050e587dda` | 378 | 99 | B prioritaire : raccordement LLM/RAG lu |
| `feat/v2-harness-state-v1` | `01a71cab3e5186791c08eeca82bb32410e663ed5` | 314 | 0 | A ou ancêtre de A ; pas une source de commits non intégrés |
| `feat/v2-multimodal-artifact-v1` | `4d87ac16587d90d8b5c73bffa6581a8b15611870` | 245 | 0 | A ou ancêtre de A ; pas une source de commits non intégrés |
| `feat/v2-omnichannel-runtime-v1` | `34dda69cc5bdc50084162cc7e177a228ae00bd40` | 91 | 0 | A ou ancêtre de A ; pas une source de commits non intégrés |
| `feat/v2-tool-mcp-hardening-v1` | `6b3e49dbf95a48e328dd47284c013f10470d4462` | 328 | 0 | A ou ancêtre de A ; pas une source de commits non intégrés |
| `feat/v2-voice-runtime-v1` | `17dcb6cdc98854ae0644f98251d9157f94d474cc` | 287 | 0 | A ou ancêtre de A ; pas une source de commits non intégrés |
| `feat/worker-capability-discovery` | `133e304036c7960033e60547ff0eedd20dfb3c17` | 401 | 0 | A ou ancêtre de A ; pas une source de commits non intégrés |
| `fix/rag-api-regressions` | `1cfd904eaf724b15b25a6c48c7f4fd85b23e2b4e` | 399 | 0 | A ou ancêtre de A ; pas une source de commits non intégrés |
| `main` | `92c69f922dd39f9cd2eb567ecf2e8a3a34c8f974` | 395 | 0 | A ou ancêtre de A ; pas une source de commits non intégrés |
| `wip/education-api-before-rag-fix` | `a0a56e939908b991f730f644928f4f8e4fccaaa7` | 401 | 1 | Inventaire des écarts socle ; métier exclu |

### Références locales hors clone distant

| Branche locale | SHA | A seulement | Branche seulement |
| --- | --- | ---: | ---: |
| `feat/rkjo-v2-s1-reference` | `ada39d0d11ec2e8f0d3dc276e99ad4b1e133414c` | 266 | 111 |
| `feat/rkjo-v2-core` | `7bc6cbeca2c605f326e340cc82b2af1a65a922ff` | 266 | 102 |
| `feat/rkjo-v2-integration` | `9dc9dc1508bf18fae3fafb92b79554c012b2ed12` | 332 | 46 |
| `feat/lexia-shared-ai-integration` | `c6492c8a30d42e6143bc9e6122fb13089b834c05` | 395 | 35 |

Le worktree Fraud pointe également sur `ada39d0` et ne présente que `domains/fraud/` non suivi, hors périmètre. Les worktrees voix, multimodal et omnicanal vérifiés sont propres à leurs SHAs. Les autres domaines ont été inventoriés comme sources éventuelles de contrats, sans audit de leur finalisation.

### WIP S1.6 conservé

Huit fichiers suivis modifiés : `.dockerignore`, `Dockerfile`, `docker-compose.test.yml`, `docker-compose.yml`, `platform/api/rkjo_api/main.py`, `platform/api/rkjo_api/security.py`, `scripts/s12_tests.py`, `tests/kernel/workflow/repository/test_postgres_repository.py`. Non suivis : `.github/`, rapports S1.6 dans `docs/sprints/`, `ops/`, `platform/api/rkjo_api/durable_metrics.py`, `platform/kernel/rkjo_kernel/monitoring/durable.py`, `requirements-test-hashed.txt`, runners `scripts/s16_*.py`, `tests/s16/`. Aucun n’a été modifié par l’audit.

Les exemples de tests de restauration définissent des seuils de laboratoire et un protocole d’approbation spécifique ; ils ne sont ni des SLO production acquis ni un calendrier de finalisation. La préparation ne doit pas être refaite : la relire et actualiser ses empreintes au lot L13.

### Empreintes des modifications locales initiales préservées

| Fichier du répertoire de départ | SHA-256 du contenu observé |
| --- | --- |
| `platform/kernel/rkjo_kernel/tools/mcp/stdio_transport.py` | `445469f5dd887b64ad7e8202066ffcb416794265b9f7dced3b003b7fd45391ea` |
| `tests/api/test_rag_answer.py` | `c1776b9ca37fa7b9ca0500c3c9b736099d073cd015df42f371254a3f1fe67ace` |
| `tests/api/test_rag_metadata_answer_api.py` | `0bdb8d46d99a3dfa1480b3e014b9639fa928bde51cdd647159d9c412829cf024` |

## Limites et décision proposée

L’audit couvre le SHA consolidé, les sources socle candidates identifiées et les preuves accessibles. Il n’a pas contacté de fournisseur LLM/voix/Meta/IdP réel, inspecté de production ni relancé les campagnes SQL historiques sur des infrastructures locales. Plusieurs tests historiques effacent des tables sans filtrage : toute reprise doit utiliser une base exclusivement dédiée. Les preuves locales S1 ont été lues et rapprochées de leurs empreintes ; leur fraîcheur ne s’étend pas au WIP S1.6.

Décision proposée : retenir V2-C1 comme cible conditionnelle, accepter la matrice comme registre de clôture, ouvrir **L1 seulement**, puis appliquer la file du plan. Les blocages pédagogiques ou métier mentionnés dans la PR ne sont pas des critères de sortie du socle. Le prompt borné de L1 clôt le plan ; aucune exécution de ce prompt n’a été engagée pendant cet audit.
