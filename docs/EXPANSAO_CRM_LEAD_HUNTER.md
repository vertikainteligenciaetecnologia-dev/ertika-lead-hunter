# Vértika Lead Hunter — Especificação de expansão do CRM

## Princípios de implementação
- Projeto independente da Central Vértika CRM.
- Implementar e validar primeiro no branch `audit/lead-hunter-safe-review` e no serviço de staging.
- Não publicar em produção, não trocar a base de dados de produção e não apagar/substituir dados existentes sem autorização expressa.
- Preservar a arquitetura SaaS multiempresa e o isolamento por empresa e por perfil.
- Toda automação deve ser auditável, configurável e permitir ativar/desativar quando aplicável.

## 1. Qualificação inteligente e distribuição de contatos
- Qualificar cada lead recebido, com pontuação explicável, critérios registrados e indicação de dados ausentes; não apresentar pontuação como garantia de conversão.
- Classificar por nicho/vertical, modalidade/interesse, cidade, estado, origem, campanha, completude e consentimentos.
- Permitir filtros e filas por cidade, nicho, modalidade, qualidade e status.
- Regras de distribuição configuráveis por nicho/vertical, modalidade, estado, cidade, empresa e prioridade; encaminhar à equipe/colaborador autorizado conforme regra.
- Respeitar limites de plano/capacidade e registrar motivo, destino, regra e data no histórico/auditoria.
- Não compartilhar leads sem consentimento explícito de compartilhamento; não contatar sem consentimento de contato.
- MASTER administra regras globais; COMPANY_ADMIN administra somente sua empresa; COLLABORATOR visualiza somente leads atribuídos a si.
- Distribuição entre empresas parceiras deve respeitar consentimentos e não expor dados de uma empresa a outra.

## 2. Marketing, campanhas e gestão de tráfego
- Painel para campanhas, canais, orçamento, origem, público/nicho, leads gerados, custo, qualificação e conversões.
- Primeira entrega em staging: painel `/marketing` com métricas de mídia registradas manualmente (investimento, impressões, cliques e alcance) e indicadores do CRM (leads, qualificados, convertidos, custo por lead estimado e taxa de conversão).
- Separar métricas efetivamente recebidas de estimativas; integrações externas dependem de conexão e autorização oficiais. Nenhum número de plataforma será inventado.
- Histórico de alterações e permissões por perfil/empresa.

## 3. Financeiro e fechamento mensal
- Consolidar receitas, despesas, comissões, cobranças, pagamentos, vencimentos, inadimplência e pendências por empresa e período.
- Primeira entrega em staging: cadastro de lançamentos de receita/despesa e pré-fechamento mensal com receitas e despesas realizadas, previsões separadas, saldo e memória de cálculo.
- Considerar faturas pagas como receita no mês de pagamento e alertar para evitar duplicidade de lançamentos.
- Preparar fluxo de caixa e pré-fechamento mensal com memória de cálculo, origem de cada lançamento, divergências e explicação passo a passo.
- O fechamento fica em estado PENDENTE DE APROVAÇÃO até a autorização expressa da MASTER.
- Antes da aprovação, permitir revisar, corrigir e recalcular; registrar quem aprovou, quando, versão e demonstrativo aprovado.
- Nenhum fechamento será confirmado, pagamento realizado ou ação financeira irreversível executada sem autorização expressa. A autorização deve ser específica e registrada.
- COMPANY_ADMIN acessa apenas os dados financeiros da própria empresa; COLLABORATOR não recebe acesso financeiro salvo permissão específica futura.

## 4. Segundo cérebro do Lead Hunter
- Aprender padrões de decisão a partir de ações e decisões registradas no CRM, com contexto, data e origem.
- Oferecer base de conhecimento consultável para apoiar equipes, sem transformar inferências em regras automáticas sem aprovação.
- Primeira entrega em staging: registro de decisões/conhecimentos com privacidade MASTER_ONLY, ADMINS ou SELECTED, seleção explícita de usuários e auditoria da criação.
- Cada registro de conhecimento terá nível de privacidade: somente MASTER, compartilhado com administradores, ou compartilhado com colaboradores autorizados.
- Compartilhamento exige ação explícita da MASTER e fica auditado; permitir revogar/alterar permissões.
- Leitura de e-mails somente após conexão/autorização explícita, com escopo definido e indicação das caixas/mensagens acessíveis. Não presumir acesso automático à caixa postal.
- Distinguir fatos registrados, preferências inferidas e sugestões do sistema.

