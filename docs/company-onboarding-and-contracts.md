# Cadastro de empresas, identidade do portal e contratos eletrônicos

## Escopo implementado na branch de testes

Esta documentação descreve os recursos adicionados à branch `audit/lead-hunter-safe-review`. Não significa que estejam publicados na produção.

### Cadastro por CNPJ

- A tela MASTER de cadastro de empresas permite consultar o CNPJ e preencher razão social, nome fantasia, situação cadastral, endereço, atividade principal, telefone e e-mail.
- A tela de contratos permite consultar o CNPJ da empresa contratante para preencher os dados da contraparte.
- A entrada aceita CNPJ numérico e alfanumérico (12 caracteres alfanuméricos + 2 dígitos verificadores), conforme o formato vigente desde julho de 2026.
- A fonte de consulta implementada é a BrasilAPI, que disponibiliza uma consulta pública baseada em dados cadastrais. A resposta é identificada na tela e deve ser conferida antes de salvar.
- A integração não coleta QSA nem dados pessoais de sócios. Para integração direta e oficial com a Receita/Serpro, avaliar contratação e requisitos de certificado e-CNPJ.

### Identidade visual por empresa

- Vértika permanece como marca principal e responsável pela plataforma.
- O portal exibe o nome fantasia da empresa quando disponível; caso contrário, exibe a razão social.
- A página de detalhes da empresa fornece um link de login com o parâmetro `?empresa=<id>`, que mostra Vértika e a identidade da empresa antes do acesso.
- Depois do login, o nome da empresa aparece no cabeçalho do ambiente autenticado.
- Os escopos MASTER, COMPANY_ADMIN e COLLABORATOR permanecem separados.

### Modelos de contrato

Quatro modelos de minuta são disponibilizados:
1. Prestação de serviços de tecnologia, sistemas e automação.
2. Captação, indicação e intermediação de oportunidades.
3. Parceria comercial e comissionamento.
4. Marketing, campanhas e geração de oportunidades.

Os modelos incluem cláusulas-base de objeto, escopo, obrigações, preço, prazo, confidencialidade, propriedade intelectual, proteção de dados/LGPD, segurança, responsabilidade, rescisão e foro, conforme o tipo de relação.

Os campos não informados permanecem como marcadores de preenchimento. Não foram presumidos CNPJs, percentuais de comissão, multas, exclusividade, valores, prazos ou foro. A razão social/CNPJ da pessoa jurídica que efetivamente assinará em nome da Vértika e eventual segunda pessoa jurídica devem ser conferidos antes da assinatura. O nome comercial “Zashka”, isoladamente, não é tratado como pessoa jurídica signatária.

### Assinatura eletrônica e compartilhamento

- O contrato gera um link aleatório, com token armazenado somente em hash e validade de 14 dias.
- O link é exibido uma vez após a criação e pode ser copiado ou encaminhado pelo WhatsApp. Se houver SMTP configurado e e-mail preenchido, o sistema também tenta enviar o link por e-mail.
- O link pode ser regenerado; isso invalida o token anterior.
- O administrador da empresa pode assinar pela empresa dentro do portal autenticado.
- O MASTER pode registrar a assinatura da parte Vértika dentro do portal MASTER, depois da assinatura da contraparte.
- A assinatura externa por link exige nome declarado e aceite expresso.
- O sistema registra nome, data/hora, IP, agente do navegador e hash do conteúdo assinado, e atualiza o status do contrato.

**Limite importante:** esta primeira modalidade é uma assinatura eletrônica simples com trilha de evidências. Não é certificado ICP-Brasil, não é assinatura qualificada e não realiza verificação independente de identidade do signatário. A validade e suficiência probatória dependem do contexto e da concordância das partes. Para operações que exijam autenticação reforçada, assinatura avançada/qualificada ou validação independente, integrar um provedor especializado (por exemplo, PandaDoc ou solução brasileira adequada) após avaliar custos, termos e requisitos legais.

### Migração e proteção de dados

A migration `20261204_cnpj_branding_contract_signatures.sql` é aditiva: adiciona colunas e índices, sem apagar tabelas ou registros.

- Aplicar primeiro em um ambiente de staging isolado.
- Fazer backup verificável antes de qualquer migração de produção.
- Não habilitar `RUN_DB_MIGRATIONS=true` no serviço de produção sem autorização expressa.
- Não alterar `DATABASE_URL`, `SECRET_KEY`, credenciais ou dados existentes como parte desta entrega.

## Referências oficiais e técnicas

- Receita Federal — CNPJ alfanumérico: https://www.gov.br/receitafederal/pt-br/assuntos/noticias/2024/outubro/cnpj-tera-letras-e-numeros-a-partir-de-julho-de-2026
- Receita Federal — manual de cálculo dos dígitos verificadores: https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/documentos-tecnicos/cnpj/manual-dv-cnpj.pdf
- Governo Federal — solução digital de consulta de dados CNPJ: https://www.gov.br/pt-br/servicos/obter-solucao-de-consulta-de-dados-do-cadastro-nacional-de-pessoas-juridicas-cnpj
- PandaDoc — assinatura incorporada: https://developers.pandadoc.com/docs/embedded-signing
- PandaDoc — links compartilhados versus sessões incorporadas: https://developers.pandadoc.com/docs/shared-links-vs-embedded-sessions
