"""Captação empresarial por Google Places para o Vértika Lead Hunter.

A integração só importa dados públicos de estabelecimentos; não presume
consentimento para marketing, não distribui automaticamente e exige revisão
da base legal antes de qualquer contato.
"""
import json
import os
import urllib.request
import urllib.error
from urllib.parse import urlencode


def register_capture_module(app, db, User, Lead, ROLE_MASTER, login_required,
                           roles_required, current_user, page, csrf_field,
                           clean_text, normalize_phone, normalize_email,
                           utc_now, audit, flash, redirect, url_for, request,
                           html, logger):
    original_navigation = app.view_functions.get("navigation_items")

    # navigation_items é função global do main.py; o módulo acrescenta o link
    # sem alterar as opções já existentes.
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
        api_key = os.getenv("GOOGLE_MAPS_API_KEY", "").strip()
        result_message = ""
        imported = 0
        duplicates = 0
        errors = ""

        if request.method == "POST":
            query = clean_text(request.form.get("query"), 160)
            region = clean_text(request.form.get("region"), 120)
            if not api_key:
                flash("Integração ainda não configurada: adicione GOOGLE_MAPS_API_KEY nas variáveis do serviço.", "warning")
                return redirect(url_for("capture_console"))
            if not query or not region:
                flash("Informe o segmento e a cidade/região.", "warning")
                return redirect(url_for("capture_console"))

            payload = json.dumps({
                "textQuery": query + " em " + region,
                "pageSize": 20,
                "languageCode": "pt-BR"
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://places.googleapis.com/v1/places:searchText",
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "X-Goog-Api-Key": api_key,
                    "X-Goog-FieldMask": "places.id,places.displayName,places.formattedAddress,places.nationalPhoneNumber,places.websiteUri"
                },
                method="POST"
            )
            try:
                with urllib.request.urlopen(req, timeout=25) as response:
                    data = json.loads(response.read().decode("utf-8"))
                for place_item in data.get("places", []):
                    name = clean_text((place_item.get("displayName") or {}).get("text"), 180)
                    phone = normalize_phone(place_item.get("nationalPhoneNumber"))
                    address = clean_text(place_item.get("formattedAddress"), 300)
                    place_id = clean_text(place_item.get("id"), 180)
                    website = clean_text(place_item.get("websiteUri"), 300)
                    if not name:
                        continue
                    # Deduplicação conservadora: telefone ou nome + endereço.
                    existing = None
                    if phone:
                        existing = Lead.query.filter_by(phone=phone).first()
                    if not existing:
                        existing = Lead.query.filter(
                            Lead.name == name,
                            Lead.notes.ilike("%" + place_id + "%")
                        ).first() if place_id else None
                    if existing:
                        duplicates += 1
                        continue
                    lead = Lead(
                        company_id=None,
                        name=name,
                        phone=phone or None,
                        email=None,
                        modality="Empresarial",
                        city=region,
                        state=None,
                        status="Novo",
                        source="Google Places — prospecção empresarial",
                        notes=("Estabelecimento público. Endereço: " + address +
                               ". Site: " + website +
                               ". Google Place ID: " + place_id +
                               ". Dados importados para triagem; contato não autorizado automaticamente."),
                        consent_contact=False,
                        consent_share=False,
                        consent_text="Não coletado. Importação de dados públicos empresariais; avaliar base legal antes de contato.",
                        created_at=utc_now(),
                        updated_at=utc_now()
                    )
                    db.session.add(lead)
                    imported += 1
                audit(
                    "CAPTACAO_GOOGLE_PLACES",
                    "Consulta: {}; região: {}; importados: {}; duplicados: {}".format(query, region, imported, duplicates),
                    company_id=None,
                    user_id=user.id
                )
                db.session.commit()
                result_message = "Consulta concluída: {} estabelecimentos importados e {} duplicados ignorados.".format(imported, duplicates)
                flash(result_message, "success")
            except urllib.error.HTTPError as exc:
                db.session.rollback()
                details = exc.read().decode("utf-8", "replace")[:500]
                logger.exception("Google Places recusou a consulta.")
                flash("Falha no Google Places (HTTP {}). Confira chave, faturamento e Places API. {}".format(exc.code, details), "error")
            except Exception:
                db.session.rollback()
                logger.exception("Falha na captação Google Places.")
                flash("Não foi possível concluir a captação. Consulte os logs do serviço.", "error")
            return redirect(url_for("capture_console"))

        configured = bool(api_key)
        content = """
        <div class="panel">
          <h3>Radar de empresas — Google Places</h3>
          <p>Pesquisa estabelecimentos reais e importa até 20 resultados por consulta para triagem no cadastro de leads.</p>
          <p><b>Integração:</b> {configured}</p>
          <form method="post">
            {csrf}
            <label>Segmento / tipo de estabelecimento</label>
            <input name="query" maxlength="160" required placeholder="Ex.: correspondente bancário, escritório de advocacia">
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
            <li>Antes de contatar, valide finalidade, base legal e transparência conforme a LGPD e os termos da fonte.</li>
          </ul>
          <p class="muted">A busca utiliza a Google Places API (New). A chave e o faturamento precisam estar ativos no Google Cloud.</p>
        </div>
        """.format(configured="Configurada" if configured else "Aguardando GOOGLE_MAPS_API_KEY", csrf=csrf_field())
        return page("Captação inteligente", content, user)
