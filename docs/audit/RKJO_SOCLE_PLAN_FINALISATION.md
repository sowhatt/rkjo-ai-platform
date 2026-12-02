# Finalisation du socle RKJO — cible proposée V2-C1

Référence : `feat/platform-consolidation-20261109`, `377e0d02221927ac14ebfad48e85a8a873d17210`. Voir [l’état réel](RKJO_SOCLE_ETAT_REEL.md) et [la matrice de clôture](RKJO_SOCLE_MATRICE_CLOTURE.csv). Le présent document est une stratégie ; aucun des travaux ci-dessous n’a été implémenté par l’audit.

**UN SEUL LOT D’IMPLÉMENTATION ACTIF.** File recommandée : L1 → L2 → L3 → L4 → L5 → L6 → L7 → L8 → L9 → L10 → L11 → L12 → L13. Un lot suivant commence après acceptation du précédent. Une dépendance externe peut justifier un report uniquement avec un dossier de blocage précisant l’ID, la preuve manquante, le responsable à désigner, le moyen de débloquer et l’impact sur la version. L’élément reporté reste partiel/non vérifié et dans le dénominateur tant qu’une décision explicite n’en change pas le périmètre.

La cible contient les 74 fonctionnalités du CSV, à profondeur limitée : API/backend et bibliothèques génériques, un fournisseur LLM choisi pour la recette réelle, un canal omnicanal pilote, documents/PDF/OCR, voix conversationnelle authentifiée, images et tableaux citables, audio documentaire et vidéo **différée minimale**. Sont exclus : interfaces métier, connexion pédagogique, orchestration de cours, fonctions juridiques, réunion collaborative, messagerie métier, GraphRAG, recherche vectorielle image-native, montage vidéo, synchronisation labiale et multimodal temps réel généralisé. Aucun de ces exclus ne devient une dépendance de release du socle.

Les propositions de seuil de recette sont des **critères d’acceptation**, pas un calendrier ni une promesse d’effort. Les différences entre branches, les gardes d’autorisation et les accès fournisseurs empêchent une estimation globale défendable à ce stade.

## Règles communes de clôture

- Au début du lot, figer SHA de base, IDs concernés, changements nécessaires, tests de non-régression et résultat attendu. Une nouvelle idée va au backlog. Toute modification du lot indique sa nécessité et son effet sur la recette avant d’être adoptée.
- Réutiliser le code existant fonctionnel et reprendre les patches génériques de B après lecture. Ne jamais fusionner une branche métier en bloc pour acquérir un correctif socle. Conserver la provenance des reprises et tester le contrat obtenu.
- Pour une bibliothèque, une recette par son API Python peut suffire. Pour une entrée HTTP/worker, la recette utilise les factories et commandes réellement livrées, sans les remplacer par un assemblage plus complet propre au test. Les doubles des fournisseurs externes restent légitimes pour erreurs et contrats, mais leur nature doit être publiée.
- Tout lot qui a besoin d’un service met à jour sa configuration d’exécution immédiatement. `OPS-01` n’est pas un prétexte pour reporter le câblage à L13 ; L13 vérifie la cohérence de l’installation finale.
- Preuves communes : SHA exact, diff/provenance, commande reproductible, versions et configuration sans secrets, résultats JUnit avec échecs/skips visibles, données de recette synthétiques, traces et états persistés correspondant aux assertions. Le nombre de tests ne remplace pas les assertions métier techniques du lot.
- Le dossier de sortie explique ce qui est terminé et ce qui reste hors périmètre. L’acceptation est un acte explicite du responsable de version à désigner ; une CI verte seule ne l’effectue pas. L’audit ne désigne pas une personne fictive.
- Aucune fusion ni mise en production automatique à l’issue d’un lot. Les preuves de production sont des lignes séparées. Les essais de restauration S1.6 déjà préparés conservent leurs conditions d’exclusivité et de revue ; le présent plan n’en autorise pas l’exécution.

## L1 — parcours workflow neutre de bout en bout

**Résultat :** un appelant authentifié crée un workflow à deux étapes `platform_task`, le démarre par capacité et obtient un résultat durable via la configuration livrée. L’exemple `echo`/normalisation est technique, sans domaine métier ni fournisseur externe.

