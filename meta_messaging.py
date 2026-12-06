"""Recepção institucional de mensagens do Instagram e Messenger via Meta.
Somente registra conversas iniciadas pelo usuário; resposta automática desligada por padrão.
"""
import hashlib
import hmac
import json
import os
import urllib.error
import urllib.request
from flask import abort, jsonify, request


def register_meta_messaging(app, db, Lead, MessageQueue, clean_text,
                            utc_now, logger):
    def enabled(name):
        return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "sim", "on")

    def graph_post(payload):
        token = os.getenv("META_PAGE_ACCESS_TOKEN", "").strip()
        version = os.getenv("META_GRAPH_API_VERSION", "v27.0").strip() or "v27.0"
        if not token:
            raise RuntimeError("META_PAGE_ACCESS_TOKEN não configurado.")
        req = urllib.request.Request(
            "https://graph.facebook.com/{}/me/messages".format(version),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={"Authorization": "Bearer " + token,
                     "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            logger.error("Meta messaging HTTP %s: %s", exc.code,
                         exc.read().decode("utf-8", errors="replace")[:1000])
            raise RuntimeError("A Meta recusou a resposta da conversa.") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            logger.exception("Falha de conexão com Meta messaging.")
            raise RuntimeError("Não foi possível conectar à API da Meta.") from exc

    def verify_signature(raw):
        secret = os.getenv("META_APP_SECRET", "").strip().encode("utf-8")
        signature = request.headers.get("X-Hub-Signature-256", "")
        if not secret or not signature.startswith("sha256="):
            abort(401)
        expected = "sha256=" + hmac.new(secret, raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            abort(401)

    @app.route("/webhooks/meta/messaging", methods=["GET"])
    def meta_messaging_verify():
        mode = request.args.get("hub.mode", "")
        token = request.args.get("hub.verify_token", "")
        challenge = request.args.get("hub.challenge", "")
        expected = (os.getenv("META_VERIFY_TOKEN") or
                    os.getenv("WHATSAPP_VERIFY_TOKEN") or "").strip()
        if mode == "subscribe" and expected and hmac.compare_digest(token, expected):
            return challenge, 200, {"Content-Type": "text/plain"}
        abort(403)

    @app.route("/webhooks/meta/messaging", methods=["POST"])
    def meta_messaging_receive():
        raw = request.get_data(cache=True)
        verify_signature(raw)
        payload = request.get_json(silent=True) or {}
        platform = payload.get("object")
        if platform not in ("page", "instagram"):
            return jsonify({"ok": True, "ignored": True}), 200
        processed = errors = 0
        for entry in payload.get("entry", []):
            for event in entry.get("messaging", []):
                sender = clean_text((event.get("sender") or {}).get("id"), 180)
                message = event.get("message") or {}
                mid = clean_text(message.get("mid"), 180)
                if not sender or not mid or message.get("is_echo"):
                    continue
                channel = "INSTAGRAM" if platform == "instagram" else "MESSENGER"
                try:
                    if MessageQueue.query.filter_by(provider_message_id=mid).first():
                        continue
                    previous = MessageQueue.query.filter_by(
                        channel=channel, recipient=sender, company_id=None
                    ).order_by(MessageQueue.created_at.desc()).first()
                    lead = db.session.get(Lead, previous.lead_id) if previous else None
                    if not lead:
                        lead = Lead(
                            company_id=None, assigned_user_id=None,
                            name="Contato " + channel.title(), phone=None,
                            status="Novo", source=channel + " — conversa iniciada",
                            consent_contact=False, consent_share=False,
                            consent_text="Pessoa iniciou conversa privada; registro limitado ao atendimento solicitado.",
                            created_at=utc_now(), updated_at=utc_now())
                        db.session.add(lead)
                        db.session.flush()
                    body = clean_text(message.get("text"), 2000)
                    if not body:
                        body = "Mensagem recebida com anexo." if message.get("attachments") else "Mensagem recebida."
                    db.session.add(MessageQueue(
                        lead_id=lead.id, company_id=None, channel=channel,
                        recipient=sender, status="RECEBIDA",
                        reason="Mensagem iniciada pelo contato.", source_channel=channel,
                        message_preview=body, provider_message_id=mid,
                        created_at=utc_now(), updated_at=utc_now()))
                    db.session.commit()
                    processed += 1
                    # Resposta pontual somente após mensagem recebida; sem campanhas.
                    if enabled("META_SOCIAL_AUTO_REPLY_ENABLED"):
                        greeting = ("Olá! Somos da Vértika Inteligência & Tecnologia. "
                                    "Recebemos sua mensagem sobre o Lead Hunter. "
                                    "Nossa equipe vai ajudar você por aqui!")
                        try:
                            result = graph_post({
                                "recipient": {"id": sender}, "messaging_type": "RESPONSE",
                                "message": {"text": greeting}})
                            response_id = clean_text(result.get("message_id"), 180)
                            db.session.add(MessageQueue(
                                lead_id=lead.id, company_id=None, channel=channel,
                                recipient=sender, status="ENVIADA",
                                reason="Resposta automática a conversa iniciada pelo contato.",
                                source_channel=channel, message_preview=greeting,
                                provider_message_id=response_id or None,
                                created_at=utc_now(), updated_at=utc_now()))
                            db.session.commit()
                        except Exception:
                            db.session.rollback()
                            logger.exception("Falha ao responder conversa Meta.")
                except Exception:
                    db.session.rollback()
                    logger.exception("Falha ao registrar mensagem Meta.")
                    errors += 1
        return jsonify({"ok": errors == 0, "processed": processed, "errors": errors}), (503 if errors else 200)
