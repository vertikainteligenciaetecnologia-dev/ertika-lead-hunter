
# ============================================================
# VÉRTIKA LEAD HUNTER
# PARTE 1/4 — ESTRUTURA, BANCO, MODELOS E AUTENTICAÇÃO
# ============================================================

import os
import io
import csv
import json
import secrets
import logging
import smtplib

from datetime import datetime, date, time, timezone, timedelta
from functools import wraps
from email.message import EmailMessage

from flask import (
    Flask, request, redirect, url_for, session, flash,
    Response, send_file, abort, jsonify
)

from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect, generate_csrf
from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)
from itsdangerous import (
    URLSafeTimedSerializer,
    BadSignature,
    SignatureExpired
)
from sqlalchemy import func, or_, text as sql_text, inspect
from werkzeug.exceptions import HTTPException
from openpyxl import Workbook, load_workbook
from markupsafe import escape


# ------------------------------------------------------------
# CONFIGURAÇÕES
# ------------------------------------------------------------

APP_NAME = "Vértika Lead Hunter"
BRAND_NAME = "Vértika Inteligência & Tecnologia"
BRAND_WHATSAPP = os.getenv(
    "BRAND_WHATSAPP",
    "+55 11 94894-4355"
)

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgres://",
        "postgresql://",
        1
    )

if not DATABASE_URL:
    DATABASE_URL = "sqlite:///lead_hunter_local.db"

app = Flask(__name__)

app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY"),

    SQLALCHEMY_DATABASE_URI=DATABASE_URL,
    SQLALCHEMY_TRACK_MODIFICATIONS=False,

    SQLALCHEMY_ENGINE_OPTIONS={
        "pool_pre_ping": True
    },

    MAX_CONTENT_LENGTH=10 * 1024 * 1024,

    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=(
        os.getenv("COOKIE_SECURE", "true").lower() == "true"
    ),

    PERMANENT_SESSION_LIFETIME=timedelta(hours=8)
)

if not app.config["SECRET_KEY"]:
    if os.getenv("RENDER") or os.getenv("FLASK_ENV") == "production":
        raise RuntimeError(
            "Configure SECRET_KEY nas variáveis de ambiente."
        )

    app.config["SECRET_KEY"] = secrets.token_hex(32)

if (
    os.getenv("RENDER")
    and app.config["SECRET_KEY"] ==
    "CHAVE_TEMPORARIA_TROCAR_ANTES_DE_PUBLICAR"
):
    raise RuntimeError("SECRET_KEY insegura para produção.")

db = SQLAlchemy(app)
csrf = CSRFProtect(app)

app.logger.setLevel(logging.INFO)


# ------------------------------------------------------------
# CONSTANTES
# ------------------------------------------------------------

ROLE_MASTER = "MASTER"
ROLE_ADMIN = "COMPANY_ADMIN"
ROLE_COLLABORATOR = "COLLABORATOR"

LEAD_STATUSES = [
    "Novo",
    "Em contato",
    "Qualificado",
    "Proposta",
    "Convertido",
    "Perdido"
]

LEAD_MODALITIES = [
    "Veículo",
    "Imóvel",
    "Empréstimo pessoal",
    "Consignado",
    "Empresarial",
    "Outro"
]


# ------------------------------------------------------------
# FUNÇÕES AUXILIARES
# ------------------------------------------------------------

def utc_now():
    return datetime.now(timezone.utc)


def format_money(value):
    try:
        valor = float(value or 0)
        texto = f"{valor:,.2f}"
        texto = texto.replace(",", "X")
        texto = texto.replace(".", ",")
        texto = texto.replace("X", ".")
        return f"R$ {texto}"
    except (ValueError, TypeError):
        return "R$ 0,00"


def clean_text(value, limit=500):
    if value is None:
        return ""

    return str(value).strip()[:limit]


def parse_date(value):
    if not value:
        return None

    try:
        return datetime.strptime(
            str(value).strip(),
            "%Y-%m-%d"
        ).date()
    except (ValueError, TypeError):
        return None


def safe_html(value):
    return str(escape(value if value is not None else ""))


def password_serializer():
    return URLSafeTimedSerializer(
        app.config["SECRET_KEY"]
    )


def normalize_phone(value):
    return "".join(
        character
        for character in str(value or "")
        if character.isdigit()
    )


# ------------------------------------------------------------
# MODELOS DO BANCO
# ------------------------------------------------------------

class Company(db.Model):
    __tablename__ = "companies"

    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(
        db.String(180),
        nullable=False
    )

    document = db.Column(
        db.String(40),
        unique=True,
        nullable=True
    )

    contact_name = db.Column(
        db.String(150)
    )

    email = db.Column(
        db.String(180)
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
        db.String(80),
        default="A definir"
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=True,
        index=True
    )

    name = db.Column(
        db.String(150),
        nullable=False
    )

    email = db.Column(
        db.String(180),
        unique=True,
        nullable=False,
        index=True
    )

    password_hash = db.Column(
        db.String(255),
        nullable=False
    )

    role = db.Column(
        db.String(40),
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

    company = db.relationship(
        "Company",
        backref="users"
    )


class Lead(db.Model):
    __tablename__ = "leads"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=True,
        index=True
    )

    assigned_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True,
        index=True
    )

    name = db.Column(
        db.String(180),
        nullable=False
    )

    phone = db.Column(
        db.String(40),
        nullable=False,
        index=True
    )

    email = db.Column(
        db.String(180)
    )

    state = db.Column(
        db.String(100)
    )

    modality = db.Column(
        db.String(80)
    )

    interest = db.Column(
        db.Text
    )

    status = db.Column(
        db.String(40),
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
        db.String(100),
        default="Manual"
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )

    updated_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False
    )

    company = db.relationship(
        "Company",
        backref="leads"
    )

    assigned_user = db.relationship(
        "User",
        backref="assigned_leads"
    )


class Contract(db.Model):
    __tablename__ = "contracts"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=False,
        index=True
    )

    title = db.Column(
        db.String(180),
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
        db.String(40),
        default="Ativo"
    )

    notes = db.Column(
        db.Text
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now
    )

    company = db.relationship(
        "Company",
        backref="contracts"
    )


class Invoice(db.Model):
    __tablename__ = "invoices"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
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
        db.String(40),
        default="Pendente"
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now
    )

    company = db.relationship(
        "Company",
        backref="invoices"
    )


class Audit(db.Model):
    __tablename__ = "audits"

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=True
    )

    company_id = db.Column(
        db.Integer,
        db.ForeignKey("companies.id"),
        nullable=True
    )

    action = db.Column(
        db.String(255),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime(timezone=True),
        default=utc_now,
        nullable=False
    )


# ------------------------------------------------------------
# USUÁRIO ATUAL E PERMISSÕES
# ------------------------------------------------------------

def current_user():
    user_id = session.get("user_id")

    if not user_id:
        return None

    return db.session.get(User, user_id)


def lh_company_id():
    usuario = current_user()

    if not usuario:
        return None

    return usuario.company_id


def lh_is_master():
    usuario = current_user()

    return bool(
        usuario and usuario.role == ROLE_MASTER
    )


def lh_can_manage_users():
    usuario = current_user()

    return bool(
        usuario and usuario.role in [
            ROLE_MASTER,
            ROLE_ADMIN
        ]
    )


def visible_leads_query():
    usuario = current_user()

    query = Lead.query

    if not usuario:
        return query.filter(False)

    if usuario.role == ROLE_MASTER:
        return query

    if usuario.role == ROLE_ADMIN:
        return query.filter(
            Lead.company_id == usuario.company_id
        )

    return query.filter(
        Lead.company_id == usuario.company_id,
        Lead.assigned_user_id == usuario.id
    )


# ------------------------------------------------------------
# AUDITORIA
# ------------------------------------------------------------

def audit(action):
    usuario = current_user()

    registro = Audit(
        user_id=usuario.id if usuario else None,
        company_id=usuario.company_id if usuario else None,
        action=clean_text(action, 255)
    )

    db.session.add(registro)

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        app.logger.exception(
            "Falha ao registrar auditoria"
        )


# ------------------------------------------------------------
# DECORADORES DE AUTENTICAÇÃO
# ------------------------------------------------------------

def login_required(funcao):
    @wraps(funcao)
    def wrapper(*args, **kwargs):
        usuario = current_user()

        if not usuario or not usuario.active:
            session.clear()
            flash("Faça login para continuar.")
            return redirect(url_for("login"))

        return funcao(*args, **kwargs)

    return wrapper


def roles_required(*roles):
    def decorator(funcao):
        @wraps(funcao)
        def wrapper(*args, **kwargs):
            usuario = current_user()

            if not usuario or not usuario.active:
                session.clear()
                flash("Faça login para continuar.")
                return redirect(url_for("login"))

            if usuario.role not in roles:
                abort(403)

            return funcao(*args, **kwargs)

        return wrapper

    return decorator


# ------------------------------------------------------------
# CRIAÇÃO SEGURA DO MASTER INICIAL
# ------------------------------------------------------------