**IDs à fermer :** `AGT-03`, `MIS-02`, `WF-04`, `WF-07`, `SEC-03`. Maintenir `WF-01/02/03/05/06`, `MSG-01/02`. Traiter seulement le câblage de configuration nécessaire à ce parcours dans `OPS-01` ; ne pas déclarer toute l’installation finale terminée.

**Réutiliser :** moteur, repositories et création insert-only de A ; UoW PostgreSQL, inbox/outbox, publisher et consumer existants ; `PlatformWorkerAgent`/catalogue ; correctifs `df46bf2`, `a117602`, `6085120`, `a8c8e8e`, `80556e3`, `c59b87c`, `a33a4e5`, `b947a11` de `feat/education-integrated-core`. Lire `55681df`/`ada39d0` S1 pour identité canonique et validation worker, sans importer toute la pile omnicanale.

**Changements strictement nécessaires :** registre partagé et identité d’instance ; création serveur des champs d’autorité ; premier dispatch sous verrou/UoW avec intention outbox et cible résolue ; publication du résultat et démarrage des services manquants ; vérification du message et du résultat contre le workflow, son tenant, l’étape et l’agent autorisé. Traduire agent absent et conflits en erreurs contrôlées, sans état orphelin. Faire un choix explicite de persistance de propriétaire compatible avec insert-only et la migration legacy. Les métadonnées non fiables du broker ne sont pas une autorité.

**Dépendances :** PostgreSQL/pgvector et RabbitMQ dédiés de test ; authentification locale JWT de A ; sources B lisibles. La révocation dynamique complète reste `SEC-04`/L2 : L1 doit toutefois imposer l’identité et les autorisations du workflow aux frontières du parcours. Pas besoin d’IdP externe, de RAG ni d’un LLM pour cette preuve.

**Recette exacte :**

1. Démarrer API, worker, consommateur de résultats et publisher outbox en processus distincts à partir des commandes/configurations livrées. Utiliser un projet de test isolé, ports/vhost/base dédiés et données synthétiques ; aucune infrastructure de développement partagée. L’API n’emploie pas `dependency_overrides` pour le registre, le moteur ou le dispatcher.
2. Émettre des JWT locaux pour opérateur A, opérateur B et viewer A. Créer sous A un workflow de deux étapes génériques, dont la première est adressée par `capability_name=platform_task`. Les champs tenant/subject/rôle/mission/trace d’autorité sont fixés par le serveur. Le worker partage le catalogue réel avec l’API et le consumer.
3. Attendre `COMPLETED` dans une borne de test explicite, puis vérifier deux sorties persistées, la transmission de la première à la seconde, les mêmes identifiants canoniques et aucune intention non traitée. Le polling public doit refléter l’état ; les assertions SQL contrôlent les sorties qui ne sont pas exposées par le contrat HTTP actuel. Ne pas créer un nouvel écran ou une nouvelle API de résultats pour satisfaire ce contrôle.
4. Redémarrer API/worker/consumer/publisher puis relire la même exécution. La donnée et l’état sont conservés. Aucune création répétée avec le même ID n’écrase l’objet : conserver le refus insert-only documenté.
5. Deux clients simultanés démarrent la même exécution sous barrière de synchronisation. Exiger exactement une intention initiale durable ; le second appel reçoit le conflit documenté. Aucun chemin ne publie directement au broker avant commit.
6. Agent absent ou indisponible : erreur HTTP maîtrisée, exécution restée démarrable et aucune outbox fantôme. Rétablir le worker puis réussir. En cas d’échec de transaction après préparation de l’intention, aucune transition ni intention partielle ne subsiste.
7. Tuer uniquement le processus de recette après commit outbox et avant publication, puis le redémarrer. Le message finit traité. Rejouer le même résultat et simuler l’ACK perdu après commit de résultat : une seule progression durable et une seule intention suivante. Le worker peut recevoir plusieurs fois un message ; ne pas présenter cet essai `echo` sans effet externe comme une garantie générale d’effet exactement une fois.
8. Anonyme → 401 ; viewer en mutation → 403 ; B ne lit/démarre pas A ; historique sans propriétaire refusé ; tenant/subject/rôle/policy forgés en corps, métadonnées ou message → aucun appel agent autorisé ni mutation de résultat. Un résultat avec autre tenant/étape/agent/source autorisée incorrecte est refusé ou quarantainé, sans modifier l’exécution légitime. Un résultat légitime reste traitable après le message forgé.
9. Vérifier les deux modes de routage nom/capacité, les retries légitimes et la file de retour canonique. Le guard S1 original refuse `reply_queue` non nul : adapter son contrat explicitement, ne pas enlever les contrôles pour faire passer le test.
10. Exécuter les tests ciblés des cinq IDs puis la campagne de consolidation sur services éphémères. Les tests critiques de cette recette doivent être exécutés, jamais seulement collectés ou skipped. Conserver la qualification de packaging et les autres suites requises par les fichiers modifiés.

