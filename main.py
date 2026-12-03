
# ============================================================
# VÉRTIKA LEAD HUNTER
# PARTE 1/4 — ESTRUTURA, BANCO, MODELOS E SEGURANÇA
# ============================================================

import os
import io
import csv
import secrets
import smtplib
from datetime import datetime, date, timezone, timedelta
from functools import wraps
from email.message import EmailMessage

from flask import (
    Flask, request, redirect, url_for, session,
    flash, Response, send_file, abort
)
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect, generate_csrf
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from sqlalchemy import func
from openpyxl import Workbook, load_workbook
from markupsafe import escape


# ------------------------------------------------------------
# CONFIGURAÇÕES GERAIS
# ------------------------------------------------------------

APP_NAME = "Vértika Lead Hunter"
BRAND_NAME = "Vértika Inteligência & Tecnologia"
BRAND_WHATSAPP = os.getenv(
    "VERTIKA_WHATSAPP",
    "+55 11 94894-4355"
)

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "sqlite:///lead_hunter_local.db"
)

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgres://",
        "postgresql://",
        1
    )

app = Flask(__name__)

app.config["SECRET_KEY"] = os.getenv(
    "SECRET_KEY",
    "CHAVE_TEMPORARIA_TROCAR_ANTES_DE_PUBLICAR"
)

app.config["SQLALCHEMY_DATABASE_URI"] = DATABASE_URL
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = (
    os.getenv("COOKIE_SECURE", "true").lower() == "true"
)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024

db = SQLAlchemy(app)
csrf = CSRFProtect(app)


# ------------------------------------------------------------
# CONSTANTES
# ------------------------------------------------------------

ROLE_MASTER = "MASTER"
ROLE_ADMIN = "COMPANY_ADMIN"
ROLE_COLLABORATOR = "COLLABORATOR"

ROLES = [
    ROLE_MASTER,
    ROLE_ADMIN,
    ROLE_COLLABORATOR
]

LEAD_STATUSES = [
    "Novo",
    "Em contato",
    "Qualificado",
    "Proposta",
    "Convertido",
    "Perdido"
]

MODALITIES = [
    "Veículo",
    "Imóvel",
    "Empréstimo pessoal",
    "Consignado",
    "Empresarial",
    "Outro"
]


def utc_now():
    return datetime.now(timezone.utc)


def format_money(value):
    value = float(value or 0)
    return (
        "R$ "
        + f"{value:,.2f}".replace(",", "X")
        .replace(".", ",")
        .replace("X", ".")
    )


def clean_text(value, limit=2000):
    return str(value or "").strip()[:limit]


# ------------------------------------------------------------
# MODELO: EMPRESAS CONTRATANTES
# ------------------------------------------------------------

class Company(db.Model):

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    name = db.Column(
        db.String(160),
        nullable=False
    )

    document = db.Column(
        db.String(40)
    )

    contact_name = db.Column(
        db.String(120)
    )

    email = db.Column(
        db.String(160)
    )

    phone = db.Column(
        db.String(40)
    )

    status = db.Column(
        db.String(30),
        default="Ativa",
        nullable=False
    )

    plan = db.Column(
        db.String(40),
        default="A definir"
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )


# ------------------------------------------------------------
# MODELO: USUÁRIOS E PERMISSÕES
# ------------------------------------------------------------

class User(db.Model):

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=True,
        index=True
    )

    name = db.Column(
        db.String(120),
        nullable=False
    )

    email = db.Column(
        db.String(160),
        unique=True,
        nullable=False,
        index=True
    )

    password_hash = db.Column(
        db.String(255),
        nullable=False
    )

    role = db.Column(
        db.String(30),
        nullable=False,
        default=ROLE_COLLABORATOR
    )

    active = db.Column(
        db.Boolean,
        default=True,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )


# ------------------------------------------------------------
# MODELO: LEADS
# ------------------------------------------------------------

class Lead(db.Model):

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=True,
        index=True
    )

    assigned_user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=True,
        index=True
    )

    name = db.Column(
        db.String(120),
        nullable=False
    )

    phone = db.Column(
        db.String(40),
        nullable=False,
        index=True
    )

    email = db.Column(
        db.String(160)
    )

    state = db.Column(
        db.String(80)
    )

    modality = db.Column(
        db.String(80)
    )

    interest = db.Column(
        db.Text
    )

    status = db.Column(
        db.String(30),
        default="Novo",
        nullable=False
    )

    consent_contact = db.Column(
        db.Boolean,
        default=False,
        nullable=False
    )

    consent_share = db.Column(
        db.Boolean,
        default=False,
        nullable=False
    )

    consent_at = db.Column(
        db.DateTime(timezone=True)
    )

    source = db.Column(
        db.String(80),
        default="Formulário público"
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )


# ------------------------------------------------------------
# MODELO: CONTRATOS
# ------------------------------------------------------------

class Contract(db.Model):

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False,
        index=True
    )

    title = db.Column(
        db.String(160),
        nullable=False
    )

    value = db.Column(
        db.Float,
        default=0
    )

    start_date = db.Column(
        db.Date
    )

    end_date = db.Column(
        db.Date
    )

    status = db.Column(
        db.String(30),
        default="Ativo"
    )

    notes = db.Column(
        db.Text
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )


# ------------------------------------------------------------
# MODELO: FINANCEIRO E COBRANÇAS
# ------------------------------------------------------------

class Invoice(db.Model):

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("company.id"),
        nullable=False,
        index=True
    )

    description = db.Column(
        db.String(180),
        nullable=False
    )

    amount = db.Column(
        db.Float,
        nullable=False,
        default=0
    )

    due_date = db.Column(
        db.Date,
        nullable=False
    )

    paid_at = db.Column(
        db.DateTime(timezone=True)
    )

    status = db.Column(
        db.String(30),
        default="Pendente"
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )


# ------------------------------------------------------------
# MODELO: AUDITORIA
# ------------------------------------------------------------

class Audit(db.Model):

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=True
    )

    company_id = db.Column(
        db.Integer,
        nullable=True
    )

    action = db.Column(
        db.String(180),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )


# ------------------------------------------------------------
# USUÁRIO ATUAL
# ------------------------------------------------------------

def current_user():

    user_id = session.get("uid")

    if not user_id:
        return None

    return db.session.get(User, user_id)


# ------------------------------------------------------------
# REGISTRO DE AUDITORIA
# ------------------------------------------------------------

def audit(action, company_id=None):

    user = current_user()

    event = Audit(
        user_id=user.id if user else None,
        company_id=(
            company_id
            if company_id is not None
            else (user.company_id if user else None)
        ),
        action=clean_text(action, 180)
    )

    db.session.add(event)
    db.session.commit()


# ------------------------------------------------------------
# PROTEÇÃO DE LOGIN
# ------------------------------------------------------------

def login_required(function):

    @wraps(function)
    def wrapper(*args, **kwargs):

        user = current_user()

        if not user or not user.active:
            session.clear()
            return redirect(url_for("login"))

        return function(*args, **kwargs)

    return wrapper


# ------------------------------------------------------------
# CONTROLE DE PERFIS
# ------------------------------------------------------------

def roles_required(*allowed_roles):

    def decorator(function):

        @wraps(function)
        def wrapper(*args, **kwargs):

            user = current_user()

            if not user:
                return redirect(url_for("login"))

            if user.role not in allowed_roles:
                abort(403)

            return function(*args, **kwargs)

        return wrapper

    return decorator


# ------------------------------------------------------------
# ISOLAMENTO DOS LEADS POR EMPRESA
# ------------------------------------------------------------

def visible_leads_query():

    user = current_user()

    query = Lead.query

    if not user:
        return query.filter(False)

    if user.role == ROLE_MASTER:
        return query

    if user.role == ROLE_ADMIN:
        return query.filter(
            Lead.company_id == user.company_id
        )

    return query.filter(
        Lead.company_id == user.company_id,
        Lead.assigned_user_id == user.id
    )


# ------------------------------------------------------------
# ESCAPE DE TEXTO PARA EXIBIÇÃO
# ------------------------------------------------------------

def safe_html(value):

    return str(escape(value or ""))


# ------------------------------------------------------------
# DATAS
# ------------------------------------------------------------

def parse_date(value):

    if not value:
        return None

    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        return None


