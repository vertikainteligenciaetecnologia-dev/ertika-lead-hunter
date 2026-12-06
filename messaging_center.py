"""Central de Atendimento Vértika — estrutura inicial segura.

Não envia mensagens automaticamente nesta etapa. Registra configurações,
conversas e filas como pendentes até a integração oficial e os consentimentos
específicos serem validados.
"""
import json
import html
import html
from datetime import datetime
from flask import request, redirect, url_for, abort, flash
from sqlalchemy import or_


def register_messaging_center(app, db, Lead, User, current_user, current_company,
                              roles_required, page, csrf_field, clean_text,
                              utc_now, audit, ROLE_MASTER, ROLE_ADMIN,
                              ROLE_COLLABORATOR):
    class MessagingChannelConfig(db.Model):
        __tablename__ = "messaging_channel_configs"
        id = db.Column(db.Integer, primary_key=True)
        company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=True, index=True)
        channel = db.Column(db.String(30), nullable=False)
        enabled = db.Column(db.Boolean, nullable=False, default=False)
        paused = db.Column(db.Boolean, nullable=False, default=True)
        welcome_template = db.Column(db.Text)
        updated_by = db.Column(db.Integer, db.ForeignKey("users.id"))
        updated_at = db.Column(db.DateTime, default=utc_now)
        __table_args__ = (db.UniqueConstraint("company_id", "channel", name="uq_msg_config_company_channel"),)

    class MessagingConversation(db.Model):
        __tablename__ = "messaging_conversations"
        id = db.Column(db.Integer, primary_key=True)
        company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=True, index=True)
        lead_id = db.Column(db.Integer, db.ForeignKey("leads.id"), nullable=False, index=True)
        channel = db.Column(db.String(30), nullable=False)
        external_thread_id = db.Column(db.String(180))
        status = db.Column(db.String(30), nullable=False, default="AGUARDANDO")
        last_message_at = db.Column(db.DateTime)
        created_at = db.Column(db.DateTime, default=utc_now)
        lead = db.relationship("Lead")

    class MessagingEvent(db.Model):
        __tablename__ = "messaging_events"
        id = db.Column(db.Integer, primary_key=True)
        company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=True, index=True)
        lead_id = db.Column(db.Integer, db.ForeignKey("leads.id"), index=True)
        channel = db.Column(db.String(30), nullable=False)
        direction = db.Column(db.String(12), nullable=False, default="OUT")
        status = db.Column(db.String(40), nullable=False, default="AGUARDANDO_AUTORIZACAO")
        body = db.Column(db.Text, nullable=False)
        provider_message_id = db.Column(db.String(180))
        consent_evidence = db.Column(db.Text)
        created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
        created_at = db.Column(db.DateTime, default=utc_now)
        lead = db.relationship("Lead")

    CHANNELS = ("WHATSAPP", "INSTAGRAM", "MESSENGER")
    CHANNEL_LABELS = {
        "WHATSAPP": "WhatsApp Cloud API",
        "INSTAGRAM": "Instagram Messaging API",
        "MESSENGER": "Facebook Messenger"
    }

    def visible_leads_query(actor):
        query = Lead.query
        if actor.role != ROLE_MASTER:
            if not actor.company_id:
                abort(403)
            query = query.filter(Lead.company_id == actor.company_id)
        if actor.role == ROLE_COLLABORATOR:
            query = query.filter(Lead.assigned_user_id == actor.id)
        return query

    def scoped_company_id(actor):
        return None if actor.role == ROLE_MASTER else actor.company_id

    @app.route("/central-atendimento", methods=["GET"])
    @roles_required(ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR)
    def messaging_center():
        actor = current_user()
        company_id = scoped_company_id(actor)
        configs = MessagingChannelConfig.query.filter_by(company_id=company_id).all()
        config_map = {c.channel: c for c in configs}
        if actor.role == ROLE_MASTER:
            events = MessagingEvent.query.order_by(MessagingEvent.created_at.desc()).limit(40).all()
            conversations = MessagingConversation.query.order_by(MessagingConversation.created_at.desc()).limit(40).all()
        else:
            allowed_ids = [row.id for row in visible_leads_query(actor).with_entities(Lead.id).all()]
            events = MessagingEvent.query.filter(
                MessagingEvent.company_id == company_id,
                MessagingEvent.lead_id.in_(allowed_ids) if allowed_ids else (Lead.id == -1)
            ).order_by(MessagingEvent.created_at.desc()).limit(40).all()
            conversations = MessagingConversation.query.filter(
                MessagingConversation.company_id == company_id,
                MessagingConversation.lead_id.in_(allowed_ids) if allowed_ids else (Lead.id == -1)
            ).order_by(MessagingConversation.created_at.desc()).limit(40).all()

        cards = ""
        for channel in CHANNELS:
            cfg = config_map.get(channel)
            active = bool(cfg and cfg.enabled and not cfg.paused)
            state = "Ativa" if active else ("Pausada" if cfg and cfg.paused else "Não conectada")
            cards += (
                '<div class="panel" style="min-width:220px;flex:1">'
                '<h3>' + CHANNEL_LABELS[channel] + '</h3>'
                '<p><b>' + state + '</b></p>'
                '<p class="muted">Envio externo bloqueado até configurar a API oficial.</p>'
                '</div>'
            )

        event_rows = ""
        for item in events:
            lead_name = item.lead.name if item.lead else "Lead"
            event_rows += (
                "<tr><td>" + str(item.id) + "</td><td>" + html.escape(html.escape(clean_text(lead_name, 120)))
                + "</td><td>" + html.escape(html.escape(CHANNEL_LABELS.get(item.channel, item.channel)))
                + "</td><td>" + html.escape(html.escape(clean_text(item.status, 60)))
                + "</td><td>" + html.escape(html.escape(clean_text(item.body, 180)))
                + "</td></tr>"
            )
        if not event_rows:
            event_rows = "<tr><td colspan='5'>Nenhuma mensagem registrada.</td></tr>"

        conversation_rows = ""
        for item in conversations:
            lead_name = item.lead.name if item.lead else "Lead"
            conversation_rows += (
                "<tr><td>" + str(item.id) + "</td><td>" + clean_text(lead_name, 120)
                + "</td><td>" + CHANNEL_LABELS.get(item.channel, item.channel)
                + "</td><td>" + clean_text(item.status, 60) + "</td></tr>"
            )
        if not conversation_rows:
            conversation_rows = "<tr><td colspan='4'>Nenhuma conversa vinculada.</td></tr>"

        settings_link = ""
        if actor.role in (ROLE_MASTER, ROLE_ADMIN):
            settings_link = '<a class="btn btn-primary" href="' + url_for("messaging_settings") + '">Configurar canais e mensagens</a>'

        content = """
        <div class="panel">
          <h2>Central de Atendimento</h2>
          <p>Gerencie WhatsApp, Instagram e Messenger em um só lugar. Nesta fase, o sistema registra configurações e histórico; o envio real permanece bloqueado até a conexão oficial, os consentimentos e as permissões serem validados.</p>
          <div style="display:flex;gap:14px;flex-wrap:wrap">{cards}</div>
          <p style="margin-top:18px">{settings_link}</p>
        </div>
        <div class="panel"><h3>Conversas vinculadas</h3>
          <div class="table-wrap"><table><thead><tr><th>ID</th><th>Lead</th><th>Canal</th><th>Status</th></tr></thead><tbody>{conversation_rows}</tbody></table></div>
        </div>
        <div class="panel"><h3>Histórico de mensagens e automações</h3>
          <div class="table-wrap"><table><thead><tr><th>ID</th><th>Lead</th><th>Canal</th><th>Status</th><th>Mensagem</th></tr></thead><tbody>{event_rows}</tbody></table></div>
        </div>
        """.format(cards=cards, settings_link=settings_link,
                   conversation_rows=conversation_rows, event_rows=event_rows)
        return page("Central de Atendimento", content, actor)

    @app.route("/central-atendimento/configuracoes", methods=["GET", "POST"])
    @roles_required(ROLE_MASTER, ROLE_ADMIN)
    def messaging_settings():
        actor = current_user()
        company_id = scoped_company_id(actor)
        if request.method == "POST":
            for channel in CHANNELS:
                cfg = MessagingChannelConfig.query.filter_by(
                    company_id=company_id, channel=channel
                ).first()
                if not cfg:
                    cfg = MessagingChannelConfig(company_id=company_id, channel=channel)
                    db.session.add(cfg)
                # A configuração pode ser preparada, mas o envio fica sempre pausado.
                cfg.enabled = request.form.get(channel.lower() + "_enabled") == "on"
                cfg.paused = True
                cfg.welcome_template = clean_text(
                    request.form.get(channel.lower() + "_template"), 2000
                )
                cfg.updated_by = actor.id
                cfg.updated_at = utc_now()
            audit("CENTRAL_MENSAGENS_CONFIGURADA",
                  "Canais preparados; envios mantidos pausados.", company_id=company_id,
                  user_id=actor.id)
            db.session.commit()
            flash("Configurações salvas. Os canais continuam pausados até a integração oficial e a validação dos consentimentos.", "success")
            return redirect(url_for("messaging_settings"))

        configs = {c.channel: c for c in MessagingChannelConfig.query.filter_by(company_id=company_id).all()}
        fields = ""
        for channel in CHANNELS:
            cfg = configs.get(channel)
            checked = "checked" if cfg and cfg.enabled else ""
            template = (cfg.welcome_template or "") if cfg else ""
            fields += (
                '<div class="panel"><h3>' + CHANNEL_LABELS[channel] + '</h3>'
                '<label><input type="checkbox" name="' + channel.lower() + '_enabled" ' + checked + '> Preparar este canal para integração</label>'
                '<label>Modelo de mensagem inicial (rascunho)</label>'
                '<textarea name="' + channel.lower() + '_template" rows="4">'
                + html.escape(template, quote=True)
                + '</textarea></div>'
            )
        content = """
        <div class="panel"><h2>Configurações de mensagens</h2>
          <p>Os modelos abaixo são apenas rascunhos. Nenhuma mensagem será enviada por esta tela. A opção de ativação prepara o canal, mas o bloqueio de envio permanece ligado.</p>
          <form method="post">{csrf}{fields}
            <button class="btn btn-primary" type="submit">Salvar configurações</button>
            <a class="btn" href="{back}">Voltar à Central</a>
          </form>
        </div>
        <div class="panel"><h3>O que falta para liberar envios</h3>
          <ul>
            <li>WhatsApp: conta WhatsApp Business Platform/Cloud API, número verificado e modelos aprovados quando exigidos.</li>
            <li>Instagram e Messenger: contas profissionais/Página autorizadas, permissões e conversa iniciada pela pessoa dentro da janela permitida.</li>
            <li>Consentimento específico e comprovável para contato pelo WhatsApp; consentimento genérico não será tratado como autorização suficiente.</li>
            <li>Tokens e segredos configurados como variáveis protegidas no Render, nunca no código.</li>
          </ul>
        </div>
        """.format(csrf=csrf_field(), fields=fields, back=url_for("messaging_center"))
        return page("Configurações da Central de Atendimento", content, actor)

    # Publica o endpoint para os grupos de navegação já existentes.
    import sys
    main_module = sys.modules.get("main")
    if main_module and hasattr(main_module, "navigation_items"):
        original = main_module.navigation_items
        if not getattr(original, "_messaging_center_wrapped", False):
            def navigation_with_messaging(user):
                items = original(user)
                if user and user.role in (ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR):
                    items.append(("Central de Atendimento", "messaging_center"))
                return items
            navigation_with_messaging._messaging_center_wrapped = True
            main_module.navigation_items = navigation_with_messaging

    return {
        "MessagingChannelConfig": MessagingChannelConfig,
        "MessagingConversation": MessagingConversation,
        "MessagingEvent": MessagingEvent,
    }