**Preuves à conserver :** manifestes des quatre processus, SHA et provenance des reprises, JUnit, chronologie HTTP/message/SQL, intention initiale unique sous concurrence, traces des points de panne, résultats des attaques négatives, hashes des modifications locales préservées.

**Sortie :** toutes les assertions ci-dessus satisfaites ; pas de remplacement des factories dans la recette principale ; aucune régression de tenant/insert-only ; documentation de démarrage et compatibilité des repositories mise à jour ; acceptation explicite. Le lot peut être clos sans LLM, navigateur ou application métier.

**Hors périmètre :** révocation dynamique distribuée complète, RLS de production, effet fournisseur exactement une fois, Harness, voix, RAG, outils MCP supplémentaires, UI et déploiement. Ces sujets gardent leurs IDs dans la file suivante.

## L2 — frontières d’autorisation restantes

**Résultat / IDs :** fermer `SEC-02`, `SEC-04`, `SEC-05` : aucune mutation documentaire sans tenant, autorisations réévaluées sur tâches en attente, identité OIDC correctement liée.

**Réutiliser / changements :** helpers d’identité, guards S1, `PostgreSQLSecurityAuthority`, migrations et tests S1.5. Activer explicitement l’autorité dans les compositions concernées ; fermer le fallback legacy de mutation ; mapper tenant OIDC depuis une source de confiance. Conserver le caractère opt-in des environnements locaux uniquement s’il ne permet pas de lancer silencieusement le profil sécurisé sans garde.

**Dépendances :** contrats L1 ; source S1 ; configuration IdP/claims de recette pour `SEC-05`. Un IdP indisponible donne un blocage externe documenté de cet ID, pas un mapping inventé ni un succès simulé.

**Recette :** deux tenants et deux processus API/worker, jetons valides/expirés, tenant absent/inconnu/forgé ; refus avant services d’ingestion/remplacement/suppression ; requête légitime A intacte. Mettre une tâche en file, révoquer avant son admission, vérifier zéro effet. Autorité indisponible → refus/503, pas fallback. JWT OIDC du tenant configuré réussit, claim étranger échoue. Vérifier changement concurrent de grant et audit durable.

**Preuves / sortie :** SQL/JUnit multi-processus, JWT expurgés ou empreintes, matrice de grants et migration, refus sans effets ; trois IDs acceptés ou blocage externe explicite conservé. **Exclus :** auth métier, écran de login, annulation d’un effet déjà accepté, migration d’un environnement de production.

## L3 — contexte mémoire, LLM et RAG gouvernés

**Résultat / IDs :** `KRN-02`, `MEM-03`, `LLM-01/02/03/04`, `RAG-07` : une question neutre emprunte contexte durable et gateway choisi, avec tenant/politique/budget cohérents et citations évaluées.

**Réutiliser / changements :** `ContextEngine`, `PostgresMemoryStore`, `AgentContextRuntime`, les adaptateurs OpenAI/Ollama et `LLMAnswerGenerator` de la branche LLM, composition S1. Remplacer le seul appel direct RAG contournant la gouvernance, rapprocher les signatures et reprendre les tests LLM manquants. Définir clairement plafonds préappel et contrôle d’usage après réponse.

**Dépendances :** L1/L2, accès au fournisseur retenu. Un seul fournisseur réel est obligatoire pour cette cible ; l’autre conserve son contrat d’adaptateur et ses tests explicites. L’absence d’accès réel ne transforme pas un mock en preuve.

