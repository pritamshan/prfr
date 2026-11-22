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
