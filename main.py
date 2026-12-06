# ============================================================
# VÉRTIKA LEAD HUNTER
# PARTE 1/4 — BASE, CONFIGURAÇÃO, MODELOS E SEGURANÇA
# Projeto independente da Central Vértika CRM
# ============================================================

import os
import re
import csv
import io
import json
import secrets
import logging
import math
import hashlib
import hmac
import smtplib
from email.message import EmailMessage
from openpyxl import Workbook
from openpyxl.styles import Font
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from functools import wraps
from urllib.parse import urlparse

from flask import (
    Flask, request, redirect, url_for, session,
    flash, render_template_string, jsonify, Response,
    abort, make_response
)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import or_, and_, inspect, text as sql_text
from sqlalchemy.exc import SQLAlchemyError

# ------------------------------------------------------------
# CONFIGURAÇÃO
# ------------------------------------------------------------

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgres://", "postgresql://", 1
    )

if not DATABASE_URL:
    DATABASE_URL = "sqlite:///" + os.path.join(
        BASE_DIR, "lead_hunter.db"
    )

SECRET_KEY = os.getenv("SECRET_KEY", "").strip()

if not SECRET_KEY:
    if os.getenv("RENDER") or os.getenv("PRODUCTION"):
        raise RuntimeError(
            "Configure SECRET_KEY nas variáveis de ambiente."
        )
    SECRET_KEY = secrets.token_hex(32)

app = Flask(__name__)

app.config.update(
    SECRET_KEY=SECRET_KEY,
    SQLALCHEMY_DATABASE_URI=DATABASE_URL,
    SQLALCHEMY_TRACK_MODIFICATIONS=False,
    SQLALCHEMY_ENGINE_OPTIONS={
        "pool_pre_ping": True
    },
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(
        os.getenv("RENDER") or os.getenv("PRODUCTION")
    ),
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    MAX_CONTENT_LENGTH=10 * 1024 * 1024
)

db = SQLAlchemy(app)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("vertika_lead_hunter")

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

MODALITIES = [
    "Financiamento de veículos",
    "Financiamento imobiliário",
    "Empréstimo pessoal",
    "Crédito consignado"
]

# ------------------------------------------------------------
# FUNÇÕES GERAIS
# ------------------------------------------------------------

# O banco continua armazenando timestamps em UTC, sem timezone,
# para preservar compatibilidade com os registros existentes.
# A apresentação ao usuário usa sempre o fuso oficial de São Paulo.
SAO_PAULO_TZ = ZoneInfo("America/Sao_Paulo")


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def format_local_datetime(value, fmt="%d/%m/%Y %H:%M"):
    if value is None:
        return "-"
    if isinstance(value, datetime):
        # Os DateTime existentes no banco são UTC (naive).
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        value = value.astimezone(SAO_PAULO_TZ)
    return value.strftime(fmt)


def clean_text(value, limit=500):
    if value is None:
        return ""
    return str(value).strip()[:limit]


def normalize_email(value):
    return clean_text(value, 180).lower()


def normalize_phone(value):
    return re.sub(r"\D", "", clean_text(value, 30))


def money_value(value):
    try:
        raw = str(value or "0").strip()
        raw = raw.replace("R$", "").replace(" ", "")
        if "," in raw:
            raw = raw.replace(".", "").replace(",", ".")
        value = float(raw)
        # Bloqueia NaN e infinito, que poderiam passar por validações
        # comuns de valor positivo e contaminar contratos/cobranças.
        if not math.isfinite(value):
            return 0.0
        return round(value, 2)
    except (ValueError, TypeError):
        return 0.0


def format_money(value):
    try:
        return (
            "R$ "
            + f"{float(value or 0):,.2f}"
            .replace(",", "X")
            .replace(".", ",")
            .replace("X", ".")
        )
    except (ValueError, TypeError):
        return "R$ 0,00"


def safe_next_url(target):
    if not target:
        return None

    host = urlparse(request.host_url)
    test = urlparse(urlparse(target).join(host.geturl()))

    if test.scheme in ("http", "https") and test.netloc == host.netloc:
        return target

    return None


def audit(action, details="", company_id=None, user_id=None):
    try:
        entry = AuditLog(
            company_id=company_id,
            user_id=user_id,
            action=clean_text(action, 120),
            details=clean_text(details, 2000),
            ip_address=clean_text(
                request.headers.get("X-Forwarded-For")
                or request.remote_addr,
                100
            ),
            created_at=utc_now()
        )
        db.session.add(entry)
    except Exception:
        logger.exception("Falha ao registrar auditoria.")


def current_user():
    uid = session.get("uid")

    if not uid:
        return None

    try:
        return db.session.get(User, int(uid))
    except (ValueError, TypeError):
        return None


def current_company():
    user = current_user()

    if not user or not user.company_id:
        return None

    return db.session.get(Company, user.company_id)


def is_master(user=None):
    user = user or current_user()
    return bool(user and user.role == ROLE_MASTER)


def login_required(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        user = current_user()

        if not user or not user.active:
            session.clear()
            flash("Faça login para continuar.", "warning")
            return redirect(url_for("login"))

        # Empresa bloqueada suspende o acesso de seus administradores
        # e colaboradores, inclusive em sessões já abertas.
        if user.role != ROLE_MASTER:
            company = (
                db.session.get(Company, user.company_id)
                if user.company_id else None
            )
            if not company or not company.active:
                session.clear()
                flash(
                    "A empresa vinculada está bloqueada ou indisponível. "
                    "Entre em contato com o administrador.",
                    "warning"
                )
                return redirect(url_for("login"))

        # Usuários com senha provisória só podem acessar a troca de senha
        # ou encerrar a sessão antes de continuar usando o sistema.
        if (
            user.must_change_password
            and request.endpoint not in ("change_password", "logout")
        ):
            return redirect(url_for("change_password"))

        return function(*args, **kwargs)

    return wrapper


def roles_required(*roles):
    def decorator(function):
        @wraps(function)
        @login_required
        def wrapper(*args, **kwargs):
            user = current_user()

            if not user or user.role not in roles:
                abort(403)

            return function(*args, **kwargs)

        return wrapper
    return decorator


def company_scope(query, model, user=None):
    user = user or current_user()

    if not user:
        abort(401)

    if user.role == ROLE_MASTER:
        return query

    if not user.company_id:
        abort(403)

    return query.filter(model.company_id == user.company_id)


def lead_scope(query, user=None):
    user = user or current_user()

    if not user:
        abort(401)

    if user.role == ROLE_MASTER:
        return query

    if not user.company_id:
        abort(403)

    query = query.filter(Lead.company_id == user.company_id)

    if user.role == ROLE_COLLABORATOR:
        query = query.filter(Lead.assigned_user_id == user.id)

    return query


# ------------------------------------------------------------
# MODELOS DO BANCO DE DADOS
# ------------------------------------------------------------

class Company(db.Model):
    __tablename__ = "companies"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(180), nullable=False)
    document = db.Column(db.String(30), unique=True)
    email = db.Column(db.String(180))
    phone = db.Column(db.String(40))
    contact_name = db.Column(db.String(180))
    address = db.Column(db.String(300))
    trade_name = db.Column(db.String(180))
    registration_status = db.Column(db.String(80))
    main_activity = db.Column(db.String(300))

    plan_name = db.Column(db.String(100), default="Inicial")
    monthly_fee = db.Column(db.Float, default=0)
    lead_limit = db.Column(db.Integer, default=100)

    active = db.Column(db.Boolean, default=True)
    contract_status = db.Column(db.String(40), default="Pendente")
    contract_start = db.Column(db.Date)
    contract_end = db.Column(db.Date)

    created_at = db.Column(db.DateTime, default=utc_now)


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"), nullable=True
    )

    name = db.Column(db.String(180), nullable=False)
    email = db.Column(db.String(180), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)

    role = db.Column(
        db.String(40), nullable=False, default=ROLE_COLLABORATOR
    )

    active = db.Column(db.Boolean, default=True)
    must_change_password = db.Column(db.Boolean, default=False)

    last_login = db.Column(db.DateTime)
    last_seen = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utc_now)

    company = db.relationship(
        "Company",
        backref=db.backref("users", lazy=True)
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def verify_password(self, password):
        return check_password_hash(self.password_hash, password)


class Lead(db.Model):
    __tablename__ = "leads"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"), nullable=True
    )
    assigned_user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=True
    )

    name = db.Column(db.String(180), nullable=False)
    email = db.Column(db.String(180))
    phone = db.Column(db.String(40))
    state = db.Column(db.String(80))
    city = db.Column(db.String(120))
    modality = db.Column(db.String(100))
    campaign_id = db.Column(db.Integer, db.ForeignKey("campaigns.id"), nullable=True)
    source_id = db.Column(db.Integer, db.ForeignKey("lead_sources.id"), nullable=True)
    external_lead_id = db.Column(db.String(180))
    vertical = db.Column(db.String(120))
    qualification_data = db.Column(db.Text)
    quality_score = db.Column(db.Integer, default=0)

    status = db.Column(db.String(40), default="Novo")
    source = db.Column(db.String(120), default="Formulário")
    notes = db.Column(db.Text)

    consent_contact = db.Column(db.Boolean, default=False)
    consent_share = db.Column(db.Boolean, default=False)
    consent_text = db.Column(db.Text)
    consent_at = db.Column(db.DateTime)

    created_at = db.Column(db.DateTime, default=utc_now)
    updated_at = db.Column(db.DateTime, default=utc_now)

    company = db.relationship("Company")
    assigned_user = db.relationship("User")


class Campaign(db.Model):
    __tablename__ = "campaigns"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=True)
    name = db.Column(db.String(180), nullable=False)
    segment = db.Column(db.String(120), nullable=False)
    offer = db.Column(db.String(180), nullable=False)
    description = db.Column(db.Text)
    # Campo guarda metadados JSON de campanhas; precisa aceitar buscas e
    # critérios maiores que 500 caracteres sem truncar nem falhar no PostgreSQL.
    target_profile = db.Column(db.Text)
    region = db.Column(db.String(180))
    status = db.Column(db.String(30), default="Rascunho", nullable=False)
    qualification_questions = db.Column(db.Text)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=utc_now)
    updated_at = db.Column(db.DateTime, default=utc_now)


class CampaignMetric(db.Model):
    __tablename__ = "campaign_metrics"

    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey("campaigns.id"), nullable=False)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=True)
    metric_date = db.Column(db.Date, nullable=False)
    spend = db.Column(db.Float, nullable=False, default=0)
    impressions = db.Column(db.Integer, nullable=False, default=0)
    clicks = db.Column(db.Integer, nullable=False, default=0)
    reach = db.Column(db.Integer, nullable=False, default=0)
    notes = db.Column(db.Text)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=utc_now)


class DailyReport(db.Model):
    __tablename__ = "daily_reports"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=True)
    report_date = db.Column(db.Date, nullable=False)
    content_json = db.Column(db.Text, nullable=False, default="{}")
    email_status = db.Column(db.String(40), default="PENDENTE_DE_CONFIGURACAO")
    generated_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=utc_now)


class SecondBrainEntry(db.Model):
    __tablename__ = "second_brain_entries"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=True)
    title = db.Column(db.String(180), nullable=False)
    content = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(80), default="Decisão")
    source_kind = db.Column(db.String(40), default="Registro no CRM")
    visibility = db.Column(db.String(30), nullable=False, default="MASTER_ONLY")
    shared_user_ids_json = db.Column(db.Text, default="[]")
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=utc_now)
    active = db.Column(db.Boolean, default=True)


class LeadSource(db.Model):
    __tablename__ = "lead_sources"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    token_hash = db.Column(db.String(64), unique=True, nullable=False)
    campaign_id = db.Column(db.Integer, db.ForeignKey("campaigns.id"), nullable=True)
    provider = db.Column(db.String(40), default="Webhook")
    active = db.Column(db.Boolean, default=True, nullable=False)
    last_received_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utc_now)


class ContactLog(db.Model):
    __tablename__ = "contact_logs"

    id = db.Column(db.Integer, primary_key=True)
    lead_id = db.Column(
        db.Integer, db.ForeignKey("leads.id"), nullable=False
    )
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False
    )
    channel = db.Column(db.String(40), default="Manual")
    result = db.Column(db.String(120))
    notes = db.Column(db.Text)
    next_followup = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utc_now)

    lead = db.relationship(
        "Lead",
        backref=db.backref("contact_logs", lazy=True)
    )
    user = db.relationship("User")


class MessageContactPreference(db.Model):
    __tablename__ = "message_contact_preferences"
    id = db.Column(db.Integer, primary_key=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id"), nullable=False, unique=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=True)
    whatsapp_opt_in = db.Column(db.Boolean, nullable=False, default=False)
    whatsapp_consent_text = db.Column(db.Text)
    whatsapp_consent_at = db.Column(db.DateTime)
    source_channel = db.Column(db.String(30), default="WEBSITE")
    source_label = db.Column(db.String(120))
    utm_source = db.Column(db.String(180))
    utm_medium = db.Column(db.String(180))
    utm_campaign = db.Column(db.String(180))
    created_at = db.Column(db.DateTime, default=utc_now)
    lead = db.relationship("Lead")


class MessageQueue(db.Model):
    __tablename__ = "message_queue"
    id = db.Column(db.Integer, primary_key=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id"), nullable=False)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=True)
    channel = db.Column(db.String(30), nullable=False)
    recipient = db.Column(db.String(180))
    status = db.Column(db.String(40), nullable=False, default="AGUARDANDO_CONFIGURACAO")
    reason = db.Column(db.String(500))
    source_channel = db.Column(db.String(30))
    message_preview = db.Column(db.Text)
    provider_message_id = db.Column(db.String(180))
    created_at = db.Column(db.DateTime, default=utc_now)
    updated_at = db.Column(db.DateTime, default=utc_now)
    lead = db.relationship("Lead")


class Contract(db.Model):
    __tablename__ = "contracts"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"), nullable=False
    )
    title = db.Column(db.String(180), nullable=False)
    status = db.Column(db.String(50), default="Pendente")
    amount = db.Column("value", db.Float, default=0)
    start_date = db.Column(db.Date)
    end_date = db.Column(db.Date)
    notes = db.Column(db.Text)
    template_type = db.Column(db.String(60), default="technology_services")
    client_name = db.Column(db.String(180))
    client_document = db.Column(db.String(30))
    client_email = db.Column(db.String(180))
    client_phone = db.Column(db.String(40))
    client_address = db.Column(db.String(300))
    provider_name = db.Column(db.String(180))
    provider_document = db.Column(db.String(30))
    provider_address = db.Column(db.String(300))
    partner_name = db.Column(db.String(180))
    partner_document = db.Column(db.String(30))
    partner_address = db.Column(db.String(300))
    contract_body = db.Column(db.Text)
    signature_token_hash = db.Column(db.String(64))
    signature_expires_at = db.Column(db.DateTime)
    sent_at = db.Column(db.DateTime)
    client_signed_at = db.Column(db.DateTime)
    client_signer_name = db.Column(db.String(180))
    client_signature_hash = db.Column(db.String(64))
    client_signature_ip = db.Column(db.String(100))
    client_signature_user_agent = db.Column(db.String(500))
    provider_signed_at = db.Column(db.DateTime)
    provider_signer_name = db.Column(db.String(180))
    provider_signature_hash = db.Column(db.String(64))
    provider_signature_ip = db.Column(db.String(100))
    provider_signature_user_agent = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, default=utc_now)


class Invoice(db.Model):
    __tablename__ = "invoices"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"), nullable=False
    )
    description = db.Column(db.String(220), nullable=False)
    amount = db.Column(db.Float, nullable=False, default=0)
    due_date = db.Column(db.Date, nullable=False)
    paid_at = db.Column(db.DateTime)
    status = db.Column(db.String(40), default="Aberta")
    created_at = db.Column(db.DateTime, default=utc_now)


class FinancialEntry(db.Model):
    __tablename__ = "financial_entries"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"), nullable=False
    )
    entry_type = db.Column(db.String(20), nullable=False)  # RECEITA / DESPESA
    description = db.Column(db.String(220), nullable=False)
    category = db.Column(db.String(100))
    amount = db.Column(db.Float, nullable=False, default=0)
    entry_date = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="Realizado")
    notes = db.Column(db.Text)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=utc_now)


class FinancialClosing(db.Model):
    __tablename__ = "financial_closings"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"), nullable=False
    )
    period = db.Column(db.String(7), nullable=False)  # YYYY-MM
    status = db.Column(db.String(30), nullable=False, default="PENDENTE_DE_APROVACAO")
    snapshot_json = db.Column(db.Text, nullable=False, default="{}")
    prepared_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    prepared_at = db.Column(db.DateTime, default=utc_now)
    approved_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    approved_at = db.Column(db.DateTime)
    approval_note = db.Column(db.Text)


class PricingPlan(db.Model):
    __tablename__ = "pricing_plans"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.String(500))
    monthly_price = db.Column(db.Float, nullable=False, default=0)
    included_leads = db.Column(db.Integer, nullable=False, default=0)
    extra_lead_price = db.Column(db.Float, nullable=False, default=0)
    lead_price_rules_json = db.Column(db.Text, default="{}")
    max_users = db.Column(db.Integer, nullable=False, default=1)
    max_campaigns = db.Column(db.Integer, nullable=False, default=1)
    features_json = db.Column(db.Text, default="[]")
    active = db.Column(db.Boolean, default=True)
    sort_order = db.Column(db.Integer, default=10)
    created_at = db.Column(db.DateTime, default=utc_now)
    updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now)


class SubscriptionOrder(db.Model):
    __tablename__ = "subscription_orders"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    plan_id = db.Column(db.Integer, db.ForeignKey("pricing_plans.id"), nullable=False)
    provider = db.Column(db.String(30), default="ASAAS")
    external_reference = db.Column(db.String(120), unique=True, nullable=False)
    checkout_id = db.Column(db.String(100), unique=True)
    checkout_url = db.Column(db.String(500))
    payment_method = db.Column(db.String(24), nullable=False, default="PIX")
    amount = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(40), default="PENDING")
    created_at = db.Column(db.DateTime, default=utc_now)
    paid_at = db.Column(db.DateTime)
    updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now)


class BillingWebhookEvent(db.Model):
    __tablename__ = "billing_webhook_events"

    id = db.Column(db.Integer, primary_key=True)
    provider_event_id = db.Column(db.String(120), unique=True, nullable=False)
    event_type = db.Column(db.String(100))
    payload_hash = db.Column(db.String(64))
    processed_at = db.Column(db.DateTime, default=utc_now)


class AuditLog(db.Model):
    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"), nullable=True
    )
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=True
    )
    action = db.Column(db.String(120), nullable=False)
    details = db.Column(db.Text)
    ip_address = db.Column(db.String(100))
    created_at = db.Column(db.DateTime, default=utc_now)


class RoutingRule(db.Model):
    __tablename__ = "routing_rules"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(180), nullable=False)
    modality = db.Column(db.String(100))
    vertical = db.Column(db.String(120))
    state = db.Column(db.String(80))
    city = db.Column(db.String(120))
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"), nullable=False
    )
    assigned_user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=True
    )
    active = db.Column(db.Boolean, default=True)
    priority = db.Column(db.Integer, default=10)
    created_at = db.Column(db.DateTime, default=utc_now)


class RoutingLog(db.Model):
    __tablename__ = "routing_logs"

    id = db.Column(db.Integer, primary_key=True)
    lead_id = db.Column(
        db.Integer, db.ForeignKey("leads.id"), nullable=False
    )
    company_id = db.Column(
        db.Integer, db.ForeignKey("companies.id"), nullable=False
    )
    rule_id = db.Column(
        db.Integer, db.ForeignKey("routing_rules.id"), nullable=True
    )
    reason = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, default=utc_now)


class PasswordReset(db.Model):
    __tablename__ = "password_resets"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False
    )
    token_hash = db.Column(db.String(255), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    used_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utc_now)


class HelpArticle(db.Model):
    __tablename__ = "help_articles"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(180), nullable=False)
    category = db.Column(db.String(100))
    content = db.Column(db.Text, nullable=False)
    role = db.Column(db.String(40), default="ALL")
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=utc_now)


# ============================================================
# FIM DA PARTE 1/4
# NÃO EXECUTE AINDA. CONTINUE COM A PARTE 2.
# ============================================================
# ============================================================
# VÉRTIKA LEAD HUNTER
# PARTE 2/4 — INTERFACE, NAVEGAÇÃO, LOGIN E CAPTAÇÃO
# Cole abaixo da Parte 1
# ============================================================

import html
import smtplib
from email.message import EmailMessage


# ------------------------------------------------------------
# PROTEÇÃO CSRF
# Todos os formulários POST devem enviar csrf_field()
# ------------------------------------------------------------

def csrf_token():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)
    return session["_csrf_token"]


def csrf_field():
    return (
        '<input type="hidden" name="_csrf_token" value="'
        + html.escape(csrf_token())
        + '">'
    )


@app.before_request
def protect_post_requests():
    # Webhooks usam autenticação própria: Bearer/API ou assinatura HMAC da Meta.
    if request.endpoint in ("api_capture_lead", "asaas_billing_webhook", "meta_leadgen_receive"):
        return

    if request.method == "POST":
        sent = request.form.get("_csrf_token", "")
        expected = session.get("_csrf_token", "")

        if (
            not sent
            or not expected
            or not secrets.compare_digest(sent, expected)
        ):
            abort(400, description="Sessão do formulário expirada. Atualize a página.")


# ------------------------------------------------------------
# ENVIO DE E-MAIL
# Requer configuração SMTP nas variáveis de ambiente.
# ------------------------------------------------------------

def send_email(to_address, subject, body):
    smtp_host = os.getenv("SMTP_HOST", "").strip()
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "").strip()
    sender = os.getenv("SMTP_FROM", smtp_user).strip()

    if not all([smtp_host, smtp_user, smtp_password, sender]):
        logger.warning("SMTP não configurado. E-mail não enviado.")
        return False

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = to_address
    message.set_content(body)

    try:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
            server.starttls()
            server.login(smtp_user, smtp_password)
            server.send_message(message)
        return True
    except Exception:
        logger.exception("Falha no envio de e-mail.")
        return False


# ------------------------------------------------------------
# INTERFACE VISUAL
# ------------------------------------------------------------

STYLE = """
:root {
    --navy: #071426;
    --navy2: #0d2039;
    --blue: #1677d2;
    --blue2: #2497f3;
    --gold: #d5ad61;
    --gold2: #f0d69b;
    --bg: #f3f6fb;
    --white: #ffffff;
    --text: #17263a;
    --muted: #718096;
    --border: #e3e9f1;
    --danger: #c74444;
    --success: #17845b;
    --shadow: 0 8px 28px rgba(7,20,38,.08);
}

* { box-sizing: border-box; }

body {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: Inter, Arial, sans-serif;
}

a { color: var(--blue); text-decoration: none; }

button, input, select, textarea {
    font: inherit;
}

button, .btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 7px;
    border: 0;
    border-radius: 9px;
    padding: 11px 16px;
    cursor: pointer;
    font-weight: 700;
    text-decoration: none;
}

.btn-primary {
    color: white;
    background: linear-gradient(135deg, var(--blue), #0755a4);
}

.btn-gold {
    color: #18263a;
    background: linear-gradient(135deg, var(--gold2), var(--gold));
}

.btn-light {
    color: var(--navy);
    background: #eaf1f8;
}

.btn-danger {
    color: white;
    background: var(--danger);
}

button:hover, .btn:hover { filter: brightness(1.06); }

input, select, textarea {
    width: 100%;
    border: 1px solid var(--border);
    background: white;
    color: var(--text);
    border-radius: 9px;
    padding: 12px;
    outline: none;
}

input:focus, select:focus, textarea:focus {
    border-color: var(--blue);
    box-shadow: 0 0 0 3px rgba(22,119,210,.12);
}

textarea {
    min-height: 100px;
    resize: vertical;
}

label {
    display: block;
    margin: 13px 0 6px;
    font-size: 13px;
    font-weight: 700;
    color: #394b61;
}

small, .muted { color: var(--muted); }

.topbar {
    min-height: 72px;
    background: var(--navy);
    color: white;
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    padding: 12px 22px;
    gap: 12px 18px;
}

.brand {
    display: flex;
    align-items: center;
    gap: 11px;
    font-weight: 900;
    letter-spacing: .5px;
}

.brand-mark {
    width: 38px;
    height: 38px;
    display: grid;
    place-items: center;
    border: 2px solid var(--gold);
    border-radius: 11px;
    color: var(--gold2);
    font-size: 20px;
    font-weight: 900;
}

.brand small {
    display: block;
    color: #aebed0;
    font-size: 10px;
    letter-spacing: 1.4px;
    margin-top: 3px;
}

.top-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
}
.global-search {
    flex: 1 1 300px;
    max-width: 520px;
    min-width: 230px;
    margin: 0 auto;
}
.global-search-label {
    display: block;
    color: #c7d5e5;
    font-size: 10px;
    font-weight: 800;
    letter-spacing: 1px;
    text-transform: uppercase;
    margin: 0 0 5px 3px;
}
.global-search-field {
    display: flex;
    align-items: center;
    gap: 8px;
    min-height: 40px;
    padding: 3px 5px 3px 12px;
    background: #fff;
    border: 1px solid #dce5ef;
    border-radius: 11px;
    box-shadow: 0 3px 10px rgba(0,0,0,.10);
}
.global-search-field svg {
    width: 17px;
    height: 17px;
    flex: 0 0 17px;
    fill: none;
    stroke: #718198;
    stroke-width: 1.8;
    stroke-linecap: round;
}
.global-search-field input {
    flex: 1;
    min-width: 0;
    height: 32px;
    margin: 0;
    padding: 4px 0;
    border: 0;
    outline: 0;
    box-shadow: none;
    color: #172b45;
    font-size: 13px;
}
.global-search-field button {
    min-height: 32px;
    padding: 0 13px;
    border: 0;
    border-radius: 8px;
    background: #173b61;
    color: #fff;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
}
.history-controls {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    padding: 3px;
    border: 1px solid rgba(255,255,255,.17);
    border-radius: 11px;
    background: rgba(255,255,255,.06);
}
.top-actions .admin-contact {
    background: rgba(255,255,255,.10);
    border: 1px solid rgba(255,255,255,.14);
}

.top-actions a {
    color: #e5edf7;
    padding: 8px 10px;
    border-radius: 7px;
    font-size: 13px;
}

.top-actions a:hover { background: #18324f; }

.layout {
    display: flex;
    min-height: calc(100vh - 68px);
}

.sidebar {
    width: 270px;
    flex: 0 0 270px;
    min-height: calc(100vh - 72px);
    background: var(--navy2);
    color: white;
    padding: 18px 12px;
    overflow-y: auto;
    overscroll-behavior: contain;
}

.side-label {
    color: #8fa7c0;
    font-size: 10px;
    font-weight: 800;
    letter-spacing: 1.4px;
    padding: 15px 12px 7px;
    text-transform: uppercase;
}

.side-link {
    display: flex;
    align-items: center;
    min-height: 43px;
    padding: 10px 12px;
    color: #d8e3ef;
    border-radius: 9px;
    margin: 3px 0;
    font-size: 13px;
    line-height: 1.35;
    white-space: normal;
    overflow-wrap: anywhere;
    transition: background .16s ease, color .16s ease;
}
.side-link:hover {
    background: #1a3a5e;
    color: white;
}
.side-link.is-active {
    background: #21496f;
    color: #fff;
    font-weight: 750;
    box-shadow: inset 3px 0 0 var(--gold2);
}

.main {
    flex: 1 1 auto;
    min-width: 0;
    width: auto;
    max-width: none;
    padding: 32px clamp(20px, 3vw, 52px);
}
.layout { width: 100%; }
.nav-group {
    margin: 7px 0;
    border: 1px solid rgba(255,255,255,.09);
    border-radius: 11px;
    overflow: hidden;
    background: rgba(255,255,255,.025);
}
.nav-group summary {
    list-style: none;
    cursor: pointer;
    padding: 13px 14px;
    color: #eef5fc;
    font-size: 13px;
    font-weight: 800;
    display: flex;
    justify-content: space-between;
    align-items: center;
}
.nav-group summary::-webkit-details-marker { display: none; }
.nav-group summary:after { content: "+"; color: var(--gold2); font-size: 18px; }
.nav-group[open] summary:after { content: "−"; }
.nav-group[open] summary { background: rgba(255,255,255,.055); }
.nav-group-links { padding: 4px 7px 8px; }
.nav-group .side-link { min-height: 39px; padding: 9px 11px; margin: 2px 0; }

.nav-group {
    margin: 7px 0;
    border: 1px solid rgba(255,255,255,.09);
    border-radius: 11px;
    overflow: hidden;
    background: rgba(255,255,255,.025);
}
.nav-group summary {
    list-style: none;
    cursor: pointer;
    padding: 13px 14px;
    color: #eef5fc;
    font-size: 13px;
    font-weight: 800;
    display: flex;
    justify-content: space-between;
    align-items: center;
}
.nav-group summary::-webkit-details-marker { display: none; }
.nav-group summary:after { content: "+"; color: var(--gold2); font-size: 18px; }
.nav-group[open] summary:after { content: "−"; }
.nav-group[open] summary { background: rgba(255,255,255,.055); }
.nav-group-links { padding: 4px 7px 8px; }
.nav-group .side-link { min-height: 39px; padding: 9px 11px; margin: 2px 0; }
.sidebar { width: 248px; flex-basis: 248px; padding: 18px 11px; }
.master-shortcuts {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
    gap: 16px;
    margin: 12px 0 24px;
}
.master-shortcut {
    display: flex;
    align-items: center;
    gap: 14px;
    min-height: 88px;
    padding: 18px;
    border: 1px solid #dce5ef;
    border-radius: 15px;
    background: #fff;
    color: var(--text);
    text-decoration: none;
    box-shadow: 0 5px 18px rgba(10,30,55,.055);
    transition: transform .15s ease, box-shadow .15s ease, border-color .15s ease;
}
.master-shortcut:hover { transform: translateY(-2px); border-color: #8db8e3; box-shadow: 0 9px 22px rgba(10,30,55,.09); }
.master-shortcut-icon {
    width: 44px; height: 44px; flex: 0 0 44px;
    display: grid; place-items: center; border-radius: 12px;
    background: #eaf3fc; color: #1268b3; font-size: 21px; font-weight: 900;
}
.master-shortcut strong { display: block; font-size: 14px; margin-bottom: 4px; }
.master-shortcut small { display: block; color: var(--muted); font-size: 12px; line-height: 1.4; }

.page-title {
    font-size: 25px;
    font-weight: 850;
    margin: 0 0 6px;
}

.page-subtitle {
    color: var(--muted);
    margin-bottom: 22px;
    font-size: 14px;
}

.panel {
    background: white;
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 20px;
    box-shadow: var(--shadow);
    margin-bottom: 18px;
}

.grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
}

.flash {
    border-radius: 9px;
    padding: 12px 15px;
    margin: 10px 0;
    background: #e8f1fb;
    color: #174b7e;
    font-size: 13px;
}

.flash.error, .flash.danger {
    background: #fff0f0;
    color: #9d2828;
}

.flash.success {
    background: #e9f7f0;
    color: #176b49;
}

.flash.warning {
    background: #fff6e6;
    color: #8a5a0a;
}

.table-wrap { overflow-x: auto; }

table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
}

th, td {
    padding: 12px;
    border-bottom: 1px solid var(--border);
    text-align: left;
    vertical-align: middle;
}

th {
    color: #5a6b7f;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: .6px;
}

.auth-bg {
    min-height: 100vh;
    display: grid;
    place-items: center;
    padding: 22px;
    background:
      radial-gradient(circle at 15% 15%, #1c4770 0, transparent 35%),
      linear-gradient(135deg, #061326, #102c4a);
}

.auth-card {
    width: 100%;
    max-width: 460px;
    background: white;
    padding: 30px;
    border-radius: 19px;
    box-shadow: 0 20px 70px rgba(0,0,0,.28);
}

.auth-brand {
    text-align: center;
    margin-bottom: 22px;
}

.auth-brand .brand-mark {
    margin: auto auto 12px;
    width: 54px;
    height: 54px;
    font-size: 27px;
}

.auth-brand h1 {
    color: var(--navy);
    margin: 0;
    font-size: 23px;
}

.auth-brand p {
    color: var(--muted);
    font-size: 12px;
    letter-spacing: 1.4px;
}

.password-wrap { position: relative; }

.password-wrap input { padding-right: 55px; }

.password-toggle {
    position: absolute;
    right: 7px;
    top: 6px;
    padding: 7px 9px;
    background: #edf3f9;
    color: #25435f;
    font-size: 12px;
}

.history-arrow {
    border: 0;
    background: transparent;
    color: #eaf1f8;
    border-radius: 8px;
    width: 36px;
    height: 36px;
    padding: 0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: background .16s ease, color .16s ease;
}
.history-arrow svg {
    width: 19px;
    height: 19px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linecap: round;
    stroke-linejoin: round;
}
.history-arrow:hover { background: rgba(255,255,255,.15); color: #fff; }
.history-arrow:focus-visible, .global-search-field button:focus-visible, .side-link:focus-visible {
    outline: 2px solid var(--gold2);
    outline-offset: 2px;
}
.auth-links {
    display: flex;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
    margin-top: 17px;
    font-size: 13px;
}

.hero {
    padding: 75px 24px;
    text-align: center;
    color: white;
    background:
      radial-gradient(circle at 80% 20%, #1d5b91 0, transparent 34%),
      linear-gradient(135deg, #071426, #10375d);
}

.hero h1 {
    font-size: clamp(30px, 5vw, 52px);
    max-width: 850px;
    margin: 0 auto 15px;
    line-height: 1.1;
}

.hero p {
    color: #d2dfed;
    max-width: 700px;
    margin: 0 auto 25px;
    line-height: 1.7;
}

.public-section {
    max-width: 920px;
    margin: 35px auto;
    padding: 22px;
}

.consent {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    font-size: 13px;
    line-height: 1.5;
    margin: 15px 0;
}

.consent input {
    width: auto;
    margin-top: 3px;
}

.help-float {
    position: fixed;
    right: 18px;
    bottom: 18px;
    z-index: 20;
    border-radius: 30px;
    background: var(--gold);
    color: #15243a;
    box-shadow: var(--shadow);
    padding: 13px 18px;
    font-weight: 800;
}

@media(max-width: 850px) {
    .layout { display: block; }
    .sidebar {
        width: 100%;
        min-height: 0;
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
        overflow: visible;
        padding: 10px;
        gap: 5px 7px;
    }
    .side-label { display: none; }
    .sidebar .side-section {
        display: block;
        grid-column: 1 / -1;
        padding: 13px 10px 3px;
        margin: 5px 0 0;
        color: #9eb5cc;
        font-size: 10px;
        font-weight: 800;
        letter-spacing: 1.1px;
    }
    .side-link {
        min-width: 0;
        min-height: 46px;
        margin: 0;
        white-space: normal;
        font-size: 12px;
    }
    .main { width: auto; padding: 18px 14px; }
    .master-shortcuts { grid-template-columns: repeat(2, minmax(0,1fr)); gap: 10px; }
    .master-shortcut { min-height: 82px; padding: 12px; gap: 9px; }
    .master-shortcut-icon { width: 36px; height: 36px; flex-basis: 36px; font-size: 17px; }
    .master-shortcut strong { font-size: 12px; }
    .master-shortcut small { font-size: 10px; }
    .grid { grid-template-columns: 1fr; }
    .topbar { align-items: center; }
    .global-search { order: 3; flex-basis: 100%; max-width: none; }
    .top-actions { margin-left: auto; }
}

@media(max-width: 520px) {
    .topbar { padding: 12px 14px; gap: 10px; }
    .brand { flex: 1 1 auto; }
    .top-actions { gap: 5px; }
    .top-actions a { padding: 7px 8px; font-size: 12px; }
    .global-search { min-width: 100%; }
    .global-search-field { min-height: 42px; }
    .sidebar { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .side-link { min-height: 50px; padding: 9px 10px; font-size: 12px; }
    .sidebar .side-link:last-child { grid-column: 1 / -1; }
    .auth-card { padding: 22px; }
    .hero { padding: 55px 18px; }
}
"""


# ------------------------------------------------------------
# NAVEGAÇÃO CONFORME PERFIL
# ------------------------------------------------------------

def navigation_items(user):
    items = [
        ("Painel", "dashboard"),
        ("Leads", "leads"),
        ("Agenda de retornos", "followup_agenda"),
        ("Calculadora", "basic_calculator"),
        ("Calculadora de redução de juros", "interest_calculator"),
        ("Pesquisa global", "global_search"),
        ("Central de Ajuda", "help_center"),
        ("Segundo cérebro", "second_brain")
    ]

    if user.role in (ROLE_MASTER, ROLE_ADMIN):
        items.append(("Planos da plataforma", "pricing_plans"))

    if user.role == ROLE_MASTER:
        items += [
            ("Empresas", "companies"),
            ("Usuários", "users"),
            ("Contratos", "contracts"),
            ("Financeiro", "finance"),
            ("Lançamentos financeiros", "financial_entries"),
            ("Pré-fechamento mensal", "financial_closing"),
            ("Marketing e tráfego", "marketing_dashboard"),
            ("Relatórios diários", "daily_reports"),
            ("Distribuição", "routing"),
            ("Campanhas", "campaigns"),
            ("Captação automática", "master_lead_automation"),
            ("Captação por intenção", "master_intent_capture"),
            ("Integrações", "integrations"),
            ("Auditoria", "audit_page"),
            ("Editar planos", "manage_pricing_plans"),
            ("Dados da Vértika", "master_vertika_profile")
        ]

    elif user.role == ROLE_ADMIN:
        items += [
            ("Campanhas", "campaigns"),
            ("Equipe", "users"),
            ("Contratos", "contracts"),
            ("Financeiro", "finance"),
            ("Lançamentos financeiros", "financial_entries"),
            ("Pré-fechamento mensal", "financial_closing"),
            ("Marketing e tráfego", "marketing_dashboard")
        ]

    return items


def nav_link(label, endpoint):
    # Cabeçalhos de grupo não são links; itens de navegação continuam acessíveis.
    if endpoint == "__section__":
        return '<div class="side-label side-section">' + html.escape(label) + '</div>'
    href = url_for(endpoint)
    active = request.endpoint == endpoint
    return (
        '<a class="side-link' + (' is-active' if active else '') + '" href="'
        + html.escape(href)
        + '"' + (' aria-current="page"' if active else '') + '>'
        + html.escape(label)
        + '</a>'
    )


def page(title, content, user=None):
    user = user or current_user()

    safe_title = html.escape(str(title))
    safe_content = content

    if not user:
        return render_template_string(
            """
            <!doctype html>
            <html lang="pt-BR">
            <head>
              <meta charset="utf-8">
              <meta name="viewport" content="width=device-width,initial-scale=1">
              <title>{{ title }} | Vértika Lead Hunter</title>
              <style>{{ style|safe }}</style>
            </head>
            <body>{{ content|safe }}</body>
            </html>
            """,
            title=safe_title,
            style=STYLE,
            content=safe_content
        )

    nav_items = navigation_items(user)
    if user.role == ROLE_MASTER:
        nav_groups = [
            ("Início", [("Painel", "dashboard")]),
            ("Comercial", [
                ("Leads", "leads"), ("Central de Atendimento", "messaging_center"),
                ("Agenda de retornos", "followup_agenda"),
                ("Distribuição inteligente", "routing"), ("Indicadores e gráficos", "indicators")
            ]),
            ("Gestão", [
                ("Empresas", "companies"), ("Usuários", "users"),
                ("Contratos", "contracts"), ("Equipe e jornada", "team_attendance"),
                ("Acessos e tempo logado", "team_access_monitor"), ("Vendas da equipe", "team_sales")
            ]),
            ("Financeiro", [
                ("Financeiro", "finance"), ("Lançamentos financeiros", "financial_entries"),
                ("Pré-fechamento mensal", "financial_closing"), ("Relatórios diários", "daily_reports")
            ]),
            ("Marketing e crescimento", [
                ("Marketing e tráfego", "marketing_dashboard"), ("Campanhas", "campaigns"),
                ("Captação automática", "master_lead_automation"),
                ("Captação por intenção", "master_intent_capture")
            ]),
            ("Inteligência e sistema", [
                ("Segundo cérebro", "second_brain"), ("Integrações", "integrations"),
                ("Auditoria", "audit_page"), ("Planos da plataforma", "pricing_plans"),
                ("Editar planos", "manage_pricing_plans"),
                ("Calculadora", "basic_calculator"),
                ("Calculadora de redução de juros", "interest_calculator"),
                ("Dados da Vértika", "master_vertika_profile"), ("Central de Ajuda", "help_center")
            ])
        ]
    elif user.role == ROLE_ADMIN:
        nav_groups = [
            ("Início", [("Painel", "dashboard"), ("Indicadores e gráficos", "indicators")]),
            ("Comercial", [
                ("Leads", "leads"), ("Central de Atendimento", "messaging_center"),
                ("Distribuir leads", "company_distribute_leads"),
                ("Funil da empresa", "company_funnel"), ("Agenda de retornos", "followup_agenda"),
                ("Campanhas", "campaigns")
            ]),
            ("Equipe", [
                ("Colaboradores", "users"), ("Controle de ponto", "team_attendance"),
                ("Acessos e tempo logado", "team_access_monitor"), ("Vendas da equipe", "team_sales")
            ]),
            ("Financeiro", [
                ("Financeiro", "finance"), ("Lançamentos financeiros", "financial_entries"),
                ("Pré-fechamento mensal", "financial_closing"),
                ("Cobranças dos clientes", "customer_charges")
            ]),
            ("Inteligência e ferramentas", [
                ("Segundo cérebro", "second_brain"), ("Marketing e tráfego", "marketing_dashboard"),
                ("Contratos", "contracts"), ("Planos da plataforma", "pricing_plans"),
                ("Calculadora", "basic_calculator"),
                ("Calculadora de redução de juros", "interest_calculator"),
                ("Central de Ajuda", "help_center")
            ])
        ]
    else:
        nav_groups = [
            ("Início", [("Painel", "dashboard"), ("Indicadores e gráficos", "indicators")]),
            ("Minha rotina", [
                ("Minha carteira de leads", "collaborator_my_leads"),
                ("Central de Atendimento", "messaging_center"),
                ("Leads disponíveis", "available_leads"),
                ("Agenda de retornos", "followup_agenda"),
                ("Meu controle de ponto", "collaborator_time_clock")
            ]),
            ("Ferramentas", [
                ("Segundo cérebro", "second_brain"), ("Calculadora", "basic_calculator"),
                ("Calculadora de redução de juros", "interest_calculator"),
                ("Central de Ajuda", "help_center")
            ])
        ]

    nav = ""
    for group_title, group_items in nav_groups:
        links = "".join(
            nav_link(label, endpoint)
            for label, endpoint in group_items
            if endpoint in app.view_functions
        )
        is_active_group = any(
            request.endpoint == endpoint for _, endpoint in group_items
        )
        nav += (
            '<details class="nav-group"' + (' open' if is_active_group else '') + '>'
            '<summary>' + html.escape(group_title) + '</summary>'
            '<div class="nav-group-links">' + links + '</div></details>'
        )

    company = current_company()
    company_name = (company.trade_name or company.name) if company else "Gestão global"
    admin_contact = ""
    if user.role == ROLE_COLLABORATOR and company:
        admin_phone = normalize_phone(company.phone or "")
        if admin_phone:
            admin_contact = "https://wa.me/" + admin_phone
        elif company.email:
            admin_contact = "mailto:" + company.email

    top = """
    <header class="topbar">
      <div class="brand">
        <div class="brand-mark">V</div>
        <div>
          VÉRTIKA
          <small>LEAD HUNTER · {{ company_name }}</small>
        </div>
      </div>
      <form class="global-search" method="get" action="{{ url_for('global_search') }}" role="search" aria-label="Pesquisa global">
        <span class="global-search-label">Pesquisa global</span>
        <div class="global-search-field">
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.8" cy="10.8" r="6.8"></circle><path d="m16 16 5 5"></path></svg>
          <input type="search" name="q" placeholder="Pesquisar leads, empresas, telefone..." aria-label="Pesquisar em todo o sistema">
          <button type="submit">Buscar</button>
        </div>
      </form>
      <div class="top-actions">
        <div class="history-controls" role="group" aria-label="Navegação entre páginas">
          <button type="button" class="history-arrow" onclick="if(history.length > 1) history.back()" aria-label="Voltar à página anterior" title="Voltar">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m14.5 5-7 7 7 7"></path></svg>
          </button>
          <button type="button" class="history-arrow" onclick="history.forward()" aria-label="Avançar para a próxima página" title="Avançar">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9.5 5 7 7-7 7"></path></svg>
          </button>
        </div>
        {% if admin_contact %}<a class="admin-contact" href="{{ admin_contact }}" target="_blank" rel="noopener">Falar com minha administração</a>{% endif %}
        <a href="{{ url_for('change_password') }}">Minha senha</a>
        <a href="{{ url_for('logout') }}">Sair</a>
      </div>
    </header>
    """

    shell = """
    {{ top|safe }}
    <div class="layout">
      <aside class="sidebar">
        <div class="side-label">Menu principal</div>
        {{ nav|safe }}
      </aside>
      <main class="main">
        <div class="muted" style="font-size:12px;margin-bottom:9px">
          {{ company_name }} · {{ role_name }}
        </div>
        <h1 class="page-title">{{ title }}</h1>
        <div class="page-subtitle">Vértika Lead Hunter</div>
        {% with messages = get_flashed_messages(with_categories=true) %}
          {% for category, message in messages %}
            <div class="flash {{ category }}">{{ message }}</div>
          {% endfor %}
        {% endwith %}
        {{ content|safe }}
        <script>
        function togglePassword(id, button) {
          const field = document.getElementById(id);
          if (!field) return;
          field.type = field.type === "password" ? "text" : "password";
          button.textContent = field.type === "password" ? "Mostrar" : "Ocultar";
        }
        </script>
      </main>
    </div>

    """

    role_names = {
        ROLE_MASTER: "MASTER",
        ROLE_ADMIN: "ADMINISTRADOR",
        ROLE_COLLABORATOR: "COLABORADOR"
    }

    return render_template_string(
        """
        <!doctype html>
        <html lang="pt-BR">
        <head>
          <meta charset="utf-8">
          <meta name="viewport" content="width=device-width,initial-scale=1">
          <title>{{ title }} | Vértika Lead Hunter</title>
          <style>{{ style|safe }}</style>
        </head>
        <body>
          {{ shell|safe }}
        </body>
        </html>
        """,
        title=safe_title,
        style=STYLE,
        shell=render_template_string(
            shell,
            top=render_template_string(
                top,
                company_name=html.escape(company_name),
                admin_contact=html.escape(admin_contact, quote=True)
            ),
            nav=nav,
            company_name=html.escape(company_name),
            role_name=role_names.get(user.role, "USUÁRIO"),
            title=safe_title,
            content=safe_content
        )
    )


# ------------------------------------------------------------
# PÁGINA PÚBLICA DE APRESENTAÇÃO
# ------------------------------------------------------------

@app.route("/")
def landing():
    return render_template_string(
        """
        <!doctype html>
        <html lang="pt-BR">
        <head>
          <meta charset="utf-8">
          <meta name="viewport" content="width=device-width,initial-scale=1">
          <title>Vértika Lead Hunter</title>
          <style>{{ style|safe }}
            .form-intro{max-width:760px;margin:0 auto 22px;text-align:center}
            .form-panel{max-width:900px;margin:0 auto}
            .form-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:14px}
            .form-field{margin-bottom:14px}
            .form-field label{display:block;font-weight:700;margin-bottom:6px}
            .form-field input,.form-field select,.form-field textarea{width:100%;box-sizing:border-box}
            .conditional{display:none;border:1px solid #d8e2ee;border-radius:12px;padding:16px;margin:12px 0;background:rgba(30,90,150,.04)}
            .conditional.visible{display:block}
            .required-note{font-size:12px;color:#718096}
          </style>
        </head>
        <body>
          <header class="topbar">
            <div class="brand"><div class="brand-mark">V</div><div>VÉRTIKA<small>LEAD HUNTER</small></div></div>
            <div class="top-actions"><a href="{{ url_for('login') }}">Acesso ao sistema</a></div>
          </header>
          <section class="hero">
            <h1>Conectamos pessoas às oportunidades certas.</h1>
            <p>Informe seu contato e escolha o setor ou assunto de seu interesse. Tudo em um único formulário.</p>
            <a class="btn btn-gold" href="#cadastro">Preencher formulário</a>
          </section>
          <section class="public-section" id="cadastro">
            <div class="panel form-panel">
              <div class="form-intro">
                <h2>Formulário de interesse</h2>
                <p class="muted">Selecione uma modalidade. Os campos adicionais aparecem aqui mesmo, conforme sua escolha.</p>
                <p class="required-note">* Campos obrigatórios</p>
              </div>
              {% with messages = get_flashed_messages(with_categories=true) %}
                {% for category, message in messages %}<div class="flash {{ category }}">{{ message }}</div>{% endfor %}
              {% endwith %}
              <form method="post" action="{{ url_for('public_capture') }}" id="lead-form">
                {{ csrf|safe }}
                <div class="form-field">
                  <label for="name">Nome completo *</label>
                  <input id="name" name="name" maxlength="180" autocomplete="name" required>
                </div>
                <div class="form-grid">
                  <div class="form-field">
                    <label for="phone">Telefone / WhatsApp com DDD *</label>
                    <input id="phone" name="phone" maxlength="30" autocomplete="tel" placeholder="(11) 99999-9999" required>
                  </div>
                  <div class="form-field">
                    <label for="email">E-mail</label>
                    <input id="email" name="email" type="email" maxlength="180" autocomplete="email">
                  </div>
                </div>
                <div class="form-field">
                  <label for="interest_type">Qual é o seu interesse? *</label>
                  <select id="interest_type" name="interest_type" required>
                    <option value="">Selecione uma modalidade</option>
                    <optgroup label="Setores e nichos">
                      <option value="Restaurantes">Restaurantes</option>
                      <option value="Bares e lanchonetes">Bares e lanchonetes</option>
                      <option value="Mercados e mercearias">Mercados e mercearias</option>
                      <option value="Padarias e cafeterias">Padarias e cafeterias</option>
                      <option value="Salões de beleza e barbearias">Salões de beleza e barbearias</option>
                      <option value="Estética e bem-estar">Estética e bem-estar</option>
                      <option value="Pet shops e serviços veterinários">Pet shops e serviços veterinários</option>
                      <option value="Clínicas e consultórios">Clínicas e consultórios</option>
                      <option value="Academias e atividades físicas">Academias e atividades físicas</option>
                      <option value="Lojas e comércio em geral">Lojas e comércio em geral</option>
                      <option value="Oficinas e serviços automotivos">Oficinas e serviços automotivos</option>
                      <option value="Imobiliárias e corretores">Imobiliárias e corretores</option>
                      <option value="Construção, reformas e manutenção">Construção, reformas e manutenção</option>
                      <option value="Educação e cursos">Educação e cursos</option>
                      <option value="Turismo, hotéis e eventos">Turismo, hotéis e eventos</option>
                      <option value="Serviços profissionais">Serviços profissionais</option>
                      <option value="Indústria e distribuição">Indústria e distribuição</option>
                      <option value="Transporte e logística">Transporte e logística</option>
                      <option value="Outro setor">Outro setor</option>
                    </optgroup>
                    <optgroup label="Serviços financeiros">
                      <option value="Redução de juros">Redução de juros / revisão de contrato</option>
                    </optgroup>
                  </select>
                </div>

                <div id="sector-fields" class="conditional">
                  <div class="form-field">
                    <label for="sector_detail">Qual produto ou serviço procura?</label>
                    <input id="sector_detail" name="sector_detail" maxlength="180" placeholder="Ex.: clientes para delivery, consultas, matrículas...">
                  </div>
                </div>

                <div id="finance-fields" class="conditional">
                  <h3>Informações sobre redução de juros</h3>
                  <p class="muted">Conte sobre o contrato que deseja avaliar. Não é necessário enviar documentos neste formulário.</p>
                  <div class="form-grid">
                    <div class="form-field">
                      <label for="modality">Tipo de contrato / financiamento *</label>
                      <select id="modality" name="modality">
                        <option value="">Selecione</option>
                        <option>Financiamento de veículo / carro</option>
                        <option>Financiamento de imóvel / casa</option>
                        <option>Empréstimo pessoal</option>
                        <option>Crédito consignado</option>
                        <option>Empréstimo ou financiamento empresarial</option>
                        <option>Cartão de crédito</option>
                        <option>Outro tipo de contrato</option>
                      </select>
                    </div>
                    <div class="form-field">
                      <label for="financial_institution">Banco ou instituição financeira</label>
                      <input id="financial_institution" name="financial_institution" maxlength="160" placeholder="Nome do banco">
                    </div>
                    <div class="form-field">
                      <label for="installment_amount">Valor aproximado da parcela</label>
                      <input id="installment_amount" name="installment_amount" maxlength="40" placeholder="Ex.: R$ 850,00">
                    </div>
                    <div class="form-field">
                      <label for="remaining_balance">Saldo devedor aproximado (se souber)</label>
                      <input id="remaining_balance" name="remaining_balance" maxlength="40" placeholder="Ex.: R$ 25.000,00">
                    </div>
                  </div>
                  <div class="form-field">
                    <label for="finance_detail">Outras informações sobre o contrato</label>
                    <textarea id="finance_detail" name="finance_detail" rows="3" maxlength="1000" placeholder="Informe sua dúvida ou o que gostaria de avaliar."></textarea>
                  </div>
                </div>

                <div class="form-grid">
                  <div class="form-field"><label for="state">Estado</label><input id="state" name="state" maxlength="80" autocomplete="address-level1"></div>
                  <div class="form-field"><label for="city">Cidade</label><input id="city" name="city" maxlength="120" autocomplete="address-level2"></div>
                </div>
                <label class="consent">
                  <input type="checkbox" name="consent_contact" value="yes" required>
                  <span>Autorizo a Vértika e a empresa responsável pelo atendimento a utilizar meus dados para entrar em contato sobre esta solicitação. *</span>
                </label>
                <label class="consent">
                  <input type="checkbox" name="consent_share" value="yes">
                  <span>Autorizo separadamente o compartilhamento dos meus dados com empresas parceiras para atendimento desta solicitação. Esta autorização é opcional.</span>
                </label>
                <label class="consent">
                  <input type="checkbox" name="consent_whatsapp" value="yes">
                  <span>Autorizo receber mensagens da Vértika pelo WhatsApp sobre esta solicitação. Esta autorização é opcional e separada.</span>
                </label>
                <input type="hidden" name="source_channel" id="source_channel" value="WEBSITE">
                <input type="hidden" name="utm_source" id="utm_source">
                <input type="hidden" name="utm_medium" id="utm_medium">
                <input type="hidden" name="utm_campaign" id="utm_campaign">
                <button class="btn btn-primary" type="submit">Enviar solicitação</button>
              </form>
            </div>
          </section>
          <footer style="text-align:center;padding:25px;color:#718096;font-size:12px">Vértika Lead Hunter · Tratamento de dados conforme a LGPD</footer>
          <script>
            (function(){
              const params=new URLSearchParams(window.location.search);
              const sourceValue=(params.get('utm_source')||'').toLowerCase();
              const sourceMap={instagram:'INSTAGRAM',ig:'INSTAGRAM',facebook:'MESSENGER',messenger:'MESSENGER',whatsapp:'WHATSAPP',wa:'WHATSAPP'};
              document.getElementById('source_channel').value=sourceMap[sourceValue]||'WEBSITE';
              ['utm_source','utm_medium','utm_campaign'].forEach(function(key){
                const field=document.getElementById(key);
                if(field) field.value=(params.get(key)||'').slice(0,180);
              });
              const choice=document.getElementById('interest_type');
              const sectorBox=document.getElementById('sector-fields');
              const financeBox=document.getElementById('finance-fields');
              const modality=document.getElementById('modality');
              function refresh(){
                const finance=choice.value==='Redução de juros';
                sectorBox.classList.toggle('visible',!!choice.value && !finance);
                financeBox.classList.toggle('visible',finance);
                modality.required=finance;
                if(!finance) modality.value='';
              }
              choice.addEventListener('change',refresh);
              refresh();
            })();
          </script>
        </body>
        </html>
        """,
        style=STYLE,
        csrf=csrf_field()
    )


# ------------------------------------------------------------
# WEBHOOK PARA INTEGRAÇÕES AUTORIZADAS
# Token configurado em LEAD_CAPTURE_API_TOKEN no ambiente.
# Nunca distribui automaticamente sem consentimento de compartilhamento.
# ------------------------------------------------------------

@app.route("/api/v1/leads", methods=["POST"])
def api_capture_lead():
    authorization = request.headers.get("Authorization", "")
    provided_token = (
        authorization[7:].strip()
        if authorization.lower().startswith("bearer ")
        else ""
    )

    if not provided_token:
        return jsonify({"error": "Não autorizado."}), 401

    token_hash = hashlib.sha256(
        provided_token.encode("utf-8")
    ).hexdigest()
    source = LeadSource.query.filter_by(
        token_hash=token_hash,
        active=True
    ).first()

    if not source:
        return jsonify({"error": "Integração inválida ou desativada."}), 401

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Envie um objeto JSON válido."}), 400

    name = clean_text(payload.get("name"), 180)
    phone = normalize_phone(payload.get("phone"))
    email = normalize_email(payload.get("email")) or None
    modality = clean_text(payload.get("modality") or payload.get("category"), 100)
    vertical = clean_text(payload.get("vertical") or payload.get("segment"), 120)
    campaign_id = safe_int(payload.get("campaign_id")) or source.campaign_id
    # Uma fonte vinculada a uma campanha não pode ser redirecionada
    # pelo payload para outra campanha, mesmo que o token seja válido.
    if source.campaign_id and campaign_id != source.campaign_id:
        return jsonify({"error": "Esta integração está vinculada a outra campanha."}), 409
    campaign = db.session.get(Campaign, campaign_id) if campaign_id else None
    modality = modality or (campaign.offer if campaign else vertical)
    external_lead_id = clean_text(payload.get("external_lead_id") or payload.get("lead_id"), 180)
    qualification = payload.get("qualification_answers") or payload.get("answers") or {}
    if not isinstance(qualification, dict):
        qualification = {}
    state = clean_text(payload.get("state"), 80)
    city = clean_text(payload.get("city"), 120)
    consent_contact = payload.get("consent_contact")
    consent_share = payload.get("consent_share")
    contact_consent_text = clean_text(payload.get("consent_text"), 5000)
    share_consent_text = clean_text(
        payload.get("consent_share_text"), 5000
    )

    if campaign and campaign.status != "Ativa":
        return jsonify({"error": "A campanha está pausada ou inativa."}), 409

    if (
        not name
        or len(phone) < 10
        or not modality
        or (not vertical and not campaign and modality not in MODALITIES)
        or (campaign_id and not campaign)
        or consent_contact is not True
        or not isinstance(consent_share, bool)
        or not contact_consent_text
        or (consent_share and not share_consent_text)
    ):
        return jsonify({
            "error": (
                "Dados obrigatórios inválidos. Informe nome, telefone, "
                "modalidade, consentimento explícito de contato e uma "
                "autorização separada de compartilhamento quando aplicável."
            )
        }), 400

    consent_text = "Contato: " + contact_consent_text
    if consent_share:
        consent_text += "\nCompartilhamento: " + share_consent_text

    # Pontuação inicial explicável: apenas completude e compatibilidade declarada.
    # Não representa probabilidade garantida de compra.
    quality_score = 30  # manifestação explícita e consentimento de contato
    quality_reasons = ["Consentimento de contato registrado"]
    if campaign:
        quality_score += 25
        quality_reasons.append("Associado a uma campanha ativa")
    if len(phone) >= 10:
        quality_score += 15
        quality_reasons.append("Telefone com formato válido")
    if email:
        quality_score += 10
        quality_reasons.append("E-mail informado")
    if qualification:
        quality_score += 20
        quality_reasons.append("Respostas de qualificação fornecidas")
    quality_score = min(100, quality_score)

    # Deduplicação global para evitar que uma mesma pessoa seja
    # encaminhada novamente por outra fonte. Não revela dados ou IDs
    # pertencentes a empresas parceiras.
    duplicate_query = Lead.query.filter_by(phone=phone)
    if campaign_id:
        duplicate_query = duplicate_query.filter_by(campaign_id=campaign_id)
    else:
        duplicate_query = duplicate_query.filter(Lead.campaign_id.is_(None))
    duplicate = duplicate_query.first()
    if external_lead_id:
        external_duplicate = Lead.query.filter_by(
            source_id=source.id, external_lead_id=external_lead_id
        ).first()
        duplicate = external_duplicate or duplicate

    if duplicate:
        source.last_received_at = utc_now()
        db.session.commit()
        return jsonify({"status": "duplicate"}), 200

    lead = Lead(
        company_id=campaign.company_id if campaign else None,
        assigned_user_id=None,
        name=name,
        phone=phone,
        email=email,
        modality=modality,
        campaign_id=campaign.id if campaign else None,
        source_id=source.id,
        external_lead_id=external_lead_id or None,
        vertical=vertical or (campaign.segment if campaign else modality),
        qualification_data=json.dumps({
            "answers": qualification,
            "quality_reasons": quality_reasons
        }, ensure_ascii=False)[:10000],
        quality_score=quality_score,
        state=state or None,
        city=city or None,
        status="Novo",
        source=source.name,
        consent_contact=True,
        consent_share=consent_share,
        consent_text=consent_text,
        consent_at=utc_now(),
        created_at=utc_now(),
        updated_at=utc_now()
    )

    source.last_received_at = utc_now()
    db.session.add(lead)
    db.session.flush()
    distributed = (
        distribute_one_lead(lead, actor_id=None)
        if consent_share else False
    )
    audit(
        "LEAD_API_RECEBIDO",
        "Oportunidade recebida pela integração: " + source.name,
        company_id=None,
        user_id=None
    )
    db.session.commit()

    return jsonify({
        "status": "created",
        "lead_id": lead.id,
        "source": source.name,
        "campaign_id": lead.campaign_id,
        "vertical": lead.vertical,
        "quality_score": lead.quality_score,
        "distributed": distributed
    }), 201

# ------------------------------------------------------------
# RECEBIMENTO DE LEADS COM CONSENTIMENTO
# ------------------------------------------------------------

@app.route("/captura", methods=["POST"])
def public_capture():
    name = clean_text(request.form.get("name"), 180)
    phone = normalize_phone(request.form.get("phone"))
    email = normalize_email(request.form.get("email"))
    interest_type = clean_text(request.form.get("interest_type"), 140)
    sector_detail = clean_text(request.form.get("sector_detail"), 180)
    modality = clean_text(request.form.get("modality"), 120)
    financial_institution = clean_text(request.form.get("financial_institution"), 160)
    installment_amount = clean_text(request.form.get("installment_amount"), 40)
    remaining_balance = clean_text(request.form.get("remaining_balance"), 40)
    finance_detail = clean_text(request.form.get("finance_detail"), 1000)
    state = clean_text(request.form.get("state"), 80)
    city = clean_text(request.form.get("city"), 120)

    consent_contact = request.form.get("consent_contact") == "yes"
    consent_share = request.form.get("consent_share") == "yes"
    consent_whatsapp = request.form.get("consent_whatsapp") == "yes"
    whatsapp_consent_text = (
        "Autorizo receber mensagens da Vértika pelo WhatsApp sobre esta solicitação."
        if consent_whatsapp else ""
    )
    source_channel = clean_text(request.form.get("source_channel"), 30).upper()
    if source_channel not in ("WHATSAPP", "INSTAGRAM", "MESSENGER", "WEBSITE"):
        source_channel = "WEBSITE"
    utm_source = clean_text(request.form.get("utm_source"), 180)
    utm_medium = clean_text(request.form.get("utm_medium"), 180)
    utm_campaign = clean_text(request.form.get("utm_campaign"), 180)

    allowed_sectors = [
        "Restaurantes", "Bares e lanchonetes", "Mercados e mercearias",
        "Padarias e cafeterias", "Salões de beleza e barbearias",
        "Estética e bem-estar", "Pet shops e serviços veterinários",
        "Clínicas e consultórios", "Academias e atividades físicas",
        "Lojas e comércio em geral", "Oficinas e serviços automotivos",
        "Imobiliárias e corretores", "Construção, reformas e manutenção",
        "Educação e cursos", "Turismo, hotéis e eventos",
        "Serviços profissionais", "Indústria e distribuição",
        "Transporte e logística", "Outro setor"
    ]
    allowed_finance = [
        "Financiamento de veículo / carro",
        "Financiamento de imóvel / casa",
        "Empréstimo pessoal",
        "Crédito consignado",
        "Empréstimo ou financiamento empresarial",
        "Cartão de crédito",
        "Outro tipo de contrato"
    ]

    if not name or len(phone) < 10 or not consent_contact:
        flash("Confira o nome, telefone e autorização de contato.", "warning")
        return redirect(url_for("landing") + "#cadastro")

    if interest_type == "Redução de juros":
        if modality not in allowed_finance:
            flash("Selecione o tipo de contrato para avaliação de redução de juros.", "warning")
            return redirect(url_for("landing") + "#cadastro")
        details = [
            "Redução de juros — " + modality,
            "Instituição: " + (financial_institution or "não informada"),
            "Parcela: " + (installment_amount or "não informada"),
            "Saldo devedor: " + (remaining_balance or "não informado")
        ]
        if finance_detail:
            details.append("Informações: " + finance_detail)
        lead_modality = " | ".join(details)
    elif interest_type in allowed_sectors:
        lead_modality = "Leads — " + interest_type
        if sector_detail:
            lead_modality += " | Necessidade: " + sector_detail
    else:
        flash("Selecione uma modalidade válida.", "warning")
        return redirect(url_for("landing") + "#cadastro")

    consent_description = "Autorização para contato sobre a solicitação."
    if consent_share:
        consent_description += " Autorização separada para compartilhamento com empresas parceiras para esta finalidade."

    # Qualificação inicial explicável, baseada na completude do cadastro.
    # Não representa probabilidade garantida de contratação.
    quality_score = 30
    quality_reasons = ["Consentimento de contato registrado"]
    if len(phone) >= 10:
        quality_score += 20
        quality_reasons.append("Telefone válido")
    if email:
        quality_score += 10
        quality_reasons.append("E-mail informado")
    if city or state:
        quality_score += 10
        quality_reasons.append("Localização informada")
    if sector_detail or finance_detail:
        quality_score += 20
        quality_reasons.append("Detalhes da necessidade informados")
    if interest_type:
        quality_score += 10
        quality_reasons.append("Nicho ou interesse identificado")
    quality_score = min(100, quality_score)

    try:
        existing = Lead.query.filter_by(phone=phone).first()
        if existing:
            flash("Solicitação recebida. A equipe poderá entrar em contato conforme a autorização fornecida.", "success")
            return redirect(url_for("landing") + "#cadastro")

        lead = Lead(
            company_id=None,
            assigned_user_id=None,
            name=name,
            phone=phone,
            email=email or None,
            modality=lead_modality[:500],
            vertical=interest_type,
            qualification_data=json.dumps({
                "interest_type": interest_type,
                "sector_detail": sector_detail,
                "finance_institution": financial_institution,
                "installment_amount": installment_amount,
                "remaining_balance": remaining_balance,
                "finance_detail": finance_detail,
                "quality_reasons": quality_reasons,
                "consent_share": consent_share
            }, ensure_ascii=False)[:10000],
            quality_score=quality_score,
            state=state or None,
            city=city or None,
            status="Novo",
            source="Formulário público",
            consent_contact=True,
            consent_share=consent_share,
            consent_text=consent_description,
            consent_at=utc_now(),
            created_at=utc_now(),
            updated_at=utc_now()
        )
        db.session.add(lead)
        db.session.flush()
        db.session.add(MessageContactPreference(
            lead_id=lead.id, company_id=lead.company_id,
            whatsapp_opt_in=consent_whatsapp,
            whatsapp_consent_text=whatsapp_consent_text or None,
            whatsapp_consent_at=utc_now() if consent_whatsapp else None,
            source_channel=source_channel, source_label=source_channel,
            utm_source=utm_source or None, utm_medium=utm_medium or None,
            utm_campaign=utm_campaign or None, created_at=utc_now()
        ))
        # Apenas registra o próximo passo; não dispara mensagens nesta etapa.
        if consent_whatsapp:
            db.session.add(MessageQueue(
                lead_id=lead.id, company_id=lead.company_id, channel="WHATSAPP",
                recipient=phone, status="AGUARDANDO_CONEXAO_META",
                reason="Opt-in registrado. A WhatsApp Cloud API ainda precisa ser conectada e validada.",
                source_channel=source_channel,
                message_preview="Olá, " + name + "! Recebemos sua solicitação e em breve nossa equipe poderá falar com você.",
                created_at=utc_now(), updated_at=utc_now()
            ))
        if source_channel in ("INSTAGRAM", "MESSENGER"):
            db.session.add(MessageQueue(
                lead_id=lead.id, company_id=lead.company_id, channel=source_channel,
                recipient=None, status="AGUARDANDO_CONVERSA",
                reason="O formulário não inicia uma conversa privada. A pessoa precisa enviar uma mensagem primeiro.",
                source_channel=source_channel,
                message_preview="Resposta de atendimento somente após a pessoa iniciar a conversa.",
                created_at=utc_now(), updated_at=utc_now()
            ))
        elif source_channel == "WHATSAPP" and not consent_whatsapp:
            db.session.add(MessageQueue(
                lead_id=lead.id, company_id=lead.company_id, channel="WHATSAPP",
                recipient=phone, status="BLOQUEADO_SEM_OPTIN",
                reason="O contato não autorizou mensagens pelo WhatsApp.",
                source_channel=source_channel, created_at=utc_now(), updated_at=utc_now()
            ))
        if consent_share:
            distribute_one_lead(lead, actor_id=None)

        audit(
            "LEAD_CAPTURADO",
            "Cadastro público recebido. Modalidade: " + interest_type
            + ". Compartilhamento autorizado: "
            + ("sim" if consent_share else "não"),
            company_id=None,
            user_id=None
        )
        db.session.commit()
        if consent_whatsapp:
            sender = globals().get("WHATSAPP_SEND_WELCOME")
            if sender:
                try:
                    sender(lead.id)
                except Exception:
                    db.session.rollback()
                    logger.exception("Falha ao processar a fila de boas-vindas do WhatsApp.")
        flash("Solicitação recebida. A equipe poderá entrar em contato conforme a autorização fornecida.", "success")
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Erro ao receber cadastro público.")
        flash("Não foi possível concluir o envio. Tente novamente.", "error")

    return redirect(url_for("landing") + "#cadastro")


# ------------------------------------------------------------
# TELA DE LOGIN
# ------------------------------------------------------------

@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("dashboard"))

    requested_company_id = safe_int(request.args.get("empresa"))

    if request.method == "POST":
        email = normalize_email(request.form.get("email"))
        password = request.form.get("password", "")
        selected_role = clean_text(request.form.get("role"), 40)

        try:
            user = User.query.filter_by(email=email).first()

            company_allowed = True
            if user and user.role != ROLE_MASTER:
                company = (
                    db.session.get(Company, user.company_id)
                    if user.company_id else None
                )
                company_allowed = bool(company and company.active)
                if requested_company_id and user.company_id != requested_company_id:
                    company_allowed = False
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("Falha ao consultar usuário durante o login.")
            flash(
                "O sistema não conseguiu acessar os dados de login. "
                "Tente novamente em instantes.",
                "error"
            )
            return redirect(url_for("login"))

        if (
            not user
            or not user.active
            or not company_allowed
            or not user.verify_password(password)
        ):
            flash(
                "E-mail ou senha inválidos, ou acesso bloqueado. "
                "Verifique também o status da empresa.",
                "error"
            )
        elif (
            selected_role not in (ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR)
            or selected_role != user.role
        ):
            flash("Selecione o perfil correto para este acesso.", "error")
        else:
            user_id = user.id
            company_id = user.company_id
            must_change_password = bool(user.must_change_password)

            # Persiste os dados essenciais do acesso antes da auditoria.
            try:
                user.last_login = utc_now()
                user.last_seen = utc_now()
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                logger.exception(
                    "Falha ao atualizar os dados de acesso do usuário."
                )
                flash(
                    "Não foi possível concluir o acesso por uma falha "
                    "ao atualizar os dados do usuário.",
                    "error"
                )
                return redirect(url_for("login"))

            session.clear()
            session["uid"] = user_id
            session.permanent = True

            # Falha de auditoria não pode desfazer um login já validado.
            try:
                audit(
                    "LOGIN",
                    "Acesso realizado.",
                    company_id=company_id,
                    user_id=user_id
                )
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                logger.exception(
                    "Falha ao registrar auditoria do login; "
                    "acesso autenticado foi mantido."
                )

            if must_change_password:
                return redirect(url_for("change_password"))

            return redirect(url_for("dashboard"))

    login_company = None
    if requested_company_id:
        login_company = db.session.get(Company, requested_company_id)
        if login_company and not login_company.active:
            login_company = None

    return render_template_string(
        """
        <!doctype html>
        <html lang="pt-BR">
        <head>
          <meta charset="utf-8">
          <meta name="viewport" content="width=device-width,initial-scale=1">
          <title>Entrar | Vértika Lead Hunter</title>
          <style>{{ style|safe }}</style>
        </head>
        <body class="auth-bg">
          <div class="auth-card">
            <div class="auth-brand">
              <div class="brand-mark">V</div>
              <h1>VÉRTIKA LEAD HUNTER</h1>
              <p>INTELIGÊNCIA · TECNOLOGIA · OPORTUNIDADES</p>
              <div style="margin-top:12px;padding:10px;border-radius:10px;background:#f0f5fa">
                <strong style="color:#0d2039">VÉRTIKA</strong>
                <div style="font-size:12px;color:#52677e">Plataforma estratégica</div>
                {% if login_company %}
                  <div style="margin-top:8px;border-top:1px solid #dce5ef;padding-top:8px">
                    <strong>{{ login_company.trade_name or login_company.name }}</strong>
                    <div style="font-size:12px;color:#52677e">Portal da empresa</div>
                  </div>
                {% else %}
                  <div style="margin-top:8px;font-size:12px;color:#52677e">Portal de empresas parceiras</div>
                {% endif %}
              </div>
            </div>

            {% with messages = get_flashed_messages(with_categories=true) %}
              {% for category, message in messages %}
                <div class="flash {{ category }}">{{ message }}</div>
              {% endfor %}
            {% endwith %}

            <form method="post">
              {{ csrf|safe }}

              <label for="login-role">Escolha seu perfil</label>
              <select id="login-role" name="role" required>
                <option value="">Selecione o tipo de acesso</option>
                <option value="MASTER" title="Gerencia todas as empresas e equipes da Vértika.">MASTER</option>
                <option value="COMPANY_ADMIN" title="Acessa somente a própria empresa e seus colaboradores.">Administrador da empresa</option>
                <option value="COLLABORATOR" title="Acessa somente os leads atribuídos ou autorizados para você.">Colaborador</option>
              </select>

              <label>E-mail</label>
              <input type="email" name="email" autocomplete="username"
                     maxlength="180" required>

              <label>Senha</label>
              <div class="password-wrap">
                <input id="login-password" type="password" name="password"
                       autocomplete="current-password" required>
                <button class="password-toggle" type="button"
                        onclick="togglePassword('login-password',this)">
                  Mostrar
                </button>
              </div>

              <button class="btn btn-primary"
                      style="width:100%;margin-top:22px" type="submit">
                Entrar no sistema
              </button>
            </form>

            <div class="auth-links">
              <a href="{{ url_for('forgot_password') }}">Esqueci minha senha</a>
              <a href="{{ url_for('landing') }}">Voltar ao início</a>
            </div>
          </div>

          <script>
          function togglePassword(id, button) {
              const field = document.getElementById(id);
              if (!field) return;
              if (field.type === "password") {
                  field.type = "text";
                  button.textContent = "Ocultar";
              } else {
                  field.type = "password";
                  button.textContent = "Mostrar";
              }
          }
          </script>
        </body>
        </html>
        """,
        style=STYLE,
        csrf=csrf_field(),
        login_company=login_company
    )


# ------------------------------------------------------------
# SAIR
# ------------------------------------------------------------

@app.route("/logout")
@login_required
def logout():
    user = current_user()

    if user:
        audit(
            "LOGOUT",
            "Usuário encerrou a sessão.",
            company_id=user.company_id,
            user_id=user.id
        )
        db.session.commit()

    session.clear()
    flash("Você saiu do sistema.", "success")
    return redirect(url_for("login"))


# ------------------------------------------------------------
# RECUPERAÇÃO DE SENHA
# O link é enviado por e-mail somente com SMTP configurado.
# ------------------------------------------------------------

@app.route("/esqueci-senha", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = normalize_email(request.form.get("email"))
        user = User.query.filter_by(email=email, active=True).first()

        # Resposta genérica para não revelar se o e-mail existe.
        if user:
            raw_token = secrets.token_urlsafe(40)

            reset = PasswordReset(
                user_id=user.id,
                token_hash=generate_password_hash(raw_token),
                expires_at=utc_now() + timedelta(minutes=30),
                created_at=utc_now()
            )

            db.session.add(reset)
            db.session.commit()

            reset_url = url_for(
                "reset_password",
                token=raw_token,
                _external=True
            )

            sent = send_email(
                user.email,
                "Recuperação de senha — Vértika Lead Hunter",
                (
                    "Recebemos uma solicitação de recuperação de senha.\n\n"
                    "Use o link abaixo em até 30 minutos:\n"
                    + reset_url
                    + "\n\nSe você não solicitou esta alteração, ignore este e-mail."
                )
            )

            if not sent:
                logger.warning(
                    "Recuperação solicitada, mas SMTP não enviou o e-mail."
                )

        flash(
            "Se o endereço estiver cadastrado, você receberá instruções "
            "de recuperação. Verifique também o spam.",
            "success"
        )
        return redirect(url_for("forgot_password"))

    return render_template_string(
        """
        <!doctype html>
        <html lang="pt-BR">
        <head>
          <meta charset="utf-8">
          <meta name="viewport" content="width=device-width,initial-scale=1">
          <title>Recuperar senha</title>
          <style>{{ style|safe }}</style>
        </head>
        <body class="auth-bg">
          <div class="auth-card">
            <div class="auth-brand">
              <div class="brand-mark">V</div>
              <h1>Recuperar acesso</h1>
              <p>VÉRTIKA LEAD HUNTER</p>
            </div>

            {% with messages = get_flashed_messages(with_categories=true) %}
              {% for category, message in messages %}
                <div class="flash {{ category }}">{{ message }}</div>
              {% endfor %}
            {% endwith %}

            <form method="post">
              {{ csrf|safe }}
              <label>Seu e-mail cadastrado</label>
              <input type="email" name="email" required maxlength="180">
              <button class="btn btn-primary"
                      style="width:100%;margin-top:20px" type="submit">
                Solicitar recuperação
              </button>
            </form>

            <div class="auth-links">
              <a href="{{ url_for('login') }}">Voltar ao login</a>
            </div>
          </div>
        </body>
        </html>
        """,
        style=STYLE,
        csrf=csrf_field()
    )


# ------------------------------------------------------------
# DEFINIR NOVA SENHA PELO LINK DE RECUPERAÇÃO
# ------------------------------------------------------------

@app.route("/redefinir-senha/<token>", methods=["GET", "POST"])
def reset_password(token):
    resets = PasswordReset.query.filter(
        PasswordReset.used_at.is_(None),
        PasswordReset.expires_at > utc_now()
    ).order_by(PasswordReset.created_at.desc()).limit(30).all()

    valid_reset = None

    for item in resets:
        if check_password_hash(item.token_hash, token):
            valid_reset = item
            break

    if not valid_reset:
        flash("Link inválido ou expirado. Solicite uma nova recuperação.", "error")
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        password = request.form.get("password", "")
        confirmation = request.form.get("confirmation", "")

        if len(password) < 10:
            flash("A senha precisa ter pelo menos 10 caracteres.", "warning")
        elif password != confirmation:
            flash("As senhas não conferem.", "warning")
        else:
            user = db.session.get(User, valid_reset.user_id)

            if not user or not user.active:
                abort(403)

            user.set_password(password)
            user.must_change_password = False

            # Invalida todos os links de recuperação pendentes desta conta,
            # evitando que um link antigo volte a redefinir a senha depois.
            PasswordReset.query.filter_by(
                user_id=user.id,
                used_at=None
            ).update(
                {"used_at": utc_now()},
                synchronize_session=False
            )

            audit(
                "SENHA_RECUPERADA",
                "Senha redefinida pelo link de recuperação.",
                company_id=user.company_id,
                user_id=user.id
            )

            db.session.commit()

            flash("Senha alterada. Faça login com a nova senha.", "success")
            return redirect(url_for("login"))

    return render_template_string(
        """
        <!doctype html>
        <html lang="pt-BR">
        <head>
          <meta charset="utf-8">
          <meta name="viewport" content="width=device-width,initial-scale=1">
          <title>Nova senha</title>
          <style>{{ style|safe }}</style>
        </head>
        <body class="auth-bg">
          <div class="auth-card">
            <div class="auth-brand">
              <div class="brand-mark">V</div>
              <h1>Nova senha</h1>
              <p>VÉRTIKA LEAD HUNTER</p>
            </div>

            {% with messages = get_flashed_messages(with_categories=true) %}
              {% for category, message in messages %}
                <div class="flash {{ category }}">{{ message }}</div>
              {% endfor %}
            {% endwith %}

            <form method="post">
              {{ csrf|safe }}

              <label>Nova senha</label>
              <div class="password-wrap">
                <input id="new-password" type="password" name="password"
                       minlength="10" required>
                <button class="password-toggle" type="button"
                        onclick="togglePassword('new-password',this)">
                  Mostrar
                </button>
              </div>

              <label>Confirme a nova senha</label>
              <div class="password-wrap">
                <input id="confirm-new-password" type="password" name="confirmation"
                       minlength="10" required>
                <button class="password-toggle" type="button"
                        onclick="togglePassword('confirm-new-password',this)">Mostrar</button>
              </div>

              <button class="btn btn-primary"
                      style="width:100%;margin-top:20px" type="submit">
                Salvar nova senha
              </button>
            </form>
          </div>

          <script>
          function togglePassword(id, button) {
              const field = document.getElementById(id);
              if (!field) return;
              if (field.type === "password") {
                  field.type = "text";
                  button.textContent = "Ocultar";
              } else {
                  field.type = "password";
                  button.textContent = "Mostrar";
              }
          }
          </script>
        </body>
        </html>
        """,
        style=STYLE,
        csrf=csrf_field()
    )


# ============================================================
# FIM DA PARTE 2/4
# NÃO EXECUTE AINDA.
# CONTINUE COM A PARTE 3.
# ============================================================
# ============================================================
# VÉRTIKA LEAD HUNTER
# PARTE 3/4 — LEADS, PESQUISAS, EMPRESAS E GESTÃO
# Cole abaixo da Parte 2
# ============================================================

from sqlalchemy import func
from datetime import date


# ------------------------------------------------------------
# FUNÇÕES AUXILIARES DE ACESSO
# ------------------------------------------------------------

def get_lead_or_404(lead_id):
    lead = db.session.get(Lead, lead_id)

    if not lead:
        abort(404)

    user = current_user()

    if user.role != ROLE_MASTER:
        if lead.company_id != user.company_id:
            abort(403)

        if (
            user.role == ROLE_COLLABORATOR
            and lead.assigned_user_id != user.id
        ):
            abort(403)

    return lead


def get_company_or_404(company_id):
    company = db.session.get(Company, company_id)

    if not company:
        abort(404)

    user = current_user()

    if user.role != ROLE_MASTER and company.id != user.company_id:
        abort(403)

    return company


def can_manage_team(user=None):
    user = user or current_user()
    return bool(user and user.role in (ROLE_MASTER, ROLE_ADMIN))


def safe_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def lead_status_badge(status):
    colors = {
        "Novo": "#e8f1fb",
        "Em contato": "#fff3d8",
        "Qualificado": "#e5f4ec",
        "Proposta": "#eee9fb",
        "Convertido": "#dff5e9",
        "Perdido": "#fce8e8"
    }

    color = colors.get(status, "#edf1f5")

    return (
        '<span style="display:inline-block;padding:5px 9px;'
        'border-radius:20px;background:'
        + color
        + ';font-size:11px;font-weight:800">'
        + html.escape(status or "Novo")
        + '</span>'
    )


# ------------------------------------------------------------
# META COMERCIAL INDIVIDUAL
# ------------------------------------------------------------

@app.route("/minha-meta", methods=["POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR)
def set_sales_goal():
    actor = current_user()
    target = safe_int(request.form.get("monthly_goal"))
    if target is None or target < 1 or target > 10000:
        flash("Defina uma meta mensal entre 1 e 10.000 conversões.", "warning")
        return redirect(url_for("dashboard"))
    month = utc_now().strftime("%Y-%m")
    entry = AuditLog(
        company_id=actor.company_id,
        user_id=actor.id,
        action="META_COMERCIAL",
        details=json.dumps({"month": month, "target": target}),
        created_at=utc_now()
    )
    db.session.add(entry)
    db.session.commit()
    flash("Sua meta mensal foi atualizada.", "success")
    return redirect(url_for("dashboard"))


# ------------------------------------------------------------
# PAINEL PRINCIPAL
# ------------------------------------------------------------

@app.route("/painel")
@login_required
def dashboard():
    user = current_user()

    if user.role == ROLE_MASTER:
        total = Lead.query.count()
        novos = Lead.query.filter_by(status="Novo").count()
        convertidos = Lead.query.filter_by(status="Convertido").count()
        empresas = Company.query.count()
        usuarios = User.query.count()

    elif user.role == ROLE_ADMIN:
        base = Lead.query.filter_by(company_id=user.company_id)
        total = base.count()
        novos = base.filter_by(status="Novo").count()
        convertidos = base.filter_by(status="Convertido").count()
        empresas = 1
        usuarios = User.query.filter_by(
            company_id=user.company_id
        ).count()

    else:
        base = Lead.query.filter_by(
            company_id=user.company_id,
            assigned_user_id=user.id
        )
        total = base.count()
        novos = base.filter_by(status="Novo").count()
        convertidos = base.filter_by(status="Convertido").count()
        empresas = 0
        usuarios = 1

    em_contato = lead_scope(
        Lead.query.filter_by(status="Em contato")
    ).count()

    qualificados = lead_scope(
        Lead.query.filter_by(status="Qualificado")
    ).count()

    propostas = lead_scope(
        Lead.query.filter_by(status="Proposta")
    ).count()

    perdidos = lead_scope(
        Lead.query.filter_by(status="Perdido")
    ).count()

    conversion_rate = round((convertidos / total) * 100, 1) if total else 0
    qualification_rate = round(
        ((qualificados + propostas + convertidos) / total) * 100, 1
    ) if total else 0

    goal_panel = ""
    if user.role == ROLE_COLLABORATOR:
        current_month = utc_now().strftime("%Y-%m")
        goal_target = 0
        goal_record = AuditLog.query.filter_by(
            user_id=user.id, action="META_COMERCIAL"
        ).order_by(AuditLog.created_at.desc()).first()
        if goal_record:
            try:
                saved_goal = json.loads(goal_record.details or "{}")
                if saved_goal.get("month") == current_month:
                    goal_target = safe_int(saved_goal.get("target"), 0) or 0
            except (TypeError, ValueError):
                goal_target = 0
        month_start = datetime.strptime(current_month + "-01", "%Y-%m-%d")
        month_converted = lead_scope(
            Lead.query.filter(
                Lead.status == "Convertido",
                Lead.updated_at >= month_start
            )
        ).count()
        progress = min(100, round(month_converted / goal_target * 100)) if goal_target else 0
        goal_panel = """
        <div class="panel">
          <div style="display:flex;justify-content:space-between;gap:12px;align-items:center;flex-wrap:wrap">
            <div><h3>Minha meta do mês</h3>
              <p class="muted">Acompanhe suas conversões realizadas neste mês.</p>
            </div>
            <strong style="font-size:24px">{done} / {target}</strong>
          </div>
          <div style="height:12px;background:#e8edf4;border-radius:20px;overflow:hidden;margin:12px 0">
            <div style="height:12px;width:{progress}%;background:linear-gradient(90deg,#1677d2,#20a1ed);border-radius:20px"></div>
          </div>
          <p class="muted">{progress}% da meta mensal alcançada</p>
          <form method="post" action="{url}" style="display:flex;gap:10px;align-items:end;flex-wrap:wrap">
            {csrf}
            <div style="min-width:150px;flex:1">
              <label for="monthly-goal">Definir meta de conversões</label>
              <input id="monthly-goal" name="monthly_goal" type="number" min="1" max="10000" value="{target_value}" required>
            </div>
            <button class="btn btn-primary" type="submit">Salvar meta</button>
          </form>
        </div>
        """.format(
            done=month_converted,
            target=goal_target or "—",
            target_value=goal_target or 10,
            progress=progress,
            url=url_for("set_sales_goal"),
            csrf=csrf_field()
        )

    quick_actions = (
        '<a class="btn btn-primary" href="' + url_for("leads") + '">Gerenciar oportunidades</a> '
        '<a class="btn btn-light" href="' + url_for("interest_calculator") + '">Calculadora</a> '
        '<a class="btn btn-light" href="' + url_for("help_center") + '">Central de Ajuda</a>'
    )
    if user.role in (ROLE_MASTER, ROLE_ADMIN):
        quick_actions += (
            ' <a class="btn btn-light" href="' + url_for("campaigns") + '">Gerenciar campanhas</a>'
        )
    if user.role == ROLE_MASTER:
        master_shortcuts = """
        <section class="master-shortcuts" aria-label="Atalhos do Portal Master">
          <a class="master-shortcut" href="{leads}"><span class="master-shortcut-icon">◎</span><span><strong>Leads e qualificação</strong><small>Consultar, qualificar e acompanhar oportunidades</small></span></a>
          <a class="master-shortcut" href="{routing}"><span class="master-shortcut-icon">⇄</span><span><strong>Distribuição inteligente</strong><small>Regras, equipes e encaminhamento</small></span></a>
          <a class="master-shortcut" href="{marketing}"><span class="master-shortcut-icon">↗</span><span><strong>Marketing e tráfego</strong><small>Campanhas, investimento e resultados</small></span></a>
          <a class="master-shortcut" href="{entries}"><span class="master-shortcut-icon">＋</span><span><strong>Lançamentos financeiros</strong><small>Registrar receitas e despesas</small></span></a>
          <a class="master-shortcut" href="{closing}"><span class="master-shortcut-icon">▤</span><span><strong>Pré-fechamento mensal</strong><small>Conferir valores e enviar para aprovação</small></span></a>
          <a class="master-shortcut" href="{reports}"><span class="master-shortcut-icon">▥</span><span><strong>Relatórios diários</strong><small>Resumo operacional e financeiro</small></span></a>
          <a class="master-shortcut" href="{brain}"><span class="master-shortcut-icon">✧</span><span><strong>Segundo cérebro</strong><small>Decisões, conhecimento e compartilhamento</small></span></a>
          <a class="master-shortcut" href="{companies}"><span class="master-shortcut-icon">▦</span><span><strong>Empresas e equipe</strong><small>Administrar empresas e colaboradores</small></span></a>
        </section>
        """.format(
            leads=url_for("leads"), routing=url_for("routing"),
            marketing=url_for("marketing_dashboard"),
            entries=url_for("financial_entries"),
            closing=url_for("financial_closing"),
            reports=url_for("daily_reports"), brain=url_for("second_brain"),
            companies=url_for("companies")
        )
    else:
        master_shortcuts = ""

    recent_query = lead_scope(
        Lead.query.order_by(Lead.created_at.desc())
    )
    recent = recent_query.limit(8).all()

    rows = ""

    for lead in recent:
        rows += """
        <tr>
          <td>{name}</td>
          <td>{modality}</td>
          <td>{status}</td>
          <td>{created}</td>
          <td><a href="{url}">Abrir</a></td>
        </tr>
        """.format(
            name=html.escape(lead.name),
            modality=html.escape(lead.modality or "-"),
            status=lead_status_badge(lead.status),
            created=format_local_datetime(lead.created_at, "%d/%m/%Y")
                if lead.created_at else "-",
            url=url_for("lead_detail", lead_id=lead.id)
        )

    content = """
    <div class="grid">
      <div class="panel">
        <div class="muted">Total de oportunidades</div>
        <div style="font-size:32px;font-weight:900">{total}</div>
      </div>
      <div class="panel">
        <div class="muted">Novos leads</div>
        <div style="font-size:32px;font-weight:900">{novos}</div>
      </div>
      <div class="panel">
        <div class="muted">Em contato</div>
        <div style="font-size:32px;font-weight:900">{contato}</div>
      </div>
      <div class="panel">
        <div class="muted">Qualificados</div>
        <div style="font-size:32px;font-weight:900">{qualificados}</div>
      </div>
      <div class="panel">
        <div class="muted">Propostas</div>
        <div style="font-size:32px;font-weight:900">{propostas}</div>
      </div>
      <div class="panel">
        <div class="muted">Convertidos</div>
        <div style="font-size:32px;font-weight:900">{convertidos}</div>
      </div>
      <div class="panel">
        <div class="muted">Perdidos</div>
        <div style="font-size:32px;font-weight:900">{perdidos}</div>
      </div>
      <div class="panel">
        <div class="muted">Empresas / usuários visíveis</div>
        <div style="font-size:32px;font-weight:900">{empresas} / {usuarios}</div>
      </div>
    </div>

    {master_shortcuts}

    <div class="panel">
      <h3>Acesso rápido</h3>
      <p class="muted">Atalhos para as tarefas mais usadas no seu perfil.</p>
      {quick_actions}
    </div>

    {goal_panel}

    <div class="grid">
      <div class="panel">
        <div class="muted">Taxa de conversão</div>
        <div style="font-size:28px;font-weight:900">{conversion_rate}%</div>
        <small class="muted">Convertidos sobre o total visível</small>
      </div>
      <div class="panel">
        <div class="muted">Oportunidades qualificadas</div>
        <div style="font-size:28px;font-weight:900">{qualification_rate}%</div>
        <small class="muted">Qualificados, propostas e convertidos</small>
      </div>
    </div>

    <div class="panel">
      <h3>Funil comercial</h3>
      <div style="display:grid;gap:9px">
        {bars}
      </div>
    </div>

    <div class="panel">
      <h3>Oportunidades recentes</h3>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Nome</th><th>Modalidade</th><th>Status</th>
              <th>Entrada</th><th>Ação</th>
            </tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      </div>
    </div>
    """.format(
        total=total,
        novos=novos,
        contato=em_contato,
        qualificados=qualificados,
        propostas=propostas,
        convertidos=convertidos,
        perdidos=perdidos,
        empresas=empresas,
        usuarios=usuarios,
        rows=rows,
        quick_actions=quick_actions,
        master_shortcuts=master_shortcuts,
        goal_panel=goal_panel,
        conversion_rate=conversion_rate,
        qualification_rate=qualification_rate,
        bars="".join([
            '<div><b>{}</b><div style="background:#e7edf4;'
            'height:13px;border-radius:20px;overflow:hidden">'
            '<div style="width:{}%;height:13px;background:#1677d2"></div>'
            '</div><small>{}</small></div>'.format(
                html.escape(label),
                min(100, round((value / max(total, 1)) * 100)),
                value
            )
            for label, value in [
                ("Novo", novos),
                ("Em contato", em_contato),
                ("Qualificado", qualificados),
                ("Proposta", propostas),
                ("Convertido", convertidos),
                ("Perdido", perdidos)
            ]
        ])
    )

    return page("Painel executivo", content, user)


# ------------------------------------------------------------
# LISTA DE LEADS E PESQUISA INTERNA
# ------------------------------------------------------------

@app.route("/leads")
@login_required
def leads():
    user = current_user()

    query = lead_scope(Lead.query)

    term = clean_text(request.args.get("q"), 150)
    status = clean_text(request.args.get("status"), 40)
    modality = clean_text(request.args.get("modality"), 100)

    if term:
        like = "%" + term + "%"
        query = query.filter(or_(
            Lead.name.ilike(like),
            Lead.email.ilike(like),
            Lead.phone.ilike(like),
            Lead.city.ilike(like),
            Lead.state.ilike(like)
        ))

    if status in LEAD_STATUSES:
        query = query.filter(Lead.status == status)

    if modality in MODALITIES:
        query = query.filter(Lead.modality == modality)

    records = query.order_by(Lead.created_at.desc()).limit(300).all()

    rows = ""

    for lead in records:
        rows += """
        <tr>
          <td>{name}</td>
          <td>{phone}</td>
          <td>{modality}</td>
          <td>{state}</td>
          <td>{status}</td>
          <td><a href="{url}">Detalhes</a></td>
        </tr>
        """.format(
            name=html.escape(lead.name),
            phone=html.escape(lead.phone or "-"),
            modality=html.escape(lead.modality or "-"),
            state=html.escape(lead.state or "-"),
            status=lead_status_badge(lead.status),
            url=url_for("lead_detail", lead_id=lead.id)
        )

    content = """
    <div class="panel">
      <form method="get">
        <label>Pesquisar nesta área</label>
        <input name="q" value="{term}"
               placeholder="Nome, telefone, e-mail, cidade ou estado">

        <div class="grid">
          <div>
            <label>Status</label>
            <select name="status">
              <option value="">Todos</option>
              {status_options}
            </select>
          </div>
          <div>
            <label>Modalidade</label>
            <select name="modality">
              <option value="">Todas</option>
              {modality_options}
            </select>
          </div>
        </div>

        <button class="btn btn-primary" style="margin-top:15px">
          Pesquisar
        </button>
        <a class="btn btn-light" href="{export_url}">Exportar CSV</a>
        <a class="btn btn-light" href="{xlsx_url}">Exportar Excel</a>
        <a class="btn btn-light" href="{import_url}">Importar CSV</a>
      </form>
    </div>

    <div class="panel">
      <h3>Oportunidades encontradas: {count}</h3>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Nome</th><th>Telefone</th><th>Modalidade</th>
              <th>Região</th><th>Status</th><th></th>
            </tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      </div>
    </div>
    """.format(
        term=html.escape(term),
        status_options="".join(
            '<option value="{0}" {1}>{0}</option>'.format(
                html.escape(s),
                "selected" if status == s else ""
            )
            for s in LEAD_STATUSES
        ),
        modality_options="".join(
            '<option value="{0}" {1}>{0}</option>'.format(
                html.escape(m),
                "selected" if modality == m else ""
            )
            for m in MODALITIES
        ),
        export_url=url_for("export_leads"),
        xlsx_url=url_for("export_leads_xlsx"),
        import_url=url_for("import_leads"),
        count=len(records),
        rows=rows
    )

    return page("Gestão de leads", content, user)


# ------------------------------------------------------------
# DETALHES E ATUALIZAÇÃO DE LEAD
# ------------------------------------------------------------

@app.route("/lead/<int:lead_id>", methods=["GET", "POST"])
@login_required
def lead_detail(lead_id):
    lead = get_lead_or_404(lead_id)
    user = current_user()

    if request.method == "POST":
        new_status = clean_text(request.form.get("status"), 40)
        notes = clean_text(request.form.get("notes"), 5000)

        if new_status not in LEAD_STATUSES:
            flash("Status inválido.", "warning")
            return redirect(url_for("lead_detail", lead_id=lead.id))

        old_status = lead.status
        old_assignee_id = lead.assigned_user_id

        # Somente MASTER ou Administrador da Empresa pode atribuir
        # oportunidades, e apenas a colaboradores ativos da mesma empresa.
        if user.role in (ROLE_MASTER, ROLE_ADMIN) and lead.company_id:
            raw_assignee = request.form.get("assigned_user_id", "").strip()

            if raw_assignee:
                assignee_id = safe_int(raw_assignee)
                assignee = User.query.filter_by(
                    id=assignee_id,
                    company_id=lead.company_id,
                    role=ROLE_COLLABORATOR,
                    active=True
                ).first()

                if not assignee:
                    abort(400, description="Colaborador inválido para esta empresa.")

                lead.assigned_user_id = assignee.id
            else:
                lead.assigned_user_id = None

        lead.status = new_status
        lead.notes = notes
        lead.updated_at = utc_now()

        log = ContactLog(
            lead_id=lead.id,
            user_id=user.id,
            channel=clean_text(request.form.get("channel"), 40) or "Manual",
            result=clean_text(request.form.get("result"), 120),
            notes=clean_text(request.form.get("contact_notes"), 3000),
            next_followup=datetime.strptime(
                request.form["next_followup"], "%Y-%m-%dT%H:%M"
            ) if request.form.get("next_followup") else None
        )

        db.session.add(log)

        audit(
            "LEAD_ATUALIZADO",
            "Status: {} -> {}".format(old_status, new_status),
            company_id=lead.company_id,
            user_id=user.id
        )

        if old_assignee_id != lead.assigned_user_id:
            audit(
                "LEAD_ATRIBUIDO",
                "Responsável alterado: {} -> {}".format(
                    old_assignee_id or "Sem atribuição",
                    lead.assigned_user_id or "Sem atribuição"
                ),
                company_id=lead.company_id,
                user_id=user.id
            )

        db.session.commit()
        flash("Oportunidade atualizada.", "success")

        return redirect(url_for("lead_detail", lead_id=lead.id))

    logs = ContactLog.query.filter_by(
        lead_id=lead.id
    ).order_by(ContactLog.created_at.desc()).limit(50).all()

    log_rows = ""

    for item in logs:
        log_rows += """
        <tr>
          <td>{date}</td>
          <td>{channel}</td>
          <td>{result}</td>
          <td>{notes}</td>
        </tr>
        """.format(
            date=format_local_datetime(item.created_at),
            channel=html.escape(item.channel or "-"),
            result=html.escape(item.result or "-"),
            notes=html.escape(item.notes or "-")
        )

    assignment_field = ""

    if user.role in (ROLE_MASTER, ROLE_ADMIN) and lead.company_id:
        collaborators = User.query.filter_by(
            company_id=lead.company_id,
            role=ROLE_COLLABORATOR,
            active=True
        ).order_by(User.name.asc()).all()

        assignee_options = (
            '<option value="">Sem responsável</option>'
            + "".join(
                '<option value="{}" {}>{}</option>'.format(
                    item.id,
                    "selected" if lead.assigned_user_id == item.id else "",
                    html.escape(item.name)
                )
                for item in collaborators
            )
        )

        assignment_field = (
            '<label>Responsável pelo atendimento</label>'
            '<select name="assigned_user_id">'
            + assignee_options
            + '</select>'
        )

    content = """
    <div class="panel">
      <h3>{name}</h3>
      <p><b>Telefone:</b> {phone}</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <a class="btn btn-primary" href="tel:{phone_link}">Ligar para o lead</a>
        <a class="btn btn-light" href="{whatsapp_link}" target="_blank" rel="noopener">Abrir WhatsApp</a>
      </div>
      <p><b>E-mail:</b> {email}</p>
      <p><b>Modalidade:</b> {modality}</p>
      <p><b>Localização:</b> {city} / {state}</p>
      <p><b>Origem:</b> {source}</p>
      <p><b>Consentimento para contato:</b> {contact}</p>
      <p><b>Consentimento para compartilhamento:</b> {share}</p>
      <p><b>Cadastro:</b> {created}</p>
    </div>

    <div class="panel">
      <h3>Atualizar atendimento</h3>
      <form method="post">
        {csrf}

        <label>Status</label>
        <select name="status">
          {status_options}
        </select>

        <label>Observações internas</label>
        <textarea name="notes">{notes}</textarea>

        <label>Canal de contato</label>
        <select name="channel">
          <option>Manual</option>
          <option>WhatsApp</option>
          <option>Telefone</option>
          <option>E-mail</option>
          <option>Presencial</option>
        </select>

        <label>Resultado do contato</label>
        <select name="result">
          <option value="">Selecione</option>
          <option>Atendeu</option>
          <option>Não atendeu</option>
          <option>Ocupado</option>
          <option>Número inválido</option>
          <option>Retorno agendado</option>
          <option>Conseguiu contato no WhatsApp</option>
          <option>Não conseguiu contato no WhatsApp</option>
          <option>Solicitou proposta</option>
          <option>Sem interesse</option>
        </select>

        <label>Observação deste contato</label>
        <textarea name="contact_notes"></textarea>

        <label>Próximo acompanhamento</label>
        <input type="datetime-local" name="next_followup">

        {assignment_field}

        <button class="btn btn-primary" style="margin-top:15px">
          Salvar atualização
        </button>
      </form>
    </div>

    <div class="panel">
      <h3>Histórico de contatos</h3>
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Data</th><th>Canal</th><th>Resultado</th><th>Observações</th></tr>
          </thead>
          <tbody>{logs}</tbody>
        </table>
      </div>
    </div>
    """.format(
        name=html.escape(lead.name),
        phone=html.escape(lead.phone or "-"),
        phone_link=html.escape(normalize_phone(lead.phone or ""), quote=True),
        whatsapp_link=html.escape(
            "https://wa.me/" + normalize_phone(lead.phone or ""),
            quote=True
        ),
        email=html.escape(lead.email or "-"),
        modality=html.escape(lead.modality or "-"),
        city=html.escape(lead.city or "-"),
        state=html.escape(lead.state or "-"),
        source=html.escape(lead.source or "-"),
        contact="Sim" if lead.consent_contact else "Não",
        share="Sim" if lead.consent_share else "Não",
        created=format_local_datetime(lead.created_at),
        csrf=csrf_field(),
        notes=html.escape(lead.notes or ""),
        logs=log_rows,
        assignment_field=assignment_field,
        status_options="".join(
            '<option value="{0}" {1}>{0}</option>'.format(
                html.escape(s),
                "selected" if lead.status == s else ""
            )
            for s in LEAD_STATUSES
        )
    )

    return page("Detalhes da oportunidade", content, user)


# ------------------------------------------------------------
# CRIAR LEAD MANUALMENTE
# ------------------------------------------------------------

@app.route("/leads/novo", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def create_lead():
    user = current_user()

    if request.method == "POST":
        name = clean_text(request.form.get("name"), 180)
        phone = normalize_phone(request.form.get("phone"))
        modality = clean_text(request.form.get("modality"), 100)

        if not name or len(phone) < 10 or modality not in MODALITIES:
            flash("Preencha os campos obrigatórios corretamente.", "warning")
            return redirect(url_for("create_lead"))

        lead = Lead(
            company_id=None if user.role == ROLE_MASTER else user.company_id,
            name=name,
            phone=phone,
            email=normalize_email(request.form.get("email")) or None,
            modality=modality,
            city=clean_text(request.form.get("city"), 120),
            state=clean_text(request.form.get("state"), 80),
            source="Cadastro manual",
            status="Novo",
            # Cadastro manual não presume autorização de contato.
            consent_contact=False,
            consent_share=False,
            consent_text="Cadastro manual. Consentimentos não informados.",
            created_at=utc_now(),
            updated_at=utc_now()
        )

        db.session.add(lead)
        audit(
            "LEAD_MANUAL",
            "Cadastro manual realizado sem presumir consentimento.",
            company_id=lead.company_id,
            user_id=user.id
        )
        db.session.commit()

        flash("Lead cadastrado. Verifique a base legal antes de contatar.", "success")
        return redirect(url_for("leads"))

    content = """
    <div class="panel">
      <form method="post">
        {csrf}
        <label>Nome *</label>
        <input name="name" required maxlength="180">

        <label>Telefone *</label>
        <input name="phone" required maxlength="30">

        <label>E-mail</label>
        <input name="email" type="email">

        <label>Modalidade *</label>
        <select name="modality" required>
          <option value="">Selecione</option>
          {modalities}
        </select>

        <label>Cidade</label>
        <input name="city">

        <label>Estado</label>
        <input name="state">

        <button class="btn btn-primary" style="margin-top:15px">
          Cadastrar lead
        </button>
      </form>
    </div>
    """.format(
        csrf=csrf_field(),
        modalities="".join(
            '<option value="{0}">{0}</option>'.format(html.escape(m))
            for m in MODALITIES
        )
    )

    return page("Novo lead", content, user)


# ------------------------------------------------------------
# PESQUISA GLOBAL COM ESCOPO DE PERMISSÃO
# ------------------------------------------------------------

@app.route("/pesquisa")
@login_required
def global_search():
    user = current_user()
    term = clean_text(request.args.get("q"), 150)

    content = """
    <div class="panel">
      <form method="get">
        <label>Pesquisar em todo o sistema</label>
        <input name="q" value="{term}"
               placeholder="Digite nome, telefone, e-mail ou empresa">
        <button class="btn btn-primary" style="margin-top:12px">
          Pesquisar
        </button>
      </form>
    </div>
    """.format(term=html.escape(term))

    if term:
        like = "%" + term + "%"

        lead_query = lead_scope(Lead.query.filter(or_(
            Lead.name.ilike(like),
            Lead.email.ilike(like),
            Lead.phone.ilike(like),
            Lead.city.ilike(like),
            Lead.state.ilike(like)
        )))

        lead_results = lead_query.limit(50).all()

        content += "<div class='panel'><h3>Oportunidades</h3>"

        if lead_results:
            content += "<ul>"
            for lead in lead_results:
                content += (
                    "<li><a href='"
                    + url_for("lead_detail", lead_id=lead.id)
                    + "'>"
                    + html.escape(lead.name)
                    + " — "
                    + html.escape(lead.phone or "")
                    + "</a></li>"
                )
            content += "</ul>"
        else:
            content += "<p>Nenhuma oportunidade encontrada.</p>"

        content += "</div>"

        if user.role in (ROLE_MASTER, ROLE_ADMIN):
            if user.role == ROLE_MASTER:
                company_query = Company.query
            else:
                company_query = Company.query.filter_by(id=user.company_id)

            companies = company_query.filter(
                Company.name.ilike(like)
            ).limit(30).all()

            content += "<div class='panel'><h3>Empresas</h3><ul>"

            for company in companies:
                content += (
                    "<li><a href='"
                    + url_for("company_detail", company_id=company.id)
                    + "'>"
                    + html.escape(company.name)
                    + "</a></li>"
                )

            content += "</ul></div>"

            if user.role == ROLE_MASTER:
                users = User.query.filter(or_(
                    User.name.ilike(like),
                    User.email.ilike(like)
                )).limit(30).all()
            else:
                users = User.query.filter_by(
                    company_id=user.company_id
                ).filter(or_(
                    User.name.ilike(like),
                    User.email.ilike(like)
                )).limit(30).all()

            content += "<div class='panel'><h3>Usuários</h3><ul>"

            for item in users:
                content += (
                    "<li>"
                    + html.escape(item.name)
                    + " — "
                    + html.escape(item.email)
                    + "</li>"
                )

            content += "</ul></div>"

    return page("Pesquisa global", content, user)


# ------------------------------------------------------------
# IMPORTAÇÃO DE LEADS POR CSV
# Arquivo esperado: nome,telefone,email,modalidade,cidade,estado
# Importação não cria consentimento automaticamente.
# ------------------------------------------------------------

@app.route("/leads/importar", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def import_leads():
    user = current_user()

    if request.method == "POST":
        uploaded = request.files.get("file")

        if not uploaded or not uploaded.filename.lower().endswith(".csv"):
            flash("Envie um arquivo CSV.", "warning")
            return redirect(url_for("import_leads"))

        try:
            raw = uploaded.read().decode("utf-8-sig")
            reader = csv.DictReader(io.StringIO(raw))

            created = 0
            duplicates = 0
            invalid = 0

            for row in reader:
                name = clean_text(row.get("nome") or row.get("name"), 180)
                phone = normalize_phone(
                    row.get("telefone") or row.get("phone")
                )

                if not name or len(phone) < 10:
                    invalid += 1
                    continue

                # Deduplicação respeita o escopo do tenant.
                # MASTER importa para a fila central (sem empresa);
                # cada empresa compara somente seus próprios registros.
                existing_query = Lead.query.filter_by(phone=phone)

                if user.role == ROLE_MASTER:
                    existing_query = existing_query.filter(
                        Lead.company_id.is_(None)
                    )
                else:
                    if not user.company_id:
                        abort(403)
                    existing_query = existing_query.filter_by(
                        company_id=user.company_id
                    )

                if existing_query.first():
                    duplicates += 1
                    continue

                modality = clean_text(
                    row.get("modalidade") or row.get("modality"),
                    100
                )

                if modality not in MODALITIES:
                    invalid += 1
                    continue

                lead = Lead(
                    company_id=(
                        None if user.role == ROLE_MASTER
                        else user.company_id
                    ),
                    name=name,
                    phone=phone,
                    email=normalize_email(
                        row.get("email")
                    ) or None,
                    modality=modality,
                    city=clean_text(row.get("cidade") or row.get("city"), 120),
                    state=clean_text(row.get("estado") or row.get("state"), 80),
                    status="Novo",
                    source="Importação CSV",
                    consent_contact=False,
                    consent_share=False,
                    consent_text="Importado. Consentimento não comprovado.",
                    created_at=utc_now(),
                    updated_at=utc_now()
                )

                db.session.add(lead)
                created += 1

            audit(
                "IMPORTACAO_CSV",
                "Criados: {}; duplicados: {}; inválidos: {}".format(
                    created, duplicates, invalid
                ),
                company_id=None if user.role == ROLE_MASTER else user.company_id,
                user_id=user.id
            )

            db.session.commit()

            flash(
                "Importação concluída: {} criados, {} duplicados e {} inválidos. "
                "Nenhum consentimento foi presumido.".format(
                    created, duplicates, invalid
                ),
                "success"
            )

        except Exception:
            db.session.rollback()
            logger.exception("Erro na importação CSV.")
            flash("Não foi possível processar o arquivo.", "error")

        return redirect(url_for("leads"))

    content = """
    <div class="panel">
      <h3>Importar oportunidades</h3>
      <p>CSV com cabeçalhos: nome, telefone, email, modalidade, cidade, estado.</p>
      <p class="muted">
        A importação não concede autorização automática para contato
        ou compartilhamento. Verifique a base legal antes de utilizar os dados.
      </p>
      <form method="post" enctype="multipart/form-data">
        {csrf}
        <label>Arquivo CSV</label>
        <input type="file" name="file" accept=".csv" required>
        <button class="btn btn-primary" style="margin-top:15px">
          Importar arquivo
        </button>
      </form>
    </div>
    """.format(csrf=csrf_field())

    return page("Importar leads", content, user)


# ------------------------------------------------------------
# EXPORTAÇÃO CSV COM PROTEÇÃO CONTRA FÓRMULAS
# ------------------------------------------------------------

def csv_safe(value):
    value = str(value or "")

    if value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value

    return value


@app.route("/leads/exportar")
@login_required
def export_leads():
    records = lead_scope(
        Lead.query.order_by(Lead.created_at.desc())
    ).limit(10000).all()

    output = io.StringIO()
    writer = csv.writer(output)

    writer.writerow([
        "Nome", "Telefone", "E-mail", "Modalidade",
        "Cidade", "Estado", "Status", "Origem",
        "Consentimento contato", "Consentimento compartilhamento",
        "Data cadastro"
    ])

    for lead in records:
        writer.writerow([
            csv_safe(lead.name),
            csv_safe(lead.phone),
            csv_safe(lead.email),
            csv_safe(lead.modality),
            csv_safe(lead.city),
            csv_safe(lead.state),
            csv_safe(lead.status),
            csv_safe(lead.source),
            "Sim" if lead.consent_contact else "Não",
            "Sim" if lead.consent_share else "Não",
            lead.created_at.isoformat() if lead.created_at else ""
        ])

    response = Response(
        "\ufeff" + output.getvalue(),
        mimetype="text/csv"
    )
    response.headers["Content-Disposition"] = (
        "attachment; filename=vertika_leads.csv"
    )

    return response


@app.route("/leads/exportar.xlsx")
@login_required
def export_leads_xlsx():
    records = lead_scope(
        Lead.query.order_by(Lead.created_at.desc())
    ).limit(10000).all()

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Oportunidades"
    sheet.append([
        "Nome", "Telefone", "E-mail", "Modalidade",
        "Cidade", "Estado", "Status", "Origem",
        "Consentimento contato", "Consentimento compartilhamento",
        "Data cadastro"
    ])

    for cell in sheet[1]:
        cell.font = Font(bold=True)

    for lead in records:
        sheet.append([
            csv_safe(lead.name),
            csv_safe(lead.phone),
            csv_safe(lead.email),
            csv_safe(lead.modality),
            csv_safe(lead.city),
            csv_safe(lead.state),
            csv_safe(lead.status),
            csv_safe(lead.source),
            "Sim" if lead.consent_contact else "Não",
            "Sim" if lead.consent_share else "Não",
            lead.created_at.isoformat() if lead.created_at else ""
        ])

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for column, width in {
        "A": 28, "B": 18, "C": 30, "D": 26, "E": 20,
        "F": 14, "G": 18, "H": 24, "I": 22, "J": 30, "K": 24
    }.items():
        sheet.column_dimensions[column].width = width

    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)

    response = Response(
        output.getvalue(),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response.headers["Content-Disposition"] = (
        "attachment; filename=vertika_leads.xlsx"
    )
    return response


# ------------------------------------------------------------
# EMPRESAS — MASTER
# ------------------------------------------------------------

@app.route("/empresas")
@login_required
@roles_required(ROLE_MASTER)
def companies():
    records = Company.query.order_by(Company.created_at.desc()).all()

    rows = ""

    for company in records:
        rows += """
        <tr>
          <td>{name}</td>
          <td>{plan}</td>
          <td>{fee}</td>
          <td>{active}</td>
          <td><a href="{url}">Gerenciar</a></td>
        </tr>
        """.format(
            name=html.escape(company.name),
            plan=html.escape(company.plan_name or "-"),
            fee=format_money(company.monthly_fee),
            active="Ativa" if company.active else "Bloqueada",
            url=url_for("company_detail", company_id=company.id)
        )

    content = """
    <div class="panel">
      <a class="btn btn-primary" href="{new_url}">Nova empresa</a>
    </div>
    <div class="panel table-wrap">
      <table>
        <thead>
          <tr><th>Empresa</th><th>Plano</th><th>Mensalidade</th><th>Status</th><th></th></tr>
        </thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
    """.format(
        new_url=url_for("create_company"),
        rows=rows
    )

    return page("Empresas cadastradas", content)


@app.route("/empresas/nova", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER)
def create_company():
    if request.method == "POST":
        name = clean_text(request.form.get("name"), 180)

        document_raw = clean_text(request.form.get("document"), 30)
        document = cnpj_digits(document_raw) or None
        if document and not valid_cnpj(document):
            flash("CNPJ inválido. Confira os 14 caracteres e os dígitos verificadores.", "warning")
            return redirect(url_for("create_company"))
        monthly_fee = money_value(request.form.get("monthly_fee"))
        lead_limit = safe_int(request.form.get("lead_limit"), 100)

        if not name:
            flash("Informe o nome da empresa.", "warning")
            return redirect(url_for("create_company"))

        if document and Company.query.filter_by(document=document).first():
            flash("Este CNPJ ou documento já está cadastrado.", "warning")
            return redirect(url_for("create_company"))

        if monthly_fee < 0 or lead_limit is None or lead_limit < 0:
            flash("Mensalidade e limite de leads não podem ser negativos.", "warning")
            return redirect(url_for("create_company"))

        company = Company(
            name=name,
            document=document,
            email=normalize_email(request.form.get("email")) or None,
            phone=clean_text(request.form.get("phone"), 40),
            contact_name=clean_text(request.form.get("contact_name"), 180),
            address=clean_text(request.form.get("address"), 300),
            trade_name=clean_text(request.form.get("trade_name"), 180),
            registration_status=clean_text(request.form.get("registration_status"), 80),
            main_activity=clean_text(request.form.get("main_activity"), 300),
            plan_name=clean_text(request.form.get("plan_name"), 100) or "Inicial",
            monthly_fee=monthly_fee,
            lead_limit=lead_limit,
            active=True,
            contract_status="Pendente",
            created_at=utc_now()
        )

        db.session.add(company)
        audit("EMPRESA_CRIADA", name, user_id=current_user().id)
        db.session.commit()

        flash("Empresa cadastrada.", "success")
        return redirect(url_for("companies"))

    content = """
    <div class="panel">
      <form method="post">
        {csrf}
        <label>Nome da empresa *</label>
        <input name="name" required>

        <label>CNPJ *</label>
        <div class="grid"><div><input id="company-cnpj" name="document" inputmode="numeric" maxlength="18" placeholder="00.000.000/0000-00"></div><div><button class="btn btn-light" type="button" onclick="lookupCompanyCnpj()">Consultar CNPJ e preencher</button></div></div>
        <div id="cnpj-feedback" class="muted" aria-live="polite"></div>
        <label>Nome fantasia</label><input id="company-trade-name" name="trade_name">
        <label>Situação cadastral</label><input id="company-registration-status" name="registration_status" readonly>
        <label>Atividade principal</label><input id="company-main-activity" name="main_activity" readonly>
        <label>Endereço</label><input id="company-address" name="address">

        <label>E-mail</label>
        <input name="email" type="email">

        <label>Telefone</label>
        <input name="phone">

        <label>Responsável</label>
        <input name="contact_name">

        <label>Plano</label>
        <input name="plan_name" value="Inicial">

        <label>Mensalidade</label>
        <input name="monthly_fee" placeholder="0,00">

        <label>Limite de leads (0 = sem limite)</label>
        <input type="number" name="lead_limit" value="100" min="0">

        <button class="btn btn-primary" style="margin-top:15px">
          Criar empresa
        </button>
      </form>
    </div>
    <script>
    async function lookupCompanyCnpj() {
      const cnpj = document.getElementById("company-cnpj").value.replace(/[^A-Z0-9]/gi, "");
      const feedback = document.getElementById("cnpj-feedback");
      feedback.textContent = "Consultando cadastro...";
      try {
        const response = await fetch("/api/cnpj?cnpj=" + encodeURIComponent(cnpj), {credentials:"same-origin"});
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Não foi possível consultar.");
        document.querySelector('[name="name"]').value = data.name || "";
        document.getElementById("company-trade-name").value = data.trade_name || "";
        document.getElementById("company-registration-status").value = data.registration_status || "";
        document.getElementById("company-main-activity").value = data.main_activity || "";
        document.getElementById("company-address").value = data.address || "";
        document.querySelector('[name="phone"]').value = data.phone || "";
        document.querySelector('[name="email"]').value = data.email || "";
        feedback.textContent = "Dados retornados por " + data.source + ". Confira antes de salvar.";
      } catch (error) {
        feedback.textContent = error.message;
      }
    }
    </script>
    """.replace("{csrf}", csrf_field())

    return page("Nova empresa", content)


@app.route("/empresa/<int:company_id>", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def company_detail(company_id):
    company = get_company_or_404(company_id)

    if request.method == "POST":
        if current_user().role != ROLE_MASTER:
            abort(403)

        new_name = clean_text(request.form.get("name"), 180)
        new_monthly_fee = money_value(request.form.get("monthly_fee"))
        new_lead_limit = safe_int(request.form.get("lead_limit"))

        if (
            not new_name
            or new_monthly_fee < 0
            or new_lead_limit is None
            or new_lead_limit < 0
        ):
            flash(
                "Informe nome, mensalidade não negativa e limite de leads válido.",
                "warning"
            )
            return redirect(url_for("company_detail", company_id=company.id))

        company.name = new_name
        company.email = normalize_email(request.form.get("email"))
        company.phone = clean_text(request.form.get("phone"), 40)
        company.address = clean_text(request.form.get("address"), 300)
        company.trade_name = clean_text(request.form.get("trade_name"), 180)
        company.registration_status = clean_text(request.form.get("registration_status"), 80)
        company.main_activity = clean_text(request.form.get("main_activity"), 300)
        company.plan_name = clean_text(request.form.get("plan_name"), 100)
        company.monthly_fee = new_monthly_fee
        company.lead_limit = new_lead_limit
        company.active = request.form.get("active") == "yes"

        audit(
            "EMPRESA_ATUALIZADA",
            company.name,
            company_id=company.id,
            user_id=current_user().id
        )

        db.session.commit()
        flash("Dados da empresa atualizados.", "success")
        return redirect(url_for("company_detail", company_id=company.id))

    users = User.query.filter_by(company_id=company.id).all()

    user_rows = "".join(
        "<tr><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            html.escape(u.name),
            html.escape(u.email),
            html.escape(u.role)
        )
        for u in users
    )

    content = """
    <div class="panel">
      <h3>{name}</h3>
      <p>Plano: {plan}</p>
      <p>Mensalidade: {fee}</p>
      <p>Status: {active}</p>
      <p>Limite de leads: {limit}</p>
      <p><b>Link de acesso personalizado:</b> <a href="{login_url}">{login_url}</a></p>
    </div>

    {edit_form}

    <div class="panel">
      <h3>Usuários da empresa</h3>
      <table>
        <thead><tr><th>Nome</th><th>E-mail</th><th>Perfil</th></tr></thead>
        <tbody>{users}</tbody>
      </table>
    </div>
    """.format(
        name=html.escape(company.name),
        plan=html.escape(company.plan_name or "-"),
        fee=format_money(company.monthly_fee),
        active="Ativa" if company.active else "Bloqueada",
        limit="Sem limite" if not company.lead_limit else company.lead_limit,
        login_url=url_for("login", empresa=company.id, _external=True),
        users=user_rows,
        edit_form=(
            """
            <div class="panel">
              <h3>Editar empresa</h3>
              <form method="post">
                {csrf}
                <label>Razão social</label><input name="name" value="{name}">
                <label>Nome fantasia / marca do portal</label><input name="trade_name" value="{trade_name}">
                <label>CNPJ ou documento</label><input value="{document}" readonly>
                <label>Situação cadastral</label><input name="registration_status" value="{registration_status}">
                <label>Atividade principal</label><input name="main_activity" value="{main_activity}">
                <label>Endereço</label><input name="address" value="{address}">
                <label>E-mail</label><input name="email" value="{email}">
                <label>Telefone</label><input name="phone" value="{phone}">
                <label>Plano</label><input name="plan_name" value="{plan}">
                <label>Mensalidade</label><input name="monthly_fee" value="{fee}">
                <label>Limite de leads (0 = sem limite)</label>
                <input type="number" name="lead_limit" min="0" value="{lead_limit}">
                <label>Status</label>
                <select name="active">
                  <option value="yes" {yes}>Ativa</option>
                  <option value="no" {no}>Bloqueada</option>
                </select>
                <button class="btn btn-primary" style="margin-top:15px">Salvar</button>
              </form>
            </div>
            """.format(
                csrf=csrf_field(),
                name=html.escape(company.name, quote=True),
                trade_name=html.escape(company.trade_name or "", quote=True),
                document=html.escape(company.document or "", quote=True),
                registration_status=html.escape(company.registration_status or "", quote=True),
                main_activity=html.escape(company.main_activity or "", quote=True),
                address=html.escape(company.address or "", quote=True),
                email=html.escape(company.email or "", quote=True),
                phone=html.escape(company.phone or "", quote=True),
                plan=html.escape(company.plan_name or "", quote=True),
                fee=company.monthly_fee or 0,
                lead_limit=company.lead_limit or 0,
                yes="selected" if company.active else "",
                no="selected" if not company.active else ""
            )
            if current_user().role == ROLE_MASTER else ""
        )
    )

    return page("Detalhes da empresa", content)


# ------------------------------------------------------------
# USUÁRIOS E EQUIPE
# ------------------------------------------------------------

@app.route("/usuarios")
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def users():
    user = current_user()

    if user.role == ROLE_MASTER:
        records = User.query.order_by(User.created_at.desc()).all()
    else:
        records = User.query.filter_by(
            company_id=user.company_id
        ).order_by(User.created_at.desc()).all()

    rows = ""

    for item in records:
        can_toggle = (
            item.id != user.id
            and item.role != ROLE_MASTER
            and (
                user.role == ROLE_MASTER
                or item.role == ROLE_COLLABORATOR
            )
        )
        action_html = "-"
        if can_toggle:
            action_label = "Desativar" if item.active else "Reativar"
            action_html = """
            <div class="user-actions">
              <form method="post" action="{url}">
                {csrf}
                <button class="btn btn-light" type="submit">{label}</button>
              </form>
              <a href="{edit_url}">Editar</a> ·
              <a href="{password_url}">Redefinir senha</a>
            </div>
            """.format(
                url=url_for("toggle_user", user_id=item.id),
                csrf=csrf_field(),
                label=action_label,
                edit_url=url_for("edit_team_user", user_id=item.id),
                password_url=url_for("reset_team_user_password", user_id=item.id)
            )

        rows += """
        <tr>
          <td>{name}</td>
          <td>{email}</td>
          <td>{role}</td>
          <td>{active}</td>
          <td>{action}</td>
        </tr>
        """.format(
            name=html.escape(item.name),
            email=html.escape(item.email),
            role=html.escape(item.role),
            active="Ativo" if item.active else "Desativado",
            action=action_html
        )

    content = """
    <div class="panel">
      <a class="btn btn-primary" href="{url}">Criar usuário</a>
    </div>
    <div class="panel table-wrap">
      <table>
        <thead>
          <tr><th>Nome</th><th>E-mail</th><th>Perfil</th><th>Status</th><th>Ação</th></tr>
        </thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
    """.format(
        url=url_for("create_user"),
        rows=rows
    )

    return page("Gestão de usuários", content)


@app.route("/usuarios/<int:user_id>/alternar", methods=["POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def toggle_user(user_id):
    actor = current_user()
    target = db.session.get(User, user_id)

    if not target:
        abort(404)

    if target.id == actor.id or target.role == ROLE_MASTER:
        abort(403)

    if actor.role == ROLE_ADMIN and (
        target.company_id != actor.company_id
        or target.role != ROLE_COLLABORATOR
    ):
        abort(403)

    if actor.role == ROLE_MASTER and target.role not in (
        ROLE_ADMIN, ROLE_COLLABORATOR
    ):
        abort(403)

    target.active = not target.active
    audit(
        "USUARIO_BLOQUEADO" if not target.active else "USUARIO_REATIVADO",
        target.email,
        company_id=target.company_id,
        user_id=actor.id
    )
    db.session.commit()

    flash(
        "Usuário {}.".format(
            "desativado" if not target.active else "reativado"
        ),
        "success"
    )
    return redirect(url_for("users"))


@app.route("/usuarios/novo", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def create_user():
    actor = current_user()

    if request.method == "POST":
        name = clean_text(request.form.get("name"), 180)
        email = normalize_email(request.form.get("email"))
        password = request.form.get("password", "")

        if not name or not email or len(password) < 10:
            flash("Informe nome, e-mail e senha com pelo menos 10 caracteres.", "warning")
            return redirect(url_for("create_user"))

        if User.query.filter_by(email=email).first():
            flash("Este e-mail já está cadastrado.", "warning")
            return redirect(url_for("create_user"))

        if actor.role == ROLE_MASTER:
            company_id = safe_int(request.form.get("company_id"))
            role = clean_text(request.form.get("role"), 40)

            if role not in (ROLE_ADMIN, ROLE_COLLABORATOR):
                abort(400)

            company = db.session.get(Company, company_id) if company_id else None
            if not company or not company.active:
                flash("Selecione uma empresa ativa.", "warning")
                return redirect(url_for("create_user"))

        else:
            company_id = actor.company_id
            role = ROLE_COLLABORATOR
            company = db.session.get(Company, company_id)
            plan = company_active_plan(company)
            if plan and User.query.filter_by(company_id=company_id).count() >= plan.max_users:
                flash("O limite de usuários do seu plano foi atingido. Faça upgrade para adicionar mais pessoas.", "warning")
                return redirect(url_for("users"))

        new_user = User(
            company_id=company_id,
            name=name,
            email=email,
            role=role,
            active=True,
            must_change_password=True,
            created_at=utc_now()
        )
        new_user.set_password(password)

        db.session.add(new_user)
        audit(
            "USUARIO_CRIADO",
            email + " / " + role,
            company_id=company_id,
            user_id=actor.id
        )
        db.session.commit()

        flash("Usuário criado. Ele deverá trocar a senha no primeiro acesso.", "success")
        return redirect(url_for("users"))

    if actor.role == ROLE_MASTER:
        companies_list = Company.query.filter_by(active=True).all()
        company_options = "".join(
            '<option value="{}">{}</option>'.format(
                c.id, html.escape(c.name)
            )
            for c in companies_list
        )

        role_field = """
        <label>Perfil</label>
        <select name="role">
          <option value="COMPANY_ADMIN">Administrador da empresa</option>
          <option value="COLLABORATOR">Colaborador</option>
        </select>
        """
    else:
        company_options = ""
        role_field = (
            '<input type="hidden" name="role" value="COLLABORATOR">'
            '<p class="muted">Perfil: Colaborador</p>'
        )

    content = """
    <div class="panel">
      <form method="post">
        {csrf}
        <label>Nome completo</label>
        <input name="name" required>

        <label>E-mail de acesso</label>
        <input type="email" name="email" required>

        <label>Senha inicial</label>
        <div class="password-wrap">
          <input id="initial-password" type="password" name="password" minlength="10" required>
          <button class="password-toggle" type="button" onclick="togglePassword('initial-password',this)">Mostrar</button>
        </div>

        {role_field}

        {company_field}

        <button class="btn btn-primary" style="margin-top:15px">
          Criar usuário
        </button>
      </form>
    </div>
    """.format(
        csrf=csrf_field(),
        role_field=role_field,
        company_field=(
            '<label>Empresa</label><select name="company_id" required>'
            '<option value="">Selecione</option>'
            + company_options
            + '</select>'
            if actor.role == ROLE_MASTER else ""
        )
    )

    return page("Novo usuário", content)


# ------------------------------------------------------------
# CONTRATOS
# ------------------------------------------------------------

@app.route("/contratos")
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def contracts():
    user = current_user()

    query = Contract.query

    if user.role != ROLE_MASTER:
        query = query.filter_by(company_id=user.company_id)

    records = query.order_by(Contract.created_at.desc()).all()

    rows = ""

    for item in records:
        company = db.session.get(Company, item.company_id)

        rows += """
        <tr>
          <td>{company}</td>
          <td>{title}</td>
          <td>{status}</td>
          <td>{amount}</td>
        </tr>
        """.format(
            company=html.escape(company.name if company else "-"),
            title=html.escape(item.title),
            status=html.escape(item.status or "-"),
            amount=format_money(item.amount)
        )

    content = """
    <div class="panel">
      <a class="btn btn-primary" href="{url}">Novo contrato</a>
    </div>
    <div class="panel table-wrap">
      <table>
        <thead><tr><th>Empresa</th><th>Contrato</th><th>Status</th><th>Valor</th></tr></thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
    """.format(url=url_for("create_contract"), rows=rows)

    return page("Contratos", content)


@app.route("/contratos/novo", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def create_contract():
    user = current_user()

    if request.method == "POST":
        if user.role == ROLE_MASTER:
            company_id = safe_int(request.form.get("company_id"))
            company = db.session.get(Company, company_id) if company_id else None
        else:
            company_id = user.company_id
            company = db.session.get(Company, company_id) if company_id else None

        if not company or not company.active:
            abort(400, description="A empresa selecionada precisa estar ativa.")

        title = clean_text(request.form.get("title"), 180)

        if not title:
            flash("Informe o título do contrato.", "warning")
            return redirect(url_for("create_contract"))

        contract_status = clean_text(request.form.get("status"), 50) or "Pendente"
        contract_amount = money_value(request.form.get("amount"))
        contract_start = parse_date(request.form.get("start_date"))
        contract_end = parse_date(request.form.get("end_date"))

        if contract_status not in ("Pendente", "Ativo", "Encerrado", "Cancelado"):
            flash("Selecione um status válido para o contrato.", "warning")
            return redirect(url_for("create_contract"))

        if contract_amount < 0:
            flash("O valor do contrato não pode ser negativo.", "warning")
            return redirect(url_for("create_contract"))

        if contract_start and contract_end and contract_end < contract_start:
            flash("O fim do contrato não pode ser anterior ao início.", "warning")
            return redirect(url_for("create_contract"))

        contract = Contract(
            company_id=company_id,
            title=title,
            status=contract_status,
            amount=contract_amount,
            start_date=contract_start,
            end_date=contract_end,
            notes=clean_text(request.form.get("notes"), 3000),
            created_at=utc_now()
        )

        db.session.add(contract)
        audit(
            "CONTRATO_CRIADO",
            title,
            company_id=company_id,
            user_id=user.id
        )
        db.session.commit()

        flash("Contrato cadastrado.", "success")
        return redirect(url_for("contracts"))

    if user.role == ROLE_MASTER:
        companies_list = Company.query.filter_by(active=True).all()
        company_field = (
            '<label>Empresa</label><select name="company_id" required>'
            + "".join(
                '<option value="{}">{}</option>'.format(
                    c.id, html.escape(c.name)
                )
                for c in companies_list
            )
            + '</select>'
        )
    else:
        company_field = ""

    content = """
    <div class="panel">
      <form method="post">
        {csrf}
        {company_field}

        <label>Título</label>
        <input name="title" required>

        <label>Status</label>
        <select name="status">
          <option>Pendente</option>
          <option>Ativo</option>
          <option>Encerrado</option>
          <option>Cancelado</option>
        </select>

        <label>Valor</label>
        <input name="amount">

        <label>Início</label>
        <input type="date" name="start_date">

        <label>Fim</label>
        <input type="date" name="end_date">

        <label>Observações</label>
        <textarea name="notes"></textarea>

        <button class="btn btn-primary" style="margin-top:15px">
          Salvar contrato
        </button>
      </form>
    </div>
    """.format(
        csrf=csrf_field(),
        company_field=company_field
    )

    content = content.replace(
        'name="provider_document" maxlength="30" required',
        'name="provider_document" maxlength="30" required value="'
        + html.escape(cnpj_digits(os.getenv("VERTIKA_CNPJ", "")), quote=True)
        + '"'
    ).replace(
        'name="provider_address" maxlength="300"',
        'name="provider_address" maxlength="300" value="'
        + html.escape(clean_text(os.getenv("VERTIKA_ADDRESS", ""), 300), quote=True)
        + '"'
    )
    return page("Novo contrato", content)


# ============================================================
# FIM DA PARTE 3/4
# NÃO EXECUTE AINDA.
# CONTINUE COM A PARTE 4.
# ============================================================
# ============================================================
# VÉRTIKA LEAD HUNTER
# PARTE 4/4 — FINANCEIRO, DISTRIBUIÇÃO, AUDITORIA E INICIALIZAÇÃO
# Cole abaixo da Parte 3
# ============================================================

from sqlalchemy import text as sql_text


# ------------------------------------------------------------
# FINANCEIRO — FATURAS E PAGAMENTOS
# ------------------------------------------------------------

@app.route("/financeiro")
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def finance():
    user = current_user()

    query = Invoice.query

    if user.role != ROLE_MASTER:
        query = query.filter_by(company_id=user.company_id)

    records = query.order_by(Invoice.due_date.desc()).limit(500).all()

    rows = ""

    total_open = 0
    total_paid = 0
    total_overdue = 0

    for invoice in records:
        company = db.session.get(Company, invoice.company_id)

        if invoice.status == "Pago":
            total_paid += invoice.amount
        else:
            total_open += invoice.amount

            if invoice.due_date and invoice.due_date < date.today():
                total_overdue += invoice.amount

        rows += """
        <tr>
          <td>{company}</td>
          <td>{description}</td>
          <td>{amount}</td>
          <td>{due}</td>
          <td>{status}</td>
          <td>{action}</td>
        </tr>
        """.format(
            company=html.escape(company.name if company else "-"),
            description=html.escape(invoice.description),
            amount=format_money(invoice.amount),
            due=invoice.due_date.strftime("%d/%m/%Y"),
            status=html.escape(invoice.status or "Aberta"),
            action=(
                '<form method="post" action="'
                + url_for("mark_invoice_paid", invoice_id=invoice.id)
                + '">'
                + csrf_field()
                + '<button class="btn btn-light">Marcar paga</button></form>'
                if invoice.status != "Pago" else "—"
            )
        )

    content = """
    <div class="panel">
      <a class="btn btn-primary" href="{entries_url}">Lançamentos de receitas e despesas</a>
      <a class="btn btn-light" href="{closing_url}">Pré-fechamento mensal</a>
    </div>
    <div class="grid">
      <div class="panel">
        <div class="muted">Em aberto</div>
        <div style="font-size:27px;font-weight:900">{open}</div>
      </div>
      <div class="panel">
        <div class="muted">Recebido</div>
        <div style="font-size:27px;font-weight:900">{paid}</div>
      </div>
      <div class="panel">
        <div class="muted">Em atraso</div>
        <div style="font-size:27px;font-weight:900">{overdue}</div>
      </div>
    </div>

    <div class="panel">
      <a class="btn btn-primary" href="{new_url}">Nova cobrança</a>
    </div>

    <div class="panel table-wrap">
      <table>
        <thead>
          <tr>
            <th>Empresa</th><th>Descrição</th><th>Valor</th>
            <th>Vencimento</th><th>Status</th><th>Ação</th>
          </tr>
        </thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
    """.format(
        entries_url=url_for("financial_entries"),
        closing_url=url_for("financial_closing"),
        open=format_money(total_open),
        paid=format_money(total_paid),
        overdue=format_money(total_overdue),
        new_url=url_for("create_invoice"),
        rows=rows
    )

    return page("Financeiro", content, user)


@app.route("/financeiro/nova", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER)
def create_invoice():
    user = current_user()

    if request.method == "POST":
        description = clean_text(request.form.get("description"), 220)
        amount = money_value(request.form.get("amount"))
        due_date = parse_date(request.form.get("due_date"))

        if user.role == ROLE_MASTER:
            company_id = safe_int(request.form.get("company_id"))
            company = db.session.get(Company, company_id) if company_id else None
        else:
            company_id = user.company_id
            company = db.session.get(Company, company_id) if company_id else None

        if not company or not company.active:
            abort(400, description="A empresa selecionada precisa estar ativa.")

        if not description or amount <= 0 or not due_date:
            flash("Preencha descrição, valor e vencimento corretamente.", "warning")
            return redirect(url_for("create_invoice"))

        invoice = Invoice(
            company_id=company_id,
            description=description,
            amount=amount,
            due_date=due_date,
            status="Aberta",
            created_at=utc_now()
        )

        db.session.add(invoice)
        audit(
            "COBRANCA_CRIADA",
            description + " — " + format_money(amount),
            company_id=company_id,
            user_id=user.id
        )
        db.session.commit()

        flash("Cobrança cadastrada.", "success")
        return redirect(url_for("finance"))

    if user.role == ROLE_MASTER:
        companies_list = Company.query.filter_by(active=True).all()
        company_field = (
            '<label>Empresa</label><select name="company_id" required>'
            + "".join(
                '<option value="{}">{}</option>'.format(
                    c.id, html.escape(c.name)
                )
                for c in companies_list
            )
            + '</select>'
        )
    else:
        company_field = ""

    content = """
    <div class="panel">
      <form method="post">
        {csrf}
        {company_field}

        <label>Descrição</label>
        <input name="description" required maxlength="220">

        <label>Valor</label>
        <input name="amount" required placeholder="0,00">

        <label>Vencimento</label>
        <input type="date" name="due_date" required>

        <button class="btn btn-primary" style="margin-top:15px">
          Criar cobrança
        </button>
      </form>
    </div>
    """.format(
        csrf=csrf_field(),
        company_field=company_field
    )

    return page("Nova cobrança", content, user)


@app.route("/financeiro/<int:invoice_id>/pago", methods=["POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def mark_invoice_paid(invoice_id):
    user = current_user()
    invoice = db.session.get(Invoice, invoice_id)

    if not invoice:
        abort(404)

    if user.role != ROLE_MASTER and invoice.company_id != user.company_id:
        abort(403)

    invoice.status = "Pago"
    invoice.paid_at = utc_now()

    audit(
        "FATURA_PAGA",
        "Fatura {} marcada como paga.".format(invoice.id),
        company_id=invoice.company_id,
        user_id=user.id
    )

    db.session.commit()
    flash("Pagamento registrado manualmente.", "success")

    return redirect(url_for("finance"))


# ------------------------------------------------------------
# FINANCEIRO — LANÇAMENTOS, PRÉ-FECHAMENTO E APROVAÇÃO MASTER
# O sistema prepara cálculos; nunca executa pagamento nem confirma
# fechamento sem autorização expressa da MASTER.
# ------------------------------------------------------------

@app.route("/financeiro/lancamentos", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def financial_entries():
    actor = current_user()

    if request.method == "POST":
        company_id = (
            safe_int(request.form.get("company_id"))
            if actor.role == ROLE_MASTER else actor.company_id
        )
        company = db.session.get(Company, company_id) if company_id else None
        entry_type = clean_text(request.form.get("entry_type"), 20).upper()
        description = clean_text(request.form.get("description"), 220)
        category = clean_text(request.form.get("category"), 100)
        amount = money_value(request.form.get("amount"))
        entry_date = parse_date(request.form.get("entry_date"))
        status = clean_text(request.form.get("status"), 20)

        if actor.role != ROLE_MASTER and company_id != actor.company_id:
            abort(403)
        if not company or not company.active:
            abort(400, description="Empresa inválida ou inativa.")
        if entry_type not in ("RECEITA", "DESPESA"):
            flash("Selecione receita ou despesa.", "warning")
            return redirect(url_for("financial_entries"))
        if not description or amount <= 0 or not entry_date:
            flash("Informe descrição, valor positivo e data.", "warning")
            return redirect(url_for("financial_entries"))
        if status not in ("Realizado", "Previsto"):
            status = "Realizado"

        item = FinancialEntry(
            company_id=company_id,
            entry_type=entry_type,
            description=description,
            category=category or None,
            amount=round(amount, 2),
            entry_date=entry_date,
            status=status,
            notes=clean_text(request.form.get("notes"), 2000),
            created_by=actor.id,
            created_at=utc_now()
        )
        db.session.add(item)
        audit(
            "LANCAMENTO_FINANCEIRO_CRIADO",
            "{} — {} — {}".format(entry_type, description, format_money(amount)),
            company_id=company_id,
            user_id=actor.id
        )
        db.session.commit()
        flash("Lançamento financeiro registrado.", "success")
        return redirect(url_for("financial_entries"))

    query = FinancialEntry.query
    if actor.role != ROLE_MASTER:
        query = query.filter_by(company_id=actor.company_id)
    records = query.order_by(FinancialEntry.entry_date.desc()).limit(500).all()

    rows = ""
    for item in records:
        company = db.session.get(Company, item.company_id)
        rows += (
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td>"
            "<td>{}</td><td>{}</td><td>{}</td></tr>"
        ).format(
            html.escape(company.name if company else "-"),
            html.escape(item.entry_type),
            html.escape(item.description),
            format_money(item.amount),
            item.entry_date.strftime("%d/%m/%Y"),
            html.escape(item.status),
            html.escape(item.category or "-")
        )

    company_field = ""
    if actor.role == ROLE_MASTER:
        company_field = (
            '<label>Empresa</label><select name="company_id" required>'
            + "".join(
                '<option value="{}">{}</option>'.format(c.id, html.escape(c.name))
                for c in Company.query.filter_by(active=True).order_by(Company.name).all()
            )
            + "</select>"
        )

    content = """
    <div class="panel">
      <h3>Novo lançamento</h3>
      <p class="muted">Registre valores recebidos, pagos ou previstos. Este cadastro não movimenta contas bancárias.</p>
      <form method="post">
        {csrf}{company_field}
        <label>Tipo</label>
        <select name="entry_type" required>
          <option value="RECEITA">Receita</option>
          <option value="DESPESA">Despesa</option>
        </select>
        <label>Descrição</label><input name="description" maxlength="220" required>
        <label>Categoria</label><input name="category" maxlength="100">
        <label>Valor (R$)</label><input name="amount" placeholder="0,00" required>
        <label>Data</label><input type="date" name="entry_date" required>
        <label>Situação</label>
        <select name="status"><option>Realizado</option><option>Previsto</option></select>
        <label>Observações</label><textarea name="notes" maxlength="2000"></textarea>
        <button class="btn btn-primary" type="submit">Salvar lançamento</button>
      </form>
    </div>
    <div class="panel table-wrap">
      <h3>Histórico de lançamentos</h3>
      <table><thead><tr><th>Empresa</th><th>Tipo</th><th>Descrição</th>
      <th>Valor</th><th>Data</th><th>Situação</th><th>Categoria</th></tr></thead>
      <tbody>{rows}</tbody></table>
      {empty}
    </div>
    """.format(
        csrf=csrf_field(),
        company_field=company_field,
        rows=rows,
        empty="<p class='muted'>Nenhum lançamento cadastrado.</p>" if not records else ""
    )
    return page("Lançamentos financeiros", content, actor)


def build_financial_snapshot(company_id, period):
    year, month = [int(part) for part in period.split("-")]
    start = date(year, month, 1)
    end = date(year + (1 if month == 12 else 0), 1 if month == 12 else month + 1, 1)

    entries = FinancialEntry.query.filter(
        FinancialEntry.company_id == company_id,
        FinancialEntry.entry_date >= start,
        FinancialEntry.entry_date < end
    ).all()

    paid_invoices = Invoice.query.filter(
        Invoice.company_id == company_id,
        Invoice.status == "Pago",
        Invoice.paid_at.isnot(None),
        Invoice.paid_at >= datetime.combine(start, datetime.min.time()),
        Invoice.paid_at < datetime.combine(end, datetime.min.time())
    ).all()

    revenue_realized = sum(
        item.amount for item in entries
        if item.entry_type == "RECEITA" and item.status == "Realizado"
    ) + sum(item.amount for item in paid_invoices)

    expense_realized = sum(
        item.amount for item in entries
        if item.entry_type == "DESPESA" and item.status == "Realizado"
    )

    revenue_forecast = sum(
        item.amount for item in entries
        if item.entry_type == "RECEITA" and item.status == "Previsto"
    )
    expense_forecast = sum(
        item.amount for item in entries
        if item.entry_type == "DESPESA" and item.status == "Previsto"
    )

    return {
        "period": period,
        "company_id": company_id,
        "realized_revenue": round(revenue_realized, 2),
        "realized_expenses": round(expense_realized, 2),
        "realized_balance": round(revenue_realized - expense_realized, 2),
        "forecast_revenue": round(revenue_forecast, 2),
        "forecast_expenses": round(expense_forecast, 2),
        "forecast_balance": round(revenue_forecast - expense_forecast, 2),
        "paid_invoice_count": len(paid_invoices),
        "entry_count": len(entries),
        "calculation": [
            "Receitas realizadas = lançamentos de receita marcados como Realizado + faturas com status Pago no mês.",
            "Despesas realizadas = lançamentos de despesa marcados como Realizado.",
            "Saldo realizado = receitas realizadas − despesas realizadas.",
            "Previsões são apresentadas separadamente e não entram no saldo realizado."
        ],
        "warnings": [
            "O demonstrativo depende da conferência e completude dos lançamentos cadastrados.",
            "Faturas pagas são consideradas como receita; não cadastre o mesmo recebimento novamente como receita para evitar duplicidade."
        ]
    }


@app.route("/financeiro/fechamento", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def financial_closing():
    actor = current_user()
    today = date.today()
    default_period = today.strftime("%Y-%m")

    if request.method == "POST":
        period = clean_text(request.form.get("period"), 7)
        try:
            parsed = datetime.strptime(period, "%Y-%m")
            if parsed.strftime("%Y-%m") != period:
                raise ValueError()
        except ValueError:
            flash("Informe um mês válido.", "warning")
            return redirect(url_for("financial_closing"))

        company_id = (
            safe_int(request.form.get("company_id"))
            if actor.role == ROLE_MASTER else actor.company_id
        )
        company = db.session.get(Company, company_id) if company_id else None
        if actor.role != ROLE_MASTER and company_id != actor.company_id:
            abort(403)
        if not company:
            abort(400, description="Empresa não encontrada.")

        snapshot = build_financial_snapshot(company_id, period)
        closing = FinancialClosing.query.filter_by(
            company_id=company_id, period=period
        ).first()

        if closing and closing.status == "APROVADO":
            flash("Este período já foi aprovado. Não é possível substituir o fechamento aprovado.", "warning")
            return redirect(url_for("financial_closing"))

        if closing is None:
            closing = FinancialClosing(
                company_id=company_id,
                period=period,
                prepared_by=actor.id
            )
            db.session.add(closing)

        closing.status = "PENDENTE_DE_APROVACAO"
        closing.snapshot_json = json.dumps(snapshot, ensure_ascii=False)
        closing.prepared_by = actor.id
        closing.prepared_at = utc_now()
        closing.approved_by = None
        closing.approved_at = None
        closing.approval_note = None

        audit(
            "PRE_FECHAMENTO_FINANCEIRO_GERADO",
            "Pré-fechamento {} gerado e aguardando autorização MASTER.".format(period),
            company_id=company_id,
            user_id=actor.id
        )
        db.session.commit()
        flash("Pré-fechamento gerado. Ele permanece pendente até aprovação expressa da MASTER.", "success")
        return redirect(url_for("financial_closing"))

    selected_company_id = safe_int(request.args.get("company_id"))
    selected_period = clean_text(request.args.get("period"), 7) or default_period

    companies = (
        Company.query.filter_by(active=True).order_by(Company.name).all()
        if actor.role == ROLE_MASTER
        else ([db.session.get(Company, actor.company_id)] if actor.company_id else [])
    )
    if actor.role == ROLE_MASTER and selected_company_id:
        companies = [c for c in companies if c.id == selected_company_id]
    elif actor.role != ROLE_MASTER:
        selected_company_id = actor.company_id

    options = "".join(
        '<option value="{}" {}>{}</option>'.format(
            c.id,
            "selected" if c.id == selected_company_id else "",
            html.escape(c.name)
        )
        for c in companies
    )
    company_id = selected_company_id or (companies[0].id if companies else None)

    closing = (
        FinancialClosing.query.filter_by(company_id=company_id, period=selected_period).first()
        if company_id else None
    )
    snapshot = (
        json.loads(closing.snapshot_json or "{}")
        if closing and closing.snapshot_json else
        (build_financial_snapshot(company_id, selected_period) if company_id else {})
    )
    company = db.session.get(Company, company_id) if company_id else None

    def amount_line(label, key):
        return "<tr><th>{}</th><td>{}</td></tr>".format(
            html.escape(label), format_money(snapshot.get(key, 0))
        )

    summary_rows = "".join([
        amount_line("Receitas realizadas", "realized_revenue"),
        amount_line("Despesas realizadas", "realized_expenses"),
        amount_line("Saldo realizado", "realized_balance"),
        amount_line("Receitas previstas (separadas)", "forecast_revenue"),
        amount_line("Despesas previstas (separadas)", "forecast_expenses"),
        amount_line("Saldo previsto (separado)", "forecast_balance")
    ])
    calc_steps = "".join(
        "<li>{}</li>".format(html.escape(step))
        for step in snapshot.get("calculation", [])
    )
    warnings = "".join(
        "<li>{}</li>".format(html.escape(item))
        for item in snapshot.get("warnings", [])
    )

    approval = ""
    if actor.role == ROLE_MASTER and closing and closing.status == "PENDENTE_DE_APROVACAO":
        approval = """
        <div class="panel">
          <h3>Autorização da MASTER</h3>
          <p>Ao aprovar, você confirma somente este demonstrativo e este período. Nenhum pagamento ou transferência será executado.</p>
          <form method="post" action="{approve_url}">
            {csrf}
            <label>Observação da aprovação (opcional)</label>
            <textarea name="approval_note" maxlength="2000"></textarea>
            <button class="btn btn-primary" type="submit"
              onclick="return confirm('Confirma a aprovação deste fechamento financeiro?');">
              Aprovar e confirmar fechamento
            </button>
          </form>
        </div>
        """.format(
            approve_url=url_for("approve_financial_closing", closing_id=closing.id),
            csrf=csrf_field()
        )

    status = closing.status if closing else "PRÉVIA — AINDA NÃO GERADA"
    content = """
    <div class="panel">
      <h3>Pré-fechamento mensal</h3>
      <p>Escolha a empresa e o mês. O sistema prepara os cálculos e a memória de cálculo; o período só será confirmado após autorização expressa da MASTER.</p>
      <form method="get">
        {company_label}{company_options}
        <label>Mês</label><input type="month" name="period" value="{period}" required>
        <button class="btn btn-light" type="submit">Consultar</button>
      </form>
      <form method="post" style="margin-top:15px">
        {csrf}<input type="hidden" name="company_id" value="{company_id}">
        <input type="hidden" name="period" value="{period}">
        <button class="btn btn-primary" type="submit">Gerar / atualizar pré-fechamento</button>
      </form>
    </div>
    <div class="panel">
      <div class="muted">Empresa: {company}</div>
      <h3>Demonstrativo — {period}</h3>
      <p><strong>Status:</strong> {status}</p>
      <div class="table-wrap"><table><tbody>{summary}</tbody></table></div>
      <h4>Como os valores foram calculados</h4><ol>{steps}</ol>
      <h4>Conferências importantes</h4><ul>{warnings}</ul>
      {approval}
    </div>
    """.format(
        company_label="<label>Empresa</label>" if actor.role == ROLE_MASTER else "",
        company_options=(
            '<select name="company_id">{}</select>'.format(options)
            if actor.role == ROLE_MASTER else
            '<input type="hidden" name="company_id" value="{}">'.format(company_id or "")
        ),
        period=html.escape(selected_period),
        company_id=company_id or "",
        company=html.escape(company.name if company else "Nenhuma empresa selecionada"),
        status=html.escape(status),
        summary=summary_rows,
        steps=calc_steps,
        warnings=warnings,
        approval=approval,
        csrf=csrf_field()
    )
    return page("Pré-fechamento financeiro", content, actor)


@app.route("/financeiro/fechamento/<int:closing_id>/aprovar", methods=["POST"])
@login_required
@roles_required(ROLE_MASTER)
def approve_financial_closing(closing_id):
    actor = current_user()
    closing = db.session.get(FinancialClosing, closing_id)
    if not closing:
        abort(404)
    if closing.status != "PENDENTE_DE_APROVACAO":
        flash("Este fechamento não está aguardando aprovação.", "warning")
        return redirect(url_for("financial_closing"))

    try:
        snapshot = json.loads(closing.snapshot_json or "{}")
        required = (
            "realized_revenue", "realized_expenses", "realized_balance",
            "forecast_revenue", "forecast_expenses", "forecast_balance"
        )
        if any(key not in snapshot for key in required):
            raise ValueError("Demonstrativo incompleto.")
    except (ValueError, TypeError, json.JSONDecodeError):
        abort(400, description="Demonstrativo inválido; gere o pré-fechamento novamente.")

    closing.status = "APROVADO"
    closing.approved_by = actor.id
    closing.approved_at = utc_now()
    closing.approval_note = clean_text(request.form.get("approval_note"), 2000)

    audit(
        "FECHAMENTO_FINANCEIRO_APROVADO_MASTER",
        "Fechamento {} da empresa {} aprovado pela MASTER. Nenhuma movimentação bancária foi executada.".format(
            closing.period, closing.company_id
        ),
        company_id=closing.company_id,
        user_id=actor.id
    )
    db.session.commit()
    flash("Fechamento confirmado com sua autorização. Nenhum pagamento ou transferência foi realizado.", "success")
    return redirect(url_for(
        "financial_closing",
        company_id=closing.company_id,
        period=closing.period
    ))


# ------------------------------------------------------------
# REGRAS DE DISTRIBUIÇÃO DE LEADS
# Somente MASTER cria regras e executa distribuição.
# Só distribui leads com consent_share=True.
# ------------------------------------------------------------

@app.route("/distribuicao", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER)
def routing():
    if request.method == "POST":
        name = clean_text(request.form.get("name"), 180)
        company_id = safe_int(request.form.get("company_id"))
        modality = clean_text(request.form.get("modality"), 100)
        state = clean_text(request.form.get("state"), 80)
        city = clean_text(request.form.get("city"), 120)
        vertical = clean_text(request.form.get("vertical"), 120)
        assigned_user_id = safe_int(request.form.get("assigned_user_id"))
        priority = safe_int(request.form.get("priority"), 10)

        company = db.session.get(Company, company_id) if company_id else None
        assigned_user = (
            User.query.filter_by(
                id=assigned_user_id,
                company_id=company_id,
                role=ROLE_COLLABORATOR,
                active=True
            ).first()
            if assigned_user_id and company_id else None
        )

        if not name or not company or not company.active:
            flash("Informe uma regra e uma empresa ativa.", "warning")
            return redirect(url_for("routing"))

        if modality and modality not in MODALITIES:
            flash("Modalidade inválida.", "warning")
            return redirect(url_for("routing"))

        if assigned_user_id and not assigned_user:
            flash("O responsável precisa ser colaborador ativo da empresa de destino.", "warning")
            return redirect(url_for("routing"))

        rule = RoutingRule(
            name=name,
            modality=modality or None,
            vertical=vertical or None,
            state=state or None,
            city=city or None,
            company_id=company.id,
            assigned_user_id=assigned_user.id if assigned_user else None,
            priority=max(1, min(priority, 1000)),
            active=True,
            created_at=utc_now()
        )

        db.session.add(rule)
        audit(
            "REGRA_DISTRIBUICAO_CRIADA",
            name,
            company_id=company.id,
            user_id=current_user().id
        )
        db.session.commit()

        flash("Regra de distribuição cadastrada.", "success")
        return redirect(url_for("routing"))

    rules = RoutingRule.query.order_by(
        RoutingRule.priority.asc()
    ).all()

    rule_rows = ""

    for rule in rules:
        company = db.session.get(Company, rule.company_id)
        action_label = "Desativar" if rule.active else "Ativar"
        action_html = """
        <form method="post" action="{url}">
          {csrf}
          <button class="btn btn-light" type="submit">{label}</button>
        </form>
        """.format(
            url=url_for("toggle_routing_rule", rule_id=rule.id),
            csrf=csrf_field(),
            label=action_label
        )
        rule_rows += """
        <tr>
          <td>{name}</td>
          <td>{company}</td>
          <td>{modality}</td>
          <td>{vertical}</td>
          <td>{city}</td>
          <td>{state}</td>
          <td>{responsible}</td>
          <td>{priority}</td>
          <td>{active}</td>
          <td>{action}</td>
        </tr>
        """.format(
            name=html.escape(rule.name),
            company=html.escape(company.name if company else "-"),
            modality=html.escape(rule.modality or "Todas"),
            vertical=html.escape(rule.vertical or "Todos"),
            city=html.escape(rule.city or "Todas"),
            state=html.escape(rule.state or "Todos"),
            responsible=html.escape(
                db.session.get(User, rule.assigned_user_id).name
                if rule.assigned_user_id and db.session.get(User, rule.assigned_user_id)
                else "Fila da empresa"
            ),
            priority=rule.priority,
            active="Ativa" if rule.active else "Inativa",
            action=action_html
        )

    companies_list = Company.query.filter_by(active=True).all()
    collaborators_list = User.query.filter_by(
        role=ROLE_COLLABORATOR,
        active=True
    ).order_by(User.name.asc()).all()

    collaborator_options = "".join(
        '<option value="{}">{}</option>'.format(
            user.id,
            html.escape(user.name + " — " + (
                user.company.name if user.company else "Sem empresa"
            ))
        )
        for user in collaborators_list
    )

    company_options = "".join(
        '<option value="{}">{}</option>'.format(
            company.id, html.escape(company.name)
        )
        for company in companies_list
    )

    content = """
    <div class="panel">
      <h3>Nova regra</h3>
      <form method="post">
        {csrf}

        <label>Nome da regra</label>
        <input name="name" required>

        <label>Empresa de destino</label>
        <select name="company_id" required>
          <option value="">Selecione</option>
          {companies}
        </select>

        <label>Modalidade (opcional)</label>
        <select name="modality">
          <option value="">Todas</option>
          {modalities}
        </select>

        <label>Nicho / segmento (opcional)</label>
        <input name="vertical" placeholder="Ex.: veículos, imobiliário, clínicas">

        <label>Cidade (opcional)</label>
        <input name="city" placeholder="Ex.: São Paulo">

        <label>Estado (opcional)</label>
        <input name="state" placeholder="Ex.: SP">

        <label>Colaborador responsável (opcional)</label>
        <select name="assigned_user_id">
          <option value="">Fila da empresa / distribuição posterior</option>
          {collaborators}
        </select>

        <label>Prioridade — menor número tem preferência</label>
        <input type="number" name="priority" value="10" min="1" max="1000">

        <button class="btn btn-primary" style="margin-top:15px">
          Salvar regra
        </button>
      </form>
    </div>

    <div class="panel">
      <h3>Regras cadastradas</h3>
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Regra</th><th>Destino</th><th>Modalidade</th>
            <th>Nicho</th><th>Cidade</th><th>Estado</th><th>Responsável</th>
            <th>Prioridade</th><th>Status</th><th>Ação</th></tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      </div>
    </div>

    <div class="panel">
      <h3>Distribuição de oportunidades</h3>
      <p>
        A execução encaminha somente leads sem empresa, com autorização
        explícita de compartilhamento e que correspondam a uma regra ativa.
      </p>
      <form method="post" action="{run_url}">
        {csrf}
        <button class="btn btn-gold">
          Executar distribuição autorizada
        </button>
      </form>
    </div>
    """.format(
        csrf=csrf_field(),
        companies=company_options,
        collaborators=collaborator_options,
        modalities="".join(
            '<option value="{}">{}</option>'.format(
                html.escape(m), html.escape(m)
            )
            for m in MODALITIES
        ),
        rows=rule_rows,
        run_url=url_for("run_routing")
    )

    return page("Distribuição inteligente", content)


def distribute_one_lead(lead, rules=None, actor_id=None):
    """Distribui uma oportunidade somente com os dois consentimentos."""
    if (
        lead.company_id is not None
        or not lead.consent_contact
        or not lead.consent_share
    ):
        return False

    if rules is None:
        rules = RoutingRule.query.filter_by(
            active=True
        ).order_by(RoutingRule.priority.asc()).all()

    for rule in rules:
        company = db.session.get(Company, rule.company_id)

        if not company or not company.active:
            continue

        if rule.modality and rule.modality != lead.modality:
            continue

        if rule.state and (
            (lead.state or "").strip().casefold()
            != rule.state.strip().casefold()
        ):
            continue

        if rule.city and (
            (lead.city or "").strip().casefold()
            != rule.city.strip().casefold()
        ):
            continue

        if rule.vertical and (
            (lead.vertical or "").strip().casefold()
            != rule.vertical.strip().casefold()
        ):
            continue

        if rule.assigned_user_id:
            target_user = User.query.filter_by(
                id=rule.assigned_user_id,
                company_id=company.id,
                role=ROLE_COLLABORATOR,
                active=True
            ).first()
            if not target_user:
                continue

        month_start = utc_now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        current_count = RoutingLog.query.filter(
            RoutingLog.company_id == company.id,
            RoutingLog.created_at >= month_start
        ).count()

        if company.lead_limit and current_count >= company.lead_limit:
            continue

        lead.company_id = company.id
        lead.assigned_user_id = (
            target_user.id if rule.assigned_user_id else None
        )
        lead.updated_at = utc_now()

        db.session.add(RoutingLog(
            lead_id=lead.id,
            company_id=company.id,
            rule_id=rule.id,
            reason=(
                "Distribuição automática por regra: "
                + rule.name
                + ". Consentimento de compartilhamento registrado."
            ),
            created_at=utc_now()
        ))

        audit(
            "LEAD_DISTRIBUIDO",
            "Lead {} encaminhado pela regra {}.".format(
                lead.id, rule.name
            ),
            company_id=company.id,
            user_id=actor_id
        )
        return True

    return False


@app.route("/distribuicao/executar", methods=["POST"])
@login_required
@roles_required(ROLE_MASTER)
def run_routing():
    rules = RoutingRule.query.filter_by(
        active=True
    ).order_by(RoutingRule.priority.asc()).all()

    candidates = Lead.query.filter(
        Lead.company_id.is_(None),
        Lead.consent_contact.is_(True),
        Lead.consent_share.is_(True)
    ).order_by(Lead.created_at.asc()).limit(500).all()

    distributed = 0
    skipped = 0
    actor_id = current_user().id

    for lead in candidates:
        if distribute_one_lead(lead, rules, actor_id=actor_id):
            distributed += 1
        else:
            skipped += 1

    db.session.commit()

    flash(
        "Distribuição concluída: {} encaminhados; {} sem regra compatível, "
        "sem capacidade ou sem destino.".format(distributed, skipped),
        "success"
    )

    return redirect(url_for("routing"))


@app.route("/distribuicao/regras/<int:rule_id>/alternar", methods=["POST"])
@login_required
@roles_required(ROLE_MASTER)
def toggle_routing_rule(rule_id):
    rule = db.session.get(RoutingRule, rule_id)
    if not rule:
        abort(404)

    rule.active = not rule.active
    audit(
        "REGRA_DISTRIBUICAO_ATUALIZADA",
        "{}: {}".format(
            rule.name,
            "Ativada" if rule.active else "Desativada"
        ),
        company_id=rule.company_id,
        user_id=current_user().id
    )
    db.session.commit()
    flash(
        "Regra {}.".format(
            "ativada" if rule.active else "desativada"
        ),
        "success"
    )
    return redirect(url_for("routing"))


# ------------------------------------------------------------
# CAMPANHAS MULTISSETORIAIS
# MASTER cria e administra campanhas globais nesta etapa inicial.
# ------------------------------------------------------------

@app.route("/campanhas", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def campaigns():
    if request.method == "POST":
        name = clean_text(request.form.get("name"), 180)
        segment = clean_text(request.form.get("segment"), 120)
        offer = clean_text(request.form.get("offer"), 180)
        description = clean_text(request.form.get("description"), 3000)
        target = clean_text(request.form.get("target_profile"), 500)
        region = clean_text(request.form.get("region"), 180)
        questions = clean_text(request.form.get("qualification_questions"), 3000)
        if not all([name, segment, offer]):
            flash("Informe nome, segmento e oferta para criar a campanha.", "warning")
            return redirect(url_for("campaigns"))
        actor = current_user()
        if actor.role == ROLE_ADMIN:
            company = db.session.get(Company, actor.company_id)
            plan = company_active_plan(company)
            active_count = Campaign.query.filter_by(
                company_id=actor.company_id, status="Ativa"
            ).count()
            if plan and active_count >= plan.max_campaigns:
                flash("O limite de campanhas ativas do seu plano foi atingido. Faça upgrade para ampliar sua operação.", "warning")
                return redirect(url_for("campaigns"))
        campaign = Campaign(
            name=name, segment=segment, offer=offer,
            description=description, target_profile=target, region=region,
            qualification_questions=questions, status="Ativa",
            company_id=None if current_user().role == ROLE_MASTER else current_user().company_id,
            created_by=current_user().id, created_at=utc_now(), updated_at=utc_now()
        )
        db.session.add(campaign)
        db.session.flush()
        audit("CAMPANHA_CRIADA", "Campanha criada: " + name, user_id=current_user().id)
        db.session.commit()
        flash("Campanha criada. Agora associe uma fonte de captação.", "success")
        return redirect(url_for("campaigns"))

    campaign_query = Campaign.query
    if current_user().role != ROLE_MASTER:
        campaign_query = campaign_query.filter_by(company_id=current_user().company_id)
    records = campaign_query.order_by(Campaign.created_at.desc()).all()
    rows = ""
    for c in records:
        public_url = url_for("public_campaign_capture", campaign_id=c.id, _external=True)
        rows += """<tr><td>{name}</td><td>{segment}</td><td>{offer}</td>
        <td>{region}</td><td>{status}</td><td>{count}</td><td>
        <a href="{public_url}" target="_blank" rel="noopener">Abrir formulário</a><br>
        <form method="post" action="{toggle}">{csrf}<button class="btn btn-light" type="submit">{action}</button></form>
        </td></tr>""".format(
            name=html.escape(c.name), segment=html.escape(c.segment),
            offer=html.escape(c.offer), region=html.escape(c.region or "Não definida"),
            status=html.escape(c.status), count=Lead.query.filter_by(campaign_id=c.id).count(),
            public_url=html.escape(public_url),
            toggle=url_for("toggle_campaign", campaign_id=c.id), csrf=csrf_field(),
            action="Pausar" if c.status == "Ativa" else "Ativar"
        )
    content = """
    <div class="panel"><h3>Nova campanha</h3>
      <p>Defina quem você quer alcançar e qual necessidade a oferta resolve. A campanha organiza a captação; ela não cria anúncios nem ativa contas externas automaticamente.</p>
      <form method="post">{csrf}
        <div class="grid">
          <div><label>Nome da campanha *</label><input name="name" maxlength="180" required placeholder="Ex.: Clínicas — agendamento online"></div>
          <div><label>Segmento *</label><input name="segment" maxlength="120" required placeholder="Ex.: Saúde, automotivo, varejo, serviços"></div>
          <div><label>Produto ou serviço ofertado *</label><input name="offer" maxlength="180" required placeholder="Ex.: Sistema de agendamento"></div>
          <div><label>Região atendida</label><input name="region" maxlength="180" placeholder="Cidade, estado ou área"></div>
        </div>
        <label>Descrição da oferta</label><textarea name="description" maxlength="3000"></textarea>
        <label>Perfil desejado e critérios de compatibilidade</label><textarea name="target_profile" maxlength="500" placeholder="Necessidade declarada, porte, região e outros critérios objetivos"></textarea>
        <label>Perguntas de qualificação (uma por linha)</label><textarea name="qualification_questions" maxlength="3000" placeholder="Qual serviço procura?\nEm que prazo pretende contratar?"></textarea>
        <button class="btn btn-primary" type="submit">Criar campanha</button>
      </form>
    </div>
    <div class="panel"><h3>Campanhas cadastradas</h3><div class="table-wrap"><table>
      <thead><tr><th>Campanha</th><th>Segmento</th><th>Oferta</th><th>Região</th><th>Status</th><th>Leads</th><th>Ação</th></tr></thead>
      <tbody>{rows}</tbody></table></div></div>
    """.format(csrf=csrf_field(), rows=rows or '<tr><td colspan="7">Nenhuma campanha cadastrada.</td></tr>')
    return page("Campanhas de captação", content)


@app.route("/campanha/<int:campaign_id>/interesse", methods=["GET", "POST"])
def public_campaign_capture(campaign_id):
    campaign = db.session.get(Campaign, campaign_id)
    if not campaign or campaign.status not in ("Ativa", "Em andamento"):
        return "Esta campanha não está recebendo solicitações no momento.", 404

    finance_terms = ("juros", "financiamento", "empréstimo", "emprestimo", "consignado", "crédito", "credito")
    campaign_context = ((campaign.segment or "") + " " + (campaign.offer or "")).lower()
    is_finance_campaign = any(term in campaign_context for term in finance_terms)

    if request.method == "POST":
        name = clean_text(request.form.get("name"), 180)
        phone = normalize_phone(request.form.get("phone"))
        email = normalize_email(request.form.get("email")) or None
        city = clean_text(request.form.get("city"), 120)
        state = clean_text(request.form.get("state"), 80)
        need = clean_text(request.form.get("need"), 1000)
        finance_modality = clean_text(request.form.get("finance_modality"), 80)
        financial_institution = clean_text(request.form.get("financial_institution"), 160)
        contract_type = clean_text(request.form.get("contract_type"), 100)
        installment_value = clean_text(request.form.get("installment_value"), 40)
        outstanding_balance = clean_text(request.form.get("outstanding_balance"), 40)
        consent_contact = request.form.get("consent_contact") == "yes"
        consent_share = request.form.get("consent_share") == "yes"
        if not name or len(phone) < 10 or not consent_contact or (is_finance_campaign and not finance_modality):
            flash("Informe nome, telefone válido, modalidade quando aplicável e autorização para contato.", "warning")
        else:
            duplicate = Lead.query.filter_by(phone=phone, campaign_id=campaign.id).first()
            if duplicate:
                flash("Já recebemos uma solicitação com este telefone para esta campanha.", "success")
            else:
                contact_text = (
                    "Autorizo contato da equipe responsável exclusivamente para "
                    "responder à solicitação enviada na campanha: " + campaign.name
                )
                if consent_share:
                    contact_text += (
                        "\nAutorizo separadamente o compartilhamento com empresa parceira "
                        "para atendimento desta solicitação."
                    )
                score = 30 + 25 + 15 + (10 if email else 0) + (20 if need else 0)
                qualification = {
                    "necessidade": need,
                    "modalidade_financeira": finance_modality if is_finance_campaign else None,
                    "instituicao_financeira": financial_institution if is_finance_campaign else None,
                    "tipo_contrato": contract_type if is_finance_campaign else None,
                    "valor_parcela": installment_value if is_finance_campaign else None,
                    "saldo_devedor": outstanding_balance if is_finance_campaign else None,
                }
                lead = Lead(
                    company_id=campaign.company_id,
                    assigned_user_id=None,
                    name=name, phone=phone, email=email,
                    state=state or None, city=city or None,
                    modality=finance_modality if is_finance_campaign else clean_text(campaign.segment, 100),
                    campaign_id=campaign.id,
                    vertical=campaign.segment,
                    source=("Formulário de juros e financiamentos" if is_finance_campaign else "Formulário de prospecção multissetorial"),
                    qualification_data=json.dumps(qualification, ensure_ascii=False),
                    quality_score=min(100, score),
                    status="Novo", consent_contact=True,
                    consent_share=consent_share,
                    consent_text=contact_text, consent_at=utc_now(),
                    created_at=utc_now(), updated_at=utc_now()
                )
                db.session.add(lead)
                db.session.flush()
                if consent_share:
                    distribute_one_lead(lead, actor_id=None)
                audit("LEAD_FORMULARIO_CAMPANHA", "Solicitação recebida na campanha: " + campaign.name,
                      company_id=campaign.company_id, user_id=None)
                db.session.commit()
                flash("Solicitação recebida. A equipe responsável poderá entrar em contato.", "success")
                return redirect(url_for("public_campaign_capture", campaign_id=campaign.id))

    return render_template_string("""
    <!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>{{ campaign.name }} — Vértika</title><style>{{ style|safe }}</style></head>
    <body><header class="topbar"><div class="brand"><div class="brand-mark">V</div>
    <div>VÉRTIKA<small>OPORTUNIDADES</small></div></div></header>
    <main class="public-section"><div class="panel">
      <div class="muted">{{ campaign.segment }}</div><h1>{{ campaign.offer }}</h1>
      <h3>{{ campaign.name }}</h3><p>{{ campaign.description or "Preencha seus dados para solicitar informações." }}</p>
      {% with messages = get_flashed_messages(with_categories=true) %}
        {% for category, message in messages %}<div class="flash {{ category }}">{{ message }}</div>{% endfor %}
      {% endwith %}
      <form method="post">
        {{ csrf|safe }}
        <label>Nome completo *</label><input name="name" maxlength="180" required>
        <div class="grid"><div><label>Telefone com DDD *</label><input name="phone" required maxlength="30"></div>
        <div><label>E-mail</label><input name="email" type="email" maxlength="180"></div></div>
        <div class="grid"><div><label>Cidade</label><input name="city" maxlength="120"></div>
        <div><label>Estado</label><input name="state" maxlength="80"></div></div>
        {% if is_finance_campaign %}
          <h3>Informações sobre juros e financiamento</h3>
          <label>Modalidade *</label><select name="finance_modality" required>
            <option value="">Selecione a modalidade</option>
            <option>Veículo</option><option>Imóvel</option><option>Empréstimo pessoal</option>
            <option>Consignado</option><option>Empresarial</option><option>Outro</option>
          </select>
          <label>Banco ou financeira</label><input name="financial_institution" maxlength="160">
          <label>Tipo de contrato</label><select name="contract_type">
            <option value="">Selecione (opcional)</option><option>Financiamento</option>
            <option>Empréstimo</option><option>Consignado</option><option>Renegociação</option>
            <option>Portabilidade</option><option>Outro / Não sei</option>
          </select>
          <div class="grid"><div><label>Valor aproximado da parcela (R$)</label><input name="installment_value" maxlength="40" placeholder="Ex.: 850,00"></div>
          <div><label>Saldo devedor aproximado (R$)</label><input name="outstanding_balance" maxlength="40" placeholder="Ex.: 25.000,00"></div></div>
          <label>Conte um pouco sobre o contrato ou a situação</label><textarea name="need" maxlength="1000"></textarea>
        {% else %}
          <label>Produto, serviço ou necessidade de interesse</label>
          <textarea name="need" maxlength="1000" placeholder="Conte o que procura ou precisa dentro deste segmento."></textarea>
        {% endif %}
        <label class="consent"><input type="checkbox" name="consent_contact" value="yes" required>
          <span>Autorizo a equipe responsável por esta campanha a entrar em contato para responder à minha solicitação. *</span></label>
        <label class="consent"><input type="checkbox" name="consent_share" value="yes">
          <span>Autorizo separadamente o compartilhamento dos meus dados com empresa parceira para atendimento desta solicitação. Esta autorização é opcional.</span></label>
        <button class="btn btn-primary" type="submit">Enviar solicitação</button>
      </form>
    </div></main></body></html>
    """, campaign=campaign, style=STYLE, csrf=csrf_field(), is_finance_campaign=is_finance_campaign)

@app.route("/campanhas/<int:campaign_id>/alternar", methods=["POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def toggle_campaign(campaign_id):
    campaign = db.session.get(Campaign, campaign_id)
    if not campaign:
        abort(404)
    user = current_user()
    if user.role != ROLE_MASTER and campaign.company_id != user.company_id:
        abort(403)
    campaign.status = "Pausada" if campaign.status == "Ativa" else "Ativa"
    campaign.updated_at = utc_now()
    audit("CAMPANHA_ATUALIZADA", "{}: {}".format(campaign.name, campaign.status), user_id=current_user().id)
    db.session.commit()
    flash("Campanha {}.".format(campaign.status.lower()), "success")
    return redirect(url_for("campaigns"))


# ------------------------------------------------------------


# ------------------------------------------------------------
# MARKETING — GESTÃO DE CAMPANHAS E TRÁFEGO
# Métricas de mídia são informadas manualmente até haver integração
# oficial e autorizada com as plataformas de anúncios.
# ------------------------------------------------------------

@app.route("/marketing", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def marketing_dashboard():
    actor = current_user()

    if request.method == "POST":
        campaign_id = safe_int(request.form.get("campaign_id"))
        campaign = db.session.get(Campaign, campaign_id) if campaign_id else None
        if not campaign:
            abort(400, description="Campanha não encontrada.")
        if actor.role != ROLE_MASTER and campaign.company_id != actor.company_id:
            abort(403)

        metric_date = parse_date(request.form.get("metric_date"))
        spend = money_value(request.form.get("spend") or "0")
        impressions = safe_int(request.form.get("impressions"), 0)
        clicks = safe_int(request.form.get("clicks"), 0)
        reach = safe_int(request.form.get("reach"), 0)
        if not metric_date or min(spend, impressions, clicks, reach) < 0:
            flash("Confira a data e informe métricas iguais ou maiores que zero.", "warning")
            return redirect(url_for("marketing_dashboard"))

        item = CampaignMetric(
            campaign_id=campaign.id,
            company_id=campaign.company_id,
            metric_date=metric_date,
            spend=round(spend, 2),
            impressions=impressions,
            clicks=clicks,
            reach=reach,
            notes=clean_text(request.form.get("notes"), 1000),
            created_by=actor.id,
            created_at=utc_now()
        )
        db.session.add(item)
        audit(
            "METRICA_MARKETING_REGISTRADA",
            "Métrica registrada para a campanha " + campaign.name,
            company_id=campaign.company_id,
            user_id=actor.id
        )
        db.session.commit()
        flash("Métricas de campanha registradas.", "success")
        return redirect(url_for("marketing_dashboard"))

    period = clean_text(request.args.get("period"), 7) or date.today().strftime("%Y-%m")
    try:
        month_start = datetime.strptime(period, "%Y-%m").date().replace(day=1)
        next_month = date(
            month_start.year + (1 if month_start.month == 12 else 0),
            1 if month_start.month == 12 else month_start.month + 1,
            1
        )
    except ValueError:
        period = date.today().strftime("%Y-%m")
        month_start = date.today().replace(day=1)
        next_month = date(
            month_start.year + (1 if month_start.month == 12 else 0),
            1 if month_start.month == 12 else month_start.month + 1,
            1
        )

    campaign_query = Campaign.query
    if actor.role != ROLE_MASTER:
        campaign_query = campaign_query.filter_by(company_id=actor.company_id)
    campaigns_list = campaign_query.order_by(Campaign.name.asc()).all()
    campaign_ids = [c.id for c in campaigns_list]

    metric_query = CampaignMetric.query.filter(
        CampaignMetric.metric_date >= month_start,
        CampaignMetric.metric_date < next_month
    )
    if actor.role != ROLE_MASTER:
        metric_query = metric_query.filter_by(company_id=actor.company_id)
    else:
        metric_query = (
            metric_query.filter(CampaignMetric.campaign_id.in_(campaign_ids))
            if campaign_ids else metric_query.filter(CampaignMetric.id == -1)
        )

    metrics = metric_query.all()
    total_spend = sum(m.spend for m in metrics)
    total_impressions = sum(m.impressions for m in metrics)
    total_clicks = sum(m.clicks for m in metrics)

    qualified_total = 0
    converted_total = 0
    leads_total = 0
    campaign_rows = ""
    for campaign in campaigns_list:
        lead_query = Lead.query.filter_by(campaign_id=campaign.id)
        if actor.role != ROLE_MASTER:
            lead_query = lead_query.filter_by(company_id=actor.company_id)
        lead_total = lead_query.count()
        qualified = lead_query.filter(
            Lead.status.in_(["Qualificado", "Proposta", "Convertido"])
        ).count()
        converted = lead_query.filter_by(status="Convertido").count()
        leads_total += lead_total
        qualified_total += qualified
        converted_total += converted

        campaign_spend = sum(m.spend for m in metrics if m.campaign_id == campaign.id)
        campaign_rows += (
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td>"
            "<td>{}</td><td>{}</td><td>{}</td></tr>"
        ).format(
            html.escape(campaign.name),
            html.escape(campaign.segment),
            html.escape(campaign.status),
            lead_total, qualified, converted, format_money(campaign_spend)
        )

    cpl = total_spend / leads_total if leads_total else 0
    conversion_rate = converted_total / leads_total * 100 if leads_total else 0
    campaign_options = "".join(
        '<option value="{}">{}</option>'.format(c.id, html.escape(c.name))
        for c in campaigns_list
    )
    metric_rows = "".join(
        "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            m.metric_date.strftime("%d/%m/%Y"),
            html.escape(next((c.name for c in campaigns_list if c.id == m.campaign_id), "Campanha")),
            format_money(m.spend), m.impressions, m.clicks, m.reach
        )
        for m in sorted(metrics, key=lambda x: x.metric_date, reverse=True)
    )

    content = """
    <div class="panel">
      <h3>Marketing e gestão de tráfego</h3>
      <p>Visão de campanhas, investimento informado, resultados de captação e conversão. Valores de mídia são lançados manualmente até conectar plataformas oficiais.</p>
      <form method="get">
        <label>Período</label><input type="month" name="period" value="{period}">
        <button class="btn btn-light" type="submit">Atualizar painel</button>
      </form>
    </div>
    <div class="grid">
      <div class="panel"><div class="muted">Investimento informado</div><strong>{spend}</strong></div>
      <div class="panel"><div class="muted">Impressões</div><strong>{impressions}</strong></div>
      <div class="panel"><div class="muted">Cliques</div><strong>{clicks}</strong></div>
      <div class="panel"><div class="muted">Leads captados</div><strong>{leads}</strong></div>
      <div class="panel"><div class="muted">Qualificados</div><strong>{qualified}</strong></div>
      <div class="panel"><div class="muted">Convertidos</div><strong>{converted}</strong></div>
      <div class="panel"><div class="muted">Custo por lead (estimado)</div><strong>{cpl}</strong></div>
      <div class="panel"><div class="muted">Conversão de lead</div><strong>{conversion}%</strong></div>
    </div>
    <div class="panel">
      <h3>Registrar resultado de mídia</h3>
      <p class="muted">Informe os dados do gerenciador de anúncios. O CRM não inventa nem busca métricas sem integração autorizada.</p>
      <form method="post">
        {csrf}
        <label>Campanha</label><select name="campaign_id" required>{campaign_options}</select>
        <label>Data do relatório</label><input type="date" name="metric_date" required>
        <label>Investimento (R$)</label><input name="spend" placeholder="0,00" value="0">
        <label>Impressões</label><input type="number" min="0" name="impressions" value="0">
        <label>Cliques</label><input type="number" min="0" name="clicks" value="0">
        <label>Alcance</label><input type="number" min="0" name="reach" value="0">
        <label>Observações</label><textarea name="notes" maxlength="1000"></textarea>
        <button class="btn btn-primary" type="submit">Salvar métricas</button>
      </form>
    </div>
    <div class="panel table-wrap">
      <h3>Desempenho por campanha</h3>
      <table><thead><tr><th>Campanha</th><th>Segmento</th><th>Status</th>
      <th>Leads</th><th>Qualificados</th><th>Convertidos</th><th>Investimento</th></tr></thead>
      <tbody>{campaign_rows}</tbody></table>
      {campaign_empty}
    </div>
    <div class="panel table-wrap">
      <h3>Histórico de métricas de mídia</h3>
      <table><thead><tr><th>Data</th><th>Campanha</th><th>Investimento</th>
      <th>Impressões</th><th>Cliques</th><th>Alcance</th></tr></thead>
      <tbody>{metric_rows}</tbody></table>
      {metric_empty}
    </div>
    """.format(
        period=html.escape(period),
        spend=format_money(total_spend),
        impressions=total_impressions,
        clicks=total_clicks,
        leads=leads_total,
        qualified=qualified_total,
        converted=converted_total,
        cpl=format_money(cpl),
        conversion=round(conversion_rate, 1),
        csrf=csrf_field(),
        campaign_options=campaign_options,
        campaign_rows=campaign_rows,
        campaign_empty="<p class='muted'>Nenhuma campanha cadastrada.</p>" if not campaigns_list else "",
        metric_rows=metric_rows,
        metric_empty="<p class='muted'>Nenhuma métrica de mídia cadastrada neste mês.</p>" if not metrics else ""
    )
    return page("Marketing e tráfego", content, actor)


# ------------------------------------------------------------
# SEGUNDO CÉREBRO — DECISÕES E CONHECIMENTO COM COMPARTILHAMENTO
# E-mails não são acessados por este módulo sem conexão e autorização.
# ------------------------------------------------------------

@app.route("/segundo-cerebro", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR)
def second_brain():
    actor = current_user()
    company_id = actor.company_id if actor.role != ROLE_MASTER else (
        safe_int(request.form.get("company_id")) or None
        if request.method == "POST" else safe_int(request.args.get("company_id"))
    )

    if request.method == "POST":
        title = clean_text(request.form.get("title"), 180)
        content_text = clean_text(request.form.get("content"), 6000)
        category = clean_text(request.form.get("category"), 80) or "Aprendizado"
        source_kind = clean_text(request.form.get("source_kind"), 40) or "Registro no CRM"
        visibility = clean_text(request.form.get("visibility"), 30)

        allowed_visibility = {
            ROLE_MASTER: ("MASTER_ONLY", "ADMINS", "TEAM", "SELECTED", "PRIVATE"),
            ROLE_ADMIN: ("ADMINS", "TEAM", "SELECTED", "PRIVATE"),
            ROLE_COLLABORATOR: ("TEAM", "PRIVATE")
        }
        if not title or not content_text:
            flash("Preencha o título e o conteúdo para salvar o conhecimento.", "warning")
            return redirect(url_for("second_brain"))
        if visibility not in allowed_visibility.get(actor.role, ()):
            flash("Escolha uma opção de compartilhamento permitida para seu perfil.", "warning")
            return redirect(url_for("second_brain"))
        if actor.role != ROLE_MASTER:
            company_id = actor.company_id
        if company_id and not db.session.get(Company, company_id):
            abort(400, description="Empresa não encontrada.")

        shared_ids = []
        if visibility == "SELECTED":
            requested_ids = [
                safe_int(value) for value in request.form.getlist("shared_user_ids")
            ]
            requested_ids = [value for value in requested_ids if value]
            q = User.query.filter(
                User.id.in_(requested_ids),
                User.active.is_(True),
                User.role.in_([ROLE_ADMIN, ROLE_COLLABORATOR])
            )
            if company_id:
                q = q.filter(User.company_id == company_id)
            shared_ids = [u.id for u in q.all()]
            if not shared_ids:
                flash("Selecione pelo menos uma pessoa ativa da empresa.", "warning")
                return redirect(url_for("second_brain"))

        entry = SecondBrainEntry(
            company_id=company_id,
            title=title,
            content=content_text,
            category=category,
            source_kind=source_kind,
            visibility=visibility,
            shared_user_ids_json=json.dumps(shared_ids),
            created_by=actor.id,
            created_at=utc_now(),
            active=True
        )
        db.session.add(entry)
        audit(
            "CONHECIMENTO_SEGUNDO_CEREBRO_CRIADO",
            "Registro criado: {} — compartilhamento {}".format(title, visibility),
            company_id=company_id,
            user_id=actor.id
        )
        db.session.commit()
        flash("Conhecimento salvo. As pessoas autorizadas já podem consultá-lo.", "success")
        return redirect(url_for("second_brain"))

    base = SecondBrainEntry.query.filter_by(active=True)
    if actor.role == ROLE_MASTER:
        entries = base.order_by(SecondBrainEntry.created_at.desc()).limit(500).all()
    else:
        if actor.role == ROLE_ADMIN:
            base = base.filter(or_(
                SecondBrainEntry.company_id == actor.company_id,
                SecondBrainEntry.company_id.is_(None)
            ))
        else:
            base = base.filter(SecondBrainEntry.company_id == actor.company_id)
        candidates = base.order_by(SecondBrainEntry.created_at.desc()).limit(1000).all()
        entries = []
        for item in candidates:
            if item.company_id is None and item.visibility != "ADMINS":
                continue
            visible = item.created_by == actor.id or item.visibility == "TEAM"
            if item.visibility == "ADMINS" and actor.role == ROLE_ADMIN:
                visible = True
            if item.visibility == "SELECTED":
                try:
                    visible = actor.id in json.loads(item.shared_user_ids_json or "[]")
                except (TypeError, ValueError):
                    visible = False
            if item.visibility == "PRIVATE":
                visible = item.created_by == actor.id
            if visible:
                entries.append(item)

    company_options = ""
    user_options = ""
    if actor.role == ROLE_MASTER:
        companies = Company.query.filter_by(active=True).order_by(Company.name).all()
        company_options = '<option value="">Conhecimento global (MASTER)</option>' + "".join(
            '<option value="{}">{}</option>'.format(c.id, html.escape(c.trade_name or c.name))
            for c in companies
        )
        selected_company = safe_int(request.args.get("company_id"))
        user_query = User.query.filter(
            User.active.is_(True),
            User.role.in_([ROLE_ADMIN, ROLE_COLLABORATOR])
        )
        if selected_company:
            user_query = user_query.filter(User.company_id == selected_company)
        user_options = "".join(
            '<option value="{}">{}</option>'.format(
                u.id, html.escape("{} — {}".format(u.name, u.company.name if u.company else "Sem empresa"))
            ) for u in user_query.order_by(User.name.asc()).all()
        )
    elif actor.role == ROLE_ADMIN:
        users = User.query.filter(
            User.company_id == actor.company_id, User.active.is_(True),
            User.role == ROLE_COLLABORATOR
        ).order_by(User.name.asc()).all()
        user_options = "".join(
            '<option value="{}">{}</option>'.format(u.id, html.escape(u.name))
            for u in users
        )

    if actor.role == ROLE_MASTER:
        visibility_options = (
            '<option value="MASTER_ONLY">Somente MASTER</option>'
            '<option value="ADMINS">Compartilhar com administradores</option>'
            '<option value="TEAM">Compartilhar com toda a empresa</option>'
            '<option value="SELECTED">Compartilhar com pessoas selecionadas</option>'
            '<option value="PRIVATE">Somente eu</option>'
        )
    elif actor.role == ROLE_ADMIN:
        visibility_options = (
            '<option value="TEAM">Compartilhar com toda a equipe da empresa</option>'
            '<option value="ADMINS">Somente administradores da empresa</option>'
            '<option value="SELECTED">Compartilhar com pessoas selecionadas</option>'
            '<option value="PRIVATE">Somente eu</option>'
        )
    else:
        visibility_options = (
            '<option value="PRIVATE">Somente eu</option>'
            '<option value="TEAM">Compartilhar com toda a equipe da empresa</option>'
        )

    cards = ""
    for item in entries:
        cards += """
        <article class="panel">
          <div class="muted">{category} · {source} · {created}</div>
          <h3>{title}</h3>
          <p style="white-space:pre-wrap">{content}</p>
        </article>
        """.format(
            category=html.escape(item.category or "Conhecimento"),
            source=html.escape(item.source_kind or "Registro no CRM"),
            created=format_local_datetime(item.created_at),
            title=html.escape(item.title),
            content=html.escape(item.content)
        )

    company_field = (
        '<label>Empresa relacionada</label><select name="company_id">{}</select>'.format(company_options)
        if actor.role == ROLE_MASTER else
        '<input type="hidden" name="company_id" value="{}">'.format(actor.company_id or "")
    )
    selected_field = ""
    if actor.role in (ROLE_MASTER, ROLE_ADMIN):
        selected_field = """
        <div id="brain-users" hidden>
          <label>Pessoas autorizadas</label>
          <select name="shared_user_ids" multiple size="5">{}</select>
          <small>Use Ctrl ou toque para selecionar mais de uma pessoa.</small>
        </div>
        """.format(user_options)

    editor = """
    <section class="panel">
      <h3>Registrar conhecimento ou decisão</h3>
      <p>Este espaço funciona dentro do CRM. Não precisa conectar e-mail nem outra ferramenta para registrar e consultar conhecimento.</p>
      <form method="post">
        {csrf}
        <div class="grid">
          <div><label>Título</label><input name="title" maxlength="180" required placeholder="Ex.: Como qualificar um lead"></div>
          <div><label>Categoria</label><select name="category"><option>Aprendizado</option><option>Decisão</option><option>Critério de atendimento</option><option>Procedimento</option><option>Preferência</option></select></div>
        </div>
        <label>Origem</label>
        <select name="source_kind"><option>Registro no CRM</option><option>Decisão da MASTER</option><option>Orientação da administração</option><option>Aprendizado da equipe</option><option>Revisão manual</option></select>
        {company_field}
        <label>Conteúdo e contexto</label><textarea name="content" maxlength="6000" rows="5" required placeholder="Descreva a decisão, orientação ou aprendizado..."></textarea>
        <label>Quem pode consultar?</label>
        <select name="visibility" id="brain-visibility">{visibility_options}</select>
        {selected_field}
        <button class="btn btn-primary" type="submit">Salvar no Segundo Cérebro</button>
      </form>
      <script>
      (function(){{
        var select=document.getElementById('brain-visibility');
        var box=document.getElementById('brain-users');
        if(!select||!box)return;
        function sync(){{box.hidden=select.value!=='SELECTED';}}
        select.addEventListener('change',sync);sync();
      }})();
      </script>
    </section>
    """.format(
        csrf=csrf_field(), company_field=company_field,
        visibility_options=visibility_options, selected_field=selected_field
    )
    search_term = clean_text(request.args.get("q"), 100).lower()
    if search_term:
        entries = [
            item for item in entries
            if search_term in (item.title or "").lower()
            or search_term in (item.content or "").lower()
            or search_term in (item.category or "").lower()
        ]
        cards = ""
        for item in entries:
            cards += """
            <article class="panel"><div class="muted">{category} · {created}</div>
            <h3>{title}</h3><p style="white-space:pre-wrap">{content}</p></article>
            """.format(
                category=html.escape(item.category or "Conhecimento"),
                created=format_local_datetime(item.created_at),
                title=html.escape(item.title), content=html.escape(item.content)
            )
    intro = """
    <section class="panel">
      <h3>Base interna de conhecimento</h3>
      <p>Registre procedimentos, decisões e aprendizados. O acesso respeita o perfil, a empresa e o compartilhamento escolhido.</p>
      <form method="get" style="display:flex;gap:10px;flex-wrap:wrap">
        <input name="q" value="{q}" placeholder="Buscar no Segundo Cérebro" style="flex:1;min-width:220px">
        <button class="btn btn-light" type="submit">Buscar conhecimento</button>
      </form>
    </section>
    """.format(q=html.escape(search_term))
    if not entries:
        cards = '<section class="panel"><p class="muted">Ainda não há registros visíveis para este perfil. Use o formulário acima para cadastrar o primeiro conhecimento.</p></section>'
    return page("Segundo cérebro", intro + editor + cards, actor)


# ------------------------------------------------------------
# RELATÓRIOS DIÁRIOS — HISTÓRICO NO CRM
# O agendamento e o envio de e-mail só serão ativados após configuração
# do horário e destinatário autorizados.
# ------------------------------------------------------------

def build_daily_report(report_date, company_id=None, assigned_user_id=None):
    local_start = datetime.combine(report_date, datetime.min.time()).replace(tzinfo=SAO_PAULO_TZ)
    local_end = local_start + timedelta(days=1)
    start_utc = local_start.astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = local_end.astimezone(timezone.utc).replace(tzinfo=None)

    lead_query = Lead.query.filter(
        Lead.created_at >= start_utc,
        Lead.created_at < end_utc
    )
    contact_query = ContactLog.query.join(Lead, ContactLog.lead_id == Lead.id).filter(
        ContactLog.created_at >= start_utc,
        ContactLog.created_at < end_utc
    )
    routing_query = RoutingLog.query.filter(
        RoutingLog.created_at >= start_utc,
        RoutingLog.created_at < end_utc
    )
    campaign_query = CampaignMetric.query.filter_by(metric_date=report_date)
    finance_query = FinancialEntry.query.filter_by(entry_date=report_date)
    invoice_query = Invoice.query.filter(
        Invoice.status == "Pago",
        Invoice.paid_at.isnot(None),
        Invoice.paid_at >= start_utc,
        Invoice.paid_at < end_utc
    )
    closing_query = FinancialClosing.query.filter_by(status="PENDENTE_DE_APROVACAO")

    if company_id is not None:
        lead_query = lead_query.filter_by(company_id=company_id)
        contact_query = contact_query.filter(Lead.company_id == company_id)
        routing_query = routing_query.filter_by(company_id=company_id)
        campaign_query = campaign_query.filter_by(company_id=company_id)
        finance_query = finance_query.filter_by(company_id=company_id)
        invoice_query = invoice_query.filter_by(company_id=company_id)
        closing_query = closing_query.filter_by(company_id=company_id)
    if assigned_user_id is not None:
        lead_query = lead_query.filter_by(assigned_user_id=assigned_user_id)
        contact_query = contact_query.filter(Lead.assigned_user_id == assigned_user_id)

    leads = lead_query.all()
    contacts_count = contact_query.count()
    routing_count = routing_query.count()
    metrics = campaign_query.all()
    entries = finance_query.all()
    paid_invoices = invoice_query.all()
    pending_closings = closing_query.count()

    by_city = {}
    by_vertical = {}
    for lead in leads:
        city = lead.city or "Não informado"
        vertical = lead.vertical or lead.modality or "Não classificado"
        by_city[city] = by_city.get(city, 0) + 1
        by_vertical[vertical] = by_vertical.get(vertical, 0) + 1

    revenue = sum(e.amount for e in entries if e.entry_type == "RECEITA" and e.status == "Realizado")
    expenses = sum(e.amount for e in entries if e.entry_type == "DESPESA" and e.status == "Realizado")
    revenue += sum(i.amount for i in paid_invoices)

    return {
        "date": report_date.isoformat(),
        "leads_received": len(leads),
        "leads_qualified": sum(1 for l in leads if l.status in ("Qualificado", "Proposta", "Convertido")),
        "leads_converted": sum(1 for l in leads if l.status == "Convertido"),
        "contacts_logged": contacts_count,
        "leads_distributed": routing_count,
        "by_city": by_city,
        "by_vertical": by_vertical,
        "marketing": {
            "spend_reported": round(sum(m.spend for m in metrics), 2),
            "impressions_reported": sum(m.impressions for m in metrics),
            "clicks_reported": sum(m.clicks for m in metrics),
            "reach_reported": sum(m.reach for m in metrics),
            "metrics_records": len(metrics)
        },
        "financial": {
            "realized_revenue_recorded": round(revenue, 2),
            "realized_expenses_recorded": round(expenses, 2),
            "recorded_balance": round(revenue - expenses, 2),
            "pending_closings_for_approval": pending_closings,
            "warning": "Resumo baseado nos lançamentos registrados; não representa conciliação bancária nem aprovação de fechamento."
        }
    }


@app.route("/relatorios-diarios", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER)
def daily_reports():
    actor = current_user()
    yesterday = datetime.now(SAO_PAULO_TZ).date() - timedelta(days=1)

    if request.method == "POST":
        report_date = parse_date(request.form.get("report_date")) or yesterday
        content = build_daily_report(report_date)
        report = DailyReport.query.filter_by(
            company_id=None, report_date=report_date
        ).first()
        if report is None:
            report = DailyReport(
                company_id=None,
                report_date=report_date,
                generated_by=actor.id,
                created_at=utc_now()
            )
            db.session.add(report)
        report.content_json = json.dumps(content, ensure_ascii=False)
        report.email_status = "PENDENTE_DE_CONFIGURACAO"
        report.generated_by = actor.id
        report.created_at = utc_now()
        audit(
            "RELATORIO_DIARIO_GERADO",
            "Relatório diário gerado para {}.".format(report_date.isoformat()),
            user_id=actor.id
        )
        db.session.commit()
        flash("Relatório gerado e salvo no CRM. O envio por e-mail depende da configuração do destinatário e do serviço de envio.", "success")
        return redirect(url_for("daily_reports", report_id=report.id))

    records = DailyReport.query.filter_by(company_id=None).order_by(
        DailyReport.report_date.desc()
    ).limit(60).all()
    selected_id = safe_int(request.args.get("report_id"))
    selected = db.session.get(DailyReport, selected_id) if selected_id else (records[0] if records else None)
    if selected and selected.company_id is not None:
        abort(404)

    report_data = {}
    if selected:
        try:
            report_data = json.loads(selected.content_json or "{}")
        except (ValueError, TypeError):
            report_data = {}

    def rows_for(mapping):
        return "".join(
            "<tr><td>{}</td><td>{}</td></tr>".format(
                html.escape(str(key)), value
            )
            for key, value in sorted((mapping or {}).items(), key=lambda item: str(item[0]))
        ) or "<tr><td colspan='2'>Sem registros</td></tr>"

    marketing = report_data.get("marketing", {})
    financial = report_data.get("financial", {})
    history = "".join(
        '<li><a href="{}">{}</a></li>'.format(
            url_for("daily_reports", report_id=item.id),
            item.report_date.strftime("%d/%m/%Y")
        )
        for item in records
    )
    content = """
    <div class="panel">
      <h3>Relatório diário</h3>
      <p>Relatório do dia anterior, com histórico consultável no CRM. Os valores financeiros são informativos e não aprovam fechamentos.</p>
      <form method="post">
        {csrf}
        <label>Data do relatório</label><input type="date" name="report_date" value="{yesterday}" required>
        <button class="btn btn-primary" type="submit">Gerar relatório</button>
      </form>
      <p class="muted">Status do e-mail deste relatório: {email_status}. O envio automático só será ativado após configurar destinatário, credenciais de e-mail e agendamento autorizado.</p>
    </div>
    <div class="panel"><h3>Histórico</h3><ul>{history}</ul></div>
    <div class="panel">
      <h3>Resumo {report_date}</h3>
      <p><strong>Leads recebidos:</strong> {leads} · <strong>Qualificados:</strong> {qualified} · <strong>Convertidos:</strong> {converted}</p>
      <p><strong>Contatos registrados:</strong> {contacts} · <strong>Distribuídos:</strong> {distributed}</p>
      <h4>Por cidade</h4><table><tbody>{cities}</tbody></table>
      <h4>Por nicho</h4><table><tbody>{verticals}</tbody></table>
    </div>
    <div class="panel">
      <h3>Marketing</h3>
      <p>Investimento informado: {spend} · Impressões: {impressions} · Cliques: {clicks} · Alcance: {reach}</p>
    </div>
    <div class="panel">
      <h3>Financeiro (informativo)</h3>
      <p>Receitas registradas: {revenue} · Despesas registradas: {expenses} · Saldo registrado: {balance}</p>
      <p>Fechamentos aguardando autorização MASTER: {pending}</p>
      <p class="muted">{warning}</p>
    </div>
    """.format(
        csrf=csrf_field(),
        yesterday=yesterday.isoformat(),
        email_status=html.escape(selected.email_status if selected else "Ainda não enviado"),
        history=history or "<li>Nenhum relatório gerado.</li>",
        report_date=html.escape(report_data.get("date", "Ainda não gerado")),
        leads=report_data.get("leads_received", 0),
        qualified=report_data.get("leads_qualified", 0),
        converted=report_data.get("leads_converted", 0),
        contacts=report_data.get("contacts_logged", 0),
        distributed=report_data.get("leads_distributed", 0),
        cities=rows_for(report_data.get("by_city", {})),
        verticals=rows_for(report_data.get("by_vertical", {})),
        spend=format_money(marketing.get("spend_reported", 0)),
        impressions=marketing.get("impressions_reported", 0),
        clicks=marketing.get("clicks_reported", 0),
        reach=marketing.get("reach_reported", 0),
        revenue=format_money(financial.get("realized_revenue_recorded", 0)),
        expenses=format_money(financial.get("realized_expenses_recorded", 0)),
        balance=format_money(financial.get("recorded_balance", 0)),
        pending=financial.get("pending_closings_for_approval", 0),
        warning=html.escape(financial.get("warning", ""))
    )
    return page("Relatórios diários", content, actor)


def send_daily_report_email(report_date, report_data):
    required = [
        os.getenv("REPORT_SMTP_HOST", "").strip(),
        os.getenv("REPORT_SMTP_USER", "").strip(),
        os.getenv("REPORT_SMTP_PASSWORD", "").strip(),
        os.getenv("REPORT_SMTP_FROM", "").strip(),
        os.getenv("REPORT_EMAIL_TO", "").strip()
    ]
    if not all(required):
        return False, "PENDENTE_DE_CONFIGURACAO"

    host = required[0]
    username = required[1]
    password = required[2]
    sender = required[3]
    recipient = required[4]
    port = safe_int(os.getenv("REPORT_SMTP_PORT", "587"), 587)

    financial = report_data.get("financial", {})
    marketing = report_data.get("marketing", {})
    message = EmailMessage()
    message["Subject"] = "Vértika Lead Hunter — Relatório diário {}".format(
        report_date.strftime("%d/%m/%Y")
    )
    message["From"] = sender
    message["To"] = recipient
    message.set_content(
        "RELATÓRIO DIÁRIO — VÉRTIKA LEAD HUNTER\n"
        "Data: {}\n\n".format(report_date.strftime("%d/%m/%Y")) +
        "Leads recebidos: {}\n".format(report_data.get("leads_received", 0)) +
        "Qualificados: {}\n".format(report_data.get("leads_qualified", 0)) +
        "Convertidos: {}\n".format(report_data.get("leads_converted", 0)) +
        "Contatos registrados: {}\n".format(report_data.get("contacts_logged", 0)) +
        "Leads distribuídos: {}\n\n".format(report_data.get("leads_distributed", 0)) +
        "Investimento de mídia informado: R$ {:.2f}\n".format(marketing.get("spend_reported", 0)) +
        "Impressões: {} | Cliques: {} | Alcance: {}\n\n".format(
            marketing.get("impressions_reported", 0),
            marketing.get("clicks_reported", 0),
            marketing.get("reach_reported", 0)
        ) +
        "Receitas registradas: R$ {:.2f}\n".format(financial.get("realized_revenue_recorded", 0)) +
        "Despesas registradas: R$ {:.2f}\n".format(financial.get("realized_expenses_recorded", 0)) +
        "Saldo registrado: R$ {:.2f}\n".format(financial.get("recorded_balance", 0)) +
        "Fechamentos aguardando aprovação MASTER: {}\n\n".format(
            financial.get("pending_closings_for_approval", 0)
        ) +
        "ATENÇÃO: resumo informativo baseado nos registros do CRM. "
        "Não realiza conciliação bancária, pagamentos nem aprovação de fechamento."
    )

    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=20) as server:
                server.login(username, password)
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=20) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(username, password)
                server.send_message(message)
        return True, "ENVIADO"
    except Exception:
        logger.exception("Falha no envio do relatório diário por e-mail.")
        return False, "FALHA_NO_ENVIO"


@app.route("/internal/relatorio-diario", methods=["POST"])
def internal_daily_report_job():
    expected_token = os.getenv("REPORT_JOB_TOKEN", "").strip()
    supplied = request.headers.get("Authorization", "")
    supplied_token = supplied[7:].strip() if supplied.startswith("Bearer ") else ""
    if not expected_token or not supplied_token or not hmac.compare_digest(
        supplied_token, expected_token
    ):
        abort(401)

    report_date = datetime.now(SAO_PAULO_TZ).date() - timedelta(days=1)
    content = build_daily_report(report_date)
    report = DailyReport.query.filter_by(
        company_id=None, report_date=report_date
    ).first()
    if report is None:
        report = DailyReport(
            company_id=None,
            report_date=report_date,
            generated_by=None,
            created_at=utc_now()
        )
        db.session.add(report)

    report.content_json = json.dumps(content, ensure_ascii=False)
    sent, email_status = send_daily_report_email(report_date, content)
    report.email_status = email_status
    report.created_at = utc_now()
    audit(
        "RELATORIO_DIARIO_AUTOMATICO",
        "Relatório de {} gerado; e-mail: {}.".format(report_date.isoformat(), email_status),
        user_id=None
    )
    db.session.commit()
    return jsonify({
        "status": "generated",
        "report_date": report_date.isoformat(),
        "crm_saved": True,
        "email_sent": sent,
        "email_status": email_status
    }), 200 if sent else 202


# ------------------------------------------------------------
# INTEGRAÇÕES DE CAPTURA
# Somente MASTER gerencia fontes e tokens de webhook.
# ------------------------------------------------------------

@app.route("/integracoes", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER)
def integrations():
    if request.method == "POST":
        name = clean_text(request.form.get("name"), 120)
        provider = clean_text(request.form.get("provider"), 40) or "Webhook"
        campaign_id = safe_int(request.form.get("campaign_id"))
        campaign = db.session.get(Campaign, campaign_id) if campaign_id else None

        if not name:
            flash("Informe o nome da integração.", "warning")
            return redirect(url_for("integrations"))
        if campaign_id and not campaign:
            flash("Selecione uma campanha válida.", "warning")
            return redirect(url_for("integrations"))

        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(
            token.encode("utf-8")
        ).hexdigest()

        source = LeadSource(
            name=name,
            token_hash=token_hash,
            campaign_id=campaign.id if campaign else None,
            provider=provider,
            active=True,
            created_at=utc_now()
        )
        db.session.add(source)
        db.session.flush()
        audit(
            "INTEGRACAO_CRIADA",
            "Fonte de captura criada: " + name,
            user_id=current_user().id
        )
        db.session.commit()

        endpoint_url = request.url_root.rstrip("/") + url_for("api_capture_lead")
        content = """
        <div class="panel">
          <h3>Integração criada: {name}</h3>
          <p><b>URL do webhook</b></p>
          <p><code>{endpoint}</code></p>
          <p><b>Token Bearer — exibido somente agora</b></p>
          <pre id="new-source-token" style="white-space:pre-wrap;overflow-wrap:anywhere">{token}</pre>
          <p class="muted">
            Copie e guarde este token no serviço autorizado que enviará
            os leads. Por segurança, ele não poderá ser consultado novamente.
            Se perder o token, crie uma nova integração.
          </p>
          <a class="btn btn-primary" href="{back}">Voltar às integrações</a>
        </div>
        """.format(
            name=html.escape(name),
            endpoint=html.escape(endpoint_url),
            token=html.escape(token),
            back=url_for("integrations")
        )
        response = make_response(page("Integração criada", content))
        response.headers["Cache-Control"] = "no-store"
        return response

    records = LeadSource.query.order_by(
        LeadSource.created_at.desc()
    ).all()

    rows = ""
    for source in records:
        action_label = "Desativar" if source.active else "Ativar"
        last_received = (
            format_local_datetime(source.last_received_at)
            if source.last_received_at else "Ainda não recebeu"
        )
        rows += """
        <tr>
          <td>{name}</td>
          <td>{status}</td>
          <td>{last_received}</td>
          <td>
            <form method="post" action="{toggle_url}">
              {csrf}
              <button class="btn btn-light" type="submit">{action}</button>
            </form>
          </td>
        </tr>
        """.format(
            name=html.escape(source.name),
            status="Ativa" if source.active else "Desativada",
            last_received=last_received,
            toggle_url=url_for("toggle_lead_source", source_id=source.id),
            csrf=csrf_field(),
            action=action_label
        )

    campaign_options = "".join(
        '<option value="{}">{}</option>'.format(c.id, html.escape(c.name))
        for c in Campaign.query.filter_by(status="Ativa").order_by(Campaign.name).all()
    )
    content = """
    <div class="panel">
      <h3>Nova fonte de captura</h3>
      <p>
        Crie uma credencial individual para um formulário, campanha
        ou parceiro autorizado enviar oportunidades para a fila central.
      </p>
      <form method="post">
        {csrf}
        <label>Nome da origem</label>
        <input name="name" maxlength="120" required
               placeholder="Ex.: Formulário Google — campanha clínicas">
        <div class="grid">
          <div><label>Canal</label><select name="provider">
            <option>Webhook</option><option>Google Ads</option><option>Meta Lead Ads</option>
            <option>LinkedIn Lead Gen</option><option>TikTok Lead Generation</option>
            <option>Formulário próprio</option><option>Parceiro autorizado</option><option>Importação CSV</option>
          </select></div>
          <div><label>Campanha vinculada</label><select name="campaign_id">
            <option value="">Definir depois / várias campanhas</option>
            {campaign_options}
          </select></div>
        </div>
        <button class="btn btn-primary" type="submit">
          Criar integração
        </button>
      </form>
    </div>
    <div class="panel">
      <h3>Fontes cadastradas</h3>
      <p class="muted">
        Desativar uma fonte bloqueia imediatamente os envios feitos com
        o token correspondente. A distribuição continua exigindo
        consentimento explícito de contato e compartilhamento.
      </p>
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Origem</th><th>Status</th><th>Último recebimento</th><th>Ação</th></tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      </div>
    </div>
    """.format(csrf=csrf_field(), rows=rows, campaign_options=campaign_options)

    return page("Integrações de captura", content)


@app.route("/integracoes/<int:source_id>/alternar", methods=["POST"])
@login_required
@roles_required(ROLE_MASTER)
def toggle_lead_source(source_id):
    source = db.session.get(LeadSource, source_id)
    if not source:
        abort(404)

    source.active = not source.active
    audit(
        "INTEGRACAO_ATUALIZADA",
        "{}: {}".format(
            source.name,
            "Ativada" if source.active else "Desativada"
        ),
        user_id=current_user().id
    )
    db.session.commit()
    flash(
        "Integração {}.".format(
            "ativada" if source.active else "desativada"
        ),
        "success"
    )
    return redirect(url_for("integrations"))


# ------------------------------------------------------------
# AUDITORIA
# ------------------------------------------------------------

@app.route("/auditoria")
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def audit_page():
    user = current_user()

    query = AuditLog.query

    if user.role != ROLE_MASTER:
        query = query.filter_by(company_id=user.company_id)

    records = query.order_by(
        AuditLog.created_at.desc()
    ).limit(500).all()

    rows = ""

    for item in records:
        actor = db.session.get(User, item.user_id) if item.user_id else None

        rows += """
        <tr>
          <td>{date}</td>
          <td>{actor}</td>
          <td>{action}</td>
          <td>{details}</td>
          <td>{ip}</td>
        </tr>
        """.format(
            date=format_local_datetime(item.created_at)
                if item.created_at else "-",
            actor=html.escape(actor.name if actor else "Sistema"),
            action=html.escape(item.action),
            details=html.escape(item.details or ""),
            ip=html.escape(item.ip_address or "")
        )

    content = """
    <div class="panel">
      <h3>Registro de atividades</h3>
      <p class="muted">
        Exibição limitada aos registros que seu perfil pode consultar.
      </p>
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Data</th><th>Usuário</th><th>Ação</th>
            <th>Detalhes</th><th>IP</th></tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      </div>
    </div>
    """.format(rows=rows)

    return page("Auditoria do sistema", content, user)


# ------------------------------------------------------------
# CENTRAL DE AJUDA
# ------------------------------------------------------------

@app.route("/ajuda")
@login_required
def help_center():
    user = current_user()
    term = clean_text(request.args.get("q"), 100).lower()
    category = clean_text(request.args.get("categoria"), 80)

    role_articles = [
        ("Primeiros passos", "Acesso", "Como entrar e navegar",
         "Acesse com seu e-mail e senha cadastrados. Escolha o perfil correto. Use o menu lateral para abrir os módulos; no celular, deslize o menu horizontal. O botão Início retorna ao painel."),
        ("Primeiros passos", "Acesso", "Esqueci minha senha",
         "Na tela de login, toque em Esqueci minha senha e informe o e-mail cadastrado. O link é enviado se o serviço de e-mail estiver configurado. Confira spam e lixo eletrônico. O link expira em 30 minutos."),
        ("Oportunidades", "Leads", "Como localizar um lead",
         "Abra Leads e use os filtros e a pesquisa disponíveis. Abra o registro para consultar dados, histórico e ações permitidas. Colaboradores visualizam somente os leads atribuídos; administradores veem os leads da própria empresa."),
        ("Oportunidades", "Leads", "Como atualizar o andamento",
         "Abra o lead, confira os dados e atualize o status conforme o atendimento real: Novo, Em contato, Qualificado, Proposta, Convertido ou Perdido. Registre observações objetivas e o próximo acompanhamento. Não marque como convertido sem fechamento."),
        ("Oportunidades", "Leads", "Como registrar um contato",
         "Dentro do lead, registre o canal utilizado, o resultado da tentativa, uma nota objetiva e a data do próximo retorno. Evite inserir dados pessoais desnecessários nas observações."),
        ("Privacidade", "LGPD", "Consentimento para contato e compartilhamento",
         "A autorização para contato e a autorização para compartilhar dados são finalidades diferentes. Verifique o texto, a origem e a data da autorização antes de contatar ou encaminhar. Não presuma consentimento por encontrar um telefone na internet."),
        ("Privacidade", "LGPD", "O que fazer com um lead sem autorização",
         "Não faça contato nem encaminhe o registro quando faltar autorização aplicável. Siga o procedimento do responsável pela privacidade da empresa para corrigir, restringir ou excluir o registro conforme a política de retenção."),
        ("Campanhas", "Captação", "Como funciona uma campanha",
         "Uma campanha define segmento, oferta, público desejado, região e critérios de qualificação. A fonte envia os dados autorizados; o sistema registra a origem e associa a oportunidade à campanha. Campanha criada não significa que anúncios ou conectores externos já estejam ativos."),
        ("Campanhas", "Captação", "Como interpretar a qualidade do lead",
         "Use os dados declarados pela pessoa, a compatibilidade com a oferta e a região atendida. Confira telefone e respostas antes de abordar. Não trate uma pontuação como garantia de compra ou aprovação."),
        ("Pesquisa de mercado", "Captação", "Como pesquisar um mercado antes de criar campanha",
         "Defina primeiro o problema que a empresa resolve, o tipo de negócio que sente esse problema, a região atendida e os sinais verificáveis de necessidade. Compare concorrentes, canais de aquisição, linguagem usada pelos clientes e perguntas frequentes. Registre a fonte e a data de cada observação. Não compre listas, não raspe dados pessoais e não considere telefone público como autorização para contato."),
        ("Pesquisa de mercado", "Captação", "Como evitar leads frios e fontes de baixa qualidade",
         "Priorize manifestações de interesse em formulários próprios, campanhas oficiais de geração de cadastro, parceiros com base legal e integrações autorizadas. Exija origem identificável, consentimento aplicável, campanha vinculada e dados mínimos de qualificação. Faça um lote de teste, meça contatos válidos, respostas, qualificados e conversões antes de aumentar o investimento. Pause fontes com dados inválidos, reclamações ou ausência de consentimento."),
        ("Integrações", "Captação", "Como conectar uma fonte por webhook",
         "No perfil MASTER, abra Integrações, crie uma fonte e guarde o token exibido uma única vez. Configure o serviço autorizado para enviar POST JSON ao endpoint informado com Authorization: Bearer SEU_TOKEN. Faça primeiro um teste com dados fictícios e consentimento de teste. Nunca compartilhe o token em mensagens ou repositórios."),
        ("Integrações", "Captação", "Por que uma integração não está recebendo leads",
         "Confira se a fonte está ativa, se o token é o correto, se o endpoint está acessível e se o JSON contém nome, telefone, modalidade/categoria e consentimentos exigidos. Consulte os logs do provedor. Tokens perdidos devem ser revogados/desativados e substituídos."),
        ("Painel", "Relatórios", "Como interpretar os números do painel",
         "O painel resume os registros visíveis ao seu perfil e os respectivos status. Os números mudam conforme a equipe atualiza o funil. Leads sem atualização podem indicar necessidade de acompanhamento, não necessariamente falta de interesse."),
        ("Conta", "Segurança", "Como proteger sua conta",
         "Use senha exclusiva e forte, bloqueie o celular quando não estiver usando e saia da conta em aparelhos compartilhados. Não envie senha, token ou código de recuperação a ninguém. Avise o administrador se suspeitar de acesso indevido."),
        ("Administrador", "Equipe", "Como administrar a equipe",
         "O administrador da empresa gerencia os usuários vinculados à própria empresa e acompanha seus leads. Revise os acessos quando alguém sair da equipe. Não compartilhe contas entre colaboradores."),
        ("MASTER", "Gestão", "Como gerenciar empresas e integrações",
         "MASTER tem visão global para administrar empresas, usuários, campanhas, fontes, distribuição, contratos, financeiro e auditoria. Confirme a empresa e a campanha antes de alterar regras. Desative imediatamente credenciais comprometidas."),
        ("MASTER", "Gestão", "Como acompanhar a auditoria",
         "Abra Auditoria para revisar ações registradas, usuário, data e detalhes disponíveis. Use os registros para investigar alterações e acessos. A auditoria não substitui backups nem controles de acesso."),
        ("Todos os perfis", "Indicadores", "Como usar os indicadores e gráficos",
         "Abra Indicadores e gráficos pelo menu ou pelo atalho do painel. O gráfico de pizza mostra a participação dos leads em cada etapa; o funil mostra a quantidade por etapa. Toque em uma etapa do funil para abrir a lista filtrada. Os dados respeitam seu perfil: colaborador vê apenas sua carteira, administrador vê a própria empresa e MASTER tem visão global."),
        ("Colaborador", "Equipe", "Como registrar meu ponto",
         "Abra Meu controle de ponto. Registre Entrada ao começar o expediente, Início do almoço ao sair, Retorno do almoço ao voltar e Saída ao encerrar. Confira a confirmação de cada registro. Se um registro estiver incorreto ou faltar, comunique o administrador; não registre horários fictícios."),
        ("Administrador", "Equipe", "Como acompanhar o ponto da equipe",
         "Abra Controle de ponto para consultar os registros dos colaboradores da sua empresa. Confira entrada, saída para almoço, retorno e saída final. Ajustes devem seguir a política interna da empresa e ficar documentados."),
        ("Administrador", "Equipe", "Como acompanhar quem está online",
         "Abra Acessos e tempo logado. O painel mostra status online/offline, último login e última atividade. A duração da sessão é uma estimativa baseada nos sinais recentes de atividade; não substitui o controle de ponto."),
        ("Colaborador", "Leads", "Como usar minha carteira",
         "Abra Minha carteira de leads para consultar oportunidades atribuídas a você. Use a pesquisa e os filtros, abra cada registro, atualize o status conforme o atendimento e registre o resultado do contato. Você não consegue visualizar leads atribuídos a outros colaboradores."),
        ("Colaborador", "Leads", "Como assumir um lead disponível",
         "Abra Leads disponíveis. Leia as informações e as regras exibidas e use a ação de assumir somente quando estiver autorizado e puder realizar o atendimento. Depois, acompanhe o registro na sua carteira."),
        ("Todos os perfis", "Agenda", "Como organizar retornos",
         "Abra Agenda de retornos para consultar os acompanhamentos agendados. Priorize os vencidos e os próximos do dia, abra o lead relacionado e registre o resultado. Atualize ou agende novo retorno quando necessário."),
        ("Todos os perfis", "Conhecimento", "Como usar o Segundo Cérebro",
         "Abra Segundo Cérebro para registrar orientações, decisões e aprendizados úteis. Informe um título, categoria e conteúdo objetivo. Escolha a privacidade com atenção: somente MASTER, administradores ou usuários selecionados, conforme as opções disponíveis. Não registre senhas, tokens ou dados pessoais desnecessários."),
        ("MASTER", "Conhecimento", "Como compartilhar conhecimento com a equipe",
         "Ao criar um registro no Segundo Cérebro, escolha explicitamente o nível de compartilhamento e, quando aplicável, selecione os usuários autorizados. Compartilhe somente o necessário para a atividade. Revise o conteúdo antes de salvar e respeite a separação entre empresas."),
        ("MASTER", "Distribuição", "Como configurar a distribuição inteligente",
         "Abra Distribuição e crie uma regra com nome, empresa de destino e critérios opcionais de modalidade, nicho, cidade e estado. Defina prioridade (menor número tem preferência) e, se quiser, um colaborador responsável. Revise a regra antes de executar. O sistema só encaminha leads elegíveis, com consentimentos exigidos e dentro dos limites da empresa."),
        ("MASTER", "Marketing", "Como acompanhar marketing e tráfego",
         "Abra Marketing e tráfego para cadastrar ou consultar campanhas e registrar métricas disponíveis, como investimento, impressões, cliques e alcance. Diferencie dados informados manualmente de dados recebidos por integração. Não considere uma campanha conectada a anúncios apenas por ter sido cadastrada no CRM."),
        ("MASTER", "Financeiro", "Como registrar receitas e despesas",
         "Abra Lançamentos financeiros, escolha receita ou despesa, informe descrição, valor, data e situação correta. Confira a empresa vinculada e evite lançar novamente um valor que já esteja representado por uma fatura paga. Registros previstos devem permanecer separados dos realizados."),
        ("MASTER", "Financeiro", "Como gerar o pré-fechamento mensal",
         "Abra Pré-fechamento mensal, selecione a empresa e o mês e gere o demonstrativo. Confira receitas, despesas, saldo, previsões, memória de cálculo e alertas de possível duplicidade. Gerar o pré-fechamento não confirma o fechamento. A confirmação exige aprovação expressa da MASTER e não executa pagamentos ou transferências."),
        ("Administrador", "Financeiro", "Como conferir o financeiro da empresa",
         "Consulte os lançamentos e relatórios permitidos para sua empresa. Verifique datas, valores, status e documentos de origem. Se houver divergência, corrija o lançamento antes do fechamento e comunique a MASTER quando a aprovação for necessária."),
        ("MASTER", "Relatórios", "Como consultar relatórios diários",
         "Abra Relatórios diários para gerar e consultar os resumos disponíveis no CRM. Confira período, leads, distribuição, campanhas e informações financeiras. O envio por e-mail depende de configuração SMTP e agendamento; a presença do módulo não significa que o envio automático esteja ativo."),
        ("Todos os perfis", "Atendimento", "Como funciona a Central de Atendimento",
         "Abra Central de Atendimento para consultar a fila e o histórico de mensagens preparado pelo sistema. Os registros mostram canal, origem, situação e motivo pelo qual uma mensagem aguarda configuração ou autorização. Nesta etapa, a fila organiza e audita; não significa que uma mensagem foi enviada."),
        ("MASTER", "Atendimento", "Como preparar a conexão com WhatsApp, Instagram e Messenger",
         "A conexão exige uma aplicação Meta, permissões oficiais, webhooks e contas empresariais autorizadas. Para WhatsApp, é necessário opt-in específico do contato e, fora da janela de atendimento, modelo aprovado. Instagram e Messenger não podem iniciar uma conversa privada apenas porque alguém preencheu um formulário; a pessoa precisa iniciar a conversa, respeitando a janela e as regras da Meta. Nunca cole tokens ou senhas no chat ou no código."),
        ("Todos os perfis", "Formulários", "Como interpretar a origem de um lead",
         "A origem e os parâmetros UTM ajudam a identificar site, campanha ou canal que trouxe o contato. A origem Instagram/Facebook não fornece automaticamente autorização para enviar uma mensagem privada. Verifique sempre o consentimento específico do canal antes de contatar."),
        ("Todos os perfis", "Segurança", "Como pedir ajuda e reportar um erro",
         "Na Central de Ajuda, pesquise pelo nome do módulo ou pela mensagem exibida. Se o problema continuar, envie ao suporte o perfil utilizado, empresa, módulo, data e horário aproximado e uma captura sem dados sensíveis. Nunca envie senha, token, código de autenticação ou dados bancários.")
    ]
    allowed = {"ALL", user.role}
    items = [x for x in role_articles
             if x[0] not in ("MASTER", "Administrador", "Colaborador") or
             (x[0] == "MASTER" and user.role == ROLE_MASTER) or
             (x[0] == "Administrador" and user.role in (ROLE_MASTER, ROLE_ADMIN)) or
             (x[0] == "Colaborador" and user.role == ROLE_COLLABORATOR)]
    try:
        db_articles = HelpArticle.query.filter(
            HelpArticle.active.is_(True),
            or_(HelpArticle.role == "ALL", HelpArticle.role == user.role)
        ).order_by(HelpArticle.category, HelpArticle.title).all()
        for a in db_articles:
            items.append(("Artigos cadastrados", a.category or "Geral", a.title, a.content))
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Não foi possível carregar artigos cadastrados da ajuda.")

    if term:
        items = [x for x in items if term in " ".join(x).lower()]
    if category:
        items = [x for x in items if x[1].lower() == category.lower()]

    categories = sorted({x[1] for x in role_articles})
    cards = ""
    for group, cat, title, body in items:
        cards += """
        <details class="panel help-article" open>
          <summary style="cursor:pointer;font-weight:800">{title}
            <span class="muted" style="font-size:12px"> · {category}</span>
          </summary>
          <p style="white-space:pre-wrap;line-height:1.7;margin-top:14px">{body}</p>
        </details>
        """.format(title=html.escape(title), category=html.escape(cat),
                   body=html.escape(body))
    if not cards:
        cards = '<div class="panel"><b>Nenhum resultado encontrado.</b><p>Tente outra palavra ou remova o filtro.</p></div>'
    options = '<option value="">Todas as categorias</option>'
    for cat in categories:
        options += '<option value="{0}" {1}>{0}</option>'.format(
            html.escape(cat), "selected" if cat == category else ""
        )
    content = """
    <div class="panel" style="background:linear-gradient(135deg,#071426,#123b63);color:white">
      <h2 style="margin-top:0">Como podemos ajudar?</h2>
      <p style="color:#d5e2ef">Encontre orientações práticas para usar o Lead Hunter com segurança.</p>
      <form method="get" action="{url}" class="grid">
        <div><label style="color:white">Pesquisar na ajuda</label>
          <input name="q" value="{q}" placeholder="Ex.: cadastrar campanha, lead, senha..."></div>
        <div><label style="color:white">Categoria</label>
          <select name="categoria">{options}</select></div>
        <div style="align-self:end"><button class="btn btn-gold" type="submit">Buscar artigos</button>
          <a class="btn btn-light" href="{url}">Limpar</a></div>
      </form>
    </div>
    <div class="panel">
      <h3>Acesso rápido</h3>
      <a class="btn btn-primary" href="{calculator_url}">Abrir calculadora de redução de juros</a>
      <a class="btn btn-light" href="#central-support">Falar com o suporte</a>
    </div>
    <div class="grid">
      <div class="panel"><b>Primeiros passos</b><p class="muted">Login, navegação e recuperação de acesso.</p></div>
      <div class="panel"><b>Operação</b><p class="muted">Leads, campanhas, qualificação e acompanhamento.</p></div>
      <div class="panel"><b>Integrações</b><p class="muted">Fontes, webhooks e diagnóstico.</p></div>
      <div class="panel"><b>Segurança</b><p class="muted">Permissões, consentimento e proteção de dados.</p></div>
    </div>
    <h3>Artigos e tutoriais ({count})</h3>
    {cards}
    <div class="panel" id="hunter-assistant">
      <h3>Assistente da Central de Ajuda</h3>
      <p class="muted">Faça uma pergunta sobre campanhas, leads, acessos, integrações ou uso do sistema. O assistente procura nos tutoriais oficiais desta central e indica os artigos mais próximos; não acessa dados privados nem substitui o suporte humano.</p>
      <form id="hunterAssistantForm" class="grid">
        <div><label for="hunterAssistantQuestion">Como posso ajudar?</label>
          <input id="hunterAssistantQuestion" maxlength="180" placeholder="Ex.: como criar uma campanha?" required></div>
        <div style="align-self:end"><button class="btn btn-primary" type="submit">Perguntar</button></div>
      </form>
      <div id="hunterAssistantAnswer" aria-live="polite" class="panel" hidden></div>
    </div>
    <script>
    (function () {{
      var form = document.getElementById("hunterAssistantForm");
      if (!form) return;
      var input = document.getElementById("hunterAssistantQuestion");
      var output = document.getElementById("hunterAssistantAnswer");
      var articles = Array.prototype.slice.call(document.querySelectorAll(".help-article"));
      form.addEventListener("submit", function (event) {{
        event.preventDefault();
        var question = (input.value || "").toLocaleLowerCase("pt-BR").trim();
        var words = question.split(/[^a-z0-9áéíóúãõâêôç]+/i).filter(function (w) {{ return w.length > 2; }});
        var matches = articles.map(function (article) {{
          var text = article.textContent.toLocaleLowerCase("pt-BR");
          var score = words.reduce(function (sum, word) {{ return sum + (text.indexOf(word) >= 0 ? 1 : 0); }}, 0);
          return {{article: article, score: score}};
        }}).filter(function (item) {{ return item.score > 0; }})
          .sort(function (a, b) {{ return b.score - a.score; }}).slice(0, 3);
        output.replaceChildren();
        var heading = document.createElement("b");
        heading.textContent = matches.length ? "Encontrei estas orientações:" : "Não encontrei um artigo com esses termos.";
        output.appendChild(heading);
        if (matches.length) {{
          var list = document.createElement("ul");
          matches.forEach(function (item) {{
            var li = document.createElement("li");
            var title = document.createElement("b");
            title.textContent = item.article.querySelector("summary") ? item.article.querySelector("summary").textContent.trim() : "Orientação";
            var excerpt = document.createElement("p");
            excerpt.textContent = item.article.querySelector("p") ? item.article.querySelector("p").textContent.slice(0, 420) : "";
            li.appendChild(title); li.appendChild(excerpt); list.appendChild(li);
          }});
          output.appendChild(list);
        }} else {{
          var help = document.createElement("p");
          help.textContent = "Tente palavras como campanha, webhook, senha, colaborador, consentimento ou calculadora. Se precisar, fale com a Central pelos contatos abaixo.";
          output.appendChild(help);
        }}
        output.hidden = false;
      }});
    }})();
    </script>
    """.format(url=url_for("help_center"), calculator_url=url_for("interest_calculator"),
               q=html.escape(term), options=options, count=len(items), cards=cards)
    profile = get_master_vertika_profile()
    phone_digits = re.sub(r"\D", "", profile.get("phone", ""))
    support_link = "https://wa.me/" + phone_digits if phone_digits else "#"
    support_panel = """
    <div class="panel" id="central-support">
      <h3>Central de atendimento Vértika</h3>
      <p>Precisa falar com nossa equipe?</p>
      <p><b>Telefone / WhatsApp:</b> {phone}</p>
      <p><b>E-mail:</b> {email}</p>
      <a class="btn btn-primary" href="{whatsapp}" target="_blank" rel="noopener">Conversar pelo WhatsApp</a>
      <a class="btn btn-light" href="mailto:{email}">Enviar e-mail</a>
    </div>
    """.format(
        phone=html.escape(profile.get("phone", "")),
        email=html.escape(profile.get("email", ""), quote=True),
        whatsapp=html.escape(support_link, quote=True)
    )
    content += support_panel
    return page("Central de Ajuda", content, user)


# ------------------------------------------------------------
# ALTERAÇÃO DE SENHA COM LOGIN
# ------------------------------------------------------------

@app.route("/minha-senha", methods=["GET", "POST"])
@login_required
def change_password():
    user = current_user()

    if request.method == "POST":
        old_password = request.form.get("old_password", "")
        new_password = request.form.get("new_password", "")
        confirmation = request.form.get("confirmation", "")

        if not user.verify_password(old_password):
            flash("A senha atual está incorreta.", "error")

        elif len(new_password) < 10:
            flash("A nova senha deve ter pelo menos 10 caracteres.", "warning")

        elif new_password != confirmation:
            flash("A confirmação não corresponde à nova senha.", "warning")

        elif old_password == new_password:
            flash("Escolha uma senha diferente da atual.", "warning")

        else:
            user.set_password(new_password)
            user.must_change_password = False

            audit(
                "SENHA_ALTERADA",
                "Senha alterada pelo próprio usuário.",
                company_id=user.company_id,
                user_id=user.id
            )

            db.session.commit()

            flash("Senha alterada com sucesso.", "success")
            return redirect(url_for("dashboard"))

    content = """
    <div class="panel">
      <form method="post">
        {csrf}

        <label>Senha atual</label>
        <div class="password-wrap"><input id="old-password" type="password" name="old_password" required><button class="password-toggle" type="button" onclick="togglePassword('old-password',this)">Mostrar</button></div>

        <label>Nova senha</label>
        <div class="password-wrap"><input id="new-password" type="password" name="new_password" minlength="10" required><button class="password-toggle" type="button" onclick="togglePassword('new-password',this)">Mostrar</button></div>

        <label>Confirme a nova senha</label>
        <div class="password-wrap"><input id="confirm-password" type="password" name="confirmation" minlength="10" required><button class="password-toggle" type="button" onclick="togglePassword('confirm-password',this)">Mostrar</button></div>

        <button class="btn btn-primary" style="margin-top:15px">
          Alterar senha
        </button>
      </form>
    </div>
    """.format(csrf=csrf_field())

    return page("Alterar minha senha", content, user)


# ------------------------------------------------------------
# MONITORAMENTO
# ------------------------------------------------------------


@app.route("/calculadora-reducao-juros")
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR)
def interest_calculator():
    content = """
    <div class="panel">
      <h3>Simulação de redução de juros do financiamento</h3>
      <p class="muted">Compare a parcela estimada atual com uma taxa mensal menor.</p>
      <div class="grid">
        <div><label>Saldo devedor atual (R$)</label><input id="principal" type="number" min="0.01" step="0.01" placeholder="85000"></div>
        <div><label>Parcelas restantes</label><input id="months" type="number" min="1" max="600" step="1" placeholder="48"></div>
        <div><label>Taxa atual ao mês (%)</label><input id="currentRate" type="number" min="0" max="100" step="0.01" placeholder="2.4"></div>
        <div><label>Nova taxa ao mês (%)</label><input id="newRate" type="number" min="0" max="100" step="0.01" placeholder="1.5"></div>
      </div>
      <button type="button" class="btn btn-primary" style="margin-top:16px" onclick="calculateInterestReduction()">Calcular redução</button>
      <button type="button" class="btn btn-light" style="margin-top:16px" onclick="resetInterestCalculator()">Limpar</button>
      <div id="calculatorError" class="flash error" hidden></div>
    </div>
    <div id="calculatorResults" class="panel" hidden aria-live="polite">
      <h3>Resultado estimado</h3>
      <div class="grid">
        <div><div class="muted">Parcela atual estimada</div><strong id="currentPayment"></strong></div>
        <div><div class="muted">Nova parcela estimada</div><strong id="newPayment"></strong></div>
        <div><div class="muted">Redução mensal</div><strong id="monthlySaving"></strong></div>
        <div><div class="muted">Redução total estimada</div><strong id="totalSaving"></strong></div>
      </div>
      <p id="calculatorSummary"></p>
      <p class="muted" style="font-size:12px">Estimativa pelo sistema Price. Não inclui seguros, tarifas, impostos, CET ou custos de portabilidade. O resultado real depende da análise do contrato e da proposta da instituição financeira; não é promessa de economia.</p>
    </div>
    <script>
    (function () {
      function money(v) { return Number(v).toLocaleString("pt-BR", {style:"currency",currency:"BRL"}); }
      function payment(p, r, n) {
        if (r === 0) return p / n;
        var f = Math.pow(1 + r, n);
        return p * r * f / (f - 1);
      }
      window.calculateInterestReduction = function () {
        var p = Number(document.getElementById("principal").value);
        var n = Number(document.getElementById("months").value);
        var oldRate = Number(document.getElementById("currentRate").value) / 100;
        var newRate = Number(document.getElementById("newRate").value) / 100;
        var err = document.getElementById("calculatorError");
        var out = document.getElementById("calculatorResults");
        err.hidden = true; out.hidden = true;
        if (!Number.isFinite(p) || p <= 0 || !Number.isInteger(n) || n < 1 || n > 600 ||
            !Number.isFinite(oldRate) || oldRate < 0 || oldRate > 1 ||
            !Number.isFinite(newRate) || newRate < 0 || newRate > 1) {
          err.textContent = "Informe saldo maior que zero, prazo de 1 a 600 parcelas e taxas entre 0% e 100% ao mês.";
          err.hidden = false; return;
        }
        if (newRate >= oldRate) {
          err.textContent = "A nova taxa precisa ser menor que a taxa atual para simular redução.";
          err.hidden = false; return;
        }
        var a = payment(p, oldRate, n), b = payment(p, newRate, n);
        var m = a - b, total = m * n;
        document.getElementById("currentPayment").textContent = money(a);
        document.getElementById("newPayment").textContent = money(b);
        document.getElementById("monthlySaving").textContent = money(m);
        document.getElementById("totalSaving").textContent = money(total);
        document.getElementById("calculatorSummary").textContent =
          "Economia estimada de " + money(m) + " por mês e " + money(total) + " no prazo informado, antes de custos adicionais.";
        out.hidden = false;
      };
      window.resetInterestCalculator = function () {
        ["principal","months","currentRate","newRate"].forEach(function(id) { document.getElementById(id).value = ""; });
        document.getElementById("calculatorError").hidden = true;
        document.getElementById("calculatorResults").hidden = true;
      };
    })();
    </script>
    """
    return page("Calculadora de redução de juros", content)


@app.route("/agenda-retornos")
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR)
def followup_agenda():
    actor = current_user()
    query = ContactLog.query.join(Lead, ContactLog.lead_id == Lead.id)
    if actor.role != ROLE_MASTER:
        query = query.filter(Lead.company_id == actor.company_id)
    if actor.role == ROLE_COLLABORATOR:
        query = query.filter(Lead.assigned_user_id == actor.id)
    records = query.filter(ContactLog.next_followup.isnot(None)).order_by(
        ContactLog.next_followup.asc()
    ).limit(300).all()
    rows = ""
    for item in records:
        lead = item.lead
        rows += """
        <tr>
          <td>{date}</td><td>{lead}</td><td>{phone}</td>
          <td>{channel}</td><td>{result}</td><td><a href="{url}">Abrir lead</a></td>
        </tr>
        """.format(
            date=format_local_datetime(item.next_followup),
            lead=html.escape(lead.name),
            phone=html.escape(lead.phone or "-"),
            channel=html.escape(item.channel or "-"),
            result=html.escape(item.result or "-"),
            url=url_for("lead_detail", lead_id=lead.id)
        )
    content = """
    <div class="panel">
      <h3>Agenda de retornos</h3>
      <p class="muted">Acompanhamentos registrados nos atendimentos. Cada pessoa visualiza somente os leads dentro das próprias permissões.</p>
      <div class="table-wrap"><table>
        <thead><tr><th>Data e hora</th><th>Lead</th><th>Telefone</th><th>Canal</th><th>Último resultado</th><th></th></tr></thead>
        <tbody>{rows}</tbody>
      </table></div>
      {empty}
    </div>
    """.format(
        rows=rows,
        empty="<p class='muted'>Nenhum retorno agendado.</p>" if not records else ""
    )
    return page("Agenda de retornos", content, actor)


@app.route("/calculadora")
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR)
def basic_calculator():
    content = """
    <div class="panel" style="max-width:390px;margin:auto;background:#0b1830;color:#fff">
      <h2 style="color:#fff">Calculadora Vértika</h2>
      <input id="basic-display" value="0" readonly aria-label="Visor da calculadora"
             style="font-size:30px;text-align:right;background:#eaf1f8;color:#10243c;font-weight:800;margin-bottom:12px">
      <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:8px">
        <button class="btn btn-light" type="button" onclick="calcClear()">AC</button>
        <button class="btn btn-light" type="button" onclick="calcBack()">⌫</button>
        <button class="btn btn-light" type="button" onclick="calcPercent()">%</button>
        <button class="btn btn-gold" type="button" onclick="calcOp('/')">÷</button>
        <button class="btn btn-light" type="button" onclick="calcDigit('7')">7</button>
        <button class="btn btn-light" type="button" onclick="calcDigit('8')">8</button>
        <button class="btn btn-light" type="button" onclick="calcDigit('9')">9</button>
        <button class="btn btn-gold" type="button" onclick="calcOp('*')">×</button>
        <button class="btn btn-light" type="button" onclick="calcDigit('4')">4</button>
        <button class="btn btn-light" type="button" onclick="calcDigit('5')">5</button>
        <button class="btn btn-light" type="button" onclick="calcDigit('6')">6</button>
        <button class="btn btn-gold" type="button" onclick="calcOp('-')">−</button>
        <button class="btn btn-light" type="button" onclick="calcDigit('1')">1</button>
        <button class="btn btn-light" type="button" onclick="calcDigit('2')">2</button>
        <button class="btn btn-light" type="button" onclick="calcDigit('3')">3</button>
        <button class="btn btn-gold" type="button" onclick="calcOp('+')">+</button>
        <button class="btn btn-light" type="button" onclick="calcSign()">±</button>
        <button class="btn btn-light" type="button" onclick="calcDigit('0')">0</button>
        <button class="btn btn-light" type="button" onclick="calcDigit('.')">,</button>
        <button class="btn btn-primary" type="button" onclick="calcEquals()">=</button>
      </div>
    </div>
    <script>
    (function(){
      var display=document.getElementById('basic-display'), stored=null, op=null, fresh=true;
      function show(v){display.value=String(v).replace('.',',');}
      window.calcDigit=function(d){
        if(fresh){display.value=d==='.'?'0,':d;fresh=false;return;}
        if(d==='.' && display.value.includes(','))return;
        if(display.value==='0' && d!=='.')display.value=d;else display.value+=d;
      };
      window.calcOp=function(next){
        var v=Number(display.value.replace(',','.'));
        if(!Number.isFinite(v))return;
        if(op && !fresh)run(); stored=Number(display.value.replace(',','.'));op=next;fresh=true;
      };
      function run(){
        var v=Number(display.value.replace(',','.'));
        if(op==='/ ' || (op==='/' && v===0)){show('Erro');stored=null;op=null;fresh=true;return;}
        if(op==='+')v=stored+v;else if(op==='-')v=stored-v;else if(op==='*')v=stored*v;else if(op==='/')v=stored/v;
        show(Number.isFinite(v)?Number(v.toFixed(8)): 'Erro');stored=null;op=null;fresh=true;
      }
      window.calcEquals=function(){if(op!==null)run();};
      window.calcClear=function(){stored=null;op=null;fresh=true;show(0);};
      window.calcBack=function(){if(fresh)return;display.value=display.value.slice(0,-1)||'0';};
      window.calcPercent=function(){var v=Number(display.value.replace(',','.'));show(Number.isFinite(v)?v/100:'Erro');fresh=true;};
      window.calcSign=function(){var v=Number(display.value.replace(',','.'));show(Number.isFinite(v)?-v:'Erro');};
    })();
    </script>
    """
    return page("Calculadora Vértika", content)


@app.route("/health")
def health():
    return jsonify({
        "status": "ok",
        "application": "Vertika Lead Hunter"
    }), 200


@app.route("/ready")
def ready():
    try:
        db.session.execute(sql_text("SELECT 1"))
        return jsonify({
            "status": "ready",
            "database": "connected"
        }), 200
    except Exception:
        logger.exception("Verificação do banco falhou.")
        return jsonify({
            "status": "not_ready",
            "database": "unavailable"
        }), 503


# ------------------------------------------------------------
# PWA — MANIFEST
# ------------------------------------------------------------

@app.route("/manifest.webmanifest")
def pwa_manifest():
    data = {
        "name": "Vértika Lead Hunter",
        "short_name": "Lead Hunter",
        "start_url": "/painel",
        "display": "standalone",
        "background_color": "#071426",
        "theme_color": "#071426",
        "lang": "pt-BR",
        "icons": []
    }

    return Response(
        json.dumps(data),
        mimetype="application/manifest+json"
    )


@app.route("/service-worker.js")
def service_worker():
    # Não armazenar páginas privadas, sessões ou dados de leads.
    code = """
    self.addEventListener('install', event => {
      self.skipWaiting();
    });

    self.addEventListener('activate', event => {
      event.waitUntil(self.clients.claim());
    });

    self.addEventListener('fetch', event => {
      // Sem cache de páginas ou dados privados.
    });
    """

    response = Response(code, mimetype="application/javascript")
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"

    return response


# ------------------------------------------------------------
# REDIRECIONAMENTO DO PAINEL
# ------------------------------------------------------------

@app.route("/dashboard")
@login_required
def dashboard_alias():
    return redirect(url_for("dashboard"))


# ------------------------------------------------------------
# ERROS
# ------------------------------------------------------------

@app.errorhandler(403)
def forbidden(error):
    user = current_user()

    if user:
        return page(
            "Acesso não autorizado",
            """
            <div class="panel">
              <h3>Você não tem permissão para acessar este conteúdo.</h3>
              <p>Se acredita que isso é um erro, fale com o administrador.</p>
              <a class="btn btn-primary" href="/painel">Voltar ao painel</a>
            </div>
            """,
            user
        ), 403

    return "Acesso não autorizado.", 403


@app.errorhandler(404)
def not_found(error):
    user = current_user()

    if user:
        return page(
            "Página não encontrada",
            """
            <div class="panel">
              <p>O endereço solicitado não existe.</p>
              <a class="btn btn-primary" href="/painel">Voltar ao painel</a>
            </div>
            """,
            user
        ), 404

    return "Página não encontrada.", 404


# ------------------------------------------------------------
# INICIALIZAÇÃO SEGURA DO BANCO
# Não apaga tabelas ou registros.
# Não utiliza drop_all().
# ------------------------------------------------------------

def seed_help_articles():
    # Artigos operacionais ficam disponíveis na Central de Ajuda mesmo
    # quando a tabela ainda não recebeu conteúdo personalizado.
    if HelpArticle.query.count() > 0:
        return
    db.session.commit()


def bootstrap_master():
    """
    Cria o primeiro MASTER somente quando as variáveis
    de ambiente estiverem configuradas.
    Não altera usuários existentes.
    """

    email = normalize_email(
        os.getenv("MASTER_EMAIL") or os.getenv("ADMIN_USER")
    )
    password = (
        os.getenv("MASTER_PASSWORD")
        or os.getenv("ADMIN_PASSWORD")
        or ""
    )
    name = clean_text(
        os.getenv("MASTER_NAME", "Administrador Vértika"),
        180
    )

    if not email or not password:
        logger.warning(
            "MASTER não criado automaticamente. "
            "Configure MASTER_EMAIL e MASTER_PASSWORD."
        )
        return

    if len(password) < 12:
        logger.warning(
            "Senha do MASTER precisa ter pelo menos 12 caracteres."
        )
        return

    existing_user = User.query.filter_by(email=email).first()

    if existing_user:
        if existing_user.role != ROLE_MASTER:
            logger.warning(
                "O e-mail configurado já pertence a outro perfil."
            )
        return

    master = User(
        name=name,
        email=email,
        password_hash=generate_password_hash(password),
        role=ROLE_MASTER,
        company_id=None,
        active=True,
        must_change_password=True,
        created_at=utc_now()
    )

    db.session.add(master)
    db.session.flush()

    logger.info("Usuário MASTER criado.")


def add_missing_columns():
    """
    Adiciona somente colunas ausentes.
    Compatível com PostgreSQL e SQLite.
    Não remove nem substitui dados existentes.
    """

    additions = {
        "users": {
            "last_login": "DATETIME",
            "last_seen": "DATETIME",
            "must_change_password": "BOOLEAN DEFAULT FALSE"
        },
        "routing_rules": {
            "vertical": "VARCHAR(120)",
            "city": "VARCHAR(120)",
            "assigned_user_id": "INTEGER"
        },
        "leads": {
            "city": "VARCHAR(120)",
            "notes": "TEXT",
            "consent_contact": "BOOLEAN DEFAULT FALSE",
            "consent_share": "BOOLEAN DEFAULT FALSE",
            "consent_text": "TEXT",
            "consent_at": "DATETIME",
            "updated_at": "DATETIME",
            "campaign_id": "INTEGER",
            "source_id": "INTEGER",
            "external_lead_id": "VARCHAR(180)",
            "vertical": "VARCHAR(120)",
            "qualification_data": "TEXT",
            "quality_score": "INTEGER DEFAULT 0"
        },
        "lead_sources": {
            "campaign_id": "INTEGER",
            "provider": "VARCHAR(40) DEFAULT 'Webhook'"
        },
        "companies": {
            "contact_name": "VARCHAR(180)",
            "address": "VARCHAR(300)",
            "trade_name": "VARCHAR(180)",
            "registration_status": "VARCHAR(80)",
            "main_activity": "VARCHAR(300)",
            "plan_name": "VARCHAR(100)",
            "monthly_fee": "FLOAT DEFAULT 0",
            "lead_limit": "INTEGER DEFAULT 100",
            "active": "BOOLEAN DEFAULT TRUE",
            "contract_status": "VARCHAR(40)",
            "contract_start": "DATE",
            "contract_end": "DATE"
        },
        "subscription_orders": {
            "payment_method": "VARCHAR(24) NOT NULL DEFAULT 'PIX'"
        },
        "contracts": {
            "template_type": "VARCHAR(60)",
            "client_name": "VARCHAR(180)",
            "client_document": "VARCHAR(30)",
            "client_email": "VARCHAR(180)",
            "client_phone": "VARCHAR(40)",
            "client_address": "VARCHAR(300)",
            "provider_name": "VARCHAR(180)",
            "provider_document": "VARCHAR(30)",
            "provider_address": "VARCHAR(300)",
            "partner_name": "VARCHAR(180)",
            "partner_document": "VARCHAR(30)",
            "partner_address": "VARCHAR(300)",
            "contract_body": "TEXT",
            "signature_token_hash": "VARCHAR(64)",
            "signature_expires_at": "DATETIME",
            "sent_at": "DATETIME",
            "client_signed_at": "DATETIME",
            "client_signer_name": "VARCHAR(180)",
            "client_signature_hash": "VARCHAR(64)",
            "client_signature_ip": "VARCHAR(100)",
            "client_signature_user_agent": "VARCHAR(500)",
            "provider_signed_at": "DATETIME",
            "provider_signer_name": "VARCHAR(180)",
            "provider_signature_hash": "VARCHAR(64)",
            "provider_signature_ip": "VARCHAR(100)",
            "provider_signature_user_agent": "VARCHAR(500)"
        }
    }

    dialect_name = db.engine.dialect.name

    inspector = inspect(db.engine)
    existing_tables = set(inspector.get_table_names())

    for table_name, columns in additions.items():
        if table_name not in existing_tables:
            continue

        existing_columns = {
            col["name"] for col in inspector.get_columns(table_name)
        }

        for column_name, column_type in columns.items():
            if column_name in existing_columns:
                continue

            # PostgreSQL utiliza TIMESTAMP no lugar de DATETIME.
            database_type = column_type

            if (
                dialect_name == "postgresql"
                and column_type.upper().startswith("DATETIME")
            ):
                database_type = column_type.replace(
                    "DATETIME", "TIMESTAMP", 1
                )

            statement = (
                'ALTER TABLE "'
                + table_name
                + '" ADD COLUMN "'
                + column_name
                + '" '
                + database_type
            )

            try:
                with db.engine.begin() as connection:
                    connection.execute(sql_text(statement))

                logger.info(
                    "Coluna adicionada: %s.%s",
                    table_name,
                    column_name
                )

                existing_columns.add(column_name)

            except Exception:
                logger.exception(
                    "Não foi possível adicionar %s.%s",
                    table_name,
                    column_name
                )
                raise


# ============================================================
# EMPRESAS, IDENTIDADE DO PORTAL E CONTRATOS ELETRÔNICOS
# Implementação aditiva. Nenhum dado existente é apagado.
# ============================================================

import urllib.request
import urllib.error
from urllib.parse import quote


CONTRACT_TEMPLATES = {
    "lead_hunter_saas": {
        "label": "Licença SaaS, acesso à plataforma e gestão de leads — Lead Hunter",
        "body": """CONTRATO DE LICENÇA DE USO DE SOFTWARE COMO SERVIÇO (SAAS) E GESTÃO DE OPORTUNIDADES

PARTES
FORNECEDORA: {provider_name}, CNPJ/CPF: {provider_document}, endereço: {provider_address}.
CLIENTE/CONTRATANTE: {client_name}, CNPJ/CPF: {client_document}, endereço: {client_address}.
{partner_clause}

1. OBJETO E LICENÇA
A FORNECEDORA disponibilizará acesso não exclusivo, intransferível e revogável, durante a vigência e nos limites do plano contratado, à plataforma Vértika Lead Hunter, destinada à organização de empresas, campanhas, oportunidades comerciais, atividades de atendimento, indicadores e rotinas de gestão. O escopo efetivo, módulos, limites e serviços adicionais constarão do quadro comercial.

2. PLANO, USUÁRIOS E LIMITES
Plano: [PREENCHER]. Quantidade de usuários: [PREENCHER]. Limite de leads, campanhas, armazenamento, integrações e recursos: [PREENCHER]. Regras de upgrade, downgrade, excedentes, suspensão e reativação: [PREENCHER]. Credenciais são individuais; o CLIENTE responde por usuários que autorizar e deverá remover acessos de pessoas desligadas.

3. PREÇO, RECORRÊNCIA E PAGAMENTO
Mensalidade/valor: [PREENCHER]. Vencimento e forma de pagamento: [PREENCHER]. Reajuste, tributos, encargos por atraso, período de teste e condições promocionais: [PREENCHER]. Alterações de plano e preço produzirão efeitos conforme aviso e aceite documentados.

4. DISPONIBILIDADE, SUPORTE E MANUTENÇÃO
Canais e horário de suporte: [PREENCHER]. Nível de serviço, janelas de manutenção, prazo de resposta e disponibilidade contratada: [PREENCHER]. A FORNECEDORA poderá realizar manutenção e atualizações, comunicando interrupções relevantes quando razoavelmente possível. Serviços de terceiros, internet e dispositivos do CLIENTE estão sujeitos às respectivas condições externas.

5. OBRIGAÇÕES DO CLIENTE E USO PERMITIDO
O CLIENTE deverá inserir apenas dados obtidos licitamente, manter registros da origem e da base legal, respeitar pedidos de oposição/não contato, informar corretamente os titulares, treinar seus usuários e não utilizar a plataforma para spam, fraude, discriminação, assédio, prospecção ilegal ou envio de comunicações sem fundamento jurídico. O CLIENTE é responsável pela abordagem comercial, ofertas, propostas e contratação com seus próprios clientes.

6. ORIGEM, ATRIBUIÇÃO E QUALIDADE DOS LEADS
As fontes, critérios de elegibilidade, nichos, regiões, critérios de duplicidade, distribuição, atribuição, atualização e contestação de oportunidades serão descritos no anexo. A plataforma organiza informações e atividades; não garante quantidade mínima, exclusividade, conversão, aprovação de crédito, vendas ou faturamento, salvo compromisso específico e mensurável no quadro comercial.

7. PROTEÇÃO DE DADOS PESSOAIS — LGPD
As partes definirão os papéis de controlador e operador conforme as decisões e atividades efetivamente realizadas, e documentarão finalidade, categorias de dados, duração, instruções, bases legais, transparência, compartilhamento, atendimento aos titulares, retenção, descarte e responsabilidades. O CLIENTE não deverá inserir dados sem origem lícita ou utilizar consentimento genérico como autorização irrestrita. A FORNECEDORA tratará dados conforme as instruções documentadas do CLIENTE quando atuar como operadora, e comunicará incidentes relevantes sem demora injustificada.

8. SEGURANÇA E CONTROLE DE ACESSO
A FORNECEDORA adotará medidas técnicas e administrativas proporcionais ao risco e controles de acesso. O CLIENTE deverá manter senhas individuais, limitar permissões, proteger dispositivos e comunicar suspeitas de acesso indevido. Nenhum sistema conectado à internet pode ser garantido como absolutamente imune a incidentes.

9. CONFIDENCIALIDADE
As partes protegerão dados pessoais, credenciais, informações comerciais, listas de clientes, preços, estratégias e informações técnicas não públicas. O uso será limitado à execução do contrato. A obrigação continuará após o encerramento pelo prazo de [PREENCHER], ressalvadas informações públicas ou divulgações exigidas por lei.

10. PROPRIEDADE INTELECTUAL
A plataforma, código-fonte, arquitetura, marcas, documentação, melhorias e componentes preexistentes permanecem de seus titulares. O CLIENTE recebe apenas a licença de uso prevista neste instrumento. Dados inseridos pelo CLIENTE permanecem sujeitos aos direitos e obrigações legais aplicáveis, sem transferência de titularidade à FORNECEDORA.

11. EXPORTAÇÃO, RETENÇÃO E ENCERRAMENTO DE DADOS
Ao término, o CLIENTE poderá solicitar exportação dos dados em formato disponível durante o prazo de [PREENCHER]. Após o período de retenção definido, os dados serão eliminados ou anonimizados, ressalvadas obrigações legais, registros de segurança e cópias de contingência sujeitas a ciclo de expurgo.

12. VIGÊNCIA, RENOVAÇÃO E RESCISÃO
Início: [PREENCHER]. Vigência e renovação: [PREENCHER]. Aviso prévio, inadimplemento, prazo para correção, suspensão e rescisão: [PREENCHER]. O encerramento não elimina valores vencidos, obrigações de confidencialidade ou deveres legais de proteção de dados.

13. RESPONSABILIDADE
Cada parte responderá por suas próprias obrigações, atos, usuários e descumprimentos. Limites de responsabilidade, exclusões, indenizações e exceções legais deverão ser negociados no quadro comercial e revisados juridicamente, sem afastar responsabilidades inderrogáveis.

14. DISPOSIÇÕES GERAIS E FORO
Alterações deverão ser registradas por escrito. Foro: [PREENCHER CIDADE/UF], respeitadas as regras legais de competência e proteção do consumidor, quando aplicáveis.

ANEXO COMERCIAL E OPERACIONAL
Plano e módulos contratados: [PREENCHER]
Quantidade de usuários e limites: [PREENCHER]
Nichos, regiões e fontes de leads: [PREENCHER]
Critérios de lead válido e duplicidade: [PREENCHER]
Preço, recorrência, vencimentos e pagamento: [PREENCHER]
Suporte, horários e níveis de serviço: [PREENCHER]
Prazo, renovação e cancelamento: [PREENCHER]
Instruções de tratamento de dados e canal do encarregado: [PREENCHER]
""",
    },
    "technology_services": {
        "label": "Prestação de serviços de tecnologia, sistemas e automação",
        "body": """CONTRATO DE PRESTAÇÃO DE SERVIÇOS DE TECNOLOGIA

PARTES
CONTRATADA: {provider_name}, CNPJ/CPF: {provider_document}, endereço: {provider_address}.
CONTRATANTE: {client_name}, CNPJ/CPF: {client_document}, endereço: {client_address}.
{partner_clause}

1. OBJETO E ESCOPO
A CONTRATADA prestará os serviços de tecnologia, desenvolvimento, implantação, manutenção, suporte ou automação descritos na proposta comercial aceita pelas partes, que deverá identificar entregáveis, etapas, dependências e critérios de aceite. Atividades não descritas dependerão de aprovação escrita e eventual ajuste de preço e prazo.

2. OBRIGAÇÕES DA CONTRATADA
Executar os serviços com diligência técnica; manter comunicação sobre o andamento; proteger credenciais e dados a que tiver acesso; informar riscos relevantes; e corrigir, em prazo razoável, falhas comprovadamente relacionadas ao escopo contratado.

3. OBRIGAÇÕES DA CONTRATANTE
Fornecer informações, acessos e materiais legítimos; indicar responsável para aprovações; revisar entregas nos prazos combinados; manter cópias de segurança de seus dados quando aplicável; e pagar os valores e despesas previamente aprovados.

4. PREÇO E PAGAMENTO
Preço, recorrência, vencimentos, forma de pagamento, tributos, despesas e eventual reajuste: [PREENCHER E VALIDAR NA PROPOSTA/QUADRO COMERCIAL]. Nenhum valor ou obrigação financeira será presumido por este modelo.

5. PRAZO, IMPLANTAÇÃO E ACEITE
Vigência e cronograma: [PREENCHER]. Atrasos causados por falta de informações, acessos ou aprovações da CONTRATANTE poderão ajustar o cronograma, mediante comunicação. O aceite deverá ser registrado por escrito.

6. PROPRIEDADE INTELECTUAL
Ferramentas, bibliotecas, métodos, componentes preexistentes e know-how permanecem de seus respectivos titulares. A titularidade ou licença sobre entregáveis desenvolvidos especificamente será definida expressamente na proposta ou anexo, sem transferência implícita de ativos de terceiros ou componentes de código aberto.

7. CONFIDENCIALIDADE
As partes manterão sigilo sobre informações comerciais, técnicas, financeiras, credenciais e dados não públicos recebidos em razão deste contrato, utilizando-as somente para sua execução. A obrigação subsistirá após o término pelo prazo de [DEFINIR], ressalvadas informações públicas ou divulgação exigida por lei.

8. PROTEÇÃO DE DADOS — LGPD
As partes observarão a Lei nº 13.709/2018. Quando houver tratamento de dados pessoais, deverão documentar finalidade, categorias de dados, duração, instruções, base legal, medidas de segurança, atendimento aos titulares, comunicação de incidentes, retenção e descarte. A qualificação de controlador e operador será definida conforme as atividades efetivamente realizadas, não apenas pelo nome atribuído neste contrato. Suboperadores e compartilhamentos dependerão de autorização e salvaguardas adequadas.

9. SEGURANÇA E INCIDENTES
Cada parte adotará medidas técnicas e administrativas proporcionais ao risco, restringirá acessos ao necessário e comunicará à outra parte, sem demora injustificada, incidente que possa afetar dados ou sistemas envolvidos no contrato.

10. GARANTIAS, LIMITES E DEPENDÊNCIAS
Resultados dependem de informações, infraestrutura, serviços de terceiros e decisões da CONTRATANTE. Não se garante resultado comercial específico, disponibilidade de plataformas externas ou funcionamento de serviços de terceiros fora do controle da CONTRATADA. Limites de responsabilidade e garantias específicas deverão ser negociados e revisados juridicamente, sem afastar responsabilidades legais inderrogáveis.

11. RESCISÃO
Hipóteses, aviso prévio, prazo de saneamento, valores proporcionais, devolução de materiais e efeitos sobre dados: [PREENCHER]. A rescisão não elimina obrigações vencidas nem deveres legais de confidencialidade e proteção de dados.

12. DISPOSIÇÕES GERAIS
Alterações somente por escrito. Tolerância não implica renúncia. Se uma cláusula for inválida, as demais permanecerão eficazes na extensão permitida. Este instrumento e seus anexos representam o acordo das partes sobre o objeto descrito.

13. FORO
Foro: [PREENCHER CIDADE/UF], respeitadas as regras legais de competência e proteção do consumidor, quando aplicáveis.

QUADRO COMERCIAL E ANEXOS
Escopo detalhado: [PREENCHER]
Entregáveis e critérios de aceite: [PREENCHER]
Preço, recorrência e vencimentos: [PREENCHER]
Prazo, suporte e níveis de serviço: [PREENCHER]
Responsáveis das partes: [PREENCHER]
""",
    },
    "lead_referral": {
        "label": "Captação, indicação e intermediação de oportunidades",
        "body": """CONTRATO DE INDICAÇÃO E INTERMEDIAÇÃO COMERCIAL

PARTES
CONTRATANTE: {client_name}, CNPJ/CPF: {client_document}, endereço: {client_address}.
CONTRATADA/INTERMEDIADORA: {provider_name}, CNPJ/CPF: {provider_document}, endereço: {provider_address}.
{partner_clause}

1. OBJETO
A INTERMEDIADORA realizará atividades de divulgação, prospecção autorizada, recepção de manifestações de interesse e/ou indicação de potenciais clientes para os produtos e serviços descritos em anexo. O escopo, território, nicho, canais e critérios de qualificação serão definidos por escrito.

2. NATUREZA DA ATUAÇÃO
A INTERMEDIADORA atua com autonomia, sem poderes para representar, contratar, conceder descontos, assumir obrigações ou garantir aprovação em nome da CONTRATANTE. A contratação final com o consumidor ou cliente será responsabilidade da parte indicada, salvo mandato escrito específico.

3. ORIGEM, ATRIBUIÇÃO E DUPLICIDADE
As partes definirão como identificar oportunidades atribuídas, janela de atribuição, tratamento de contatos preexistentes, duplicados, recusas e reativações: [PREENCHER]. Os registros do sistema poderão servir como evidência operacional, sujeitos a contestação documentada.

4. REMUNERAÇÃO
Comissão, percentual ou valor fixo, base de cálculo, evento que gera direito, parcelamento, estornos, cancelamentos, prazo de pagamento e prestação de contas: [PREENCHER]. Nenhum percentual ou comissão será presumido. Não haverá remuneração por oportunidade que não atenda aos critérios expressamente acordados.

5. OBRIGAÇÕES DA CONTRATANTE
Fornecer informações verdadeiras sobre produtos e condições; atender os contatos encaminhados; informar conversões, cancelamentos e estornos relevantes; e pagar a remuneração devida nos termos acordados.

6. OBRIGAÇÕES DA INTERMEDIADORA
Atuar dentro do escopo aprovado; não realizar promessas enganosas; manter registros da origem; respeitar solicitações de não contato; e não utilizar bases obtidas ilicitamente.

7. PUBLICIDADE E CONFORMIDADE
Campanhas, peças, alegações, marcas e orçamento de mídia dependerão de aprovação prévia. É vedado prometer aprovação, economia ou resultado sem fundamento verificável.

8. PROTEÇÃO DE DADOS
O tratamento e compartilhamento de dados pessoais observarão a LGPD, com definição documentada de finalidades, bases legais, transparência, responsabilidades, retenção, segurança e atendimento aos titulares. Consentimento, quando utilizado, deverá ser específico, informado e demonstrável. A simples indicação comercial não autoriza compartilhamento indiscriminado de cadastros.

9. CONFIDENCIALIDADE E MARCAS
Informações não públicas serão protegidas. O uso de marcas e materiais de cada parte dependerá de autorização e observará os padrões fornecidos, cessando com o término do contrato.

10. PRAZO E RESCISÃO
Vigência, renovação, aviso prévio, hipóteses de rescisão e comissões pendentes após o término: [PREENCHER].

11. RESPONSABILIDADE
Cada parte responde por seus próprios atos, declarações, obrigações legais e equipe. Não se presume solidariedade ou vínculo trabalhista entre as partes.

12. DISPOSIÇÕES GERAIS E FORO
Alterações por escrito. Foro: [PREENCHER CIDADE/UF], respeitadas as competências legais aplicáveis.

ANEXO COMERCIAL
Produto/serviço: [PREENCHER]
Critérios de lead válido: [PREENCHER]
Janela de atribuição: [PREENCHER]
Comissão e evento gerador: [PREENCHER]
Prazo e forma de pagamento: [PREENCHER]
""",
    },
    "commercial_partnership": {
        "label": "Parceria comercial e comissionamento",
        "body": """CONTRATO DE PARCERIA COMERCIAL

PARTES
PARCEIRA 1: {provider_name}, CNPJ/CPF: {provider_document}, endereço: {provider_address}.
PARCEIRA 2: {client_name}, CNPJ/CPF: {client_document}, endereço: {client_address}.
{partner_clause}

1. OBJETO E PLANO DE TRABALHO
As partes cooperarão na divulgação, indicação, oferta ou execução conjunta dos produtos e serviços descritos no anexo, que deverá delimitar responsabilidades, entregáveis, território, canais e público-alvo.

2. AUTONOMIA
A parceria não cria sociedade, representação, franquia, mandato, vínculo empregatício ou exclusividade, salvo disposição expressa e juridicamente válida em anexo. Cada parte mantém autonomia administrativa, fiscal e trabalhista.

3. RESPONSABILIDADES
Cada parte será responsável por suas equipes, tributos, licenças, declarações, materiais e obrigações. Nenhuma poderá assumir compromissos em nome da outra sem autorização escrita.

4. COMISSIONAMENTO E REPASSES
Percentuais, base de cálculo, fato gerador, prazo de apuração, pagamento, parcelamento, cancelamentos, estornos, inadimplência e acesso aos relatórios: [PREENCHER]. A ausência de preenchimento impede presumir comissão ou obrigação de repasse.

5. CLIENTES E OPORTUNIDADES
Critérios de registro, atribuição, proteção de carteira, atendimento, duplicidade e comunicação de conversões: [PREENCHER]. As partes não utilizarão dados de clientes para finalidade incompatível com a informada.

6. MARKETING E USO DE MARCA
Campanhas, anúncios, orçamento, materiais e uso de marca exigem aprovação prévia da titular. Nenhuma parte poderá divulgar preços, promessas ou condições não autorizadas.

7. PROTEÇÃO DE DADOS
As partes cumprirão a LGPD, definindo por operação quem atua como controlador ou operador, finalidades, bases legais, compartilhamentos, retenção, segurança, subcontratados e atendimento aos titulares. O compartilhamento será limitado ao necessário e documentado.

8. CONFIDENCIALIDADE E PROPRIEDADE INTELECTUAL
Informações confidenciais serão usadas somente para a parceria. Marcas, sistemas, conteúdos e materiais preexistentes permanecem de seus titulares; licenças de uso deverão ser expressas.

9. VIGÊNCIA, SAÍDA E TRANSIÇÃO
Prazo, renovação, aviso prévio, hipóteses de rescisão, oportunidades em andamento e obrigações pós-término: [PREENCHER].

10. RESPONSABILIDADE E CONFORMIDADE
Cada parte responderá por suas condutas e obrigações. As partes observarão normas de defesa do consumidor, concorrência, publicidade, anticorrupção e demais regras aplicáveis à atividade.

11. DISPOSIÇÕES FINAIS E FORO
Alterações por escrito. Foro: [PREENCHER CIDADE/UF], respeitadas as competências legais aplicáveis.

ANEXO OPERACIONAL
Entregáveis e responsáveis: [PREENCHER]
Produtos e território: [PREENCHER]
Exclusividade (se houver): [DEFINIR EXPRESSAMENTE]
Comissões e repasses: [PREENCHER]
Metas e indicadores (se houver): [PREENCHER]
""",
    },
    "marketing_generation": {
        "label": "Marketing, campanhas e geração de oportunidades",
        "body": """CONTRATO DE SERVIÇOS DE MARKETING E GERAÇÃO DE OPORTUNIDADES

PARTES
CONTRATADA: {provider_name}, CNPJ/CPF: {provider_document}, endereço: {provider_address}.
CONTRATANTE: {client_name}, CNPJ/CPF: {client_document}, endereço: {client_address}.
{partner_clause}

1. OBJETO
Planejamento e/ou execução das atividades de marketing, campanhas, conteúdo, anúncios e geração de oportunidades descritas no plano de trabalho anexo. Canais, formatos, volume, cronograma e critérios de entrega deverão ser definidos antes do início.

2. APROVAÇÃO E RESPONSABILIDADES
A CONTRATANTE aprovará marcas, ofertas, alegações, preços e materiais institucionais e fornecerá informações verdadeiras. A CONTRATADA executará o escopo aprovado e não publicará conteúdo sensível ou alegações não autorizadas.

3. MÍDIA E DESPESAS
Verba de anúncios, plataformas, ferramentas, produção terceirizada e despesas serão discriminadas e aprovadas previamente. Não se presume que estejam incluídas na remuneração dos serviços.

4. REMUNERAÇÃO E PRAZOS
Preço, recorrência, vencimentos, reajustes, condições de pagamento e consequências do atraso: [PREENCHER]. Prazo de execução e dependências: [PREENCHER].

5. MÉTRICAS E AUSÊNCIA DE GARANTIA DE RESULTADO
Indicadores, metodologia de apuração e frequência de relatórios serão definidos no anexo. Leads, alcance, cliques e conversões dependem de fatores externos; não há garantia de vendas, faturamento ou resultado específico, salvo obrigação expressa e mensurável.

6. DADOS PESSOAIS E LGPD
As partes documentarão finalidades, bases legais, transparência, responsabilidades de controlador/operador, compartilhamentos, retenção, segurança e atendimento aos titulares. Listas compradas, raspagem irregular ou dados sem origem e base legal adequada não poderão ser utilizados.

7. PROPRIEDADE INTELECTUAL E PORTFÓLIO
A titularidade de peças, textos, vídeos, contas de anúncios e materiais será definida no anexo. Uso em portfólio dependerá de autorização prévia e não poderá revelar dados confidenciais.

8. CONFIDENCIALIDADE E SEGURANÇA
As partes protegerão credenciais, dados de campanhas, estratégias e informações comerciais, restringindo acessos e comunicando incidentes relevantes sem demora injustificada.

9. VIGÊNCIA E RESCISÃO
Prazo, aviso prévio, entregas em andamento, pagamentos proporcionais e encerramento de acessos: [PREENCHER].

10. DISPOSIÇÕES GERAIS E FORO
Alterações por escrito. Foro: [PREENCHER CIDADE/UF], observadas as regras legais aplicáveis.

ANEXO DE CAMPANHA
Público e região: [PREENCHER]
Canais e entregáveis: [PREENCHER]
Calendário e aprovações: [PREENCHER]
Orçamento de mídia: [PREENCHER]
Indicadores e relatórios: [PREENCHER]
""",
    },
}


def cnpj_digits(value):
    # Desde julho de 2026, as 12 primeiras posições aceitam letras.
    return re.sub(r"[^A-Z0-9]", "", clean_text(value, 30).upper())


def valid_cnpj(value):
    digits = cnpj_digits(value)
    if not re.fullmatch(r"[A-Z0-9]{12}[0-9]{2}", digits):
        return False
    if len(set(digits)) == 1:
        return False
    def digit(base, weights):
        total = sum((ord(char) - 48) * weight for char, weight in zip(base, weights))
        remainder = total % 11
        return "0" if remainder < 2 else str(11 - remainder)
    first = digit(digits[:12], [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    second = digit(digits[:12] + first, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    return digits[-2:] == first + second


def contract_templates_for_form():
    return CONTRACT_TEMPLATES


def contract_party_clause(partner_name, partner_document, partner_address):
    if not partner_name:
        return "SEGUNDA PRESTADORA/PARCEIRA: [NÃO INFORMADA — PREENCHER SOMENTE SE HOUVER OUTRA PESSOA JURÍDICA SIGNATÁRIA]."
    return (
        "SEGUNDA PRESTADORA/PARCEIRA: " + partner_name
        + ", CNPJ/CPF: " + (partner_document or "[PREENCHER]")
        + ", endereço: " + (partner_address or "[PREENCHER]") + "."
    )


def build_contract_body(template_type, values):
    template = CONTRACT_TEMPLATES.get(template_type, CONTRACT_TEMPLATES["technology_services"])
    brand_note = (
        "IDENTIFICAÇÃO COMERCIAL DA OPERAÇÃO: Vértika Inteligência & Tecnologia e Zashka. "
        "Zashka é indicado aqui como nome de marca/apoio operacional; não será tratado "
        "como pessoa jurídica signatária sem o preenchimento e a confirmação da razão "
        "social e do CNPJ/CPF correspondentes.\n\n"
    )
    return brand_note + template["body"].format(
        provider_name=values.get("provider_name") or "Vértika Inteligência & Tecnologia",
        provider_document=values.get("provider_document") or "[PREENCHER CNPJ/CPF]",
        provider_address=values.get("provider_address") or "[PREENCHER ENDEREÇO]",
        client_name=values.get("client_name") or "[PREENCHER RAZÃO SOCIAL/NOME]",
        client_document=values.get("client_document") or "[PREENCHER CNPJ/CPF]",
        client_address=values.get("client_address") or "[PREENCHER ENDEREÇO]",
        partner_clause=contract_party_clause(
            values.get("partner_name", ""),
            values.get("partner_document", ""),
            values.get("partner_address", "")
        )
    )


def contract_access_or_404(contract_id):
    contract = db.session.get(Contract, contract_id)
    if not contract:
        abort(404)
    actor = current_user()
    if actor.role != ROLE_MASTER and contract.company_id != actor.company_id:
        abort(404)
    # O administrador da empresa cliente só recebe contratos formalmente
    # encaminhados pela Vértika; rascunhos permanecem exclusivos do MASTER.
    if actor.role == ROLE_ADMIN and not contract.sent_at:
        abort(404)
    return contract


@app.route("/api/cnpj", methods=["GET"])
@app.route("/api/cnpj/<path:cnpj>", methods=["GET"])
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def lookup_company_cnpj(cnpj=None):
    cnpj = cnpj or request.args.get("cnpj", "")
    digits = cnpj_digits(cnpj)
    if not valid_cnpj(digits):
        return jsonify({"error": "CNPJ inválido. Confira os 14 dígitos."}), 400
    url = "https://brasilapi.com.br/api/cnpj/v1/" + digits
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "VertikaLeadHunter/1.0"}
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return jsonify({"error": "CNPJ não encontrado na fonte consultada."}), 404
        logger.warning("Consulta CNPJ retornou HTTP %s", exc.code)
        return jsonify({"error": "A fonte de consulta não respondeu. Tente novamente."}), 502
    except Exception:
        logger.exception("Falha na consulta de CNPJ.")
        return jsonify({"error": "Não foi possível consultar o CNPJ agora."}), 502

    address_parts = [
        clean_text(data.get("descricao_tipo_de_logradouro"), 40),
        clean_text(data.get("logradouro"), 180),
        clean_text(data.get("numero"), 30),
        clean_text(data.get("complemento"), 100),
        clean_text(data.get("bairro"), 100),
        clean_text(data.get("municipio"), 100),
        clean_text(data.get("uf"), 2),
        clean_text(data.get("cep"), 12),
    ]
    address = ", ".join(part for part in address_parts if part)
    activity = data.get("cnae_fiscal_descricao") or ""
    status_labels = {
        1: "NULA", 2: "ATIVA", 3: "SUSPENSA", 4: "INAPTA", 8: "BAIXADA"
    }
    registration_status = (
        data.get("descricao_situacao_cadastral")
        or status_labels.get(data.get("situacao_cadastral"), "")
    )
    return jsonify({
        "cnpj": digits,
        "name": clean_text(data.get("razao_social"), 180),
        "trade_name": clean_text(data.get("nome_fantasia"), 180),
        "registration_status": clean_text(registration_status, 80),
        "address": address[:300],
        "phone": clean_text(data.get("ddd_telefone_1"), 40),
        "email": clean_text(data.get("email"), 180),
        "main_activity": clean_text(activity, 300),
        "source": "BrasilAPI — consulta pública de dados cadastrais",
    })


@app.route("/api/contratos/modelos/<template_type>")
@login_required
@roles_required(ROLE_MASTER)
def contract_template_content(template_type):
    if template_type not in CONTRACT_TEMPLATES:
        return jsonify({"error": "Modelo não encontrado."}), 404
    values = {
        "provider_name": "Vértika Inteligência & Tecnologia",
        "client_name": "[PREENCHER RAZÃO SOCIAL/NOME]",
    }
    return jsonify({
        "label": CONTRACT_TEMPLATES[template_type]["label"],
        "body": build_contract_body(template_type, values)
    })


def contract_detail_content(contract, public_url=None):
    client_signed = bool(contract.client_signed_at)
    provider_signed = bool(contract.provider_signed_at)
    body = html.escape(contract.contract_body or contract.notes or "").replace("\n", "<br>")
    share_message = "Olá! Segue o contrato para conferência e assinatura eletrônica: " + (public_url or "")
    whatsapp_url = "https://wa.me/?text=" + quote(share_message)
    email_ready = bool(contract.client_email)
    share_actions = ""
    if public_url:
        share_actions = (
            '<a class="btn btn-light" href="' + html.escape(whatsapp_url, quote=True)
            + '" target="_blank" rel="noopener">Compartilhar pelo WhatsApp</a>'
        )
        if email_ready:
            share_actions += (
                '<a class="btn btn-light" href="mailto:' + html.escape(contract.client_email, quote=True)
                + '?subject=' + quote("Contrato para assinatura — " + contract.title)
                + '&body=' + quote(share_message) + '">Preparar e-mail</a>'
            )
    signature_rows = (
        "<tr><td>Empresa cliente</td><td>{}</td><td>{}</td></tr>".format(
            html.escape(contract.client_signer_name or "Pendente"),
            format_local_datetime(contract.client_signed_at) if client_signed else "Pendente"
        )
        + "<tr><td>Vértika/contratada</td><td>{}</td><td>{}</td></tr>".format(
            html.escape(contract.provider_signer_name or "Pendente"),
            format_local_datetime(contract.provider_signed_at) if provider_signed else "Pendente"
        )
    )
    client_sign_url = (
        '<a class="btn btn-primary" href="' + html.escape(public_url, quote=True) + '">Abrir assinatura do cliente</a>'
        if public_url else '<span class="muted">Link indisponível ou expirado.</span>'
    )
    actor = current_user()
    provider_action = ""
    client_internal_action = ""
    if not client_signed and actor and actor.role == ROLE_ADMIN:
        client_internal_action = """
        <form method="post" action="{url}" style="margin-top:12px">
          {csrf}
          <label>Nome completo do representante da empresa cliente</label>
          <input name="signer_name" maxlength="180" required>
          <label><input type="checkbox" name="accept" value="yes" required style="width:auto"> Li e concordo com o documento em nome da empresa cliente.</label>
          <button class="btn btn-primary" type="submit">Assinar pela minha empresa</button>
        </form>
        """.format(url=url_for("sign_contract_client_internal", contract_id=contract.id), csrf=csrf_field())
    if not provider_signed and actor and actor.role == ROLE_MASTER:
        provider_action = """
        <form method="post" action="{url}" style="margin-top:12px">
          {csrf}
          <label>Nome completo do representante da Vértika</label>
          <input name="signer_name" maxlength="180" required>
          <label><input type="checkbox" name="accept" value="yes" required style="width:auto"> Li e concordo com o documento na qualidade de representante da contratada.</label>
          <button class="btn btn-primary" type="submit">Assinar pela Vértika</button>
        </form>
        """.format(url=url_for("sign_contract_provider", contract_id=contract.id), csrf=csrf_field())
    return """
    <div class="panel">
      <div class="grid">
        <div><span class="muted">Empresa cliente</span><h3>{client}</h3><p>{document}</p><p>{email}</p></div>
        <div><span class="muted">Responsável contratada</span><h3>{provider}</h3><p>{provider_doc}</p></div>
      </div>
      <p><b>Status:</b> {status} · <b>Valor informado:</b> {amount}</p>
      <p><b>Prazo:</b> {start} até {end}</p>
      <a class="btn btn-light" href="{print_url}" target="_blank">Visualizar / imprimir documento</a>
      {client_sign_url}
      {share_actions}
    </div>
    <div class="panel">
      <h3>Assinaturas e evidências</h3>
      <div class="table-wrap"><table><thead><tr><th>Parte</th><th>Signatário</th><th>Data/hora</th></tr></thead><tbody>{signature_rows}</tbody></table></div>
      {client_internal_action}
      {provider_action}
      <p class="muted">O registro eletrônico armazena nome declarado, aceite, horário, IP, agente do navegador e hash do conteúdo. Este mecanismo não equivale a certificado ICP-Brasil nem substitui avaliação jurídica da adequação da modalidade ao negócio.</p>
    </div>
    <div class="panel"><h3>Documento contratual</h3><div style="white-space:normal;line-height:1.65">{body}</div></div>
    """.format(
        client=html.escape(contract.client_name or "-"),
        document=html.escape(contract.client_document or "-"),
        email=html.escape(contract.client_email or "-"),
        provider=html.escape(contract.provider_name or "Vértika Inteligência & Tecnologia"),
        provider_doc=html.escape(contract.provider_document or "CNPJ/CPF a preencher"),
        status=html.escape(contract.status or "Rascunho"),
        amount=format_money(contract.amount),
        start=format_local_datetime(contract.start_date, "%d/%m/%Y") if contract.start_date else "-",
        end=format_local_datetime(contract.end_date, "%d/%m/%Y") if contract.end_date else "-",
        print_url=url_for("print_contract", contract_id=contract.id),
        client_sign_url=client_sign_url,
        whatsapp=html.escape(whatsapp_url, quote=True),
        share_actions=share_actions,
        email_button="",
        signature_rows=signature_rows,
        provider_action=provider_action,
        client_internal_action=client_internal_action,
        body=body
    )


def contracts_v2():
    actor = current_user()
    query = Contract.query
    if actor.role != ROLE_MASTER:
        query = query.filter_by(company_id=actor.company_id)
        query = query.filter(Contract.sent_at.isnot(None))
    records = query.order_by(Contract.created_at.desc()).all()
    rows = ""
    for item in records:
        tenant = db.session.get(Company, item.company_id)
        rows += """
        <tr><td>{tenant}</td><td>{client}</td><td>{title}</td><td>{status}</td>
        <td>{amount}</td><td><a href="{url}">Abrir</a></td></tr>
        """.format(
            tenant=html.escape(tenant.name if tenant else "-"),
            client=html.escape(item.client_name or "-"),
            title=html.escape(item.title),
            status=html.escape(item.status or "-"),
            amount=format_money(item.amount),
            url=url_for("contract_detail", contract_id=item.id)
        )
    create_panel = """
    <div class="panel">
      <p>Modelos com cláusulas-base editáveis. Preencha os dados das partes, revise todos os campos e somente então encaminhe para assinatura.</p>
      <a class="btn btn-primary" href="{new_url}">Criar contrato a partir de modelo</a>
    </div>
    """ if actor.role == ROLE_MASTER else """
    <div class="panel">
      <p>Estes são os contratos encaminhados pela Vértika para sua empresa. Você pode visualizar e assinar, mas não editar nem criar contratos.</p>
    </div>
    """
    content = create_panel + """
    <div class="panel table-wrap"><table>
      <thead><tr><th>Conta/empresa</th><th>Contratante</th><th>Documento</th><th>Status</th><th>Valor</th><th></th></tr></thead>
      <tbody>{rows}</tbody>
    </table></div>
    """.format(new_url=url_for("create_contract"), rows=rows)
    return page("Central de contratos", content, actor)


def create_contract_v2():
    actor = current_user()
    if actor.role != ROLE_MASTER:
        abort(403)
    if request.method == "POST":
        if actor.role == ROLE_MASTER:
            tenant_id = safe_int(request.form.get("company_id"))
            tenant = db.session.get(Company, tenant_id) if tenant_id else None
        else:
            tenant_id = actor.company_id
            tenant = db.session.get(Company, tenant_id) if tenant_id else None
        if not tenant or not tenant.active:
            abort(400, description="A empresa da conta precisa estar ativa.")

        title = clean_text(request.form.get("title"), 180)
        template_type = clean_text(request.form.get("template_type"), 60) or "technology_services"
        requested_status = clean_text(request.form.get("status"), 50)
        if requested_status and requested_status not in ("Pendente", "Ativo", "Encerrado", "Cancelado"):
            flash("Selecione um status válido para o contrato.", "warning")
            return redirect(url_for("create_contract"))
        if template_type not in CONTRACT_TEMPLATES or not title:
            flash("Selecione um modelo válido e informe o título.", "warning")
            return redirect(url_for("create_contract"))

        client_name = clean_text(request.form.get("client_name"), 180) or tenant.name
        client_document = cnpj_digits(request.form.get("client_document")) or clean_text(request.form.get("client_document"), 30)
        client_email = normalize_email(request.form.get("client_email")) or None
        profile = get_master_vertika_profile()
        provider_name = clean_text(request.form.get("provider_name"), 180) or profile.get("legal_name") or profile.get("brand_name")
        provider_document = (
            clean_text(request.form.get("provider_document"), 30)
            or cnpj_digits(os.getenv("VERTIKA_CNPJ", ""))
            or cnpj_digits(profile.get("cnpj", ""))
        )
        provider_address = (
            clean_text(request.form.get("provider_address"), 300)
            or clean_text(os.getenv("VERTIKA_ADDRESS", ""), 300)
            or clean_text(profile.get("address", ""), 300)
        )
        partner_name = clean_text(request.form.get("partner_name"), 180)
        partner_document = clean_text(request.form.get("partner_document"), 30)
        partner_address = clean_text(request.form.get("partner_address"), 300)
        if not client_name:
            flash("Informe a razão social ou nome da empresa contratante.", "warning")
            return redirect(url_for("create_contract"))
        if not client_document or not provider_document:
            flash("Preencha o CNPJ/CPF da empresa contratante e da pessoa jurídica que assinará pela Vértika antes de gerar o link.", "warning")
            return redirect(url_for("create_contract"))
        if partner_name and not partner_document:
            flash("Se incluir uma segunda empresa signatária, informe também o CNPJ/CPF dela.", "warning")
            return redirect(url_for("create_contract"))

        amount = money_value(request.form.get("amount"))
        start_date = parse_date(request.form.get("start_date"))
        end_date = parse_date(request.form.get("end_date"))
        if amount < 0 or (start_date and end_date and end_date < start_date):
            flash("Confira o valor e o período do contrato.", "warning")
            return redirect(url_for("create_contract"))

        values = {
            "provider_name": provider_name,
            "provider_document": provider_document,
            "provider_address": provider_address,
            "client_name": client_name,
            "client_document": client_document,
            "client_address": clean_text(request.form.get("client_address"), 300),
            "partner_name": partner_name,
            "partner_document": partner_document,
            "partner_address": partner_address,
        }
        body = clean_text(request.form.get("contract_body"), 30000)
        if not body:
            body = build_contract_body(template_type, values)
        raw_token = secrets.token_urlsafe(36)
        contract = Contract(
            company_id=tenant_id,
            title=title,
            status="Link gerado",
            amount=amount,
            start_date=start_date,
            end_date=end_date,
            notes=clean_text(request.form.get("notes"), 3000),
            template_type=template_type,
            client_name=client_name,
            client_document=client_document,
            client_email=client_email,
            client_phone=clean_text(request.form.get("client_phone"), 40),
            client_address=values["client_address"],
            provider_name=provider_name,
            provider_document=provider_document,
            provider_address=provider_address,
            partner_name=partner_name,
            partner_document=partner_document,
            partner_address=partner_address,
            contract_body=body,
            signature_token_hash=hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
            signature_expires_at=utc_now() + timedelta(days=14),
            sent_at=utc_now(),
            created_at=utc_now()
        )
        db.session.add(contract)
        audit("CONTRATO_CRIADO_E_LINK_GERADO", title, company_id=tenant_id, user_id=actor.id)
        db.session.commit()
        public_url = url_for("public_sign_contract", token=raw_token, _external=True)
        email_sent = False
        if client_email:
            email_sent = send_email(
                client_email,
                "Contrato para assinatura eletrônica — " + title,
                "Olá,\\n\\nO contrato está disponível para conferência e assinatura neste link (válido por 14 dias):\\n"
                + public_url
                + "\\n\\nSe tiver dúvidas sobre o documento, entre em contato com a empresa remetente."
            )
        if email_sent:
            contract.status = "Enviado"
            db.session.commit()
        share_text = "Olá! Segue o contrato para conferência e assinatura eletrônica: " + public_url
        whatsapp_url = "https://wa.me/?text=" + quote(share_text)
        mailto_url = (
            "mailto:" + quote(client_email)
            + "?subject=" + quote("Contrato para assinatura — " + title)
            + "&body=" + quote(share_text)
            if client_email else ""
        )
        email_link = (
            '<a class="btn btn-light" href="' + html.escape(mailto_url, quote=True) + '">Preparar e-mail</a>'
            if mailto_url else ""
        )
        share_content = """
        <div class="panel">
          <h3>Contrato criado — link de assinatura</h3>
          <p>O link abaixo é individual, válido por 14 dias e pode ser encaminhado ao signatário pelo WhatsApp, e-mail ou outro canal.</p>
          <input id="signature-link" readonly value="{link}">
          <button class="btn btn-primary" type="button" onclick="navigator.clipboard.writeText(document.getElementById('signature-link').value)">Copiar link</button>
          <a class="btn btn-light" href="{whatsapp}" target="_blank" rel="noopener">Enviar pelo WhatsApp</a>
          {email_link}
          {email_status}
          <p class="muted">O link só é exibido nesta tela por segurança. Se precisar compartilhar novamente, gere outro na página do contrato; o link anterior será invalidado.</p>
          <a class="btn btn-light" href="{detail}">Abrir contrato e acompanhar assinaturas</a>
        </div>
        """.format(
            link=html.escape(public_url, quote=True),
            whatsapp=html.escape(whatsapp_url, quote=True),
            email_link=email_link,
            email_status=(
                '<p class="flash success">E-mail enviado ao signatário.</p>'
                if email_sent else
                ('<p class="flash warning">E-mail não enviado automaticamente. Use o link para compartilhar.</p>')
            ),
            detail=url_for("contract_detail", contract_id=contract.id)
        )
        return page("Compartilhar contrato", share_content, actor)

    if actor.role == ROLE_MASTER:
        tenants = Company.query.filter_by(active=True).order_by(Company.name.asc()).all()
        company_field = '<label>Conta/empresa vinculada</label><select name="company_id" required>' + "".join(
            '<option value="{}">{}</option>'.format(c.id, html.escape(c.name))
            for c in tenants
        ) + '</select>'
    else:
        company_field = '<p class="muted">Empresa vinculada: ' + html.escape(current_company().name if current_company() else "-") + '</p>'

    template_options = "".join(
        '<option value="{}">{}</option>'.format(key, html.escape(value["label"]))
        for key, value in CONTRACT_TEMPLATES.items()
    )
    content = """
    <script>
    async function lookupContractClientCnpj() {
      const value = document.getElementById("contract-client-cnpj").value;
      const feedback = document.getElementById("contract-cnpj-feedback");
      feedback.textContent = "Consultando CNPJ...";
      try {
        const response = await fetch("/api/cnpj/" + encodeURIComponent(value), {credentials:"same-origin"});
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Não foi possível consultar.");
        document.getElementById("contract-client-name").value = data.name || "";
        document.getElementById("contract-client-address").value = data.address || "";
        document.getElementById("contract-client-email").value = data.email || "";
        document.getElementById("contract-client-phone").value = data.phone || "";
        feedback.textContent = "Dados retornados por " + data.source + ". Confira antes de usar no contrato.";
      } catch (error) {
        feedback.textContent = error.message;
      }
    }
    </script>
    <div class="panel">
      <p>Os modelos são minutas editáveis. Campos entre colchetes precisam ser preenchidos. Não foram presumidos CNPJ, valores, comissões, multas, foro ou exclusividade.</p>
      <form method="post">
        {csrf}
        {company_field}
        <label>Tipo de contrato *</label><select name="template_type">{template_options}</select>
        <label>Título do contrato *</label><input name="title" maxlength="180" required>
        <h3>Empresa contratante / cliente</h3>
        <label>Razão social ou nome *</label><input id="contract-client-name" name="client_name" maxlength="180" required>
        <label>CNPJ/CPF</label>
        <div class="grid"><div><input id="contract-client-cnpj" name="client_document" maxlength="30" placeholder="CNPJ com 14 posições"></div><div><button class="btn btn-light" type="button" onclick="lookupContractClientCnpj()">Consultar CNPJ</button></div></div>
        <div id="contract-cnpj-feedback" class="muted" aria-live="polite"></div>
        <label>Endereço</label><input id="contract-client-address" name="client_address" maxlength="300">
        <div class="grid"><div><label>E-mail para envio</label><input id="contract-client-email" type="email" name="client_email"></div><div><label>Telefone / WhatsApp</label><input id="contract-client-phone" name="client_phone" maxlength="40"></div></div>
        <h3>Contratada — Vértika</h3>
        <label>Razão social / titular que assina pela Vértika *</label><input name="provider_name" value="Vértika Inteligência & Tecnologia" maxlength="180">
        <label>CNPJ/CPF da pessoa jurídica signatária *</label><input name="provider_document" maxlength="30" required>
        <label>Endereço cadastral</label><input name="provider_address" maxlength="300">
        <h3>Segunda empresa signatária (opcional)</h3>
        <p class="muted">Use somente se a segunda empresa for efetivamente parte do contrato. Nome comercial isolado não substitui razão social e CNPJ.</p>
        <label>Razão social / nome</label><input name="partner_name" maxlength="180">
        <label>CNPJ/CPF</label><input name="partner_document" maxlength="30">
        <label>Endereço</label><input name="partner_address" maxlength="300">
        <div class="grid"><div><label>Valor (R$), se aplicável</label><input name="amount" placeholder="Deixe 0 se não definido"></div><div><label>Início</label><input type="date" name="start_date"></div><div><label>Fim</label><input type="date" name="end_date"></div></div>
        <label>Cláusulas e conteúdo integral — revise e edite antes de salvar</label>
        <textarea id="contract-body" name="contract_body" rows="24" maxlength="30000">{default_body}</textarea>
        <script>
        async function loadContractTemplate() {
          const kind = document.querySelector('[name="template_type"]').value;
          const field = document.getElementById("contract-body");
          try {
            const response = await fetch("/api/contratos/modelos/" + encodeURIComponent(kind), {credentials:"same-origin"});
            const data = await response.json();
            if (response.ok) field.value = data.body;
          } catch (error) { /* Mantém o modelo já carregado se a rede falhar. */ }
        }
        document.querySelector('[name="template_type"]').addEventListener("change", loadContractTemplate);
        </script>
        <label>Observações internas</label><textarea name="notes" maxlength="3000"></textarea>
        <button class="btn btn-primary" type="submit">Salvar contrato e gerar link de assinatura</button>
      </form>
    </div>
    """.replace("{csrf}", csrf_field()).replace(
        "{company_field}", company_field
    ).replace("{template_options}", template_options).replace(
        "{default_body}", html.escape(build_contract_body(
            "technology_services",
            {"provider_name": "Vértika Inteligência & Tecnologia"}
        ))
    )
    content = content.replace(
        'name="provider_document" maxlength="30" required',
        'name="provider_document" maxlength="30" required value="'
        + html.escape(cnpj_digits(os.getenv("VERTIKA_CNPJ", "")), quote=True)
        + '"'
    ).replace(
        'name="provider_address" maxlength="300"',
        'name="provider_address" maxlength="300" value="'
        + html.escape(clean_text(os.getenv("VERTIKA_ADDRESS", ""), 300), quote=True)
        + '"'
    )
    profile = get_master_vertika_profile()
    content = content.replace(
        'value="Vértika Inteligência & Tecnologia"',
        'value="' + html.escape(profile.get("legal_name", ""), quote=True) + '"'
    )
    content = content.replace(
        '<input name="provider_document" maxlength="30" required>',
        '<input name="provider_document" maxlength="30" required value="' +
        html.escape(profile.get("cnpj", ""), quote=True) + '">'
    )
    content = content.replace(
        '<input name="provider_address" maxlength="300">',
        '<input name="provider_address" maxlength="300" value="' +
        html.escape(profile.get("address", ""), quote=True) + '">'
    )
    return page("Novo contrato", content, actor)


@app.route("/contratos/<int:contract_id>")
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def contract_detail(contract_id):
    contract = contract_access_or_404(contract_id)
    public_url = None
    if contract.signature_token_hash and contract.signature_expires_at and contract.signature_expires_at > utc_now() and not contract.client_signed_at:
        # O token puro não é armazenado; para compartilhar novamente, gere outro token.
        public_url = None
    content = contract_detail_content(contract, public_url)
    if current_user().role == ROLE_MASTER and not contract.client_signed_at:
        content += """
        <div class="panel">
          <h3>Gerar novo link de assinatura</h3>
          <p class="muted">Gera um novo link seguro e invalida o anterior. Compartilhe somente com o signatário.</p>
          <form method="post" action="{url}">
            {csrf}
            <button class="btn btn-primary" type="submit">Gerar link para WhatsApp / e-mail</button>
          </form>
        </div>
        """.format(url=url_for("renew_contract_link", contract_id=contract.id), csrf=csrf_field())
    return page("Contrato — " + contract.title, content, current_user())


@app.route("/contratos/<int:contract_id>/imprimir")
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def print_contract(contract_id):
    contract = contract_access_or_404(contract_id)
    body = html.escape(contract.contract_body or "").replace("\n", "<br>")
    return render_template_string("""
    <!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>{{ title }}</title><style>body{font-family:Arial,sans-serif;max-width:850px;margin:35px auto;padding:20px;line-height:1.65;color:#17263a}h1{font-size:22px}.actions{margin-bottom:25px}@media print{.actions{display:none}}</style></head>
    <body><div class="actions"><button onclick="window.print()">Imprimir / salvar em PDF</button></div><h1>{{ title }}</h1><div>{{ body|safe }}</div><hr><p>Vértika Lead Hunter — documento gerado eletronicamente. Consulte os registros de assinatura na plataforma.</p></body></html>
    """, title=contract.title, body=body)


@app.route("/contratos/<int:contract_id>/link", methods=["POST"])
@login_required
@roles_required(ROLE_MASTER)
def renew_contract_link(contract_id):
    contract = contract_access_or_404(contract_id)
    if contract.client_signed_at:
        flash("O cliente já assinou este contrato. Não é necessário gerar novo link.", "warning")
        return redirect(url_for("contract_detail", contract_id=contract.id))
    raw_token = secrets.token_urlsafe(36)
    contract.signature_token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    contract.signature_expires_at = utc_now() + timedelta(days=14)
    contract.sent_at = utc_now()
    contract.status = "Enviado"
    audit("LINK_ASSINATURA_GERADO", "Novo link de assinatura criado.", company_id=contract.company_id, user_id=current_user().id)
    db.session.commit()
    public_url = url_for("public_sign_contract", token=raw_token, _external=True)
    email_sent = False
    if contract.client_email:
        email_sent = send_email(
            contract.client_email,
            "Contrato para assinatura eletrônica — " + contract.title,
            "Olá,\\n\\nAssine o documento pelo link seguro (válido por 14 dias):\\n" + public_url
        )
    if email_sent:
        contract.status = "Enviado"
        db.session.commit()
    message = "Contrato para assinatura: " + public_url
    whatsapp_url = "https://wa.me/?text=" + quote(message)
    content = """
    <div class="panel">
      <h3>Link de assinatura gerado</h3>
      <p>Este link é individual, válido por 14 dias e deve ser enviado somente ao signatário.</p>
      <input id="signature-link" readonly value="{link}">
      <button class="btn btn-primary" type="button" onclick="navigator.clipboard.writeText(document.getElementById('signature-link').value)">Copiar link</button>
      <a class="btn btn-light" target="_blank" rel="noopener" href="{whatsapp}">Enviar pelo WhatsApp</a>
      <p>{email_status}</p>
      <a href="{detail}">Voltar ao contrato</a>
    </div>
    """.format(
        link=html.escape(public_url, quote=True),
        whatsapp=html.escape(whatsapp_url, quote=True),
        email_status="E-mail enviado." if email_sent else "E-mail não enviado automaticamente; use o link para compartilhar.",
        detail=url_for("contract_detail", contract_id=contract.id)
    )
    return page("Compartilhar contrato", content, current_user())


@app.route("/assinar/<token>", methods=["GET", "POST"])
def public_sign_contract(token):
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    contract = Contract.query.filter_by(signature_token_hash=token_hash).first()
    if not contract or contract.status == "Cancelado" or not contract.signature_expires_at or contract.signature_expires_at <= utc_now():
        return render_template_string(
            "<h2>Link inválido ou expirado</h2><p>Solicite à empresa remetente um novo link de assinatura.</p>"
        ), 404
    if request.method == "POST":
        signer = clean_text(request.form.get("signer_name"), 180)
        if not signer or request.form.get("accept") != "yes":
            flash("Informe seu nome completo e confirme a leitura do documento.", "warning")
        elif contract.client_signed_at:
            flash("Este documento já foi assinado por este signatário.", "warning")
        else:
            signed_at = utc_now()
            signature_payload = "\\n".join([
                str(contract.id), contract.title, contract.contract_body or "",
                contract.client_name or "", signer, signed_at.isoformat(),
                clean_text(request.remote_addr, 100),
                clean_text(request.headers.get("User-Agent"), 500)
            ])
            contract.client_signer_name = signer
            contract.client_signed_at = signed_at
            contract.client_signature_hash = hashlib.sha256(signature_payload.encode("utf-8")).hexdigest()
            contract.client_signature_ip = clean_text(request.remote_addr, 100)
            contract.client_signature_user_agent = clean_text(request.headers.get("User-Agent"), 500)
            contract.status = "Aguardando assinatura Vértika"
            audit("CONTRATO_ASSINADO_CLIENTE", "Assinatura eletrônica declarada por " + signer, company_id=contract.company_id)
            db.session.commit()
            return render_template_string(
                "<h2>Assinatura registrada</h2><p>Obrigado. A empresa remetente poderá concluir a assinatura da outra parte e disponibilizar o documento final.</p>"
            )
    return render_template_string("""
    <!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Assinatura — Vértika</title>
    <style>body{font-family:Arial,sans-serif;background:#f3f6fb;color:#17263a;margin:0;padding:20px}.card{max-width:850px;margin:20px auto;background:#fff;border-radius:14px;padding:24px;box-shadow:0 8px 28px #07142618}textarea,input{width:100%;padding:12px;border:1px solid #dce3ed;border-radius:8px;box-sizing:border-box}button{background:#126fc2;color:#fff;padding:12px 18px;border:0;border-radius:8px;font-weight:bold}</style></head><body><div class="card">
    <h2>VÉRTIKA — LEAD HUNTER</h2><p>Documento para {{ client }}</p><h3>{{ title }}</h3><div style="white-space:pre-wrap;line-height:1.6">{{ body }}</div>
    {% if signed %}<p>Este documento já recebeu sua assinatura.</p>{% else %}
    <form method="post"><input type="hidden" name="_csrf_token" value="{{ csrf }}">
    <label>Nome completo do signatário</label><input name="signer_name" maxlength="180" required>
    <p><label><input type="checkbox" name="accept" value="yes" required style="width:auto"> Declaro que li o documento e concordo com seu conteúdo, assinando eletronicamente.</label></p>
    <button type="submit">Assinar eletronicamente</button></form>
    {% endif %}
    <p style="font-size:12px;color:#718096">O registro inclui nome declarado, data/hora, IP, navegador e hash do documento. Para operações que exijam assinatura qualificada ou verificação reforçada, utilize certificado ou provedor especializado.</p>
    </div></body></html>
    """, client=contract.client_name, title=contract.title, body=contract.contract_body or "", signed=bool(contract.client_signed_at), csrf=csrf_token())


@app.route("/contratos/<int:contract_id>/assinar-cliente", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN)
def sign_contract_client_internal(contract_id):
    contract = contract_access_or_404(contract_id)
    actor = current_user()
    if contract.company_id != actor.company_id:
        abort(403)
    if contract.client_signed_at:
        flash("A empresa cliente já assinou este contrato.", "warning")
        return redirect(url_for("contract_detail", contract_id=contract.id))
    signer = clean_text(request.form.get("signer_name"), 180)
    if not signer or request.form.get("accept") != "yes":
        flash("Informe o nome e confirme a leitura.", "warning")
        return redirect(url_for("contract_detail", contract_id=contract.id))
    signed_at = utc_now()
    payload = "\n".join([
        str(contract.id), contract.title, contract.contract_body or "",
        contract.client_name or "", signer, signed_at.isoformat(),
        clean_text(request.remote_addr, 100),
        clean_text(request.headers.get("User-Agent"), 500)
    ])
    contract.client_signer_name = signer
    contract.client_signed_at = signed_at
    contract.client_signature_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    contract.client_signature_ip = clean_text(request.remote_addr, 100)
    contract.client_signature_user_agent = clean_text(request.headers.get("User-Agent"), 500)
    contract.status = "Aguardando assinatura Vértika"
    audit("CONTRATO_ASSINADO_CLIENTE_INTERNO", "Assinatura eletrônica declarada por " + signer, company_id=contract.company_id, user_id=actor.id)
    db.session.commit()
    flash("Assinatura da empresa registrada.", "success")
    return redirect(url_for("contract_detail", contract_id=contract.id))


@app.route("/contratos/<int:contract_id>/assinar-interno", methods=["POST"])
@login_required
@roles_required(ROLE_MASTER)
def sign_contract_provider(contract_id):
    contract = contract_access_or_404(contract_id)
    if not contract.client_signed_at:
        flash("A assinatura da empresa cliente precisa ser registrada primeiro.", "warning")
        return redirect(url_for("contract_detail", contract_id=contract.id))
    if contract.provider_signed_at:
        flash("A Vértika já assinou este contrato.", "warning")
        return redirect(url_for("contract_detail", contract_id=contract.id))
    signer = clean_text(request.form.get("signer_name"), 180)
    if not signer or request.form.get("accept") != "yes":
        flash("Informe o nome e confirme a leitura.", "warning")
        return redirect(url_for("contract_detail", contract_id=contract.id))
    signed_at = utc_now()
    payload = "\\n".join([
        str(contract.id), contract.title, contract.contract_body or "",
        contract.client_signature_hash or "", signer, signed_at.isoformat(),
        clean_text(request.remote_addr, 100),
        clean_text(request.headers.get("User-Agent"), 500)
    ])
    contract.provider_signer_name = signer
    contract.provider_signed_at = signed_at
    contract.provider_signature_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    contract.provider_signature_ip = clean_text(request.remote_addr, 100)
    contract.provider_signature_user_agent = clean_text(request.headers.get("User-Agent"), 500)
    contract.status = "Assinado"
    audit("CONTRATO_ASSINADO_VERTIKA", "Assinatura eletrônica declarada por " + signer, company_id=contract.company_id, user_id=current_user().id)
    db.session.commit()
    flash("As duas assinaturas foram registradas. Consulte a impressão do documento e o histórico de evidências.", "success")
    return redirect(url_for("contract_detail", contract_id=contract.id))



# ============================================================
# PLANOS COMERCIAIS E PAGAMENTO ONLINE
# ============================================================

DEFAULT_PRICING_PLANS = [
    {
        "code": "basico",
        "name": "Básico",
        "description": "Para empresas pequenas que querem organizar a captação e o atendimento.",
        "monthly_price": 197.00,
        "included_leads": 20,
        "extra_lead_price": 12.00,
        "lead_price_rules": {"Contato captado com consentimento": 12.00, "Lead qualificado — serviços locais": 35.00, "Lead qualificado — financeiro/crédito": 45.00, "Lead qualificado — B2B/tecnologia": 60.00},
        "max_users": 2,
        "max_campaigns": 1,
        "sort_order": 1,
        "features": [
            "Até 20 leads distribuídos por mês",
            "1 campanha ativa",
            "Até 2 usuários",
            "Funil de atendimento e histórico",
            "Formulário público de captação",
            "Relatórios essenciais",
            "Suporte pela Central"
        ]
    },
    {
        "code": "intermediario",
        "name": "Intermediário",
        "description": "Para equipes em crescimento que precisam de mais campanhas e acompanhamento.",
        "monthly_price": 397.00,
        "included_leads": 60,
        "extra_lead_price": 9.00,
        "lead_price_rules": {"Contato captado com consentimento": 10.00, "Lead qualificado — serviços locais": 32.00, "Lead qualificado — financeiro/crédito": 40.00, "Lead qualificado — B2B/tecnologia": 55.00},
        "max_users": 5,
        "max_campaigns": 3,
        "sort_order": 2,
        "features": [
            "Até 60 leads distribuídos por mês",
            "Até 3 campanhas ativas",
            "Até 5 usuários",
            "Tudo do Básico",
            "Distribuição e acompanhamento de leads",
            "Relatórios de conversão e qualificação",
            "Integrações por webhook e importação CSV",
            "Suporte prioritário pela Central"
        ]
    },
    {
        "code": "avancado",
        "name": "Avançado",
        "description": "Para operações com vários segmentos, campanhas e equipe comercial.",
        "monthly_price": 797.00,
        "included_leads": 150,
        "extra_lead_price": 7.00,
        "lead_price_rules": {"Contato captado com consentimento": 8.00, "Lead qualificado — serviços locais": 28.00, "Lead qualificado — financeiro/crédito": 35.00, "Lead qualificado — B2B/tecnologia": 50.00},
        "max_users": 15,
        "max_campaigns": 10,
        "sort_order": 3,
        "features": [
            "Até 150 leads distribuídos por mês",
            "Até 10 campanhas ativas",
            "Até 15 usuários",
            "Tudo do Intermediário",
            "Visão gerencial e relatórios avançados",
            "Múltiplos segmentos e campanhas",
            "Acompanhamento prioritário de implantação",
            "Suporte prioritário pela Central"
        ]
    }
]


def ensure_default_pricing_plans():
    for item in DEFAULT_PRICING_PLANS:
        plan = PricingPlan.query.filter_by(code=item["code"]).first()
        if not plan:
            plan = PricingPlan(
                code=item["code"],
                name=item["name"],
                description=item["description"],
                monthly_price=item["monthly_price"],
                included_leads=item["included_leads"],
                extra_lead_price=item["extra_lead_price"],
                lead_price_rules_json=json.dumps(item["lead_price_rules"], ensure_ascii=False),
                max_users=item["max_users"],
                max_campaigns=item["max_campaigns"],
                features_json=json.dumps(item["features"], ensure_ascii=False),
                active=True,
                sort_order=item["sort_order"]
            )
            db.session.add(plan)
    db.session.commit()


def plan_lead_prices(plan):
    try:
        values = json.loads(plan.lead_price_rules_json or "{}")
        return values if isinstance(values, dict) else {}
    except (ValueError, TypeError):
        return {}


def company_active_plan(company):
    if not company:
        return None
    return PricingPlan.query.filter_by(
        name=company.plan_name,
        active=True
    ).first()


def plan_features(plan):
    try:
        values = json.loads(plan.features_json or "[]")
        return values if isinstance(values, list) else []
    except (ValueError, TypeError):
        return []


def asaas_request(path, payload=None, method="POST"):
    api_key = os.getenv("ASAAS_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Pagamento ainda não configurado: falta ASAAS_API_KEY.")
    base_url = os.getenv(
        "ASAAS_BASE_URL", "https://api-sandbox.asaas.com/v3"
    ).strip().rstrip("/")
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        base_url + path,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "access_token": api_key,
            "User-Agent": "VertikaLeadHunter/1.0"
        },
        method=method.upper()
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:1200]
        logger.error("Asaas HTTP %s: %s", exc.code, detail)
        raise RuntimeError("O provedor recusou a solicitação de pagamento. Revise os dados e a configuração.") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        logger.exception("Falha de comunicação com Asaas.")
        raise RuntimeError("Não foi possível conectar ao provedor de pagamento. Tente novamente.") from exc


@app.route("/planos")
@login_required
@roles_required(ROLE_MASTER, ROLE_ADMIN)
def pricing_plans():
    ensure_default_pricing_plans()
    actor = current_user()
    plans = PricingPlan.query.filter_by(active=True).order_by(PricingPlan.sort_order).all()
    company = current_company()
    current_plan = (company.plan_name or "") if company else ""
    cards = ""
    for plan in plans:
        features = "".join(
            "<li>" + html.escape(str(feature)) + "</li>"
            for feature in plan_features(plan)
        )
        lead_prices = "".join(
            "<tr><td>{}</td><td>{}</td></tr>".format(
                html.escape(str(label)), format_money(value)
            )
            for label, value in plan_lead_prices(plan).items()
        )
        is_current = bool(company and (current_plan or "").lower() == (plan.name or "").lower())
        button = (
            '<span class="badge">Plano atual</span>'
            if is_current else
            (
                '<form method="post" action="' + url_for("start_plan_checkout", plan_id=plan.id) + '">'
                + csrf_field()
                + '<label>Forma de pagamento</label><select name="payment_method" required>'
                + '<option value="PIX">PIX</option><option value="CREDIT_CARD">Cartão de crédito</option>'
                + '<option value="DEBIT_CARD">Cartão de débito (integração pendente)</option><option value="BOLETO">Boleto</option></select>'
                + '<button class="btn btn-primary" type="submit">Escolher este plano</button></form>'
                if actor.role == ROLE_ADMIN and company else
                '<span class="muted">A contratação é gerenciada pelo administrador da empresa.</span>'
            )
        )
        cards += """
        <div class="panel" style="min-width:240px;flex:1">
          <h2>{name}</h2><p>{description}</p>
          <div style="font-size:28px;font-weight:800">{price}<small>/mês</small></div>
          <p>Até {included} leads distribuídos/mês · {extra} por lead adicional captado</p>
          <ul>{features}</ul>
          <details><summary>Preços de leads por categoria</summary><table>{lead_prices}</table></details>
          {button}
        </div>
        """.format(
            name=html.escape(plan.name),
            description=html.escape(plan.description or ""),
            price=format_money(plan.monthly_price),
            included=plan.included_leads,
            extra=format_money(plan.extra_lead_price),
            features=features,
            lead_prices=lead_prices,
            button=button
        )
    current = ""
    if company:
        current = """
        <div class="panel">
          <b>Plano contratado:</b> {name} · {price}/mês
          <p>Limite configurado: {limit} leads por mês.</p>
        </div>
        """.format(
            name=html.escape(company.plan_name or "Não definido"),
            price=format_money(company.monthly_fee),
            limit=company.lead_limit or 0
        )
    orders = ""
    if company:
        recent = SubscriptionOrder.query.filter_by(company_id=company.id).order_by(
            SubscriptionOrder.created_at.desc()
        ).limit(8).all()
        if recent:
            orders = "<div class='panel'><h3>Histórico de pagamentos e upgrades</h3><table><tr><th>Data</th><th>Valor</th><th>Status</th><th>Checkout</th></tr>"
            for order in recent:
                link = (
                    '<a href="' + html.escape(order.checkout_url, quote=True) + '" target="_blank" rel="noopener">Abrir</a>'
                    if order.checkout_url and order.status == "PENDING" else "-"
                )
                orders += "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                    format_local_datetime(order.created_at),
                    format_money(order.amount),
                    html.escape(order.status),
                    link
                )
            orders += "</table></div>"
    content = """
    <div class="panel">
      <h2>Planos Vértika Lead Hunter</h2>
      <p>Escolha o plano adequado ao volume da sua operação. Escolha PIX, cartão de crédito, cartão de débito ou boleto. O pagamento é concluído no ambiente seguro do Asaas.</p>
      <p><b>Importante:</b> os limites indicam a quantidade mensal de leads que podem ser distribuídos pela ferramenta; não representam promessa de procura, vendas ou contatos qualificados. Verba de anúncios e serviços de mídia não estão incluídos. Os preços por categoria são a tabela comercial de referência; nesta versão, o checkout automático cobre a mensalidade/upgrade do plano, não a compra avulsa de leads extras.</p>
    </div>
    {current}
    <div style="display:flex;gap:16px;flex-wrap:wrap">{cards}</div>
    {orders}
    <div class="panel"><b>Precisa de ajuda?</b><p>Fale com a Central Vértika pelo WhatsApp <a href="https://wa.me/5511948944355" target="_blank" rel="noopener">11 94894-4355</a> ou pelo e-mail vertikainteligenciaetecnologia@gmail.com.</p></div>
    """.format(current=current, cards=cards, orders=orders)
    return page("Planos e upgrade", content, actor)


@app.route("/admin/planos", methods=["GET", "POST"])
@login_required
@roles_required(ROLE_MASTER)
def manage_pricing_plans():
    ensure_default_pricing_plans()
    if request.method == "POST":
        plan_id = safe_int(request.form.get("plan_id"))
        plan = db.session.get(PricingPlan, plan_id) if plan_id else None
        if not plan:
            abort(404)
        name = clean_text(request.form.get("name"), 100)
        price = money_value(request.form.get("monthly_price"))
        included = safe_int(request.form.get("included_leads"))
        extra = money_value(request.form.get("extra_lead_price"))
        users = safe_int(request.form.get("max_users"))
        campaigns = safe_int(request.form.get("max_campaigns"))
        features = [
            clean_text(line, 180)
            for line in request.form.get("features", "").splitlines()
            if clean_text(line, 180)
        ][:20]
        lead_prices = {}
        for line in request.form.get("lead_prices", "").splitlines():
            if "|" not in line:
                continue
            label, raw_price = line.split("|", 1)
            label = clean_text(label, 120)
            price_value = money_value(raw_price)
            if label and price_value >= 0:
                lead_prices[label] = price_value
        if not name or price <= 0 or included is None or included < 0 or extra < 0 or users is None or users < 1 or campaigns is None or campaigns < 1:
            flash("Revise nome, preço e limites do plano.", "warning")
            return redirect(url_for("manage_pricing_plans"))
        plan.name = name
        plan.description = clean_text(request.form.get("description"), 500)
        plan.monthly_price = price
        plan.included_leads = included
        plan.extra_lead_price = extra
        plan.lead_price_rules_json = json.dumps(lead_prices, ensure_ascii=False)
        plan.max_users = users
        plan.max_campaigns = campaigns
        plan.features_json = json.dumps(features, ensure_ascii=False)
        plan.active = request.form.get("active") == "yes"
        audit("PLANO_COMERCIAL_ATUALIZADO", plan.name, user_id=current_user().id)
        db.session.commit()
        flash("Plano atualizado. O novo preço vale para novas contratações; pedidos já criados preservam o valor registrado.", "success")
        return redirect(url_for("manage_pricing_plans"))

    records = PricingPlan.query.order_by(PricingPlan.sort_order).all()
    forms = ""
    for plan in records:
        forms += """
        <div class="panel">
          <h3>{name}</h3>
          <form method="post">{csrf}<input type="hidden" name="plan_id" value="{id}">
            <label>Nome</label><input name="name" value="{name}" required>
            <label>Descrição</label><input name="description" value="{description}">
            <label>Mensalidade (R$)</label><input name="monthly_price" value="{price}" required>
            <label>Leads incluídos por mês</label><input type="number" min="0" name="included_leads" value="{included}">
            <label>Preço por lead adicional (R$)</label><input name="extra_lead_price" value="{extra}">
            <label>Máximo de usuários</label><input type="number" min="1" name="max_users" value="{users}">
            <label>Máximo de campanhas</label><input type="number" min="1" name="max_campaigns" value="{campaigns}">
            <label>Recursos (um por linha)</label><textarea name="features" rows="6">{features}</textarea>
            <label>Preços de leads por categoria (uma linha por item: categoria | valor)</label><textarea name="lead_prices" rows="5">{lead_prices}</textarea>
            <label>Status</label><select name="active"><option value="yes" {yes}>Publicado</option><option value="no" {no}>Oculto</option></select>
            <button class="btn btn-primary" type="submit">Salvar alterações</button>
          </form>
        </div>
        """.format(
            id=plan.id, name=html.escape(plan.name, quote=True),
            description=html.escape(plan.description or "", quote=True),
            price=str(plan.monthly_price).replace(".", ","),
            included=plan.included_leads,
            extra=str(plan.extra_lead_price).replace(".", ","),
            users=plan.max_users, campaigns=plan.max_campaigns,
            features=html.escape("\n".join(plan_features(plan))),
            lead_prices=html.escape("\n".join(
                "{} | {}".format(label, str(value).replace(".", ","))
                for label, value in plan_lead_prices(plan).items()
            )),
            yes="selected" if plan.active else "",
            no="selected" if not plan.active else "",
            csrf=csrf_field()
        )
    order_rows = ""
    for order in SubscriptionOrder.query.order_by(
        SubscriptionOrder.created_at.desc()
    ).limit(50).all():
        company = db.session.get(Company, order.company_id)
        plan = db.session.get(PricingPlan, order.plan_id)
        order_rows += "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            html.escape(company.trade_name or company.name if company else "Empresa"),
            html.escape(plan.name if plan else "Plano"),
            format_money(order.amount),
            html.escape(order.status),
            format_local_datetime(order.created_at)
        )
    content = forms + """
    <div class="panel">
      <h3>Pedidos de upgrade e pagamentos</h3>
      <div class="table-wrap"><table>
        <thead><tr><th>Empresa</th><th>Plano</th><th>Valor</th><th>Status</th><th>Data</th></tr></thead>
        <tbody>{rows}</tbody>
      </table></div>
    </div>
    """.format(rows=order_rows or "<tr><td colspan='5'>Nenhum pagamento registrado.</td></tr>")
    return page("Editar planos comerciais", content)


@app.route("/planos/<int:plan_id>/checkout", methods=["POST"])
@login_required
@roles_required(ROLE_ADMIN)
def start_plan_checkout(plan_id):
    ensure_default_pricing_plans()
    actor = current_user()
    company = current_company()
    plan = db.session.get(PricingPlan, plan_id)
    if not company or not plan or not plan.active:
        abort(404)
    if not company.email or not company.document or not valid_cnpj(company.document):
        flash("Complete o CNPJ válido e o e-mail da empresa no cadastro antes de contratar online.", "warning")
        return redirect(url_for("pricing_plans"))
    if (company.plan_name or "").lower() == (plan.name or "").lower():
        flash("Esta empresa já está neste plano.", "info")
        return redirect(url_for("pricing_plans"))
    selected_method = clean_text(request.form.get("payment_method"), 24).upper()
    allowed_methods = {"PIX", "CREDIT_CARD", "DEBIT_CARD", "BOLETO"}
    if selected_method not in allowed_methods:
        flash("Selecione uma forma de pagamento válida.", "warning")
        return redirect(url_for("pricing_plans"))
    if selected_method == "DEBIT_CARD":
        flash("Cartão de débito ainda depende de integração com um provedor compatível. O link recorrente Asaas aceita PIX, crédito e boleto.", "warning")
        return redirect(url_for("pricing_plans"))
    external_reference = "VH-{}-{}".format(company.id, secrets.token_hex(12))
    order = SubscriptionOrder(
        company_id=company.id,
        plan_id=plan.id,
        external_reference=external_reference,
        payment_method=selected_method,
        amount=plan.monthly_price,
        status="CREATING"
    )
    db.session.add(order)
    db.session.commit()
    billing_type = {
        "PIX": "PIX",
        "CREDIT_CARD": "CREDIT_CARD",
        "BOLETO": "BOLETO"
    }[selected_method]
    payload = {
        "billingType": billing_type,
        "chargeType": "RECURRENT",
        "name": "Plano " + plan.name + " — Vértika Lead Hunter",
        "description": plan.description or "Assinatura mensal da plataforma",
        "value": float(plan.monthly_price),
        "subscriptionCycle": "MONTHLY",
        "notificationEnabled": True,
        "externalReference": external_reference,
        "limit": 1
    }
    success_url = clean_text(os.getenv("ASAAS_SUCCESS_URL"), 500)
    if success_url:
        payload["callback"] = {
            "successUrl": success_url,
            "autoRedirect": False
        }
    if billing_type == "BOLETO":
        payload["dueDateLimitDays"] = 10
    try:
        result = asaas_request("/paymentLinks", payload)
        checkout_id = clean_text(result.get("id"), 100)
        checkout_url = clean_text(result.get("url"), 500)
        if not checkout_id or not checkout_url:
            raise RuntimeError("O Asaas não retornou o identificador e o link de pagamento.")
        order.checkout_id = checkout_id
        order.checkout_url = checkout_url
        order.status = "PENDING"
        db.session.commit()
        audit("CHECKOUT_PLANO_CRIADO", plan.name, company_id=company.id, user_id=actor.id)
        db.session.commit()
        return redirect(order.checkout_url)
    except Exception as exc:
        db.session.rollback()
        order = db.session.get(SubscriptionOrder, order.id)
        if order:
            order.status = "ERROR"
            db.session.commit()
        logger.exception("Não foi possível criar checkout do plano.")
        flash(str(exc) if isinstance(exc, RuntimeError) else "Não foi possível criar o checkout. Tente novamente.", "warning")
        return redirect(url_for("pricing_plans"))


@app.route("/admin/integracoes/asaas/ativar-webhook", methods=["GET"])
@login_required
@roles_required(ROLE_MASTER)
def activate_asaas_webhook():
    """Provisiona o webhook no Asaas Sandbox sem exigir acesso ao menu do provedor."""
    webhook_url = request.url_root.rstrip("/") + url_for("asaas_billing_webhook")
    actor = current_user()
    webhook_email = clean_text(
        os.getenv("ASAAS_WEBHOOK_EMAIL") or (actor.email if actor else ""),
        180
    )
    if not webhook_email:
        flash("Configure um e-mail para alertas do Asaas antes de ativar o webhook.", "warning")
        return redirect(url_for("pricing_plans"))

    try:
        existing = asaas_request("/webhooks", None, method="GET")
        records = existing.get("data", []) if isinstance(existing, dict) else []
        match = next(
            (item for item in records if clean_text(item.get("url"), 500) == webhook_url),
            None
        )
        if match:
            if match.get("enabled"):
                flash("Webhook do Asaas já está cadastrado e ativo no ambiente de testes.", "success")
            else:
                flash("Já existe um webhook para este endereço, mas está desativado. Não criei outro para evitar duplicidade.", "warning")
            return redirect(url_for("pricing_plans"))

        auth_token = os.getenv("ASAAS_WEBHOOK_TOKEN", "").strip()
        if len(auth_token) < 32:
            raise RuntimeError("Token de segurança do webhook não está configurado corretamente.")
        result = asaas_request("/webhooks", {
            "name": "Vértika Lead Hunter - pagamentos",
            "url": webhook_url,
            "email": webhook_email,
            "enabled": True,
            "interrupted": False,
            "apiVersion": 3,
            "authToken": auth_token,
            "sendType": "SEQUENTIALLY",
            "events": [
                "CHECKOUT_PAID",
                "CHECKOUT_CANCELED",
                "CHECKOUT_EXPIRED",
                "PAYMENT_CONFIRMED",
                "PAYMENT_RECEIVED"
            ]
        })
        webhook_id = clean_text(result.get("id"), 100) if isinstance(result, dict) else ""
        if not webhook_id:
            raise RuntimeError("O Asaas não confirmou a criação do webhook.")
        audit("ASAAS_WEBHOOK_CRIADO", "Webhook de pagamentos ativado no Sandbox.", user_id=actor.id)
        db.session.commit()
        flash("Integração de notificações do Asaas ativada no ambiente de testes.", "success")
    except Exception as exc:
        logger.exception("Falha ao provisionar webhook Asaas.")
        flash(str(exc) if isinstance(exc, RuntimeError) else "Não foi possível ativar a notificação do Asaas. Verifique a configuração do Sandbox.", "warning")
    return redirect(url_for("pricing_plans"))


@app.route("/webhooks/asaas", methods=["POST"])
def asaas_billing_webhook():
    expected = os.getenv("ASAAS_WEBHOOK_TOKEN", "").strip()
    received = request.headers.get("asaas-access-token", "").strip()
    if not expected or not received or not secrets.compare_digest(expected, received):
        abort(401)
    payload = request.get_json(silent=True) or {}
    event_id = clean_text(payload.get("id"), 120)
    event_type = clean_text(payload.get("event"), 100)
    if not event_id:
        return jsonify({"ok": False, "error": "missing_event_id"}), 400
    if BillingWebhookEvent.query.filter_by(provider_event_id=event_id).first():
        return jsonify({"ok": True, "duplicate": True})
    checkout = payload.get("checkout") or payload.get("payment") or {}
    external_reference = clean_text(
        checkout.get("externalReference") or payload.get("externalReference"), 120
    )
    payment_link_id = clean_text(
        checkout.get("paymentLink") or payload.get("paymentLink") or payload.get("checkoutId"), 100
    )
    checkout_id = clean_text(payment_link_id or checkout.get("id"), 100)
    order = None
    if external_reference:
        order = SubscriptionOrder.query.filter_by(external_reference=external_reference).first()
    if not order and payment_link_id:
        order = SubscriptionOrder.query.filter_by(checkout_id=payment_link_id).first()
    if not order and checkout_id:
        order = SubscriptionOrder.query.filter_by(checkout_id=checkout_id).first()
    db.session.add(BillingWebhookEvent(
        provider_event_id=event_id,
        event_type=event_type,
        payload_hash=hashlib.sha256(request.get_data() or b"").hexdigest()
    ))
    if order and event_type in ("CHECKOUT_PAID", "PAYMENT_CONFIRMED", "PAYMENT_RECEIVED") and order.status != "PAID":
        plan = db.session.get(PricingPlan, order.plan_id)
        company = db.session.get(Company, order.company_id)
        if plan and company:
            order.status = "PAID"
            order.paid_at = utc_now()
            company.plan_name = plan.name
            company.monthly_fee = plan.monthly_price
            company.lead_limit = plan.included_leads
            audit(
                "UPGRADE_PAGO_CONFIRMADO",
                plan.name + " — " + format_money(plan.monthly_price),
                company_id=company.id
            )
    elif order and event_type in ("CHECKOUT_CANCELED", "CHECKOUT_EXPIRED"):
        order.status = event_type
    db.session.commit()
    return jsonify({"ok": True})


# Reaproveita os endereços já usados no menu e em testes, substituindo
# somente a implementação das duas telas antigas de contratos.
app.view_functions["contracts"] = roles_required(ROLE_MASTER, ROLE_ADMIN)(contracts_v2)
app.view_functions["create_contract"] = roles_required(ROLE_MASTER)(create_contract_v2)


# Captação automática segmentada por nicho (somente Master).
from lead_automation import register_lead_automation
register_lead_automation(
    app, db, Campaign, Lead, current_user, page, roles_required,
    ROLE_MASTER, clean_text, normalize_phone, utc_now, audit
)

from intent_capture import register_intent_capture
register_intent_capture(
    app, db, Campaign, Lead, current_user, page, roles_required,
    ROLE_MASTER, clean_text, normalize_phone, normalize_email, utc_now,
    audit, csrf_field, distribute_one_lead
)

from meta_lead_ads import register_meta_lead_ads
register_meta_lead_ads(
    app, db, Campaign, Lead, clean_text, normalize_phone, normalize_email,
    utc_now, audit, current_user, roles_required, ROLE_MASTER, page, csrf_field,
    distribute_one_lead
)

from vertika_profile import register_vertika_profile
get_master_vertika_profile = register_vertika_profile(
    app, db, current_user, roles_required, ROLE_MASTER, page, csrf_field,
    audit, utc_now
)

# Captação de estabelecimentos por Google Places (dados públicos para triagem).
from lead_intelligence import register_capture_module
register_capture_module(
    app, db, User, Lead, ROLE_MASTER, login_required, roles_required,
    current_user, page, csrf_field, clean_text, normalize_phone,
    normalize_email, utc_now, audit, flash, redirect, url_for, request,
    html, logger
)

from messaging_center import register_messaging_center
MESSAGING_MODELS = register_messaging_center(
    app, db, Lead, User, MessageQueue, MessageContactPreference,
    current_user, current_company, roles_required,
    page, csrf_field, clean_text, utc_now, audit,
    ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR
)

from whatsapp_cloud import register_whatsapp_cloud
WHATSAPP_SEND_WELCOME = register_whatsapp_cloud(
    app, db, Lead, MessageQueue, MessageContactPreference,
    clean_text, normalize_phone, utc_now, logger
)

from meta_messaging import register_meta_messaging
register_meta_messaging(
    app, db, Lead, MessageQueue, clean_text, utc_now, logger
)

from team_operations import register_team_operations
TEAM_MODELS = register_team_operations(
    app, db, User, Lead, ContactLog, Company, current_user, current_company,
    roles_required, login_required, page, csrf_field, clean_text,
    normalize_phone, utc_now, audit, safe_int, parse_date, format_money,
    lead_status_badge, navigation_items, ROLE_MASTER, ROLE_ADMIN,
    ROLE_COLLABORATOR
)


def migrate_legacy_finance_campaign_labels():
    """Corrige rótulos antigos de campanhas financeiras sem alterar leads."""
    finance_terms = ("juros", "financiamento", "empréstimo", "emprestimo", "consignado", "crédito", "credito")
    changed = 0
    candidates = Campaign.query.filter_by(offer="Prospecção empresarial").all()
    for campaign in candidates:
        context = ((campaign.segment or "") + " " + (campaign.name or "")).lower()
        if not any(term in context for term in finance_terms):
            continue
        campaign.offer = "Juros e financiamentos"
        if not campaign.description or "funil independente criado pela captação automática" in campaign.description.lower():
            campaign.description = "Captação de interessados em juros e financiamentos, com formulário específico e consentimento."
        if campaign.company_id is None:
            try:
                profile = json.loads(campaign.target_profile or "{}")
                if not isinstance(profile, dict):
                    profile = {"legacy_target_profile": str(campaign.target_profile or "")}
            except (TypeError, ValueError):
                profile = {"legacy_target_profile": str(campaign.target_profile or "")}
            profile["requires_opt_in"] = True
            profile["source"] = "Formulário público com consentimento"
            profile["capture_mode"] = "public_form"
            campaign.target_profile = json.dumps(profile, ensure_ascii=False)
        campaign.updated_at = utc_now()
        changed += 1
    if changed:
        db.session.commit()
        logger.info("Campanhas financeiras antigas corrigidas: %s", changed)
    return changed


def initialize_database():
    with app.app_context():
        db.create_all()

        if db.engine.dialect.name == "postgresql":
            with db.engine.begin() as connection:
                connection.exec_driver_sql(
                    "ALTER TABLE public.users "
                    "ADD COLUMN IF NOT EXISTS must_change_password "
                    "BOOLEAN NOT NULL DEFAULT FALSE"
                )

        add_missing_columns()
        migrate_legacy_finance_campaign_labels()
        seed_help_articles()
        bootstrap_master()
        db.session.commit()
# Captação empresarial diária independente de campanhas (execução protegida por token).
from daily_capture import register_daily_capture
register_daily_capture(app, db, Lead, AuditLog, utc_now, normalize_phone, logger)


# ------------------------------------------------------------
# CABEÇALHOS DE SEGURANÇA
# ------------------------------------------------------------

@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = (
        "camera=(), microphone=(), geolocation=()"
    )
    response.headers["Cache-Control"] = "no-store"

    # Defesa adicional: a página inicial deve exibir somente o formulário
    # unificado. Remove qualquer seção legada de prospecção empresarial
    # caso algum template/importação antiga a injete na resposta.
    if request.path == "/" and response.mimetype == "text/html":
        html_body = response.get_data(as_text=True)
        html_body = re.sub(
            r'<section\b(?:(?!</section>).)*Formulário de prospecção empresarial(?:(?!</section>).)*</section>',
            "",
            html_body,
            flags=re.IGNORECASE | re.DOTALL,
        )
        response.set_data(html_body)

    return response


# ------------------------------------------------------------
# EXECUÇÃO LOCAL
# Em produção, utilizar Gunicorn.
# ------------------------------------------------------------

# Segurança: não executar criação/alteração de schema automaticamente
# em cada inicialização do Gunicorn. Para uma migração planejada e aprovada,
# habilite RUN_DB_MIGRATIONS=true temporariamente no ambiente isolado.
# Em produção, não habilitar sem backup e autorização explícita.
if os.getenv("RUN_DB_MIGRATIONS", "").strip().lower() == "true":
    initialize_database()

# Execução local
if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "5000")),
        debug=False
    )

# ============================================================
# FIM DA PARTE 4/4
# ============================================================
