-- INACTIVE REVIEW MATERIAL. Do not run this automatically or against production.
-- A separately authorized staging administrator must provision a dedicated
-- NOLOGIN owner and non-owner runtime role with no inherited broad privileges.
-- This file intentionally does not create roles or modify any grants.
BEGIN;
CREATE SCHEMA qa_owner_ledger AUTHORIZATION qa_owner_ledger_owner;
SET LOCAL ROLE qa_owner_ledger_owner;
SET LOCAL search_path = pg_catalog, qa_owner_ledger, pg_temp;
CREATE TABLE qa_owner_ledger.transaction_guard (
    repository_id bigint PRIMARY KEY CHECK (repository_id = 1388965427)
);
INSERT INTO qa_owner_ledger.transaction_guard VALUES (1388965427);
CREATE TABLE qa_owner_ledger.receipt (
    id bigint PRIMARY KEY CHECK (id > 0),
    digest text NOT NULL CHECK (digest ~ '^[a-f0-9]{64}$'),
    last_seen double precision NOT NULL,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    reserved_seconds integer NOT NULL DEFAULT 0 CHECK (reserved_seconds >= 0),
    candidate_sha text CHECK (candidate_sha ~ '^[a-f0-9]{40}$'),
    operation text CHECK (operation IN ('merge', 'release')),
    effect_key text UNIQUE CHECK (effect_key ~ '^[a-f0-9]{64}$')
);
CREATE TABLE qa_owner_ledger.revocation (
    receipt_id bigint PRIMARY KEY CHECK (receipt_id > 0),
    observed_at double precision NOT NULL
);
CREATE TABLE qa_owner_ledger.lease (
    token text PRIMARY KEY CHECK (token ~ '^[a-f0-9]{64}$'),
    receipt_id bigint NOT NULL REFERENCES qa_owner_ledger.receipt(id),
    effect_key text NOT NULL CHECK (effect_key ~ '^[a-f0-9]{64}$'),
    candidate_sha text NOT NULL CHECK (candidate_sha ~ '^[a-f0-9]{40}$'),
    operation text NOT NULL CHECK (operation IN ('merge', 'release')),
    attempt integer NOT NULL CHECK (attempt > 0),
    expires_at double precision NOT NULL,
    state text NOT NULL CHECK (state IN ('RESERVED','DISPATCHED','AMBIGUOUS','APPLIED','NOT_APPLIED')),
    proof_sha256 text CHECK (proof_sha256 ~ '^[a-f0-9]{64}$'),
    dispatched_at double precision,
    terminal_event_ref text UNIQUE,
    terminal_observed_at double precision,
    UNIQUE (receipt_id, attempt)
);
-- Stronger invariant even under competing transactions: one unresolved effect.
CREATE UNIQUE INDEX only_one_unresolved_effect ON qa_owner_ledger.lease ((1))
    WHERE state IN ('RESERVED', 'DISPATCHED', 'AMBIGUOUS');
COMMIT;
