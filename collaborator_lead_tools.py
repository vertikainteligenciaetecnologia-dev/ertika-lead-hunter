import html
from datetime import datetime
from flask import request, redirect, url_for, flash, abort


def register_collaborator_lead_tools(
    app, db, Lead, ContactLog, login_required, get_lead_or_404,
    current_user, clean_text, normalize_phone, utc_now, csrf_field
):
    @app.route("/lead/<int:lead_id>/registrar-ligacao", methods=["POST"])
    @login_required
    def register_lead_call(lead_id):
        lead = get_lead_or_404(lead_id)
        actor = current_user()

        # O registro é independente da alteração do status do lead.
        result = clean_text(request.form.get("result"), 120)
        notes = clean_text(request.form.get("contact_notes"), 3000)
        followup_raw = clean_text(request.form.get("next_followup"), 30)
        allowed_results = {
            "Atendeu", "Não atendeu", "Ocupado", "Caixa postal",
            "Número inválido", "Retorno agendado", "Solicitou proposta",
            "Sem interesse", "Pediu contato pelo WhatsApp"
        }
        if result not in allowed_results:
            flash("Selecione o resultado da ligação.", "warning")
            return redirect(url_for("lead_detail", lead_id=lead.id))

        followup = None
        if followup_raw:
            try:
                followup = datetime.strptime(followup_raw, "%Y-%m-%dT%H:%M")
            except ValueError:
                flash("Data do próximo retorno inválida.", "warning")
                return redirect(url_for("lead_detail", lead_id=lead.id))

        db.session.add(ContactLog(
            lead_id=lead.id,
            user_id=actor.id,
            channel="Telefone",
            result=result,
            notes=notes or None,
            next_followup=followup,
            created_at=utc_now()
        ))
        lead.updated_at = utc_now()
        db.session.commit()
        flash("Ligação registrada no histórico do lead.", "success")
        return redirect(url_for("lead_detail", lead_id=lead.id))

    original = app.view_functions.get("lead_detail")
    if not original:
        raise RuntimeError("Rota de detalhes de lead não encontrada.")

    def lead_detail_with_quick_actions(*args, **kwargs):
        response = original(*args, **kwargs)
        if not isinstance(response, str):
            return response

        # A tela original continua intacta; acrescentamos um bloco dedicado
        # para o colaborador não precisar alterar o status para registrar a ligação.
        lead_id = kwargs.get("lead_id")
        if lead_id is None:
            return response
        lead = get_lead_or_404(lead_id)
        phone = normalize_phone(lead.phone or "")
        phone_link = "tel:" + phone if phone else ""
        whatsapp_link = "https://wa.me/" + phone if phone else ""
        if lead.consent_contact and phone:
            contact_actions = (
                '<a class="btn btn-primary" href="' + html.escape(phone_link, quote=True) + '">Ligar agora</a>'
                '<a class="btn btn-light" href="' + html.escape(whatsapp_link, quote=True) + '" target="_blank" rel="noopener">Abrir WhatsApp</a>'
            )
        elif not lead.consent_contact:
            contact_actions = '<p class="muted">Contato bloqueado: este lead não possui autorização de contato registrada.</p>'
        else:
            contact_actions = '<p class="muted">Telefone não disponível para contato.</p>'

        block = (
            '<div class="panel" style="border:1px solid #d9e4f0">'
            '<h3>Atendimento rápido</h3>'
            '<p>Faça a ligação e registre o resultado abaixo. O registro fica no histórico mesmo sem alterar o status do lead.</p>'
            '<div style="display:flex;gap:8px;flex-wrap:wrap;margin:12px 0">' + contact_actions + '</div>'
            '<form method="post" action="' + html.escape(url_for("register_lead_call", lead_id=lead.id), quote=True) + '">'
            + csrf_field() +
            '<label>Resultado da ligação *</label>'
            '<select name="result" required>'
            '<option value="">Selecione</option>'
            '<option>Atendeu</option><option>Não atendeu</option><option>Ocupado</option>'
            '<option>Caixa postal</option><option>Número inválido</option>'
            '<option>Retorno agendado</option><option>Solicitou proposta</option>'
            '<option>Sem interesse</option><option>Pediu contato pelo WhatsApp</option>'
            '</select>'
            '<label>Observação da ligação</label>'
            '<textarea name="contact_notes" maxlength="3000" placeholder="Resumo objetivo do que foi conversado"></textarea>'
            '<label>Próximo retorno</label>'
            '<input type="datetime-local" name="next_followup">'
            '<button class="btn btn-primary" type="submit" style="margin-top:12px">Salvar ligação no histórico</button>'
            '</form></div>'
        )

        marker = '<h3>Atualizar atendimento</h3>'
        if marker in response:
            response = response.replace(marker, block + marker, 1)
        return response

    app.view_functions["lead_detail"] = lead_detail_with_quick_actions
