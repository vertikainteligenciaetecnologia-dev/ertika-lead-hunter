-- Operações de equipe: ponto, vendas e cobranças do CRM da empresa.
CREATE TABLE IF NOT EXISTS public.attendance_punches (
    id BIGSERIAL PRIMARY KEY,
    company_id BIGINT NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    punch_type VARCHAR(24) NOT NULL CHECK (punch_type IN ('ENTRADA','INICIO_ALMOCO','RETORNO_ALMOCO','SAIDA')),
    punched_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_attendance_punches_company_time ON public.attendance_punches(company_id, punched_at);
CREATE INDEX IF NOT EXISTS ix_attendance_punches_user_time ON public.attendance_punches(user_id, punched_at);

CREATE TABLE IF NOT EXISTS public.company_team_policies (
    id BIGSERIAL PRIMARY KEY,
    company_id BIGINT NOT NULL UNIQUE REFERENCES public.companies(id) ON DELETE CASCADE,
    lunch_mode VARCHAR(16) NOT NULL DEFAULT 'flexible' CHECK (lunch_mode IN ('fixed','flexible')),
    fixed_lunch_start VARCHAR(5) NOT NULL DEFAULT '12:00',
    fixed_lunch_end VARCHAR(5) NOT NULL DEFAULT '13:00',
    lunch_minutes INTEGER NOT NULL DEFAULT 60 CHECK (lunch_minutes >= 60),
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.lead_sales (
    id BIGSERIAL PRIMARY KEY,
    company_id BIGINT NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    lead_id BIGINT NOT NULL REFERENCES public.leads(id) ON DELETE RESTRICT,
    user_id BIGINT NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    amount NUMERIC(12,2) NOT NULL CHECK (amount > 0),
    status VARCHAR(24) NOT NULL DEFAULT 'Registrada',
    notes TEXT,
    sold_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_lead_sales_company_date ON public.lead_sales(company_id, sold_at);
CREATE INDEX IF NOT EXISTS ix_lead_sales_user_date ON public.lead_sales(user_id, sold_at);

CREATE TABLE IF NOT EXISTS public.customer_charges (
    id BIGSERIAL PRIMARY KEY,
    company_id BIGINT NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    lead_id BIGINT NOT NULL REFERENCES public.leads(id) ON DELETE RESTRICT,
    sale_id BIGINT REFERENCES public.lead_sales(id) ON DELETE SET NULL,
    created_by BIGINT NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    description VARCHAR(220) NOT NULL,
    amount NUMERIC(12,2) NOT NULL CHECK (amount > 0),
    due_date DATE NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'Aberta',
    paid_at TIMESTAMP WITHOUT TIME ZONE,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_customer_charges_company_due ON public.customer_charges(company_id, due_date);
