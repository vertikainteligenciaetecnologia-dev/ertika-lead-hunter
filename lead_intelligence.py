"""Captação empresarial OpenStreetMap para o Vértika Lead Hunter.
Pesquisa dados públicos, classifica oportunidades e nunca presume consentimento.
"""
import hmac
import json
import os
from urllib.parse import urlparse
from osm_provider import search_osm


def _score_business(item):
    score = 0
    reasons = []
    phone = str(item.get("phone") or "").strip()
    website = str(item.get("website") or "").strip()
    address = str(item.get("address") or "").strip()
    category = str(item.get("category") or "").strip()
    if phone:
        score += 35
        reasons.append("telefone público disponível")
    else:
        reasons.append("sem telefone público identificado")
    if not website:
        score += 20
        reasons.append("sem site identificado: possível oportunidade digital")
    if address:
        score += 15
        reasons.append("endereço identificado")
    if category:
        score += 10
        reasons.append("segmento identificado")
    if item.get("email"):
        score += 10
        reasons.append("e-mail público disponível")
    if item.get("opening_hours"):
        score += 10
        reasons.append("horário de funcionamento informado")
    score = min(score, 100)
    level = "Quente" if score >= 60 else ("Morno" if score >= 35 else "Em observação")
    return score, level, reasons


