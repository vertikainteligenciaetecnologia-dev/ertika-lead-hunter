"""Multichannel lead-intent ingestion for Vértika Lead Hunter.

This module deliberately does not scrape private social accounts, harvest
personal data from comments/likes, bypass platform controls, or infer consent.
It accepts leads from authorized form submissions, partner exports, and
official ad-lead integrations after the provider has granted access.
"""
import csv
import io
import json
from datetime import datetime

from flask import request, redirect, url_for, flash, abort, render_template_string


def register_intent_capture(app, db, Campaign, Lead, current_user, page,
                            roles_required, ROLE_MASTER, clean_text,
                            normalize_phone, normalize_email, utc_now, audit,
                            csrf_field, distribute_one_lead):
    import html

    PROVIDERS = [
        ("Meta Lead Ads", "Facebook/Instagram Lead Ads via official Meta integration"),
        ("Formulário próprio", "Formulário público com consentimento"),
        ("Parceiro autorizado", "Parceiro com autorização e prova de origem"),
        ("Importação CSV", "Arquivo exportado de fonte autorizada"),
        ("LinkedIn Lead Gen Forms", "Recebimento por CSV ou webhook autorizado; conector nativo ainda não ativado"),
        ("TikTok Lead Generation", "Recebimento por CSV ou webhook autorizado; conector nativo ainda não ativado"),
        ("Webhook/API", "Integração server-to-server autenticada"),
    ]

    def profile(campaign):
        try:
            value = json.loads(campaign.target_profile or "{}")
            return value if isinstance(value, dict) else {}
        except (TypeError, ValueError):
            return {}

    def state(campaign):
        try:
            value = json.loads(campaign.qualification_questions or "{}")
            return value if isinstance(value, dict) else {}
        except (TypeError, ValueError):
            return {}

    def add_lead(campaign, row, source, proof):
        name = clean_text(row.get("name") or row.get("full_name"), 180)
        phone = normalize_phone(row.get("phone") or row.get("phone_number"))
        email = normalize_email(row.get("email")) or None
        consent = str(row.get("consent_contact", "")).strip().lower() in (
            "1", "true", "yes", "sim", "checked"
        )
        consent_text = clean_text(row.get("consent_text"), 1500)
        if not name or (len(phone) < 10 and not email):
            return "invalid"
        if not consent or not consent_text:
            return "no_consent"
        external_id = clean_text(row.get("external_id") or row.get("lead_id"), 180)
        duplicate_query = Lead.query.filter_by(campaign_id=campaign.id)
        if external_id:
            duplicate_query = duplicate_query.filter_by(external_lead_id=external_id)
        else:
            duplicate_query = duplicate_query.filter(
                (Lead.phone == phone) if phone else (Lead.email == email)
            )
        if duplicate_query.first():
            return "duplicate"
        data = {
            "intent": clean_text(row.get("intent") or row.get("need"), 1200),
            "source_provider": source,
            "source_proof": proof,
            "external_id": external_id or None,
            "campaign": campaign.name,
        }
        lead = Lead(
            company_id=campaign.company_id,
            assigned_user_id=None,
            name=name, phone=phone or None, email=email,
            city=clean_text(row.get("city"), 120) or None,
            state=clean_text(row.get("state"), 80) or None,
            modality=campaign.offer, campaign_id=campaign.id,
            external_lead_id=external_id or None,
            vertical=campaign.segment,
            source=source,
            qualification_data=json.dumps(data, ensure_ascii=False),
            quality_score=65 if phone and email else 50,
            status="Novo",
            consent_contact=True,
            consent_share=str(row.get("consent_share", "")).lower() in ("1","true","yes","sim"),
            consent_text=consent_text,
            consent_at=utc_now(),
            notes="Lead recebido por fonte autorizada; conferir escopo do consentimento antes de contato.",
            created_at=utc_now(), updated_at=utc_now(),
        )
        db.session.add(lead)
        db.session.flush()
        if lead.consent_share:
            distribute_one_lead(lead, actor_id=None)
        return "created"

    @app.route("/master/captacao-intencao", methods=["GET", "POST"])
    @roles_required(ROLE_MASTER)
    def master_intent_capture():
        actor = current_user()
        if request.method == "POST":
            category = clean_text(request.form.get("category"), 120)
            if category == "Outro":
                category = clean_text(request.form.get("custom_category"), 120)
            region = clean_text(request.form.get("region"), 180)
            target = request.form.get("target_count", "50")
            try:
                target = int(target)
            except (ValueError, TypeError):
                target = 0
            provider = clean_text(request.form.get("provider"), 80)
            if not category or not 1 <= target <= 5000:
                flash("Informe o nicho e uma meta entre 1 e 5.000 leads.", "warning")
                return redirect(url_for("master_intent_capture"))
            campaign = Campaign(
                company_id=None,
                name="Intenção — {} — {}".format(category, region or "Brasil"),
                segment=category, offer="Atendimento de interesse declarado",
                description="Captação multicanal somente por fontes autorizadas.",
                target_profile=json.dumps({
                    "kind":"VH_INTENT_CAPTURE", "category":category,
                    "region":region, "target_count":target,
                    "captured_count":0, "duplicate_count":0,
                    "invalid_count":0, "no_consent_count":0,
                    "provider":provider,
                }, ensure_ascii=False),
                region=region, status="Ativa",
                qualification_questions=json.dumps({
                    "kind":"VH_INTENT_CAPTURE", "provider":provider
                }, ensure_ascii=False),
                created_by=actor.id, created_at=utc_now(), updated_at=utc_now()
            )
            db.session.add(campaign)
            db.session.flush()
            audit("CAPTACAO_INTENCAO_CRIADA",
                  "{} / {} / meta {}".format(category, provider, target),
                  company_id=None, user_id=actor.id)
            db.session.commit()
            return redirect(url_for("master_intent_capture", campaign_id=campaign.id))

        chosen_id=request.args.get("campaign_id",type=int)
        chosen=db.session.get(Campaign,chosen_id) if chosen_id else None
        if chosen and profile(chosen).get("kind")!="VH_INTENT_CAPTURE":
            abort(404)
        campaigns=[]
        for item in Campaign.query.order_by(Campaign.created_at.desc()).limit(300).all():
            p=profile(item)
            if p.get("kind")=="VH_INTENT_CAPTURE":
                campaigns.append((item,p))
        options="".join('<option value="{}">{}</option>'.format(html.escape(k,quote=True),html.escape(k)) for k,_ in PROVIDERS)
        form="""
        <div class="panel"><h3>Nova captação de pessoas com intenção</h3>
        <p class="muted">Use formulários e fontes que entregam leads voluntariamente, não listas extraídas de perfis ou comentários.</p>
        <form method="post">{csrf}
        <label>Nicho</label><select name="category" id="intent-category" required>
        <option value="">Selecione</option><option>Redução de juros</option><option>Financiamento</option><option>Empréstimo</option><option>Seguros</option><option>Imobiliário</option><option>Serviços profissionais</option><option>Outro</option></select>
        <div id="intent-custom" style="display:none"><label>Outro nicho</label><input name="custom_category"></div>
        <label>Região desejada (opcional)</label><input name="region" placeholder="Estado, cidade ou Brasil">
        <label>Meta de leads</label><input type="number" name="target_count" min="1" max="5000" value="50" required>
        <label>Fonte prevista</label><select name="provider" required>{providers}</select>
        <button class="btn btn-primary">Criar funil de intenção</button></form></div>
        <script>(function(){const s=document.getElementById('intent-category'),w=document.getElementById('intent-custom');function f(){w.style.display=s.value==='Outro'?'block':'none'}s.addEventListener('change',f);f()})();</script>
        """.replace("{csrf}",csrf_field()).replace("{providers}",options)
        cards=""
        for item,p in campaigns:
            cards+='<a class="panel" style="display:block;color:inherit;text-decoration:none" href="{}"><b>{}</b><p>{} · {} / {} leads</p></a>'.format(
                url_for("master_intent_capture",campaign_id=item.id),
                html.escape(item.name),html.escape(item.region or "Brasil"),
                int(p.get("captured_count",0)),int(p.get("target_count",0)))
        detail=""
        if chosen:
            p=profile(chosen)
            leads=Lead.query.filter_by(campaign_id=chosen.id).order_by(Lead.created_at.desc()).all()
            rows=""
            for lead in leads:
                rows+="<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                    html.escape(lead.name),html.escape(lead.phone or lead.email or "—"),
                    html.escape(lead.source or "—"),html.escape(lead.status or "Novo"))
            detail="""
            <div class="panel"><h3>{name}</h3><p>Recebidos: <b>{count}</b> / {target} · Duplicados: {dupes} · Sem consentimento: {no}</p>
            <p class="muted">Fonte prevista: {provider}. Este funil não pesquisa pessoas automaticamente. Recebe leads por formulário com consentimento, importação CSV autorizada ou webhook autenticado. Meta Lead Ads exige conexão oficial e autorização da conta; LinkedIn e TikTok ainda não têm conector nativo ativado.</p>
            {integration_links}
            <div class="table-wrap"><table><thead><tr><th>Nome</th><th>Contato</th><th>Origem</th><th>Status</th></tr></thead><tbody>{rows}</tbody></table></div></div>
            """.format(name=html.escape(chosen.name),count=int(p.get("captured_count",0)),
                target=int(p.get("target_count",0)),dupes=int(p.get("duplicate_count",0)),
                no=int(p.get("no_consent_count",0)),provider=html.escape(str(p.get("provider",""))),
                rows=rows or "<tr><td colspan='4'>Nenhum lead recebido ainda.</td></tr>",
                integration_links=(
                    ('<p><a class="btn btn-primary" href="' + url_for("configure_meta_lead_ads",campaign_id=chosen.id) + '">Configurar formulário Meta</a> · ')
                    if p.get("provider") == "Meta Lead Ads" else "<p>"
                ) + '<a href="' + url_for("intent_capture_csv_form",campaign_id=chosen.id) + '">Importar CSV autorizado</a></p>')
        return page("Captação por intenção",form+detail+"<h3>Funis de intenção</h3>"+(cards or "<p>Nenhum funil criado.</p>"),actor)

    @app.route("/master/captacao-intencao/<int:campaign_id>/importar-csv",methods=["POST"])
    @roles_required(ROLE_MASTER)
    def import_intent_capture_csv(campaign_id):
        campaign=db.session.get(Campaign,campaign_id)
        if not campaign or profile(campaign).get("kind")!="VH_INTENT_CAPTURE":
            abort(404)
        upload=request.files.get("file")
        if not upload or not upload.filename.lower().endswith(".csv"):
            flash("Envie um arquivo CSV exportado de uma fonte autorizada.", "warning")
            return redirect(url_for("master_intent_capture",campaign_id=campaign_id))
        try:
            content=upload.stream.read(2_000_000).decode("utf-8-sig")
            reader=csv.DictReader(io.StringIO(content))
            counts={"created":0,"duplicate":0,"invalid":0,"no_consent":0}
            p=profile(campaign)
            for row in reader:
                if int(p.get("captured_count",0))+counts["created"]>=int(p.get("target_count",0)):
                    break
                outcome=add_lead(campaign,row,str(p.get("provider","CSV autorizado")),"Importação de arquivo fornecido pelo Master")
                counts[outcome]+=1
            p["captured_count"]=int(p.get("captured_count",0))+counts["created"]
            p["duplicate_count"]=int(p.get("duplicate_count",0))+counts["duplicate"]
            p["invalid_count"]=int(p.get("invalid_count",0))+counts["invalid"]
            p["no_consent_count"]=int(p.get("no_consent_count",0))+counts["no_consent"]
            campaign.target_profile=json.dumps(p,ensure_ascii=False)
            campaign.updated_at=utc_now()
            audit("CAPTACAO_INTENCAO_CSV","Importação: "+json.dumps(counts),
                  company_id=None,user_id=current_user().id)
            db.session.commit()
            flash("Importação concluída: {} leads adicionados; {} duplicados; {} sem consentimento; {} inválidos.".format(
                counts["created"],counts["duplicate"],counts["no_consent"],counts["invalid"]),"success")
        except Exception as exc:
            db.session.rollback()
            flash("Não foi possível importar o arquivo: "+str(exc),"warning")
        return redirect(url_for("master_intent_capture",campaign_id=campaign_id))

    @app.route("/master/captacao-intencao/<int:campaign_id>/importar-csv",methods=["GET"])
    @roles_required(ROLE_MASTER)
    def intent_capture_csv_form(campaign_id):
        campaign=db.session.get(Campaign,campaign_id)
        if not campaign or profile(campaign).get("kind")!="VH_INTENT_CAPTURE":
            abort(404)
        content="""
        <div class="panel"><h3>Importar leads com intenção</h3>
        <p>CSV deve conter: name, phone ou email, consent_contact, consent_text. Campos opcionais: external_id, city, state, intent, consent_share.</p>
        <form method="post" enctype="multipart/form-data">{csrf}<input type="file" name="file" accept=".csv" required><button class="btn btn-primary">Importar CSV autorizado</button></form></div>
        """.replace("{csrf}",csrf_field())
        return page("Importar leads autorizados",content,current_user())

    @app.route("/master/captacao-intencao/<int:campaign_id>/webhook",methods=["POST"])
    def intent_capture_webhook(campaign_id):
        campaign=db.session.get(Campaign,campaign_id)
        if not campaign or profile(campaign).get("kind")!="VH_INTENT_CAPTURE":
            abort(404)
        p=profile(campaign)
        import os, hmac
        secret=os.getenv("LEAD_INTENT_WEBHOOK_SECRET","")
        supplied=request.headers.get("X-Lead-Hunter-Token","")
        if not secret or not supplied or not hmac.compare_digest(secret,supplied):
            abort(401)
        payload=request.get_json(silent=True) or {}
        rows=payload.get("leads",[])
        if not isinstance(rows,list):
            abort(400)
        counts={"created":0,"duplicate":0,"invalid":0,"no_consent":0}
        for row in rows[:500]:
            if not isinstance(row,dict): 
                counts["invalid"]+=1; continue
            if int(p.get("captured_count",0))+counts["created"]>=int(p.get("target_count",0)):
                break
            outcome=add_lead(campaign,row,"Webhook autorizado","Integração autenticada; origem fornecida pelo parceiro")
            counts[outcome]+=1
        p["captured_count"]=int(p.get("captured_count",0))+counts["created"]
        p["duplicate_count"]=int(p.get("duplicate_count",0))+counts["duplicate"]
        p["invalid_count"]=int(p.get("invalid_count",0))+counts["invalid"]
        p["no_consent_count"]=int(p.get("no_consent_count",0))+counts["no_consent"]
        campaign.target_profile=json.dumps(p,ensure_ascii=False)
        campaign.updated_at=utc_now()
        db.session.commit()
        return {"ok":True,**counts},200