# ------------------------------------------------------------
# TOKEN PARA RECUPERAÇÃO DE SENHA
# ------------------------------------------------------------

def password_serializer():

    return URLSafeTimedSerializer(
        app.config["SECRET_KEY"]
    )


# ------------------------------------------------------------
# INICIALIZAÇÃO DO MASTER
# ------------------------------------------------------------

def bootstrap_master():

    email = (
        os.getenv("MASTER_EMAIL")
        or os.getenv("ADMIN_USER")
    )

    password = (
        os.getenv("MASTER_PASSWORD")
        or os.getenv("ADMIN_PASSWORD")
    )

    if not email or not password:

        app.logger.warning(
            "Configure MASTER_EMAIL e MASTER_PASSWORD."
        )

        return

    email = email.strip().lower()

    existing = User.query.filter_by(
        email=email
    ).first()

    if existing:

        if existing.role != ROLE_MASTER:

            app.logger.warning(
                "O e-mail MASTER já existe com outro perfil. "
                "Nenhuma conta foi sobrescrita."
            )

        return

    master = User(
        name="Administrador Vértika",
        email=email,
        password_hash=generate_password_hash(password),
        role=ROLE_MASTER,
        active=True
    )

    db.session.add(master)
    db.session.commit()

    app.logger.info(
        "Acesso MASTER inicial criado."
    )


# FIM DA PARTE 1
# NÃO COLOQUE app.run AINDA.
# A PARTE 2 CONTINUA ABAIXO DESTE CÓDIGO.
# ============================================================
# VÉRTIKA LEAD HUNTER — PARTE 2/4
# Cole abaixo da PARTE 1
# ============================================================

import os
import secrets
from datetime import datetime, timedelta
from flask import request, redirect, url_for, session, flash
from sqlalchemy import func, or_
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from markupsafe import escape

# ------------------------------------------------------------
# CONFIGURAÇÃO DE E-MAIL
# ------------------------------------------------------------

def send_email(destinatario, assunto, mensagem):
    import smtplib
    from email.mime.text import MIMEText

    servidor = os.getenv("SMTP_SERVER")
    porta = int(os.getenv("SMTP_PORT", "587"))
    usuario = os.getenv("SMTP_USER")
    senha = os.getenv("SMTP_PASSWORD")
    remetente = os.getenv("SMTP_FROM", usuario or "")

    if not all([servidor, usuario, senha, remetente]):
        app.logger.warning(
            "SMTP não configurado. E-mail não enviado para %s",
            destinatario
        )
        return False

    try:
        email = MIMEText(mensagem, "plain", "utf-8")
        email["Subject"] = assunto
        email["From"] = remetente
        email["To"] = destinatario

        with smtplib.SMTP(servidor, porta, timeout=20) as smtp:
            smtp.starttls()
            smtp.login(usuario, senha)
            smtp.send_message(email)

        return True

    except Exception:
        app.logger.exception("Falha ao enviar e-mail")
        return False


# ------------------------------------------------------------
# FUNÇÕES DE APOIO
# ------------------------------------------------------------

def utc_now():
    return datetime.utcnow()


def format_money(valor):
    try:
        valor = float(valor or 0)
    except (ValueError, TypeError):
        valor = 0

    return (
        "R$ "
        + f"{valor:,.2f}".replace(",", "X")
        .replace(".", ",").replace("X", ".")
    )


def safe_html(valor):
    return str(escape(str(valor if valor is not None else "")))


def password_serializer():
    return URLSafeTimedSerializer(app.config["SECRET_KEY"])


def page(titulo, conteudo):
    usuario = current_user()

    nome = safe_html(usuario.name) if usuario else "Visitante"
    links = ""

    if usuario:
        links = """
        <a href="/painel">Painel</a>
        <a href="/leads">Leads</a>
        """

        if usuario.role == ROLE_MASTER:
            links += """
            <a href="/empresas">Empresas</a>
            <a href="/usuarios">Usuários</a>
            <a href="/auditoria">Auditoria</a>
            """

        links += """
        <a href="/contratos">Contratos</a>
        <a href="/financeiro">Financeiro</a>
        <a href="/sair">Sair</a>
        """

    mensagens = ""
    for categoria, mensagem in session.pop("_flashes", []):
        mensagens += (
            f'<div class="alert">{safe_html(mensagem)}</div>'
        )

    return f"""
    <!DOCTYPE html>
    <html lang="pt-br">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport"
            content="width=device-width, initial-scale=1">
      <title>{safe_html(titulo)} | Vértika Lead Hunter</title>
      <style>
        * {{ box-sizing: border-box; }}
        body {{
          margin: 0;
          background: #080d18;
          color: #f2f5fa;
          font-family: Arial, sans-serif;
        }}
        header {{
          background: #101a2d;
          padding: 18px;
          border-bottom: 1px solid #263957;
        }}
        header strong {{ color: #56b9ff; }}
        nav {{
          display: flex;
          flex-wrap: wrap;
          gap: 14px;
          margin-top: 14px;
        }}
        a {{ color: #72c6ff; text-decoration: none; }}
        a:hover {{ text-decoration: underline; }}
        main {{
          width: min(1200px, 94%);
          margin: 24px auto;
        }}
        .panel, .card {{
          background: #111c30;
          border: 1px solid #263957;
          border-radius: 13px;
          padding: 18px;
          margin-bottom: 16px;
        }}
        .grid {{
          display: grid;
          grid-template-columns: repeat(auto-fit,minmax(190px,1fr));
          gap: 14px;
        }}
        .metric {{
          font-size: 25px;
          font-weight: bold;
          color: #63c1ff;
          margin-top: 8px;
        }}
        input, select, textarea {{
          width: 100%;
          padding: 12px;
          margin: 7px 0 14px;
          background: #0a1323;
          border: 1px solid #354b6b;
          color: white;
          border-radius: 8px;
        }}
        button, .btn {{
          display: inline-block;
          padding: 11px 16px;
          background: #087fc4;
          color: white;
          border: 0;
          border-radius: 8px;
          cursor: pointer;
          margin: 4px 2px;
        }}
        button:hover, .btn:hover {{ background: #09669c; }}
        table {{
          width: 100%;
          border-collapse: collapse;
          min-width: 650px;
        }}
        th, td {{
          padding: 11px;
          border-bottom: 1px solid #293b55;
          text-align: left;
        }}
        th {{ color: #72c6ff; }}
        .table-wrap {{ overflow-x: auto; }}
        .alert {{
          padding: 12px;
          background: #263957;
          border-radius: 8px;
          margin-bottom: 12px;
        }}
        .muted {{ color: #aab8ca; }}
        .danger {{ color: #ff9292; }}
        @media(max-width:600px) {{
          header {{ padding: 14px; }}
          main {{ width: 96%; }}
          .panel, .card {{ padding: 13px; }}
        }}
      </style>
    </head>
    <body>
      <header>
        <strong>VÉRTIKA | LEAD HUNTER</strong>
        <div class="muted">Inteligência & Tecnologia</div>
        <nav>{links}</nav>
      </header>
      <main>
        <h2>{safe_html(titulo)}</h2>
        {mensagens}
        {conteudo}
      </main>
    </body>
    </html>
    """


# ------------------------------------------------------------
# PÁGINA PÚBLICA
# ------------------------------------------------------------

@app.route("/")
def home():
    conteudo = """
    <section class="panel">
      <h2>Encontre novas possibilidades para seus contratos.</h2>
      <p>
        Demonstre seu interesse em uma análise de contrato,
        financiamento, empréstimo ou possibilidade de negociação.
      </p>
      <p class="muted">
        O envio do formulário não garante redução de juros,
        aprovação de crédito ou resultado jurídico.
      </p>
      <a class="btn" href="/interesse">Quero demonstrar interesse</a>
      <a class="btn" href="/login">Acesso à plataforma</a>
    </section>
    """
    return page("Página inicial", conteudo)


# ------------------------------------------------------------
# FORMULÁRIO PÚBLICO DE INTERESSE
# ------------------------------------------------------------

