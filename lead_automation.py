"""Captação automática por nicho via OpenStreetMap para o Vértika Lead Hunter.

Consulta Nominatim/Photon e Overpass, sem chave de API. Importa dados
empresariais públicos para triagem, sem presumir consentimento para contato.
Cada solicitação vira uma Campaign independente, funcionando como funil.
"""
import json
import os
import urllib.error
import urllib.request
from datetime import datetime


def register_lead_automation(app, db, Campaign, Lead, current_user, page,
                             roles_required, ROLE_MASTER, clean_text,
                             normalize_phone, utc_now, audit):
    import html
    from flask import request, redirect, url_for, flash, abort

    categories = [
        "Salão de beleza", "Restaurante", "Bar", "Clínica", "Academia",
        "Pet shop", "Oficina mecânica", "Loja", "Imobiliária",
        "Serviços profissionais", "Redução de juros", "Outro"
    ]

    def read_state(campaign):
        try:
            data = json.loads(campaign.qualification_questions or "{}")
            return data if isinstance(data, dict) else {}
        except (ValueError, TypeError):
            return {}

    from osm_provider import search_osm

    def places_search(query, city, state, limit=100):
        rows = search_osm(query, city, state, limit)
        return {
            "places": [{
                "id": item.get("id"),
                "displayName": {"text": item.get("name")},
                "internationalPhoneNumber": item.get("phone"),
                "formattedAddress": item.get("address"),
                "websiteUri": item.get("website"),
                "primaryTypeDisplayName": {"text": item.get("category")},
                "sourceUrl": item.get("source_url"),
                "latitude": item.get("lat"),
                "longitude": item.get("lon")
            } for item in rows],
            "nextPageToken": None
        }


    def execute_capture(campaign_id, actor_id):
        """Executa uma leva com bloqueio da campanha para evitar duas buscas simultâneas."""
        campaign = Campaign.query.filter_by(id=campaign_id).with_for_update().first()
        if not campaign:
            return {"ok": False, "message": "Campanha não encontrada."}
        profile = {}
        try:
            profile = json.loads(campaign.target_profile or "{}")
        except (ValueError, TypeError):
            pass
        state_data = read_state(campaign)
        if profile.get("kind") != "VH_AUTO_CAPTURE":
            return {"ok": False, "message": "Tipo de campanha inválido."}
        if state_data.get("paused"):
            return {"ok": False, "message": "Captação pausada. Retome a campanha para executar."}
        if state_data.get("requires_opt_in"):
            return {"ok": False, "message": "Esta campanha depende de formulário e consentimento."}
        target = int(profile.get("target_count", 0))
        captured = int(profile.get("captured_count", 0))
        if captured >= target:
            return {"ok": False, "message": "A meta desta captação já foi atingida."}
        try:
            result = places_search(
                profile.get("search_query") or profile.get("category", ""),
                profile.get("city", ""),
                profile.get("state", ""),
                min(100, max(1, target - captured))
            )
            places = result.get("places") or []
            created = 0
            duplicates = 0
            for place in places:
                place_id = clean_text(place.get("id"), 180)
                display = place.get("displayName") or {}
                name = clean_text(display.get("text"), 180)
                if not place_id or not name:
                    continue
                exists = Lead.query.filter_by(external_lead_id=place_id).first()
                if exists:
                    duplicates += 1
                    continue
                raw_phone = place.get("internationalPhoneNumber") or place.get("nationalPhoneNumber")
                phone = normalize_phone(raw_phone)
                details = {
                    "place_id": place_id,
                    "address": place.get("formattedAddress"),
                    "phone": raw_phone,
                    "website": place.get("websiteUri"),
                    "primary_type": (place.get("primaryTypeDisplayName") or {}).get("text"),
                    "source_url": place.get("sourceUrl"),
                    "latitude": place.get("latitude"),
                    "longitude": place.get("longitude")
                }
                lead = Lead(
                    company_id=None,
                    name=name,
                    email=None,
                    phone=phone or None,
                    city=profile.get("city"),
                    state=profile.get("state"),
                    modality=profile.get("category"),
                    campaign_id=campaign.id,
                    external_lead_id=place_id,
                    vertical=profile.get("category"),
                    qualification_data=json.dumps(details, ensure_ascii=False),
                    quality_score=0,
                    status="Novo",
                    source="OpenStreetMap — dados empresariais públicos",
                    notes="Dados empresariais públicos para triagem. Consentimento para contato não presumido; validar base legal antes de qualquer abordagem.",
                    consent_contact=False,
                    consent_share=False,
                    consent_text="Dados públicos consultados via OpenStreetMap. Nenhum consentimento presumido.",
                    created_at=utc_now(),
                    updated_at=utc_now(),
                )
                db.session.add(lead)
                created += 1
                if captured + created >= target:
                    break
            profile["captured_count"] = captured + created
            profile["duplicate_count"] = int(profile.get("duplicate_count", 0)) + duplicates
            profile["valid_count"] = profile["captured_count"]
            state_data["pages"] = int(state_data.get("pages", 0)) + 1
            state_data["next_page_token"] = result.get("nextPageToken")
            state_data["last_error"] = None
            state_data["last_attempt_at"] = utc_now().isoformat()
            state_data["retry_available"] = bool(created == 0 and not result.get("nextPageToken"))
            campaign.target_profile = json.dumps(profile, ensure_ascii=False)
            campaign.qualification_questions = json.dumps(state_data, ensure_ascii=False)
            if profile["captured_count"] >= target:
                campaign.status = "Concluída"
            elif state_data["next_page_token"]:
                campaign.status = "Aguardando próxima busca"
            elif created == 0:
                campaign.status = "Aguardando nova tentativa"
            else:
                campaign.status = "Fonte esgotada"
            campaign.updated_at = utc_now()
            audit(
                "CAPTACAO_AUTOMATICA_EXECUTADA",
                "{} novos; {} duplicados; meta {}".format(created, duplicates, target),
                company_id=None,
                user_id=actor_id
            )
            db.session.commit()
            return {
                "ok": True,
                "created": created,
                "duplicates": duplicates,
                "target": target,
                "message": "{} novos leads; {} duplicados ignorados.".format(created, duplicates)
            }
        except Exception as exc:
            db.session.rollback()
            campaign = db.session.get(Campaign, campaign_id)
            if campaign:
                state_data = read_state(campaign)
                state_data["last_error"] = str(exc)[:500]
                state_data["last_attempt_at"] = utc_now().isoformat()
                state_data["retry_available"] = True
                campaign.qualification_questions = json.dumps(state_data, ensure_ascii=False)
                campaign.status = "Erro na fonte"
                campaign.updated_at = utc_now()
                audit("CAPTACAO_AUTOMATICA_FALHOU", str(exc)[:500], company_id=None, user_id=actor_id)
                db.session.commit()
            return {"ok": False, "message": "Falha na fonte de pesquisa: {}".format(str(exc)[:300])}

    @app.route("/master/captacao-automatica", methods=["GET", "POST"])
    @roles_required(ROLE_MASTER)
    def master_lead_automation():
        actor = current_user()
        if request.method == "POST":
            category = clean_text(request.form.get("category"), 120)
            if category == "Outro":
                category = clean_text(request.form.get("custom_category"), 120)
            city = clean_text(request.form.get("city"), 120)
            state = clean_text(request.form.get("state"), 80)
            target_raw = request.form.get("target_count", "50")
            try:
                target = int(target_raw)
            except (ValueError, TypeError):
                target = 0
            if not category or not city or not state or not 1 <= target <= 100:
                flash("Informe categoria, cidade, estado e quantidade entre 1 e 100.", "warning")
                return redirect(url_for("master_lead_automation"))
            region = city + " - " + state
            query = clean_text(request.form.get("search_terms"), 250)
            finance_terms = ("juros", "financiamento", "empréstimo", "emprestimo", "consignado", "crédito", "credito")
            is_consumer_finance = any(term in category.strip().lower() for term in finance_terms)
            search_text = query or (category + " em " + region)
            campaign = Campaign(
                company_id=None,
                name="Captação automática — " + category + " — " + region,
                segment=category,
                offer="Juros e financiamentos" if is_consumer_finance else "Prospecção empresarial",
                description=(
                    "Captação de interessados em juros e financiamentos, com formulário e consentimento."
                    if is_consumer_finance else
                    "Prospecção multissetorial criada pela Captação Automática do Master."
                ),
                target_profile=json.dumps({
                    "kind": "VH_AUTO_CAPTURE",
                    "category": category,
                    "city": city,
                    "state": state,
                    "target_count": target,
                    "captured_count": 0,
                    "valid_count": 0,
                    "duplicate_count": 0,
                    "search_query": search_text,
                    "source": "Formulário público com consentimento" if is_consumer_finance else "OpenStreetMap (Nominatim + Overpass)",
                }, ensure_ascii=False),
                region=region,
                status="Ativa" if is_consumer_finance else "Em andamento",
                qualification_questions=json.dumps({
                    "kind": "VH_AUTO_CAPTURE",
                    "next_page_token": None,
                    "pages": 0,
                    "last_error": None,
                    "requires_opt_in": is_consumer_finance,
                    "paused": False,
                    "retry_available": False,
                }, ensure_ascii=False),
                created_by=actor.id,
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            db.session.add(campaign)
            db.session.flush()
            audit("CAPTACAO_AUTOMATICA_CRIADA",
                  "{} — meta {} — {}".format(category, target, region),
                  company_id=None, user_id=actor.id)
            db.session.commit()
            result = execute_capture(campaign.id, actor.id)
            if result.get("ok"):
                flash("Primeira busca automática concluída: " + result.get("message", ""), "success" if result.get("created") else "warning")
            else:
                flash("Funil criado, mas a primeira busca falhou: " + result.get("message", ""), "warning")
            return redirect(url_for("master_lead_automation", campaign_id=campaign.id))

        selected_id = request.args.get("campaign_id", type=int)
        selected = db.session.get(Campaign, selected_id) if selected_id else None
        if selected and not (read_state(selected).get("kind") == "VH_AUTO_CAPTURE"):
            abort(404)

        rows = Campaign.query.order_by(Campaign.created_at.desc()).limit(200).all()
        captures = []
        for item in rows:
            profile = {}
            try:
                profile = json.loads(item.target_profile or "{}")
            except (ValueError, TypeError):
                pass
            if profile.get("kind") == "VH_AUTO_CAPTURE":
                state_data = read_state(item)
                captures.append((item, profile, state_data))

        detail = ""
        if selected:
            profile = {}
            try:
                profile = json.loads(selected.target_profile or "{}")
            except (ValueError, TypeError):
                pass
            state_data = read_state(selected)
            count = int(profile.get("captured_count", 0))
            target = int(profile.get("target_count", 0))
            pct = min(100, int(count * 100 / target)) if target else 0
            pages_done = int(state_data.get("pages", 0))
            requires_opt_in = bool(state_data.get("requires_opt_in"))
            paused = bool(state_data.get("paused"))
            can_run = count < target and not paused and not requires_opt_in and (pages_done == 0 or bool(state_data.get("next_page_token")) or bool(state_data.get("retry_available")))
            if requires_opt_in:
                action_html = (
                    "<p class='flash warning'>Este nicho exige captação de pessoas interessadas por formulário ou campanha com consentimento. "
                    "O Hunter não vai extrair dados pessoais de terceiros.</p>"
                    "<p><a class='btn btn-light' href='/campanha/" + str(selected.id) + "/interesse'>Abrir formulário público de interesse</a></p>"
                )
            else:
                action_html = """
                <p><a class="btn btn-light" href="/campanha/{campaign_id}/interesse">Abrir formulário público multissetorial</a></p>
                <form method="post" action="{run_url}" style="margin-top:12px">
                  {csrf}
                  <button class="btn btn-primary" type="submit" {disabled}>{button}</button>
                </form>
                """.format(campaign_id=selected.id,
                    run_url=url_for("run_master_lead_automation", campaign_id=selected.id),
                    csrf=__import__("main").csrf_field(),
                    disabled="" if can_run else "disabled",
                    button="Buscar próxima leva de leads" if can_run else ("Meta atingida" if count >= target else "Fonte esgotada")
                )
            lead_rows = ""
            for captured_lead in Lead.query.filter_by(campaign_id=selected.id).order_by(Lead.created_at.desc()).all():
                extra = {}
                try:
                    extra = json.loads(captured_lead.qualification_data or "{}")
                except (ValueError, TypeError):
                    pass
                website = clean_text(extra.get("website"), 500)
                website_html = (
                    '<a href="' + html.escape(website, quote=True) + '" target="_blank" rel="noopener">Site</a>'
                    if website.startswith(("https://", "http://")) else "—"
                )
                lead_rows += "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                    html.escape(captured_lead.name),
                    html.escape(captured_lead.phone or "—"),
                    html.escape(extra.get("address") or "—"),
                    website_html,
                    html.escape(captured_lead.status or "Novo")
                )
            leads_panel = """
            <div class="panel table-wrap">
              <h3>Leads deste funil</h3>
              <table><thead><tr><th>Empresa</th><th>Telefone</th><th>Endereço</th><th>Site</th><th>Status</th></tr></thead>
              <tbody>{rows}</tbody></table>
            </div>
            """.format(rows=lead_rows or "<tr><td colspan='5'>Nenhum lead captado neste funil ainda.</td></tr>")
            pause_form = """
            <form method="post" action="{pause_url}" style="margin:12px 0">
              {csrf}
              <button class="btn btn-light" type="submit">{pause_label}</button>
            </form>
            """.format(
                pause_url=url_for("toggle_master_lead_automation", campaign_id=selected.id),
                csrf=__import__("main").csrf_field(),
                pause_label="Retomar captação" if paused else "Pausar captação"
            )
            detail = """
            <div class="panel">
              <h3>{name}</h3>
              <p><b>Categoria:</b> {category} · <b>Região:</b> {region}</p>
              <p><b>Encontrados:</b> {count} de {target} · <b>Duplicados:</b> {dupes}</p>
              <div style="height:10px;background:#e8edf4;border-radius:10px;overflow:hidden">
                <div style="height:10px;width:{pct}%;background:#17865b"></div>
              </div>
              <p class="muted">Fonte: {source} · Páginas consultadas: {pages}</p>
              {error}
              {action}
              {pause_form}
              <p class="muted">Dados empresariais públicos não significam consentimento para marketing. Verifique a base legal antes de qualquer abordagem e não use disparos indiscriminados.</p>
            </div>
            """.format(
                name=html.escape(selected.name), category=html.escape(str(profile.get("category", ""))),
                region=html.escape(selected.region or ""), count=count, target=target,
                dupes=int(profile.get("duplicate_count", 0)), pct=pct,
                source=html.escape(str(profile.get("source", "Fonte não definida"))),
                pages=pages_done,
                error=("<p class='flash warning'>" + html.escape(str(state_data.get("last_error"))) + "</p>") if state_data.get("last_error") else "",
                action=action_html
            ) + leads_panel

        cards = ""
        for item, profile, state_data in captures:
            cards += """
            <a class="panel" style="display:block;text-decoration:none;color:inherit" href="{href}">
              <div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap">
                <b>{name}</b><span class="badge">{count}/{target} leads</span>
              </div>
              <p class="muted">{region} · {status}</p>
            </a>
            """.format(
                href=url_for("master_lead_automation", campaign_id=item.id),
                name=html.escape(item.name),
                count=int(profile.get("captured_count", 0)),
                target=int(profile.get("target_count", 0)),
                region=html.escape(item.region or ""),
                status=html.escape(item.status or "")
            )
        form = """
        <div class="panel">
          <h3>Nova captação por nicho</h3>
          <p class="muted">Cada solicitação cria um funil próprio, separado por categoria e região.</p>
          <p class="flash success">Fonte: OpenStreetMap. Esta captação não exige chave de API. Os serviços públicos de mapas podem aplicar limites temporários.</p>
          <form method="post">
            {csrf}
            <label>Categoria</label>
            <select name="category" id="capture-category" required>
              <option value="">Selecione o nicho</option>
              {options}
            </select>
            <div id="custom-category-wrap" style="display:none">
              <label>Outra categoria</label><input name="custom_category" maxlength="120">
            </div>
            <div class="grid">
              <div><label>Cidade</label><input name="city" maxlength="120" placeholder="Ex.: São Paulo" required></div>
              <div><label>Estado</label><input name="state" maxlength="80" placeholder="Ex.: SP" required></div>
            </div>
            <label>Quantidade desejada</label><input type="number" name="target_count" min="1" max="100" value="50" required>
            <label>Termos de pesquisa (opcional)</label><input name="search_terms" maxlength="250" placeholder="Ex.: salão de beleza, cabeleireiro">
            <button class="btn btn-primary" type="submit">Criar funil e iniciar captação</button>
          </form>
        </div>
        <script>
        (function(){
          const s=document.getElementById('capture-category');
          const w=document.getElementById('custom-category-wrap');
          function sync(){w.style.display=s.value==='Outro'?'block':'none';}
          s.addEventListener('change',sync);sync();
        })();
        </script>
        """.replace("{csrf}", __import__("main").csrf_field()).replace(
            "{options}",
            "".join('<option value="{0}">{0}</option>'.format(html.escape(x, quote=True)) for x in categories)
        )
        content = form + detail + "<h3>Funis de captação existentes</h3>" + (cards or "<p class='muted'>Nenhuma captação criada ainda.</p>")
        return page("Captação automática", content, actor)

    @app.route("/master/captacao-automatica/<int:campaign_id>/pausar", methods=["POST"])
    @roles_required(ROLE_MASTER)
    def toggle_master_lead_automation(campaign_id):
        campaign = db.session.get(Campaign, campaign_id)
        if not campaign:
            abort(404)
        profile = {}
        try:
            profile = json.loads(campaign.target_profile or "{}")
        except (ValueError, TypeError):
            pass
        if profile.get("kind") != "VH_AUTO_CAPTURE":
            abort(404)
        state_data = read_state(campaign)
        state_data["paused"] = not bool(state_data.get("paused"))
        if state_data["paused"]:
            campaign.status = "Pausada"
            message = "Captação pausada."
        else:
            campaign.status = "Em andamento"
            message = "Captação retomada."
        campaign.qualification_questions = json.dumps(state_data, ensure_ascii=False)
        campaign.updated_at = utc_now()
        audit("CAPTACAO_AUTOMATICA_PAUSADA" if state_data["paused"] else "CAPTACAO_AUTOMATICA_RETOMADA",
              message, company_id=None, user_id=current_user().id)
        db.session.commit()
        flash(message, "success")
        return redirect(url_for("master_lead_automation", campaign_id=campaign_id))

    @app.route("/master/captacao-automatica/<int:campaign_id>/executar", methods=["POST"])
    @roles_required(ROLE_MASTER)
    def run_master_lead_automation(campaign_id):
        result = execute_capture(campaign_id, current_user().id)
        flash(
            result.get("message", "Execução concluída.") if result.get("ok") else result.get("message", "Não foi possível executar a captação."),
            "success" if result.get("ok") and result.get("created") else "warning"
        )
        return redirect(url_for("master_lead_automation", campaign_id=campaign_id))
