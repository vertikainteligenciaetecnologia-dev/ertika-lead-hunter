# Cadastro persistente dos dados institucionais da Vértika.
# Tabela nova e independente; criada somente quando a migração aprovada roda.

from flask import request, redirect, url_for, flash
from sqlalchemy.exc import SQLAlchemyError
import html
import re

DEFAULT_PROFILE = {
    "brand_name": "Vértika Inteligência & Tecnologia",
    "legal_name": "51.124.566 Lenilson André dos Santos",
    "registered_trade_name": "Jordan Black",
    "cnpj": "51.124.566/0001-66",
    "responsible_name": "Lenilson André dos Santos",
    "address": "Avenida Jacatirão da Serra, 559, Vila Progresso, São Paulo/SP, CEP 08245-020",
    "phone": "+55 11 94894-4355",
    "email": "vertikainteligenciaetecnologia@gmail.com",
}

def register_vertika_profile(app, db, current_user, roles_required,
                             ROLE_MASTER, page, csrf_field, audit, utc_now):
    class MasterCompanyProfile(db.Model):
        __tablename__ = "master_company_profile"
        id = db.Column(db.Integer, primary_key=True)
        setting_key = db.Column(db.String(80), unique=True, nullable=False)
        setting_value = db.Column(db.Text, nullable=False, default="")
        updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now)

    def get_profile():
        profile = dict(DEFAULT_PROFILE)
        try:
            for row in MasterCompanyProfile.query.all():
                if row.setting_key in profile:
                    profile[row.setting_key] = row.setting_value or ""
        except SQLAlchemyError:
            db.session.rollback()
        return profile

    @app.route("/master/dados-vertika", methods=["GET", "POST"])
    @roles_required(ROLE_MASTER)
    def master_vertika_profile():
        if request.method == "POST":
            fields = (
                "brand_name", "legal_name", "registered_trade_name",
                "cnpj", "responsible_name", "address", "phone", "email"
            )
            values = {key: str(request.form.get(key, "")).strip()[:500]
                      for key in fields}
            digits = re.sub(r"\D", "", values["cnpj"])
            if len(digits) != 14:
                flash("Informe um CNPJ válido com 14 números.", "warning")
                return redirect(url_for("master_vertika_profile"))
            phone_digits = re.sub(r"\D", "", values["phone"])
            if len(phone_digits) not in (10, 11, 12, 13):
                flash("Informe um telefone comercial com DDD e número válido.", "warning")
                return redirect(url_for("master_vertika_profile"))
            if not values["legal_name"]:
                flash("Informe a razão social/titular exatamente como consta no CNPJ.", "warning")
                return redirect(url_for("master_vertika_profile"))
            try:
                for key, value in values.items():
                    row = MasterCompanyProfile.query.filter_by(setting_key=key).first()
                    if row:
                        row.setting_value = value
                        row.updated_at = utc_now()
                    else:
                        db.session.add(MasterCompanyProfile(
                            setting_key=key, setting_value=value,
                            updated_at=utc_now()
                        ))
                audit("DADOS_INSTITUCIONAIS_VERTIKA_ATUALIZADOS",
                      "Dados de contato e identificação institucional atualizados.",
                      user_id=current_user().id)
                db.session.commit()
                flash("Dados institucionais salvos. Serão usados nos novos contratos e na Central de Ajuda.", "success")
            except Exception:
                db.session.rollback()
                flash("Não foi possível salvar os dados. Nenhuma informação anterior foi removida.", "error")
            return redirect(url_for("master_vertika_profile"))

        p = get_profile()
        labels = {
            "brand_name": "Marca exibida",
            "legal_name": "Razão social / titular conforme CNPJ",
            "registered_trade_name": "Nome fantasia que consta no cadastro",
            "cnpj": "CNPJ",
            "responsible_name": "Responsável legal",
            "address": "Endereço cadastral",
            "phone": "Telefone comercial / WhatsApp de suporte",
            "email": "E-mail comercial / suporte",
        }
        fields = ""
        for key, label in labels.items():
            value = html.escape(p.get(key, ""), quote=True)
            fields += '<label>' + label + '</label><input name="' + key + '" value="' + value + '" maxlength="500" required>'
        content = (
            '<div class="panel"><p>Estes dados são usados como identificação padrão da Vértika nos novos contratos e como contato da Central de Ajuda. Revise os dados jurídicos antes de emitir documentos.</p>'
            '<form method="post">' + csrf_field() + fields +
            '<button class="btn btn-primary" style="margin-top:16px">Salvar dados da Vértika</button></form></div>'
            '<div class="panel"><b>Importante:</b> o CNPJ informado está cadastrado em nome de '
            + html.escape(DEFAULT_PROFILE["legal_name"]) +
            ', com nome fantasia ' + html.escape(DEFAULT_PROFILE["registered_trade_name"]) +
            '. A marca Vértika é exibida separadamente para não confundir marca com razão social.</div>'
        )
        return page("Dados institucionais da Vértika", content, current_user())

    # Corrige a montagem do botão "Criar contrato": a versão anterior
    # concatenava o HTML antes de aplicar format(), deixando {new_url} literal.
    # O patch é registrado depois que main.py já declarou os modelos e rotas.
    import main as _main
    from contract_ui_patch import register_contract_list_patch
    register_contract_list_patch(
        app, _main.Contract, _main.Company, current_user,
        roles_required, _main.ROLE_MASTER, _main.ROLE_ADMIN,
        page, _main.url_for, html, _main.format_money
    )

    # Ferramentas de atendimento do colaborador: registro de ligação
    # separado da atualização de status, com ações de contato autorizadas.
    from collaborator_lead_tools import register_collaborator_lead_tools
    import main as _lead_tools_main
    register_collaborator_lead_tools(
        app, db, _lead_tools_main.Lead, _lead_tools_main.ContactLog,
        _lead_tools_main.login_required, _lead_tools_main.get_lead_or_404,
        current_user, _lead_tools_main.clean_text,
        _lead_tools_main.normalize_phone, utc_now, csrf_field
    )

    return get_profile
