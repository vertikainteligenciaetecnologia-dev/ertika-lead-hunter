ALTER TABLE public.subscription_orders
ADD COLUMN IF NOT EXISTS payment_method VARCHAR(24) NOT NULL DEFAULT 'PIX';

UPDATE public.subscription_orders
SET payment_method = 'PIX'
WHERE payment_method IS NULL OR payment_method = '';
