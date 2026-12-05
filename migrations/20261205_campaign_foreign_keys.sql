-- Vértika Lead Hunter — integridade referencial das campanhas e fontes
-- Executar somente depois de 20261204_create_lead_sources.sql
-- e 20261204_multisector_campaigns.sql.
-- Aditiva e idempotente: não apaga nem modifica registros.

BEGIN;

DO $migration$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'fk_leads_campaign_id_campaigns'
          AND conrelid = 'public.leads'::regclass
    ) THEN
        ALTER TABLE public.leads
            ADD CONSTRAINT fk_leads_campaign_id_campaigns
            FOREIGN KEY (campaign_id) REFERENCES public.campaigns(id)
            NOT VALID;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'fk_leads_source_id_lead_sources'
          AND conrelid = 'public.leads'::regclass
    ) THEN
        ALTER TABLE public.leads
            ADD CONSTRAINT fk_leads_source_id_lead_sources
            FOREIGN KEY (source_id) REFERENCES public.lead_sources(id)
            NOT VALID;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'fk_lead_sources_campaign_id_campaigns'
          AND conrelid = 'public.lead_sources'::regclass
    ) THEN
        ALTER TABLE public.lead_sources
            ADD CONSTRAINT fk_lead_sources_campaign_id_campaigns
            FOREIGN KEY (campaign_id) REFERENCES public.campaigns(id)
            NOT VALID;
    END IF;
END
$migration$;

CREATE INDEX IF NOT EXISTS ix_campaigns_company_id
    ON public.campaigns(company_id);
CREATE INDEX IF NOT EXISTS ix_campaigns_created_by
    ON public.campaigns(created_by);
CREATE INDEX IF NOT EXISTS ix_lead_sources_campaign_id
    ON public.lead_sources(campaign_id);

ALTER TABLE public.leads
    VALIDATE CONSTRAINT fk_leads_campaign_id_campaigns;
ALTER TABLE public.leads
    VALIDATE CONSTRAINT fk_leads_source_id_lead_sources;
ALTER TABLE public.lead_sources
    VALIDATE CONSTRAINT fk_lead_sources_campaign_id_campaigns;

COMMIT;