@app.route("/interesse", methods=["GET", "POST"])
def interest():
    if request.method == "POST":
        nome = request.form.get("nome", "").strip()
        telefone = request.form.get("telefone", "").strip()
        email = request.form.get("email", "").strip().lower()
        modalidade = request.form.get("modalidade", "").strip()
        descricao = request.form.get("descricao", "").strip()

        consentimento = request.form.get("consent_contact") == "on"
        compartilhamento = request.form.get("consent_share") == "on"

        if not nome or not telefone or not consentimento:
            flash("Preencha nome, telefone e aceite o contato.")
            return redirect(url_for("interest"))

        if modalidade not in [
            "Veículo", "Imóvel", "Empréstimo pessoal",
            "Consignado", "Empresarial", "Outro"
        ]:
            modalidade = "Outro"

        existente = Lead.query.filter(
            Lead.phone == telefone
        ).first()

        if existente:
            flash("Já recebemos um cadastro com esse telefone.")
            return redirect(url_for("home"))

        lead = Lead(
            name=nome,
            phone=telefone,
            email=email,
            modality=modalidade,
            notes=descricao,
            status="Novo",
            source="Formulário público",
            consent_contact=True,
            consent_share=compartilhamento,
            company_id=None
        )

        db.session.add(lead)
        db.session.commit()

        audit("Novo lead recebido pelo formulário público")
        flash("Recebemos seu interesse. Obrigado!")
        return redirect(url_for("home"))

    conteudo = """
    <section class="panel">
      <form method="POST">
        <input type="hidden" name="csrf_token"
               value="{{ csrf_token }}">
        <label>Nome completo</label>
        <input name="nome" required maxlength="150">

        <label>Telefone / WhatsApp</label>
        <input name="telefone" required maxlength="30">

        <label>E-mail</label>
        <input name="email" type="email" maxlength="150">

        <label>Tipo de contrato</label>
        <select name="modalidade" required>
          <option value="">Selecione</option>
          <option>Veículo</option>
          <option>Imóvel</option>
          <option>Empréstimo pessoal</option>
          <option>Consignado</option>
          <option>Empresarial</option>
          <option>Outro</option>
        </select>

        <label>Conte um pouco sobre o que procura</label>
        <textarea name="descricao" rows="4"
                  maxlength="2000"></textarea>

        <label>
          <input type="checkbox" name="consent_contact"
                 required style="width:auto">
          Autorizo o contato sobre esta solicitação.
        </label>

        <label>
          <input type="checkbox" name="consent_share"
                 style="width:auto">
          Autorizo o compartilhamento dos meus dados com
          empresas parceiras, conforme a finalidade informada.
        </label>

        <button type="submit">Enviar interesse</button>
      </form>
    </section>
    """
    return page("Demonstrar interesse", conteudo.replace(
        "{{ csrf_token }}", generate_csrf()
    ))


# ------------------------------------------------------------
# LOGIN
# ------------------------------------------------------------

@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        senha = request.form.get("senha", "")

        usuario = User.query.filter(
            func.lower(User.email) == email,
            User.active == True
        ).first()

        if usuario and check_password_hash(usuario.password_hash, senha):
            session.clear()
            session["user_id"] = usuario.id
            usuario.last_login = utc_now()
            db.session.commit()
            audit("Login realizado")
            return redirect(url_for("dashboard"))

        flash("E-mail ou senha inválidos ou usuário inativo.")

    conteudo = """
    <section class="panel">
      <form method="POST">
        <input type="hidden" name="csrf_token"
               value="TOKEN">
        <label>E-mail</label>
        <input name="email" type="email" required
               autocomplete="username">
        <label>Senha</label>
        <div style="display:flex;gap:8px">
          <input id="senha" name="senha" type="password"
                 required autocomplete="current-password">
          <button type="button"
                  onclick="const s=document.getElementById('senha');
                  s.type=s.type==='password'?'text':'password'">
            ◉
          </button>
        </div>
        <button type="submit">Entrar</button>
      </form>
      <p><a href="/esqueci-senha">Esqueci minha senha</a></p>
    </section>
    """
    return page("Acesso à plataforma", conteudo.replace(
        "TOKEN", generate_csrf()
    ))


# ------------------------------------------------------------
# SAIR
# ------------------------------------------------------------

@app.route("/sair")
@login_required
def logout():
    session.clear()
    flash("Você saiu da plataforma.")
    return redirect(url_for("login"))


# ------------------------------------------------------------
# RECUPERAÇÃO DE SENHA
# ------------------------------------------------------------

@app.route("/esqueci-senha", methods=["GET", "POST"])
def forgot():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()

        usuario = User.query.filter(
            func.lower(User.email) == email,
            User.active == True
        ).first()

        # A mensagem é igual para evitar revelar se um e-mail existe.
        if usuario:
            token = password_serializer().dumps(
                usuario.email, salt="password-reset"
            )
            link = request.url_root.rstrip("/") + url_for(
                "reset_password", token=token
            )

            mensagem = (
                "Recebemos uma solicitação para redefinir sua senha.\n\n"
                f"Acesse este link em até 30 minutos:\n{link}\n\n"
                "Se você não solicitou, ignore esta mensagem."
            )

            send_email(
                usuario.email,
                "Redefinição de senha — Vértika Lead Hunter",
                mensagem
            )

        flash(
            "Se o e-mail estiver cadastrado, enviaremos "
            "as instruções de recuperação."
        )
        return redirect(url_for("login"))

    conteudo = """
    <section class="panel">
      <form method="POST">
        <input type="hidden" name="csrf_token" value="TOKEN">
        <label>Informe seu e-mail cadastrado</label>
        <input type="email" name="email" required>
        <button type="submit">Enviar instruções</button>
      </form>
    </section>
    """
    return page("Recuperar senha", conteudo.replace(
        "TOKEN", generate_csrf()
    ))


@app.route("/redefinir-senha/<token>", methods=["GET", "POST"])
def reset_password(token):
    try:
        email = password_serializer().loads(
            token,
            salt="password-reset",
            max_age=1800
        )
    except SignatureExpired:
        flash("Este link expirou. Solicite uma nova recuperação.")
        return redirect(url_for("forgot"))
    except BadSignature:
        flash("Link inválido.")
        return redirect(url_for("forgot"))

    usuario = User.query.filter(
        func.lower(User.email) == email.lower(),
        User.active == True
    ).first()

    if not usuario:
        flash("Usuário não encontrado ou inativo.")
        return redirect(url_for("forgot"))

    if request.method == "POST":
        senha = request.form.get("senha", "")
        confirmacao = request.form.get("confirmacao", "")

        if len(senha) < 10:
            flash("A senha precisa ter pelo menos 10 caracteres.")
        elif senha != confirmacao:
            flash("As senhas não conferem.")
        else:
            usuario.password_hash = generate_password_hash(senha)
            db.session.commit()
            audit("Senha redefinida por recuperação")
            flash("Senha alterada. Faça seu login.")
            return redirect(url_for("login"))

    conteudo = """
    <section class="panel">
      <form method="POST">
        <input type="hidden" name="csrf_token" value="TOKEN">
        <label>Nova senha (mínimo 10 caracteres)</label>
        <input type="password" name="senha" minlength="10" required>
        <label>Confirme a nova senha</label>
        <input type="password" name="confirmacao"
               minlength="10" required>
        <button type="submit">Salvar nova senha</button>
      </form>
    </section>
    """
    return page("Criar nova senha", conteudo.replace(
        "TOKEN", generate_csrf()
    ))


# ------------------------------------------------------------
# PAINEL PRINCIPAL
# ------------------------------------------------------------

@app.route("/painel")
@login_required
def dashboard():
    usuario = current_user()
    consulta = visible_leads_query()

    total = consulta.count()
    novos = consulta.filter_by(status="Novo").count()
    contato = consulta.filter_by(status="Em contato").count()
    convertidos = consulta.filter_by(status="Convertido").count()

    if usuario.role == ROLE_MASTER:
        empresas = Company.query.count()
        usuarios = User.query.filter_by(active=True).count()
    else:
        empresas = 1 if usuario.company_id else 0
        usuarios = User.query.filter_by(
            company_id=usuario.company_id,
            active=True
        ).count()

    conteudo = f"""
    <div class="grid">
      <div class="card">
        <div class="muted">Total de leads</div>
        <div class="metric">{total}</div>
      </div>
      <div class="card">
        <div class="muted">Novos</div>
        <div class="metric">{novos}</div>
      </div>
      <div class="card">
        <div class="muted">Em contato</div>
        <div class="metric">{contato}</div>
      </div>
      <div class="card">
        <div class="muted">Convertidos</div>
        <div class="metric">{convertidos}</div>
      </div>
      <div class="card">
        <div class="muted">Empresas</div>
        <div class="metric">{empresas}</div>
      </div>
      <div class="card">
        <div class="muted">Usuários ativos</div>
        <div class="metric">{usuarios}</div>
      </div>
    </div>
    <section class="panel">
      <h3>Visão geral</h3>
      <p>Os indicadores são calculados a partir dos registros
      disponíveis no banco de dados e respeitam as permissões
      do seu perfil.</p>
      <a class="btn" href="/leads">Acessar leads</a>
    </section>
    <script>
      setTimeout(() => location.reload(), 60000);
    </script>
    """

    return page("Painel executivo", conteudo)


