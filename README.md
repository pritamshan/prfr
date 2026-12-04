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