def bootstrap_master():
    email = (
        os.getenv("MASTER_EMAIL")
        or os.getenv("ADMIN_USER")
        or ""
    ).strip().lower()

    senha = (
        os.getenv("MASTER_PASSWORD")
        or os.getenv("ADMIN_PASSWORD")
        or ""
    )

    if not email or not senha:
        app.logger.warning(
            "MASTER não criado: configure MASTER_EMAIL "
            "e MASTER_PASSWORD."
        )
        return

    existente = User.query.filter(
        func.lower(User.email) == email
    ).first()

    if existente:
        app.logger.info(
            "Usuário MASTER já existente. Dados preservados."
        )
        return

    master = User(
        name="Administrador Vértika",
        email=email,
        password_hash=generate_password_hash(senha),
        role=ROLE_MASTER,
        active=True,
        company_id=None
    )

    db.session.add(master)
    db.session.commit()

    app.logger.info(
        "Usuário MASTER inicial criado."
    )


# ============================================================
# FIM DA PARTE 1/4
# A PARTE 2 CONTINUA NO MESMO ARQUIVO.
# ============================================================
# ============================================================
# VÉRTIKA LEAD HUNTER
# PARTE 2/4 — E-MAIL, INTERFACE, LOGIN E PAINEL
# ============================================================


# ------------------------------------------------------------
# ENVIO DE E-MAIL
# ------------------------------------------------------------

def send_email(destinatario, assunto, mensagem):
    smtp_host = os.getenv("SMTP_HOST", "").strip()
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "")
    remetente = os.getenv("SMTP_FROM", smtp_user).strip()

    if not all([
        smtp_host,
        smtp_user,
        smtp_password,
        remetente,
        destinatario
    ]):
        app.logger.warning(
            "E-mail não enviado: configuração SMTP incompleta."
        )
        return False

    email = EmailMessage()
    email["Subject"] = assunto
    email["From"] = remetente
    email["To"] = destinatario
    email.set_content(mensagem)

    try:
        with smtplib.SMTP(
            smtp_host,
            smtp_port,
            timeout=20
        ) as servidor:
            servidor.starttls()
            servidor.login(
                smtp_user,
                smtp_password
            )
            servidor.send_message(email)

        return True

    except Exception:
        app.logger.exception(
            "Falha no envio de e-mail."
        )
        return False


# ------------------------------------------------------------
# INTERFACE HTML
# ------------------------------------------------------------

def page(titulo, conteudo):
    usuario = current_user()

    links = ""

    if usuario:
        links = f"""
        <a href="{url_for('dashboard')}">Painel</a>
        <a href="{url_for('leads')}">Leads</a>
        """

        if usuario.role in [ROLE_MASTER, ROLE_ADMIN]:
            links += f"""
            <a href="{url_for('companies')}">Empresas</a>
            <a href="{url_for('users')}">Usuários</a>
            <a href="{url_for('contracts')}">Contratos</a>
            <a href="{url_for('finance')}">Financeiro</a>
            """

        if usuario.role == ROLE_MASTER:
            links += f"""
            <a href="{url_for('audit_page')}">Auditoria</a>
            """

        links += f"""
        <a href="{url_for('change_password')}">Alterar senha</a>
        <a href="{url_for('logout')}">Sair</a>
        """

    mensagens = ""

    for categoria, mensagem in __import__(
        "flask"
    ).get_flashed_messages(with_categories=True):
        mensagens += (
            f'<div class="flash {safe_html(categoria)}">'
            f'{safe_html(mensagem)}</div>'
        )

    return f"""
    <!DOCTYPE html>
    <html lang="pt-BR">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport"
            content="width=device-width, initial-scale=1">

      <meta name="theme-color" content="#101a2d">
      <meta name="description"
            content="Vértika Lead Hunter">

      <link rel="manifest"
            href="{url_for('pwa_manifest')}">

      <title>{safe_html(titulo)} | Vértika Lead Hunter</title>

      <style>
        * {{
          box-sizing: border-box;
        }}

        body {{
          margin: 0;
          padding: 0;
          background: #080d18;
          color: #e9eef8;
          font-family: Arial, sans-serif;
          font-size: 15px;
        }}

        header {{
          background: #101a2d;
          border-bottom: 1px solid #243653;
          padding: 16px 22px;
          display: flex;
          justify-content: space-between;
          align-items: center;
          flex-wrap: wrap;
          gap: 12px;
        }}

        header h1 {{
          margin: 0;
          font-size: 20px;
          color: #69b7ff;
        }}

        nav {{
          display: flex;
          flex-wrap: wrap;
          gap: 8px;
        }}

        nav a {{
          color: #dce8f8;
          text-decoration: none;
          padding: 8px 10px;
          border-radius: 7px;
          background: #1a2942;
          font-size: 13px;
        }}

        nav a:hover {{
          background: #25466f;
        }}

        main {{
          width: min(1200px, 94%);
          margin: 25px auto;
        }}

        h2 {{
          color: #77bdff;
        }}

        .panel {{
          background: #111d31;
          border: 1px solid #263b5b;
          border-radius: 12px;
          padding: 20px;
          margin-bottom: 18px;
          overflow-x: auto;
        }}

        .grid {{
          display: grid;
          grid-template-columns:
            repeat(auto-fit, minmax(180px, 1fr));
          gap: 14px;
        }}

        .metric {{
          background: #162640;
          border: 1px solid #2c4568;
          padding: 18px;
          border-radius: 10px;
        }}

        .metric strong {{
          display: block;
          font-size: 26px;
          color: #70bbff;
          margin-top: 8px;
        }}

        label {{
          display: block;
          margin-top: 13px;
          margin-bottom: 6px;
          font-weight: bold;
        }}

        input, select, textarea {{
          width: 100%;
          padding: 11px;
          border-radius: 7px;
          border: 1px solid #344d70;
          background: #091426;
          color: white;
          font-size: 15px;
        }}

        textarea {{
          min-height: 100px;
          resize: vertical;
        }}

        input[type="checkbox"] {{
          width: auto;
          margin-right: 7px;
        }}

        button, .btn {{
          display: inline-block;
          border: 0;
          background: #1675d1;
          color: white;
          padding: 11px 16px;
          border-radius: 7px;
          cursor: pointer;
          text-decoration: none;
          margin-top: 14px;
          font-size: 14px;
        }}

        button:hover, .btn:hover {{
          background: #258ce9;
        }}

        table {{
          width: 100%;
          border-collapse: collapse;
          min-width: 650px;
        }}

        th, td {{
          padding: 11px;
          text-align: left;
          border-bottom: 1px solid #263b5b;
        }}

        th {{
          color: #83c4ff;
          background: #162640;
        }}

        .flash {{
          background: #263b5b;
          padding: 12px;
          margin-bottom: 12px;
          border-radius: 7px;
        }}

        .flash.error {{
          background: #612d36;
        }}

        .flash.success {{
          background: #174b3d;
        }}

        .muted {{
          color: #a9b8cc;
        }}

        .login-box {{
          max-width: 440px;
          margin: 50px auto;
        }}

        .password-wrap {{
          position: relative;
        }}

        .password-wrap input {{
          padding-right: 65px;
        }}

        .password-wrap button {{
          position: absolute;
          right: 5px;
          top: -7px;
          padding: 7px;
          background: transparent;
          color: #9dcfff;
        }}

        footer {{
          text-align: center;
          color: #7f91aa;
          padding: 25px;
          font-size: 12px;
        }}

        @media(max-width: 600px) {{
          header {{
            align-items: flex-start;
            flex-direction: column;
          }}

          nav {{
            width: 100%;
          }}

          nav a {{
            font-size: 12px;
          }}

          .panel {{
            padding: 14px;
          }}
        }}
      </style>
    </head>

    <body>

      <header>
        <h1>VÉRTIKA LEAD HUNTER</h1>
        <nav>
          {links}
        </nav>
      </header>

      <main>
        {mensagens}
        <h2>{safe_html(titulo)}</h2>
        {conteudo}
      </main>

      <footer>
        {BRAND_NAME} · {APP_NAME}
      </footer>

      <script>
        function togglePassword(id, button) {{
          const campo = document.getElementById(id);

          if (!campo) return;

          if (campo.type === "password") {{
            campo.type = "text";
            button.textContent = "Ocultar";
          }} else {{
            campo.type = "password";
            button.textContent = "Mostrar";
          }}
        }}

        if ("serviceWorker" in navigator) {{
          window.addEventListener("load", function() {{
            navigator.serviceWorker.register(
              "/service-worker.js"
            ).catch(function(error) {{
              console.error(
                "Falha ao registrar service worker:",
                error
              );
            }});
          }});
        }}
      </script>

    </body>
    </html>
    """


# ------------------------------------------------------------
# PÁGINA INICIAL
# ------------------------------------------------------------

