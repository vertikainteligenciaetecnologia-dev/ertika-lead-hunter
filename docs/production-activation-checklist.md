# Checklist de ativação em produção

Esta branch é uma candidata isolada. Ela ainda não foi mesclada em `main` nem publicada no Render.

## Preservar o ambiente existente

- Manter o serviço e o PostgreSQL da região Virginia já utilizados pela aplicação.
- Não trocar `DATABASE_URL`, `SECRET_KEY`, e-mails, senhas ou usuários existentes.
- Fazer backup verificável do PostgreSQL antes de qualquer alteração de schema.
- Não habilitar `RUN_DB_MIGRATIONS=true` como configuração permanente.

## Ordem obrigatória das migrações

As migrações abaixo devem ser aplicadas em uma cópia de homologação criada a partir do backup validado. A ordem importa: a migração de campanhas depende da tabela `lead_sources`.

1. `migrations/20261204_create_lead_sources.sql` — cria as fontes de integração.
2. `migrations/20261204_multisector_campaigns.sql` — cria campanhas e acrescenta os campos de origem e qualificação aos leads.
3. `migrations/20261204_cnpj_branding_contract_signatures.sql` — acrescenta os campos cadastrais e de assinatura aos contratos.
4. `migrations/20261205_master_company_profile.sql` — cria o cadastro institucional da Vértika.
5. `migrations/20261205_pricing_and_asaas_billing.sql` — cria planos, pedidos de assinatura e eventos de cobrança.
6. `migrations/20261205_campaign_foreign_keys.sql` — adiciona e valida as chaves estrangeiras entre leads, fontes e campanhas.
- `20261205_team_operations.sql` — tabelas de ponto, vendas e cobranças de clientes por empresa.
- `20261205_subscription_payment_method.sql` — registra a forma de pagamento escolhida na contratação de plano.

Depois de cada execução, conferir o resultado e interromper a sequência se houver erro. As migrations são aditivas e idempotentes, mas isso não substitui backup nem teste de aplicação.

**Não executar esta sequência no PostgreSQL original do Render.** Primeiro criar um branch/banco de homologação separado a partir da cópia validada no Neon. O branch de importação deve permanecer preservado como cópia de referência.

## Recuperação de senha por e-mail

O botão de recuperação envia e-mail somente quando estas variáveis estiverem configuradas no serviço:

- `SMTP_HOST`
- `SMTP_PORT` (normalmente 587 com STARTTLS)
- `SMTP_USER`
- `SMTP_PASSWORD`
- `SMTP_FROM`

Sem SMTP funcional, o formulário responde de forma genérica, mas o usuário não recebe o link.

## Conectar uma fonte externa

Depois da migration e da publicação:

1. Entrar como MASTER e abrir **Integrações**.
2. Criar uma fonte e guardar o token exibido uma única vez.
3. Configurar o formulário, campanha ou parceiro autorizado para enviar ao endpoint `POST /api/v1/leads`.
4. Validar primeiro com um lead de teste e consentimentos de teste.
5. Desativar a fonte no painel se houver suspeita de uso indevido do token.

A fonte externa precisa coletar consentimento real. O compartilhamento com parceiros exige autorização separada. Não conectar raspagem não autorizada nem listas de dados pessoais sem base legal.

## Publicação

A publicação, a aplicação da migration e qualquer alteração no banco Virginia dependem de backup e autorização explícita. Os testes automatizados usam SQLite em memória e não acessam o banco de produção.