# ============================================================
# FIM DA PARTE 2/4
# A PARTE 3 DEVE SER COLADA ABAIXO DESTE BLOCO.
# NÃO COLOQUE app.run AINDA.
# ============================================================
# ============================================================
# VÉRTIKA LEAD HUNTER — PARTE 3/4
# Cole abaixo da PARTE 2
# ============================================================

import csv
import io
from functools import wraps
from flask import send_file
from sqlalchemy import inspect as sqlalchemy_inspect


# ------------------------------------------------------------
# FUNÇÕES AUXILIARES DE COMPATIBILIDADE
# ------------------------------------------------------------

def lh_columns(model):
    """Retorna os campos existentes no modelo."""
    return {column.key for column in sqlalchemy_inspect(model).columns}


def lh_set(obj, possibilities, value):
    """Preenche o primeiro campo disponível no modelo."""
    for field in possibilities:
        if hasattr(obj, field):
            setattr(obj, field, value)
            return field
    return None


def lh_value(obj, possibilities, default=""):
    """Lê o primeiro campo existente."""
    for field in possibilities:
        if hasattr(obj, field):
            value = getattr(obj, field)
            if value is not None:
                return value
    return default


def lh_company_id():
    usuario = current_user()
    return usuario.company_id if usuario else None


def lh_is_master():
    usuario = current_user()
    return bool(usuario and usuario.role == ROLE_MASTER)


def lh_can_manage_users():
    usuario = current_user()
    return bool(
        usuario and usuario.role in [ROLE_MASTER, ROLE_ADMIN]
    )


def lh_check_company(company_id):
    """Impede acesso a registros de outra empresa."""
    if lh_is_master():
        return True

    return company_id == lh_company_id()


def lh_safe_filename(nome):
    nome = "".join(
        c for c in str(nome)
        if c.isalnum() or c in ("-", "_")
    )
    return nome[:60] or "exportacao"


def lh_csv_safe(value):
    """Evita execução de fórmulas ao abrir CSV em planilhas."""
    value = "" if value is None else str(value)

    if value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value

    return value


def lh_lead_assignment(lead):
    return lh_value(
        lead,
        ["assigned_user_id", "assigned_to", "user_id"],
        None
    )


def lh_set_lead_assignment(lead, user_id):
    return lh_set(
        lead,
        ["assigned_user_id", "assigned_to", "user_id"],
        user_id
    )


def lh_lead_company(lead):
    return lh_value(lead, ["company_id"], None)


def lh_user_options():
    usuario = current_user()

    if usuario.role == ROLE_MASTER:
        return User.query.filter_by(active=True).order_by(User.name).all()

    return User.query.filter_by(
        company_id=usuario.company_id,
        active=True
    ).order_by(User.name).all()


# ------------------------------------------------------------
# ACESSO NEGADO
# ------------------------------------------------------------

@app.errorhandler(403)
def lh_forbidden(error):
    return page(
        "Acesso não autorizado",
        '<section class="panel">'
        '<p>Você não tem permissão para acessar esta área.</p>'
        '<a class="btn" href="/painel">Voltar ao painel</a>'
        '</section>'
    ), 403


# ------------------------------------------------------------
# LISTA DE LEADS
# ------------------------------------------------------------

@app.route("/leads")
@login_required
def leads():
    consulta = visible_leads_query()

    busca = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip()
    modalidade = request.args.get("modalidade", "").strip()

    if busca:
        consulta = consulta.filter(
            or_(
                Lead.name.ilike(f"%{busca}%"),
                Lead.phone.ilike(f"%{busca}%"),
                Lead.email.ilike(f"%{busca}%")
            )
        )

    if status:
        consulta = consulta.filter(Lead.status == status)

    if modalidade and hasattr(Lead, "modality"):
        consulta = consulta.filter(Lead.modality == modalidade)

    registros = consulta.order_by(Lead.id.desc()).limit(500).all()
    usuarios = lh_user_options()

    linhas = ""

    for lead in registros:
        nome = safe_html(lead.name)
        telefone = safe_html(lead.phone)
        email = safe_html(lh_value(lead, ["email"]))
        situacao = safe_html(lead.status)
        modalidade_texto = safe_html(
            lh_value(lead, ["modality", "modalidade"])
        )

        responsavel_id = lh_lead_assignment(lead)
        responsavel = next(
            (u.name for u in usuarios if u.id == responsavel_id),
            "Não atribuído"
        )

        linhas += f"""
        <tr>
          <td>{lead.id}</td>
          <td>{nome}</td>
          <td>{telefone}</td>
          <td>{email}</td>
          <td>{modalidade_texto}</td>
          <td>{situacao}</td>
          <td>{safe_html(responsavel)}</td>
          <td><a href="/leads/{lead.id}">Abrir</a></td>
        </tr>
        """

    conteudo = f"""
    <section class="panel">
      <form method="GET">
        <label>Buscar lead</label>
        <input name="q" value="{safe_html(busca)}"
               placeholder="Nome, telefone ou e-mail">
        <label>Status</label>
        <select name="status">
          <option value="">Todos</option>
          {''.join(
              f'<option value="{safe_html(s)}" '
              f'{"selected" if s == status else ""}>'
              f'{safe_html(s)}</option>'
              for s in LEAD_STATUSES
          )}
        </select>
        <button type="submit">Filtrar</button>
        <a class="btn" href="/leads">Limpar</a>
      </form>
      <p>Total exibido: {len(registros)}</p>
      <a class="btn" href="/leads/exportar.csv">Exportar CSV</a>
      <a class="btn" href="/leads/exportar.xlsx">Exportar Excel</a>
    </section>
    <section class="panel table-wrap">
      <table>
        <thead>
          <tr>
            <th>ID</th><th>Nome</th><th>Telefone</th>
            <th>E-mail</th><th>Modalidade</th>
            <th>Status</th><th>Responsável</th><th>Ação</th>
          </tr>
        </thead>
        <tbody>{linhas or '<tr><td colspan="8">Nenhum lead encontrado.</td></tr>'}</tbody>
      </table>
    </section>
    """

    return page("Gestão de leads", conteudo)


# ------------------------------------------------------------
# DETALHES E EDIÇÃO DE LEAD
# ------------------------------------------------------------

