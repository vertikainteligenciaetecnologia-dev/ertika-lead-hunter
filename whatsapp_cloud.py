"""Integração segura com WhatsApp Business Cloud API para o Lead Hunter.

Envios externos ficam desligados por padrão. Para ativá-los, a Vértika precisa
configurar as credenciais no Render e aprovar o modelo de mensagem na Meta.
"""
import hashlib
import hmac
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from flask import abort, jsonify, request


def register_whatsapp_cloud(app, db, Lead, MessageQueue,
                            MessageContactPreference, clean_text,
                            normalize_phone, utc_now, logger):
    def env_enabled(name):
        return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "sim", "on")

    def graph_version():
        return os.getenv("META_GRAPH_API_VERSION", "v27.0").strip() or "v27.0"

    def graph_post(endpoint, payload):
        token = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
        if not token:
            raise RuntimeError("WHATSAPP_ACCESS_TOKEN não configurado.")
        url = "https://graph.facebook.com/{}/{}".format(
            graph_version(), endpoint.lstrip("/")
        )
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:1200]
            logger.error("WhatsApp Cloud API HTTP %s: %s", exc.code, detail)
            raise RuntimeError("A Meta recusou o envio da mensagem (HTTP {}).".format(exc.code)) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            logger.exception("Falha de conexão com WhatsApp Cloud API.")
            raise RuntimeError("Não foi possível conectar à API do WhatsApp.") from exc

    def update_queue(queue, status, reason=None, provider_id=None):
        queue.status = status
        queue.reason = clean_text(reason, 500) or None
        if provider_id:
            queue.provider_message_id = clean_text(provider_id, 180)
        queue.updated_at = utc_now()
        db.session.commit()

    def send_welcome_for_lead(lead_id):
        """Envia template aprovado somente com opt-in específico e ativação explícita."""
        lead = db.session.get(Lead, int(lead_id))
        if not lead:
            return {"ok": False, "status": "LEAD_NAO_ENCONTRADO"}
        # Este envio é exclusivo para interessados na própria plataforma Vértika.
        # Nunca usar a integração institucional para leads pertencentes a clientes.
        if lead.company_id is not None or lead.source != "Formulário público":
            return {"ok": False, "status": "FORA_DO_ESCOPO_INSTITUCIONAL"}

        preference = MessageContactPreference.query.filter_by(
            lead_id=lead.id
        ).first()
        queue = MessageQueue.query.filter_by(
            lead_id=lead.id, channel="WHATSAPP"
        ).order_by(MessageQueue.created_at.desc()).first()

        if not preference or not preference.whatsapp_opt_in:
            if queue:
                update_queue(queue, "BLOQUEADO_SEM_OPTIN",
                             "Não existe autorização específica para WhatsApp.")
            return {"ok": False, "status": "BLOQUEADO_SEM_OPTIN"}

        if not queue:
            queue = MessageQueue(
                lead_id=lead.id, company_id=lead.company_id,
                channel="WHATSAPP", recipient=lead.phone,
                status="AGUARDANDO_CONFIGURACAO",
                reason="Fila de envio não encontrada; mensagem não enviada.",
                source_channel=preference.source_channel,
                created_at=utc_now(), updated_at=utc_now()
            )
            db.session.add(queue)
            db.session.commit()

        if queue.status == "ENVIADA" and queue.provider_message_id:
            return {"ok": True, "status": "ENVIADA", "duplicate": True}

        if not env_enabled("WHATSAPP_AUTO_SEND_ENABLED"):
            update_queue(
                queue, "AGUARDANDO_CONFIGURACAO",
                "Envio automático desligado por segurança. Ative somente após validar número, token e modelo aprovado pela Meta."
            )
            return {"ok": False, "status": "AGUARDANDO_CONFIGURACAO"}

        phone_number_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
        template_name = os.getenv("WHATSAPP_WELCOME_TEMPLATE_NAME", "").strip()
        recipient = normalize_phone(queue.recipient or lead.phone)
        if not phone_number_id or not template_name or not recipient:
            update_queue(
                queue, "AGUARDANDO_CONFIGURACAO",
                "Faltam WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_WELCOME_TEMPLATE_NAME ou telefone válido."
            )
            return {"ok": False, "status": "AGUARDANDO_CONFIGURACAO"}

        payload = {
            "messaging_product": "whatsapp",
            "to": recipient,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": os.getenv("WHATSAPP_TEMPLATE_LANGUAGE", "pt_BR")},
                "components": [{
                    "type": "body",
                    "parameters": [{"type": "text", "text": clean_text(lead.name, 180) or "Olá"}]
                }]
            }
        }
        try:
            result = graph_post(phone_number_id + "/messages", payload)
            messages = result.get("messages") or []
            provider_id = messages[0].get("id") if messages else None
            update_queue(queue, "ENVIADA", "Modelo aprovado enviado pela WhatsApp Cloud API.", provider_id)
            return {"ok": True, "status": "ENVIADA", "provider_message_id": provider_id}
        except Exception as exc:
            db.session.rollback()
            queue = db.session.get(MessageQueue, queue.id)
            if queue:
                update_queue(queue, "FALHA_NO_ENVIO", str(exc))
            return {"ok": False, "status": "FALHA_NO_ENVIO"}

    def send_text_reply(recipient, text):
        phone_number_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
        if not phone_number_id:
            raise RuntimeError("WHATSAPP_PHONE_NUMBER_ID não configurado.")
        return graph_post(phone_number_id + "/messages", {
            "messaging_product": "whatsapp",
            "to": normalize_phone(recipient),
            "type": "text",
            "text": {"preview_url": False, "body": clean_text(text, 4000)}
        })

    @app.route("/webhooks/meta/whatsapp", methods=["GET"])
    def whatsapp_webhook_verify():
        mode = request.args.get("hub.mode", "")
        token = request.args.get("hub.verify_token", "")
        challenge = request.args.get("hub.challenge", "")
        expected = os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip()
        if not expected:
            expected = os.getenv("META_VERIFY_TOKEN", "").strip()
        if mode == "subscribe" and expected and hmac.compare_digest(token, expected):
            return challenge, 200, {"Content-Type": "text/plain"}
        abort(403)

    @app.route("/webhooks/meta/whatsapp", methods=["POST"])
    def whatsapp_webhook_receive():
        secret = (os.getenv("META_APP_SECRET") or os.getenv("WHATSAPP_APP_SECRET") or "").strip().encode("utf-8")
        signature = request.headers.get("X-Hub-Signature-256", "")
        raw = request.get_data(cache=True)
        if not secret or not signature.startswith("sha256="):
            abort(401)
        expected = "sha256=" + hmac.new(secret, raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            abort(401)

        payload = request.get_json(silent=True) or {}
        if payload.get("object") != "whatsapp_business_account":
            return jsonify({"ok": True, "ignored": True}), 200

        processed = 0
        errors = 0
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value") or {}
                contacts = {
                    str(item.get("wa_id") or ""): item
                    for item in (value.get("contacts") or [])
                }
                for message in value.get("messages") or []:
                    provider_id = clean_text(message.get("id"), 180)
                    sender = normalize_phone(message.get("from"))
                    if not provider_id or not sender:
                        continue
                    duplicate = MessageQueue.query.filter_by(
                        provider_message_id=provider_id
                    ).first()
                    if duplicate:
                        continue
                    try:
                        # Isola o canal institucional: não vincula mensagens
                        # recebidas a leads de empresas clientes, mesmo que o
                        # telefone coincida. Só procura contatos da Vértika.
                        lead = Lead.query.filter_by(
                            phone=sender, company_id=None
                        ).order_by(Lead.created_at.desc()).first()
                        contact = contacts.get(str(message.get("from") or ""), {})
                        profile = contact.get("profile") or {}
                        sender_name = clean_text(profile.get("name"), 180)
                        if not lead:
                            lead = Lead(
                                company_id=None, assigned_user_id=None,
                                name=sender_name or "Contato WhatsApp",
                                phone=sender, status="Novo",
                                source="WhatsApp — conversa iniciada",
                                consent_contact=False, consent_share=False,
                                consent_text="Pessoa iniciou uma conversa pelo WhatsApp. Atendimento restrito à solicitação recebida.",
                                created_at=utc_now(), updated_at=utc_now()
                            )
                            db.session.add(lead)
                            db.session.flush()

                        message_type = clean_text(message.get("type"), 40)
                        message_text = ""
                        if message_type == "text":
                            message_text = clean_text((message.get("text") or {}).get("body"), 2000)
                        elif message_type:
                            message_text = "Mensagem recebida do tipo: " + message_type

                        db.session.add(MessageQueue(
                            lead_id=lead.id, company_id=lead.company_id,
                            channel="WHATSAPP", recipient=sender,
                            status="RECEBIDA", reason="Mensagem iniciada pelo contato.",
                            source_channel="WHATSAPP",
                            message_preview=message_text or "Mensagem recebida.",
                            provider_message_id=provider_id,
                            created_at=utc_now(), updated_at=utc_now()
                        ))
                        db.session.commit()
                        processed += 1

                        # A resposta livre só é enviada após a pessoa iniciar a conversa.
                        if env_enabled("WHATSAPP_AUTO_REPLY_ENABLED"):
                            greeting = (
                                "Olá! 👋 Somos da Vértika Inteligência & Tecnologia. "
                                "Recebemos sua mensagem. Vamos ajudar você a conhecer "
                                "nossa plataforma Lead Hunter!"
                            )
                            try:
                                result = send_text_reply(sender, greeting)
                                sent = (result.get("messages") or [{}])[0].get("id")
                                db.session.add(MessageQueue(
                                    lead_id=lead.id, company_id=lead.company_id,
                                    channel="WHATSAPP", recipient=sender,
                                    status="ENVIADA", reason="Resposta automática a uma conversa iniciada pelo contato.",
                                    source_channel="WHATSAPP",
                                    message_preview=greeting,
                                    provider_message_id=sent,
                                    created_at=utc_now(), updated_at=utc_now()
                                ))
                                db.session.commit()
                            except Exception:
                                db.session.rollback()
                                logger.exception("Falha ao responder mensagem recebida no WhatsApp.")
                    except Exception:
                        db.session.rollback()
                        logger.exception("Falha ao registrar mensagem recebida do WhatsApp.")
                        errors += 1

        return jsonify({"ok": errors == 0, "processed": processed, "errors": errors}), (
            503 if errors else 200
        )

    return send_welcome_for_lead
