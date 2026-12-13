# Architecture and interview guide: AI assistants for a multi-tenant retail SaaS

This guide explains how a production RAG and agent platform is built, how each technology in the
stack is used, and how the same design fits the pretail product (a multi-shop retail SaaS with
customer-facing and staff-facing assistants). Every design decision comes with the reason for it.
Code references point to this repository, where the design is implemented and tested.

The guide separates three things, so each answer stays honest:

- **Implemented and tested here**: code in `src/`, covered by `tests/`.
- **Implemented, tested with a fake client**: Azure AI Search, the Ollama and vLLM adapters.
- **Designed, not built here**: the items marked as such in the README status matrix.

---

## 1. The product problem

A retail SaaS has three kinds of user, and each needs a different kind of AI:

| User | Question they ask | Right tool |
|---|---|---|
| Shop owner or staff | "What is our return policy for sale items?" | Retrieval over that shop's documents (RAG) |
| Shop owner or staff | "Which SKUs sold below reorder level last week?" | Text-to-SQL over read-only reporting data |
| Customer | "Where is order 4821? I want to return one item." | An agent that calls order tools, with a human approving refunds |

The core rule for all three is the same: **a model may read, propose and explain, but it must not
decide money movement or see another shop's data.** The architecture follows from that rule.

## 2. Target architecture

```
                 ┌─────────────────────────────────────────────┐
 Customer app ──►│ Edge: Nginx / API gateway                    │
 Staff web  ───► │  TLS, per-IP limits, request ids, no /metrics│
                 └───────────────┬─────────────────────────────┘
                                 ▼
                 ┌─────────────────────────────────────────────┐
                 │ Assistant API (FastAPI, stateless, N pods)  │
                 │  auth: tenant key → tenant id (hashed keys) │
                 │  rate limit per tenant                      │
                 │  Pydantic models at every boundary          │
                 └──┬──────────────┬────────────────┬──────────┘
                    │              │                │
        ┌───────────▼───┐  ┌───────▼────────┐  ┌────▼──────────────────┐
        │ Knowledge RAG │  │ Text-to-SQL    │  │ LangGraph support     │
        │ per-shop KB   │  │ guard + RO DB  │  │ agent: classify →     │
        │ hybrid search │  │ replica only   │  │ order status | refund │
        └───────┬───────┘  └───────┬────────┘  │ (human interrupt)     │
                │                  │           └────┬──────────────────┘
        ┌───────▼────────┐ ┌───────▼────────┐ ┌─────▼─────────────────┐
        │ pgvector       │ │ Postgres       │ │ pretail order API     │
        │ (shop_id, kb)  │ │ read replica   │ │ (session-auth, owner  │
        └────────────────┘ └────────────────┘ │ checked per call)     │
                                              └───────────────────────┘
        LLM gateway: Anthropic · vLLM / Azure OpenAI · Ollama (dev)
        Observability: Prometheus /metrics (internal), JSON logs with request id
        Delivery: CI (lint, tests with live pgvector, bandit, pip-audit) → image → k8s rollout
```

### 2.1 Why this shape

- **Stateless API pods.** All state lives in Postgres (vectors, metadata) or in the upstream
  system (orders). Any pod can serve any request, so autoscaling (HPA) and rolling deploys are
  simple. Conversation memory for the agent goes into a LangGraph checkpointer backed by Postgres
  (the code injects it; the default is in-memory for tests).
- **One data plane, many shops.** Each request carries a tenant identity (a shop). Every vector
  query and every KB path is scoped by that identity. Implemented in `tenancy.py` and
  `knowledge_base.py`. Cross-tenant isolation is tested in `tests/test_api_security.py`.
- **The model sits behind a gateway.** The app depends on a small `ChatClient` protocol
  (`llm/base.py`), not on one vendor SDK. Swapping Anthropic for vLLM or Ollama is a configuration
  change, and the fallback path keeps answering with extracted passages if the model is down.

## 3. Technology by technology

### 3.1 RAG (retrieval-augmented generation)

**What it is.** The model answers from passages retrieved at question time, not from what it
memorised in training. The answer must cite its passages, and it must say "not found" when
nothing relevant exists.

**Pipeline.** Load → chunk → index (keyword and vector) → retrieve → gate → generate → cite.

**Why retrieval quality matters more than the model.** A strong model given the wrong passage
gives a confident wrong answer. So the work is in the retrieval stages.

**Implementation here.**
- Loaders for text, Markdown, PDF, DOCX, plus OCR for scanned pages (`loaders.py`,
  `integrations/ocr.py`).
- Chunking with overlap and stable per-document ids (`chunker.py`), so citations do not drift when
  another file is added.
