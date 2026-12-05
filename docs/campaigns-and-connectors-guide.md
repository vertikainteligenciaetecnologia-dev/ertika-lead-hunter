# Guia operacional — campanhas e conectores do Lead Hunter

## Criar uma campanha
1. Entre com perfil MASTER.
2. Abra **Campanhas**.
3. Informe nome, segmento, oferta, região e perfil desejado.
4. Registre perguntas objetivas que ajudem a confirmar a necessidade.
5. Crie a campanha. Ela ficará disponível para associação a uma fonte.

Pausar uma campanha impede tratá-la como ativa, mas não apaga registros históricos.

## Criar uma fonte
1. Abra **Integrações**.
2. Cadastre o nome da fonte, o canal e, se aplicável, a campanha vinculada.
3. Guarde o token Bearer exibido na criação. Ele não será mostrado novamente.
4. Configure o provedor ou formulário para enviar os eventos ao webhook do Lead Hunter.
5. Faça teste com dados fictícios antes de ativar campanhas reais.

## Contrato de webhook (POST /api/v1/leads)

Cabeçalhos:
- `Authorization: Bearer <TOKEN_DA_FONTE>`
- `Content-Type: application/json`

Exemplo de payload multissetorial:
```json
{
  "external_lead_id": "form-98765",
  "campaign_id": 12,
  "name": "Pessoa de Teste",
  "phone": "11999990000",
  "email": "teste@example.com",
  "vertical": "Saúde",
  "category": "Sistema de agendamento",
  "state": "SP",
  "city": "São Paulo",
  "qualification_answers": {
    "tipo_de_negocio": "Clínica",
    "necessidade": "Agendamento online",
    "prazo": "Este mês"
  },
  "consent_contact": true,
  "consent_share": false,
  "consent_text": "Autorizo contato para responder à solicitação enviada neste formulário.",
  "consent_share_text": ""
}
```

O campo `campaign_id` pode ser omitido quando a fonte já estiver vinculada a uma campanha. Para compatibilidade com integrações antigas, `modality` continua aceito no lugar de `category`. A campanha ou o payload deve identificar a vertical/segmento.

Respostas:
- `201 created`: oportunidade registrada.
- `200 duplicate`: já havia registro para a mesma fonte/ID externo ou telefone na mesma campanha.
- `400`: payload inválido ou consentimento obrigatório ausente.
- `401`: token ausente, inválido ou fonte desativada.

O score inicial é explicável e considera completude dos dados, campanha associada e respostas fornecidas. Não significa intenção de compra garantida. A distribuição continua condicionada ao consentimento separado de compartilhamento e às regras de roteamento.

## Situação dos conectores externos

O cadastro de canal no sistema é apenas identificação e organização da origem. Não cria, por si só, uma conexão autenticada com Google Ads, Meta, LinkedIn ou TikTok. Cada provedor exige configuração de conta, app/API, permissões, tokens/segredos e mapeamento de formulário. Esses segredos não devem ser enviados no chat nem gravados no repositório.

- **Google Ads:** configurar Lead Form webhook ou integração oficial autorizada e mapear o formulário para o contrato JSON acima.
- **Meta Lead Ads:** configurar aplicativo, webhook de leadgen, permissões e recuperação do formulário via Graph API.
- **LinkedIn Lead Gen:** solicitar acesso à Lead Sync API, autorizar a conta e mapear os formulários.
- **TikTok Lead Generation:** configurar acesso à Leads API e assinatura/consulta de formulários conforme permissões concedidas.
- **Parceiros/formulários próprios:** enviar diretamente ao webhook com token individual.

Não marcar um canal como conectado até validar um envio real de teste e conferir a campanha, a origem e o consentimento.

## Privacidade e qualidade
- Não importar listas raspadas nem inferir autorização a partir de dados públicos.
- O consentimento de contato é obrigatório neste endpoint; o consentimento de compartilhamento é separado.
- Compartilhamento opcional não pode ser marcado como verdadeiro por padrão.
- Testes devem usar dados fictícios e não enviar mensagens reais.
- Dados de qualificação devem ser pertinentes à oferta; evite dados sensíveis.
