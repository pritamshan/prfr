-- prfr Operations Assistant — PostgreSQL schema
--
-- Matches the column names, types, keys, constraints and indexes that the
-- application code (mcp_server/tools/*, app/observability/logging.py) queries.
-- Intended for a fresh, empty database (PostgreSQL 13+; tested target is 16).

-- gen_random_uuid() is used for every UUID primary key default.
CREATE EXTENSION IF NOT EXISTS "pgcrypto";


-- ---------------------------------------------------------------------------
-- Business data
-- ---------------------------------------------------------------------------

-- Customer accounts. account_owner_email is the field that scopes what a
-- sales_user may see (it must equal the email claim in their login token).
CREATE TABLE customers (
  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name                TEXT NOT NULL UNIQUE,
  industry            TEXT,
  tier                TEXT NOT NULL,
  account_owner       TEXT,
  account_owner_email TEXT,
  support_owner       TEXT,
  region              TEXT,
  contract_status     TEXT,
  renewal_date        DATE,
  created_at          TIMESTAMP DEFAULT now(),
  updated_at          TIMESTAMP DEFAULT now()
);

-- Operational issues raised for a customer. Status is deliberately binary.
CREATE TABLE issues (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  customer_id  UUID NOT NULL REFERENCES customers(id),
  title        TEXT NOT NULL,
  description  TEXT,
  status       TEXT NOT NULL CHECK (status IN ('Open', 'Closed')),
  severity     TEXT NOT NULL,
  priority     TEXT NOT NULL,
  owner_team   TEXT,
  assigned_to  TEXT,
  sla_due_at   TIMESTAMP,
  created_at   TIMESTAMP DEFAULT now(),
  updated_at   TIMESTAMP DEFAULT now(),
  closed_at    TIMESTAMP NULL
);

-- Timeline entries for an issue (investigation notes, customer updates,
-- status changes written by update_issue_status, resolutions).
CREATE TABLE issue_updates (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  issue_id     UUID NOT NULL REFERENCES issues(id),
  author       TEXT NOT NULL,
  author_role  TEXT NOT NULL,
  update_type  TEXT NOT NULL,
  content      TEXT NOT NULL,
  created_at   TIMESTAMP DEFAULT now()
);

-- Follow-up actions assigned against an issue (written by create_next_action).
CREATE TABLE next_actions (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  issue_id     UUID NOT NULL REFERENCES issues(id),
  action_text  TEXT NOT NULL,
  rationale    TEXT,
  status       TEXT NOT NULL DEFAULT 'Pending',
  created_by   TEXT,
  assigned_to  TEXT,
  due_at       TIMESTAMP,
  created_at   TIMESTAMP DEFAULT now(),
  updated_at   TIMESTAMP DEFAULT now()
);

-- Mapping of Keycloak subjects to roles. Kept for parity with the original
-- design; the current application code does not read or write this table.
CREATE TABLE user_roles (
  id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  keycloak_subject  TEXT NOT NULL UNIQUE,
  email             TEXT NOT NULL,
  role              TEXT NOT NULL,
  created_at        TIMESTAMP DEFAULT now()
);


-- ---------------------------------------------------------------------------
-- Durable observability data (written by app/observability/logging.py)
-- ---------------------------------------------------------------------------

-- One row per tool call made by the agent.
CREATE TABLE tool_call_logs (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id      TEXT,
  request_id      TEXT NOT NULL,
  user_id         TEXT,
  tool_name       TEXT NOT NULL,
  input_json      JSONB,
  output_summary  TEXT,
  success         BOOLEAN NOT NULL,
  latency_ms      INT,
  error_message   TEXT,
  created_at      TIMESTAMP DEFAULT now()
);

-- One row per completed chat turn.
CREATE TABLE agent_traces (
  id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id         TEXT,
  request_id         TEXT NOT NULL,
  user_id            TEXT,
  user_query         TEXT,
  agent_response     TEXT,
  tools_used         JSONB,
  role_checked       TEXT,
  grounding_sources  JSONB,
  latency_ms         INT,
  created_at         TIMESTAMP DEFAULT now()
);

-- One row per chat session. session_id is the conflict target of the
-- INSERT ... ON CONFLICT (session_id) upsert in ensure_session().
CREATE TABLE agent_sessions (
  session_id        TEXT PRIMARY KEY,
  user_id           TEXT NOT NULL,
  user_email        TEXT NOT NULL,
  user_role         TEXT NOT NULL,
  department        TEXT NOT NULL,
  started_at        TIMESTAMP NOT NULL DEFAULT now(),
  ended_at          TIMESTAMP NULL,
  last_activity_at  TIMESTAMP NOT NULL DEFAULT now()
);

-- One row per model call, with token usage and computed cost.
-- Must reference an existing session (the /chat route creates it first).
CREATE TABLE llm_call_logs (
  id                           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id                   TEXT NOT NULL REFERENCES agent_sessions(session_id),
  request_id                   TEXT NOT NULL,
  user_id                      TEXT NOT NULL,
  user_email                   TEXT NOT NULL,
  user_role                    TEXT NOT NULL,
  model_name                   TEXT NOT NULL,
  purpose                      TEXT NOT NULL,
  input_tokens                 INT NOT NULL,
  output_tokens                INT NOT NULL,
  cache_creation_input_tokens  INT NOT NULL DEFAULT 0,
  cache_read_input_tokens      INT NOT NULL DEFAULT 0,
  total_tokens                 INT NOT NULL,
  cost_usd                     NUMERIC(12, 6) NOT NULL DEFAULT 0,
  created_at                   TIMESTAMP NOT NULL DEFAULT now()
);

-- Every failure path (auth, api, tool, rbac, llm, agent) lands here.
-- session_id is optional because login failures have no session yet.
CREATE TABLE error_logs (
  id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id     TEXT,
  request_id     TEXT,
  user_id        TEXT,
  user_email     TEXT,
  user_role      TEXT,
  department     TEXT,
  error_scope    TEXT NOT NULL,
  error_message  TEXT NOT NULL,
  error_details  JSONB,
  created_at     TIMESTAMP NOT NULL DEFAULT now()
);


-- ---------------------------------------------------------------------------
-- Indexes for the admin observability views (filter by session, newest first)
-- ---------------------------------------------------------------------------

CREATE INDEX idx_tool_call_logs_session_created_at
  ON tool_call_logs(session_id, created_at DESC);

CREATE INDEX idx_agent_traces_session_created_at
  ON agent_traces(session_id, created_at DESC);

CREATE INDEX idx_llm_call_logs_session_created_at
  ON llm_call_logs(session_id, created_at DESC);

CREATE INDEX idx_error_logs_session_created_at
  ON error_logs(session_id, created_at DESC);

CREATE INDEX idx_error_logs_scope_created_at
  ON error_logs(error_scope, created_at DESC);