## 5. Relatório diário
- Primeira entrega em staging: geração e histórico de relatórios dentro do CRM, com resumo de leads, distribuição, contatos, campanhas e financeiro.
- Destinatário confirmado para o relatório: vertikainteligenciaetecnologia@gmail.com (configurado no ambiente de staging como REPORT_EMAIL_TO).
- Existe endpoint interno protegido por token para geração automática e envio por SMTP; exige REPORT_JOB_TOKEN e variáveis REPORT_SMTP_HOST, REPORT_SMTP_PORT, REPORT_SMTP_USER, REPORT_SMTP_PASSWORD, REPORT_SMTP_FROM e REPORT_EMAIL_TO.
- Envio diário pela manhã, no fuso America/Sao_Paulo; horário-alvo proposto: 08:00. O agendamento só deve ser ativado depois da configuração das credenciais SMTP e da validação de um envio de teste.
- Disponibilizar o relatório dentro do CRM, com histórico consultável, e enviar também por e-mail para o endereço confirmado acima.
- O resumo financeiro deve refletir dados e prévias; nunca aprovar ou confirmar fechamento automaticamente.
- Não armazenar senhas de e-mail no código nem no Git; credenciais devem ser configuradas como variáveis secretas no serviço de staging.

## 6. Perfis e isolamento
- MASTER: visão global, administração de empresas, regras, relatórios e aprovações financeiras.
- COMPANY_ADMIN: dados, equipe, campanhas e financeiro somente da própria empresa, conforme permissões.
- COLLABORATOR: somente leads e recursos explicitamente atribuídos/autorizados.
- Aplicar escopo no servidor em todas as consultas, rotas, exportações, pesquisas, relatórios e APIs; ocultar elementos de interface não substitui autorização.

## 7. Ordem de implementação
1. Qualificação/classificação/distribuição inteligente — primeira implementação enviada ao staging; ainda exige testes funcionais com usuários e empresas de teste.
2. Financeiro com pré-fechamento, memória de cálculo e aprovação MASTER — primeira implementação enviada ao staging; aprovação só altera o estado do demonstrativo e não executa pagamentos.
3. Marketing e gestão de tráfego — painel inicial enviado ao staging; métricas externas ainda dependem de integração oficial autorizada.
4. Segundo cérebro com níveis de privacidade e compartilhamento explícito — primeira estrutura enviada ao staging; integração de e-mail ainda depende de autorização.
5. Relatórios diários no CRM e preparação do envio por e-mail — endpoint protegido criado; destinatário confirmado e configurado no staging; credenciais SMTP e agendamento ainda pendentes.

## 8. Critérios de aceite
- Testar cada perfil e pelo menos duas empresas distintas para comprovar isolamento.
- Testar consentimento de contato e compartilhamento separadamente.
- Testar distribuição por nicho/cidade/modalidade, prioridade, limite de capacidade e ausência de regra.
- Testar cálculos financeiros com casos de teste e comprovar que pré-fechamento não muda para confirmado sem autorização MASTER.
- Testar histórico/auditoria, permissões de compartilhamento do segundo cérebro e relatório em CRM/e-mail.
- Nenhuma alteração será promovida a produção sem revisão e autorização expressa da usuária.


