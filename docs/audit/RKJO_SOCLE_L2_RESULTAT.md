# Bilan L1 fusionné et L2 — 15 novembre 2026

**L1 et L2 acceptés, fusionnés dans la consolidation et qualifiés par CI. Le mapping L2 synthétique est validé uniquement pour la recette, sans approbation de production.**

## Références et contrôles de fusion L1

La PR [#15](https://github.com/sowhatt/rkjo-ai-platform/pull/15) visait
`feat/platform-consolidation-20261109` et son HEAD était exactement
`f86a03d8ef4fc198a13893d88c2c900029b69a89`. Les trois checks étaient verts ;
aucune revue, discussion ou objection ouverte, trois commits et 36 fichiers
identiques au delta accepté. GitHub répondait « Branch not protected » et
retournait une liste vide de règles actives. Aucun contournement de protection
ni modification des règles n'a eu lieu.

La PR a été rendue prête pour revue puis fusionnée avec le SHA attendu imposé
à l'API GitHub, méthode merge. Commit résultant :
`3f5ae0d2bd67b2316c642562d16f766997cfb62e`.
La branche L1 est conservée à `f86a03d8…`, ainsi que ses preuves privées dans
`/Users/rkjo/Projects/rkjo-ai-platform-l1-delivery/.git/l1-local-evidence/`.

[CI post-fusion 43650931336](https://github.com/sowhatt/rkjo-ai-platform/actions/runs/43650931336) :
1 377 régressions, web et, après relance du seul job défaillant, 8 tests L1 réussis,
zéro skip. La première tentative avait 7 L1 réussis et une erreur sur
`test_two_steps_restart_and_insert_only` ; son résumé est conservé distinctement.
La cause exacte de cette erreur intermittente n'est pas établie. Aucun code ni
critère n'a été changé pour la relance. L2 a commencé après vérification des
résultats du SHA fusionné, pas avant.

## Candidat L2 et périmètre

- Base : `3f5ae0d2bd67b2316c642562d16f766997cfb62e`.
- SHA : `3780e4c4fdf6fa727141024456a0945eade8cddd`.
- Branche : `feat/socle-l2-authorization-20261115`.
- Dépôt isolé durable : `/Users/rkjo/Projects/rkjo-ai-platform/.worktrees/l2-20261115`.
- PR en brouillon : [#16](https://github.com/sowhatt/rkjo-ai-platform/pull/16),
  cible consolidation, un commit / 30 fichiers. Aucune fusion L2.
- Référence de périmètre : section « L2 — frontières d’autorisation restantes »
  de `RKJO_SOCLE_PLAN_FINALISATION.md`, lignes SEC-02/04/05 de la matrice.

Le tableau ci-dessous constitue le bilan de clôture de ces trois lignes sur le
candidat B. La matrice historique d'audit est conservée comme source ; ce bilan
ne reclasse pas L2 comme présent dans la consolidation tant que la PR n'est pas
acceptée et fusionnée. Aucun taux global du socle n'est recalculé.

| ID | Exigence réellement couverte | Résultat technique | Preuve |
| --- | --- | --- | --- |
| SEC-02 | Mutations publiques d'ingestion, remplacement et suppression refusées sans tenant, ou avec tenant contradictoire ; A ne modifie pas B | Critères satisfaits sur candidat | Test processus documentaire : vrais services et SQL deux tenants, données inchangées après refus, A reste utilisable ; tests unitaires prouvant aussi le refus avant construction des factories |
| SEC-04 | Grants courants réévalués par API et worker, y compris tâche en attente ; indisponibilité sans fallback ; CAS et audit durable | Critères satisfaits sur candidat | Tâche réelle en RabbitMQ révoquée avant worker, aucune sortie/résultat, DLQ ; autorité/audit indisponibles → refus ; deux processus d'administration → un changement/un conflit ; révocation attend une admission active ; migration checksum et rollback de grant/audit |
| SEC-05 | Identité OIDC vérifiée liée à un tenant autorisé, inconnu/conflit refusés et principal distinct du JWT local | Critères satisfaits pour l'IdP neutre de recette | Vrai Keycloak, émission JWT et lecture JWKS ; A exécute le workflow durable, B ne lit/démarre pas A ; claims étrangers/absents, expiration et falsification de signature refusés |

L'acceptation humaine du lot et de son mapping de recette reste distincte de la
qualification technique. Le mapping de recette explicite, contrôlé dans l'IdP,
est `organization: external-a → tenant-a, external-b → tenant-b`. Aucun claim
client n'est inféré comme autorité. Aucun IdP existant n'étant configuré, la
recette utilise un Keycloak éphémère dédié ; elle ne revendique pas un mapping de
production ni une intégration à une organisation réelle.

## Modifications et réutilisation

Les primitives S1 `ada39d0` d'autorité PostgreSQL sont reprises et adaptées aux
seuls grants user/API : admission partagée, révocation exclusive, CAS, absence
de cache positif et audit durable. API et worker utilisent l'identité canonique
L1 ; le worker compare toujours à l'intention persistée avant revalidation des
grants. Aucun code d'application métier ni pile omnicanale S1 n'est importé.

Le profil distribué exige un DSN d'autorité explicite ; une configuration incohérente
échoue au démarrage. Le Compose API/worker utilise ce profil par défaut. Migration
SQL additive explicite, incluse dans le package, sans provisionnement automatique
ni adoption de données legacy. Le mapping OIDC est une liste opérateur appliquée
après vérification du JWT ; le principal est séparé par issuer et subject.

La garde documentaire ferme le fallback legacy ; aucun moteur RAG, OCR, interface,
workflow métier, recherche, génération ou fournisseur supplémentaire n'est développé.
Les deux contenus documentaires de recette sont distincts, afin de ne pas prendre
la déduplication existante (200) pour un échec d'autorisation.

## Qualification vérifiée

[CI 43653731333](https://github.com/sowhatt/rkjo-ai-platform/actions/runs/43653731333),
les quatre jobs réussis au candidat `3780e4c4…`. Checkout synthétique de PR :
`59d719cfa340097bd1258624fde97f8f3f985aff` ; il ne s'agit pas d'une fusion L2 effectuée.

| Suite | Réussis | Échecs / erreurs / skips |
| --- | ---: | --- |
| Acceptation L2, sept scénarios nommés | 7 | 0 / 0 / 0 |
| Maintien L1 | 8 | 0 / 0 / 0 |
| Régressions Python hors L1/L2 | 1 395 | 0 / 0 / 0 |
| Total Python | 1 410 | 0 / 0 / 0 |

Les trois suites vérifient les 55 versions installées contre le lock inchangé.
Installation du kernel et imports hors dépôt, présence de la migration SQL dans
le package : succès. Web : npm ci, lint, audit moderate, build, proxy-security :
succès. Aucun fichier web ni verrou de dépendances n'a changé.

Localement : sept scénarios L2 réussis et 1 403 tests de régression/maintien L1
réussis. Le venv local produit un warning de configuration pytest ; seule la CI
ci-dessus est présentée comme preuve des versions verrouillées.

Le test OIDC utilise un IdP réel ; les tests unitaires de configuration utilisent
des claims décodés simulés, explicitement distingués. Le fournisseur d'embeddings
est le déterministe déjà livré, suffisant pour tester l'autorisation des mutations.

## Preuves, publication et préservation

- Preuves brutes locales : `.git/l2-local-evidence/` dans le dépôt isolé durable,
  avec sources du plan/rapport/matrice, JUnit, chronologies, SQL, audit, empreintes
  des JWT, provenance, résumés CI et manifestes de hashes.
- Aucun JWT brut, log brut, dump SQL ou archive locale publié. La CI ne téléverse
  que trois résumés JSON filtrés contenant noms/statuts, versions, SHA et durées.
- Gitleaks 8.30.1 : zéro détection sur le commit L2 publié ; revue des fichiers :
  credentials synthétiques seulement. Les preuves brutes restent hors arbre Git.
- Les trois fichiers WIP du dépôt initial conservent exactement les empreintes
  de `l1/preserved-local-work.json`. Aucun reset, nettoyage ou écrasement du WIP.
- Services locaux de recette arrêtés après les contrôles ; volumes et preuves
  conservés. Aucun service partagé ou de production utilisé.

Artefacts CI filtrés :

| Nom | ID | SHA-256 d'archive GitHub |
| --- | --- | --- |
| l2-acceptance-summary | 14137436323 | 7926636c997c410b4ddf29e48224c8f45f61802a93c0b62c254a22d9daea8db0 |
| l1-acceptance-summary | 14137366404 | 176514b41adb91dcfc8e95a08554ffbea24a9584bfe846731606b4e21715012f |
| regression-summary | 14137161592 | 6e73a27a236a548693a6c977e54bd4d4dee789a5f1b80d7ee9ef4fc6bb7c2177 |

## Recette et limites restantes

Commandes exactes, configuration, matrice de grants, provenance et assertions :
[docs/security/L2_EXECUTION.md](../../.worktrees/l2-20261115/docs/security/L2_EXECUTION.md).
La CI exécute les commandes de `.github/workflows/platform-consolidation.yml` au
SHA du candidat ; ses summaries vérifient l'exécution effective des noms attendus.

La révocation agit avant admission et n'annule pas un effet déjà accepté. Une
requête refusée reste durable et finit en DLQ selon les retries existants ; aucune
annulation métier ni système général de remise en file n'est ajouté. Les résultats
d'une opération déjà admise peuvent être conservés, mais l'étape suivante repasse
par l'autorité avant effet. SQL/provisioning/configuration sont de confiance.

La migration refuse un historique S1 différent : aucune migration de production
n'est autorisée ni exécutée. RLS, capacité, HA, annulation en cours et revalidation
des flux longs restent hors périmètre. L'erreur intermittente de la première CI
post-fusion L1 est conservée comme limite de diagnostic, sans prétendre en avoir
corrigé la cause ; les campagnes suivantes passent.

Aucune fusion vers main, aucun déploiement, aucune fusion L2. RKJO Identity, PIN,
Face ID, Education, fonctionnalités RAG/voix et les autres lots ne sont pas engagés.


## Clôture de livraison L2 — 15 novembre 2026

La PR #16 a été vérifiée au HEAD exact `3780e4c4fdf6fa727141024456a0945eade8cddd`,
base consolidation, quatre checks verts, aucune revue/objection, un commit et
30 fichiers inchangés. Protections : aucune protection ni règle active retournée
par GitHub ; aucun contournement. Passage prêt pour revue puis fusion avec SHA
attendu imposé. Commit : `cf7c08dc7a824f747949496e0f5738240dabd649`.
Branche L2 et candidat conservés ; aucune fusion vers main ni déploiement.

CI post-fusion [43698419251](https://github.com/sowhatt/rkjo-ai-platform/actions/runs/43698419251) :
**première tentative réussie, aucune relance**, 7 L2 + 8 L1 + 1 395 régressions,
zéro échec/erreur/skip, 55 versions verrouillées exactes, web et packaging verts.
Les résumés portent le SHA fusionné comme candidat et checkout exécuté.

Le mapping et le secret client synthétiques L2 n'existent que dans les fixtures,
le Compose IdP explicitement sélectionné et le runner de recette. Le Dockerfile
applicatif ne copie ni tests ni scripts. Le runtime n'a aucun mapping OIDC par
défaut ; les variables issuer/audience/JWKS/claim/map doivent être administrées
explicitement. Cette vérification concerne les valeurs L2 et ne qualifie pas les
anciens credentials de développement du Compose comme secrets de production.

Les lignes SEC-02, SEC-04 et SEC-05 de la matrice sont désormais TERMINÉ/A au
SHA fusionné, avec leurs preuves. Les autres lignes ont été préservées à l'octet.
Les sections précédentes conservent la chronologie de qualification du candidat ;
leur statut non fusionné est remplacé par la présente clôture. L'acceptation du
mapping synthétique n'autorise aucun mapping de production.
