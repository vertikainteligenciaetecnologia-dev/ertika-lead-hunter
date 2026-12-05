-- Migration additive: fontes de integração do Lead Hunter.
-- Não remove nem altera tabelas ou registros existentes.
-- Fazer backup do PostgreSQL antes de aplicar em produção.

BEGIN;

CREATE TABLE IF NOT EXISTS lead_sources (
    id SERIAL PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    last_received_at TIMESTAMP WITHOUT TIME ZONE NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS ix_lead_sources_active
    ON lead_sources (active);

COMMIT;