## 9. Portal por perfil, jornada e indicadores — atualização em 06/12/2026
- Padronização do menu em grupos recolhíveis e atalhos em cards para MASTER, COMPANY_ADMIN e COLLABORATOR; o conteúdo e as permissões continuam separados por perfil.
- Layout responsivo ampliado para ocupar o espaço disponível, com versão mobile ajustada.
- COLLABORATOR: acesso visível ao controle de ponto (entrada, início do almoço, retorno e saída), indicadores, Segundo Cérebro, agenda e carteira de leads. O controle de ponto já existia no módulo `team_operations.py`; a navegação e os atalhos foram reforçados.
- COMPANY_ADMIN: painel com cards para equipe, controle de ponto, vendas, acompanhamento de acessos/tempo estimado de sessão, indicadores, Segundo Cérebro e marketing.
- MASTER: atalhos também para equipe, jornada, acessos, indicadores e vendas.
- Nova tela de indicadores `/indicadores` com gráfico de pizza e funil separado, limitada aos leads que cada perfil pode consultar.
- Nova tela `/equipe/acessos` para MASTER e COMPANY_ADMIN, mostrando status online, último login, última atividade e estimativa de duração da sessão, baseada no último sinal de atividade.
- Segundo Cérebro: formulário interno disponível aos três perfis. MASTER pode registrar conhecimento global ou por empresa; COMPANY_ADMIN e COLLABORATOR registram conhecimento da própria empresa, com níveis de privacidade compatíveis com o perfil. Removida a mensagem de integração de e-mail que dava a impressão de que era necessário conectar uma ferramenta para usar a base interna.
- Pré-fechamento: corrigido erro de renderização causado por variável CSRF ausente no template.
- Acesso a e-mail continua separado e não está habilitado sem autorização explícita.
- Estas alterações estão sendo validadas em staging. Não promover para produção sem teste funcional dos três perfis e autorização da usuária.

## 8. Central de Atendimento e Automação de Mensagens

Objetivo: centralizar a comunicação da Vértika e das empresas atendidas, com roteamento por origem do lead e histórico auditável. A integração deve usar exclusivamente APIs oficiais da Meta; não automatizar WhatsApp Web, navegador, scraping, sessão pessoal ou qualquer método que contorne as regras da plataforma.

### Canais e roteamento
- WhatsApp Business Platform / Cloud API: enviar a primeira mensagem de atendimento quando houver telefone válido, consentimento específico para contato pelo WhatsApp e configuração oficial ativa. Fora da janela de atendimento, usar somente modelo aprovado pela Meta.
- Instagram: integrar a conta profissional da Vértika por API oficial. Responder mensagens/conversas iniciadas pela própria pessoa dentro da janela permitida; não iniciar Direct para alguém apenas porque preencheu um formulário externo ou um Instant Form.
- Facebook Messenger: integrar a Página Vértika por API oficial. Responder conversas iniciadas pela pessoa dentro da janela permitida; não presumir que o envio de um Lead Ad autoriza uma mensagem privada.
- Meta Lead Ads: receber formulários de Facebook/Instagram por Webhooks de Lead Ads e Graph API, guardar origem, campanha, formulário e identificador externo, com deduplicação. A captura de Lead Ad não equivale a uma conversa de Messenger/Instagram.
- Formulário próprio: guardar origem atribuída (site, Instagram, Facebook, WhatsApp, anúncio ou link), UTM/campanha e canal de contato autorizado. A origem de tráfego não cria, por si só, um identificador de conversa ou permissão para DM.

### Consentimento, regras e segurança
- Separar consentimento de contato geral, consentimento específico de WhatsApp e autorização opcional de compartilhamento com parceiros. Registrar texto, data/hora, origem e versão do consentimento.
- Não enviar mensagem se o contato não tiver autorizado o canal utilizado, se não houver identificador válido ou se o canal não permitir iniciar a conversa.
- Instagram/Messenger: respeitar a janela padrão de 24 horas após a pessoa iniciar a conversa; respeitar extensões e exceções somente quando a documentação vigente permitir. Não usar tags de mensagem para marketing fora da janela.
- WhatsApp: respeitar opt-in, modelos aprovados e janela de atendimento da plataforma. Mensagens proativas fora da janela dependem de modelo aprovado e cobrança/condições aplicáveis.
- Mensagens automáticas devem identificar a Vértika e informar que o primeiro atendimento é automatizado, com opção clara de falar com uma pessoa e de não receber novas mensagens.
- Credenciais ficam somente em variáveis secretas do ambiente (nunca no Git, banco em texto puro, HTML ou logs). Tokens têm acesso mínimo necessário, rotação e monitoramento.
- Isolamento multiempresa: MASTER gerencia conexão global e políticas; COMPANY_ADMIN só vê mensagens e leads da própria empresa; COLLABORATOR só vê conversas atribuídas/autorizadas. Registrar auditoria de acesso e envio.