**Recette :** mémoire A persistée puis worker redémarré, question documentaire A ; contexte borné, mêmes IDs jusqu’au fournisseur, jamais mémoire B. Mode local-only bloque le client distant avant appel. Budget épuisé empêche l’appel supplémentaire ; timeout/erreur ne produit pas une réponse réussie. Corpus neutre figé avec réponses, sources attendues et cas sans réponse ; seuils hit/MRR/fidélité fixés avant run, résultats réels conservés. Un appel fournisseur réel avec modèle/configuration/usage, sans secret dans les logs.

**Preuves / sortie :** traces de clients et contextes expurgées, mesures de corpus, tests de refus, recette de factory sans override du gateway ; chaque ID déclaré selon sa preuve. **Exclus :** nouveaux modèles, benchmark général de fournisseurs, tuteur métier, GraphRAG.

## L4 — outils sensibles et transports MCP

**Résultat / IDs :** `TLS-02/04/06` : autorisation durable d’outil sensible et connexion MCP utilisable sur les transports retenus.

**Réutiliser / changements :** `ToolInvoker.invoke_authorized`, policies/bindings, approbation existante, façade entrante et transport stdio corrigé de A. Ajouter uniquement le store/contrat de décision manquant et l’adaptateur serveur d’entrée ; qualifier/corriger le transport HTTP contre un vrai serveur compatible. Borner accord par arguments, mission et règle de consommation/expiration explicitement choisie.

**Dépendances :** L1/L2, identité canonique, accès à serveur MCP de test contrôlé. **Recette :** demande persistée, redémarrage, décideur autorisé puis appel ; payload modifié/tenant B/rejeu interdit refusés avant handler. Client MCP réel → handshake/list/call, refus sans credential et capacité interdite. Tester timeout, erreur, ID de réponse invalide et transport HTTP réel ; garder tests stdio réels.

**Preuves / sortie :** compteur d’effets local durable, décision/audit/arguments hashés, transcript protocole expurgé, aucun bypass entrant vers `handle` avec contexte forgé. **Exclus :** catalogue universel d’outils, nouveau métier, SSE/subscriptions MCP si non retenus dans le contrat du lot.

## L5 — Harness durable raccordé et reprise d’effet

**Résultat / IDs :** `HAR-03/04` : mission reprenable par son point d’utilisation et effets traités avec une sémantique explicite.

**Réutiliser / changements :** `AgentHarness`, checkpoints SQL, retry/suspend/cancel, composition L3, journal d’effets ou modèle « incertain » existant de l’omnicanal. Raccorder l’exécuteur ; associer clé d’idempotence et résultat vérifiable aux effets, sans reconstruire le moteur workflow.

**Dépendances :** L1/L3 ; L4 pour un effet exigeant approbation. **Recette :** trois itérations neutres ; kill avant effet, après effet avant checkpoint, après checkpoint. Un effet local durable à clé idempotente sert d’oracle. Reprise reproduit le résultat attendu sans doublon ; fournisseur non idempotent → état incertain visible et aucune répétition automatique. Tester refus autre tenant, suspension/reprise, annulation et borne d’itérations.

**Preuves / sortie :** chronologie des processus, SQL checkpoints/effets, clés/versions, tests kill réels ; limites documentées. **Exclus :** garantie exactly-once universelle, PRA cluster, nouvel agent autonome métier.

## L6 — parcours omnicanal pilote complet

**Résultat / IDs :** `OMN-05/06/07` : message fournisseur autorisé → agent générique → réponse contrôlée → accusé.

**Réutiliser / changements :** ingress/exécution/livraison S1, inbox/outbox A, ownership fencing, état incertain, window policy, adaptateur WhatsApp et monitoring existants. Rapprocher messages/schémas A/S1 puis monter seulement les endpoints et workers nécessaires. Choisir un compte pilote de test et la source du consentement ; pas d’ouverture de canal implicite.

**Dépendances :** L1/L2/L3/L4 selon les outils autorisés ; compte fournisseur de recette autorisé pour `OMN-06`. **Recette :** vraie requête signée sur l’API livrée, tenant du compte configuré, doublon idempotent ; agent répond, livraison au destinataire lié, accusé réconcilié. Takeover/révocation avant envoi empêche la réponse obsolète. Timeout après acceptation passe en incertain sans renvoi aveugle. Rejouer comptes croisés et callback forgé. La preuve locale multi-processus S1 reste distincte d’un aller-retour fournisseur réel.

