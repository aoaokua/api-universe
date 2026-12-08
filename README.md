# API Universe — No-App Orchestration for an Enterprise API Mid-Tier

**English** · [中文说明](README.zh-CN.md)

> Every enterprise already owns hundreds of interfaces behind its API mid-tier. Almost none of them are usable by a business user, because someone has to build an app, draw a workflow, or write a script first. **This repo removes that middle step.**
>
> 1,000 API assets → one sentence of intent → hybrid recall → step-by-step orchestration → human gate → completion gate → a retrospective the system writes about itself.
>
> **No new application. No workflow authored in advance. No hand-written tool wrappers. No waiting for a project slot.** The asset catalog is the only input: the model composes the path at run time out of what actually exists, and the trace it leaves behind becomes the reusable process definition. (An interface still has to enter that catalog with a description and its parameters. That step is not free — it is the first cost listed below.)
>
> Nothing here is pre-recorded. Every question you ask really calls a local LLM, really runs vector retrieval, and really issues HTTP calls against an in-process stateful enterprise world. The status codes, latencies, arguments and responses in the trace are produced at run time.

![Canvas](docs/images/画布-新皮肤.png)

---

## Table of contents

**Part I — What this is**
- [The one-sentence pitch](#the-one-sentence-pitch)
- [The No-App proposition](#the-no-app-proposition)
- [The problem it attacks: 1,000 tools do not fit in a context window](#the-problem-it-attacks-1000-tools-do-not-fit-in-a-context-window)
- [What it takes to make that work](#what-it-takes-to-make-that-work)
- [What "real" means in this repo](#what-real-means-in-this-repo)

**Part II — Running it**
- [Requirements](#requirements)
- [Two servers, two ports](#two-servers-two-ports)
- [Environment variables](#environment-variables)
- [Troubleshooting](#troubleshooting)

**Part III — The fifteen features**
- [1. Contract catalog: 1,000 APIs with complete parameter schemas](#1-contract-catalog-1000-apis-with-complete-parameter-schemas)
- [2. Hybrid recall: feed 16 contracts, not 1,000](#2-hybrid-recall-feed-16-contracts-not-1000)
- [3. The orchestrator: incremental decisions, not one big plan](#3-the-orchestrator-incremental-decisions-not-one-big-plan)
- [4. The human gate: the model is not allowed to approve itself](#4-the-human-gate-the-model-is-not-allowed-to-approve-itself)
- [5. The completion gate: "done" is checked, not claimed](#5-the-completion-gate-done-is-checked-not-claimed)
- [6. The trace *is* a workflow canvas](#6-the-trace-is-a-workflow-canvas)
- [7. The retrospective: four sections written by the system about itself](#7-the-retrospective-four-sections-written-by-the-system-about-itself)
- [8. Human-in-the-loop: you are not an audience](#8-human-in-the-loop-you-are-not-an-audience)
- [9. The trace contract: a skeleton you can audit](#9-the-trace-contract-a-skeleton-you-can-audit)
- [10. The service shell: four endpoints to plug into someone else's system](#10-the-service-shell-four-endpoints-to-plug-into-someone-elses-system)
- [11. The ingestor: bring the enterprise's existing APIs in](#11-the-ingestor-bring-the-enterprises-existing-apis-in)
- [12. Asset discovery: find out what APIs exist before you orchestrate them](#12-asset-discovery-find-out-what-apis-exist-before-you-orchestrate-them)
- [13. The asset ledger: mark it up in Excel, import it back as contracts](#13-the-asset-ledger-mark-it-up-in-excel-import-it-back-as-contracts)
- [14. Online and offline: the demo thousand must be removable](#14-online-and-offline-the-demo-thousand-must-be-removable)
- [15. The model gateway: swap models without touching code](#15-the-model-gateway-swap-models-without-touching-code)

**Part IV — Reference**
- [Four design points that do not cut corners](#four-design-points-that-do-not-cut-corners)
- [Repository layout](#repository-layout)
- [HTTP API reference](#http-api-reference)
- [Tests and measured numbers](#tests-and-measured-numbers)
- [Known limitations](#known-limitations)
- [What you can buy, and what you cannot](#what-you-can-buy-and-what-you-cannot)
- [Open questions and roadmap](#open-questions-and-roadmap)
- [Glossary](#glossary)
- [License and disclaimer](#license-and-disclaimer)
- [References](#references)

---

# Part I — What this is

## The one-sentence pitch

Enterprise work crosses systems. "Reimburse my trip to Shanghai last week — project P-8821 on the expense report is missing a field, who do I ask?" touches an expense system, an ERP cost-center master, an approval engine and a notification service, in that order, with a human in the middle. Today, making that sentence executable means hiring someone to build an app, model the flow, and wire the interfaces. This repo does the wiring from a sentence, using the interfaces that are already there.

## The No-App proposition

**No-App** is not a slogan about chatbots. It is a claim about what no longer has to be built.

| What used to be required | Why it was required | What replaces it here |
| --- | --- | --- |
| **An app per business scenario** | Business users cannot call HTTP; someone must give them a screen | The goal is a sentence. The orchestrator is the screen |
| **A workflow drawn in advance** | Automation needed an explicit graph: nodes, branches, approvals | The path is composed at run time from the assets that exist, and frozen into a trace afterwards |
| **Hand-wrapped tools** | A model can only call functions someone registered for it, which means a schema and a wrapper per interface | The contract catalog is the tool registry: 1,000 APIs are callable without writing 1,000 function definitions. Inferred types and examples do most of the mechanical work — but the description and the parameters still have to be right |
| **A project slot and a release cycle** | Integration work had to be scheduled | Point it at a host, a document, or a spreadsheet; assets appear in minutes, not quarters |

Four statements, precisely:

1. **No application.** There is no per-scenario front end and no per-scenario service. One canvas shows the run, one console onboards the assets.
2. **No pre-authored process.** Nothing is modelled before the first run. There is no BPMN file, no YAML flow, no SOP script to maintain.
3. **No hand-written tool wrappers.** Interfaces enter through OpenAPI documents, real HAR traffic, or a spreadsheet a human fills in — and the contract schema is generated from that, instead of a developer writing a function definition for each endpoint. What is *not* automated: the business meaning. "Validate the expense report before submission, and return the missing fields" is a sentence a person has to write or confirm; a generator can infer `string` / `required` / `^EXP-\d{4}-\d{4}$`, but it cannot infer why the endpoint exists. This repo is explicit about the difference — the 1,379 type-and-example values it guessed are flagged `placeholder: true` rather than passed off as real.
4. **No dependency on the next integration project.** Assets are catalogued continuously — scan a range of hosts and ports, import a Swagger file, drop in a ledger — and each newly catalogued interface is immediately usable by the orchestrator.

**Where the process comes from: it is observed, not modelled.**

This is the part that is easy to misread as magic. The system does not know your business flow in advance, and it does not pretend to. It knows the assets, the rules (risk class, required parameters, who must approve), and the goal. It walks forward one step at a time, observing the real response before choosing the next step.

The **trace** is the artefact that turns exploration into process: an append-only record of which assets were called, in what order, with which arguments, on whose approval, and what came back. Run the same intent twice and the two traces will show you where the path is stable and where it forked — which is exactly the work a process analyst used to do by interviewing people. From the second run on, that path is a reusable, auditable, editable process definition.

**What it actually costs — the honest part.**

- **The assets have to be readable first.** An interface that exists only as a screen and a mouse click cannot be orchestrated. Documentation, real traffic, or a human-filled ledger — one of the three is required. That is why this repo ships discovery and a ledger round trip, not just an orchestrator.
- **The contract description is written by a person, not generated.** This is the one step that never disappears: someone has to say what the interface is *for*, which parameters are genuinely required, and what to do when it refuses. Generators handle types, examples, patterns and enums; they cannot handle business meaning. A catalog with lazy descriptions is a catalog the model will pick from wrongly, and it will pick wrongly quietly.
- **The first run is exploration, not production.** It will take extra steps, hit a few refusals, and stop for a human. The completion gate exists precisely because that first run is not trustworthy on its own.
- **The human gate does not disappear.** It moves: from "written into the diagram in advance" to "raised at run time, in front of the person who must actually decide".
- **Nothing here is an identity system.** "Who may approve what" is a single bit today. Any real deployment needs that layer, and it is not in this repo.

> The reason this is worth building anyway: the interfaces are already paid for. The mid-tier already exists, the master data already exists, the approval engine already exists. What has been missing is a way to combine them without a project per combination.

## The problem it attacks: 1,000 tools do not fit in a context window

The mainstream way to build a tool-using agent is to hand the model a list of tools and let it pick. That works at ten tools. At a thousand it collapses for two separate reasons:

1. **Space.** A single contract with a real parameter schema is 200–600 tokens. One thousand of them is well past any context window, and past the point where models attend to the middle of a long list.
2. **Precision.** Even if it fit, selection accuracy degrades as the list grows — the model picks something plausible-sounding rather than something correct, and the failure is silent.

### Measured, not asserted

`python bench_context.py` counts the actual footprint, using the real retriever (hybrid BM25 + bge, cached index) on a real goal — not an estimate of what it "might" cost:

| Representation | Items | Characters | ≈ tokens |
| --- | --- | --- | --- |
| 1,000 contracts, full JSON | 1,000 | 1,081,784 | 328,815 |
| 1,000 contracts, minimal brief (id / risk / route / title / desc / field list) | 1,000 | 168,437 | 64,027 |
| 16 recalled, full JSON | 16 | 17,502 | 5,326 |
| 16 recalled, minimal brief | 16 | 2,946 | **1,118** |

- Full catalog ≈ **11 × 32k windows**. Truncating to minimal briefs still needs **2 windows** (196% of one).
- 16 recalled contracts in brief form ≈ 1,118 tokens — **3.4% of one 32k window**.
- Volume ratio, full catalog vs 16 briefs: **367×**.

Token counts are estimated (`cjk/1.2 + other/4`), not tokenizer-measured — the exact number depends on the model. The conclusion does not: "put 1,000 tools in the context" is not a design preference, it is eleven windows of text that do not exist, and two windows even after you strip everything but the field names.

This repo demonstrates the other route:

> **Do not put 1,000 tools in the context. Put sixteen of them there.**

The model receives 16 recalled contracts plus 5 platform primitives (approval, notification, master-data authority, and so on). When it needs a capability that was not recalled, it calls `catalog.search` itself, finds the contract, and executes it directly. Eleven steps in, the context still contains a dozen tools, not a thousand.

## What it takes to make that work

Recalling 16 out of 1,000 only works if three things are true. These three are where most of the engineering time went.

| Premise | How this repo satisfies it |
| --- | --- |
| **The model must understand the API.** | Every contract carries a **complete parameter schema**: type, required, description, example, plus `pattern` / `format` / `enum` / `minimum` / `minLength` wherever a constraint exists. 100% of required fields have an example. |
| **The model must pick correctly.** | BM25 (Chinese bigram) + `bge-large-zh` vectors, weighted 0.35/0.65, domain quotas, per-object caps, and an alias table so that "差旅单" (travel form) resolves to the catalog's "费用报销单" (expense reimbursement form). |
| **The model must not go rogue.** | Write operations require a `reason`. Approvals require a human click. Completion is validated against real world state. **The gates are code, not prompt suggestions.** |

## What "real" means in this repo

A short honesty section, because prototype demos usually overclaim:

- **Real:** the LLM call, the embedding retrieval, the orchestration loop, the HTTP requests, the state mutations of 11 hero interfaces, the trace, the gates, the approval round trip, the retrospective.
- **Synthetic:** the other 989 interfaces return values shaped by their contract rather than by a real business system. "Success" there proves the plumbing works, not that money moved.
- **Synthetic:** all 1,000 contracts are generated data. They do not describe any real company, vendor or system.

---

# Part II — Running it

## Requirements

- **Python 3.10+**. No `pip install` whatsoever — the HTTP server, retrieval, BM25, everything is standard library only.
- **Ollama**, locally or on the LAN, with:
  - a chat model — default `SparkLLM/Spark-X2.6-4B:q4_k_m` (a 4B thinking model; the code sets `think:false` so the response body is clean)
  - an embedding model — `quentinz/bge-large-zh-v1.5` or any `bge-large-zh` equivalent
- Any of `openai` / `anthropic` / `gemini` backends also work if you prefer a hosted model (see [the model gateway](#15-the-model-gateway-swap-models-without-touching-code)).

## Two servers, two ports

```powershell
# 1) The canvas (demo) on 8099
cd api-universe-demo
$env:DEMO_OLLAMA="http://127.0.0.1:11435"
python server.py
# open http://127.0.0.1:8099

# 2) The console (kernel service) on 8010 — runs independently
$env:DEMO_OLLAMA="http://127.0.0.1:11435"
python -m kernel.service
# open http://127.0.0.1:8010/k/ui
```

They are deliberately separate. The canvas is the thing you show to a business audience. The console is the thing an engineer uses to onboard APIs, scan a network, export a ledger, or take a contract offline. They link to each other in the UI, in both directions.

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `DEMO_OLLAMA` | `http://127.0.0.1:11435` | Overrides `base_url` for **all** ollama backends. One variable, every machine. |
| `DEMO_MODEL` | `SparkLLM/Spark-X2.6-4B:q4_k_m` | Chat model. |
| `DEMO_RETRO` | `1` | Set to `0` to skip the extra model call that writes the retrospective. |
| `KP_PORT` | `8010` | Console port. |

## Troubleshooting

**A long prompt hangs forever, while short prompts are fine.**
Check whether another system on your machine is already using port 11434 for its own chat. A 4B model can answer a 20-token request in 185 ms on that instance and still never return a 20-step orchestration prompt. Start a dedicated instance instead of fighting over the shared one — model files are shared on disk, so nothing is downloaded twice:

```powershell
$env:OLLAMA_HOST="127.0.0.1:11435"
ollama serve
```

Then `$env:DEMO_OLLAMA="http://127.0.0.1:11435"` and you are done.

**`approve` returns 404.**
The `trace_id` you were given and the job id that produced the trace must be the same string. This was a real bug: two different id generators meant the approval endpoint could never find the trace it was approving.

**The canvas opens but reflows oddly.**
Use Chrome/Edge. This is a single HTML file with pointer events and no polyfills.

**Excruciatingly slow on CPU.**
A 25-step orchestration on a 4B model runs about 58.8 s. That is the real number, not a spinner.

---

# Part III — The fifteen features

Each feature below is written as **why it exists → how it works → what to watch out for**, because the third part is the part that actually bites.

## 1. Contract catalog: 1,000 APIs with complete parameter schemas

**Why.** An agent cannot call what it cannot describe. "Helper that calls the expense API" is not a contract; `POST /expense/{id}/validate` with `expense_id` matching `^EXP-\d{4}-\d{4}$` and an optional `dry_run` boolean is a contract. The catalog is the product; the orchestration is downstream of it.

**How.** `gen_catalog.py` composes 1,000 contracts across 13 business domains from "object × action" templates. Every contract carries method, path, risk class (`read` / `write` / `approve`), an idempotency flag, an SLA, a compensation action, and a business-level description written for a model to read rather than for a human to skim. `kernel/spec.py` upgrades each to **schema v2**:

```json
{
  "id": "fin.expense.validate",
  "domain": "fin_expense",
  "name": "Validate expense report",
  "desc": "Validate required fields and remaining budget before submission; returns the list of missing fields.",
  "method": "POST",
  "path": "/expense/{id}/validate",
  "risk": "write",
  "needs_human": false,
  "params": {
    "expense_id": {
      "type": "string", "required": true,
      "desc": "Expense report number",
      "example": "EXP-2026-0001",
      "pattern": "^EXP-\\d{4}-\\d{4}$"
    },
    "dry_run": {
      "type": "boolean", "required": false,
      "desc": "Validate only, do not persist",
      "example": true
    }
  }
}
```

The schema is not decorative. `kernel/ingest.py` uses `required` to force a missing-argument error instead of a hallucinated value; `needs_human` is what stops the orchestrator; `risk` decides whether a `reason` field is injected.

**Measured.** `catalog_v2.json` — 1,000 contracts, **100% of required fields have an example**, **0 schema lint problems**. 1,379 field examples are inferred placeholders and are explicitly flagged `placeholder: true` rather than presented as truth. The seed catalog is read-only; kernel writes go to `registry.json` and `catalog_v2.json`.

**Watch out.** `domain` in the seed catalog is underscore-normalized (`fin_expense`), while humans write `fin.expense`. Any selection logic keyed on domain must match both forms — [feature 14](#14-online-and-offline-the-demo-thousand-must-be-removable) does, but this is exactly the kind of mismatch that silently deletes the wrong 900 contracts.

## 2. Hybrid recall: feed 16 contracts, not 1,000

**Why.** Recall quality is the ceiling on everything downstream. A lexical-only retriever misses paraphrase; a vector-only retriever misses exact identifiers like `P-8821`. Business users speak in domain slang that appears nowhere in an API description.

**How.** `retrieval.py`:

- BM25 over **Chinese bigrams** (no word segmenter dependency) combined with `bge-large-zh` embeddings, weighted **0.35 / 0.65**.
- **Domain quotas** so one crowded domain cannot take all 16 slots.
- **Per-object caps** — at most 3 contracts per object, so "expense" does not crowd out "approval".
- An **alias table** mapping colloquial terms to catalog vocabulary.
- A persistent vector cache (`index_cache.json`, 8.6 MB) computed once, then loaded at startup.
- 5 platform primitives appended on top of the 16, always available.

**Watch out.** The cache is derived state. It is gitignored and safe to delete; regenerating it costs a few minutes. Treat it like an index, never like a source of truth.

## 3. The orchestrator: incremental decisions, not one big plan

**Why.** The obvious design is "generate the full plan, then execute it." In enterprise flows that design is structurally wrong: almost every step's arguments depend on the previous step's response. You cannot fill in the cost center until you have fetched it from the ERP. A one-shot plan therefore requires the model to invent the missing values up front — which is precisely the failure mode that makes agent demos look great and never ship.

**How.** `kernel/core.py` — `Orchestrator`, `Planner`, `Gate`:

```
route → recall by domain → decide next action → execute → observe → decide again → … → completion gate
```

- `PlannedAction` normalizes "what to do next"; `ExecResult` normalizes "what happened" (`ok`, `status`, `body`, `cost_ms`, `error`). Because both are normalized, the Planner can be swapped for a different model, a rule engine, or a human without touching anything below it.
- `MAX_STEPS = 14` — the step budget is a hard stop, not a polite request.
- **Duplicate-call interception**: calling the same tool with the same arguments twice is refused, which is the single most common pathology of small models.
- Write operations automatically get a required `reason` parameter injected.

**Watch out.** Fourteen steps is tuned for a 4B model. A larger model will usually need fewer, but do not remove the cap: the cap is what turns "runs forever" into "fails visibly".

## 4. The human gate: the model is not allowed to approve itself

**Why.** Approval is the whole point of an enterprise workflow, and it is the first thing a prompt-based agent destroys. "Please do not approve things yourself" in a system prompt is a suggestion; a model under pressure to finish will approve.

**How.** Contracts with risk `approve` carry `needs_human: true`. `approval.*` interfaces permit only `create` / `query` / `urge`. When the orchestrator reaches an approval, it stops, emits a node with edge `wait`, and can only nudge — never decide. The human clicks approve or reject in the canvas; approval resumes the run **from the current world state** (`reset: false`), so the world is not rebuilt and the canvas is not cleared.

This is Camunda's principle applied to agents: **an approval gate is enforced by the orchestrator, not requested of the model.** 67 of the 1,000 contracts are approval-class and every one of them is stopped by the same code path.

**Watch out.** Nothing here has an identity system behind it. `needs_human` is a single bit, and "who is allowed to click approve" is not modeled at all. That is the largest gap between this prototype and anything that could touch money (see [Known limitations](#known-limitations)).

## 5. The completion gate: "done" is checked, not claimed

**Why.** The most common agent failure is not a crash. It is the model writing a confident closing paragraph while the underlying record is still a draft. Users read the paragraph, believe it, and find out a week later.

**How.** After the model emits a conclusion, the orchestrator inspects real state:

- Was the document actually submitted or archived?
- Was the approval actually created and notified?
- For a query task, was data actually returned?

If not, the conclusion is rejected and the loop continues. The check is structural and lives in `Gate`, not in the prompt.

**Watch out.** The current rule passes on "approval verified **and** notified", not on "document archived". That is why a trace can say "written off" while the record is still `draft`. The pass condition is genuinely under-specified — see [Open questions](#open-questions-and-roadmap).

## 6. The trace *is* a workflow canvas

**Why.** A step list is a log. A log is unreadable at 20 steps and useless in a meeting. The trace has to be legible as structure, or nobody will trust it enough to approve anything.

**How.** The middle column is a draggable, zoomable canvas. Cards are nodes with an output port on the right and an input port on the left; the line between them carries the outcome in its color and dash pattern.

![Failure side branch](docs/images/画布-失败侧枝.png)

*Old color scheme — shown for layout only; the current skin is the hero image at the top.*

**Layout: steps run vertically, columns advance rightward, branches hang sideways.**

A 20-step trace laid out as one horizontal row needs a dozen screens of horizontal scrolling; laid out as one vertical line it is a noodle with two empty ends. So the primary axis is vertical and the wrap is horizontal:

- **Vertical axis = step order.** The trunk descends, max 5 steps per column, each card tagged `#n` with a status color stripe on its left edge.
- **Wrap at 5, move right.** Not "fill the row then drop a line" — when a column ends, an **inter-column elbow** runs from its tail (out right → vertically up through the gutter → in right) into the head of the next column. Six columns lay out 20 steps on one screen.
- **Horizontal axis = branches.** A human-intervention node **does not take a column**; it hangs to the right of the step it intervened on, labelled `#5 补` (a supplement to step 5, not step 6), then elbows back into the trunk. Failed calls grow a narrower side branch (212 px) to the right while the trunk keeps descending; the affected column widens and later columns shift right rather than overlapping.
- **Rhythm.** Fixed intra-column spacing, 112 px gutters to give the elbowing room, a faint divider every 5 steps with a "step N starts here" tick, so a long chain reads in sections instead of as an even row of blocks.

**Cards have a fixed height; detail lives in the inspector.**
Cards are 92 px: index, kind, title, one-line summary. Hover lifts the card 2 px and outlines it — **it never expands**, because in a dense layout an expanding card covers the next one. Click opens the right-side inspector with candidate list, request arguments, response body and completion reasoning. "See the structure at a glance" and "not a single character missing" are two different jobs, done separately.

**Full-map mode degrades gracefully.**
Press `⛶` and, if zoom would drop below 0.58, cards switch to a minimal form (index + kind + title, 44 px) — the whole graph halves in height and every step is still identifiable. `⤢` restores full cards.

**Edge semantics.**

| Edge | Meaning |
| --- | --- |
| Solid + ✓ | This hop succeeded (HTTP 2xx) |
| Dashed + ✗ | This hop failed (4xx/5xx/timeout); the node is outlined in red |
| Flowing + pulsing port | In flight; a dashed "model is thinking" card is appended |
| Amber + ⏸ | Stopped at the human gate; the agent may only nudge |
| Bright solid + ✓ | Conclusion node, already validated by the state machine |

On a failed hop, the edge carries a small label — `retry` / `reroute` / `abandon` / `human skip`.

**Minimap.** A 248×104 thumbnail in the corner, colored by status, with the viewport as a blue rectangle. Click or drag it to jump. On a 20-step trace this is the difference between "navigable" and "lost".

**Manipulation.**

| Action | Result |
| --- | --- |
| Drag empty space | Pan |
| Drag a card | The node follows your pointer and its position is remembered; auto-layout stops moving it |
| Click a card | Open the inspector |
| Wheel / `Ctrl+wheel` | Scroll / zoom (0.2–1.4) |
| `⤢` | Readable fit: follow the latest step, never below 0.62; auto-reserves 424 px when the inspector is open |
| `⛶` | Full map |
| `↺` | Discard manual placement, return to auto-layout |

Sidebar collapsing (`◧ prompt` / `catalog ◨`) persists in `localStorage`. Deep links: `#job=<id>` to follow a run, `#q=<question>&go=1` to start one, `#insp=<n>` to open a specific node, `#fit=1` / `#fit=all`, `#nol=1` / `#nor=1` to force collapse.

**Watch out.** The layout is hand-written coordinate math, not a graph engine. Around a thousand nodes it will get slow. Also, the canvas is a single HTML file with no build step and no visual regression tests — restyling is verified by looking at it, which is exactly as reliable as it sounds.

## 7. The retrospective: four sections written by the system about itself

**Why.** After a 22-step trace, the question "so what actually happened?" is answered by whoever is willing to read 22 steps. It should be answered by the system, in four lines, from its own trace.

**How.** When a run ends (or an approval loop closes), the trace is fed back to the model once, producing exactly four sections:

| Section | Content |
| --- | --- |
| What was done | Steps taken, real calls made, domains crossed, final state of documents and approvals |
| What went wrong | Which calls were rejected or timed out, which fields were missing, where it stopped for a human |
| How it was resolved | Reroutes and retries, backfill writes, approval handed back to a person |
| What is still open | Approval nobody clicked, record still `draft`, upstream data a human must chase |

Crucially, the implementation **does not trust free-form model output**. It extracts facts (`_retro_facts`), builds a deterministic fallback (`_retro_rule`), then asks the model for four lines with fixed prefixes. Only if all four prefixes parse is the result labelled `source="model"`; otherwise it is labelled `"rule"` and the UI says so. The header literally reads "model summary" or "fact template" — **it never pretends the model wrote the template.**

**Watch out.** The retrospective is one extra model call per run. Set `DEMO_RETRO=0` when latency matters more than the write-up.

## 8. Human-in-the-loop: you are not an audience

**Why.** Watching an agent run is not collaboration. When it is about to call the wrong endpoint with the right intent, a human needs to change one argument and continue — not restart.

**How.** Click any node for the inspector, which offers actions by node kind:

| Node | Available actions |
| --- | --- |
| API call | Edit the arguments JSON and **re-run this hop**; retry with original args; substitute another contract from the catalog; skip this hop |
| Human node | Approve / reject (rejection runs the compensation path) |
| Decision / conclusion | Read the full reasoning; after intervening, "let the agent continue from this change" |

Intervention is real. `POST /api/intervene` genuinely calls the endpoint, inserts the result as a node carrying a "human" badge **immediately after the intervened step**, and resumes orchestration from the current world state — not from a rebuilt one. The intervention is recorded in the trace and stays there.

This is the awkward spot in n8n / Dify style tools: they orchestrate fine, but "pause mid-run, change one parameter, continue" is clumsy.

## 9. The trace contract: a skeleton you can audit

**Why.** Auditing an agent means answering "what exactly was sent, in what order, on whose authority". That requires a schema, not a JSON blob of log strings.

**How.** `kernel/trace.py`:

```
trace = { trace_id, goal, parent, steps[], stats, world, retro }
step  = { i, kind, title, body, edge, tool, http, ok, cost_ms, args, result }
```

- `kind ∈ route | retrieve | think | call | human | manual | final | error`
- `edge ∈ ok | fail | wait | run | end`

**Three rules, enforced in code:**

1. **Append only, never rewrite.** A human approval does not edit the old trace; it starts a new trace with `parent` pointing at the original. Rewriting a trace file is tampering with an audit record.
2. **Every step becomes an edge.** There are no implicit steps. A missing line on the canvas means a missing record, and that is a bug by definition.
3. **Missing values are `None`** — not empty strings, not `0`.

`traces/TRC-*.json` are the on-disk samples. Open any one and you can replay what each step received and returned.

## 10. The service shell: four endpoints to plug into someone else's system

**Why.** A prototype that only exists in its own UI cannot be adopted. The kernel has to be callable from the system that already owns the workflow.

**How.** `kernel/service.py` (port 8010):

| Endpoint | Purpose |
| --- | --- |
| `POST /k/run` | Start an orchestration; returns a `trace_id` |
| `GET /k/trace/{id}` | Full steps of a trace (the canvas reads this) |
| `POST /k/approve` | Record a human decision — **creates a new trace whose `parent` is the original** |
| `GET /k/traces` | List historical traces (the console loads the most recent at boot) |

`kernel/bridge.py` converts the demo layer's `agent.run` output into the standard trace. The `trace_id` must equal the job id; they diverged once, and `approve` 404'd for a while.

**Watch out.** `GET /openapi.json` publishes the service's own description, which is also what the console uses as a self-describing discovery target. Nothing authenticates.

## 11. The ingestor: bring the enterprise's existing APIs in

**Why.** Nobody hand-writes 1,000 contracts. The enterprise already has OpenAPI documents, half-broken Swagger files, and ancient systems with neither.

**How.** `kernel/ingest.py`, three entry points:

- **`from_openapi`** — OpenAPI 3 and Swagger 2, including multi-level `$ref` resolution.
- **`from_form`** — a plain form (system, method, path, parameters) for systems that predate documentation.
- **`merge`** — merge into the existing catalog, **conflicts resolved in favour of the incoming party**.

Risk is inferred automatically: paths containing `approve|authorize|signoff|review` become `approve` + `needs_human`; `GET` becomes `read`; everything else becomes `write` — and write contracts get a required `reason` parameter injected, so the audit trail starts at the parameter layer instead of being bolted on afterwards.

**Watch out.** Risk inference is a heuristic on path strings. `POST /order/cancel` is a write with a human consequence and will be classified as a plain write. Use the form entry point to correct it.

## 12. Asset discovery: find out what APIs exist before you orchestrate them

**Why.** In a real enterprise the first task is not orchestration, it is inventory: "what APIs do we even have, on which hosts, on which ports". And the second, harder task is: "which of these counts as evidence that an API exists, versus which is just a string that looked like a path".

**How.** `kernel/discover.py` classifies by **evidence grade**, which is the whole point:

| Grade | Source | What it is allowed to produce |
| --- | --- | --- |
| **L1** | Self-describing docs (OpenAPI / Swagger / `/api-docs`) | Contracts directly — method, path and parameters are all present |
| **L2** | Literal paths found in HTML and JS | **Candidates only** — a path with no method is not a contract |
| **L4** | HAR captures of real traffic | Contracts — method and status are observed facts; numeric ids, UUIDs, dates and long hex are templated to `{id}` / `{uuid}` / `{date}` / `{hash}` |
| **L5** | Dictionary probing | Off by default; too noisy to be useful |

One sentence: **only documentation and real traffic count as evidence; paths scraped from JavaScript are leads, not contracts.**

Port ranges are supported: `8000-8100,8443` — closed intervals, capped at 256 ports per segment so a typo cannot sweep a /16.

**Watch out.** Scanning your own machine discovers your own services. A run against localhost pulled 90 endpoints from an unrelated internal backend and 9 from the console itself; both had to be cleaned out of the catalog by hand. There is no "exclude discovered infrastructure from recall" feature yet.

## 13. The asset ledger: mark it up in Excel, import it back as contracts

**Why.** This is the step that actually fits how IT departments work. Not "run a scanner and trust it", but "here is a spreadsheet, a human decides, the decisions come back as contracts".

**How.** `kernel/ledger.py`:

**Export** — `GET /k/assets/ledger.csv`, UTF-8 with BOM and CRLF line endings, Chinese headers, so Excel opens it without mojibake. Eleven columns, split by **who is allowed to edit what**:

| Read-only evidence (do not edit) | Editable decisions |
| --- | --- |
| asset / host / port / evidence / known parameters / sample | method / path / **include?** / owner / note |

**Workflow** — drop the CSV in Excel → fill in method where it is missing → decide `y` (include), `n` (skip for now), `del` (take offline) → assign an owner → import back with one click.

**Three rules baked into the code:**

1. **Stable fingerprint.** The id is derived from `host + port + method + path`, so importing the same file twice creates nothing new. There is an assertion for exactly this in `selftest`.
2. **Evidence columns are immutable.** Source and sample are the things an auditor checks. If they are editable, they are not evidence.
3. **Never decide for the human.** A contract is registered **only when the cell explicitly says `y`**; blank does not count. On export, only rows that are *already* in the catalog are written as `y` (meaning "currently live"); everything else is `n`.

Rule 3 was learned the hard way. The first version defaulted to `y` whenever a method was present, and a single import silently registered 11 of our own service endpoints into the business catalog. **One machine-made tick, one polluted catalog.**

Humans can also add rows the scanner never saw — an old system with no docs becomes a contract by typing one row. A `{id}` in the path automatically becomes a required parameter; write operations automatically gain `reason`.

**Watch out.** `del` matches by domain prefix + path, deliberately **not** by reconstructing an id. The first implementation reconstructed ids and produced `api._ask` for rows whose method cell was empty, so it deleted 1 of the 2 rows asked for. Matching on prefix + path also handles method-less rows correctly.

## 14. Online and offline: the demo thousand must be removable

**Why.** The demo ships 1,000 contracts because that is the point of the demo. A real deployment will keep perhaps 40 of them. Deleting catalog entries is unacceptable — it destroys the seed and makes recovery impossible. So removal has to be reversible by construction.

**How.** Removal is a **tombstone table**:

```
POST /k/contracts/delete   {ids:[...]} | {prefix:"led_"} | {domain:"fin.expense"}
POST /k/contracts/restore  same selectors — undo
GET  /k/health             → deleted count, registry_active
```

- Three selectors: exact `ids`, id `prefix`, or `domain` (which matches both `domain=fin_expense` and the id prefix, so `fin.expense` works as a human would type it).
- Only `deleted.json` is written (`{"ids":[...]}`). **`catalog.json` and `registry.json` are not touched**, which is what makes restore lossless.
- Recall reads the filtered view, so a retired contract disappears from the model's toolbox immediately — it cannot be found "because it is still in the file".
- The ledger can retire too: put `del` in the `include?` column, same sheet, same import.

Three UI entry points: `✕` per row, a bulk selector at the bottom of the catalog table, and a "restore last batch" button.

**Measured.** `{"domain":"fin.expense"}` → 88 contracts retired (active pool 1018 → 930); restore → all 88 back (→ 1018). Single delete/restore, one each. Two `/api/ask` rows marked `del` in the ledger → exactly those two retired, including the one whose method cell was empty.

**Watch out.** The tombstone table is global. Multi-environment or multi-tenant deployments need one per environment, and nothing here implements that. There is also no permission model: anyone who can reach the endpoint can retire anything.

## 15. The model gateway: swap models without touching code

**Why.** Model choice is a moving target — today a local 4B, tomorrow a hosted model for planning and a cheap one for ranking. Hard-coding one client in the orchestrator means every swap is a refactor.

**How.** `kernel/llm.py` + `models.json` unify four backend families:

| Type | Covers |
| --- | --- |
| `ollama` | Local or LAN Ollama; `DEMO_OLLAMA` overrides `base_url` for all of them |
| `openai` | OpenAI and every compatible endpoint (DeepSeek, Moonshot, vLLM, one-api, …) |
| `anthropic` | Claude |
| `gemini` | Google |

`roles` binds three roles — `planner`, `rank`, `retro` — to different backends, so a cheap model can rank recall while a better model plans.

**API keys are stored as environment variable names only** (`api_key_env`). `models.json` never contains a literal key, deliberately: a config file that goes into git takes its secrets into git with it. The console can test a connection (`POST /k/models/test`), switch the active model, and add a backend.

**Watch out.** The gateway normalizes chat completions, not tool-calling dialects. It does not reproduce provider-specific function-calling or streaming semantics.

---

# Part IV — Reference

## Four design points that do not cut corners

1. **Do not put 1,000 tools in the context.** 16 recalled contracts + 5 platform primitives; the model calls `catalog.search` when it needs more.
2. **Completion must pass a state machine.** "Done" is a checked property of the world, not a sentence the model produced.
3. **Approval cannot be self-approved.** `approve` contracts carry `needs_human`; a human click advances the run. The gate is code.
4. **Queries cannot escalate.** When the router classifies the goal as `query`, write contracts are **physically removed** from the toolbox. The model cannot write what it cannot see.

## Repository layout

```
api-universe-demo/
├── kernel/                  ★ the reusable skeleton (the product line)
│   ├── contracts.py         contract validation, indexing, briefs, gate policy
│   ├── spec.py              schema v2 (type/required/example/pattern/enum/range) + lint
│   ├── core.py              Orchestrator / Gate / ExecResult / PlannedAction
│   ├── trace.py             trace contract + validation (append-only, every step an edge)
│   ├── view.py              trace → flat fields the canvas understands (swap UI here)
│   ├── adapters.py          DemoWorld / HttpGateway / ToolBridge
│   ├── bridge.py            demo output → standard trace
│   ├── service.py           8010 shell (run / trace / approve / traces / …)
│   ├── ingest.py            OpenAPI3 / Swagger2 / form → contracts, risk inference
│   ├── llm.py               model gateway (ollama / openai / anthropic / gemini + roles)
│   ├── discover.py          asset discovery (port ranges, L1–L5 evidence, HAR, path extraction)
│   ├── ledger.py            ledger round trip (11 columns, three values, fingerprints, idempotence)
│   ├── ui.html              console page, single file
│   ├── selftest.py          self-test (≈46 assertions, no model, ~2 s)
│   ├── test_service.py      service integration tests (16 assertions, real model, ~60 s)
│   └── README.md            kernel-layer notes (Chinese)
├── gen_catalog.py           generates the 1,000 contracts
├── bench_context.py         context-cost measurement (≈ token footprint, reproducible)
├── bench_context.json       its output — the numbers cited above come from here
├── catalog.json             seed contracts (1,000 / 13 domains)
├── catalog_v2.json          schema-v2 catalog (kernel reads this first)
├── catalog.csv / stats      spreadsheet view / statistics
├── retrieval.py             BM25 + bge hybrid recall (0.35/0.65, quotas 16 + 5)
├── runtime.py               stateful enterprise world (11 interfaces mutate real state)
├── agent.py                 orchestration + completion gate + retrospective
├── server.py                8099 (stdlib HTTP, async job + polling)
├── ui.html                  canvas page, single file (~74 KB)
├── smoke_test.py            20 assertions on the state machine and main line
├── e2e_test.py              24 HTTP-level assertions
├── models.json              model backends (keys are env-var names only)
├── registry.json            onboarded interfaces
├── assets.json              discovery results
├── deleted.json             tombstone table (created when something is retired)
└── traces/                  audit samples, TRC-*.json
```

## HTTP API reference

### Canvas server, port 8099

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/` | Canvas page; re-reads `ui.html` on every request, so edits are live |
| POST | `/api/ask` | Start a run, returns a job id |
| GET | `/api/job/{id}` | Poll; the trace streams in while it runs |
| POST | `/api/intervene` | `{step_idx, action: retry\|rerun\|choose\|skip, tool?, args?, job_id?}` |

### Console server, port 8010

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/k/health` | contracts, seed, registry, registry_active, deleted, schema problems, busy, model |
| GET | `/k/contracts?q=&risk=` | Search contracts |
| GET | `/k/spec/{id}` | Full parameter schema for one contract |
| GET | `/k/registry` | Onboarded catalog, tombstoned entries already filtered out |
| GET | `/k/assets` | Discovery results |
| GET | `/k/assets/ledger.csv` | **Export ledger** (BOM + Chinese headers) |
| POST | `/k/assets/from-ledger` | **Import ledger** → contracts |
| POST | `/k/discover` | `{target, ports, max_hosts, timeout}` |
| POST | `/k/assets/from-har` | `{har, host}` |
| POST | `/k/assets/to-contracts` | `{picks, dry_run}` |
| POST | `/k/ingest` | `{openapi \| form \| contracts, prefix, owner, dry_run}` |
| GET/POST | `/k/models` | Inspect / modify the model pool |
| POST | `/k/models/test` | Connection test |
| POST | `/k/run` | `{goal, scenario, mode}` → `trace_id` |
| GET | `/k/trace/{id}` | Fetch a trace |
| POST | `/k/approve` | `{trace_id, decision}` → new trace with `parent` |
| **POST** | **`/k/contracts/delete`** | **Retire** `{ids \| prefix \| domain, dry_run}` |
| **POST** | **`/k/contracts/restore`** | **Un-retire** |
| GET | `/k/ui` | Console page |
| GET | `/openapi.json`, `/k/openapi.json` | Self-description |

### Examples

```bash
# start an orchestration
curl -s -X POST http://127.0.0.1:8010/k/run \
  -H "Content-Type: application/json" \
  -d '{"goal":"Reimburse my Shanghai trip; project P-8821 is missing on the expense report","scenario":"standard","mode":"normal"}'
# → {"ok":true,"trace_id":"TRC-9F88B59A5D"}

# approve the human gate (starts a child trace)
curl -s -X POST http://127.0.0.1:8010/k/approve \
  -H "Content-Type: application/json" \
  -d '{"trace_id":"TRC-9F88B59A5D","decision":"approve"}'

# retire a whole domain, dry run first
curl -s -X POST http://127.0.0.1:8010/k/contracts/delete \
  -H "Content-Type: application/json" \
  -d '{"domain":"fin.expense","dry_run":true}'

# undo it
curl -s -X POST http://127.0.0.1:8010/k/contracts/restore \
  -H "Content-Type: application/json" \
  -d '{"domain":"fin.expense"}'

# scan a port range and build an inventory
curl -s -X POST http://127.0.0.1:8010/k/discover \
  -H "Content-Type: application/json" \
  -d '{"target":"127.0.0.1","ports":"8000-8100,8443","max_hosts":16,"timeout":2}'
```

## Tests and measured numbers

```powershell
python -m kernel.selftest      # ≈46 assertions, no model, ~2 s
python -m kernel.test_service  # 16 assertions, needs 8010 + a live model, ~60 s
python smoke_test.py           # 20 assertions: state machine and main line
python e2e_test.py             # 24 assertions over real HTTP
```

Latest full run:

| Suite | Result |
| --- | --- |
| `kernel.selftest` | all pass (46 assertions: port range parsing, doc endpoints, ledger BOM, no-default-to-yes, idempotence, exact `del` matching) |
| `kernel.test_service` | 16/16 (`contracts=1009`, `schema problems=0`) |
| `smoke_test.py` | ALL PASS (1,000 contracts, 67 approval-class) |
| `e2e_test.py` | 24 passed, 0 failed |

Measured on CPU with a 4B model: a 25-step orchestration completes in **58.8 s**. Every latency in a trace is measured, not simulated.

## Known limitations

Stated plainly, because a prototype that hides its edges is a liability:

1. **989 of 1,000 interfaces are simulated.** They return contract-shaped values. Only 11 hero interfaces mutate real in-process state.
2. **Single process, single run.** One trace at a time; global world state; not multi-tenant.
3. **A 4B model takes extra steps.** Hence the 14-step budget, duplicate-call interception and completion gate.
4. **The approval clock is compressed.** "+8 hours per query" rather than real timers.
5. **The completion rule is under-specified.** It passes on "approval verified **and** notified", not "document archived", so a trace can claim completion while the record is `draft`.
6. **Retirement is global.** One `deleted.json`; multi-environment deployments need one each.
7. **No authorization on retirement.** Anyone who can call the endpoint can retire anything.
8. **Ledger `del` only works for discovered contracts.** It derives a domain prefix from `host + port` (`led_*`, `flow_*`); hand-written contracts (`erpv.*`) are not in the ledger and must be retired by prefix or domain.
9. **Paths scraped from JS cannot become contracts.** No method, no contract.
10. **No grouping of discovery sources.** Scanning localhost pulls your own infrastructure into the catalog; cleaned by hand today.
11. **No identity or permission layer.** The real foundation gap for any deployment. This repo has only the minimal `needs_human` bit.
12. **The frontend is a single file with no build and no tests.** Restyling is verified by eye; there is no visual regression.
13. **Layout is hand-written coordinate math.** Around a thousand nodes it will slow down.

## What you can buy, and what you cannot

A round of competitive benchmarking covered SAP Joule, Salesforce Agentforce Operations, UiPath Maestro, ServiceNow, Workato, Yonyou BIP 6, Kingdee Agent Studio, Feishu aily / DingTalk workflows, Hitpoint XAgent, Xyner, Hubler, and the open-source stack (Dify, n8n, LangGraph, Langflow, Camunda 8).

Conclusion: **orchestration + governance + connectors can be bought. The combination of "business contract catalog + completion state machine + self-written retrospective" cannot.**

- Orchestration canvases, visual builders, HITL checkpoints and full audit trails: commercial products do all of this better. This repo is not a competitor there.
- What commercial products generally do *not* ship: a curated catalog of 1,000 business contracts with schemas, risk class, idempotency, compensation and approval attributes; a written state machine for "what counts as done"; a system that writes its own four-section retrospective from its own trace.

So the positioning is not replacement. It is **the missing layer**: contract catalog + gates + audit trail. For the orchestration engine, the connectors and the identity system, buy them.

## Open questions and roadmap

Two product decisions are still unpinned, and both matter more than another feature:

1. **Who defines "done"?** Should the completion criterion be inferred by the model from the goal, or supplied by a human as an explicit "completion conditions" table? Inference is flexible and unauditable; a table is auditable and rigid. Current code does neither cleanly — it checks a hard-coded rule.
2. **Should the Planner be extracted?** Pulling planning out into its own module and letting it derive completion criteria from the goal are probably the same change, and should probably be done together.

Roadmap sketch (v0.2.5 → v1.0): extract the Planner, make completion criteria explicit and configurable, add per-environment tombstone tables, add a minimal identity/authorization layer, and give the canvas a headless visual regression test.

## Glossary

| Term | Meaning here |
| --- | --- |
| **Contract** | One API: id, method, path, risk class, parameter schema, business description |
| **Recall** | Selecting ~16 contracts out of 1,000 for the model's context |
| **Gate** | A code-enforced checkpoint (approval, completion, permission-to-write) |
| **Trace** | The append-only, auditable record of a run |
| **Step / edge** | A node and the outcome of the hop that led to it |
| **Tombstone** | The record of a retired contract; removal that is reversible by construction |
| **Evidence grade** | How strongly a discovery source proves an API exists (L1 doc, L2 path string, L4 traffic) |
| **Ledger** | The 11-column spreadsheet that carries human decisions back into the catalog |

## License and disclaimer

This repository carries **exactly one license**: [LICENSE](LICENSE) — source-available, study-only. There is no MIT, Apache, BSD, GPL or other permissive license attached to any part of it. **The numbered list below is a summary for readability, not a license; where the summary and `LICENSE` differ, `LICENSE` controls**, and a summary can never extend the grant.

1. **Granted:** personal study use only — read and clone the code, run it on a machine you personally own and control, isolated from any production system and free of real business or personal data, and quote short design excerpts with attribution.
2. **Not granted:** anything by an organization. Running it inside a company, government body, university or any other entity — including a "pilot", "evaluation", "demo" or "trial" — requires prior written permission. So does any production use, any use with real data, distribution or mirroring, repackaging or resale, providing it as a service, and training, fine-tuning, distilling or benchmarking any model on it.
3. **Specifically excluded:** Daqing Oilfield (大庆油田) and its subordinate, affiliated, contracted and vendor entities may **read only**. Evaluation, pilot, deployment, integration, benchmarking and derivative development by such entities are unauthorized, have not been permitted, and will not be permitted by implication. This exclusion follows from point 2 — an organization never receives the grant — and is stated separately so it cannot be mistaken for permission.
4. **Public visibility is not a grant.** The repository is visible because GitHub's terms allow public hosting. Visible does not mean licensed. There is no implied license of any kind, and no patent or trademark right is granted.
5. Provided **as is**, without warranty. Any consequence of use is borne by the user. Breach of the conditions terminates the grant automatically.
6. The 1,000 "enterprise API contracts" shipped here are **synthetic data**. They describe no real enterprise, vendor or process. Domain names, identifiers, parameters and descriptions are fictional examples.

The full text, in English and Chinese, is in [LICENSE](LICENSE).

> Why this is written as a narrow grant rather than as a headline slogan: "everyone may use it freely, but nobody may use it" is self-contradictory, and a contradiction about scope is resolved against the party who drafted it. A license that grants nothing beyond a set of enumerated rights, and reserves everything else, is the only formulation that actually holds. The same reasoning applies to the exclusion: it is phrased as a party outside the grant, not as an extra prohibition layered on top of one.

## References

Design influences from public work: Camunda 8 (human gates enforced by BPMN, not by prompting), n8n and Dify (canvas interaction idioms), LangGraph (state-machine-style orchestration), AWS Bedrock AgentCore (semantic layer + connector separation), and the underlying retrieval work — BM25 and `bge` embeddings. **No code was copied from these projects.**

Four of the design rules came out of failures: gates must be code; semantic decisions must go through a model, never a keyword list or a regex; the ledger must not decide for the human; derived layers can be rebuilt wholesale while source facts cannot be edited.
