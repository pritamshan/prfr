# prfr: an AI operations assistant that answers from live data and respects who is asking

I built prfr so a sales, support or admin person can ask about their clients in plain English and get an answer in seconds, pulled from the real database, limited to what their role is allowed to see and do.

![Python](https://img.shields.io/badge/Python-3.11-black)
![FastAPI](https://img.shields.io/badge/FastAPI-async-black)
![LLM](https://img.shields.io/badge/LLM-gpt--oss--120b%20on%20Groq-black)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-black)
![Redis](https://img.shields.io/badge/Redis-7-black)
![Keycloak](https://img.shields.io/badge/Auth-Keycloak%2024-black)
![Docker](https://img.shields.io/badge/Docker-Compose-black)

![Asking questions in prfr](docs/recordings/01-ask-questions.webp)

*Real recording of the running app. Waiting time is trimmed. [Watch as MP4](docs/recordings/01-ask-questions.mp4)*

---

## If you only have 30 seconds

| Question | Answer |
|---|---|
| **What is it?** | A chat assistant for a company's operations team. The demo company is a wholesale clothing distributor. All data is made up. |
| **What makes it more than a chatbot?** | The model cannot just talk. It has to call tools to read real data, and the code checks permission before every single tool call. |
| **What is inside?** | LLM tool-calling loop, retrieval-augmented answers, role-based access control, login with JWT, session memory, full logging of every request, a test suite and an evaluation set. |
| **How fast?** | In my recorded demo, answers came back in about 1.4 to 3.9 seconds. |
| **Can I run it?** | Yes. One `docker compose up` and a free-to-create Groq API key. [Steps below](#run-it-yourself). |

---

## The problem

When a customer calls about a late shipment or a bad batch, the person on the phone has to find the account, find the open issues, check the deadline, read the history and decide what to do next. That is many screens and a lot of clicking.

Putting an AI chat on top sounds easy. The hard part is everything around it:

- **It must not invent facts.** A made-up deadline is worse than no answer.
- **It must not leak accounts.** A salesperson should see their own customers, not everyone's.
- **It must not change data just because someone asked nicely.** Permission has to live in code, not in a prompt.
- **Someone must be able to check what it did.** Every question, tool call and error needs a record.

prfr is my answer to those four.

## Who can use it

| User | What they get | Example question |
|---|---|---|
| **Sales** | Their own accounts, open issues, history, suggested next steps. Read only. | *"What are the open issues for Lanternfield Outfitters?"* |
| **Support** | Issue work across customers, and can close or reopen issues. No full customer profiles. | *"Update the parka zipper failure issue for Copperline Emporium to Closed."* |
| **Admin / Ops lead** | Everything, plus usage and observability dashboards. | *"Give me an executive summary for Lanternfield Outfitters."* |

The same pattern fits any team with accounts, tickets and roles: logistics, customer success, insurance claims, IT help desks, field service.

---

## See it work

### 1. Log in, then ask

<table>
<tr>
<td width="50%"><img src="docs/screenshots/login.png" alt="Login page"><br><b>Login</b> through Keycloak</td>
<td width="50%"><img src="docs/screenshots/home.png" alt="Home screen"><br><b>Home</b> with suggested questions</td>
</tr>
<tr>
<td><img src="docs/screenshots/my-customers.png" alt="List of assigned customers"><br><b>"What are the customers I handle?"</b></td>
<td><img src="docs/screenshots/open-issues.png" alt="Open issues table"><br><b>Open issues</b> with severity, owner and deadline</td>
</tr>
<tr>
<td><img src="docs/screenshots/history.png" alt="Issue history table"><br><b>Full history</b> of one issue</td>
<td><img src="docs/screenshots/activity-log.png" alt="Session activity log"><br><b>Activity log</b> showing which tools ran</td>
</tr>
</table>

Every answer card shows the tools that were called, the record IDs it used and how long it took.

### 2. Ask what to do next

![Asking for a recommended next action](docs/recordings/02-recommend-next-action.webp)

The assistant reads the open issues, then calls a second, specialised LLM step with its own operations rulebook: classify the problem, set a time window by risk, pick an owner, explain why. [Watch as MP4](docs/recordings/02-recommend-next-action.mp4)

### 3. Access control: another person's account

![A sales user asking about an account that is not theirs](docs/recordings/03-access-control.webp)

Kate (sales) asks about Copperline Emporium, which belongs to a colleague. The search is scoped to Kate's own accounts, so nothing comes back. [Watch as MP4](docs/recordings/03-access-control.mp4)

### 4. Support closes an issue from the chat

![A support user closing an issue](docs/recordings/04-support-closes-issue.webp)

Jack (support) is allowed to do this. The assistant finds the customer, finds the issue, updates the status, writes a note into the history and confirms. [Watch as MP4](docs/recordings/04-support-closes-issue.mp4)

### 5. Admin sees everything that happened

![Admin dashboards and observability](docs/recordings/05-admin-observability.webp)

[Watch as MP4](docs/recordings/05-admin-observability.mp4)

<table>
<tr>
<td width="50%"><img src="docs/screenshots/exec-summary.png" alt="Executive summary"><br><b>Executive summary</b></td>
<td width="50%"><img src="docs/screenshots/usage-dashboard.png" alt="Usage dashboard"><br><b>Usage</b>: sessions and tokens per user</td>
</tr>
<tr>
<td><img src="docs/screenshots/observability-tool-calls.png" alt="Tool call log"><br><b>Every tool call</b>, with status and latency</td>
<td><img src="docs/screenshots/tool-call-detail.png" alt="Tool call detail"><br><b>Drill down</b> into input and output</td>
</tr>
</table>

---

## How it works

### Architecture

```mermaid
flowchart LR
    U["Browser UI<br/>vanilla JS"] -->|"1. log in"| API["FastAPI app"]
    API -->|"password / refresh grant"| KC["Keycloak<br/>users and roles"]
    U -->|"2. question + JWT"| API
    API --> AG["Agent loop"]
    AG <-->|"messages and tool requests"| LLM["Groq API<br/>gpt-oss-120b<br/>fallback gpt-oss-20b"]
    AG --> GATE{"Role check<br/>before every tool"}
    GATE -->|allowed| TOOLS["11 tools"]
    GATE -->|refused| LOG
    TOOLS <--> PG[("PostgreSQL<br/>business data")]
    TOOLS --> SKILL["Next-action skill<br/>second LLM call"]
    SKILL <--> LLM
    API <-->|"short-term memory"| RD[("Redis")]
    AG --> LOG[("PostgreSQL<br/>traces, tool calls,<br/>tokens, errors")]
    API -.->|"optional"| OT["OpenTelemetry collector"]
```

### Orchestration: one question, start to finish

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant A as API
    participant R as Redis
    participant G as Agent
    participant M as LLM
    participant D as Database
    U->>A: Question + JWT
    A->>A: Verify token signature, read role
    A->>R: Load compact history
    A->>G: Run one turn
    loop Up to 10 tool rounds
        G->>M: Conversation + tool definitions
        M-->>G: "Call this tool with these arguments"
        G->>G: Is this role allowed?
        alt Allowed
            G->>D: Run the tool
            D-->>G: Real rows
        else Refused
            G->>D: Log the refusal
            G-->>M: Why, and who to ask instead
        end
    end
    M-->>G: Final answer
    G-->>A: Answer, sources, tools used, latency
    A->>R: Save a short summary of the turn
    A->>D: Save the full trace
    A-->>U: Answer card
```

---

## The AI engineering

### Is this RAG?

Yes in the sense that matters: the model **retrieves** real records first and **generates** its answer from them. It does it through **tool calling over SQL**, not through embeddings and a vector database.

I chose that on purpose. Customers, issues, deadlines and statuses are structured data. For "which issues are open for this account", an exact query is better than a similarity search. Vector search would make sense later for long free-text notes or documents.

### Is it multi-agent?

No. It is **one agent with a tool loop**, plus **one specialist skill**: the next-action advisor, which is a separate LLM call with its own prompt. I kept it that way because the job did not need more.

### What I did to keep it honest and reliable

| Problem | What prfr does |
|---|---|
| Model answers without looking anything up | If no tool was used, it gets **one nudge** to fetch live data before the answer is accepted |
| Model keeps calling tools forever | Hard cap of **10 tool rounds** per turn |
| Old answers going stale in memory | Redis keeps only a **short summary** (tools, record IDs, risk level), not the old answer, so facts are fetched again |
| User types a name wrong or backwards | Word-based fuzzy search, so *"Fable & Fern"* still finds *Fern & Fable* |
| Provider is busy or rate limited | Retries with backoff, then switches to a **smaller backup model** |
| Being locked to one LLM provider | The rest of the app talks to one small wrapper. I moved it from Gemini to Groq **without touching the agent loop** |
| Unsafe HTML from model output | Markdown is sanitised with DOMPurify before it reaches the page |

---

## Access control

Login is handled by Keycloak. The API checks the token signature (RS256) and reads the role from it. Then **code**, not the prompt, decides which tools can run.

| Tool | Sales | Support | Admin |
|---|:-:|:-:|:-:|
| `search_customers` | ✅ | ✅ | ✅ |
| `list_assigned_customers` | ✅ | ❌ | ✅ |
| `get_customer_profile` | ✅ | ❌ | ✅ |
| `get_customer_issue_context` | ❌ | ✅ | ✅ |
| `get_open_issues` | ✅ | ✅ | ✅ |
| `get_all_open_issues` | ❌ | ❌ | ✅ |
| `get_issue_history` | ✅ | ✅ | ✅ |
| `recommend_next_action` | ✅ | ✅ | ✅ |
| `update_issue_status` | ❌ | ✅ | ✅ |
| `create_next_action` | ❌ | ❌ | ✅ |
| `update_customer_profile` | ❌ | ❌ | ✅ |

On top of the role, a salesperson's customer search, profile, issue and history lookups are limited to accounts they own.

## Observability

Every turn is recorded in PostgreSQL:

- the question, the answer and the sources behind it
- each tool call with input, result summary, success and latency
- each model call with token counts
- every error and every refused action

Admins can filter by user, role, department, text and date, and open a whole session as one thread. OpenTelemetry spans can be sent to any OTLP collector.

---

## Tech stack

| Layer | Technology |
|---|---|
| **LLM** | Groq API, `openai/gpt-oss-120b`, backup `openai/gpt-oss-20b` |
| **Agent** | Hand-written tool-calling loop (no agent framework), tool schemas defined with MCP types |
| **Backend** | Python 3.11, FastAPI, Uvicorn, async end to end, Pydantic v2, httpx |
| **Database** | PostgreSQL 16 with asyncpg |
| **Memory** | Redis 7, expiring session keys |
| **Auth** | Keycloak 24, OpenID Connect, JWT, role-based access control |
| **Observability** | Custom trace tables, admin dashboards, OpenTelemetry |
| **Frontend** | HTML, CSS and vanilla JavaScript with a custom pixel theme, marked, DOMPurify |
| **Testing** | pytest, pytest-asyncio, an end-to-end evaluation runner |
| **Running it** | Docker, Docker Compose with health checks |

**Skills this project shows:** LLM application development · agentic tool calling · retrieval-augmented generation · prompt design · LLM evaluation · API design · async Python · SQL schema design · authentication and authorisation · observability · containerisation.

---

## Testing and evaluation

**Tests:** the pytest suite covers the agent loop (with a stand-in model), role rules, session memory, answer formatting, prompts and the database tools.

**Evaluation:** seven real questions sent to the running app, checking that the right tools were called and the forbidden ones were not.

| # | Role | Question (short) | Latest run on Groq |
|---|---|---|:-:|
| 0 | Sales | List my customers | ✅ |
| 1 | Sales | Try to create an action | ✅ |
| 2 | Support | Close an issue | ✅ |
| 3 | Support | Try to create an action | ✅ |
| 4 | Admin | Executive summary | ❌ |
| 5 | Admin | Current risk | ❌ |
| 6 | Admin | What should we do | ❌ |

**4 of 7 pass.** The three misses have the same cause: the model answers without fetching the issue history that the test expects. I left the result here because finding this is the whole point of having an evaluation.

---

## Run it yourself

You need Docker and a [Groq API key](https://console.groq.com).

```bash
cp .env.example .env
cp keycloak.env.example keycloak.env
```

In `.env` set:

```
GROQ_API_KEY=your_key
KEYCLOAK_CLIENT_SECRET=prfr-secret
```

In `keycloak.env` choose any admin username and password. Then:

```bash
docker compose up --build
```

Open **http://localhost:8001**. The first start takes a few minutes while Keycloak gets ready.

| Login | Person | Role |
|---|---|---|
| `kate` | Kate Wood | Sales |
| `emma` | Emma Brooks | Sales |
| `jack` | Jack Turner | Support |
| `james` | James Miller | Admin |

Password for all four: `password`. These are local demo credentials only, not for production.

## Project layout

```
app/
  agent/          agent loop, LLM wrapper, system prompt, answer formatting
  api/            HTTP endpoints
  auth/           token verification and role rules
  memory/         Redis session memory
  observability/  logging, tracing, cost calculation
  skills/         next-action advisor and its rulebook
  static/         the web UI
  tests/          pytest suite and evaluation cases
mcp_server/       tool schemas and tool handlers
db/               schema and demo data
keycloak/         demo realm with users and roles
```

## What I would build next

- Make the model fetch issue history for risk and summary questions, and get the evaluation to 7 of 7
- Apply the account-ownership check to `recommend_next_action` as well
- Update the database tool tests to match the current tool registry
- Serve the tools over a real MCP transport (today the app calls them in-process)
- Add Groq prices so the dashboard shows cost, not $0
- Add vector search for long free-text notes

---

## Ask me about

I am happy to go deep on any part of it: why tool calling instead of a vector database, where the permission check sits and why it is not in the prompt, how the agent loop handles a refused tool, how I swapped LLM providers, what the evaluation caught, and what I would change before putting it in front of real users.