- Hybrid retrieval: BM25 keyword scores and dense vectors, merged with Reciprocal Rank Fusion
  (`retriever.py`). Keyword search catches exact SKUs, order numbers and error codes that
  embeddings often blur. Dense search catches paraphrases.
- A **relevance gate** (`knowledge_base.py`). A passage passes only if enough of the question's
  content terms appear in it (coverage ≥ 0.5) or its cosine similarity is ≥ 0.55. Without this
  gate, a question that shares one common word with a document gets an answer from that document.
  The gate was added after a test showed that failure (see the README status notes).

**Connection to pretail.** Shop policies, product manuals, size charts and FAQs are indexed per
shop. A customer question about returns retrieves that shop's return policy only.

**Interview framing.** "I treat retrieval as the product. I measure it first with a golden set
(recall@k, MRR, refusal accuracy) and change the model only after retrieval passes."

### 3.2 Embeddings and vector search

**What it is.** An embedding model maps text to a vector; similar meaning gives nearby vectors. A
vector index finds the nearest ones quickly.

**Options and trade-offs.**

| Store | Good for | Trade-off |
|---|---|---|
| numpy (in repo) | Dev, tests, small KBs | Loads everything into memory |
| pgvector | Multi-tenant SaaS that already runs Postgres: one backup, one access model, SQL filters | Tuning HNSW (`m`, `ef_construction`, `ef_search`) |
| Qdrant | Dedicated vector service, rich payload filters | One more system to run |
| Azure AI Search | Managed, hybrid search built in, Azure networking | Vendor lock-in, per-index cost |

**Implementation here.** A `VectorStore` protocol with four adapters (`vectorstores/`).
- pgvector uses an HNSW index with cosine distance, and every query filters on `tenant_id` and
  `kb` (`pgvector_store.py`). **Live-tested** against Postgres 16 with pgvector 0.6.0.
- Qdrant uses payload-indexed filters (`qdrant_store.py`). Tested with the in-memory client.
- Azure AI Search uses an HNSW vector profile and an OData filter with escaped literals. Score
  conversion maps cosine to the (1+cos)/2 range. **Tested with a fake client only.**

**Connection to pretail.** Store `shop_id` as a filter column on every row, and build the index
per shop or per KB. The filter is applied in the database, not in application code after the
fact.

**Interview framing.** "Filters are applied at the index query, so a wrong filter returns nothing
rather than someone else's data. I would add a test that a query for shop A never returns shop B's
chunks, which the existing tenant tests cover for this codebase."

### 3.3 Hybrid search and reranking

Keyword scores and vector scores live on different scales, so they are fused by rank, not added
together. RRF uses `1 / (k + rank)` with k = 60 (`retriever.py`). The next production step is a
cross-encoder reranker over the top 20 to 50 candidates; it is documented, not built here, because
it needs a model-serving decision.

### 3.4 LangChain and LangGraph

**LangChain** supplies components: model wrappers, retrievers, document types, tool interfaces.
**LangGraph** runs stateful workflows as graphs with explicit nodes, edges and checkpoints.

**When to use which.** A single retrieve-then-answer call does not need LangGraph. A workflow with
branches, tool calls, a human approval step, and resumption after a crash does.

**Implementation here.**
- `integrations/langchain_adapter.py` exposes the knowledge base as a LangChain `BaseRetriever`, so
  any LangChain chain can use it with source metadata and scores intact. **Tested.**
- `agent/graph.py` builds a LangGraph support agent:
  `classify → knowledge | order_status | refund_review → refund`.
  - `refund_review` calls `interrupt()`. The graph stops and waits for an approval payload, so a
    person approves the money movement. This is the main safety property of the design.
  - The `refund` node runs only after approval, and only on a non-empty set of lines.
  - The checkpointer is injected, so production can use a Postgres-backed checkpointer.
- **Tested** with an in-memory checkpointer and a fake order client.

**Connection to pretail.** The customer assistant can look up an order and start a return. It
cannot issue a refund by itself. The staff app holds the approval step.

**Interview framing.** "The graph makes the human-approval step structural. The refund node is not
reachable without the interrupt being resumed with an approval. I tested that path, not only the
happy path."

### 3.5 Pydantic v2

**What it is.** Typed models that validate data at runtime and produce clear errors.

**Where it is used here.**
- `config.py`: `pydantic-settings` reads environment variables into a typed `Settings`. Invalid
  values fail at startup, not at the first request.
- `api.py`: request and response models.
- `agent/schemas.py`: `Route`, `OrderStatus`, `RefundRequest`, `RefundLine`. Constraints live in
  the schema: order id pattern, quantity 1 to 1000, at most 100 lines, reasons with no control
  characters.