@app.route("/")
def home():
    if current_user():
        return redirect(url_for("dashboard"))

    conteudo = f"""
    <section class="panel login-box">
      <h3>Vértika Lead Hunter</h3>

      <p class="muted">
        Plataforma inteligente de captação e gestão de leads.
      </p>

      <a class="btn" href="{url_for('login')}">
        Acessar plataforma
      </a>

      <a class="btn" href="{url_for('public_interest')}">
        Tenho interesse
      </a>
    </section>
    """

    return page("Bem-vindo", conteudo)


# ------------------------------------------------------------
# FORMULÁRIO PÚBLICO DE INTERESSE
# ------------------------------------------------------------

@app.route("/interesse", methods=["GET", "POST"])
def public_interest():

    if request.method == "POST":
        nome = clean_text(
            request.form.get("nome"),
            180
        )

        telefone = normalize_phone(
            request.form.get("telefone")
        )

        email = clean_text(
            request.form.get("email"),
            180
        ).lower()

        modalidade = clean_text(
            request.form.get("modalidade"),
            80
        )

        descricao = clean_text(
            request.form.get("descricao"),
            2000
        )

        consent_contact = (
            request.form.get("consent_contact") == "on"
        )

        consent_share = (
            request.form.get("consent_share") == "on"
        )

        if not nome or not telefone:
            flash(
                "Informe seu nome e telefone.",
                "error"
            )

            return redirect(url_for("public_interest"))

        if not consent_contact:
            flash(
                "É necessário autorizar o contato para enviar.",
                "error"
            )

            return redirect(url_for("public_interest"))

        if modalidade and modalidade not in LEAD_MODALITIES:
            flash(
                "Modalidade inválida.",
                "error"
            )

            return redirect(url_for("public_interest"))

        duplicado = Lead.query.filter(
            Lead.phone == telefone,
            Lead.company_id.is_(None)
        ).first()

        if duplicado:
            flash(
                "Já recebemos um cadastro com esse telefone.",
                "error"
            )

            return redirect(url_for("public_interest"))

        lead = Lead(
            company_id=None,
            assigned_user_id=None,
            name=nome,
            phone=telefone,
            email=email,
            modality=modalidade,
            interest=descricao,
            status="Novo",
            consent_contact=True,
            consent_share=consent_share,
            consent_at=utc_now(),
            source="Formulário público"
        )

        db.session.add(lead)
        db.session.commit()

        audit(
            "Novo lead recebido pelo formulário público"
        )

        flash(
            "Recebemos seu interesse. Obrigado!",
            "success"
        )

        return redirect(url_for("home"))

    opcoes = "".join(
        f'<option value="{safe_html(item)}">'
        f'{safe_html(item)}</option>'
        for item in LEAD_MODALITIES
    )

    conteudo = f"""
    <section class="panel">
      <h3>Conheça nossas soluções</h3>

      <p>
        Preencha os dados para que nossa equipe possa
        entender seu interesse.
      </p>

      <form method="POST">

        <input type="hidden"
               name="csrf_token"
               value="{generate_csrf()}">

        <label>Nome completo</label>
        <input name="nome"
               maxlength="180"
               required>

        <label>Telefone / WhatsApp</label>
        <input name="telefone"
               type="tel"
               maxlength="30"
               required>

        <label>E-mail</label>
        <input name="email"
               type="email"
               maxlength="180">

        <label>Tipo de contrato</label>
        <select name="modalidade">
          <option value="">Selecione</option>
          {opcoes}
        </select>

        <label>Conte um pouco sobre seu interesse</label>
        <textarea name="descricao"
                  maxlength="2000"></textarea>

        <p>
          <label>
            <input type="checkbox"
                   name="consent_contact"
                   required>
            Autorizo o contato da equipe Vértika
            sobre minha solicitação.
          </label>
        </p>

        <p>
          <label>
            <input type="checkbox"
                   name="consent_share">
            Autorizo o compartilhamento dos meus dados
            com empresas parceiras para atendimento
            da minha solicitação.
          </label>
        </p>

        <button type="submit">
          Enviar solicitação
        </button>

      </form>
    </section>
    """

    return page("Tenho interesse", conteudo)


# ------------------------------------------------------------
# LOGIN
# ------------------------------------------------------------

@app.route("/login", methods=["GET", "POST"])
def login():

    if current_user():
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        email = clean_text(
            request.form.get("email"),
            180
        ).lower()

        senha = request.form.get("senha", "")

        usuario = User.query.filter(
            func.lower(User.email) == email,
            User.active.is_(True)
        ).first()

        if (
            not usuario
            or not check_password_hash(
                usuario.password_hash,
                senha
            )
        ):
            flash(
                "Usuário ou senha inválidos.",
                "error"
            )

        else:
            session.clear()

            session["user_id"] = usuario.id
            session.permanent = True

            audit("Login realizado")

            return redirect(url_for("dashboard"))

    conteudo = f"""
    <section class="panel login-box">

      <h3>Acesso à plataforma</h3>

      <form method="POST">

        <input type="hidden"
               name="csrf_token"
               value="{generate_csrf()}">

        <label>E-mail</label>
        <input type="email"
               name="email"
               autocomplete="username"
               required>

        <label>Senha</label>

        <div class="password-wrap">
          <input id="senha_login"
                 type="password"
                 name="senha"
                 autocomplete="current-password"
                 required>

          <button type="button"
                  onclick="togglePassword(
                    'senha_login', this
                  )">
            Mostrar
          </button>
        </div>

        <button type="submit">
          Entrar
        </button>

      </form>

      <p>
        <a href="{url_for('forgot_password')}">
          Esqueci minha senha
        </a>
      </p>

    </section>
    """

    return page("Login", conteudo)


# ------------------------------------------------------------
# SAIR
# ------------------------------------------------------------

@app.route("/sair")
@login_required
def logout():
    session.clear()

    flash(
        "Você saiu da plataforma.",
        "success"
    )

    return redirect(url_for("login"))


# ------------------------------------------------------------
# ESQUECI MINHA SENHA
# ------------------------------------------------------------

@app.route("/esqueci-senha", methods=["GET", "POST"])
def forgot_password():

    if request.method == "POST":
        email = clean_text(
            request.form.get("email"),
            180
        ).lower()

        usuario = User.query.filter(
            func.lower(User.email) == email,
            User.active.is_(True)
        ).first()

        if usuario:
            token = password_serializer().dumps(
                usuario.id,
                salt="password-reset"
            )

            link = url_for(
                "reset_password",
                token=token,
                _external=True
            )

            mensagem = f"""
Olá, {usuario.name}.

Recebemos uma solicitação de recuperação de senha.

Acesse o link abaixo para cadastrar uma nova senha:

{link}

O link expira em 30 minutos.

Se você não solicitou esta alteração, ignore esta mensagem.
"""

            send_email(
                usuario.email,
                "Recuperação de senha - Vértika Lead Hunter",
                mensagem
            )

        flash(
            "Se o e-mail estiver cadastrado, "
            "você receberá as instruções de recuperação.",
            "success"
        )

        return redirect(url_for("login"))

    conteudo = f"""
    <section class="panel login-box">

      <form method="POST">

        <input type="hidden"
               name="csrf_token"
               value="{generate_csrf()}">

        <label>E-mail cadastrado</label>

        <input type="email"
               name="email"
               required>

        <button type="submit">
          Enviar recuperação
        </button>

      </form>

    </section>
    """

    return page("Recuperar senha", conteudo)


# ------------------------------------------------------------
# REDEFINIR SENHA
# ------------------------------------------------------------

@app.route(
    "/redefinir-senha/<token>",
    methods=["GET", "POST"]
)
def reset_password(token):

    try:
        user_id = password_serializer().loads(
            token,
            salt="password-reset",
            max_age=1800
        )

    except SignatureExpired:
        flash(
            "O link expirou. Solicite uma nova recuperação.",
            "error"
        )

        return redirect(url_for("forgot_password"))

    except BadSignature:
        flash(
            "Link de recuperação inválido.",
            "error"
        )

        return redirect(url_for("forgot_password"))

    usuario = db.session.get(User, user_id)

    if not usuario or not usuario.active:
        flash(
            "Usuário não encontrado ou bloqueado.",
            "error"
        )

        return redirect(url_for("login"))

    if request.method == "POST":
        nova_senha = request.form.get(
            "nova_senha",
            ""
        )

        confirmar = request.form.get(
            "confirmar",
            ""
        )

        if len(nova_senha) < 10:
            flash(
                "A senha deve ter pelo menos 10 caracteres.",
                "error"
            )

        elif nova_senha != confirmar:
            flash(
                "As senhas não conferem.",
                "error"
            )

        else:
            usuario.password_hash = generate_password_hash(
                nova_senha
            )

            db.session.commit()

            audit(
                "Senha redefinida por recuperação"
            )

            flash(
                "Senha alterada. Faça login novamente.",
                "success"
            )

            return redirect(url_for("login"))

    conteudo = f"""
    <section class="panel login-box">

      <form method="POST">

        <input type="hidden"
               name="csrf_token"
               value="{generate_csrf()}">

        <label>Nova senha</label>

        <div class="password-wrap">
          <input id="nova_senha"
                 type="password"
                 name="nova_senha"
                 minlength="10"
                 required>

          <button type="button"
                  onclick="togglePassword(
                    'nova_senha', this
                  )">
            Mostrar
          </button>
        </div>

        <label>Confirmar senha</label>

        <input type="password"
               name="confirmar"
               minlength="10"
               required>

        <button type="submit">
          Salvar nova senha
        </button>

      </form>

    </section>
    """

    return page("Nova senha", conteudo)