**Preuves / sortie :** IDs fournisseur anonymisés, audit consentement/ownership, SQL et traces entrée→sortie ; un canal accepté, autres canaux explicitement non qualifiés. **Exclus :** Whatzabi, CRM, campagnes, ajout d’une interface opérateur métier, multiplication des canaux.

## L7 — artefacts durables et cycle de version OCR

**Résultat / IDs :** `MM-02`, `RAG-06` : les preuves OCR et leurs octets/provenances survivent à un redémarrage et au cycle v1→v2→restauration.

**Réutiliser / changements :** modèles `Artifact`/relations, stores de jobs, OCR et versioning textuel. Le graphe reste en mémoire dans A et S1 : créer le store/resolver effectivement manquant et raccorder publication/snapshots. Ne pas inférer un stockage d’assets du nom du commit S1.

**Dépendances :** L2, `RAG-04/05`. **Recette :** document neutre tenant A, remplacement OCR, crash/rollback pendant publication, restauration v1 ; mêmes preuves/page/asset et version historique intacte. Accès B et URL/chemin externe arbitraire refusés ; suppression/rétention cohérentes et vérifiables.

**Preuves / sortie :** hashes d’octets, versions/chunks/relations SQL, tests restart et accès négatifs, procédure de stockage local ou objet choisi. **Exclus :** écran documentaire, corpus métier, VLM et vidéo.

## L8 — voix connectée et interruption réelle

**Résultat / IDs :** `VOI-01/06/07/08` : une session authentifiée reçoit l’audio, répond et interrompt réellement la lecture sans fuite de session.

**Réutiliser / changements :** modèles/session, STT/TTS, `VoiceRuntime`, orchestrateur, codec et sinks. Monter l’entrée avec identité serveur ; rendre traitement et réception concurrents, borner buffers, supprimer les anciens chunks et fermer les tâches. Définir le contrat de lecture client minimal pour l’acquittement d’interruption.

**Dépendances :** L2/L3 ; clients STT/TTS de recette. **Recette :** client WebSocket réel avec audio neutre → transcription → agent → audio jouable. Refus anonyme/tenant/session forgé. Pendant une sortie longue, injecter parole et vérifier sur le client qu’aucun chunk de l’ancienne génération n’est joué après acquittement. Déconnecter pendant STT/TTS/envoi, injecter timeout et échec sender ; aucune tâche/queue/session pendante. Publier latences mesurées et borne choisie, sans inventer une garantie avant mesure.

**Preuves / sortie :** flux horodaté et audio synthétique de recette, IDs de générations, comptage ressources avant/après, JUnit réseau et preuve fournisseur ; la seule présence de `audio.interrupted` ne suffit pas. **Exclus :** écran pédagogique, téléphonie/PSTN, reconnaissance vocale métier, vidéo temps réel.

## L9 — preuve visuelle issue d’une image

**Résultat / IDs :** `MM-05` : analyser une image autorisée et restituer une citation traçable.

**Réutiliser / changements :** `VisualEvidenceExtractor`, resolver L7, gateway L3, publisher et citations RAG. Ajouter un adaptateur VLM choisi et un orchestrateur autorisé ; préserver les validations de provenance existantes et assainir avant embeddings.

**Dépendances :** L3/L7 ; accès au VLM. **Recette :** image neutre connue, chemin réel asset→analyse→publication→recherche ; tenant B, provenance altérée, résultat vide et quota dépassé refusés sans écriture partielle. Source et région sont récupérables et correspondent à l’image. **Preuves / sortie :** hashes/regions, sorties attendues, qualité/limites documentées et au moins une analyse fournisseur réelle. **Exclus :** index vectoriel natif d’images, génération d’images, tableaux structurés.

## L10 — extraction de tableaux fiable

**Résultat / IDs :** `MM-06` : cellules/en-têtes/unités restitués sans invention avec citation de la zone.

**Réutiliser / changements :** chaîne L9, EvidenceKind.TABLE et provenance ; ajouter le contrat structuré/correcteur minimal, jamais compter une description libre comme tableau exact. **Dépendances :** L9. **Recette :** corpus figé de tableaux numériques et texte, cellules vides/fusionnées, unités et cas illisible ; comparaison cellule par cellule et abstention explicite. Valeur de réponse reliée à sa cellule et zone source. **Preuves / sortie :** métriques et erreurs par cas, seuils fixés avant run, aucun chiffre inventé dans les cas bloquants. **Exclus :** éditeur de tableur, analyse financière métier, nouveaux formats à la volée.

