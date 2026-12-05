# Planos comerciais e pagamentos — Vértika Lead Hunter

## Catálogo inicial sugerido

Os valores abaixo são preços de lançamento propostos para a Vértika, não uma afirmação de que exista um preço universal de lead. O MASTER pode alterar mensalidades, limites, recursos e tabela por categoria em **Editar planos**.

| Plano | Mensalidade | Leads distribuídos/mês | Usuários | Campanhas ativas | Lead adicional captado |
|---|---:|---:|---:|---:|---:|
| Básico | R$ 197 | 20 | 2 | 1 | R$ 12 |
| Intermediário | R$ 397 | 60 | 5 | 3 | R$ 9 |
| Avançado | R$ 797 | 150 | 15 | 10 | R$ 7 |

### Preço de referência por categoria

| Categoria | Básico | Intermediário | Avançado |
|---|---:|---:|---:|
| Contato captado com consentimento | R$ 12 | R$ 10 | R$ 8 |
| Lead qualificado — serviços locais | R$ 35 | R$ 32 | R$ 28 |
| Lead qualificado — financeiro/crédito | R$ 45 | R$ 40 | R$ 35 |
| Lead qualificado — B2B/tecnologia | R$ 60 | R$ 55 | R$ 50 |

São valores iniciais sugeridos, sujeitos a revisão por vertical, região, origem, intenção e taxa de validação. Não prometer volume ou conversão. O plano limita a quantidade de leads distribuídos pela ferramenta no mês; não significa que a Vértika garante que haverá procura ou que todos os contatos comprarão.

**Verba de anúncios não incluída.** Se a empresa optar por Google Ads, Meta Ads ou outra mídia paga, o investimento em mídia é contratado e pago separadamente pelo anunciante. O preço do lead deve ser revisto com base no custo efetivo de captação e validação, e não apenas em benchmarks gerais.

## Referências de mercado utilizadas

- A Acelere Digital publicou em 24/11/2026 um recorte de 12 meses de 11 contas acompanhadas: média de R$ 40,52 por lead no Google Ads e R$ 7,86 por conversa no WhatsApp via Meta Ads. São médias da amostra, não garantia para outros nichos.
- Um benchmark B2B brasileiro publicado em setembro de 2026 estima MQLs entre R$ 35 e R$ 280, com tecnologia/SaaS entre R$ 85 e R$ 190 e serviços corporativos entre R$ 60 e R$ 160.
- Como referência de posicionamento SaaS, a página pública do Agendor exibe R$ 59 por usuário/mês no Pro e R$ 83 no Performance; a RD Station CRM exibe Basic a R$ 73 e Pro a R$ 131 por usuário/mês (com condições e mínimos próprios).

Fontes:
- https://aceleredigital.com.br/blog/custo-por-lead-por-segmento/
- https://webcer.digital/benchmarks-cpl-cac-b2b-2026/
- https://www.agendor.com.br/planos-precos
- https://www.rdstation.com/planos/crm/

## Funcionalidades

- Todas as empresas autenticadas podem consultar os planos ativos.
- Somente o administrador da empresa pode iniciar um upgrade.
- MASTER edita preço, limite de leads distribuídos, usuários, campanhas, recursos, preço por lead e publicação.
- Ao confirmar o pagamento, o webhook atualiza o plano da empresa e os limites associados.
- A criação de cobrança ou a volta do checkout não ativa o plano; somente evento de pagamento confirmado do provedor ativa o upgrade.
- O limite de leads distribuídos é mensal e considera a data de criação do lead; limites de usuários e campanhas ativas são verificados na criação.

## Pagamento Asaas — Pix e cartão

A integração utiliza Checkout hospedado do Asaas, com Pix e cartão de crédito, recorrência mensal e retorno seguro por webhook. Os dados do cartão são inseridos no ambiente do provedor; o Lead Hunter não armazena número, validade ou CVV.

Endpoints:
- Criar checkout: `POST /v3/checkouts`
- URL de checkout: `https://asaas.com/checkoutSession/show?id=<ID>` (sandbox usa `https://sandbox.asaas.com/checkoutSession/show?id=<ID>`)
- Webhook do sistema: `/webhooks/asaas`

Configurar como variáveis de ambiente no serviço Render de staging:
- `ASAAS_API_KEY`: chave de API do Sandbox durante testes.
- `ASAAS_BASE_URL=https://api-sandbox.asaas.com/v3` para sandbox.
- `ASAAS_WEBHOOK_TOKEN`: segredo aleatório forte configurado também no cadastro do webhook do Asaas.
- Para produção, somente após homologação: `ASAAS_BASE_URL=https://api.asaas.com/v3` e chave de API de produção.

O webhook deve enviar o cabeçalho `asaas-access-token` com o segredo configurado. Habilitar eventos de Checkout, principalmente `CHECKOUT_PAID`, `CHECKOUT_CANCELED` e `CHECKOUT_EXPIRED`. A integração usa o ID do evento para idempotência.

**Não inserir chaves ou tokens no código, GitHub ou conversa.** Não configurar credenciais de produção antes de homologar o sandbox.

Taxas públicas consultadas para referência: o Asaas exibe valores que variam por forma de pagamento, parcelamento e condição comercial; a página de preços informa, entre outros, Pix e cartão com tarifas diferentes. A taxa final deve ser conferida dentro da conta da Vértika antes de ativar cobranças reais.

Fonte técnica:
- https://docs.asaas.com/docs/checkout-with-subscription-recurring
- https://docs.asaas.com/reference/criar-novo-checkout
- https://docs.asaas.com/docs/asaas-checkout-faq
- https://docs.asaas.com/docs/assinaturas
- https://www.asaas.com/precos-e-taxas

## Pendências de ativação

1. Criar/usar a conta Asaas da Vértika e obter chave Sandbox.
2. Configurar os três segredos acima no Render de staging, nunca no repositório.
3. Configurar o webhook Asaas para o endereço de staging.
4. Testar pagamento Pix, cartão, cancelamento, expiração, duplicidade de webhook e upgrade.
5. Fazer backup verificável e obter autorização antes de qualquer migration ou ativação em produção.

## Identificação jurídica da Vértika

O sistema pode preencher a identificação do prestador a partir de `VERTIKA_CNPJ` e `VERTIKA_ADDRESS` quando essas variáveis forem configuradas. Não utilizar CNPJ de exemplo ou dados de teste em contratos reais. O nome comercial Vértika não substitui a razão social registrada.