# ------------------------------------------------------------
# PAINEL PRINCIPAL
# ------------------------------------------------------------

@app.route("/painel")
@login_required
def dashboard():

    usuario = current_user()

    consulta = visible_leads_query()

    total_leads = consulta.count()

    novos = consulta.filter(
        Lead.status == "Novo"
    ).count()

    contato = consulta.filter(
        Lead.status == "Em contato"
    ).count()

    qualificados = consulta.filter(
        Lead.status == "Qualificado"
    ).count()

    propostas = consulta.filter(
        Lead.status == "Proposta"
    ).count()

    convertidos = consulta.filter(
        Lead.status == "Convertido"
    ).count()

    perdidos = consulta.filter(
        Lead.status == "Perdido"
    ).count()

    if usuario.role == ROLE_MASTER:
        total_empresas = Company.query.count()
        total_usuarios = User.query.count()

    else:
        total_empresas = 1 if usuario.company_id else 0

        total_usuarios = User.query.filter_by(
            company_id=usuario.company_id
        ).count()

    conteudo = f"""
    <section class="grid">

      <div class="metric">
        Total de leads
        <strong>{total_leads}</strong>
      </div>

      <div class="metric">
        Novos
        <strong>{novos}</strong>
      </div>

      <div class="metric">
        Em contato
        <strong>{contato}</strong>
      </div>

      <div class="metric">
        Qualificados
        <strong>{qualificados}</strong>
      </div>

      <div class="metric">
        Propostas
        <strong>{propostas}</strong>
      </div>

      <div class="metric">
        Convertidos
        <strong>{convertidos}</strong>
      </div>

      <div class="metric">
        Perdidos
        <strong>{perdidos}</strong>
      </div>

      <div class="metric">
        Usuários
        <strong>{total_usuarios}</strong>
      </div>

      <div class="metric">
        Empresas
        <strong>{total_empresas}</strong>
      </div>

    </section>

    <section class="panel">
      <h3>Resumo da operação</h3>

      <p>
        Olá, {safe_html(usuario.name)}.
      </p>

      <p class="muted">
        Perfil: {safe_html(usuario.role)}
      </p>

      <a class="btn"
         href="{url_for('leads')}">
        Acessar leads
      </a>
    </section>

    <script>
      setTimeout(function() {{
        window.location.reload();
      }}, 60000);
    </script>
    """

    return page("Painel executivo", conteudo)


# ============================================================
# FIM DA PARTE 2/4
# A PARTE 3 CONTINUA NO MESMO ARQUIVO.
# ============================================================
# ============================================================
# VÉRTIKA LEAD HUNTER
# PARTE 3/4 — LEADS, EMPRESAS, USUÁRIOS E FINANCEIRO
# ============================================================


# ------------------------------------------------------------
# FUNÇÕES AUXILIARES DE PERMISSÃO E DADOS
# ------------------------------------------------------------

def lh_columns(model):
    return {
        column.name
        for column in inspect(model).columns
    }


def lh_set(obj, possible_names, value):
    for name in possible_names:
        if hasattr(obj, name):
            setattr(obj, name, value)
            return True
    return False


def lh_value(obj, possible_names, default=""):
    for name in possible_names:
        if hasattr(obj, name):
            value = getattr(obj, name)
            if value is not None:
                return value
    return default


def lh_check_company(company_id):
    usuario = current_user()

    if not usuario:
        return False

    if usuario.role == ROLE_MASTER:
        return True

    return usuario.company_id == company_id


def lh_forbidden(error=None):
    return (
        page(
            "Acesso negado",
            """
            <section class="panel">
              <h3>Você não tem permissão para acessar este recurso.</h3>
              <a class="btn" href="/painel">Voltar ao painel</a>
            </section>
            """
        ),
        403
    )


def lh_safe_filename(nome):
    nome = clean_text(nome, 100)

    return "".join(
        char for char in nome
        if char.isalnum() or char in "-_"
    ) or "exportacao"


def lh_csv_safe(value):
    texto = str(value if value is not None else "")

    if texto.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + texto

    return texto


def lh_user_options(company_id):
    return User.query.filter_by(
        company_id=company_id,
        active=True
    ).order_by(User.name.asc()).all()


def lh_assign_lead(lead, user_id):
    if not user_id:
        lead.assigned_user_id = None
        return True

    usuario = db.session.get(User, user_id)

    if not usuario or not usuario.active:
        return False

    if usuario.company_id != lead.company_id:
        return False

    lead.assigned_user_id = usuario.id
    return True


# ------------------------------------------------------------
# LISTAGEM DE LEADS
# ------------------------------------------------------------

@app.route("/leads")
@login_required
def leads():

    consulta = visible_leads_query()

    busca = clean_text(
        request.args.get("q"),
        120
    )

    status = clean_text(
        request.args.get("status"),
        40
    )

    modalidade = clean_text(
        request.args.get("modalidade"),
        80
    )

    if busca:
        termo = f"%{busca}%"

        consulta = consulta.filter(
            or_(
                Lead.name.ilike(termo),
                Lead.phone.ilike(termo),
                Lead.email.ilike(termo)
            )
        )

    if status in LEAD_STATUSES:
        consulta = consulta.filter(
            Lead.status == status
        )

    if modalidade in LEAD_MODALITIES:
        consulta = consulta.filter(
            Lead.modality == modalidade
        )

    registros = consulta.order_by(
        Lead.created_at.desc()
    ).limit(500).all()

    linhas = ""

    for lead in registros:
        linhas += f"""
        <tr>
          <td>{lead.id}</td>
          <td>{safe_html(lead.name)}</td>
          <td>{safe_html(lead.phone)}</td>
          <td>{safe_html(lead.modality)}</td>
          <td>{safe_html(lead.status)}</td>
          <td>
            <a class="btn"
               href="{url_for('lead_detail', lead_id=lead.id)}">
              Abrir
            </a>
          </td>
        </tr>
        """

    if not linhas:
        linhas = """
        <tr>
          <td colspan="6">Nenhum lead encontrado.</td>
        </tr>
        """

    status_options = "".join(
        f'<option value="{safe_html(item)}" '
        f'{"selected" if item == status else ""}>'
        f'{safe_html(item)}</option>'
        for item in LEAD_STATUSES
    )

    modalidade_options = "".join(
        f'<option value="{safe_html(item)}" '
        f'{"selected" if item == modalidade else ""}>'
        f'{safe_html(item)}</option>'
        for item in LEAD_MODALITIES
    )

    conteudo = f"""
    <section class="panel">

      <form method="GET">

        <label>Pesquisar</label>
        <input name="q"
               value="{safe_html(busca)}"
               placeholder="Nome, telefone ou e-mail">

        <label>Status</label>
        <select name="status">
          <option value="">Todos</option>
          {status_options}
        </select>

        <label>Modalidade</label>
        <select name="modalidade">
          <option value="">Todas</option>
          {modalidade_options}
        </select>

        <button type="submit">Filtrar</button>

      </form>

      <p>
        <a class="btn" href="{url_for('export_leads_csv')}">
          Exportar CSV
        </a>

        <a class="btn" href="{url_for('export_leads_xlsx')}">
          Exportar Excel
        </a>
      </p>

      <p class="muted">
        Exibindo até 500 registros.
      </p>

      <table>
        <thead>
          <tr>
            <th>ID</th>
            <th>Nome</th>
            <th>Telefone</th>
            <th>Modalidade</th>
            <th>Status</th>
            <th>Ação</th>
          </tr>
        </thead>

        <tbody>
          {linhas}
        </tbody>
      </table>

    </section>
    """

    return page("Gestão de leads", conteudo)


# ------------------------------------------------------------
# DETALHES E EDIÇÃO DE LEAD
# ------------------------------------------------------------

