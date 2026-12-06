# Operações da equipe, ponto, leads assumidos e cobranças do CRM.
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from flask import request, redirect, url_for, flash, abort, jsonify
from sqlalchemy import and_, or_


def register_team_operations(
    app, db, User, Lead, ContactLog, Company, current_user, current_company,
    roles_required, login_required, page, csrf_field, clean_text,
    normalize_phone, utc_now, audit, safe_int, parse_date, format_money,
    lead_status_badge, navigation_items, ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR
):
    SAO_PAULO = ZoneInfo("America/Sao_Paulo")

    def local_datetime(value):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc).astimezone(SAO_PAULO)

    class AttendancePunch(db.Model):
        __tablename__ = "attendance_punches"
        id = db.Column(db.Integer, primary_key=True)
        company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False, index=True)
        user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
        punch_type = db.Column(db.String(24), nullable=False)
        punched_at = db.Column(db.DateTime, nullable=False, default=utc_now, index=True)
        created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    class CompanyTeamPolicy(db.Model):
        __tablename__ = "company_team_policies"
        id = db.Column(db.Integer, primary_key=True)
        company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False, unique=True)
        lunch_mode = db.Column(db.String(16), nullable=False, default="flexible")
        fixed_lunch_start = db.Column(db.String(5), default="12:00")
        fixed_lunch_end = db.Column(db.String(5), default="13:00")
        lunch_minutes = db.Column(db.Integer, nullable=False, default=60)
        updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    class LeadSale(db.Model):
        __tablename__ = "lead_sales"
        id = db.Column(db.Integer, primary_key=True)
        company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False, index=True)
        lead_id = db.Column(db.Integer, db.ForeignKey("leads.id"), nullable=False, index=True)
        user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
        amount = db.Column(db.Numeric(12, 2), nullable=False)
        status = db.Column(db.String(24), nullable=False, default="Registrada")
        notes = db.Column(db.Text)
        sold_at = db.Column(db.DateTime, nullable=False, default=utc_now)
        created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    class CustomerCharge(db.Model):
        __tablename__ = "customer_charges"
        id = db.Column(db.Integer, primary_key=True)
        company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False, index=True)
        lead_id = db.Column(db.Integer, db.ForeignKey("leads.id"), nullable=False, index=True)
        sale_id = db.Column(db.Integer, db.ForeignKey("lead_sales.id"), nullable=True)
        created_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
        description = db.Column(db.String(220), nullable=False)
        amount = db.Column(db.Numeric(12, 2), nullable=False)
        due_date = db.Column(db.Date, nullable=False)
        status = db.Column(db.String(24), nullable=False, default="Aberta")
        paid_at = db.Column(db.DateTime)
        created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    def company_policy(company_id, create=False):
        policy = CompanyTeamPolicy.query.filter_by(company_id=company_id).first()
        if not policy and create:
            policy = CompanyTeamPolicy(company_id=company_id)
            db.session.add(policy)
            db.session.flush()
        return policy

    def require_company_lead(lead_id):
        actor = current_user()
        lead = db.session.get(Lead, lead_id)
        if not lead:
            abort(404)
        if actor.role != ROLE_MASTER and lead.company_id != actor.company_id:
            abort(403)
        if actor.role == ROLE_COLLABORATOR and lead.assigned_user_id != actor.id:
            abort(403)
        return lead

    def today_punches(user_id):
        local_today = local_datetime(utc_now()).date()
        local_start = datetime.combine(local_today, datetime.min.time()).replace(tzinfo=SAO_PAULO)
        start = local_start.astimezone(timezone.utc).replace(tzinfo=None)
        end = (local_start + timedelta(days=1)).astimezone(timezone.utc).replace(tzinfo=None)
        return AttendancePunch.query.filter(
            AttendancePunch.user_id == user_id,
            AttendancePunch.punched_at >= start,
            AttendancePunch.punched_at < end
        ).order_by(AttendancePunch.punched_at.asc()).all()

    @app.before_request
    def update_team_presence():
        actor = current_user()
        if actor and actor.active and request.endpoint not in ("static",):
            now = utc_now()
            if not actor.last_seen or (now - actor.last_seen).total_seconds() >= 45:
                try:
                    actor.last_seen = now
                    db.session.commit()
                except Exception:
                    db.session.rollback()

    @app.route("/leads/<int:lead_id>/distribuir", methods=["GET", "POST"])
    @login_required
    @roles_required(ROLE_MASTER)
    def distribute_global_lead(lead_id):
        lead = db.session.get(Lead, lead_id)
        if not lead:
            abort(404)
        if request.method == "POST":
            company_id = safe_int(request.form.get("company_id"))
            company = db.session.get(Company, company_id) if company_id else None
            if not company or not company.active:
                flash("Selecione uma empresa ativa para receber este lead.", "warning")
                return redirect(url_for("distribute_global_lead", lead_id=lead.id))
            lead.company_id = company.id
            lead.assigned_user_id = None
            lead.updated_at = utc_now()
            audit("LEAD_DISTRIBUIDO_PARA_EMPRESA", "Lead #{} · empresa {}".format(lead.id, company.id), company_id=company.id, user_id=current_user().id)
            db.session.commit()
            flash("Lead encaminhado para a empresa e disponibilizado para a equipe assumir.", "success")
            return redirect(url_for("lead_detail", lead_id=lead.id))
        companies = Company.query.filter_by(active=True).order_by(Company.name.asc()).all()
        options = "".join("<option value='{}'>{}</option>".format(
            item.id, __import__("html").escape(item.trade_name or item.name)
        ) for item in companies)
        return page("Distribuir lead entre empresas", """
          <div class="panel"><p>O lead ficará isolado dentro da empresa escolhida e aparecerá como oportunidade disponível para os colaboradores assumirem.</p>
          <form method="post">{}<label>Empresa destinatária</label><select name="company_id" required>{}</select>
          <button class="btn btn-primary">Distribuir lead</button></form></div>
        """.format(csrf_field(), options), current_user())

    @app.route("/empresa/distribuir-leads", methods=["GET", "POST"])
    @login_required
    @roles_required(ROLE_ADMIN)
    def company_distribute_leads():
        actor = current_user()
        company_id = actor.company_id
        if request.method == "POST":
            lead_id = safe_int(request.form.get("lead_id"))
            user_id = safe_int(request.form.get("user_id"))
            lead = Lead.query.filter_by(id=lead_id, company_id=company_id).first()
            staff = User.query.filter_by(id=user_id, company_id=company_id, role=ROLE_COLLABORATOR, active=True).first()
            if not lead or not staff:
                abort(404)
            lead.assigned_user_id = staff.id
            lead.updated_at = utc_now()
            audit("LEAD_ATRIBUIDO_A_COLABORADOR", "Lead #{} atribuído a {}".format(lead.id, staff.name), company_id=company_id, user_id=actor.id)
            db.session.commit()
            flash("Lead atribuído a {}.".format(staff.name), "success")
            return redirect(url_for("company_distribute_leads"))
        staff = User.query.filter_by(company_id=company_id, role=ROLE_COLLABORATOR, active=True).order_by(User.name.asc()).all()
        options = "".join("<option value='{}'>{}</option>".format(person.id, __import__("html").escape(person.name)) for person in staff)
        records = Lead.query.filter_by(company_id=company_id).order_by(Lead.created_at.desc()).limit(300).all()
        rows = ""
        for lead in records:
            assigned = db.session.get(User, lead.assigned_user_id) if lead.assigned_user_id else None
            action = ("<form method='post' style='display:flex;gap:8px;min-width:240px'>"
                      "{}<input type='hidden' name='lead_id' value='{}'><select name='user_id' required>{}</select>"
                      "<button class='btn btn-primary'>Atribuir</button></form>".format(csrf_field(), lead.id, options)
                      if options else "<span class='muted'>Cadastre um colaborador ativo</span>")
            rows += "<tr><td><a href='{}'>{}</a></td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                url_for("lead_detail", lead_id=lead.id), __import__("html").escape(lead.name),
                __import__("html").escape(lead.status or "Novo"),
                __import__("html").escape(assigned.name if assigned else "Disponível"), action)
        content = ("<div class='panel'><p>Escolha um colaborador da sua própria empresa. A atribuição atualiza o CRM individual.</p>"
                   "<div class='table-wrap'><table><thead><tr><th>Lead</th><th>Etapa</th><th>Responsável atual</th><th>Atribuir / transferir</th></tr></thead>"
                   "<tbody>{}</tbody></table></div></div>").format(rows or "<tr><td colspan='4'>Sua empresa ainda não tem leads.</td></tr>")
        return page("Distribuir leads para colaboradores", content, actor)

    @app.route("/leads/disponiveis")
    @login_required
    @roles_required(ROLE_COLLABORATOR)
    def available_leads():
        actor = current_user()
        records = Lead.query.filter_by(
            company_id=actor.company_id, assigned_user_id=None
        ).order_by(Lead.created_at.asc()).limit(200).all()
        rows = "".join(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td><form method='post' action='{}'>{}<button class='btn btn-primary'>Assumir lead</button></form></td></tr>".format(
                __import__("html").escape(item.name),
                __import__("html").escape(item.phone or "-"),
                lead_status_badge(item.status),
                url_for("claim_available_lead", lead_id=item.id),
                csrf_field()
            ) for item in records
        )
        return page("Leads disponíveis", """
          <div class="panel"><p>Assuma uma oportunidade para iniciar o atendimento. Depois de assumida, ela ficará vinculada ao seu CRM individual.</p>
          <div class="table-wrap"><table><thead><tr><th>Lead</th><th>Telefone</th><th>Status</th><th>Ação</th></tr></thead>
          <tbody>{}</tbody></table></div></div>
        """.format(rows or "<tr><td colspan='4'>Nenhum lead disponível no momento.</td></tr>"), actor)

    @app.route("/leads/<int:lead_id>/assumir", methods=["POST"])
    @login_required
    @roles_required(ROLE_COLLABORATOR)
    def claim_available_lead(lead_id):
        actor = current_user()
        changed = Lead.query.filter_by(
            id=lead_id, company_id=actor.company_id, assigned_user_id=None
        ).update({"assigned_user_id": actor.id, "updated_at": utc_now()}, synchronize_session=False)
        if changed != 1:
            db.session.rollback()
            flash("Este lead já foi assumido ou não está disponível para sua empresa.", "warning")
        else:
            audit("LEAD_ASSUMIDO", "Lead #{}".format(lead_id), company_id=actor.company_id, user_id=actor.id)
            db.session.commit()
            flash("Lead assumido. Ele agora está no seu CRM.", "success")
        return redirect(url_for("available_leads"))

    @app.route("/ponto", methods=["GET", "POST"])
    @login_required
    @roles_required(ROLE_COLLABORATOR)
    def collaborator_time_clock():
        actor = current_user()
        punches = today_punches(actor.id)
        policy = company_policy(actor.company_id, create=True)
        if request.method == "POST":
            kind = clean_text(request.form.get("punch_type"), 24)
            sequence = [p.punch_type for p in punches]
            allowed = {
                "ENTRADA": not sequence,
                "INICIO_ALMOCO": sequence == ["ENTRADA"],
                "RETORNO_ALMOCO": sequence == ["ENTRADA", "INICIO_ALMOCO"],
                "SAIDA": sequence == ["ENTRADA", "INICIO_ALMOCO", "RETORNO_ALMOCO"]
            }
            if kind not in allowed or not allowed[kind]:
                flash("Registro fora da sequência permitida. Confira seu ponto de hoje.", "warning")
                return redirect(url_for("collaborator_time_clock"))
            now = utc_now()
            local_now = local_datetime(now)
            if kind == "INICIO_ALMOCO" and policy.lunch_mode == "fixed":
                try:
                    scheduled = datetime.strptime(policy.fixed_lunch_start, "%H:%M").time()
                    if local_now.time() < scheduled:
                        flash("Seu almoço está configurado para começar às {}.".format(policy.fixed_lunch_start), "warning")
                        return redirect(url_for("collaborator_time_clock"))
                except ValueError:
                    pass
            if kind == "RETORNO_ALMOCO":
                started = punches[-1].punched_at
                if now < started + timedelta(minutes=policy.lunch_minutes or 60):
                    flash("O intervalo de almoço deve completar pelo menos uma hora.", "warning")
                    return redirect(url_for("collaborator_time_clock"))
                if policy.lunch_mode == "fixed" and policy.fixed_lunch_end:
                    try:
                        scheduled_end = datetime.strptime(policy.fixed_lunch_end, "%H:%M").time()
                        if local_now.time() < scheduled_end:
                            flash("Seu retorno está configurado para às {}.".format(policy.fixed_lunch_end), "warning")
                            return redirect(url_for("collaborator_time_clock"))
                    except ValueError:
                        pass
            db.session.add(AttendancePunch(
                company_id=actor.company_id, user_id=actor.id,
                punch_type=kind, punched_at=now
            ))
            audit("PONTO_{}".format(kind), "Registro de ponto do colaborador", company_id=actor.company_id, user_id=actor.id)
            db.session.commit()
            flash("Ponto registrado às {}.".format(local_now.strftime("%H:%M")), "success")
            return redirect(url_for("collaborator_time_clock"))
        labels = {"ENTRADA":"Entrada", "INICIO_ALMOCO":"Início do almoço", "RETORNO_ALMOCO":"Retorno do almoço", "SAIDA":"Saída"}
        rows = "".join("<tr><td>{}</td><td>{}</td></tr>".format(labels.get(p.punch_type,p.punch_type),local_datetime(p.punched_at).strftime("%d/%m/%Y %H:%M:%S")) for p in punches)
        sequence = [p.punch_type for p in punches]
        next_kind = next((k for k in ("ENTRADA","INICIO_ALMOCO","RETORNO_ALMOCO","SAIDA") if k not in sequence), None)
        button = ""
        if next_kind:
            button = "<form method='post'>{}<input type='hidden' name='punch_type' value='{}'><button class='btn btn-primary'>Registrar {}</button></form>".format(
                csrf_field(), next_kind, labels[next_kind]
            )
        else:
            button = "<p><b>Jornada de hoje concluída.</b></p>"
        return page("Meu controle de ponto", """
          <div class="panel"><h3>Registro diário</h3><p>Almoço mínimo: {} minutos. Regime: {}.</p>{}</div>
          <div class="panel"><h3>Histórico de hoje</h3><table><thead><tr><th>Etapa</th><th>Horário</th></tr></thead><tbody>{}</tbody></table></div>
        """.format(policy.lunch_minutes, "Horário fixo" if policy.lunch_mode=="fixed" else "Horário flexível", button, rows or "<tr><td colspan='2'>Nenhum registro hoje.</td></tr>"), actor)

    @app.route("/equipe/ponto", methods=["GET", "POST"])
    @login_required
    @roles_required(ROLE_MASTER, ROLE_ADMIN)
    def team_attendance():
        actor = current_user()
        company_id = None if actor.role == ROLE_MASTER else actor.company_id
        if request.method == "POST":
            if actor.role == ROLE_MASTER:
                company_id = safe_int(request.form.get("company_id"))
            if not company_id:
                abort(400)
            policy = company_policy(company_id, create=True)
            mode = clean_text(request.form.get("lunch_mode"), 16)
            start = clean_text(request.form.get("fixed_lunch_start"), 5)
            end = clean_text(request.form.get("fixed_lunch_end"), 5)
            if mode not in ("fixed", "flexible"):
                abort(400)
            if mode == "fixed":
                try:
                    datetime.strptime(start, "%H:%M")
                    datetime.strptime(end, "%H:%M")
                    a = datetime.strptime(start, "%H:%M")
                    b = datetime.strptime(end, "%H:%M")
                    if b <= a or (b-a).total_seconds() < 3600:
                        raise ValueError()
                except ValueError:
                    flash("Defina horários válidos com intervalo mínimo de uma hora.", "warning")
                    return redirect(url_for("team_attendance"))
            policy.lunch_mode = mode
            policy.fixed_lunch_start = start or "12:00"
            policy.fixed_lunch_end = end or "13:00"
            policy.lunch_minutes = 60
            audit("POLITICA_PONTO_ATUALIZADA", mode, company_id=company_id, user_id=actor.id)
            db.session.commit()
            flash("Configuração de almoço salva.", "success")
            return redirect(url_for("team_attendance"))
        companies = Company.query.order_by(Company.name).all() if actor.role == ROLE_MASTER else [current_company()]
        company_blocks = ""
        for company in companies:
            if not company:
                continue
            policy = company_policy(company.id, create=False)
            mode = policy.lunch_mode if policy else "flexible"
            start = policy.fixed_lunch_start if policy else "12:00"
            end = policy.fixed_lunch_end if policy else "13:00"
            company_field = "<input type='hidden' name='company_id' value='{}'>".format(company.id) if actor.role == ROLE_MASTER else ""
            company_blocks += """
            <div class="panel"><h3>{}</h3><form method="post">{}{}
              <label>Horário de almoço</label><select name="lunch_mode">
                <option value="fixed" {}>Fixo, definido pelo administrador</option>
                <option value="flexible" {}>Flexível, escolhido pelo colaborador</option>
              </select>
              <div class="grid"><div><label>Início previsto</label><input type="time" name="fixed_lunch_start" value="{}"></div>
              <div><label>Retorno previsto</label><input type="time" name="fixed_lunch_end" value="{}"></div></div>
              <button class="btn btn-primary">Salvar configuração</button>
            </form></div>
            """.format(
                __import__("html").escape(company.trade_name or company.name),
                csrf_field(), company_field,
                "selected" if mode=="fixed" else "",
                "selected" if mode=="flexible" else "",
                start, end
            )
        q = AttendancePunch.query
        if company_id:
            q = q.filter_by(company_id=company_id)
        else:
            q = q.filter(AttendancePunch.company_id.in_([c.id for c in companies if c]))
        local_today = local_datetime(utc_now()).date()
        local_start = datetime.combine(local_today, datetime.min.time()).replace(tzinfo=SAO_PAULO)
        today_start = local_start.astimezone(timezone.utc).replace(tzinfo=None)
        punches = q.filter(AttendancePunch.punched_at >= today_start).order_by(AttendancePunch.punched_at.desc()).limit(500).all()
        user_ids = list({p.user_id for p in punches})
        users = {u.id:u for u in User.query.filter(User.id.in_(user_ids)).all()} if user_ids else {}
        punch_rows = "".join("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            __import__("html").escape(users[p.user_id].name if p.user_id in users else "Usuário"),
            __import__("html").escape(users[p.user_id].email if p.user_id in users else ""),
            p.punch_type, local_datetime(p.punched_at).strftime("%H:%M:%S")
        ) for p in punches)
        return page("Controle de ponto da equipe", company_blocks + """
          <div class="panel"><h3>Registros de hoje</h3><div class="table-wrap"><table>
          <thead><tr><th>Colaborador</th><th>E-mail</th><th>Etapa</th><th>Horário</th></tr></thead>
          <tbody>{}</tbody></table></div></div>
        """.format(punch_rows or "<tr><td colspan='4'>Nenhum ponto registrado hoje.</td></tr>"), actor)

    @app.route("/api/presence/ping")
    @login_required
    @roles_required(ROLE_COLLABORATOR)
    def collaborator_presence_ping():
        actor = current_user()
        actor.last_seen = utc_now()
        db.session.commit()
        return jsonify({"ok": True})

    # Heartbeat silencioso em todas as telas do colaborador para presença
    # continuar atualizada mesmo quando ele permanece com a página aberta.
    original_page_renderer = page
    def page_with_presence_heartbeat(*args, **kwargs):
        rendered = original_page_renderer(*args, **kwargs)
        actor = current_user()
        if actor and actor.role == ROLE_COLLABORATOR:
            script = """<script>
            (function(){const ping=()=>fetch('/api/presence/ping',{credentials:'same-origin',cache:'no-store'}).catch(()=>{});ping();setInterval(ping,30000);})();
            </script>"""
            if hasattr(rendered, "get_data"):
                body = rendered.get_data(as_text=True)
                return body.replace("</body>", script + "</body>", 1)
            return str(rendered).replace("</body>", script + "</body>", 1)
        return rendered
    page.__globals__["page"] = page_with_presence_heartbeat

    @app.route("/api/equipe/presenca")
    @login_required
    @roles_required(ROLE_MASTER, ROLE_ADMIN)
    def team_presence_api():
        actor = current_user()
        q = User.query.filter(User.active.is_(True), User.role == ROLE_COLLABORATOR)
        if actor.role != ROLE_MASTER:
            q = q.filter(User.company_id == actor.company_id)
        now = utc_now()
        data = []
        for item in q.order_by(User.name.asc()).all():
            seen = item.last_seen
            online = bool(seen and (now - seen).total_seconds() <= 180)
            data.append({
                "id": item.id, "name": item.name, "email": item.email,
                "online": online,
                "last_seen": local_datetime(seen).strftime("%d/%m/%Y %H:%M:%S") if seen else None
            })
        return jsonify({"team": data})

    @app.route("/equipe/acessos")
    @login_required
    @roles_required(ROLE_MASTER, ROLE_ADMIN)
    def team_access_monitor():
        actor = current_user()
        query = User.query.filter(
            User.active.is_(True),
            User.role == ROLE_COLLABORATOR
        )
        if actor.role != ROLE_MASTER:
            query = query.filter(User.company_id == actor.company_id)
        people = query.order_by(User.name.asc()).all()
        now = utc_now()
        rows = ""
        for person in people:
            seen = person.last_seen
            online = bool(seen and (now - seen).total_seconds() <= 180)
            duration = "—"
            if person.last_login:
                end = seen or person.last_login
                if online:
                    end = now
                seconds = max(0, int((end - person.last_login).total_seconds()))
                hours, rem = divmod(seconds, 3600)
                minutes = rem // 60
                duration = "{}h {:02d}min".format(hours, minutes)
            rows += """
            <tr>
              <td>{name}<small>{email}</small></td>
              <td><span class="badge">{status}</span></td>
              <td>{login}</td><td>{seen}</td><td>{duration}</td>
            </tr>
            """.format(
                name=__import__("html").escape(person.name),
                email=__import__("html").escape(person.email),
                status="Online" if online else "Offline",
                login=local_datetime(person.last_login).strftime("%d/%m/%Y %H:%M:%S") if person.last_login else "Nunca acessou",
                seen=local_datetime(seen).strftime("%d/%m/%Y %H:%M:%S") if seen else "Sem registro",
                duration=duration
            )
        content = """
        <section class="panel">
          <h3>Acessos e tempo de sessão da equipe</h3>
          <p>O status online usa o último sinal de atividade recebido. O tempo exibido é uma estimativa da sessão atual ou da última sessão, encerrada no último sinal registrado quando não houve saída manual.</p>
          <div class="table-wrap"><table>
            <thead><tr><th>Colaborador</th><th>Status</th><th>Último login</th><th>Última atividade</th><th>Tempo estimado</th></tr></thead>
            <tbody>{rows}</tbody>
          </table></div>
          <p><a class="btn btn-light" href="{users}">Gerenciar permissões e usuários</a></p>
        </section>
        """.format(
            rows=rows or "<tr><td colspan='5'>Nenhum colaborador ativo cadastrado.</td></tr>",
            users=url_for("users")
        )
        return page("Acessos da equipe", content, actor)


    @app.route("/indicadores")
    @login_required
    @roles_required(ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR)
    def indicators():
        actor = current_user()
        query = Lead.query
        if actor.role != ROLE_MASTER:
            query = query.filter(Lead.company_id == actor.company_id)
        if actor.role == ROLE_COLLABORATOR:
            query = query.filter(Lead.assigned_user_id == actor.id)
        stages = [
            ("Novo", "#4d91e8"), ("Em contato", "#e7a83e"),
            ("Qualificado", "#27a88a"), ("Proposta", "#8768d8"),
            ("Convertido", "#259b65"), ("Perdido", "#9aa6b2")
        ]
        counts = {label: query.filter(Lead.status == label).count() for label, _ in stages}
        total = sum(counts.values())
        palette = []
        cursor = 0.0
        legend = ""
        for label, color in stages:
            amount = counts[label]
            percent = (amount / total * 100) if total else 0
            palette.append("{} {:.2f}% {:.2f}%".format(color, cursor, cursor + percent))
            cursor += percent
            legend += """
            <div class="indicator-legend-row">
              <span class="indicator-dot" style="background:{color}"></span>
              <span>{label}</span><b>{amount}</b><small>{percent:.1f}%</small>
            </div>
            """.format(color=color, label=label, amount=amount, percent=percent)
        pie = "conic-gradient({})".format(", ".join(palette)) if total else "conic-gradient(#e5ebf2 0 100%)"
        maximum = max(counts.values()) if total else 1
        funnel = ""
        for label, color in stages:
            amount = counts[label]
            width = round(amount * 100 / maximum) if amount else 0
            funnel += """
            <a class="indicator-funnel-row" href="{url}">
              <span>{label}</span><span class="indicator-track"><i style="width:{width}%;background:{color}"></i></span><b>{amount}</b>
            </a>
            """.format(
                url=url_for("leads", status=label), label=label,
                width=width, color=color, amount=amount
            )
        content = """
        <style>
        .indicator-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:18px}
        .indicator-pie{width:210px;height:210px;border-radius:50%;margin:12px auto 20px;position:relative}
        .indicator-pie:after{content:"{total}";position:absolute;inset:25%;display:grid;place-items:center;background:#fff;border-radius:50%;font-size:30px;font-weight:900;color:#17263a}
        .indicator-legend-row{display:grid;grid-template-columns:12px 1fr 38px 48px;gap:8px;align-items:center;margin:10px 0}
        .indicator-dot{width:11px;height:11px;border-radius:50%}
        .indicator-legend-row small{color:#718096;text-align:right}
        .indicator-funnel{display:grid;gap:13px;margin-top:18px}
        .indicator-funnel-row{display:grid;grid-template-columns:110px minmax(60px,1fr) 38px;gap:12px;align-items:center;text-decoration:none;color:inherit}
        .indicator-track{height:17px;border-radius:20px;background:#edf1f6;overflow:hidden}
        .indicator-track i{display:block;height:100%;border-radius:20px}
        .indicator-funnel-row b{text-align:right}
        @media(max-width:560px){.indicator-pie{width:170px;height:170px}.indicator-funnel-row{grid-template-columns:90px minmax(45px,1fr) 28px;gap:7px}}
        </style>
        <div class="indicator-grid">
          <section class="panel"><h3>Distribuição por etapa</h3>
            <div class="indicator-pie" style="background:{pie}"></div>
            <div>{legend}</div>
          </section>
          <section class="panel"><h3>Funil de vendas</h3>
            <p class="muted">Toque em uma etapa para abrir os registros correspondentes.</p>
            <div class="indicator-funnel">{funnel}</div>
          </section>
        </div>
        <section class="panel">
          <h3>Como ler estes indicadores</h3>
          <p>Os números consideram somente os leads que seu perfil pode consultar. O gráfico de pizza mostra a participação de cada etapa no total; o funil permite abrir cada grupo para acompanhamento.</p>
        </section>
        """.replace("{total}", str(total)).replace("{pie}", pie).replace(
            "{legend}", legend
        ).replace("{funnel}", funnel)
        return page("Indicadores e gráficos", content, actor)


    @app.route("/equipe/vendas", methods=["GET", "POST"])
    @login_required
    @roles_required(ROLE_MASTER, ROLE_ADMIN)
    def team_sales():
        actor = current_user()
        company_id = None if actor.role == ROLE_MASTER else actor.company_id
        q = LeadSale.query
        if company_id:
            q = q.filter_by(company_id=company_id)
        records = q.order_by(LeadSale.sold_at.desc()).limit(500).all()
        user_ids = list({x.user_id for x in records})
        lead_ids = list({x.lead_id for x in records})
        users = {x.id:x for x in User.query.filter(User.id.in_(user_ids)).all()} if user_ids else {}
        leads = {x.id:x for x in Lead.query.filter(Lead.id.in_(lead_ids)).all()} if lead_ids else {}
        rows = "".join("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            __import__("html").escape(leads[x.lead_id].name if x.lead_id in leads else "Lead"),
            __import__("html").escape(users[x.user_id].name if x.user_id in users else "Colaborador"),
            format_money(x.amount), x.sold_at.strftime("%d/%m/%Y %H:%M"),
            __import__("html").escape(x.status)
        ) for x in records)
        return page("Vendas registradas pela equipe", """
          <div class="panel"><p>Vendas e conversões registradas pelos colaboradores, restritas à empresa.</p>
          <div class="table-wrap"><table><thead><tr><th>Lead</th><th>Colaborador</th><th>Valor</th><th>Data</th><th>Status</th></tr></thead>
          <tbody>{}</tbody></table></div></div>
        """.format(rows or "<tr><td colspan='5'>Nenhuma venda registrada.</td></tr>"), actor)

    @app.route("/lead/<int:lead_id>/venda", methods=["POST"])
    @login_required
    @roles_required(ROLE_COLLABORATOR)
    def register_lead_sale(lead_id):
        lead = require_company_lead(lead_id)
        actor = current_user()
        raw = clean_text(request.form.get("amount"), 40).replace("R$", "").replace(".", "").replace(",", ".")
        try:
            amount = round(float(raw), 2)
        except (ValueError, TypeError):
            amount = 0
        if amount <= 0:
            flash("Informe um valor de venda válido.", "warning")
            return redirect(url_for("lead_detail", lead_id=lead.id))
        sale = LeadSale(
            company_id=actor.company_id, lead_id=lead.id, user_id=actor.id,
            amount=amount, status="Registrada",
            notes=clean_text(request.form.get("notes"), 2000), sold_at=utc_now()
        )
        lead.status = "Convertido"
        lead.updated_at = utc_now()
        db.session.add(sale)
        audit("VENDA_REGISTRADA", "Lead #{} · {}".format(lead.id, format_money(amount)), company_id=actor.company_id, user_id=actor.id)
        db.session.commit()
        flash("Venda registrada no seu CRM. O administrador já pode acompanhá-la.", "success")
        return redirect(url_for("lead_detail", lead_id=lead.id))

    @app.route("/lead/<int:lead_id>/contato-rapido", methods=["POST"])
    @login_required
    def quick_contact_log(lead_id):
        lead = require_company_lead(lead_id)
        actor = current_user()
        channel = clean_text(request.form.get("channel"), 40)
        if channel not in ("Telefone", "WhatsApp"):
            abort(400)
        log = ContactLog(
            lead_id=lead.id, user_id=actor.id, channel=channel,
            result=clean_text(request.form.get("result"), 120) or "Contato iniciado",
            notes=clean_text(request.form.get("notes"), 2000),
            created_at=utc_now()
        )
        db.session.add(log)
        audit("CONTATO_REGISTRADO", "{} · Lead #{}".format(channel, lead.id), company_id=lead.company_id, user_id=actor.id)
        db.session.commit()
        flash("{} registrado no histórico.".format(channel), "success")
        return redirect(url_for("lead_detail", lead_id=lead.id))

    @app.route("/empresa/cobrancas", methods=["GET", "POST"])
    @login_required
    @roles_required(ROLE_ADMIN)
    def customer_charges():
        actor = current_user()
        if request.method == "POST":
            lead_id = safe_int(request.form.get("lead_id"))
            lead = Lead.query.filter_by(id=lead_id, company_id=actor.company_id).first()
            amount_raw = clean_text(request.form.get("amount"), 40).replace("R$", "").replace(".", "").replace(",", ".")
            try:
                amount = round(float(amount_raw), 2)
            except (ValueError, TypeError):
                amount = 0
            due = parse_date(request.form.get("due_date"))
            description = clean_text(request.form.get("description"), 220)
            if not lead or amount <= 0 or not due or not description:
                flash("Confira lead, descrição, valor e vencimento.", "warning")
                return redirect(url_for("customer_charges"))
            latest_sale = LeadSale.query.filter_by(
                company_id=actor.company_id, lead_id=lead.id
            ).order_by(LeadSale.sold_at.desc()).first()
            charge = CustomerCharge(
                company_id=actor.company_id, lead_id=lead.id,
                sale_id=latest_sale.id if latest_sale else None,
                created_by=actor.id, description=description,
                amount=amount, due_date=due
            )
            db.session.add(charge)
            audit("COBRANCA_CLIENTE_CRIADA", "{} · {}".format(description, format_money(amount)), company_id=actor.company_id, user_id=actor.id)
            db.session.commit()
            flash("Cobrança do cliente registrada no CRM da sua empresa.", "success")
            return redirect(url_for("customer_charges"))
        leads = Lead.query.filter_by(company_id=actor.company_id).order_by(Lead.name.asc()).limit(500).all()
        options = "".join("<option value='{}'>{}</option>".format(x.id, __import__("html").escape(x.name)) for x in leads)
        records = CustomerCharge.query.filter_by(company_id=actor.company_id).order_by(CustomerCharge.due_date.desc()).limit(500).all()
        lead_map = {x.id:x for x in leads}
        rows = "".join("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            __import__("html").escape(lead_map[x.lead_id].name if x.lead_id in lead_map else "Lead"),
            __import__("html").escape(x.description), format_money(x.amount),
            x.due_date.strftime("%d/%m/%Y"), __import__("html").escape(x.status),
            ("<form method='post' action='{}'>{}<button class='btn btn-light'>Marcar como paga</button></form>".format(url_for("mark_customer_charge_paid", charge_id=x.id),csrf_field()) if x.status!="Paga" else "Paga")
        ) for x in records)
        return page("Cobranças dos clientes da empresa", """
          <div class="panel"><h3>Registrar cobrança vinculada ao CRM</h3><form method="post">{}
          <label>Lead / cliente</label><select name="lead_id" required><option value="">Selecione</option>{}</select>
          <label>Descrição</label><input name="description" required maxlength="220">
          <div class="grid"><div><label>Valor (R$)</label><input name="amount" inputmode="decimal" required></div>
          <div><label>Vencimento</label><input type="date" name="due_date" required></div></div>
          <button class="btn btn-primary">Registrar cobrança do cliente</button></form></div>
          <div class="panel"><h3>Contas a receber</h3><div class="table-wrap"><table><thead><tr><th>Cliente</th><th>Descrição</th><th>Valor</th><th>Vencimento</th><th>Status</th><th>Ação</th></tr></thead><tbody>{}</tbody></table></div></div>
        """.format(csrf_field(), options, rows or "<tr><td colspan='6'>Nenhuma cobrança cadastrada.</td></tr>"), actor)

    @app.route("/empresa/cobrancas/<int:charge_id>/paga", methods=["POST"])
    @login_required
    @roles_required(ROLE_ADMIN)
    def mark_customer_charge_paid(charge_id):
        actor = current_user()
        charge = CustomerCharge.query.filter_by(id=charge_id, company_id=actor.company_id).first()
        if not charge:
            abort(404)
        charge.status = "Paga"
        charge.paid_at = utc_now()
        audit("COBRANCA_CLIENTE_PAGA", "Cobrança #{}".format(charge.id), company_id=actor.company_id, user_id=actor.id)
        db.session.commit()
        flash("Pagamento registrado.", "success")
        return redirect(url_for("customer_charges"))

    @app.route("/usuarios/<int:user_id>/senha", methods=["GET", "POST"])
    @login_required
    @roles_required(ROLE_MASTER, ROLE_ADMIN)
    def reset_team_user_password(user_id):
        actor = current_user()
        target = db.session.get(User, user_id)
        if not target or target.role == ROLE_MASTER:
            abort(404)
        if actor.role == ROLE_ADMIN and (target.company_id != actor.company_id or target.role != ROLE_COLLABORATOR):
            abort(403)
        if request.method == "POST":
            password = request.form.get("password", "")
            if len(password) < 10:
                flash("A senha precisa ter pelo menos 10 caracteres.", "warning")
            else:
                target.set_password(password)
                target.must_change_password = True
                audit("SENHA_COLABORADOR_REDEFINIDA", target.email, company_id=target.company_id, user_id=actor.id)
                db.session.commit()
                flash("Senha redefinida. O colaborador deverá alterá-la no próximo acesso.", "success")
                return redirect(url_for("users"))
        return page("Redefinir senha do colaborador", """
          <div class="panel"><form method="post">{}<label>Nova senha provisória</label>
          <div class="password-wrap"><input id="team-reset-password" type="password" name="password" minlength="10" required>
          <button type="button" class="password-toggle" onclick="togglePassword('team-reset-password',this)">Mostrar</button></div>
          <button class="btn btn-primary">Salvar nova senha</button></form></div>
        """.format(csrf_field()), actor)

    @app.route("/usuarios/<int:user_id>/editar", methods=["GET", "POST"])
    @login_required
    @roles_required(ROLE_MASTER, ROLE_ADMIN)
    def edit_team_user(user_id):
        actor = current_user()
        target = db.session.get(User, user_id)
        if not target or target.role == ROLE_MASTER:
            abort(404)
        if actor.role == ROLE_ADMIN and (target.company_id != actor.company_id or target.role != ROLE_COLLABORATOR):
            abort(403)
        if request.method == "POST":
            name = clean_text(request.form.get("name"), 180)
            email = clean_text(request.form.get("email"), 180).lower()
            duplicate = User.query.filter(User.email == email, User.id != target.id).first()
            new_role = target.role
            new_company_id = target.company_id
            if actor.role == ROLE_MASTER:
                new_role = clean_text(request.form.get("role"), 40)
                new_company_id = safe_int(request.form.get("company_id"))
                if new_role not in (ROLE_ADMIN, ROLE_COLLABORATOR):
                    abort(400)
                selected_company = db.session.get(Company, new_company_id) if new_company_id else None
                if not selected_company or not selected_company.active:
                    flash("Selecione uma empresa ativa.", "warning")
                    return redirect(url_for("edit_team_user", user_id=target.id))
            if not name or "@" not in email or duplicate:
                flash("Confira nome e e-mail; o e-mail precisa ser único.", "warning")
            else:
                target.name, target.email = name, email
                target.role, target.company_id = new_role, new_company_id
                audit("USUARIO_EDITADO", email + " / " + new_role, company_id=new_company_id, user_id=actor.id)
                db.session.commit()
                flash("Cadastro e permissões do usuário atualizados.", "success")
                return redirect(url_for("users"))
        role_field = ""
        company_field = ""
        if actor.role == ROLE_MASTER:
            role_field = "<label>Perfil</label><select name='role'><option value='COMPANY_ADMIN' {}>Administrador da empresa</option><option value='COLLABORATOR' {}>Colaborador</option></select>".format(
                "selected" if target.role == ROLE_ADMIN else "",
                "selected" if target.role == ROLE_COLLABORATOR else ""
            )
            company_options = "".join(
                "<option value='{}' {}>{}</option>".format(
                    company.id, "selected" if company.id == target.company_id else "",
                    __import__("html").escape(company.trade_name or company.name)
                ) for company in Company.query.filter_by(active=True).order_by(Company.name).all()
            )
            company_field = "<label>Empresa vinculada</label><select name='company_id' required>{}</select>".format(company_options)
        return page("Editar usuário", """
          <div class="panel"><form method="post">{}<label>Nome</label><input name="name" value="{}" required>
          <label>E-mail</label><input type="email" name="email" value="{}" required>{}{}
          <button class="btn btn-primary">Salvar alterações</button></form></div>
        """.format(csrf_field(), __import__("html").escape(target.name,quote=True), __import__("html").escape(target.email,quote=True), role_field, company_field), actor)

    # Complementa a navegação sem remover as rotas existentes.
    @app.route("/minha-carteira")
    @login_required
    @roles_required(ROLE_COLLABORATOR)
    def collaborator_my_leads():
        return redirect(url_for("leads"))

    @app.route("/meu-funil")
    @login_required
    @roles_required(ROLE_COLLABORATOR)
    def collaborator_funnel():
        return redirect(url_for("dashboard") + "#meu-funil")

    @app.route("/funil-da-empresa")
    @login_required
    @roles_required(ROLE_ADMIN)
    def company_funnel():
        return redirect(url_for("dashboard") + "#funil-empresa")

    def add_team_navigation(user):
        # Navegação agrupada por assunto; a Central de Ajuda fica sempre no final.
        if user.role == ROLE_COLLABORATOR:
            return [
                ("Painel", "dashboard"),
                ("Minha carteira de leads", "collaborator_my_leads"),
                ("Leads disponíveis", "available_leads"),
                ("Agenda de retornos", "followup_agenda"),
                ("Calculadora", "basic_calculator"),
                ("Calculadora de redução de juros", "interest_calculator"),
                ("Meu controle de ponto", "collaborator_time_clock"),
                ("Central de Ajuda", "help_center"),
            ]
        if user.role == ROLE_ADMIN:
            return [
                ("Painel", "dashboard"),
                ("LEADS E ATENDIMENTO", "__section__"),
                ("Leads", "leads"),
                ("Distribuir leads", "company_distribute_leads"),
                ("Funil da empresa", "company_funnel"),
                ("Agenda de retornos", "followup_agenda"),
                ("CAMPANHAS", "__section__"),
                ("Campanhas", "campaigns"),
                ("EQUIPE", "__section__"),
                ("Equipe", "users"),
                ("Controle de ponto", "team_attendance"),
                ("Vendas da equipe", "team_sales"),
                ("CONTRATOS E FINANCEIRO", "__section__"),
                ("Contratos", "contracts"),
                ("Cobranças dos clientes", "customer_charges"),
                ("Financeiro", "finance"),
                ("Planos da plataforma", "pricing_plans"),
                ("FERRAMENTAS", "__section__"),
                ("Calculadora", "basic_calculator"),
                ("Calculadora de redução de juros", "interest_calculator"),
                ("Central de Ajuda", "help_center"),
            ]
        if user.role == ROLE_MASTER:
            return [
                ("Painel", "dashboard"),
                ("LEADS E DISTRIBUIÇÃO", "__section__"),
                ("Leads", "leads"),
                ("Distribuição", "routing"),
                ("Agenda de retornos", "followup_agenda"),
                ("CAMPANHAS E CAPTAÇÃO", "__section__"),
                ("Campanhas", "campaigns"),
                ("Captação automática", "master_lead_automation"),
                ("Captação por intenção", "master_intent_capture"),
                ("Integrações", "integrations"),
                ("EMPRESAS E USUÁRIOS", "__section__"),
                ("Empresas", "companies"),
                ("Usuários", "users"),
                ("CONTRATOS E FINANCEIRO", "__section__"),
                ("Contratos", "contracts"),
                ("Financeiro", "finance"),
                ("Planos da plataforma", "pricing_plans"),
                ("Editar planos", "manage_pricing_plans"),
                ("GESTÃO E CONTROLE", "__section__"),
                ("Controle de ponto", "team_attendance"),
                ("Vendas da equipe", "team_sales"),
                ("Auditoria", "audit_page"),
                ("Dados da Vértika", "master_vertika_profile"),
                ("FERRAMENTAS", "__section__"),
                ("Calculadora", "basic_calculator"),
                ("Calculadora de redução de juros", "interest_calculator"),
                ("Central de Ajuda", "help_center"),
            ]
        base = [item for item in navigation_items_original(user)
                if item[1] not in ("global_search", "help_center")]
        return base + [("Central de Ajuda", "help_center")]

    # Preserva e amplia o menu original, sem remover os itens existentes.
    navigation_items_original = navigation_items
    navigation_items.__globals__["navigation_items"] = add_team_navigation

    original_dashboard = app.view_functions["dashboard"]
    def dashboard_with_team_data(*args, **kwargs):
        result = original_dashboard(*args, **kwargs)
        actor = current_user()
        if not actor or actor.role not in (ROLE_ADMIN, ROLE_COLLABORATOR):
            return result
        html = str(result)
        stages = ("Novo", "Em contato", "Qualificado", "Proposta", "Convertido", "Perdido")
        styles = """
        <style>
        .vh-overview{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:16px;margin:18px 0 24px}
        .vh-card{background:linear-gradient(145deg,#17243b,#223654);border:1px solid rgba(130,160,205,.22);border-radius:16px;padding:22px;min-height:126px;box-shadow:0 8px 24px rgba(0,0,0,.12);color:#fff}
        .vh-card .vh-label{font-size:13px;opacity:.82;margin-bottom:12px}
        .vh-card .vh-number{font-size:34px;line-height:1.1;font-weight:800;letter-spacing:-1px}
        .vh-card .vh-note{font-size:12px;opacity:.72;margin-top:9px}
        .vh-actions{display:grid;grid-template-columns:repeat(auto-fit,minmax(225px,1fr));gap:16px;margin:20px 0 26px}
        .vh-action{display:flex;flex-direction:column;justify-content:center;gap:8px;text-decoration:none!important;border:1px solid #dce5ef;border-radius:15px;padding:20px;background:#fff;min-height:112px;color:#17263a;box-shadow:0 5px 18px rgba(10,30,55,.06);transition:transform .15s ease,box-shadow .15s ease}
        .vh-action:hover{transform:translateY(-2px);box-shadow:0 9px 22px rgba(10,30,55,.10)}
        .vh-action strong{font-size:15px;color:#173b61}.vh-action span{font-size:13px;color:#718096;line-height:1.45}
        .vh-section{margin-top:24px;scroll-margin-top:20px}
        .vh-funnel{display:grid;gap:12px;margin-top:18px}
        .vh-stage{display:grid;grid-template-columns:125px minmax(80px,1fr) 42px;gap:12px;align-items:center;text-decoration:none!important;padding:8px 10px;border-radius:10px}
        .vh-stage:hover,.vh-action:hover{background:rgba(50,110,220,.13)}
        .vh-track{height:15px;border-radius:20px;background:rgba(120,140,170,.22);overflow:hidden}
        .vh-fill{height:100%;border-radius:20px;background:linear-gradient(90deg,#3978ed,#27b99a)}
        .vh-stage b{text-align:right;font-size:15px}
        @media(max-width:600px){.vh-card{padding:18px;min-height:108px}.vh-card .vh-number{font-size:30px}.vh-stage{grid-template-columns:95px minmax(50px,1fr) 30px;gap:7px;padding:7px 2px}}
        </style>
        """
        if actor.role == ROLE_ADMIN:
            staff = User.query.filter_by(company_id=actor.company_id, role=ROLE_COLLABORATOR, active=True).order_by(User.name.asc()).all()
            now = utc_now()
            total = Lead.query.filter_by(company_id=actor.company_id).count()
            unassigned = Lead.query.filter_by(company_id=actor.company_id, assigned_user_id=None).count()
            rows = "".join("<tr><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                __import__("html").escape(person.name),
                ("<span style='color:#138a52;font-weight:700'>Online</span>" if person.last_seen and (now-person.last_seen).total_seconds()<=180 else "Offline"),
                local_datetime(person.last_seen).strftime("%d/%m/%Y %H:%M") if person.last_seen else "Nunca acessou"
            ) for person in staff)
            counts = {
                stage: Lead.query.filter_by(company_id=actor.company_id, status=stage).count()
                for stage in stages
            }
            funnel = "".join(
                "<a class='vh-stage' href='{}'><span>{}</span><span class='vh-track'><span class='vh-fill' style='display:block;width:{}%'></span></span><b>{}</b></a>".format(
                    url_for("leads", status=stage), stage,
                    round(counts[stage] * 100 / max(counts.values())) if max(counts.values()) else 0,
                    counts[stage]
                ) for stage in stages
            )
            extra = styles + """
            <section class="vh-overview" aria-label="Resumo da empresa">
              <div class="vh-card"><div class="vh-label">Leads da empresa</div><div class="vh-number">{}</div><div class="vh-note">Total na carteira da empresa</div></div>
              <div class="vh-card"><div class="vh-label">Aguardando distribuição</div><div class="vh-number">{}</div><div class="vh-note">Leads sem colaborador responsável</div></div>
              <div class="vh-card"><div class="vh-label">Colaboradores ativos</div><div class="vh-number">{}</div><div class="vh-note">Equipe vinculada à empresa</div></div>
              <div class="vh-card"><div class="vh-label">Convertidos</div><div class="vh-number">{}</div><div class="vh-note">Vendas registradas no funil</div></div>
            </section>
            <section class="vh-actions" aria-label="Ações principais">
              <a class="vh-action" href="{}"><strong>＋ Distribuir leads</strong><span>Escolha quem vai atender cada oportunidade</span></a>
              <a class="vh-action" href="{}"><strong>◉ Gerenciar equipe</strong><span>Consulte e administre seus colaboradores</span></a>
              <a class="vh-action" href="{}"><strong>◷ Controle de ponto</strong><span>Veja a jornada e configure o almoço</span></a>
              <a class="vh-action" href="{}"><strong>▤ Vendas da equipe</strong><span>Acompanhe os resultados dos colaboradores</span></a>
              <a class="vh-action" href="{}"><strong>◉ Acessos e tempo logado</strong><span>Veja quem está online e a duração estimada da sessão</span></a>
              <a class="vh-action" href="{}"><strong>◈ Indicadores e gráficos</strong><span>Analise pizza, funil e etapas comerciais</span></a>
              <a class="vh-action" href="{}"><strong>✧ Segundo cérebro</strong><span>Consulte e compartilhe orientações da equipe</span></a>
              <a class="vh-action" href="{}"><strong>↗ Marketing e tráfego</strong><span>Acompanhe campanhas e resultados</span></a>
            </section>
            <section class="panel vh-section" id="funil-empresa"><h3>Funil comercial da empresa</h3><p>Selecione uma etapa para abrir os leads correspondentes.</p><div class="vh-funnel">{}</div></section>
            <section class="panel vh-section"><h3>Equipe em tempo real</h3><p>Presença atualizada automaticamente a cada 20 segundos.</p>
              <div class="table-wrap"><table><thead><tr><th>Colaborador</th><th>Status</th><th>Visto por último</th></tr></thead><tbody id="team-presence-body">{}</tbody></table></div>
            </section>
            <script>
            (function(){{async function refreshTeam(){{try{{const response=await fetch("{}");if(!response.ok)return;const data=await response.json();const body=document.getElementById("team-presence-body");if(!body)return;body.replaceChildren();for(const person of data.team||[]){{const row=document.createElement("tr");for(const value of [person.name,person.online?"Online":"Offline",person.last_seen||"Nunca acessou"]){{const cell=document.createElement("td");cell.textContent=value;row.appendChild(cell);}}body.appendChild(row);}}}}catch(error){{}}}}refreshTeam();setInterval(refreshTeam,20000);}})();
            </script>
            """.format(total, unassigned, len(staff), counts["Convertido"],
                url_for("company_distribute_leads"),url_for("users"),url_for("team_attendance"),url_for("team_sales"),
                url_for("team_access_monitor"),url_for("indicators"),url_for("second_brain"),url_for("marketing_dashboard"),
                funnel,rows or "<tr><td colspan='3'>Nenhum colaborador cadastrado.</td></tr>",url_for("team_presence_api"))
        else:
            counts = {
                stage: Lead.query.filter_by(company_id=actor.company_id, assigned_user_id=actor.id, status=stage).count()
                for stage in stages
            }
            total = sum(counts.values())
            converted = counts["Convertido"]
            open_count = total - converted - counts["Perdido"]
            mine = Lead.query.filter_by(company_id=actor.company_id, assigned_user_id=actor.id).order_by(Lead.updated_at.desc()).limit(8).all()
            mine_rows = "".join(
                "<tr><td><a href='{}'>{}</a></td><td>{}</td><td>{}</td></tr>".format(
                    url_for("lead_detail", lead_id=lead.id), __import__("html").escape(lead.name),
                    __import__("html").escape(lead.status or "Novo"),
                    local_datetime(lead.updated_at).strftime("%d/%m/%Y %H:%M") if lead.updated_at else "-"
                ) for lead in mine
            )
            maximum = max(counts.values()) if any(counts.values()) else 1
            funnel = "".join(
                "<a class='vh-stage' href='{}'><span>{}</span><span class='vh-track'><span class='vh-fill' style='display:block;width:{}%'></span></span><b>{}</b></a>".format(
                    url_for("leads", status=stage), stage,
                    round(counts[stage] * 100 / maximum) if counts[stage] else 0, counts[stage]
                ) for stage in stages
            )
            extra = styles + """
            <section class="vh-overview" aria-label="Meu resumo">
              <div class="vh-card"><div class="vh-label">Minha carteira</div><div class="vh-number">{}</div><div class="vh-note">Leads atribuídos a você</div></div>
              <div class="vh-card"><div class="vh-label">Em andamento</div><div class="vh-number">{}</div><div class="vh-note">Oportunidades em atendimento</div></div>
              <div class="vh-card"><div class="vh-label">Convertidos</div><div class="vh-number">{}</div><div class="vh-note">Vendas registradas</div></div>
              <div class="vh-card"><div class="vh-label">Perdidos</div><div class="vh-number">{}</div><div class="vh-note">Oportunidades encerradas</div></div>
            </section>
            <section class="vh-actions" aria-label="Atalhos do colaborador">
              <a class="vh-action" href="{}"><strong>▤ Minha carteira de leads</strong><span>Consulte e atualize seus atendimentos</span></a>
              <a class="vh-action" href="{}"><strong>＋ Leads disponíveis</strong><span>Assuma novas oportunidades liberadas pela empresa</span></a>
              <a class="vh-action" href="{}"><strong>◷ Meu controle de ponto</strong><span>Registre entrada, início e retorno do almoço e saída</span></a>
              <a class="vh-action" href="{}"><strong>◈ Indicadores e gráficos</strong><span>Veja seu funil e a distribuição da carteira</span></a>
              <a class="vh-action" href="{}"><strong>✧ Segundo cérebro</strong><span>Consulte orientações e registre aprendizados</span></a>
              <a class="vh-action" href="{}"><strong>◷ Agenda de retornos</strong><span>Organize seus próximos contatos</span></a>
            </section>
            <section class="panel vh-section" id="meu-funil"><h3>Meu funil de vendas</h3><p>Clique em uma etapa para filtrar os leads da sua carteira.</p><div class="vh-funnel">{}</div></section>
            <section class="panel vh-section" id="meus-leads"><h3>Leads atualizados recentemente</h3><div class="table-wrap"><table><thead><tr><th>Lead</th><th>Etapa</th><th>Última atualização</th></tr></thead><tbody>{}</tbody></table></div><p><a class="btn btn-primary" href="{}">Abrir minha carteira completa</a></p></section>
            """.format(total,open_count,converted,counts["Perdido"],
                url_for("leads"),url_for("available_leads"),url_for("collaborator_time_clock"),
                url_for("indicators"),url_for("second_brain"),url_for("followup_agenda"),
                funnel,mine_rows or "<tr><td colspan='3'>Você ainda não tem leads atribuídos.</td></tr>",url_for("leads"))
        return html.replace("</main>", extra + "</main>", 1)
    app.view_functions["dashboard"] = dashboard_with_team_data

    # Insere registro rápido de ligação/WhatsApp e venda no detalhe do lead.
    original_lead_detail = app.view_functions["lead_detail"]
    def lead_detail_with_crm_actions(lead_id, *args, **kwargs):
        original_result = original_lead_detail(lead_id, *args, **kwargs)
        if request.method != "GET":
            return original_result
        result = str(original_result)
        actor = current_user()
        if not actor:
            return result
        if actor.role == ROLE_MASTER:
            lead = db.session.get(Lead, lead_id)
            if lead:
                distribution = "<div class='panel'><h3>Distribuição do lead</h3><p>Empresa vinculada: {}</p><a class='btn btn-primary' href='{}'>Distribuir / transferir para empresa</a></div>".format(
                    __import__("html").escape(str(lead.company_id or "Ainda não distribuído")),
                    url_for("distribute_global_lead", lead_id=lead.id)
                )
                return result.replace("</main>", distribution + "</main>", 1)
            return result
        if actor.role not in (ROLE_ADMIN, ROLE_COLLABORATOR):
            return result
        lead = db.session.get(Lead, lead_id)
        if not lead or (actor.role == ROLE_ADMIN and lead.company_id != actor.company_id):
            return result
        if actor.role == ROLE_COLLABORATOR and (lead.company_id != actor.company_id or lead.assigned_user_id != actor.id):
            return result
        phone_digits = normalize_phone(lead.phone or "")
        phone_international = ("55" + phone_digits) if len(phone_digits) in (10, 11) else phone_digits
        actions = """
        <div class="panel"><h3>Registrar contato realizado</h3>
          <div style="display:flex;gap:10px;flex-wrap:wrap">
            <a class="btn btn-primary" href="tel:+{}">Ligar agora</a>
            <a class="btn btn-light" href="https://wa.me/{}" target="_blank" rel="noopener">Abrir WhatsApp</a>
          </div>
          <form method="post" action="{}">{}
            <input type="hidden" name="channel" value="Telefone">
            <label>Resultado da ligação</label><select name="result"><option>Atendeu</option><option>Não atendeu</option><option>Ocupado</option><option>Retorno agendado</option><option>Sem interesse</option></select>
            <label>Observações</label><textarea name="notes"></textarea><button class="btn btn-light">Salvar ligação</button>
          </form>
          <form method="post" action="{}">{}
            <input type="hidden" name="channel" value="WhatsApp">
            <label>Resultado do WhatsApp</label><select name="result"><option>Mensagem enviada</option><option>Respondeu</option><option>Sem resposta</option></select>
            <label>Observações</label><textarea name="notes"></textarea><button class="btn btn-light">Salvar contato WhatsApp</button>
          </form>
          {}
        </div>
        """.format(
            phone_international, phone_international,
            url_for("quick_contact_log",lead_id=lead.id),csrf_field(),
            url_for("quick_contact_log",lead_id=lead.id),csrf_field(),
            ("""
            <form method="post" action="{}">{}
              <h4>Registrar venda</h4><label>Valor vendido (R$)</label><input name="amount" inputmode="decimal" required>
              <label>Observações</label><textarea name="notes"></textarea><button class="btn btn-primary">Registrar venda no CRM</button>
            </form>
            """.format(url_for("register_lead_sale",lead_id=lead.id),csrf_field()) if actor.role==ROLE_COLLABORATOR else "")
        )
        return result.replace("</main>", actions + "</main>", 1)
    app.view_functions["lead_detail"] = lead_detail_with_crm_actions


    @app.route("/captura-empresarial", methods=["POST"])
    def public_business_capture():
        name = clean_text(request.form.get("name"), 180)
        business = clean_text(request.form.get("business_name"), 180)
        phone = normalize_phone(request.form.get("phone"))
        email = clean_text(request.form.get("email"), 180).lower()
        segment = clean_text(request.form.get("segment"), 120)
        city = clean_text(request.form.get("city"), 120)
        state = clean_text(request.form.get("state"), 80)
        need = clean_text(request.form.get("need"), 3000)
        consent = request.form.get("consent_contact") == "yes"
        share = request.form.get("consent_share") == "yes"
        if not name or len(phone) < 10 or not segment or not consent:
            flash("Preencha nome, WhatsApp, segmento e autorização de contato.", "warning")
            return redirect(url_for("landing") + "#prospeccao-empresarial")
        email_already_used = Lead.query.filter_by(email=email).first() if email else None
        lead = Lead(
            company_id=None, name=name, phone=phone,
            email=(email if email and not email_already_used else None),
            modality=segment, vertical=segment, city=city or None,
            state=state or None, status="Novo",
            source="Formulário de prospecção empresarial",
            notes="Empresa: " + business + ("\nNecessidade: " + need if need else ""),
            qualification_data=__import__("json").dumps({
                "business_name": business, "segment": segment, "need": need,
                "email_informado": email
            }, ensure_ascii=False),
            consent_contact=True, consent_share=share,
            consent_text=("Autorizo contato sobre esta solicitação." + (" Autorizo também o compartilhamento dos dados com parceiros envolvidos nesta solicitação." if share else "")),
            consent_at=utc_now(), created_at=utc_now(), updated_at=utc_now()
        )
        db.session.add(lead)
        audit("PROSPECCAO_EMPRESARIAL_RECEBIDA", "Segmento: " + segment, user_id=None)
        db.session.commit()
        flash("Interesse empresarial recebido. Nossa equipe poderá entrar em contato.", "success")
        return redirect(url_for("landing") + "#prospeccao-empresarial")

    original_landing = app.view_functions["landing"]
    def landing_with_business_form(*args, **kwargs):
        result = str(original_landing(*args, **kwargs))
        form = """
        <section class="public-section" id="prospeccao-empresarial">
          <div class="panel">
            <h2>Formulário de prospecção empresarial — outros nichos</h2>
            <p class="muted">Captação multissetorial de oportunidades para diferentes segmentos e campanhas. Este formulário é separado do formulário exclusivo de juros e financiamentos.</p>
            <form method="post" action="{}">
              {}
              <div class="grid">
                <div><label>Nome do contato *</label><input name="name" maxlength="180" required></div>
                <div><label>Empresa (quando aplicável)</label><input name="business_name" maxlength="180"></div>
              </div>
              <div class="grid">
                <div><label>WhatsApp com DDD *</label><input name="phone" maxlength="30" required placeholder="(11) 99999-9999"></div>
                <div><label>E-mail</label><input name="email" type="email" maxlength="180"></div>
              </div>
              <label>Segmento / nicho de interesse *</label>
              <select name="segment" required>
                <option value="">Selecione o segmento</option>
                <option data-placeholder="Qual produto ou categoria procura?">Comércio e varejo</option><option data-placeholder="Qual tipo de refeição, evento ou serviço procura?">Alimentação e restaurantes</option>
                <option data-placeholder="Qual procedimento ou serviço de beleza procura?">Beleza e estética</option><option data-placeholder="Qual especialidade ou atendimento procura?">Saúde e clínicas</option>
                <option data-placeholder="Qual curso, aula ou formação procura?">Educação</option><option data-placeholder="Busca compra, venda, locação ou avaliação de imóvel?">Imobiliário</option>
                <option data-placeholder="Qual veículo, manutenção ou serviço automotivo procura?">Automotivo e oficinas</option><option data-placeholder="Qual produto ou atendimento para seu pet procura?">Pet shops e veterinária</option>
                <option data-placeholder="Qual atividade, modalidade ou plano procura?">Academias e esportes</option><option data-placeholder="Qual serviço profissional ou especialidade procura?">Serviços profissionais</option>
                <option data-placeholder="Qual sistema, automação ou solução procura?">Tecnologia</option><option data-placeholder="Descreva o produto ou serviço de interesse.">Outro segmento</option>
              </select>
              <div class="grid">
                <div><label>Cidade</label><input name="city" maxlength="120"></div>
                <div><label>Estado</label><input name="state" maxlength="80"></div>
              </div>
              <label>Produto, serviço ou necessidade de interesse</label><textarea id="business-need" name="need" maxlength="3000" rows="4" placeholder="Selecione um segmento para orientar sua resposta."></textarea>
              <script>document.querySelector("#prospeccao-empresarial select[name=segment]").addEventListener("change",function(){{const o=this.options[this.selectedIndex];document.getElementById("business-need").placeholder=o.getAttribute("data-placeholder")||"Descreva o produto ou serviço de interesse.";}});</script>
              <label class="consent"><input type="checkbox" name="consent_contact" value="yes" required> Autorizo o contato da equipe para tratar desta solicitação.</label>
              <label class="consent"><input type="checkbox" name="consent_share" value="yes"> Autorizo o compartilhamento dos meus dados com parceiros envolvidos nesta solicitação.</label>
              <button class="btn btn-primary">Enviar interesse empresarial</button>
            </form>
          </div>
        </section>
        """.format(url_for("public_business_capture"), csrf_field())
        return result.replace("</body>", form + "</body>", 1)
    app.view_functions["landing"] = landing_with_business_form

    original_finance = app.view_functions["finance"]
    def finance_without_admin_platform_billing(*args, **kwargs):
        result = str(original_finance(*args, **kwargs))
        actor = current_user()
        if actor and actor.role == ROLE_ADMIN:
            result = result.replace(url_for("create_invoice"), url_for("customer_charges"))
            result = result.replace(">Nova cobrança</a>", ">Cobranças dos clientes</a>")
        return result
    app.view_functions["finance"] = finance_without_admin_platform_billing

    return {
        "AttendancePunch": AttendancePunch,
        "CompanyTeamPolicy": CompanyTeamPolicy,
        "LeadSale": LeadSale,
        "CustomerCharge": CustomerCharge
    }
