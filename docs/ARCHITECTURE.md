# Architecture

This describes the code as audited at commit `c93bac2`, then where Phase 1 and later phases take it.
For what's actually finished, see [ROADMAP_AND_STATUS.md](ROADMAP_AND_STATUS.md).

## Audit baseline (commit c93bac2, 5 November 2026)

| Check | Result |
|---|---|
| Automated tests | 116 passed, no API calls |
| `ruff` | 13 findings under the audit's first settings, none blocking |
| `mypy` | Could not run until package paths were configured |
| `pip-audit` on the API requirements | No known vulnerabilities |
| Facts in answers, keyword check | 20 / 20 |
| Correct refusals | 5 / 5 |
| Right policy file retrieved | 20 / 20 |
| RAGAS faithfulness, context recall, context precision | 1.000, 1.000, 0.890 |
| Docker | Not installed on the development PC, so container files can't be run there |

### Is the old evaluation a real measure?

Only partly:

- **Labels are at file level.** The old chunking also scored 20 / 20, so this check can't separate good retrieval from bad.
- **The set is small and easy.** There are 25 questions, mostly single facts, and no follow-up, multi-hop or conflict cases.
- **The answerer grades itself.** RAGAS was judged by the same Gemini model that writes the answers.
- **Thresholds were tuned on the test data.** The 0.42 distance limit and the keyword and reranker weights were chosen using questions that also measure them.
- **Latency wasn't measured.**

## Current architecture

```mermaid
flowchart TB
    subgraph Indexing
        P["33 Markdown policies"] --> C["Heading chunker"] --> S["Compare with stored text"]
        S --> E["Gemini embeddings<br>new and edited sections only"] --> DB[("PostgreSQL + pgvector<br>LangChain tables")]
        S --> X["Delete removed sections"] --> DB
    end
    subgraph Answering
        U["Streamlit or Slack"] --> A["FastAPI<br>key, rate limit, logging"]
        A --> R["Rewrite follow-up"] --> Q["Vector + keyword search"]
        Q --> F["Distance limit, lead-in and duplicate filters"] --> M["Weighted score + MMR"]
        M --> G["Gemini answer"] --> T{"Exact refusal text?"}
        T -- yes --> N["No sources"]
        T -- no --> Y["All retrieved sections as sources"]
    end
    DB -.-> Q
    AD["Admin screen and endpoints"] --> S
```

### Audit findings

| Area | Finding | Severity |
|---|---|---|
| Configuration | Company name, HR email, branding, models and thresholds were hardcoded | High |
| Abstention | One distance limit, measured on 13 questions and tied to one embedding model | High |
| Answers | Refusal detected by exact string match | High |
| Citations | Sources list everything retrieved, not what the answer used | High |
| Evaluation | See above | High |
| Schema | Only LangChain's tables, with no migrations or `tenant_id` | Medium |
| Metadata | Version and effective date are dropped by the chunker, and there's no category | Medium |
| Dependencies | `requirements.txt` was only partly pinned | Medium |
| CI | Tests only, with no lint, types or vulnerability scan | Medium |
| Security | One shared API key, no user identity, in-memory rate limits | Medium (Phase 4) |
| Performance | Sequential scan of all vectors, and `to_tsvector` computed per row on each search | Low at 539 chunks |
| Docs | The intern guide names `router.py` and `tests/integration/`, which don't exist | Low |

### Component decisions

| Component | Decision | Reason |
|---|---|---|
| Heading chunker | Keep, extend | Best part of the system. Now also records version, effective date and category |
| LangChain `PGVector` tables | Keep | Working, and replacing them would mean re-embedding 539 chunks for no gain |
| FastAPI app and API key | Keep | Clean. Phase 4 adds real identity |
| Fixed distance limit | Keep as an option, add a confidence score | Tied to one embedding model, but needed for comparison |
| Weighted fusion + MMR | Keep as an option, add RRF | The brief's target flow uses RRF, and the choice should come from measurement |
| Exact-string refusal | Replace | Structured output is more reliable |
| Sources list | Replace | Only validated citations should appear |
| `app/config.py` constants | Refactor | Validated with Pydantic Settings, and the rest of the code keeps its names |
| Keyword evaluation and RAGAS | Replaced | Too weak alone, so `evaluation/run_eval.py` took over. The old files are in git history |
| `mini_rag.py` | Removed | Documented how the project started, and the app didn't use it. It's in git history |
| Intern guide | Removed | It described the first version. It's in git history |

## Target architecture