@app.route(
    "/leads/<int:lead_id>",
    methods=["GET", "POST"]
)
@login_required
def lead_detail(lead_id):

    lead = db.session.get(Lead, lead_id)

    if not lead:
        abort(404)

    if lead not in visible_leads_query().all():
        return lh_forbidden()

    usuario_atual = current_user()

    if request.method == "POST":

        nome = clean_text(
            request.form.get("name"),
            180
        )

        telefone = normalize_phone(
            request.form.get("phone")
        )

        email = clean_text(
            request.form.get("email"),
            180
        ).lower()

        status = clean_text(
            request.form.get("status"),
            40
        )

        modalidade = clean_text(
            request.form.get("modality"),
            80
        )

        interesse = clean_text(
            request.form.get("interest"),
            2000
        )

        if not nome or not telefone:
            flash(
                "Nome e telefone são obrigatórios.",
                "error"
            )

            return redirect(
                url_for("lead_detail", lead_id=lead.id)
            )

        if status not in LEAD_STATUSES:
            flash("Status inválido.", "error")
            return redirect(
                url_for("lead_detail", lead_id=lead.id)
            )

        if modalidade and modalidade not in LEAD_MODALITIES:
            flash("Modalidade inválida.", "error")
            return redirect(
                url_for("lead_detail", lead_id=lead.id)
            )

        lead.name = nome
        lead.phone = telefone
        lead.email = email
        lead.status = status
        lead.modality = modalidade
        lead.interest = interesse
        lead.updated_at = utc_now()

        if usuario_atual.role in [ROLE_MASTER, ROLE_ADMIN]:
            responsavel_id = request.form.get(
                "assigned_user_id",
                ""
            )

            if responsavel_id:
                try:
                    responsavel_id = int(responsavel_id)
                except (ValueError, TypeError):
                    flash("Responsável inválido.", "error")
                    return redirect(
                        url_for("lead_detail", lead_id=lead.id)
                    )

                responsavel = db.session.get(
                    User,
                    responsavel_id
                )

                if (
                    not responsavel
                    or not responsavel.active
                    or responsavel.company_id != lead.company_id
                ):
                    flash(
                        "Responsável deve pertencer à mesma empresa.",
                        "error"
                    )
                    return redirect(
                        url_for("lead_detail", lead_id=lead.id)
                    )

                lead.assigned_user_id = responsavel.id

            else:
                lead.assigned_user_id = None

        try:
            db.session.commit()

            audit(
                f"Lead {lead.id} atualizado"
            )

            flash(
                "Lead atualizado com sucesso.",
                "success"
            )

        except Exception:
            db.session.rollback()
            app.logger.exception("Erro ao atualizar lead")

            flash(
                "Não foi possível atualizar o lead.",
                "error"
            )

        return redirect(
            url_for("lead_detail", lead_id=lead.id)
        )

    responsaveis = []

    if usuario_atual.role in [ROLE_MASTER, ROLE_ADMIN]:
        if lead.company_id:
            responsaveis = lh_user_options(
                lead.company_id
            )

    responsavel_options = """
    <option value="">Sem responsável</option>
    """

    for responsavel in responsaveis:
        selecionado = (
            "selected"
            if lead.assigned_user_id == responsavel.id
            else ""
        )

        responsavel_options += f"""
        <option value="{responsavel.id}" {selecionado}>
          {safe_html(responsavel.name)}
        </option>
        """

    campo_responsavel = ""

    if usuario_atual.role in [ROLE_MASTER, ROLE_ADMIN]:
        campo_responsavel = f"""
        <label>Responsável</label>
        <select name="assigned_user_id">
          {responsavel_options}
        </select>
        """

    status_options = "".join(
        f'<option value="{safe_html(item)}" '
        f'{"selected" if lead.status == item else ""}>'
        f'{safe_html(item)}</option>'
        for item in LEAD_STATUSES
    )

    modalidade_options = "".join(
        f'<option value="{safe_html(item)}" '
        f'{"selected" if lead.modality == item else ""}>'
        f'{safe_html(item)}</option>'
        for item in LEAD_MODALITIES
    )

    conteudo = f"""
    <section class="panel">

      <form method="POST">

        <input type="hidden"
               name="csrf_token"
               value="{generate_csrf()}">

        <label>Nome</label>
        <input name="name"
               maxlength="180"
               value="{safe_html(lead.name)}"
               required>

        <label>Telefone</label>
        <input name="phone"
               value="{safe_html(lead.phone)}"
               required>

        <label>E-mail</label>
        <input name="email"
               type="email"
               value="{safe_html(lead.email)}">

        <label>Modalidade</label>
        <select name="modality">
          <option value="">Selecione</option>
          {modalidade_options}
        </select>

        <label>Interesse / Observações</label>
        <textarea name="interest">{safe_html(lead.interest)}</textarea>

        <label>Status</label>
        <select name="status">
          {status_options}
        </select>

        {campo_responsavel}

        <button type="submit">
          Salvar alterações
        </button>

      </form>

      <p class="muted">
        Origem: {safe_html(lead.source)}
      </p>

      <p class="muted">
        Autorização de contato:
        {"Sim" if lead.consent_contact else "Não"}
      </p>

      <p class="muted">
        Autorização de compartilhamento:
        {"Sim" if lead.consent_share else "Não"}
      </p>

      <a class="btn" href="{url_for('leads')}">
        Voltar aos leads
      </a>

    </section>
    """

    return page(
        f"Lead #{lead.id}",
        conteudo
    )


# ------------------------------------------------------------
# EXPORTAÇÃO CSV
# ------------------------------------------------------------

@app.route("/leads/exportar.csv")
@login_required
def export_leads_csv():

    registros = visible_leads_query().order_by(
        Lead.created_at.desc()
    ).all()

    saida = io.StringIO()
    escritor = csv.writer(saida)

    escritor.writerow([
        "ID",
        "Nome",
        "Telefone",
        "E-mail",
        "Modalidade",
        "Status",
        "Interesse",
        "Origem",
        "Data de criação"
    ])

    for lead in registros:
        escritor.writerow([
            lh_csv_safe(lead.id),
            lh_csv_safe(lead.name),
            lh_csv_safe(lead.phone),
            lh_csv_safe(lead.email),
            lh_csv_safe(lead.modality),
            lh_csv_safe(lead.status),
            lh_csv_safe(lead.interest),
            lh_csv_safe(lead.source),
            lh_csv_safe(lead.created_at)
        ])

    resposta = Response(
        "\ufeff" + saida.getvalue(),
        mimetype="text/csv"
    )

    resposta.headers["Content-Disposition"] = (
        "attachment; filename=vertika_leads.csv"
    )

    audit("Exportação de leads em CSV")

    return resposta


# ------------------------------------------------------------
# EXPORTAÇÃO EXCEL
# ------------------------------------------------------------

@app.route("/leads/exportar.xlsx")
@login_required
def export_leads_xlsx():

    registros = visible_leads_query().order_by(
        Lead.created_at.desc()
    ).all()

    arquivo = Workbook()
    planilha = arquivo.active
    planilha.title = "Leads"

    planilha.append([
        "ID",
        "Nome",
        "Telefone",
        "E-mail",
        "Modalidade",
        "Status",
        "Interesse",
        "Origem",
        "Data de criação"
    ])

    for lead in registros:
        valores = [
            lead.id,
            lead.name,
            lead.phone,
            lead.email,
            lead.modality,
            lead.status,
            lead.interest,
            lead.source,
            str(lead.created_at or "")
        ]

        linha = []

        for valor in valores:
            texto = lh_csv_safe(valor)
            linha.append(texto)

        planilha.append(linha)

    for coluna in planilha.columns:
        letra = coluna[0].column_letter
        largura = max(
            len(str(celula.value or ""))
            for celula in coluna
        )

        planilha.column_dimensions[letra].width = min(
            largura + 3,
            45
        )

    memoria = io.BytesIO()
    arquivo.save(memoria)
    memoria.seek(0)

    audit("Exportação de leads em Excel")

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

