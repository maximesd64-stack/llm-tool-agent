# toolagent — Un agent IA à outils, construit de zéro

![CI](https://github.com/maximesd64-stack/llm-tool-agent/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

`toolagent` est un agent LLM qui résout une tâche en plusieurs étapes en appelant des outils : lecture de fichiers, requêtes SQL, calculs exacts, écriture de rapports. Il fonctionne avec **Claude**, via l'API Messages.

La boucle de l'agent est **écrite à la main**, sans framework. Le but est de montrer et de contrôler chaque mécanisme : schémas d'outils typés, validation des entrées, bac à sable, validation humaine avant toute écriture, budget d'étapes, gestion des erreurs et traces.

## Démonstration (sans clé API)

```bash
pip install -e ".[dev]"
toolagent demo
```

```text
Task: Quel est le chiffre d'affaires de mars 2026, et l'objectif mensuel est-il atteint ?
(offline replay: scripted model, real tools)

[step 1] Je regarde d'abord les notes et la structure de la base.
  → read_file({"path": "notes.md"})
  → describe_database({})
  ← read_file: # Notes de l'équipe commerciale ⏎ ⏎ - Objectif du trimestre : 50 000 € …
  ← describe_database: -- 120 rows ⏎ CREATE TABLE customers (…
  → sql_query({"query": "SELECT ROUND(SUM(o.quantity * p.price), 2) AS revenue FROM orders o JOIN …"})
  ← sql_query: revenue ⏎ 47326.0
  → calculator({"expression": "round((47326.0 - 50000) / 50000 * 100, 1)"})
  ← calculator: -5.3

Le chiffre d'affaires de mars 2026 est de 47326.0 € (…). L'objectif est de 50 000 € par mois
(notes.md) : l'écart est de -5.3 %, l'objectif n'est donc pas atteint.
status=completed  steps=4  tool calls=4  tokens in/out=400/80
```

Dans `demo`, les réponses du modèle sont **pré-écrites** (`ScriptedClient`) : on voit la boucle tourner sans clé API ni coût. En revanche, les **outils sont réels** : la requête SQL et le calcul s'exécutent sur la vraie base de démonstration.

## Avec Claude

Connectez-vous à la Claude Console avec `ant auth login`, ou définissez `ANTHROPIC_API_KEY`. Ensuite :

```bash
toolagent init-demo
toolagent run --db demo/shop.db --workspace demo/workspace \
  "Quelle catégorie de produits rapporte le plus ? Donne sa part du chiffre d'affaires en %."
```

D'autres tâches à essayer sont dans [`examples/tasks.md`](examples/tasks.md). Chaque exécution écrit une trace dans `traces/run.jsonl`.

## Architecture

```mermaid
flowchart TD
    T[Tâche] --> M[Claude]
    M -->|stop_reason = tool_use| V{Validation<br/>Pydantic}
    V -->|entrée invalide| R[tool_result<br/>is_error]
    V --> A{Écriture ?}
    A -->|oui| H[Validation humaine]
    H -->|refus| R
    A -->|non| X[Exécution en bac à sable]
    H -->|accord| X
    X --> R
    R -->|un seul message<br/>pour tous les résultats| M
    M -->|end_turn| F[Réponse finale]
    M -->|budget d'étapes atteint| S[Arrêt]
```

| Module | Rôle |
|---|---|
| `agent.py` | Boucle de l'agent : étapes, approbations, exécution parallèle, arrêts |
| `tools/base.py` | Décorateur `@tool` : schéma JSON généré depuis la signature et la docstring, validation |
| `tools/calculator.py` | Calculatrice sûre fondée sur l'AST (jamais `eval`) |
| `tools/files.py` | Fichiers confinés à un dossier de travail |
| `tools/sql.py` | SQLite en lecture seule, avec trois protections |
| `llm.py` | Client Claude et client scripté pour les tests |
| `tracing.py` | Traces JSON Lines |

## Ce que le projet démontre

**1. Des outils typés à partir de simples fonctions**

```python
@registry.tool()
def sql_query(query: str) -> str:
    """Run one read-only SQLite SELECT query and return at most 50 rows.

    Args:
        query: A single SQLite SELECT statement.
    """
```

Le schéma JSON envoyé au modèle est généré automatiquement, en mode `strict` (l'API garantit des entrées conformes). Le même modèle Pydantic revalide chaque appel avant l'exécution. `toolagent tools` affiche les définitions envoyées.

**2. La sécurité en profondeur**

| Risque | Protection | Test |
|---|---|---|
| Injection de code dans un calcul | Évaluation d'un AST restreint, exposants bornés | `test_calculator_rejects_dangerous_or_invalid_input` |
| Lecture hors du dossier (`../`, chemin absolu, lien symbolique) | Résolution du chemin puis vérification d'appartenance | `test_workspace_blocks_escapes` |
| Modification de la base | Ouverture `mode=ro`, *authorizer* SQLite, liste blanche d'actions | `test_sql_refuses_writes` |
| Requête infinie | *Progress handler* qui interrompt la requête | `test_sql_aborts_runaway_queries` |
| Action à effet de bord | Validation humaine, refusée par défaut | `test_writes_need_approval` |
| Agent qui tourne en rond | Budget d'étapes (`--max-steps`) | `test_step_budget_stops_a_looping_model` |

**3. Une boucle robuste**

- Les erreurs d'outil (outil inconnu, entrée invalide, SQL refusé) sont **renvoyées au modèle** avec `is_error`, pour qu'il corrige son appel. Elles ne font pas planter l'agent.
- Quand le modèle demande **plusieurs outils à la fois**, ils s'exécutent en parallèle et tous les résultats repartent dans **un seul message**.
- Le cas des arrêts `refusal` et `max_tokens` est géré. Côté API, un repli serveur (`fallbacks: "default"`) relance automatiquement la requête sur un autre modèle si le modèle principal refuse pour des raisons de politique.
- L'historique est renvoyé **tel quel**, blocs de réflexion compris, comme l'API l'exige.
- Les outils sont triés par nom pour que le début de la requête reste identique d'un appel à l'autre, ce qui permet la mise en cache.

**4. Testable sans réseau**

Les tests utilisent le `ScriptedClient` : on écrit les réponses du modèle, puis on vérifie ce que l'agent renvoie à l'API (identifiants `tool_use_id`, erreurs, approbations, traces). Aucun test n'appelle l'API.

## Options de `toolagent run`

| Option | Défaut | Description |
|---|---|---|
| `--db` | aucune | Base SQLite accessible en lecture seule |
| `--workspace` | aucun | Dossier accessible aux outils de fichiers |
| `--model` | `claude-opus-5-5` | Modèle Claude |
| `--effort` | `medium` | Effort de raisonnement (`low` à `xhigh`) |
| `--max-steps` | `12` | Nombre maximal d'appels au modèle |
| `--yes` | non | Approuve toutes les écritures sans demander |
| `--trace` | `traces/run.jsonl` | Fichier de trace |

## Choix techniques

- **Pourquoi une boucle maison ?** Le SDK Anthropic propose un *tool runner*, et Anthropic propose aussi des agents hébergés (Managed Agents). Écrire la boucle permet d'insérer la validation humaine et les traces exactement où il faut, et de comprendre ce que font ces outils.
- **Refus par défaut.** Sans fonction d'approbation, toute écriture est refusée. Une action à effet de bord doit être autorisée explicitement.
- **Trois protections pour le SQL.** Chacune suffirait seule dans la plupart des cas. Ensemble, une erreur dans l'une ne suffit pas à modifier la base.

## Limites et pistes

- L'historique grossit à chaque étape. Pour de longues tâches, il faudrait la compaction de contexte ou un résumé intermédiaire.
- Pistes : outil de recherche web, mémoire entre sessions, interface web avec affichage des étapes en streaming, jeu d'évaluation de tâches avec notation automatique.

## Tests

```bash
pytest          # 42 tests (celui des liens symboliques est ignoré sous Windows)
ruff check .
```

## Licence

MIT. La base de démonstration décrit une boutique fictive.
