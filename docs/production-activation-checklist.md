# Checklist de ativação em produção

Esta branch é uma candidata isolada. Ela ainda não foi mesclada em `main` nem publicada no Render.

## Preservar o ambiente existente

- Manter o serviço e o PostgreSQL da região Virginia já utilizados pela aplicação.
- Não trocar `DATABASE_URL`, `SECRET_KEY`, e-mails, senhas ou usuários existentes.
- Fazer backup verificável do PostgreSQL antes de qualquer alteração de schema.
- Não habilitar `RUN_DB_MIGRATIONS=true` como configuração permanente.

## Nova tabela de integrações

A tela **Integrações** depende da tabela `lead_sources`.

1. Fazer backup do banco.
2. Revisar e aplicar, com autorização, `migrations/20261204_create_lead_sources.sql`.
3. Confirmar que a tabela foi criada sem alterar as tabelas existentes.
4. Só então publicar a versão que inclui o painel de integrações.

A migration é aditiva: cria somente a tabela e o índice de fontes. Não apaga nem atualiza registros existentes.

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