@app.route(
    "/leads/importar",
    methods=["GET", "POST"]
)
@login_required
def import_leads():

    usuario_atual = current_user()

    if request.method == "POST":

        arquivo = request.files.get("arquivo")

        if not arquivo or not arquivo.filename:
            flash("Selecione um arquivo.", "error")
            return redirect(url_for("import_leads"))

        extensao = arquivo.filename.rsplit(
            ".",
            1
        )[-1].lower()

        registros = []

        try:
            if extensao == "csv":
                conteudo = arquivo.read().decode(
                    "utf-8-sig"
                )

                amostra = conteudo[:4096]

                try:
                    dialeto = csv.Sniffer().sniff(
                        amostra,
                        delimiters=";,\t"
                    )
                except csv.Error:
                    dialeto = csv.excel

                leitor = csv.DictReader(
                    io.StringIO(conteudo),
                    dialect=dialeto
                )

                registros = list(leitor)

            elif extensao in ["xlsx", "xlsm"]:
                planilha = load_workbook(
                    arquivo,
                    read_only=True,
                    data_only=True
                )

                aba = planilha.active

                cabecalhos = [
                    str(c.value or "").strip().lower()
                    for c in next(aba.iter_rows())
                ]

                for linha in aba.iter_rows(
                    min_row=2,
                    values_only=True
                ):
                    registros.append(
                        dict(zip(cabecalhos, linha))
                    )

                    if len(registros) >= 5000:
                        break

            else:
                flash(
                    "Formato inválido. Envie CSV ou XLSX.",
                    "error"
                )

                return redirect(url_for("import_leads"))

            importados = 0
            duplicados = 0
            invalidos = 0

            for linha in registros:

                dados = {
                    str(chave or "").strip().lower(): valor
                    for chave, valor in linha.items()
                }

                nome = clean_text(
                    dados.get("nome")
                    or dados.get("name"),
                    180
                )

                telefone = normalize_phone(
                    dados.get("telefone")
                    or dados.get("phone")
                    or dados.get("celular")
                )

                email = clean_text(
                    dados.get("email"),
                    180
                ).lower()

                modalidade = clean_text(
                    dados.get("modalidade")
                    or dados.get("modality"),
                    80
                )

                interesse = clean_text(
                    dados.get("interesse")
                    or dados.get("observacoes")
                    or dados.get("observações")
                    or dados.get("descricao"),
                    2000
                )

                if not nome or not telefone:
                    invalidos += 1
                    continue

                if modalidade not in LEAD_MODALITIES:
                    modalidade = "Outro"

                duplicado_query = Lead.query.filter(
                    Lead.phone == telefone
                )

                if usuario_atual.role != ROLE_MASTER:
                    duplicado_query = duplicado_query.filter(
                        Lead.company_id == usuario_atual.company_id
                    )

                if duplicado_query.first():
                    duplicados += 1
                    continue

                lead = Lead(
                    company_id=usuario_atual.company_id,
                    assigned_user_id=(
                        usuario_atual.id
                        if usuario_atual.role == ROLE_COLLABORATOR
                        else None
                    ),
                    name=nome,
                    phone=telefone,
                    email=email,
                    modality=modalidade,
                    interest=interesse,
                    status="Novo",
                    consent_contact=False,
                    consent_share=False,
                    source="Importação"
                )

                db.session.add(lead)
                importados += 1

            db.session.commit()

            audit(
                f"Importação de leads: {importados} registros"
            )

            flash(
                f"Importados: {importados} | "
                f"Duplicados: {duplicados} | "
                f"Inválidos: {invalidos}",
                "success"
            )

        except Exception:
            db.session.rollback()

            app.logger.exception(
                "Erro na importação de leads"
            )

            flash(
                "Erro ao importar. Verifique o formato do arquivo.",
                "error"
            )

        return redirect(url_for("leads"))

    conteudo = f"""
    <section class="panel">

      <h3>Importar leads</h3>

      <p>
        Envie arquivos CSV ou Excel (.xlsx).
      </p>

      <p class="muted">
        Colunas aceitas: nome, telefone, email,
        modalidade, interesse.
      </p>

      <p class="muted">
        A importação não presume autorização de contato.
        Os registros importados começam sem consentimento.
      </p>

      <form method="POST"
            enctype="multipart/form-data">

        <input type="hidden"
               name="csrf_token"
               value="{generate_csrf()}">

        <label>Arquivo</label>

        <input type="file"
               name="arquivo"
               accept=".csv,.xlsx,.xlsm"
               required>

        <button type="submit">
          Importar arquivo
        </button>

      </form>

      <a class="btn" href="{url_for('leads')}">
        Voltar
      </a>

    </section>
    """

    return page("Importar leads", conteudo)


# ------------------------------------------------------------
# EMPRESAS — MASTER
# ------------------------------------------------------------

@app.route(
    "/empresas",
    methods=["GET", "POST"]
)
@login_required
@roles_required(ROLE_MASTER)
def companies():

    if request.method == "POST":

        nome = clean_text(
            request.form.get("name"),
            180
        )

        documento = clean_text(
            request.form.get("document"),
            40
        )

        email = clean_text(
            request.form.get("email"),
            180
        ).lower()

        telefone = clean_text(
            request.form.get("phone"),
            40
        )

        if not nome:
            flash("Informe o nome da empresa.", "error")
            return redirect(url_for("companies"))

        empresa = Company(
            name=nome,
            document=documento or None,
            email=email,
            phone=telefone,
            status="Ativa"
        )

        db.session.add(empresa)

        try:
            db.session.commit()
            audit(f"Empresa criada: {empresa.name}")

            flash(
                "Empresa cadastrada com sucesso.",
                "success"
            )

        except Exception:
            db.session.rollback()

            flash(
                "Não foi possível cadastrar. "
                "Verifique se o documento já existe.",
                "error"
            )

        return redirect(url_for("companies"))

    registros = Company.query.order_by(
        Company.created_at.desc()
    ).all()

    linhas = ""

    for empresa in registros:
        linhas += f"""
        <tr>
          <td>{empresa.id}</td>
          <td>{safe_html(empresa.name)}</td>
          <td>{safe_html(empresa.email)}</td>
          <td>{safe_html(empresa.phone)}</td>
          <td>{safe_html(empresa.status)}</td>
        </tr>
        """

    if not linhas:
        linhas = """
        <tr>
          <td colspan="5">Nenhuma empresa cadastrada.</td>
        </tr>
        """

    conteudo = f"""
    <section class="panel">

      <h3>Cadastrar empresa</h3>

      <form method="POST">

        <input type="hidden"
               name="csrf_token"
               value="{generate_csrf()}">

        <label>Nome da empresa</label>
        <input name="name" required>

        <label>CNPJ / Documento</label>
        <input name="document">

        <label>E-mail</label>
        <input name="email" type="email">

        <label>Telefone</label>
        <input name="phone">

        <button type="submit">
          Cadastrar empresa
        </button>

      </form>

    </section>

    <section class="panel">

      <h3>Empresas cadastradas</h3>

      <table>
        <thead>
          <tr>
            <th>ID</th>
            <th>Empresa</th>
            <th>E-mail</th>
            <th>Telefone</th>
            <th>Status</th>
          </tr>
        </thead>

        <tbody>
          {linhas}
        </tbody>
      </table>

    </section>
    """

    return page("Empresas", conteudo)


# ------------------------------------------------------------
# USUÁRIOS — MASTER E ADMINISTRADOR
# ------------------------------------------------------------

@app.route(
    "/usuarios",
    methods=["GET", "POST"]
)
@login_required
def users():

    usuario_atual = current_user()

    if usuario_atual.role not in [
        ROLE_MASTER,
        ROLE_ADMIN
    ]:
        return lh_forbidden()

    if request.method == "POST":

        nome = clean_text(
            request.form.get("name"),
            150
        )

        email = clean_text(
            request.form.get("email"),
            180
        ).lower()

        senha = request.form.get("password", "")

        empresa_id = request.form.get(
            "company_id",
            ""
        )

        papel = clean_text(
            request.form.get("role"),
            40
        )

        if not nome or not email:
            flash(
                "Nome e e-mail são obrigatórios.",
                "error"
            )
            return redirect(url_for("users"))

        if len(senha) < 10:
            flash(
                "A senha precisa ter pelo menos 10 caracteres.",
                "error"
            )
            return redirect(url_for("users"))

        existente = User.query.filter(
            func.lower(User.email) == email
        ).first()

        if existente:
            flash(
                "Este e-mail já está cadastrado.",
                "error"
            )
            return redirect(url_for("users"))

        if usuario_atual.role == ROLE_ADMIN:
            empresa_id = usuario_atual.company_id
            papel = ROLE_COLLABORATOR

        else:
            try:
                empresa_id = int(empresa_id)
            except (ValueError, TypeError):
                flash("Selecione uma empresa.", "error")
                return redirect(url_for("users"))

            empresa = db.session.get(
                Company,
                empresa_id
            )

            if not empresa:
                flash("Empresa não encontrada.", "error")
                return redirect(url_for("users"))

            if papel not in [
                ROLE_ADMIN,
                ROLE_COLLABORATOR
            ]:
                flash("Perfil inválido.", "error")
                return redirect(url_for("users"))

        novo_usuario = User(
            company_id=empresa_id,
            name=nome,
            email=email,
            password_hash=generate_password_hash(senha),
            role=papel,
            active=True
        )

        db.session.add(novo_usuario)

        try:
            db.session.commit()

            audit(
                f"Usuário criado: {email}"
            )

            flash(
                "Usuário cadastrado com sucesso.",
                "success"
            )

        except Exception:
            db.session.rollback()

            flash(
                "Não foi possível cadastrar o usuário.",
                "error"
            )

        return redirect(url_for("users"))

    if usuario_atual.role == ROLE_MASTER:
        registros = User.query.order_by(
            User.created_at.desc()
        ).all()

        empresas = Company.query.order_by(
            Company.name.asc()
        ).all()

    else:
        registros = User.query.filter_by(
            company_id=usuario_atual.company_id
        ).order_by(User.created_at.desc()).all()

        empresas = []

    linhas = ""

    for usuario in registros:
        empresa_nome = (
            usuario.company.name
            if usuario.company
            else "Vértika"
        )

        linhas += f"""
        <tr>
          <td>{usuario.id}</td>
          <td>{safe_html(usuario.name)}</td>
          <td>{safe_html(usuario.email)}</td>
          <td>{safe_html(usuario.role)}</td>
          <td>{safe_html(empresa_nome)}</td>
          <td>
            {"Ativo" if usuario.active else "Bloqueado"}
          </td>
        </tr>
        """

    empresa_options = "".join(
        f'<option value="{empresa.id}">'
        f'{safe_html(empresa.name)}</option>'
        for empresa in empresas
    )

    if usuario_atual.role == ROLE_MASTER:
        campo_empresa = f"""
        <label>Empresa</label>
        <select name="company_id" required>
          <option value="">Selecione</option>
          {empresa_options}
        </select>

        <label>Perfil</label>
        <select name="role">
          <option value="{ROLE_ADMIN}">Administrador</option>
          <option value="{ROLE_COLLABORATOR}">Colaborador</option>
        </select>
        """
    else:
        campo_empresa = """
        <p class="muted">
          O usuário será vinculado à sua empresa
          como colaborador.
        </p>
        """

    conteudo = f"""
    <section class="panel">

      <h3>Criar usuário</h3>

      <form method="POST">

        <input type="hidden"
               name="csrf_token"
               value="{generate_csrf()}">

        <label>Nome</label>
        <input name="name" required>

        <label>E-mail</label>
        <input type="email"
               name="email"
               required>

        <label>Senha inicial</label>
        <input type="password"
               name="password"
               minlength="10"
               required>

        {campo_empresa}

        <button type="submit">
          Criar usuário
        </button>

      </form>

    </section>

    <section class="panel">

      <h3>Usuários cadastrados</h3>

      <table>
        <thead>
          <tr>
            <th>ID</th>
            <th>Nome</th>
            <th>E-mail</th>
            <th>Perfil</th>
            <th>Empresa</th>
            <th>Status</th>
          </tr>
        </thead>

        <tbody>
          {linhas}
        </tbody>
      </table>

    </section>
    """

    return page("Usuários", conteudo)


