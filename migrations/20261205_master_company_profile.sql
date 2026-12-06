-- Vértika Lead Hunter — dados institucionais reutilizáveis da Vértika
-- Migração estritamente aditiva. Não altera dados ou tabelas existentes.
-- Aplicar primeiro em ambiente isolado; produção somente após backup verificável
-- e autorização expressa.

BEGIN;

CREATE TABLE IF NOT EXISTS master_company_profile (
    id SERIAL PRIMARY KEY,
    setting_key VARCHAR(80) NOT NULL UNIQUE,
    setting_value TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMP WITHOUT TIME ZONE
);

COMMIT;
