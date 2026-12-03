# Banc de classement BGE-M3 et Qwen

Le corpus fictif `corpus.json` isole le classement : passages prédécoupés et annotations, Qdrant en mémoire, sans modification du catalogue ni de l'index applicatif.

## Nouvelle série

Avec les dépendances du projet, BGE-M3 en cache et le tunnel Qwen opérationnel, depuis la racine :

```bash
.venv/bin/python experiments/reranking/run.py
.venv/bin/python experiments/reranking/baseline.py
.venv/bin/python experiments/reranking/summarize.py
```

`run.py` importe les implémentations courantes de reformulation et reranking, soit V5 et V3 lors de la revue. Le manifeste des sorties fait foi. Les réponses sont mises en cache par empreinte de l'entrée ; les sorties sont dans `results/`, ignoré par Git. Conserver les sorties d'une série avant d'en lancer une nouvelle.

`baseline.py` mesure le contrôle avec dédoublonnage exact. `prepare.py` permet de recréer le corpus déterministe si nécessaire ; il n'est pas requis pour utiliser le corpus versionné. `summarize.py` écrit un nouveau `RESULTATS.md` dans ce répertoire.

## Mesures archivées

Les mesures du 24 novembre 2026 (reformulation V4, reranker V2) ont motivé le réglage à 30 candidats ; leur résumé est dans les [sources](../../wiki/Sources.md#décisions-issues-des-mesures-passées). Elles ne mesurent pas les prompts multilingues actuels, et ce petit corpus adversarial ne démontre pas une fiabilité générale.