# ------------------------------------------------------------
# CONTRATOS
# ------------------------------------------------------------

@app.route(
    "/contratos",
    methods=["GET", "POST"]
)
@login_required
def contracts():

    usuario_atual = current_user()

    if usuario_atual.role not in [
        ROLE_MASTER,
        ROLE_ADMIN
    ]:
        return lh_forbidden()

    if request.method == "POST":

        titulo = clean_text(
            request.form.get("title"),
            180
        )

        try:
            valor = float(
                request.form.get("value", "0").replace(",", ".")
            )
        except (ValueError, TypeError):
            valor = -1

        if not titulo or valor < 0:
            flash(
                "Informe título e valor válido.",
                "error"
            )
            return redirect(url_for("contracts"))

        if usuario_atual.role == ROLE_MASTER:
            try:
                empresa_id = int(
                    request.form.get("company_id", "")
                )
            except (ValueError, TypeError):
                flash("Selecione uma empresa.", "error")
                return redirect(url_for("contracts"))

        else:
            empresa_id = usuario_atual.company_id

        empresa = db.session.get(
            Company,
            empresa_id
        )

        if not empresa:
            flash("Empresa não encontrada.", "error")
            return redirect(url_for("contracts"))

        contrato = Contract(
            company_id=empresa_id,
            title=titulo,
            value=valor,
            start_date=parse_date(
                request.form.get("start_date")
            ),
            end_date=parse_date(
                request.form.get("end_date")
            ),
            status="Ativo",
            notes=clean_text(
                request.form.get("notes"),
                2000
            )
        )

        db.session.add(contrato)

        try:
            db.session.commit()
            audit(f"Contrato criado: {titulo}")

            flash(
                "Contrato cadastrado.",
                "success"
            )

        except Exception:
            db.session.rollback()
            flash(
                "Erro ao cadastrar contrato.",
                "error"
            )

        return redirect(url_for("contracts"))

    if usuario_atual.role == ROLE_MASTER:
        registros = Contract.query.order_by(
            Contract.created_at.desc()
        ).all()

        empresas = Company.query.order_by(
            Company.name.asc()
        ).all()

    else:
        registros = Contract.query.filter_by(
            company_id=usuario_atual.company_id
        ).order_by(Contract.created_at.desc()).all()

        empresas = []

    empresa_options = "".join(
        f'<option value="{empresa.id}">'
        f'{safe_html(empresa.name)}</option>'
        for empresa in empresas
    )

    campo_empresa = ""

    if usuario_atual.role == ROLE_MASTER:
        campo_empresa = f"""
        <label>Empresa</label>
        <select name="company_id" required>
          <option value="">Selecione</option>
          {empresa_options}
        </select>
        """

    linhas = ""

    for contrato in registros:
        linhas += f"""
        <tr>
          <td>{contrato.id}</td>
          <td>{safe_html(contrato.title)}</td>
          <td>{format_money(contrato.value)}</td>
          <td>{safe_html(contrato.status)}</td>
        </tr>
        """

    conteudo = f"""
    <section class="panel">

      <h3>Novo contrato</h3>

      <form method="POST">

        <input type="hidden"
               name="csrf_token"
               value="{generate_csrf()}">

        {campo_empresa}

        <label>Título</label>
        <input name="title" required>

        <label>Valor</label>
        <input name="value"
               type="number"
               min="0"
               step="0.01"
               required>

        <label>Início</label>
        <input name="start_date"
               type="date">

        <label>Fim</label>
        <input name="end_date"
               type="date">

        <label>Observações</label>
        <textarea name="notes"></textarea>

        <button type="submit">
          Cadastrar contrato
        </button>

      </form>

    </section>

    <section class="panel">

      <h3>Contratos</h3>

      <table>
        <thead>
          <tr>
            <th>ID</th>
            <th>Título</th>
            <th>Valor</th>
            <th>Status</th>
          </tr>
        </thead>

        <tbody>
          {linhas or "<tr><td colspan='4'>Nenhum contrato.</td></tr>"}
        </tbody>
      </table>

    </section>
    """

    return page("Contratos", conteudo)


# ------------------------------------------------------------
# FINANCEIRO
# ------------------------------------------------------------

@app.route(
    "/financeiro",
    methods=["GET", "POST"]
)
@login_required
def finance():

    usuario_atual = current_user()

    if usuario_atual.role not in [
        ROLE_MASTER,
        ROLE_ADMIN
    ]:
        return lh_forbidden()

    if request.method == "POST":

        descricao = clean_text(
            request.form.get("description"),
            180
        )

        try:
            valor = float(
                request.form.get("amount", "0").replace(",", ".")
            )
        except (ValueError, TypeError):
            valor = -1

        vencimento = parse_date(
            request.form.get("due_date", "")
        )

        if not descricao or valor < 0 or not vencimento:
            flash(
                "Informe descrição, valor e vencimento válidos.",
                "error"
            )
            return redirect(url_for("finance"))

        if usuario_atual.role == ROLE_MASTER:
            try:
                empresa_id = int(
                    request.form.get("company_id", "")
                )
            except (ValueError, TypeError):
                flash("Selecione uma empresa.", "error")
                return redirect(url_for("finance"))

        else:
            empresa_id = usuario_atual.company_id

        empresa = db.session.get(
            Company,
            empresa_id
        )

        if not empresa:
            flash("Empresa não encontrada.", "error")
            return redirect(url_for("finance"))

        fatura = Invoice(
            company_id=empresa_id,
            description=descricao,
            amount=valor,
            due_date=vencimento,
            status="Pendente"
        )

        db.session.add(fatura)

        try:
            db.session.commit()
            audit(f"Cobrança criada: {descricao}")

            flash(
                "Cobrança cadastrada.",
                "success"
            )

        except Exception:
            db.session.rollback()
            flash(
                "Erro ao cadastrar cobrança.",
                "error"
            )

        return redirect(url_for("finance"))

    if usuario_atual.role == ROLE_MASTER:
        registros = Invoice.query.order_by(
            Invoice.due_date.asc()
        ).all()

        empresas = Company.query.order_by(
            Company.name.asc()
        ).all()

    else:
        registros = Invoice.query.filter_by(
            company_id=usuario_atual.company_id
        ).order_by(Invoice.due_date.asc()).all()

        empresas = []

    empresa_options = "".join(
        f'<option value="{empresa.id}">'
        f'{safe_html(empresa.name)}</option>'
        for empresa in empresas
    )

    campo_empresa = ""

    if usuario_atual.role == ROLE_MASTER:
        campo_empresa = f"""
        <label>Empresa</label>
        <select name="company_id" required>
          <option value="">Selecione</option>
          {empresa_options}
        </select>
        """

    linhas = ""

    for fatura in registros:
        acao = ""

        if fatura.status != "Pago":
            acao = f"""
            <form method="POST"
                  action="{url_for(
                    'mark_invoice_paid',
                    invoice_id=fatura.id
                  )}">

              <input type="hidden"
                     name="csrf_token"
                     value="{generate_csrf()}">

              <button type="submit">
                Marcar como pago
              </button>

            </form>
            """

        linhas += f"""
        <tr>
          <td>{fatura.id}</td>
          <td>{safe_html(fatura.description)}</td>
          <td>{format_money(fatura.amount)}</td>
          <td>{fatura.due_date}</td>
          <td>{safe_html(fatura.status)}</td>
          <td>{acao}</td>
        </tr>
        """

    conteudo = f"""
    <section class="panel">

      <h3>Nova cobrança</h3>

      <form method="POST">

        <input type="hidden"
               name="csrf_token"
               value="{generate_csrf()}">

        {campo_empresa}

        <label>Descrição</label>
        <input name="description" required>

        <label>Valor</label>
        <input name="amount"
               type="number"
               min="0"
               step="0.01"
               required>

        <label>Vencimento</label>
        <input name="due_date"
               type="date"
               required>

        <button type="submit">
          Criar cobrança
        </button>

      </form>

    </section>

    <section class="panel">

      <h3>Contas a receber</h3>

      <table>
        <thead>
          <tr>
            <th>ID</th>
            <th>Descrição</th>
            <th>Valor</th>
            <th>Vencimento</th>
            <th>Status</th>
            <th>Ação</th>
          </tr>
        </thead>

        <tbody>
          {linhas or "<tr><td colspan='6'>Nenhuma cobrança.</td></tr>"}
        </tbody>
      </table>

    </section>
    """

    return page("Financeiro", conteudo)