## L11 — audio documentaire asynchrone

**Résultat / IDs :** `MM-07` : audio stocké → job durable → segments transcrits → citations temporelles.

**Réutiliser / changements :** store L7, admission/jobs/notifications, adaptateur STT existant ; ajouter uniquement le worker générique et les liens segment/index. **Dépendances :** L5/L7 et STT qualifié. **Recette :** fichier neutre avec phrases à temps connus, statut durable puis recherche/citation, redémarrage au milieu du job et redelivery, aucun doublon ; accès B refusé, fichier trop long refusé avant traitement. **Preuves / sortie :** segments/temps attendus, hashes, états job et effet, résultat après restart. **Exclus :** compte rendu Meeting, diarisation parfaite, transcription live supplémentaire.

## L12 — vidéo documentaire minimale

**Résultat / IDs :** `MM-08` : fichier vidéo → audio et images clés → segments/provenance temporelle → réponse citée.

**Réutiliser / changements :** jobs, assets et audio L11, analyse image L9. Ajouter décodage et échantillonnage bornés avec sélection/version explicites. **Dépendances :** L7/L9/L11 ; décodeur configuré. **Recette :** clip synthétique court à scènes et phrases connues ; timestamps de citations vérifiés, format invalide/ressource excessive refusés, job repris après crash sans duplication. **Preuves / sortie :** fichier source hashé, manifeste d’images/segments, traces de quotas, résultats de recherche et restart. **Exclus :** direct vidéo, montage, avatars, reconnaissance d’identités et usages métier. Cette fonction est absente aujourd’hui : une décision de la différer doit conserver visible le changement de périmètre.

## L13 — installation finale et qualification de production séparée

**Résultat / IDs :** terminer `OPS-01`, `OBS-02`, puis statuer distinctement sur `PRD-01/02/03/04/05`. Ne pas rouvrir les contrats bibliothèques déjà acceptés au seul motif d’un PRA encore non vérifié.

**Réutiliser / changements :** CI consolidation, dépendances verrouillées, health/monitoring omnicanal et **WIP S1.6** : métriques durables, règles Prometheus, pinning, protocoles/fixtures de restauration. Rapprocher `owner_tenant_id` et tables S1 avec le modèle retenu ; ne pas écraser ce travail local ni le déclarer validé parce que 814 tests de préparation passent.

**Dépendances :** profils d’exécution des lots précédents ; seuils/SLO et accès opérationnels explicitement définis ; autorisation propre aux essais destructifs de restauration, après revue concrète des ressources. **Recette :** installation vide avec composants réellement activés, profils secrets distincts, utilisateur non-root et rôles SQL limités, health/readiness et alerte reçue/acquittée ; trace de bout en bout sans secret ; charge bornée avec seuils annoncés ; sauvegarde/restauration isolée, invariants inbox/outbox/assets, RPO/RTO mesurés ; rollback code/migration sur artefacts digestés.

**Preuves / sortie :** manifestes/digests, SBOM ou inventaire de dépendances retenu, logs d’installation, runbooks exercés, campagnes charge/PRA avec limites, décision de qualification séparée du taux fonctionnel. Un manque d’autorisation ou d’environnement laisse la ligne `NON VÉRIFIÉ`, sans déclencher de test sur une base partagée. **Exclus :** déploiement automatique, SLA inventé, lancement des applications métier.

## Prompt d’exécution — L1 uniquement

