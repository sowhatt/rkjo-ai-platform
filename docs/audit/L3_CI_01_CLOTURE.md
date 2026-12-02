# L3-CI-01 — fermé le 18 novembre 2026

PR #18 fusionnée dans `feat/platform-consolidation-20261109` au SHA
`ab3158535626682c2be9991cf37b4b74e4ffb069`, candidat
`1971e5a054c1292eeb545b712332c276d9903d74`. Aucun contournement, aucune objection
de revue ; branche conservée. Pas de fusion vers main ni déploiement.

* [CI pré-fusion 44403662575](https://github.com/sowhatt/rkjo-ai-platform/actions/runs/44403662575) :
  checkout synthétique `462674ff70d173cefeeda12e569dee3e5cb1022b` associé au candidat.
* [CI post-fusion 44404113969](https://github.com/sowhatt/rkjo-ai-platform/actions/runs/44404113969) :
  candidat et checkout réel `ab3158535626682c2be9991cf37b4b74e4ffb069`.
* Les deux campagnes complètes passent dès leur première tentative : 1 448
  régressions, 8 L1, 7 L2, zéro échec/erreur/skip, 55 versions verrouillées ;
  packaging et web (audit inclus) verts.
* Le merge réel et son candidat ont l'arbre identique
  `d3d660a2dcc24697b9c4979fb8376b201aab90b9` ; parents du merge : ce4de07 et 1971e5a.

La reproduction AMQP (1/10 avant, 10/10 après contrôle du listener) n'est pas
recommencée. Les 399 fichiers de preuves sont vérifiés intacts. f7386c7 est
l'enfant documentaire de d2521db, intégré en fast-forward ; 1971e5a ajoute le
constat picomatch. Le code applicatif/recette AMQP est inchangé depuis cfa13a0.

L'avis picomatch a été officiellement retiré le 18 novembre ; installation
reproductible et audit complet verts avec package.json/lock inchangés. Aucune
version corrigée inventée, aucune exception de risque. Chaînes et exposition
bornées dans [L3_CI_01_PICOMATCH.md](L3_CI_01_PICOMATCH.md).
Les premières erreurs CI restent conservées ; la cause historique non capturée
n'est pas attribuée rétroactivement avec certitude à la reproduction.

Les sept fonctionnalités L3 restent closes dans leur périmètre borné. Les quatre
appels Ollama sont une preuve locale antérieure, distincte de ces CI ; aucune
validation générale du RAG n'en est déduite. Le prérequis de livraison est levé :
L4 — outils sensibles et transports MCP peut commencer, sans autre lot.