@app.route("/leads/<int:lead_id>", methods=["GET", "POST"])
@login_required
def lead_detail(lead_id):
    lead = Lead.query.get_or_404(lead_id)

    if not lh_is_master():
        consulta = visible_leads_query().filter(Lead.id == lead_id)
        if not consulta.first():
            return lh_forbidden(None)

    usuarios = lh_user_options()

    if request.method == "POST":
        lead.name = request.form.get("name", "").strip()
        lead.phone = request.form.get("phone", "").strip()

        if hasattr(lead, "email"):
            lead.email = request.form.get("email", "").strip().lower()

        if hasattr(lead, "notes"):
            lead.notes = request.form.get("notes", "").strip()

        novo_status = request.form.get("status", "").strip()

        if novo_status in LEAD_STATUSES:
            lead.status = novo_status

        nova_modalidade = request.form.get("modality", "").strip()

        if hasattr(lead, "modality") and nova_modalidade:
            lead.modality = nova_modalidade

        responsavel = request.form.get("assigned_user_id", "").strip()

        if responsavel:
            try:
                responsavel_id = int(responsavel)
            except ValueError:
                flash("Responsável inválido.")
                return redirect(url_for("lead_detail", lead_id=lead.id))

            usuario_responsavel = User.query.get(responsavel_id)

            if not usuario_responsavel or not usuario_responsavel.active:
                flash("Colaborador não encontrado ou inativo.")
                return redirect(url_for("lead_detail", lead_id=lead.id))

            if not lh_is_master() and (
                usuario_responsavel.company_id != lh_company_id()
            ):
                return lh_forbidden(None)

            lh_set_lead_assignment(lead, responsavel_id)

        else:
            lh_set_lead_assignment(lead, None)

        db.session.commit()
        audit(f"Lead {lead.id} atualizado")
        flash("Lead atualizado com sucesso.")
        return redirect(url_for("lead_detail", lead_id=lead.id))

    opcoes_responsaveis = '<option value="">Não atribuído</option>'

    for usuario in usuarios:
        selecionado = (
            "selected"
            if usuario.id == lh_lead_assignment(lead)
            else ""
        )
        opcoes_responsaveis += (
            f'<option value="{usuario.id}" {selecionado}>'
            f'{safe_html(usuario.name)}</option>'
        )

    opcoes_status = "".join(
        f'<option value="{safe_html(s)}" '
        f'{"selected" if lead.status == s else ""}>'
        f'{safe_html(s)}</option>'
        for s in LEAD_STATUSES
    )

    conteudo = f"""
    <section class="panel">
      <form method="POST">
        <input type="hidden" name="csrf_token"
               value="{generate_csrf()}">

        <label>Nome</label>
        <input name="name" value="{safe_html(lead.name)}" required>

        <label>Telefone</label>
        <input name="phone" value="{safe_html(lead.phone)}" required>

        <label>E-mail</label>
        <input name="email"
               value="{safe_html(lh_value(lead, ['email']))}">

        <label>Modalidade</label>
        <input name="modality"
               value="{safe_html(lh_value(lead, ['modality']))}">

        <label>Status</label>
        <select name="status">{opcoes_status}</select>

        <label>Responsável</label>
        <select name="assigned_user_id">
          {opcoes_responsaveis}
        </select>

        <label>Observações</label>
        <textarea name="notes" rows="5">{safe_html(lh_value(lead, ['notes']))}</textarea>

        <button type="submit">Salvar alterações</button>
        <a class="btn" href="/leads">Voltar</a>
      </form>
    </section>
    """

    return page(f"Lead #{lead.id}", conteudo)


# ------------------------------------------------------------
# EXPORTAÇÃO CSV
# ------------------------------------------------------------

@app.route("/leads/exportar.csv")
@login_required
def export_leads_csv():
    registros = visible_leads_query().order_by(Lead.id.desc()).all()

    arquivo = io.StringIO()
    escritor = csv.writer(arquivo, delimiter=";")

    escritor.writerow([
        "ID", "Nome", "Telefone", "E-mail",
        "Modalidade", "Status", "Origem"
    ])

    for lead in registros:
        escritor.writerow([
            lh_csv_safe(lead.id),
            lh_csv_safe(lead.name),
            lh_csv_safe(lead.phone),
            lh_csv_safe(lh_value(lead, ["email"])),
            lh_csv_safe(lh_value(lead, ["modality"])),
            lh_csv_safe(lead.status),
            lh_csv_safe(lh_value(lead, ["source"]))
        ])

    resposta = Response(
        "\ufeff" + arquivo.getvalue(),
        mimetype="text/csv; charset=utf-8"
    )
    resposta.headers["Content-Disposition"] = (
        "attachment; filename=vertika_leads.csv"
    )
    return resposta


# ------------------------------------------------------------
# EXPORTAÇÃO XLSX
# ------------------------------------------------------------

@app.route("/leads/exportar.xlsx")
@login_required
def export_leads_xlsx():
    from openpyxl import Workbook

    registros = visible_leads_query().order_by(Lead.id.desc()).all()

    planilha = Workbook()
    aba = planilha.active
    aba.title = "Leads"

    aba.append([
        "ID", "Nome", "Telefone", "E-mail",
        "Modalidade", "Status", "Origem"
    ])

    for lead in registros:
        aba.append([
            lead.id,
            lead.name,
            lead.phone,
            lh_value(lead, ["email"]),
            lh_value(lead, ["modality"]),
            lead.status,
            lh_value(lead, ["source"])
        ])

    for coluna in aba.columns:
        largura = max(
            len(str(celula.value or ""))
            for celula in coluna
        )
        aba.column_dimensions[coluna[0].column_letter].width = min(
            largura + 3, 45
        )

    memoria = io.BytesIO()
    planilha.save(memoria)
    memoria.seek(0)

    return send_file(
        memoria,
        as_attachment=True,
        download_name="vertika_leads.xlsx",
        mimetype=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        )
    )


# ------------------------------------------------------------
# IMPORTAÇÃO CSV E EXCEL
# ------------------------------------------------------------

@app.route("/leads/importar", methods=["GET", "POST"])
@login_required
def import_leads():
    if request.method == "POST":
        arquivo = request.files.get("arquivo")

        if not arquivo or not arquivo.filename:
            flash("Selecione um arquivo CSV ou XLSX.")
            return redirect(url_for("import_leads"))

        nome = arquivo.filename.lower()

        try:
            if nome.endswith(".csv"):
                conteudo = arquivo.stream.read().decode(
                    "utf-8-sig"
                )
                amostra = conteudo[:2048]
                delimitador = (
                    ";" if amostra.count(";") > amostra.count(",")
                    else ","
                )
                linhas = list(csv.DictReader(
                    io.StringIO(conteudo),
                    delimiter=delimitador
                ))

            elif nome.endswith(".xlsx"):
                from openpyxl import load_workbook

                livro = load_workbook(
                    arquivo,
                    read_only=True,
                    data_only=True
                )
                aba = livro.active
                dados = list(aba.iter_rows(values_only=True))

                if not dados:
                    raise ValueError("Planilha vazia.")

                cabecalhos = [
                    str(c or "").strip().lower()
                    for c in dados[0]
                ]

                linhas = [
                    dict(zip(cabecalhos, linha))
                    for linha in dados[1:]
                ]
            else:
                flash("Formato não permitido. Use CSV ou XLSX.")
                return redirect(url_for("import_leads"))

        except Exception as erro:
            app.logger.exception("Erro na importação")
            flash("Não foi possível ler o arquivo.")
            return redirect(url_for("import_leads"))

        importados = 0
        duplicados = 0
        invalidos = 0

        for linha in linhas:
            linha = {
                str(k or "").strip().lower(): v
                for k, v in linha.items()
            }

            nome_lead = str(
                linha.get("nome")
                or linha.get("name")
                or ""
            ).strip()

            telefone = str(
                linha.get("telefone")
                or linha.get("phone")
                or ""
            ).strip()

            email = str(
                linha.get("email") or ""
            ).strip().lower()

            empresa = str(
                linha.get("empresa")
                or linha.get("company")
                or ""
            ).strip()

            if not nome_lead or not telefone:
                invalidos += 1
                continue

            existente = Lead.query.filter_by(
                phone=telefone
            ).first()

            if existente:
                duplicados += 1
                continue

            lead = Lead(
                name=nome_lead,
                phone=telefone,
                email=email,
                status="Novo",
                source="Importação",
                company_id=lh_company_id()
            )

            if hasattr(lead, "modality"):
                lead.modality = str(
                    linha.get("modalidade")
                    or linha.get("modality")
                    or "Outro"
                )

            if hasattr(lead, "notes"):
                lead.notes = (
                    f"Empresa informada: {empresa}"
                    if empresa else ""
                )

            # Importação não significa consentimento.
            if hasattr(lead, "consent_contact"):
                lead.consent_contact = False

            if hasattr(lead, "consent_share"):
                lead.consent_share = False

            db.session.add(lead)
            importados += 1

        db.session.commit()
        audit(
            f"Importação: {importados} novos, "
            f"{duplicados} duplicados, {invalidos} inválidos"
        )

        flash(
            f"Importação concluída: {importados} novos, "
            f"{duplicados} duplicados e {invalidos} inválidos."
        )
        return redirect(url_for("leads"))

    conteudo = f"""
    <section class="panel">
      <p>Importe contatos por arquivo CSV ou XLSX.</p>
      <p class="muted">
        Colunas aceitas: nome, telefone, email, empresa,
        modalidade e observações.
      </p>
      <p class="muted">
        Registros importados não recebem consentimento
        automaticamente e não devem ser contatados sem
        base legal e autorização aplicável.
      </p>
      <form method="POST" enctype="multipart/form-data">
        <input type="hidden" name="csrf_token"
               value="{generate_csrf()}">
        <input type="file" name="arquivo"
               accept=".csv,.xlsx" required>
        <button type="submit">Importar arquivo</button>
      </form>
    </section>
    """

    return page("Importar leads", conteudo)