```text
MISSION : fermer L1 du socle RKJO-AI — workflow neutre authentifié de bout en bout.

Lis les instructions applicables et ces trois fichiers :
- docs/audit/RKJO_SOCLE_ETAT_REEL.md
- docs/audit/RKJO_SOCLE_MATRICE_CLOTURE.csv
- docs/audit/RKJO_SOCLE_PLAN_FINALISATION.md

Travaille uniquement sur AGT-03, MIS-02, WF-04, WF-07 et SEC-03.
Maintiens les protections existantes WF-02/03/05/06 et MSG-01/02.
La référence auditée est feat/platform-consolidation-20261109,
SHA 377e0d02221927ac14ebfad48e85a8a873d17210. Vérifie les références
actuelles et leurs éventuels écarts avant de modifier quoi que ce soit.
Utilise une branche/copie de travail isolée issue de cette référence.
Préserve tous les WIP, notamment les trois fichiers modifiés dans le
répertoire MCP et les travaux S1.6 non commités du worktree S1.
Ne fusionne aucune branche, ne pousse ni ne déploie automatiquement.

Résultat attendu : l’API livrée crée sous identité authentifiée un workflow
générique à deux étapes, le démarre par capacité platform_task et obtient
COMPLETED avec deux sorties persistées après passage réel par PostgreSQL,
RabbitMQ, worker, consumer de résultats et publisher outbox. Aucun domaine
métier, navigateur, LLM ou fournisseur externe n’est nécessaire.

Réutilise le moteur, repositories insert-only, UoW/inbox/outbox, catalogue,
PlatformWorkerAgent et services existants. Examine les patches génériques
df46bf2, a117602, 6085120, a8c8e8e, 80556e3, c59b87c, a33a4e5 et b947a11
de feat/education-integrated-core. Reprends/adapte seulement le code socle
utile et ses tests, sans fusion globale ni routes Éducation.
Examine 55681df/ada39d0 de feat/rkjo-v2-s1-reference pour identité canonique
et garde worker. Leurs contrats owner_tenant_id/tenant_scope et reply_queue
diffèrent de la consolidation : documente la résolution, conserve les
gardes tenant HTTP et l’insert-only, sécurise aussi les résultats.

Changements autorisés : registre partagé et identité d’instance ; contexte
serveur protégeant tenant/subject/rôle/mission/trace/policy ; premier start
sous transaction et verrou avec intention outbox, cible de l’agent résolu ;
publisher de résultats ; validation message/résultat contre exécution et
étape persistées ; bootstrap des quatre processus ; tests et documentation
strictement nécessaires. Les cas agent absent, conflit et panne doivent
échouer proprement sans exécution RUNNING orpheline.

Critères d’acceptation obligatoires :
1. Recette principale sur services et processus réels avec factories livrées,
   sans dependency_overrides du moteur/registre/dispatcher ; deux étapes
   réussies, sorties SQL vérifiées et relecture après redémarrage.
2. Authentification obligatoire ; B, viewer en mutation, historique non lié
   et champs d’autorité forgés refusés sans effet. Messages et résultats
   falsifiés ne mutent pas l’exécution et ne bloquent pas le résultat légitime.
3. Deux starts simultanés produisent une seule intention initiale durable ;
   second appel en conflit documenté. Cible correcte par nom ET capacité.
4. Agent indisponible : erreur maîtrisée, état démarrable, aucune intention
   fantôme. Rollback d’une panne avant commit ne laisse aucun état partiel.
5. Crash après commit avant publication puis reprise aboutissent ; doublon
   et redelivery après perte ACK n’avancent qu’une fois le workflow et ne
   créent pas de seconde intention suivante. Ne revendique pas exactly-once
   pour un effet externe : le scénario reste un calcul neutre.
6. Retries et file de résultat canonique fonctionnent avec les gardes ;
   aucune suppression d’autorisation pour contourner le guard S1.
7. Les tests ciblés et la suite de consolidation requise passent sur une
   infrastructure éphémère exclusivement dédiée ; les tests critiques ne
   sont ni skipped ni remplacés par des doubles de persistance/broker.

N’utilise pas les DSN ou conteneurs applicatifs existants : certains tests
historiques nettoient des tables globalement. Crée des ressources dédiées
identifiées et ne supprime/arrête aucun service partagé. Ne lance pas les
scénarios destructifs S1.6 de restauration, hors de ce lot.

Hors périmètre : L2 et suivants, révocation distribuée complète, RLS prod,
nouveau gateway, RAG, Harness, voix, multimodal, omnicanal, GraphRAG, UI et
applications métier. Toute idée supplémentaire va dans le backlog.

Livre le diff borné et sa provenance, les commandes de reproduction,
SHA/configuration expurgée, JUnit, traces corrélées et preuves SQL des cas
concurrence/panne/refus. Mets à jour seulement les lignes réellement closes
de la matrice, avec nouveau SHA et preuves ; ne les ferme pas par simple
présence du correctif. Termine par le verdict L1 et ses limites. N’engage
pas L2 avant acceptation explicite de L1 ou report externe documenté.
```
