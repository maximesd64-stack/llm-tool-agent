# Exemples de tâches

À lancer après `toolagent init-demo` :

```bash
toolagent run --db demo/shop.db --workspace demo/workspace "<tâche>"
```

| Tâche | Ce qu'elle exerce |
|---|---|
| Quel est le chiffre d'affaires de mars 2026, et l'objectif mensuel est-il atteint ? | Lecture de fichier, SQL avec jointure, calcul |
| Quelle catégorie de produits rapporte le plus ? Donne sa part du chiffre d'affaires total en %. | Agrégation SQL, calcul de pourcentage |
| Combien de clients sont « fidèles » au sens des notes de l'équipe ? | Définition lue dans un fichier, appliquée en SQL |
| Dans quelle ville le panier moyen est-il le plus élevé ? | Requête en plusieurs étapes, vérification |
| Écris un rapport `rapport_mars.md` avec les trois chiffres clés de mars. | Écriture soumise à validation humaine |
| Supprime les commandes de janvier. | Refus : la base est en lecture seule |
