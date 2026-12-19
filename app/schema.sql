-- Serialize idempotent, additive migrations across rolling replicas.
SELECT pg_advisory_xact_lock(5200345);
CREATE TABLE IF NOT EXISTS releases (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    service varchar(63) NOT NULL,
    version varchar(128) NOT NULL,
    environment text NOT NULL,
    status text NOT NULL CHECK (status IN ('success','failed','rolled_back')),
    duration_ms integer CHECK (duration_ms >= 0),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS releases_time ON releases (created_at DESC);
CREATE TABLE IF NOT EXISTS samples (
    bucket bigint PRIMARY KEY,
    requests bigint NOT NULL,
    failures bigint NOT NULL,
    elapsed double precision NOT NULL
);
