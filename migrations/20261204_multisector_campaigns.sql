-- Vértika Lead Hunter — campanhas multissetoriais
-- MIGRATION ADITIVA: não apaga, renomeia ou reescreve registros existentes.
-- Aplicar somente em staging primeiro; produção exige backup verificável
-- e autorização expressa. Compatível com PostgreSQL.

BEGIN;

CREATE TABLE IF NOT EXISTS campaigns (
    id SERIAL PRIMARY KEY,
    company_id INTEGER NULL REFERENCES companies(id),
    name VARCHAR(180) NOT NULL,
    segment VARCHAR(120) NOT NULL,
    offer VARCHAR(180) NOT NULL,
    description TEXT,
    target_profile TEXT,
    region VARCHAR(180),
    status VARCHAR(30) NOT NULL DEFAULT 'Rascunho',
    qualification_questions TEXT,
    created_by INTEGER NULL REFERENCES users(id),
    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- O perfil armazena JSON de configuração e pode ultrapassar 500 caracteres.
ALTER TABLE campaigns
    ALTER COLUMN target_profile TYPE TEXT;

ALTER TABLE leads ADD COLUMN IF NOT EXISTS campaign_id INTEGER NULL;
ALTER TABLE leads ADD COLUMN IF NOT EXISTS source_id INTEGER NULL;
ALTER TABLE leads ADD COLUMN IF NOT EXISTS external_lead_id VARCHAR(180);
ALTER TABLE leads ADD COLUMN IF NOT EXISTS vertical VARCHAR(120);
ALTER TABLE leads ADD COLUMN IF NOT EXISTS qualification_data TEXT;
ALTER TABLE leads ADD COLUMN IF NOT EXISTS quality_score INTEGER DEFAULT 0;

ALTER TABLE lead_sources ADD COLUMN IF NOT EXISTS campaign_id INTEGER NULL;
ALTER TABLE lead_sources ADD COLUMN IF NOT EXISTS provider VARCHAR(40) DEFAULT 'Webhook';

CREATE INDEX IF NOT EXISTS ix_campaigns_status ON campaigns(status);
CREATE INDEX IF NOT EXISTS ix_leads_campaign_id ON leads(campaign_id);
CREATE INDEX IF NOT EXISTS ix_leads_source_id ON leads(source_id);
CREATE INDEX IF NOT EXISTS ix_leads_vertical ON leads(vertical);
CREATE UNIQUE INDEX IF NOT EXISTS uq_leads_source_external_id
    ON leads(source_id, external_lead_id)
    WHERE source_id IS NOT NULL AND external_lead_id IS NOT NULL;

COMMIT;
