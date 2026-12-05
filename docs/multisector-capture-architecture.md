# Arquitetura de captação multissetorial — Vértika Lead Hunter

## Objetivo

Transformar o Lead Hunter em uma central de campanhas multissetoriais. Cada campanha define o segmento, a oferta, o público, a região, os critérios de qualificação e as fontes autorizadas. Os conectores entregam oportunidades ao mesmo pipeline de validação, normalização, deduplicação, pontuação e distribuição.

Este documento descreve a implementação de testes. Não autoriza nem executa alterações no banco PostgreSQL de produção.

## Estado confirmado na branch audit/lead-hunter-safe-review

- Existe cadastro MASTER de fontes e um endpoint comum `POST /api/v1/leads`.
- Cada fonte usa token Bearer próprio, armazenado como hash e pode ser desativada.
- A entrada atual exige nome, telefone, modalidade e consentimento de contato; compartilhamento é separado.
- O campo `modality` ainda valida apenas modalidades de financiamento.
- O recebimento não cria conexão automática com Meta, Google Ads, TikTok ou LinkedIn.
- A migration de `lead_sources` ainda precisa de backup e autorização antes de qualquer aplicação em produção.

## Princípios de qualidade

1. Captar manifestações de interesse em formulários de anúncios, formulários próprios, parceiros autorizados e canais com integração oficial.
2. Não raspar listas de contatos nem tratar dados públicos como autorização para abordagem.
3. Guardar evidência, texto, finalidade, data e origem dos consentimentos aplicáveis.
4. Não distribuir para parceiros sem autorização específica e compatível com a finalidade.
5. Não descartar silenciosamente leads duplicados: preservar a origem e a associação a campanhas, com idempotência por fonte e ID externo.
6. Aplicar escopo por empresa em consultas, filas, métricas e distribuição.
7. Não pontuar uma pessoa como interessada apenas por perfil presumido. A pontuação deve vir de sinais declarados e compatibilidade com a campanha.

## Modelo de campanha proposto

Campos mínimos:
- `id`, `company_id` (quando a campanha pertencer a uma empresa), `name`, `status`
- `segment`, `offer_name`, `offer_description`
- `target_profile`, `region`, `city`, `state`
- `qualification_schema` (JSON validado e versionado)
- `consent_contact_text`, `consent_share_text` (se compartilhamento for oferecido)
- `budget_limit` e `lead_limit` opcionais
- datas de início/fim e timestamps

Uma campanha deve poder ser pausada sem desativar a fonte usada por outras campanhas.

## Modelo de entrada de oportunidade proposto

Manter compatibilidade com os leads existentes e acrescentar, por migration aditiva:
- `campaign_id`
- `source_id`
- `external_lead_id`
- `vertical` / `segment`
- `source_payload` JSON sanitizado e limitado
- `qualification_answers` JSON sanitizado
- `quality_score` e `quality_reasons`
- `consent_share_text` e metadados de consentimento quando aplicável

Não substituir nem renomear as colunas atuais de `Lead`. A migração deve aceitar registros antigos com os novos campos nulos.

## Conectores e prioridade

### Fase 1 — base comum
- Generalizar o schema do webhook sem remover os campos antigos.
- Associar cada fonte a uma campanha opcional ou exigir campanha no payload quando a fonte atender várias campanhas.
- Validar campos por campanha, origem, consentimentos e limites.
- Implementar idempotência por (source_id, external_lead_id); fallback por telefone normalizado com regra explícita para não misturar campanhas.
- Registrar tentativas, rejeições, duplicatas e erros sem armazenar tokens em logs.
- Criar modo de teste/sandbox e endpoint de diagnóstico autenticado.

### Fase 2 — formulários e Google Ads
- Formulários próprios com campanha e perguntas configuráveis.
- Google Ads Lead Form webhook / integração oficial, com verificação da origem e mapeamento de campos.
- Processar eventos de forma idempotente e responder rapidamente, deixando trabalho pesado para processamento assíncrono.

### Fase 3 — Meta Lead Ads
- Webhook de eventos de leadgen e recuperação dos detalhes pela API oficial.
- Verificação de assinatura, token e permissões exigidas pela Meta.
- Vincular Página, formulário e campanha ao cadastro de campanha interno.

### Fase 4 — LinkedIn e TikTok
- Conectores separados, usando APIs oficiais e permissões aprovadas.
- Mapeamento de formulários e campos por campanha.
- Não marcar integração como ativa até concluir teste real de ponta a ponta.

### Fase 5 — parceiros e automações
- Webhook próprio para parceiros, com credenciais individuais, escopos, limites e revogação.
- Importação CSV controlada como contingência, com pré-visualização, validação e relatório de rejeições.
- Retentativas, fila de falhas e alertas operacionais.

## Qualificação e roteamento

A pontuação deve ser configurável por campanha e explicável. Exemplos de sinais:
- respondeu às perguntas obrigatórias;
- declarou necessidade compatível com a oferta;
- região atendida;
- prazo ou urgência declarados;
- dados de contato válidos;
- consentimentos exigidos para a ação pretendida.

Não usar apenas idade, renda presumida, localização precisa ou dados sensíveis para inferir intenção. O sistema deve mostrar por que o lead recebeu determinada pontuação.

O roteamento deve considerar campanha, segmento, região, empresa ativa, capacidade, permissões e consentimentos. MASTER mantém visão global; COMPANY_ADMIN vê apenas a empresa; COLLABORATOR vê apenas leads atribuídos, conforme as regras existentes.

## Segurança, LGPD e operação

- Tokens e credenciais de provedores ficam em variáveis seguras/secret manager, nunca no repositório ou no chat.
- Criptografar credenciais de integração armazenadas, com rotação e revogação.
- Verificar assinatura dos webhooks quando o provedor oferecer esse mecanismo.
- Limitar tamanho do payload, validar tipos, normalizar telefone e e-mail e remover campos não permitidos.
- Aplicar retenção e exclusão conforme finalidade e base legal; manter trilha de auditoria.
- Consentimento para contato e consentimento para compartilhamento devem ser independentes quando ambos forem necessários.
- Não prometer leads ou conversões sem campanha ativa, formulário configurado e permissões válidas.

## Plano de entrega seguro

1. Criar testes isolados para campanhas, schema genérico, consentimentos, idempotência e isolamento multiempresa.
2. Implementar modelos e migração exclusivamente aditiva em branch de teste.
3. Validar em SQLite isolado e, depois, em banco staging separado do PostgreSQL de produção.
4. Conectar primeiro uma fonte real de teste, sem campanha pública ou disparos.
5. Só então preparar checklist de produção.
6. Antes de qualquer mudança no banco Virginia: backup verificável, revisão da migration e autorização expressa da proprietária.

## Fora do escopo desta etapa

- Não aplicar migrations em Virginia.
- Não alterar `SECRET_KEY`, `DATABASE_URL`, credenciais ou senhas.
- Não fazer merge para `main`, abrir deploy de produção ou ativar conectores reais sem revisão e autorização.