# ------------------------------------------------------------
# CADASTRO E LISTAGEM DE EMPRESAS — MASTER
# ------------------------------------------------------------

@app.route("/empresas", methods=["GET", "POST"])
@login_required
def companies():
    if not lh_is_master():
        return lh_forbidden(None)

    if request.method == "POST":
        nome = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()

        if not nome:
            flash("Informe o nome da empresa.")
            return redirect(url_for("companies"))

        empresa = Company(name=nome)

        if hasattr(empresa, "email"):
            empresa.email = email

        if hasattr(empresa, "active"):
            empresa.active = True

        db.session.add(empresa)
        db.session.commit()
        audit(f"Empresa criada: {empresa.name}")
        flash("Empresa cadastrada.")
        return redirect(url_for("companies"))

    registros = Company.query.order_by(Company.id.desc()).all()

    linhas = "".join(
        f"<tr><td>{empresa.id}</td>"
        f"<td>{safe_html(empresa.name)}</td>"
        f"<td>{safe_html(lh_value(empresa, ['email']))}</td>"
        f"<td>{'Ativa' if lh_value(empresa, ['active'], True) else 'Inativa'}</td>"
        f"</tr>"
        for empresa in registros
    )

    conteudo = f"""
    <section class="panel">
      <h3>Nova empresa</h3>
      <form method="POST">
        <input type="hidden" name="csrf_token"
               value="{generate_csrf()}">
        <label>Nome da empresa</label>
        <input name="name" required>
        <label>E-mail</label>
        <input name="email" type="email">
        <button type="submit">Cadastrar empresa</button>
      </form>
    </section>
    <section class="panel table-wrap">
      <table>
        <tr><th>ID</th><th>Empresa</th>
        <th>E-mail</th><th>Status</th></tr>
        {linhas}
      </table>
    </section>
    """

    return page("Empresas contratantes", conteudo)


# ------------------------------------------------------------
# USUÁRIOS E COLABORADORES
# ------------------------------------------------------------

@app.route("/usuarios", methods=["GET", "POST"])
@login_required
def users():
    usuario_atual = current_user()

    if not lh_can_manage_users():
        return lh_forbidden(None)

    if request.method == "POST":
        nome = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        senha = request.form.get("password", "")
        papel = request.form.get("role", ROLE_COLLABORATOR)

        if not nome or not email or len(senha) < 10:
            flash("Informe nome, e-mail e senha com pelo menos 10 caracteres.")
            return redirect(url_for("users"))

        if User.query.filter(
            func.lower(User.email) == email
        ).first():
            flash("Este e-mail já está cadastrado.")
            return redirect(url_for("users"))

        if usuario_atual.role == ROLE_MASTER:
            empresa_id = request.form.get("company_id", type=int)

            if papel not in [ROLE_ADMIN, ROLE_COLLABORATOR]:
                flash("Perfil inválido.")
                return redirect(url_for("users"))

            empresa = Company.query.get(empresa_id) if empresa_id else None

            if not empresa:
                flash("Selecione uma empresa válida.")
                return redirect(url_for("users"))

        else:
            # Administrador só cria colaboradores na própria empresa.
            empresa_id = usuario_atual.company_id
            papel = ROLE_COLLABORATOR

            if not empresa_id:
                flash("Seu usuário não está vinculado a uma empresa.")
                return redirect(url_for("users"))

        novo = User(
            name=nome,
            email=email,
            password_hash=generate_password_hash(senha),
            role=papel,
            company_id=empresa_id,
            active=True
        )

        db.session.add(novo)
        db.session.commit()

        audit(f"Usuário criado: {email} ({papel})")
        flash("Usuário cadastrado com sucesso.")
        return redirect(url_for("users"))

    if usuario_atual.role == ROLE_MASTER:
        registros = User.query.order_by(User.id.desc()).all()
        empresas = Company.query.order_by(Company.name).all()
    else:
        registros = User.query.filter_by(
            company_id=usuario_atual.company_id
        ).order_by(User.id.desc()).all()
        empresas = []

    linhas = ""

    for usuario in registros:
        empresa = Company.query.get(usuario.company_id) if usuario.company_id else None

        linhas += f"""
        <tr>
          <td>{usuario.id}</td>
          <td>{safe_html(usuario.name)}</td>
          <td>{safe_html(usuario.email)}</td>
          <td>{safe_html(usuario.role)}</td>
          <td>{safe_html(empresa.name if empresa else "—")}</td>
          <td>{"Ativo" if usuario.active else "Inativo"}</td>
        </tr>
        """

    campo_empresa = ""

    if usuario_atual.role == ROLE_MASTER:
        opcoes = "".join(
            f'<option value="{e.id}">{safe_html(e.name)}</option>'
            for e in empresas
        )
        campo_empresa = f"""
        <label>Empresa</label>
        <select name="company_id" required>
          <option value="">Selecione</option>{opcoes}
        </select>
        <label>Perfil</label>
        <select name="role">
          <option value="{ROLE_ADMIN}">Administrador da empresa</option>
          <option value="{ROLE_COLLABORATOR}">Colaborador</option>
        </select>
        """
    else:
        campo_empresa = """
        <p class="muted">
          O colaborador será vinculado à sua empresa.
        </p>
        """

    conteudo = f"""
    <section class="panel">
      <h3>Criar usuário</h3>
      <form method="POST">
        <input type="hidden" name="csrf_token"
               value="{generate_csrf()}">
        <label>Nome</label>
        <input name="name" required>
        <label>E-mail de acesso</label>
        <input name="email" type="email" required>
        <label>Senha inicial</label>
        <input name="password" type="password"
               minlength="10" required>
        {campo_empresa}
        <button type="submit">Criar usuário</button>
      </form>
    </section>
    <section class="panel table-wrap">
      <table>
        <tr><th>ID</th><th>Nome</th><th>E-mail</th>
        <th>Perfil</th><th>Empresa</th><th>Status</th></tr>
        {linhas}
      </table>
    </section>
    """

    return page("Usuários e colaboradores", conteudo)


# ------------------------------------------------------------
# CONTRATOS — ACESSO POR EMPRESA
# ------------------------------------------------------------

