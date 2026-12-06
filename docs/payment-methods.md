# Formas de pagamento dos planos

## Integração atual: Asaas

A contratação recorrente usa o endpoint oficial de Links de Pagamento do Asaas (POST /v3/paymentLinks) com chargeType=RECURRENT e subscriptionCycle=MONTHLY.

A documentação oficial enumera as opções UNDEFINED, BOLETO, CREDIT_CARD e PIX. UNDEFINED permite ao pagador escolher entre as formas habilitadas no link, mas não representa um método de débito específico. Por isso, o Lead Hunter não envia cartão de débito como UNDEFINED nem afirma que o débito está disponível pelo Asaas.

Fontes:
- https://docs.asaas.com/reference/criar-um-link-de-pagamentos
- https://docs.asaas.com/docs/payment-links-overview

## Cartão de débito recorrente

A opção aparece no painel como integração pendente e é bloqueada no backend até que exista um provedor compatível e credenciais configuradas.

Alternativas pesquisadas:
- Mercado Pago — a solução de Pagamentos Automáticos documenta recorrência com cartões de crédito e débito, mas é um produto sujeito a autorização comercial prévia: https://www.mercadopago.com.br/developers/pt/docs/automatic-payments/overview
- Pagar.me — documenta débito Pinless para recorrência, condicionado a acordo com emissores/bandeiras e habilitação da funcionalidade: https://docs.pagar.me/docs/cart%C3%A3o-de-d%C3%A9bito e https://docs.pagar.me/docs/assinatura

A escolha do provedor deve considerar taxas, elegibilidade da conta, recorrência, Pix, boleto, cartão de crédito/débito, webhooks e conciliação. Não conectar um segundo gateway sem credenciais e aprovação da Vértika.

## Configuração necessária

Para testar pagamentos reais pelo Asaas, configurar no serviço de homologação:
- ASAAS_API_KEY (chave de sandbox)
- ASAAS_WEBHOOK_TOKEN (token secreto do webhook)
- ASAAS_BASE_URL=https://api-sandbox.asaas.com/v3
- ASAAS_SUCCESS_URL (opcional; somente se o domínio estiver cadastrado na conta Asaas)

Não usar chaves de produção na homologação. O plano só é ativado após evento de pagamento confirmado recebido com token válido.
