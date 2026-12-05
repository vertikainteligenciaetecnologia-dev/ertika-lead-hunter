-- Vértika Lead Hunter — CNPJ, identidade de empresas e assinatura eletrônica
-- MIGRATION ADITIVA. Não remove, renomeia ou reescreve registros existentes.
-- Aplicar primeiro em staging; produção somente após backup verificável e autorização.

BEGIN;

ALTER TABLE companies ADD COLUMN IF NOT EXISTS trade_name VARCHAR(180);
ALTER TABLE companies ADD COLUMN IF NOT EXISTS registration_status VARCHAR(80);
ALTER TABLE companies ADD COLUMN IF NOT EXISTS main_activity VARCHAR(300);

ALTER TABLE contracts ADD COLUMN IF NOT EXISTS template_type VARCHAR(60);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS client_name VARCHAR(180);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS client_document VARCHAR(30);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS client_email VARCHAR(180);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS client_phone VARCHAR(40);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS client_address VARCHAR(300);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS provider_name VARCHAR(180);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS provider_document VARCHAR(30);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS provider_address VARCHAR(300);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS partner_name VARCHAR(180);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS partner_document VARCHAR(30);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS partner_address VARCHAR(300);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS contract_body TEXT;
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS signature_token_hash VARCHAR(64);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS signature_expires_at TIMESTAMP WITHOUT TIME ZONE;
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS sent_at TIMESTAMP WITHOUT TIME ZONE;
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS client_signed_at TIMESTAMP WITHOUT TIME ZONE;
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS client_signer_name VARCHAR(180);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS client_signature_hash VARCHAR(64);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS client_signature_ip VARCHAR(100);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS client_signature_user_agent VARCHAR(500);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS provider_signed_at TIMESTAMP WITHOUT TIME ZONE;
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS provider_signer_name VARCHAR(180);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS provider_signature_hash VARCHAR(64);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS provider_signature_ip VARCHAR(100);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS provider_signature_user_agent VARCHAR(500);

CREATE INDEX IF NOT EXISTS ix_contracts_company_status ON contracts(company_id, status);
CREATE INDEX IF NOT EXISTS ix_contracts_signature_token_hash ON contracts(signature_token_hash);

COMMIT;