@app.route("/contratos", methods=["GET", "POST"])
@login_required
def contracts():
    if not hasattr(Contract, "company_id"):
        return page(
            "Contratos",
            '<section class="panel">O modelo de contratos precisa '
            'ter o campo company_id para garantir o isolamento.</section>'
        )

    if request.method == "POST":
        if not lh_is_master() and current_user().role != ROLE_ADMIN:
            return lh_forbidden(None)

        nome = request.form.get("name", "").strip()
        valor = request.form.get("value", "0").replace(",", ".")

        try:
            valor = float(valor)
        except ValueError:
            flash("Valor inválido.")
            return redirect(url_for("contracts"))

        empresa_id = (
            request.form.get("company_id", type=int)
            if lh_is_master()
            else lh_company_id()
        )

        if not empresa_id or not Company.query.get(empresa_id):
            flash("Empresa inválida.")
            return redirect(url_for("contracts"))

        contrato = Contract()

        lh_set(contrato, ["name", "title", "description"], nome)
        lh_set(contrato, ["company_id"], empresa_id)
        lh_set(contrato, ["value", "amount", "price"], valor)
        lh_set(contrato, ["status"], "Ativo")
        lh_set(contrato, ["created_at"], utc_now())

        db.session.add(contrato)
        db.session.commit()
        audit("Contrato cadastrado")
        flash("Contrato cadastrado.")
        return redirect(url_for("contracts"))

    consulta = Contract.query

    if not lh_is_master():
        consulta = consulta.filter_by(company_id=lh_company_id())

    registros = consulta.order_by(Contract.id.desc()).all()

    linhas = ""

    for contrato in registros:
        empresa = Company.query.get(
            lh_value(contrato, ["company_id"], None)
        )

        linhas += f"""
        <tr>
          <td>{contrato.id}</td>
          <td>{safe_html(lh_value(contrato, ['name', 'title', 'description']))}</td>
          <td>{safe_html(empresa.name if empresa else '—')}</td>
          <td>{format_money(lh_value(contrato, ['value', 'amount', 'price'], 0))}</td>
          <td>{safe_html(lh_value(contrato, ['status'], '—'))}</td>
        </tr>
        """

    campo_empresa = ""

    if lh_is_master():
        opcoes = "".join(
            f'<option value="{e.id}">{safe_html(e.name)}</option>'
            for e in Company.query.order_by(Company.name).all()
        )
        campo_empresa = (
            '<label>Empresa</label>'
            f'<select name="company_id" required>{opcoes}</select>'
        )

    conteudo = f"""
    <section class="panel">
      <h3>Novo contrato</h3>
      <form method="POST">
        <input type="hidden" name="csrf_token"
               value="{generate_csrf()}">
        <label>Nome / descrição</label>
        <input name="name" required>
        <label>Valor</label>
        <input name="value" type="number"
               min="0" step="0.01" required>
        {campo_empresa}
        <button type="submit">Cadastrar contrato</button>
      </form>
    </section>
    <section class="panel table-wrap">
      <table>
        <tr><th>ID</th><th>Contrato</th><th>Empresa</th>
        <th>Valor</th><th>Status</th></tr>
        {linhas}
      </table>
    </section>
    """

    return page("Contratos", conteudo)


# ------------------------------------------------------------
# FINANCEIRO — CONTAS A RECEBER
# ------------------------------------------------------------

@app.route("/financeiro", methods=["GET", "POST"])
@login_required
def finance():
    usuario = current_user()

    if not hasattr(Invoice, "company_id"):
        return page(
            "Financeiro",
            '<section class="panel">O modelo financeiro precisa '
            'ter o campo company_id para garantir o isolamento.</section>'
        )

    if request.method == "POST":
        if usuario.role not in [ROLE_MASTER, ROLE_ADMIN]:
            return lh_forbidden(None)

        empresa_id = (
            request.form.get("company_id", type=int)
            if lh_is_master()
            else usuario.company_id
        )

        descricao = request.form.get("description", "").strip()
        valor_texto = request.form.get("amount", "0").replace(",", ".")

        try:
            valor = float(valor_texto)
        except ValueError:
            flash("Valor inválido.")
            return redirect(url_for("finance"))

        if not empresa_id or not Company.query.get(empresa_id):
            flash("Empresa inválida.")
            return redirect(url_for("finance"))

        fatura = Invoice()

        lh_set(fatura, ["company_id"], empresa_id)
        lh_set(fatura, ["description", "name", "title"], descricao)
        lh_set(fatura, ["amount", "value", "total"], valor)
        lh_set(fatura, ["status"], "Pendente")
        lh_set(fatura, ["due_date", "date_due"],
               parse_date(request.form.get("due_date", "")))
        lh_set(fatura, ["created_at"], utc_now())

        db.session.add(fatura)
        db.session.commit()
        audit("Cobrança financeira cadastrada")
        flash("Cobrança cadastrada.")
        return redirect(url_for("finance"))

    consulta = Invoice.query

    if not lh_is_master():
        consulta = consulta.filter_by(company_id=usuario.company_id)

    registros = consulta.order_by(Invoice.id.desc()).all()

    linhas = ""
    total = 0
    pendente = 0
    recebido = 0

    for fatura in registros:
        valor = float(
            lh_value(fatura, ["amount", "value", "total"], 0) or 0
        )
        status_fatura = str(
            lh_value(fatura, ["status"], "Pendente")
        )

        total += valor

        if status_fatura.lower() in ["pago", "recebido"]:
            recebido += valor
        else:
            pendente += valor

        empresa = Company.query.get(
            lh_value(fatura, ["company_id"], None)
        )

        linhas += f"""
        <tr>
          <td>{fatura.id}</td>
          <td>{safe_html(lh_value(fatura, ['description', 'name', 'title']))}</td>
          <td>{safe_html(empresa.name if empresa else '—')}</td>
          <td>{format_money(valor)}</td>
          <td>{safe_html(status_fatura)}</td>
          <td>
            <form method="POST"
                  action="/financeiro/{fatura.id}/pagar">
              <input type="hidden" name="csrf_token"
                     value="{generate_csrf()}">
              <button type="submit">Registrar pagamento</button>
            </form>
          </td>
        </tr>
        """

    campo_empresa = ""

    if lh_is_master():
        opcoes = "".join(
            f'<option value="{e.id}">{safe_html(e.name)}</option>'
            for e in Company.query.order_by(Company.name).all()
        )
        campo_empresa = (
            '<label>Empresa</label>'
            f'<select name="company_id" required>{opcoes}</select>'
        )

    conteudo = f"""
    <div class="grid">
      <div class="card">
        <div class="muted">Total lançado</div>
        <div class="metric">{format_money(total)}</div>
      </div>
      <div class="card">
        <div class="muted">Recebido</div>
        <div class="metric">{format_money(recebido)}</div>
      </div>
      <div class="card">
        <div class="muted">Pendente</div>
        <div class="metric">{format_money(pendente)}</div>
      </div>
    </div>
    <section class="panel">
      <h3>Nova cobrança</h3>
      <form method="POST">
        <input type="hidden" name="csrf_token"
               value="{generate_csrf()}">
        <label>Descrição</label>
        <input name="description" required>
        <label>Valor</label>
        <input name="amount" type="number"
               min="0" step="0.01" required>
        <label>Vencimento</label>
        <input name="due_date" type="date">
        {campo_empresa}
        <button type="submit">Cadastrar cobrança</button>
      </form>
    </section>
    <section class="panel table-wrap">
      <table>
        <tr><th>ID</th><th>Descrição</th><th>Empresa</th>
        <th>Valor</th><th>Status</th><th>Ação</th></tr>
        {linhas}
      </table>
    </section>
    """

    return page("Financeiro", conteudo)


# ------------------------------------------------------------
# REGISTRAR PAGAMENTO — POST
# ------------------------------------------------------------

@app.route(
    "/financeiro/<int:invoice_id>/pagar",
    methods=["POST"]
)
@login_required
def mark_invoice_paid(invoice_id):
    fatura = Invoice.query.get_or_404(invoice_id)

    if not lh_is_master():
        if current_user().role != ROLE_ADMIN:
            return lh_forbidden(None)

        if lh_value(fatura, ["company_id"]) != lh_company_id():
            return lh_forbidden(None)

    lh_set(fatura, ["status"], "Pago")
    lh_set(fatura, ["paid_at", "payment_date"], utc_now())

    db.session.commit()
    audit(f"Pagamento registrado na cobrança {invoice_id}")
    flash("Pagamento registrado.")
    return redirect(url_for("finance"))


# ------------------------------------------------------------
# EXPORTAR FINANCEIRO XLSX
# ------------------------------------------------------------

@app.route("/financeiro/exportar.xlsx")
@login_required
def export_finance_xlsx():
    from openpyxl import Workbook

    consulta = Invoice.query

    if not lh_is_master():
        consulta = consulta.filter_by(company_id=lh_company_id())

    registros = consulta.order_by(Invoice.id.desc()).all()

    livro = Workbook()
    aba = livro.active
    aba.title = "Financeiro"

    aba.append([
        "ID", "Descrição", "Empresa",
        "Valor", "Status", "Vencimento"
    ])

    for fatura in registros:
        empresa = Company.query.get(
            lh_value(fatura, ["company_id"], None)
        )

        aba.append([
            fatura.id,
            lh_value(fatura, ["description", "name", "title"]),
            empresa.name if empresa else "",
            float(lh_value(fatura, ["amount", "value", "total"], 0) or 0),
            lh_value(fatura, ["status"]),
            str(lh_value(fatura, ["due_date", "date_due"], ""))
        ])

    memoria = io.BytesIO()
    livro.save(memoria)
    memoria.seek(0)

    return send_file(
        memoria,
        as_attachment=True,
        download_name="vertika_financeiro.xlsx",
        mimetype=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        )
    )