def _import_places(places, city, state, db, Lead, clean_text,
                   normalize_phone, normalize_email, utc_now):
    imported = 0
    duplicates = 0
    failed = 0
    for item in places:
        try:
            osm_id = clean_text(item.get("id"), 180)
            name = clean_text(item.get("name"), 180)
            if not osm_id or not name:
                continue
            existing = Lead.query.filter_by(external_lead_id=osm_id).first()
            phone = normalize_phone(item.get("phone"))
            if not existing and phone:
                existing = Lead.query.filter_by(phone=phone).first()
            if existing:
                duplicates += 1
                continue

            email = normalize_email(item.get("email"))
            score, level, reasons = _score_business(item)
            details = {
                "provider": "OpenStreetMap/Overpass",
                "external_id": osm_id,
                "address": clean_text(item.get("address"), 300),
                "website": clean_text(item.get("website"), 300),
                "category": clean_text(item.get("category"), 120),
                "latitude": item.get("lat"),
                "longitude": item.get("lon"),
                "source_url": clean_text(item.get("source_url"), 300),
                "quality_level": level,
                "quality_reasons": reasons,
                "review_required": True,
            }
            note = (
                "CAPTAÇÃO OSM | Classificação: {} ({} pontos). ".format(level, score)
                + "Motivos: {}. ".format("; ".join(reasons))
                + "Endereço: {}. Site: {}. Mapa: {}. ".format(
                    details["address"] or "não informado",
                    details["website"] or "não identificado",
                    details["source_url"] or "não informado",
                )
                + "Registro público importado para triagem. "
                  "Não há autorização presumida para contato."
            )
            lead = Lead(
                company_id=None,
                name=name,
                phone=phone or None,
                email=email or None,
                modality="Empresarial",
                vertical=details["category"] or "Comércio e serviços",
                city=clean_text(city, 120),
                state=clean_text(state, 80) or None,
                status="Novo",
                source="OpenStreetMap — captação automática",
                external_lead_id=osm_id,
                qualification_data=json.dumps(details, ensure_ascii=False)[:10000],
                quality_score=score,
                notes=note[:5000],
                consent_contact=False,
                consent_share=False,
                consent_text="Não coletado. Dados públicos para triagem; avaliar finalidade e base legal antes de qualquer contato.",
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            db.session.add(lead)
            imported += 1
        except Exception:
            failed += 1
    return {"imported": imported, "duplicates": duplicates, "failed": failed}


def register_capture_module(app, db, User, Lead, ROLE_MASTER, login_required,
                           roles_required, current_user, page, csrf_field,
                           clean_text, normalize_phone, normalize_email,
                           utc_now, audit, flash, redirect, url_for, request,
                           html, logger):
    import sys
    main_module = sys.modules.get("main") or sys.modules.get("__main__")
    if main_module and hasattr(main_module, "navigation_items"):
        original = main_module.navigation_items

        def navigation_with_capture(user):
            items = original(user)
            if user.role == ROLE_MASTER:
                items.insert(-1, ("Captação inteligente", "capture_console"))
            return items

        main_module.navigation_items = navigation_with_capture

    def run_daily_capture():
        totals = {"imported": 0, "duplicates": 0, "failed": 0, "regions": []}
        # Regiões comerciais prioritárias já definidas para a prospecção.
        regions = [
            ("Vila Buarque, São Paulo", "SP"),
            ("Santo Amaro, São Paulo", "SP"),
        ]
        for city, state in regions:
            try:
                places = search_osm(
                    "empresas, lojas, restaurantes, beleza, clínicas, pet shops, academias e serviços",
                    city, state, 100
                )
                result = _import_places(
                    places, city, state, db, Lead, clean_text,
                    normalize_phone, normalize_email, utc_now
                )
                for key in ("imported", "duplicates", "failed"):
                    totals[key] += result[key]
                totals["regions"].append({"region": city, "found": len(places), **result})
                db.session.commit()
            except Exception as exc:
                db.session.rollback()
                logger.exception("Falha na captação automática da região %s.", city)
                totals["regions"].append({"region": city, "error": str(exc)[:240]})
        return totals

    @app.route("/api/internal/capture/daily", methods=["POST"])
    def scheduled_capture():
        expected = os.getenv("OSM_CAPTURE_TOKEN", "").strip()
        supplied = request.headers.get("X-Capture-Token", "").strip()
        if not expected or not supplied or not hmac.compare_digest(expected, supplied):
            return {"status": "unauthorized"}, 401
        try:
            result = run_daily_capture()
            audit(
                "CAPTACAO_OSM_AUTOMATICA",
                "Importados: {}; duplicados: {}; falhas: {}.".format(
                    result["imported"], result["duplicates"], result["failed"]
                ),
                company_id=None,
                user_id=None,
            )
            db.session.commit()
            return {"status": "completed", **result}, 200
        except Exception:
            db.session.rollback()
            logger.exception("Falha geral na rotina diária de captação.")
            return {"status": "error", "message": "Falha na rotina de captação."}, 500

    @app.route("/captacao-inteligente", methods=["GET", "POST"])
    @login_required
    @roles_required(ROLE_MASTER)
    def capture_console():
        user = current_user()
        if request.method == "POST":
            category = clean_text(request.form.get("query"), 160)
            city = clean_text(request.form.get("region"), 120)
            if not category or not city:
                flash("Informe o segmento e a cidade/região.", "warning")
                return redirect(url_for("capture_console"))
            try:
                places = search_osm(category, city, "SP", 100)
                result = _import_places(
                    places, city, "SP", db, Lead, clean_text,
                    normalize_phone, normalize_email, utc_now
                )
                audit(
                    "CAPTACAO_OPENSTREETMAP",
                    "Consulta: {}; região: {}; importados: {}; duplicados: {}.".format(
                        category, city, result["imported"], result["duplicates"]
                    ),
                    company_id=None, user_id=user.id,
                )
                db.session.commit()
                flash(
                    "Consulta concluída: {} importados, {} duplicados ignorados. "
                    "A classificação de qualidade foi registrada nos leads.".format(
                        result["imported"], result["duplicates"]
                    ),
                    "success",
                )
            except Exception:
                db.session.rollback()
                logger.exception("Falha na captação OpenStreetMap.")
                flash("Não foi possível concluir a consulta. Consulte os logs e tente novamente mais tarde.", "warning")
            return redirect(url_for("capture_console"))

        automatic_enabled = os.getenv("OSM_CAPTURE_SCHEDULE_ACTIVE", "").strip().lower() == "true"
        content = """
        <div class="panel">
          <h3>Radar de empresas — OpenStreetMap</h3>
          <p>Captação de estabelecimentos por região, sem chave de API paga. Os registros recebem uma pontuação de qualidade para ajudar a priorizar a triagem.</p>
          <p><b>Rotina diária:</b> {schedule}</p>
          <p><b>Critério de prioridade:</b> telefone público, ausência de site, endereço e dados do estabelecimento.</p>
          <form method="post">
            {csrf}
            <label>Segmento / tipo de estabelecimento</label>
            <input name="query" maxlength="160" required placeholder="Ex.: restaurantes, salões de beleza, oficinas">
            <label>Cidade ou região</label>
            <input name="region" maxlength="120" required placeholder="Ex.: São Paulo, SP">
            <button class="btn btn-primary" style="margin-top:15px">Pesquisar e importar oportunidades</button>
          </form>
        </div>
        <div class="panel">
          <h3>Regras de segurança</h3>
          <ul>
            <li>Apenas MASTER pode fazer pesquisas manuais.</li>
            <li>A rotina automática não envia mensagens nem realiza ligações.</li>
            <li>Não marca consentimento de contato ou compartilhamento.</li>
            <li>Os registros entram sem empresa vinculada, para triagem do MASTER.</li>
            <li>Dados públicos podem estar incompletos ou desatualizados; valide antes de qualquer contato.</li>
          </ul>
          <p class="muted">Fonte: OpenStreetMap, Nominatim e Overpass. A disponibilidade e a cobertura dependem dos serviços públicos e dos dados colaborativos.</p>
        </div>
        """.format(
            schedule="Agendada diariamente às 07h (horário de São Paulo)." if automatic_enabled else "Aguardando configuração do agendamento.",
            csrf=csrf_field(),
        )
        return page("Captação inteligente", content, user)
