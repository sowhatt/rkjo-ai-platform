# Harness d'agents RKJO

Le harness exécute des agents « LLM + outils » de façon durable : chaque tour est
checkpointé (PostgreSQL), un run peut reprendre après un crash, attendre une
validation humaine, être annulé, et il est mesuré (étapes, tokens, coût).

## Point d'entrée

Tout passe par `rkjo_kernel.harness.runner.AgentRunner` :

```python
from rkjo_kernel.harness import AgentRunner, AgentSpec, tool
from rkjo_kernel.harness.factory import open_agent_runner   # composition prod

@tool
def get_weather(city: str, unit: str = "celsius") -> dict:
    """Donne la météo d'une ville."""
    ...

agent = AgentSpec(name="meteo", instructions="Tu donnes la météo.", tools=(get_weather,))

with open_agent_runner() as runner:          # gateway LLM gouverné + stores Postgres
    result = runner.run(agent, "Météo à Brest ?", context=execution_context)
    result.status, result.output, result.steps, result.usage, result.cost
```

| Besoin | Appel |
| --- | --- |
| Lancer un run | `runner.run(agent_ou_nom, texte_ou_messages, context=...)` |
| Lire un run | `runner.get(run_id, tenant_id=...)` |
| Reprendre | `runner.resume(run_id, tenant_id=...)` |
| Valider / refuser un outil sensible | `runner.decide_approval(run_id, approval_id, approved=..., decided_by=..., tenant_id=...)` |
| Annuler | `runner.cancel(run_id, tenant_id=...)` |

Composition : `factory.open_agent_runner()` (process court, API) ou
`factory.build_agent_runner(kernel)` (process long, worker).

## Outils = fonctions Python

* `@tool` dérive le schéma JSON de la signature (pydantic) et la description de
  la docstring. Les arguments du modèle sont validés (`extra="forbid"`) ; une
  erreur de validation ou une exception est renvoyée au modèle comme résultat
  `ERROR: …` pour qu'il se corrige, sans faire échouer le run.
* Un paramètre nommé `context` (ou typé `ToolExecutionContext`) reçoit le
  contexte d'exécution et n'est pas exposé au modèle. `context.metadata["execution_context"]`
  donne l'`ExecutionContext` d'origine (tenant, utilisateur, budget).
* `@tool(requires_approval=True)` suspend le run et crée une approbation
  durable (`rkjo_tool_approvals`). Sans service d'approbation, l'appel est refusé.
* L'exécution passe par `ToolRegistry`/`ToolInvoker` existants (politique par
  capacité `agent.<nom>`). MCP reste un adaptateur optionnel : envelopper un
  outil MCP dans une fonction et la déclarer avec `@tool`.

Fournisseurs : `LLMRequest.tools` / `LLMResponse.tool_calls` sont gérés par
l'adaptateur OpenAI (Responses API, `function_call` / `function_call_output`)
et l'adaptateur Ollama (`/api/chat` avec `tools`). Le routeur et le gateway
gouverné (budget, ledger, politique locale) les transmettent tels quels.

## Contexte long : compaction

`AgentSpec.compaction = CompactionPolicy(max_context_tokens=24000, keep_recent_messages=8)`.
Au-delà du seuil, les échanges du milieu sont résumés par le même gateway
(`LLMSummarizer`), en gardant le prompt système, la tâche initiale et les
derniers tours. Une paire appel d'outil / résultat n'est jamais coupée. Chaque
compaction est tracée dans `result.compactions`. `compaction=None` la désactive.

## Sous-agents

`AgentSpec(subagents=(autre_spec,))` expose un outil `delegate_to_<nom>(task)`.
Le sous-agent tourne comme un run durable à part (même tenant, même mission
donc même budget, même trace, `parent_run_id`), son usage est ajouté à celui du parent, et la profondeur est
bornée (`AgentRunner(max_subagent_depth=2)`).

## Évaluation

```bash
python scripts/evaluate_agents.py --agent assistant \
  --suite evaluation/agents/assistant_suite.json \
  --out .test-results/agents-eval.json --min-success-rate 0.75
```

Le rapport donne par cas et en agrégé : taux de succès, étapes (moyenne/max),
tokens, appels LLM, appels et erreurs d'outils, coût (si `RKJO_AGENT_PRICING`
est défini, ex. `{"gpt-5-mini": [0.25, 2.0]}` par million de tokens) et durée.
En code : `AgentEvaluator(runner).run(agent, cases).summary()`.

## Câblage

* API : `/agents` (liste), `POST /agents/runs`, `GET /agents/runs/{id}`,
  `POST /agents/runs/{id}/resume`, `POST /agents/runs/{id}/approvals/{approval_id}`,
  `POST /agents/runs/{id}/cancel`. Lecture : rôle viewer ; écriture : operator.
  Le tenant vient toujours de l'identité authentifiée.
* Worker : `input_data.operation = "agent_run"` (`agent`, `input`) ou
  `"agent_resume"` (`run_id`) depuis une étape de workflow.
* API publique `/v1/ask` : `RKJO_ASK_ENGINE=harness` charge
  `rkjo_kernel.harness.ask_engine:build_ask_engine()` (agent `RKJO_ASK_AGENT`,
  défaut `assistant`). Une approbation en attente lève `AgentApprovalRequired`.
* Domaines : `RKJO_AGENT_DOMAINS=education` (défaut) ajoute l'agent
  `education_tutor` (outil `get_course` contrôlé par l'appartenance au cours).

## Agents fournis

* `assistant` : `current_time`, `calculator`, `search_documents` (RAG du tenant),
  délégation à `researcher`.
* `researcher` : sous-agent de recherche documentaire.
* `education_tutor` : tuteur pédagogique (domaine education).

## Garanties et limites

* Exécution des outils « au moins une fois » : un crash au milieu d'un tour
  rejoue les outils de ce tour à la reprise. Rendre idempotents les outils à
  effet de bord, ou les mettre derrière `requires_approval`.
* Le budget de tokens du gateway gouverné (`RKJO_LLM_MAX_TOTAL_TOKENS`, ledger
  par tenant/mission) est cumulé sur tout le run, sous-agents et résumés de
  compaction compris (ils partagent la mission du parent). Un run qui dépasse
  le budget échoue avec `LLMBudgetExceededError` ; prévoir un budget plus
  large pour les agents que pour une simple réponse RAG.
* Les outils sont synchrones.
