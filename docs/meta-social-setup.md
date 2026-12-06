# Configuração da Meta — homologação Vértika Lead Hunter

Este guia prepara a conexão sem ativar envios nem alterar produção.

## URLs de webhook do ambiente de homologação

- WhatsApp Business Cloud: `https://vertika-lead-hunter-staging.onrender.com/webhooks/meta/whatsapp`
- Instagram e Messenger: `https://vertika-lead-hunter-staging.onrender.com/webhooks/meta/messaging`
- Formulários instantâneos (Facebook/Instagram Lead Ads): `https://vertika-lead-hunter-staging.onrender.com/webhooks/meta/leadgen`

Os endpoints só ficam disponíveis depois que esta branch for implantada no serviço de homologação. Não cadastrar as URLs como produção.

## Variáveis do Render — somente serviço de homologação

### Comuns
- `META_APP_SECRET`: segredo do aplicativo Meta.
- `META_VERIFY_TOKEN`: texto aleatório forte criado para validar o webhook (não é a senha da conta).
- `META_GRAPH_API_VERSION`: versão Graph API validada no painel da Meta, por exemplo `v27.0`.

### Instagram e Messenger
- `META_PAGE_ACCESS_TOKEN`: token da Página conectada ao Instagram profissional e ao Messenger.
- `META_SOCIAL_AUTO_REPLY_ENABLED=false`: manter desligado até concluir testes de recebimento e resposta.

Permissões e produtos dependem da configuração e revisão da Meta. Em geral, revisar `pages_manage_metadata`, `pages_messaging` e `instagram_manage_messages`. A conta Instagram deve ser profissional e estar vinculada à Página correta. Assinar os eventos de mensagens exigidos pelo produto habilitado.

### WhatsApp Business Cloud
- `WHATSAPP_VERIFY_TOKEN`: pode usar o mesmo valor aleatório de verificação, se configurado assim no painel.
- `WHATSAPP_ACCESS_TOKEN`: token de acesso da WhatsApp Business Cloud API.
- `WHATSAPP_PHONE_NUMBER_ID`: identificador do número cadastrado na Cloud API.
- `WHATSAPP_WELCOME_TEMPLATE_NAME`: nome exato do modelo aprovado pela Meta.
- `WHATSAPP_TEMPLATE_LANGUAGE=pt_BR`: idioma aprovado do modelo.
- `WHATSAPP_AUTO_REPLY_ENABLED=false`
- `WHATSAPP_AUTO_SEND_ENABLED=false`

O envio de modelo para iniciar contato permanece desligado. Só poderá ser habilitado depois de conferir o opt-in específico, o texto aprovado, o número e a aprovação do template.

### Lead Ads
- `META_PAGE_ACCESS_TOKEN` também é usado para recuperar o cadastro do formulário.
- A Meta exige as permissões e a assinatura do evento `leadgen` aplicáveis ao app e à Página. O formulário precisa ter um campo explícito de autorização para contato, configurado no funil.

## Ordem segura de configuração

1. Criar ou selecionar o aplicativo Meta da empresa e habilitar os produtos necessários.
2. Vincular a Página do Facebook e a conta profissional do Instagram.
3. Adicionar o produto WhatsApp e selecionar a conta/número Business que será conectado.
4. Cadastrar cada callback URL acima no produto correspondente e validar com o token de verificação.
5. Configurar as variáveis exclusivamente no Render de homologação. Nunca colocar tokens, segredos, códigos SMS ou senhas no GitHub ou nesta conversa.
6. Assinar os eventos necessários: mensagens do WhatsApp, mensagens do Messenger/Instagram e `leadgen` para formulários.
7. Testar primeiro com contas e números de teste, verificando entrada, deduplicação, histórico e isolamento por empresa.
8. Manter todos os interruptores de envio em `false` até a aprovação final.

## Regras de segurança

- O webhook verifica a assinatura HMAC da Meta.
- Conversas iniciadas pelos usuários são registradas como contatos institucionais da Vértika, com `company_id=None`.
- Não enviar mensagens promocionais para quem apenas preencheu um formulário sem a autorização específica do canal.
- Formulários de Lead Ads não autorizam automaticamente uma DM privada.
- A janela e os modelos de mensagem devem seguir as regras atuais do produto Meta.
- Nenhum segredo deve ser compartilhado no chat.
