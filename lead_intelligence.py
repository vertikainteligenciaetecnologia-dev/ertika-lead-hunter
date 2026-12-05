"""Captação empresarial por OpenStreetMap para o Vértika Lead Hunter.
Importa dados públicos para triagem, sem presumir consentimento para contato.
"""
import json
from osm_provider import search_osm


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
                places = search_osm(category, city, "", 100)
                imported = 0
                duplicates = 0
                for item in places:
                    osm_id = clean_text(item.get("id"), 180)
                    name = clean_text(item.get("name"), 180)
                    if not osm_id or not name:
                        continue
                    exists = Lead.query.filter_by(external_lead_id=osm_id).first()
                    if not exists:
                        phone = normalize_phone(item.get("phone"))
                        if phone:
                            exists = Lead.query.filter_by(phone=phone).first()
                    if exists:
                        duplicates += 1
                        continue
                    details = {
                        "osm_id": osm_id,
                        "address": item.get("address"),
                        "website": item.get("website"),
                        "category": item.get("category"),
                        "latitude": item.get("lat"),
                        "longitude": item.get("lon"),
                        "source_url": item.get("source_url")
                    }
                    lead = Lead(
                        company_id=None, name=name,
                        phone=normalize_phone(item.get("phone")) or None,
                        email=None, modality="Empresarial",
                        city=city, state=None, status="Novo",
                        source="OpenStreetMap — dados empresariais públicos",
                        external_lead_id=osm_id,
                        qualification_data=json.dumps(details, ensure_ascii=False),
                        notes="Estabelecimento listado no OpenStreetMap. Dados importados para triagem; contato não autorizado automaticamente.",
                        consent_contact=False, consent_share=False,
                        consent_text="Não coletado. Dados públicos; avaliar base legal antes de qualquer contato.",
                        created_at=utc_now(), updated_at=utc_now()
                    )
                    db.session.add(lead)
                    imported += 1
                audit("CAPTACAO_OPENSTREETMAP",
                      "Consulta: {}; região: {}; importados: {}; duplicados: {}".format(category, city, imported, duplicates),
                      company_id=None, user_id=user.id)
                db.session.commit()
                flash("Consulta concluída: {} estabelecimentos importados e {} duplicados ignorados.".format(imported, duplicates), "success")
            except Exception as exc:
                db.session.rollback()
                logger.exception("Falha na captação OpenStreetMap.")
                flash(str(exc) if isinstance(exc, RuntimeError) else "Não foi possível concluir a captação. Tente novamente mais tarde.", "warning")
            return redirect(url_for("capture_console"))

        content = """
        <div class="panel">
          <h3>Radar de empresas — OpenStreetMap</h3>
          <p>Pesquisa estabelecimentos mapeados na região informada e importa até 100 resultados para triagem.</p>
          <p><b>Integração:</b> Fonte pública OpenStreetMap, sem chave de API.</p>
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
          <h3>Regras de segurança da captação</h3>
          <ul>
            <li>Apenas perfil MASTER executa a pesquisa.</li>
            <li>Não envia mensagens nem realiza contato automático.</li>
            <li>Não marca consentimento de contato ou compartilhamento.</li>
            <li>Os registros entram sem empresa vinculada, para triagem do MASTER.</li>
            <li>Os dados dependem da cobertura colaborativa do OpenStreetMap e podem estar incompletos ou desatualizados.</li>
            <li>Antes de contatar, valide finalidade, base legal e transparência conforme a LGPD e os termos da fonte.</li>
          </ul>
          <p class="muted">A consulta utiliza Nominatim e Overpass, serviços públicos do OpenStreetMap sujeitos a limites de uso. Evite consultas repetidas em sequência.</p>
        </div>
        """.format(csrf=csrf_field())
        return page("Captação inteligente", content, user)