```mermaid
flowchart TB
    Q["Question + optional filters"] --> RW["Rewrite if follow-up"]
    RW --> V["pgvector search"]
    RW --> K["PostgreSQL full-text search"]
    V --> RRF["Fuse rankings"]
    K --> RRF
    RRF --> RK["Rerank<br>none, FlashRank or Cohere"]
    RK --> FD["Filter and deduplicate"]
    FD --> EV{"Enough evidence?"}
    EV -- no --> AB["Abstain with helpdesk message"]
    EV -- yes --> GEN["Generate structured answer<br>answered, answer, cited_chunk_ids"]
    GEN --> VAL{"Citations valid?"}
    VAL -- no --> AB
    VAL -- yes --> OUT["Answer + cited sections only"]
```

```mermaid
flowchart LR
    UI["Streamlit<br>Community Cloud"] --> API["FastAPI<br>Render, under 512 MB"]
    Slack["Slack bot"] --> API
    API --> DB[("Neon<br>pgvector + full-text search")]
    API --> LLM["Chat and embedding provider<br>Gemini by default"]
    API -. optional .-> CO["Cohere Rerank"]
```

## Phase 2 workflow

```mermaid
flowchart TB
    M["Message + stored chat"] --> U["Understand: intent, standalone question"]
    U -->|greeting| G["Fixed welcome"]
    U -->|out of scope| C{"Search also weak?"}
    C -->|yes| R["Polite refusal"]
    C -->|no| S
    U -->|policy question| S["Search"]
    S --> E{"Weak evidence?"}
    E -->|yes, first time| W["Reword the search"] --> S
    E -->|no| A["Answer with checked citations"]
    E -->|nothing found| B["Abstain"]
    U -->|personal data or action| T["Model picks a tool and arguments"]
    T -->|details missing| Q["Ask a question"]
    T -->|balance, payslip or ticket| X["Run the tool"]
    T -->|leave request| P["Check the rules, record as pending"]
    P --> H["Pause until the employee decides"]
    H -->|approve| X
    H -->|decline| N["Nothing changed"]
    X --> L["Audit log + fixed wording"]
```

The server decides who the employee is, not the model, and a request for information can never use a tool that changes records. A finished run leaves no checkpoint, so chats live only in the conversation tables.

## Phase 4 tenancy and security

```mermaid
flowchart TB
    UI["Chat and admin screens<br>st.login gets an ID token"] -- "Bearer token" --> AUTH
    BOT["Integration"] -- "per-organisation API key" --> AUTH
    AUTH["Who's calling?<br>Check signature, issuer, audience, expiry<br>Tenant comes from the account"] --> ROLE{"Role allowed?"}
    ROLE -- no --> R403["401 or 403"]
    ROLE -- yes --> LIMIT["Rate limit<br>client, organisation, everyone"]
    LIMIT --> REG["Workflow for this organisation only"]
    REG --> MASK["Mask personal data in the question"]
    MASK --> WF["LangGraph workflow"]
    WF --> LLM["Model<br>never sees masked data or other tenants"]
    WF --> TX["Each transaction:<br>SET LOCAL ROLE helpdesk_app<br>set_config app.tenant_id"]
    TX --> RLS[("PostgreSQL<br>Row-Level Security on every tenant table")]
```

Three walls keep organisations apart. **The caller can't choose a tenant**, because it comes from their verified
identity. **Each organisation has its own objects**, and a store refuses a tenant that isn't its own. **The database
refuses anyway:** each transaction runs as a role that Row-Level Security applies to, so a query that forgets its filter
sees only its own tenant's rows, or none if no tenant is set.

A few lookups have to cross tenants, so they run as the owner: finding a login's account, finding an API key's
organisation, writing audit entries, and counting rate limits. They're all in `app/auth/identity.py` and `app/auth/security.py`.

The self-service step that can use tools never sees retrieved text, and the answer step has no tools. So the worst a
poisoned policy can do is produce a wrong answer, with a citation pointing at the poisoned text.

## Phase 3 document flow

```mermaid
flowchart LR
    F["PDF, DOCX, TXT,<br>HTML or Markdown"] --> E["Validate and<br>extract to Markdown"]
    E --> D{"Same text<br>elsewhere?"}
    D -->|yes| R["Refuse"]
    D -->|no| V["New pending version<br>+ indexing job"]
    V --> A["Keep changed chunks<br>as superseded copies"]
    A --> B["Embed only what changed,<br>in rate-limited batches"]
    B -->|failure| J["Job failed: retry<br>carries on"]
    B -->|success| C["Version becomes current"]
```

Normal searches only see current chunks. A question about the past also searches superseded copies, and each is marked as old in the prompt.

Later phases add organisations, login and Row-Level Security (Phase 4), and observability (Phase 5).
