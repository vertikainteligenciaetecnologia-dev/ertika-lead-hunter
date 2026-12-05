"""Official Meta Lead Ads webhook integration for Lead Hunter.

Requires a Meta app configured for Page webhooks (leadgen), a long-lived
Page access token, App Secret, verify token, and leads_retrieval permission.
Only imports leads from an explicitly mapped form and an explicitly answered
contact-consent field. Instagram Lead Ads are delivered through the linked
Facebook Page's leadgen webhook.
"""
import hashlib
import hmac
import json
import os
import urllib.parse
import urllib.request
import urllib.error

from flask import request, abort, jsonify, render_template_string, redirect, url_for, flash


def register_meta_lead_ads(app, db, Campaign, Lead, clean_text,
                           normalize_phone, normalize_email, utc_now, audit,
                           current_user, roles_required, ROLE_MASTER, page,
                           csrf_field, distribute_one_lead):
    def read_profile(campaign):
        try:
            value = json.loads(campaign.target_profile or "{}")
            return value if isinstance(value, dict) else {}
        except (TypeError, ValueError):
            return {}

    def read_config(campaign):
        try:
            value = json.loads(campaign.qualification_questions or "{}")
            return value if isinstance(value, dict) else {}
        except (TypeError, ValueError):
            return {}

    def field_map(field_data):
        result = {}
        for field in field_data or []:
            if not isinstance(field, dict):
                continue
            name = str(field.get("name") or "").strip().lower()
            values = field.get("values") or []
            if name and values:
                result[name] = values[0]
        return result

    def affirmative(value):
        return str(value or "").strip().lower() in (
            "1", "true", "yes", "sim", "aceito", "autorizo", "concordo"
        )

    def fetch_meta_lead(lead_id):
        token = os.getenv("META_PAGE_ACCESS_TOKEN", "").strip()
        version = os.getenv("META_GRAPH_API_VERSION", "v27.0").strip()
        if not token:
            raise RuntimeError("META_PAGE_ACCESS_TOKEN não configurado.")
        query = urllib.parse.urlencode({
            "fields": "id,created_time,field_data,form_id,ad_id",
            "access_token": token,
        })
        url = "https://graph.facebook.com/{}/{}?{}".format(
            version, urllib.parse.quote(str(lead_id), safe=""), query
        )
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            app.logger.error("Meta lead retrieval failed HTTP %s", exc.code)
            raise RuntimeError("A Meta não autorizou a leitura deste lead.") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            app.logger.exception("Meta API connection error")
            raise RuntimeError("Não foi possível conectar à API da Meta.") from exc

    def find_campaign(form_id):
        for campaign in Campaign.query.filter_by(status="Ativa").all():
            profile = read_profile(campaign)
            config = read_config(campaign)
            if (profile.get("kind") == "VH_INTENT_CAPTURE"
                    and profile.get("provider") == "Meta Lead Ads"
                    and str(config.get("meta_form_id") or "") == str(form_id)):
                return campaign, profile, config
        return None, None, None

    def ingest(lead_id, page_id=None):
        remote = fetch_meta_lead(lead_id)
        form_id = remote.get("form_id")
        campaign, campaign_profile, config = find_campaign(form_id)
        if not campaign:
            app.logger.warning("Meta lead ignored: no campaign mapped for form %s", form_id)
            return "unmapped"
        fields = field_map(remote.get("field_data"))
        consent_field = str(config.get("meta_consent_field") or "").lower()
        consent_text = clean_text(config.get("meta_consent_text"), 1500)
        if not consent_field or not consent_text or not affirmative(fields.get(consent_field)):
            app.logger.warning("Meta lead ignored: explicit contact consent absent (form %s)", form_id)
            return "no_consent"

        external_id = str(remote.get("id") or lead_id)
        if Lead.query.filter_by(external_lead_id=external_id).first():
            return "duplicate"

        name = clean_text(fields.get("full_name") or fields.get("name"), 180)
        if not name:
            name = clean_text(" ".join(filter(None, [
                fields.get("first_name"), fields.get("last_name")
            ])), 180)
        phone = normalize_phone(fields.get("phone_number") or fields.get("phone"))
        email = normalize_email(fields.get("email")) or None
        if not name or (len(phone) < 10 and not email):
            return "invalid"

        share_field = str(config.get("meta_share_field") or "").lower()
        share_consent_text = clean_text(config.get("meta_share_consent_text"), 1500)
        share_consent = bool(
            share_field and share_consent_text
            and affirmative(fields.get(share_field))
        )
        consent_evidence = "Contato: " + consent_text
        if share_consent:
            consent_evidence += "\\nCompartilhamento: " + share_consent_text
        data = {
            "provider": "Meta Lead Ads",
            "meta_form_id": str(form_id or ""),
            "meta_ad_id": str(remote.get("ad_id") or ""),
            "meta_page_id": str(page_id or ""),
            "meta_created_time": str(remote.get("created_time") or ""),
            "intent": clean_text(fields.get("what_is_your_need") or fields.get("need") or fields.get("message"), 1000),
        }
        lead = Lead(
            company_id=campaign.company_id,
            assigned_user_id=None,
            name=name,
            phone=phone or None,
            email=email,
            city=clean_text(fields.get("city"), 120) or None,
            state=clean_text(fields.get("state"), 80) or None,
            modality=campaign.offer,
            campaign_id=campaign.id,
            external_lead_id=external_id,
            vertical=campaign.segment,
            qualification_data=json.dumps(data, ensure_ascii=False),
            quality_score=70 if phone and email else 55,
            status="Novo",
            source="Meta Lead Ads",
            notes="Lead recebido por formulário Meta. Consentimento de contato conferido no campo configurado.",
            consent_contact=True,
            consent_share=share_consent,
            consent_text=consent_evidence,
            consent_at=utc_now(),
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        db.session.add(lead)
        db.session.flush()
        if share_consent:
            distribute_one_lead(lead, actor_id=None)
        campaign_profile["captured_count"] = int(campaign_profile.get("captured_count", 0)) + 1
        campaign.target_profile = json.dumps(campaign_profile, ensure_ascii=False)
        campaign.updated_at = utc_now()
        audit("LEAD_META_RECEBIDO", "Formulário {} / lead {}".format(form_id, external_id),
              company_id=campaign.company_id)
        db.session.commit()
        return "created"

    @app.route("/master/captacao-intencao/<int:campaign_id>/configurar-meta", methods=["GET", "POST"])
    @roles_required(ROLE_MASTER)
    def configure_meta_lead_ads(campaign_id):
        campaign = db.session.get(Campaign, campaign_id)
        if not campaign:
            abort(404)
        profile = read_profile(campaign)
        if profile.get("kind") != "VH_INTENT_CAPTURE" or profile.get("provider") != "Meta Lead Ads":
            abort(404)
        config = read_config(campaign)
        if request.method == "POST":
            config["meta_form_id"] = clean_text(request.form.get("form_id"), 100)
            config["meta_consent_field"] = clean_text(request.form.get("consent_field"), 100).lower()
            config["meta_consent_text"] = clean_text(request.form.get("consent_text"), 1500)
            config["meta_share_field"] = clean_text(request.form.get("share_field"), 100).lower()
            config["meta_share_consent_text"] = clean_text(
                request.form.get("share_consent_text"), 1500
            )
            if (not config["meta_form_id"] or not config["meta_consent_field"]
                    or not config["meta_consent_text"]
                    or (config["meta_share_field"] and not config["meta_share_consent_text"])):
                flash("Informe o formulário e a autorização de contato. Se habilitar compartilhamento, informe também o campo e o texto específico dessa autorização.", "warning")
            else:
                campaign.qualification_questions = json.dumps(config, ensure_ascii=False)
                campaign.updated_at = utc_now()
                audit("META_FORM_CONFIGURADO", "Formulário {}".format(config["meta_form_id"]),
                      company_id=None, user_id=current_user().id)
                db.session.commit()
                flash("Formulário Meta vinculado ao funil.", "success")
                return redirect(url_for("master_intent_capture", campaign_id=campaign.id))
        content = """
        <div class="panel"><h3>Conectar formulário do Facebook / Instagram</h3>
        <p>Os anúncios de cadastro do Instagram também entregam os leads pela Página do Facebook vinculada.</p>
        <form method="post">{csrf}
        <label>ID do formulário instantâneo (Lead Form ID)</label>
        <input name="form_id" value="{form_id}" required>
        <label>Nome do campo de autorização para contato</label>
        <input name="consent_field" value="{consent_field}" placeholder="ex.: autorizo_contato" required>
        <label>Texto exato de autorização apresentado no formulário</label>
        <textarea name="consent_text" required>{consent_text}</textarea>
        <label>Campo separado para autorização de compartilhamento (opcional)</label>
        <input name="share_field" value="{share_field}" placeholder="ex.: autorizo_compartilhamento">
        <label>Texto exato da autorização de compartilhamento (obrigatório se o campo acima for usado)</label>
        <textarea name="share_consent_text">{share_consent_text}</textarea>
        <button class="btn btn-primary">Salvar vínculo do formulário</button></form></div>
        <div class="panel"><b>Configuração necessária no ambiente do serviço:</b>
        <ul><li>META_APP_SECRET</li><li>META_VERIFY_TOKEN</li><li>META_PAGE_ACCESS_TOKEN</li><li>META_GRAPH_API_VERSION (padrão v27.0)</li></ul>
        <p>O app Meta também precisa estar aprovado para leads_retrieval, pages_manage_metadata e permissões aplicáveis; a Página precisa assinar o evento leadgen.</p></div>
        """.format(
            csrf=csrf_field(),
            form_id=clean_text(config.get("meta_form_id"),100),
            consent_field=clean_text(config.get("meta_consent_field"),100),
            consent_text=clean_text(config.get("meta_consent_text"),1500),
            share_field=clean_text(config.get("meta_share_field"),100),
            share_consent_text=clean_text(config.get("meta_share_consent_text"),1500),
        )
        return page("Configurar Meta Lead Ads", content, current_user())

    @app.route("/webhooks/meta/leadgen", methods=["GET"])
    def meta_leadgen_verify():
        mode = request.args.get("hub.mode", "")
        token = request.args.get("hub.verify_token", "")
        challenge = request.args.get("hub.challenge", "")
        expected = os.getenv("META_VERIFY_TOKEN", "")
        if mode == "subscribe" and expected and hmac.compare_digest(token, expected):
            return challenge, 200, {"Content-Type": "text/plain"}
        abort(403)

    @app.route("/webhooks/meta/leadgen", methods=["POST"])
    def meta_leadgen_receive():
        secret = os.getenv("META_APP_SECRET", "").encode("utf-8")
        signature = request.headers.get("X-Hub-Signature-256", "")
        raw = request.get_data(cache=True)
        if not secret or not signature.startswith("sha256="):
            abort(401)
        expected = "sha256=" + hmac.new(secret, raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            abort(401)
        payload = request.get_json(silent=True) or {}
        if payload.get("object") != "page":
            return jsonify({"ok": True, "ignored": True}), 200
        outcomes = []
        had_errors = False
        for entry in payload.get("entry", []):
            page_id = entry.get("id")
            for change in entry.get("changes", []):
                if change.get("field") != "leadgen":
                    continue
                lead_id = (change.get("value") or {}).get("leadgen_id")
                if not lead_id:
                    continue
                try:
                    outcomes.append(ingest(lead_id, page_id))
                except Exception:
                    db.session.rollback()
                    app.logger.exception("Could not import Meta lead %s", lead_id)
                    outcomes.append("error")
                    had_errors = True
        # Responder com erro transitório para que a Meta tente reenviar.
        # Eventos já processados são idempotentes e serão reconhecidos como duplicados.
        return jsonify({"ok": not had_errors, "results": outcomes}), (
            503 if had_errors else 200
        )
