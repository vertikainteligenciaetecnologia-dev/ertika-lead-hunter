"""Captação diária empresarial via OSM, independente de campanhas.
Importa apenas estabelecimentos; não presume consentimento nem faz contatos.
"""
import hmac
import json
import os
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from flask import request, jsonify
from osm_provider import search_osm

SP = ZoneInfo("America/Sao_Paulo")
CATEGORIES = ["Restaurante", "Salão de beleza", "Oficina mecânica", "Pet shop", "Academia", "Clínica", "Bar", "Loja"]


def run_daily_capture(app, db, Lead, AuditLog, utc_now, normalize_phone, logger):
    today_sp = datetime.now(timezone.utc).astimezone(SP).date()
    # Rotação diária: três segmentos por execução, sem campanhas manuais.
    start = today_sp.toordinal() % len(CATEGORIES)
    selected = [CATEGORIES[(start + offset) % len(CATEGORIES)] for offset in range(3)]
    created = duplicates = errors = 0
    results = []
    with app.app_context():
        prior = AuditLog.query.filter(
            AuditLog.action == "CAPTACAO_DIARIA_OSM",
            AuditLog.created_at >= datetime.combine(today_sp, datetime.min.time()).replace(tzinfo=SP).astimezone(timezone.utc).replace(tzinfo=None)
        ).first()
        if prior:
            return {"ok": True, "skipped": True, "reason": "A captação de hoje já foi registrada.", "created": 0, "duplicates": 0}
        for index, category in enumerate(selected):
            if index:
                time.sleep(1.2)
            try:
                places = search_osm(category, "São Paulo", "São Paulo", 12)
                category_created = category_duplicates = 0
                for item in places:
                    osm_id = str(item.get("id") or "").strip()[:180]
                    name = str(item.get("name") or "").strip()[:180]
                    if not osm_id or not name:
                        continue
                    exists = Lead.query.filter_by(external_lead_id=osm_id).first()
                    phone = normalize_phone(item.get("phone"))
                    if not exists and phone:
                        exists = Lead.query.filter_by(phone=phone).first()
                    if exists:
                        duplicates += 1
                        category_duplicates += 1
                        continue
                    details = {
                        "osm_id": osm_id, "address": item.get("address"),
                        "website": item.get("website"), "category": item.get("category"),
                        "latitude": item.get("lat"), "longitude": item.get("lon"),
                        "source_url": item.get("source_url")
                    }
                    db.session.add(Lead(
                        company_id=None, assigned_user_id=None, name=name,
                        email=None, phone=phone or None, city="São Paulo", state="São Paulo",
                        modality="Empresarial", campaign_id=None, external_lead_id=osm_id,
                        vertical=category, qualification_data=json.dumps(details, ensure_ascii=False),
                        quality_score=0, status="Novo",
                        source="OpenStreetMap — captação diária automática",
                        notes="Estabelecimento listado publicamente. Dados para triagem; não há autorização automática para contato.",
                        consent_contact=False, consent_share=False,
                        consent_text="Consentimento não coletado; avaliar base legal antes de qualquer contato.",
                        created_at=utc_now(), updated_at=utc_now()
                    ))
                    created += 1
                    category_created += 1
                    if category_created >= 8 or created >= 24:
                        break
                db.session.commit()
                results.append({"category": category, "found": len(places), "created": category_created, "duplicates": category_duplicates})
            except Exception as exc:
                db.session.rollback()
                errors += 1
                logger.exception("Falha na categoria da captação diária: %s", category)
                results.append({"category": category, "error": str(exc)[:240]})
        db.session.add(AuditLog(
            company_id=None, user_id=None, action="CAPTACAO_DIARIA_OSM",
            details=json.dumps({"date_sp": today_sp.isoformat(), "created": created, "duplicates": duplicates, "errors": errors, "results": results}, ensure_ascii=False)[:5000],
            ip_address="scheduler", created_at=utc_now()
        ))
        db.session.commit()
    return {"ok": errors < len(selected), "created": created, "duplicates": duplicates, "errors": errors, "categories": results, "date_sp": today_sp.isoformat()}


def register_daily_capture(app, db, Lead, AuditLog, utc_now, normalize_phone, logger):
    @app.route("/internal/scheduler/daily-capture", methods=["POST"])
    def internal_daily_capture():
        expected = os.getenv("DAILY_CAPTURE_TOKEN", "")
        supplied = request.headers.get("X-Daily-Capture-Token", "")
        if not expected or not hmac.compare_digest(expected, supplied):
            return jsonify({"ok": False, "error": "unauthorized"}), 401
        result = run_daily_capture(app, db, Lead, AuditLog, utc_now, normalize_phone, logger)
        return jsonify(result), (200 if result.get("ok") else 503)