# ------------------------------------------------------------
# MARCAR COBRANÇA COMO PAGA
# ------------------------------------------------------------

@app.route(
    "/financeiro/<int:invoice_id>/pagar",
    methods=["POST"]
)
@login_required
def mark_invoice_paid(invoice_id):

    usuario = current_user()

    if usuario.role not in [
        ROLE_MASTER,
        ROLE_ADMIN
    ]:
        return lh_forbidden()

    fatura = db.session.get(
        Invoice,
        invoice_id
    )

    if not fatura:
        abort(404)

    if (
        usuario.role != ROLE_MASTER
        and fatura.company_id != usuario.company_id
    ):
        return lh_forbidden()

    fatura.status = "Pago"
    fatura.paid_at = utc_now()

    db.session.commit()

    audit(
        f"Cobrança {fatura.id} marcada como paga"
    )

    flash(
        "Cobrança atualizada.",
        "success"
    )

    return redirect(url_for("finance"))


# ------------------------------------------------------------
# EXPORTAÇÃO FINANCEIRA
# ------------------------------------------------------------

@app.route("/financeiro/exportar.xlsx")
@login_required
def export_finance():

    usuario = current_user()

    if usuario.role not in [
        ROLE_MASTER,
        ROLE_ADMIN
    ]:
        return lh_forbidden()

    consulta = Invoice.query

    if usuario.role != ROLE_MASTER:
        consulta = consulta.filter_by(
            company_id=usuario.company_id
        )

    registros = consulta.order_by(
        Invoice.due_date.asc()
    ).all()

    arquivo = Workbook()
    planilha = arquivo.active
    planilha.title = "Financeiro"

    planilha.append([
        "ID",
        "Descrição",
        "Valor",
        "Vencimento",
        "Status"
    ])

    for fatura in registros:
        planilha.append([
            fatura.id,
            lh_csv_safe(fatura.description),
            fatura.amount,
            str(fatura.due_date),
            lh_csv_safe(fatura.status)
        ])

    memoria = io.BytesIO()
    arquivo.save(memoria)
    memoria.seek(0)

    audit("Exportação financeira em Excel")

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
@roles_required(ROLE_MASTER)
def audit_page():

    registros = Audit.query.order_by(
        Audit.created_at.desc()
    ).limit(500).all()

    linhas = ""

    for registro in registros:
        usuario = db.session.get(
            User,
            registro.user_id
        ) if registro.user_id else None

        nome = usuario.name if usuario else "Sistema"

        linhas += f"""
        <tr>
          <td>{registro.id}</td>
          <td>{safe_html(nome)}</td>
          <td>{safe_html(registro.action)}</td>
          <td>{safe_html(registro.created_at)}</td>
        </tr>
        """

    conteudo = f"""
    <section class="panel">

      <h3>Registro de atividades</h3>

      <table>
        <thead>
          <tr>
            <th>ID</th>
            <th>Usuário</th>
            <th>Ação</th>
            <th>Data</th>
          </tr>
        </thead>

        <tbody>
          {linhas or "<tr><td colspan='4'>Nenhum registro.</td></tr>"}
        </tbody>
      </table>

    </section>
    """

    return page("Auditoria", conteudo)


# ============================================================
# FIM DA PARTE 3/4
# A PARTE 4 CONTINUA NO MESMO ARQUIVO.
# ============================================================
# ============================================================
# VÉRTIKA LEAD HUNTER
# PARTE 4/4 — SEGURANÇA, SENHA, SAÚDE, PWA E INICIALIZAÇÃO
# ============================================================


# ------------------------------------------------------------
# ALTERAÇÃO DE SENHA COM USUÁRIO AUTENTICADO
# ------------------------------------------------------------

@app.route("/alterar-senha", methods=["GET", "POST"])
@login_required
def change_password():

    usuario = current_user()

    if request.method == "POST":

        senha_atual = request.form.get(
            "senha_atual",
            ""
        )

        nova_senha = request.form.get(
            "nova_senha",
            ""
        )

        confirmar = request.form.get(
            "confirmar",
            ""
        )

        if not check_password_hash(
            usuario.password_hash,
            senha_atual
        ):
            flash(
                "A senha atual está incorreta.",
                "error"
            )

        elif len(nova_senha) < 10:
            flash(
                "A nova senha deve ter pelo menos 10 caracteres.",
                "error"
            )

        elif nova_senha != confirmar:
            flash(
                "A confirmação da senha não confere.",
                "error"
            )

        elif nova_senha == senha_atual:
            flash(
                "Escolha uma senha diferente da atual.",
                "error"
            )

        else:
            usuario.password_hash = generate_password_hash(
                nova_senha
            )

            db.session.commit()

            session.clear()
            session["user_id"] = usuario.id
            session.permanent = True

            audit(
                "Senha alterada pelo próprio usuário"
            )

            flash(
                "Sua senha foi alterada com sucesso.",
                "success"
            )

            return redirect(url_for("dashboard"))

    conteudo = f"""
    <section class="panel">

      <form method="POST">

        <input type="hidden"
               name="csrf_token"
               value="{generate_csrf()}">

        <label>Senha atual</label>

        <div class="password-wrap">
          <input id="senha_atual"
                 type="password"
                 name="senha_atual"
                 autocomplete="current-password"
                 required>

          <button type="button"
                  onclick="togglePassword(
                    'senha_atual', this
                  )">
            Mostrar
          </button>
        </div>

        <label>Nova senha</label>

        <div class="password-wrap">
          <input id="senha_nova"
                 type="password"
                 name="nova_senha"
                 minlength="10"
                 autocomplete="new-password"
                 required>

          <button type="button"
                  onclick="togglePassword(
                    'senha_nova', this
                  )">
            Mostrar
          </button>
        </div>

        <label>Confirmar nova senha</label>

        <input type="password"
               name="confirmar"
               minlength="10"
               autocomplete="new-password"
               required>

        <button type="submit">
          Alterar senha
        </button>

      </form>

    </section>
    """

    return page(
        "Alterar minha senha",
        conteudo
    )


# ------------------------------------------------------------
# SAÚDE DO SISTEMA
# ------------------------------------------------------------

@app.route("/health")
def health():

    try:
        with db.engine.connect() as conexao:
            conexao.execute(
                sql_text("SELECT 1")
            )

        return jsonify({
            "application": APP_NAME,
            "status": "online",
            "database": "connected"
        }), 200

    except Exception:
        app.logger.exception(
            "Falha no health check"
        )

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
            conexao.execute(
                sql_text("SELECT 1")
            )

        return jsonify({
            "ready": True
        }), 200

    except Exception:
        app.logger.exception(
            "Falha na verificação de prontidão"
        )

        return jsonify({
            "ready": False
        }), 503


# ------------------------------------------------------------
# MANIFESTO PWA
# ------------------------------------------------------------

@app.route("/manifest.json")
def pwa_manifest():

    manifesto = {
        "name": APP_NAME,
        "short_name": "Lead Hunter",
        "description": (
            "Plataforma inteligente de captação e "
            "gestão de leads da Vértika."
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
# SERVICE WORKER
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

    // Não armazenar páginas privadas.
    if (
        url.pathname.startsWith("/painel") ||
        url.pathname.startsWith("/leads") ||
        url.pathname.startsWith("/usuarios") ||
        url.pathname.startsWith("/financeiro") ||
        url.pathname.startsWith("/contratos") ||
        url.pathname.startsWith("/empresas") ||
        url.pathname.startsWith("/login") ||
        url.pathname.startsWith("/auditoria")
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

@app.errorhandler(403)
def forbidden_error(error):
    return lh_forbidden(error)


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
        "Erro interno não tratado"
    )

    return page(
        "Erro interno",
        """
        <section class="panel">
          <h3>Ocorreu um erro interno.</h3>

          <p>
            Os detalhes foram registrados
            no log do servidor.
          </p>

          <a class="btn" href="/painel">
            Voltar ao painel
          </a>
        </section>
        """
    ), 500


# ------------------------------------------------------------
# INICIALIZAÇÃO DO BANCO DE DADOS
# ------------------------------------------------------------

def lh_initialize_database():

    with app.app_context():

        app.logger.info(
            "Inicializando banco Vértika Lead Hunter"
        )

        db.create_all()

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
