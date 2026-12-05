# Integração de captura de oportunidades

## Criar uma fonte

1. Entre no Lead Hunter com o perfil MASTER.
2. Abra **Integrações**.
3. Cadastre um nome para a origem (por exemplo, uma campanha ou parceiro).
4. Copie o token exibido na confirmação. Ele é mostrado uma única vez.
5. Configure o serviço autorizado para enviar os dados ao webhook abaixo.

Ao desativar uma fonte no painel, o token deixa de funcionar imediatamente.

## Endpoint

`POST /api/v1/leads`

Envie o cabeçalho:

```http
Authorization: Bearer SEU_TOKEN_DA_FONTE
Content-Type: application/json
```

Exemplo de corpo:

```json
{
  "name": "Pessoa interessada",
  "phone": "11999998888",
  "email": "pessoa@example.com",
  "modality": "Financiamento de veículos",
  "city": "São Paulo",
  "state": "SP",
  "consent_contact": true,
  "consent_share": false,
  "consent_text": "Texto exato da autorização de contato."
}
```

Os valores permitidos para `modality` são:

- Financiamento de veículos
- Financiamento imobiliário
- Empréstimo pessoal
- Crédito consignado

Se `consent_share` for `true`, envie também `consent_share_text` com o texto específico e separado da autorização de compartilhamento.

## Respostas

- `201 created`: oportunidade recebida e salva na fila central.
- `200 duplicate`: telefone já existe na fila central; nenhum lead duplicado foi criado.
- `400`: dados ou consentimentos ausentes/inválidos.
- `401`: token inválido ou fonte desativada.

Quando as duas autorizações forem verdadeiras, a plataforma tenta distribuir o lead automaticamente se houver regra ativa compatível e capacidade na empresa. Se não houver destino válido, ele permanece na fila central. O MASTER também pode executar a distribuição manual da fila; em ambos os casos, só são encaminhadas oportunidades com autorização explícita de contato **e** compartilhamento.

## Segurança e implantação

- O token é armazenado como hash; o valor original não é guardado nem exibido novamente.
- Não coloque tokens em código público, planilhas ou mensagens.
- A fonte deve coletar e transmitir os consentimentos reais. Não envie `true` sem autorização comprovável.
- A tabela `lead_sources` é criada pela migration `migrations/20261204_create_lead_sources.sql`. A migration é aditiva e deve ser aplicada somente após backup e autorização, nunca por inicialização automática em produção.
- Cadastrar uma fonte no painel não conecta sozinho um fornecedor externo: o serviço autorizado ainda precisa ser configurado para chamar este endpoint.