- `llm/structured.py`: the model's JSON output is validated against a schema. On failure, the
  validation error goes back to the model for one repair attempt, then the call fails cleanly.

**Interview framing.** "Models are the boundary. Anything that comes from a model or a customer is
validated before it reaches a tool. A refund request that does not match the schema never reaches
the order API."

### 3.6 LLM providers and fallback

**Adapters.** Anthropic (the default path), Ollama (`/api/chat`, for local development and private
deployments), and an OpenAI-compatible adapter (vLLM, or the Azure OpenAI gateway). All implement
`ChatClient` (`llm/`).

**Fallback.** If the model call fails, the answer is built from the retrieved passages and labelled
`extractive-fallback`. The user still gets a sourced answer, and the logs record the failure
(`llm_fallback` event). This matters more than it sounds: model outages become degraded answers,
not errors.

**Connection to pretail.** Use a self-hosted vLLM for high-volume customer chat where cost per
token matters, and a hosted model for staff-facing analysis. The gateway makes that a config
choice.

### 3.7 Text-to-SQL, with guardrails

**What it is.** The model writes SQL from a question, and the database runs it.

**Why it is dangerous.** The model can produce `DROP`, a cross-tenant join, or an expensive scan.

**Guardrails implemented (`text_to_sql/`).**
1. `guard.py` parses the SQL with `sqlglot`. It accepts one `SELECT` statement only, rejects
   forbidden node types (writes, DDL, `COPY`, multiple statements), allows only listed tables, and
   forces a `LIMIT`.
2. The executor opens the database read-only. SQLite uses `mode=ro`. Postgres uses a
   `READ ONLY` transaction and a `statement_timeout`.
3. Production should also use a read-only role on a read replica, and row-level security keyed on
   the shop. The code does not replace those; it is defence in depth.

**Connection to pretail.** "Which SKUs fell below reorder level" runs against a replica, scoped to
the requesting shop's schema or `shop_id`.

**Interview framing.** "I don't trust the model to be safe. I parse the SQL, check it against an
allowlist, run it read-only with a timeout, and enforce the limit in code."

### 3.8 Classical ML: forecasting and anomaly detection

Not everything needs an LLM. Demand forecasting and stock anomalies are numerical problems.

- `ml/forecast.py`: Holt's linear exponential smoothing, with the smoothing parameters chosen by
  grid search on a holdout window. It is simple, explainable, and fits short retail series.
- `ml/forecast.py`: anomaly detection with a robust z-score based on the median absolute deviation,
  so one spike does not hide the others.

**Connection to pretail.** The existing `demandForecastService.js` uses a 14-day average with no
ML. The replacement path is the Holt forecast, with the holdout error reported next to the
forecast so staff can see when it is unreliable. Model choice should follow the error on the
shop's own history, not on a general preference for a fancier method.

### 3.9 Observability

- Prometheus counters and histograms on `/metrics` (questions, ingested documents, rate-limited
  requests, ask latency) (`observability.py`).
- A request-id middleware, and JSON event logs for ingestion, fallbacks and errors.
- At the edge, `/metrics` is blocked, so metrics stay internal (`deploy/nginx/nginx.conf`).
- Production additions, not built here: OpenTelemetry traces across the retriever, the model call
  and the tool call, and a dashboard per tenant.

### 3.10 Evaluation

Retrieval and refusal are measured with a golden set (`evaluation.py`, `evaluation/`). The report
gives recall@k, MRR, refusal accuracy and p50 latency.

**What was run.** The bundled set has 9 questions over 5 sample documents. It is a smoke test that
checks the harness works and that the gate refuses unrelated questions. It is **not** a benchmark.
A real evaluation needs a few hundred questions taken from real shop traffic, labelled by staff.

**Interview framing.** "The first thing I'd build for a new shop is the golden set, because it
tells me whether a model or chunking change helped. Without it, every change is a guess."

### 3.11 Security

- **Tenant keys** are stored as SHA-256 digests (`RAG_TENANT_KEYS`), compared with `hmac`. The
  plaintext key never sits in configuration. `python -m rag_generator hash-key` creates digests.
- **Rate limiting** per tenant (`ratelimit.py`) and per IP at the edge.
- **Upload validation**: size, count, file type, and safe filenames (`security.py`).
- **Path containment**: knowledge-base names are checked so they cannot escape the data directory.
- **Containers**: non-root user, read-only root filesystem, dropped capabilities, and
  `RuntimeDefault` seccomp in the Kubernetes manifest (`deploy/k8s/rag-api.yaml`).
- **CI**: bandit, pip-audit, ruff, tests against a live pgvector service.

