-- Vértika Lead Hunter — planos comerciais e pagamentos recorrentes
-- Migration estritamente aditiva. Não altera nem apaga dados existentes.
-- Aplicar primeiro em staging; produção somente após backup verificável e autorização.

BEGIN;

CREATE TABLE IF NOT EXISTS pricing_plans (
    id SERIAL PRIMARY KEY,
    code VARCHAR(40) NOT NULL UNIQUE,
    name VARCHAR(100) NOT NULL,
    description VARCHAR(500),
    monthly_price DOUBLE PRECISION NOT NULL DEFAULT 0,
    included_leads INTEGER NOT NULL DEFAULT 0,
    extra_lead_price DOUBLE PRECISION NOT NULL DEFAULT 0,
    lead_price_rules_json TEXT DEFAULT '{}',
    max_users INTEGER NOT NULL DEFAULT 1,
    max_campaigns INTEGER NOT NULL DEFAULT 1,
    features_json TEXT DEFAULT '[]',
    active BOOLEAN DEFAULT TRUE,
    sort_order INTEGER DEFAULT 10,
    created_at TIMESTAMP WITHOUT TIME ZONE,
    updated_at TIMESTAMP WITHOUT TIME ZONE
);

ALTER TABLE pricing_plans
    ADD COLUMN IF NOT EXISTS lead_price_rules_json TEXT DEFAULT '{}';

CREATE TABLE IF NOT EXISTS subscription_orders (
    id SERIAL PRIMARY KEY,
    company_id INTEGER NOT NULL REFERENCES companies(id),
    plan_id INTEGER NOT NULL REFERENCES pricing_plans(id),
    provider VARCHAR(30) DEFAULT 'ASAAS',
    external_reference VARCHAR(120) NOT NULL UNIQUE,
    checkout_id VARCHAR(100) UNIQUE,
    checkout_url VARCHAR(500),
    amount DOUBLE PRECISION NOT NULL,
    status VARCHAR(40) DEFAULT 'PENDING',
    created_at TIMESTAMP WITHOUT TIME ZONE,
    paid_at TIMESTAMP WITHOUT TIME ZONE,
    updated_at TIMESTAMP WITHOUT TIME ZONE
);

CREATE INDEX IF NOT EXISTS ix_subscription_orders_company_created
    ON subscription_orders(company_id, created_at);

CREATE TABLE IF NOT EXISTS billing_webhook_events (
    id SERIAL PRIMARY KEY,
    provider_event_id VARCHAR(120) NOT NULL UNIQUE,
    event_type VARCHAR(100),
    payload_hash VARCHAR(64),
    processed_at TIMESTAMP WITHOUT TIME ZONE
);

COMMIT;