### Automação e acompanhamento
- Ao entrar lead, classificar origem e canal disponível; validar consentimento; evitar duplicidade; montar mensagem inicial com nome, interesse e identificação da empresa; enfileirar e enviar apenas quando o canal estiver autorizado.
- Se o canal original não permitir iniciar conversa, mostrar motivo e ação permitida (por exemplo: enviar WhatsApp com opt-in válido, aguardar a pessoa iniciar Direct/Messenger ou tarefa de retorno manual).
- Painel com status: aguardando autorização, aguardando janela, pronto para envio, enviado, entregue (quando webhook confirmar), lido (quando disponível), respondido, falhou, cancelado e opt-out.
- Registrar canal, lead, campanha/origem, texto/modelo, IDs externos, timestamps, tentativas, erro da API e usuário responsável. Nunca marcar como enviado sem confirmação da API.
- Criar templates editáveis por canal e empresa, com variáveis seguras; modelos do WhatsApp precisam refletir o status de aprovação Meta. Permitir pausar automação por canal, campanha, empresa ou lead.
- Conversas e respostas recebidas devem aparecer na Central de Atendimento; permitir atribuição a colaborador e transferência para atendimento humano.
- Não ativar disparos em produção antes da conexão oficial, consentimentos e testes de ponta a ponta aprovados.

### Configuração necessária antes de ativar
- Meta App com produtos/permissões aprovados e Webhooks configurados.
- Página Vértika e conta Instagram profissional autorizadas para os recursos de mensagens aplicáveis.
- WhatsApp Business Account, número registrado na Cloud API, Phone Number ID, WABA ID, token de acesso e modelo de mensagem aprovado.
- Segredos e IDs configurados no ambiente de staging; validação de webhook, assinatura, expiração/renovação de token e testes com contatos que deram consentimento.
- Nenhum token ou senha deve ser enviado no chat.

### Estado conhecido da conexão Vértika
- A usuária consegue acessar o Facebook e a Página Vértika, mas a autorização Meta/Business ainda não foi concluída; houve bloqueio/erro na Central de Contas e links de configuração não abriram corretamente.
- Não há confirmação de Meta App criado, token, WhatsApp Cloud API, número registrado na API, conta Instagram profissional ou permissões de mensagens aprovadas.
- Portanto, o sistema pode receber a implementação e preparar a interface, mas o envio real permanece desativado até a conexão oficial e a autorização da usuária.



### Implementação inicial da Central de Atendimento — 05/12/2026
- Criadas as tabelas `message_contact_preferences` e `message_queue` para registrar consentimento específico de WhatsApp, origem/UTMs e próximos passos por canal.
- O formulário público único ganhou um opt-in de WhatsApp separado, opcional e desmarcado por padrão.
- A origem de tráfego é capturada por `utm_source`, `utm_medium` e `utm_campaign`; `utm_source=instagram`, `facebook`, `messenger` ou `whatsapp` identifica o canal atribuído, sem presumir que isso autorize iniciar uma DM.
- Ao receber um lead, o sistema prepara registros na fila. WhatsApp fica aguardando conexão oficial quando há opt-in; Instagram/Messenger ficam aguardando a pessoa iniciar a conversa; WhatsApp sem opt-in fica bloqueado.
- Criada a tela `/central-atendimento`, disponível aos três perfis com filtro de empresa e atribuição de colaborador.
- **Limite desta etapa:** não existe envio de mensagens, integração Meta, webhook de mensagens nem conexão de contas ativada. Nenhum disparo automático foi habilitado. A fila é apenas preparação/auditoria.
- **Migração necessária:** as tabelas novas serão criadas pela rotina de migração do ambiente de staging (`RUN_DB_MIGRATIONS=true`). Não habilitar essa variável na produção.
- **Validação pendente:** conferir deploy de staging, executar migração no banco de staging, testar o formulário e verificar isolamento MASTER/COMPANY_ADMIN/COLLABORATOR antes de considerar a etapa concluída.