**Issues found in the pretail repositories** (for the security discussion; no pretail code was
changed):
- `POST /api/voice-agent/customer/identify` has no authentication, and it returns customer id, name,
  phone and email for a phone-number match. A customer lookup by phone number should require the
  shop's session, and the response should be minimal.
- The frontend repository tracks a `production.env` with populated secrets. Those values should be
  treated as exposed and rotated, and the file removed from history.
- The backend's Dockerfiles use Node 18, while `package.json` requires Node 22.17 or later.

### 3.12 Delivery and operations

- **Container**: a slim Python base image, non-root user, pinned dependency ranges.
- **Compose** (`docker-compose.yml`): the local production-like stack: API, Postgres with pgvector,
  Qdrant, Ollama, and Nginx.
- **Kubernetes** (`deploy/k8s/`): Deployment with readiness and liveness probes, HPA, PDB and
  ConfigMap. Secrets come from a secret manager, and the template is in
  `secrets.example.yaml`.
- **Rollout**: rolling update with `maxUnavailable: 0`. Migrations must be backward compatible so
  old and new pods can run together.
- **n8n** (`integrations/n8n/`): a webhook workflow that calls the ask endpoint, for teams that
  automate around the assistant.

These are designed and validated as YAML. They were not run on a cluster in this environment.

### 3.13 Snowflake and data warehouses

`integrations/snowflake_source.py` loads documents from a curated Snowflake view. Use a dedicated
role with `SELECT` on that view only. Table and column names come from configuration, never from
user input. The loader is tested with a fake cursor.

---

## 4. Decisions and their reasons (answers to "why")

1. **Why hybrid retrieval?** Exact identifiers (SKUs, order numbers, error codes) defeat pure
   embeddings. Keyword search covers them, and fusion avoids tuning two score scales by hand.
2. **Why a relevance gate before generation?** A model asked a question with no supporting passage
   will produce an answer. The gate makes "not found" a deterministic outcome that does not depend
   on the model's honesty.
3. **Why pgvector first for pretail?** The product already runs Postgres. Keeping vectors there
   reduces operations, uses the existing backups and access controls, and lets SQL filters express
   tenancy.
4. **Why human approval for refunds?** A wrong refund is a money loss that a prompt cannot prevent.
   The interrupt is enforced by the graph, not by the model's instructions.
5. **Why parse SQL instead of trusting the prompt?** Prompts are not a security boundary. A parser
   and a read-only connection are.
6. **Why a fallback answer?** An outage should degrade quality, not availability.
7. **Why stateless pods?** So the platform can scale and roll out without sticky sessions.

## 5. Interview question bank, with answer shapes

Each answer below follows the same order: the point, the reasoning, one concrete design, and how it
connects to pretail. Use only the parts you can back with your own work.

**"How does RAG work, and where would you use it in a retail product?"**
Point: RAG answers from retrieved passages so the answer can be checked. Reasoning: retrieval
quality decides correctness more than the model. Design: per-shop knowledge base with a relevance
gate and citations. Pretail: return policies and product manuals per shop.

**"How do you keep one shop's data away from another?"**
Point: the tenant is checked at the edge, and every query is filtered in the database. Design:
hashed tenant keys, `tenant_id` on every vector row, and tests that a query for one tenant never
returns another's chunks.

**"Your model is wrong sometimes. How do you know?"**
Point: measure retrieval and refusal separately, on a labelled golden set. Design: recall@k, MRR,
and refusal accuracy in CI. Pretail: staff-labelled questions from real chats.

**"Should this agent be allowed to issue refunds?"**
Point: not without a person approving. Design: a LangGraph interrupt before the refund node. The
agent proposes; the staff approval resumes the graph; the refund call validates the schema first.

**"How would you take this from prototype to production?"**
Point: the risks are retrieval quality, tenant isolation, cost, and the money path, in that order.
Design: the golden set and CI gates first, then tenancy and rate limits, then observability, then
autoscaling. Items not yet built are listed as next steps, not claimed.

**"What would you not trust an LLM to do?"**
Point: anything that writes money, touches another tenant's data, or runs unbounded SQL. Design:
validation, allowlists, read-only connections, and approvals outside the model.

## 6. Next steps, in priority order

1. Build a golden set from real shop questions (a few hundred items), and gate changes on it.
2. Add a cross-encoder reranker over the top candidates, and measure it on the golden set.
3. Move the agent's conversation state to a Postgres checkpointer, and add per-tenant tracing.
4. Replace the in-process rate limiter with a shared store (Redis) once there is more than one
   replica pool.
5. Add the pretail order-tool contract tests against a staging API before any refund flow ships.
6. Authenticate the pretail customer-identify endpoint and reduce its response to what the caller
   needs.