# ------------------------------------------------------------
# AUDITORIA — MASTER
# ------------------------------------------------------------

@app.route("/auditoria")
@login_required
def audit_log():
    if not lh_is_master():
        return lh_forbidden(None)

    registros = Audit.query.order_by(
        Audit.id.desc()
    ).limit(300).all()

    linhas = ""

    for registro in registros:
        linhas += f"""
        <tr>
          <td>{registro.id}</td>
          <td>{safe_html(lh_value(registro, ['user_id'], '—'))}</td>
          <td>{safe_html(lh_value(registro, ['action', 'description', 'event']))}</td>
          <td>{safe_html(lh_value(registro, ['created_at', 'timestamp'], ''))}</td>
        </tr>
        """

    conteudo = f"""
    <section class="panel table-wrap">
      <table>
        <tr><th>ID</th><th>Usuário</th>
        <th>Ação</th><th>Data</th></tr>
        {linhas}
      </table>
    </section>
    """

    return page("Auditoria do sistema", conteudo)


# ============================================================
# FIM DA PARTE 3/4
# A PARTE 4 CONTINUA ABAIXO.
# NÃO COLOQUE app.run AINDA.
# ============================================================
# ============================================================
# VÉRTIKA LEAD HUNTER — PARTE 4/4
# COLE ABAIXO DA PARTE 3
# ============================================================

import os
import logging
from flask import Response, jsonify
from flask_wtf.csrf import generate_csrf
from sqlalchemy import text as sql_text
from werkzeug.exceptions import HTTPException


# ------------------------------------------------------------
# CONFIGURAÇÕES FINAIS DE SEGURANÇA
# ------------------------------------------------------------

app.config.update(
    MAX_CONTENT_LENGTH=10 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=(
        os.getenv("COOKIE_SECURE", "true").lower() == "true"
    ),
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8)
)

app.logger.setLevel(logging.INFO)


# ------------------------------------------------------------
# ALTERAÇÃO DE SENHA COM USUÁRIO AUTENTICADO
# ------------------------------------------------------------

@app.route("/alterar-senha", methods=["GET", "POST"])
@login_required
def change_password():
    usuario = current_user()

    if request.method == "POST":
        senha_atual = request.form.get("senha_atual", "")
        nova_senha = request.form.get("nova_senha", "")
        confirmar = request.form.get("confirmar", "")

        if not check_password_hash(
            usuario.password_hash, senha_atual
        ):
            flash("A senha atual está incorreta.")

        elif len(nova_senha) < 10:
            flash("A nova senha deve ter pelo menos 10 caracteres.")

        elif nova_senha != confirmar:
            flash("A confirmação da senha não confere.")

        elif nova_senha == senha_atual:
            flash("Escolha uma senha diferente da atual.")

        else:
            usuario.password_hash = generate_password_hash(
                nova_senha
            )
            db.session.commit()

            session.clear()
            session["user_id"] = usuario.id

            audit("Senha alterada pelo próprio usuário")
            flash("Sua senha foi alterada com sucesso.")

            return redirect(url_for("dashboard"))

    conteudo = f"""
    <section class="panel">
      <form method="POST">
        <input type="hidden" name="csrf_token"
               value="{generate_csrf()}">

        <label>Senha atual</label>
        <input type="password" name="senha_atual"
               required autocomplete="current-password">

        <label>Nova senha</label>
        <input type="password" name="nova_senha"
               minlength="10" required
               autocomplete="new-password">

        <label>Confirmar nova senha</label>
        <input type="password" name="confirmar"
               minlength="10" required
               autocomplete="new-password">

        <button type="submit">Alterar senha</button>
      </form>
    </section>
    """

    return page("Alterar minha senha", conteudo)


# ------------------------------------------------------------
# SAÚDE DO SISTEMA
# ------------------------------------------------------------

@app.route("/health")
def health():
    try:
        with db.engine.connect() as conexao:
            conexao.execute(sql_text("SELECT 1"))

        return jsonify({
            "application": APP_NAME,
            "status": "online",
            "database": "connected"
        }), 200

    except Exception:
        app.logger.exception("Falha no health check")

        return jsonify({
            "application": APP_NAME,
            "status": "degraded",
            "database": "unavailable"
        }), 503


# ------------------------------------------------------------
# VERIFICAÇÃO DE PRONTIDÃO
# ------------------------------------------------------------

@app.route("/ready")
def ready():
    try:
        with db.engine.connect() as conexao:
            conexao.execute(sql_text("SELECT 1"))

        return jsonify({"ready": True}), 200

    except Exception:
        return jsonify({"ready": False}), 503


# ------------------------------------------------------------
# MANIFESTO PWA
# ------------------------------------------------------------

@app.route("/manifest.json")
def pwa_manifest():
    manifesto = {
        "name": "Vértika Lead Hunter",
        "short_name": "Lead Hunter",
        "description": (
            "Plataforma inteligente de captação e gestão de leads "
            "da Vértika Inteligência & Tecnologia."
        ),
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#080d18",
        "theme_color": "#101a2d",
        "orientation": "any",
        "lang": "pt-BR"
    }

    return jsonify(manifesto)


# ------------------------------------------------------------
# SERVICE WORKER — BASE PARA INSTALAÇÃO PWA
# ------------------------------------------------------------

@app.route("/service-worker.js")
def service_worker():
    codigo = """
    const CACHE_NAME = "vertika-lead-hunter-v1";

    self.addEventListener("install", event => {
      self.skipWaiting();
    });

    self.addEventListener("activate", event => {
      event.waitUntil(self.clients.claim());
    });

    self.addEventListener("fetch", event => {
      const request = event.request;

      if (request.method !== "GET") {
        return;
      }

      const url = new URL(request.url);

      // Não armazenar páginas privadas ou respostas autenticadas.
      if (
        url.pathname.startsWith("/painel") ||
        url.pathname.startsWith("/leads") ||
        url.pathname.startsWith("/usuarios") ||
        url.pathname.startsWith("/financeiro") ||
        url.pathname.startsWith("/contratos") ||
        url.pathname.startsWith("/empresas") ||
        url.pathname.startsWith("/login")
      ) {
        return;
      }
    });
    """

    resposta = Response(
        codigo,
        mimetype="application/javascript"
    )
    resposta.headers["Service-Worker-Allowed"] = "/"
    resposta.headers["Cache-Control"] = "no-cache"

    return resposta


# ------------------------------------------------------------
# TRATAMENTO DE ERROS
# ------------------------------------------------------------

@app.errorhandler(404)
def page_not_found(error):
    return page(
        "Página não encontrada",
        """
        <section class="panel">
          <h3>Não encontramos esta página.</h3>
          <a class="btn" href="/">Página inicial</a>
        </section>
        """
    ), 404


@app.errorhandler(500)
def internal_server_error(error):
    db.session.rollback()

    app.logger.exception(
        "Erro interno não tratado",
        exc_info=error
    )

    return page(
        "Erro interno",
        """
        <section class="panel">
          <h3>Ocorreu um erro interno.</h3>
          <p>Os detalhes foram registrados no log do servidor.</p>
          <a class="btn" href="/painel">Voltar ao painel</a>
        </section>
        """
    ), 500


# ------------------------------------------------------------
# INICIALIZAÇÃO DO BANCO DE DADOS
# ------------------------------------------------------------

def lh_initialize_database():
    with app.app_context():
        app.logger.info(
            "Inicializando banco de dados do Vértika Lead Hunter"
        )

        db.create_all()

        # A função bootstrap_master deve estar definida na Parte 1.
        # Ela cria o MASTER inicial usando as variáveis de ambiente.
        bootstrap_master()

        db.session.commit()

        app.logger.info(
            "Banco inicializado e MASTER verificado."
        )


# ------------------------------------------------------------
# INICIALIZAÇÃO DA APLICAÇÃO
# ------------------------------------------------------------

try:
    lh_initialize_database()

except Exception:
    app.logger.exception(
        "Não foi possível inicializar o Vértika Lead Hunter."
    )
    raise


# ------------------------------------------------------------
# EXECUÇÃO LOCAL
# ------------------------------------------------------------

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "5000")),
        debug=False
    )


# ============================================================
# FIM DA PARTE 4/4
# ============================================================
