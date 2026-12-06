# Correção isolada da listagem da Central de Contratos.
# Mantém o restante do fluxo de contratos existente em main.py.

def register_contract_list_patch(
    app, Contract, Company, current_user, roles_required,
    ROLE_MASTER, ROLE_ADMIN, page, url_for, html, format_money
):
    def contracts_fixed():
        actor = current_user()
        query = Contract.query

        if actor.role != ROLE_MASTER:
            query = query.filter_by(company_id=actor.company_id)
            query = query.filter(Contract.sent_at.isnot(None))

        records = query.order_by(Contract.created_at.desc()).all()
        rows = []

        for item in records:
            tenant = db_company = Company.query.get(item.company_id)
            tenant_name = tenant.name if db_company else "-"
            rows.append(
                "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td>"
                "<td>{}</td><td><a href=\"{}\">Abrir</a></td></tr>".format(
                    html.escape(tenant_name or "-"),
                    html.escape(item.client_name or "-"),
                    html.escape(item.title or "-"),
                    html.escape(item.status or "-"),
                    format_money(item.amount),
                    html.escape(url_for("contract_detail", contract_id=item.id), quote=True)
                )
            )

        create_panel = ""
        if actor.role == ROLE_MASTER:
            create_url = html.escape(url_for("create_contract"), quote=True)
            create_panel = (
                '<div class="panel">'
                '<p>Crie contratos a partir de modelos editáveis, revise os dados e '
                'encaminhe o link seguro para assinatura.</p>'
                '<a class="btn btn-primary" href="' + create_url + '">'
                'Criar contrato a partir de modelo</a></div>'
            )
        else:
            create_panel = (
                '<div class="panel"><p>Estes são os contratos encaminhados pela '
                'Vértika para sua empresa. Você pode visualizar e assinar, mas '
                'não editar nem criar contratos.</p></div>'
            )

        table = (
            '<div class="panel table-wrap"><table>'
            '<thead><tr><th>Conta/empresa</th><th>Contratante</th>'
            '<th>Documento</th><th>Status</th><th>Valor</th><th></th></tr></thead>'
            '<tbody>' + (
                "".join(rows) if rows else
                '<tr><td colspan="6">Nenhum contrato encontrado.</td></tr>'
            ) + '</tbody></table></div>'
        )
        return page("Central de contratos", create_panel + table, actor)

    app.view_functions["contracts"] = roles_required(
        ROLE_MASTER, ROLE_ADMIN
    )(contracts_fixed)


# db is injected after import to avoid a second SQLAlchemy instance.
