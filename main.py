
import os
import csv
import io
import sqlite3
import secrets
from datetime import datetime
from functools import wraps

from flask import (
    Flask, request, redirect, url_for, session,
    render_template_string, flash, Response, jsonify
)
from werkzeug.security import generate_password_hash, check_password_hash

APP_NAME = "Vértika Lead Hunter"
DATABASE = os.getenv("DATABASE_PATH", "/var/data/lead_hunter.db")

os.makedirs(os.path.dirname(DATABASE), exist_ok=True)

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", secrets.token_hex(32))
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024

ADMIN_USER = os.getenv("ADMIN_USER", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

MODALIDADES = [
    "Financiamento de veículo",
    "Financiamento imobiliário",
    "Empréstimo pessoal",
    "Empréstimo consignado",
    "Crédito empresarial",
    "Outro"
]

INTERESSES = [
    "Revisão contratual",
    "Redução de juros",
    "Redução de parcelas",
    "Renegociação",
    "Portabilidade",
    "Avaliação de contrato"
]


def db():
    con = sqlite3.connect(DATABASE)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                telefone TEXT NOT NULL,
                email TEXT,
                estado TEXT,
                modalidade TEXT NOT NULL,
                interesse TEXT NOT NULL,
                origem TEXT DEFAULT 'Formulário',
                status TEXT DEFAULT 'Novo',
                consentimento_contato INTEGER NOT NULL,
                consentimento_compartilhamento INTEGER NOT NULL,
                criado_em TEXT NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS radar (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                termo TEXT NOT NULL,
                categoria TEXT NOT NULL,
                sinal TEXT NOT NULL,
                fonte TEXT,
                observacao TEXT,
                criado_em TEXT NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS auditoria (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                evento TEXT NOT NULL,
                detalhes TEXT,
                criado_em TEXT NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS parceiros (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                empresa TEXT NOT NULL,
                email TEXT,
                ativo INTEGER DEFAULT 1,
                criado_em TEXT NOT NULL
            )
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_leads_criado
            ON leads(criado_em)
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_leads_status
            ON leads(status)
        """)


def log_evento(evento, detalhes=""):
    with db() as con:
        con.execute(
            "INSERT INTO auditoria(evento,detalhes,criado_em) VALUES(?,?,?)",
            (evento, detalhes, datetime.now().isoformat(timespec="seconds"))
        )


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper


BASE = """
<!doctype html>
<html lang="pt-br">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ title }} | Vértika Lead Hunter</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#081321;color:#edf4ff;
font-family:Arial,sans-serif}
header{background:#0d2035;padding:20px 5%;
border-bottom:1px solid #29435e}
header strong{font-size:20px;letter-spacing:1px}
header small{display:block;color:#72c7e5;margin-top:5px}
nav{padding:14px 5%;background:#10243a;display:flex;
gap:18px;flex-wrap:wrap}
a{color:#8bcaff;text-decoration:none}
main{max-width:1200px;margin:25px auto;padding:0 18px}
h1{font-size:25px}
h2{font-size:18px}
.card{background:#11243a;border:1px solid #29435e;
border-radius:12px;padding:20px;margin-bottom:16px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px}
.metric{font-size:12px;color:#9eb4cc}
.number{font-size:30px;font-weight:bold;margin-top:10px}
input,select,textarea{width:100%;padding:12px;margin:7px 0 15px;
border-radius:7px;border:1px solid #36516e;
background:#091a2b;color:white}
button,.button{background:#2589d5;color:white;border:0;
padding:12px 17px;border-radius:7px;cursor:pointer;
display:inline-block}
.secondary{background:#29435e}
table{width:100%;border-collapse:collapse;min-width:700px}
th,td{text-align:left;padding:12px;border-bottom:1px solid #29435e;
font-size:13px}
.tablewrap{overflow-x:auto}
.notice{background:#17334b;padding:14px;border-radius:8px;
font-size:13px;line-height:1.6;margin:12px 0}
label{font-size:13px;color:#c4d7e9}
.check{display:flex;gap:10px;align-items:flex-start;margin:12px 0}
.check input{width:auto;margin-top:3px}
.flash{background:#17463d;padding:12px;border-radius:8px;margin:10px 0}
small.muted{color:#9eb4cc}
footer{padding:30px;text-align:center;color:#829bb5;font-size:12px}
@media(max-width:600px){header{padding:16px}nav{gap:12px}h1{font-size:21px}}
</style>
</head>
<body>
<header>
<strong>VÉRTIKA</strong>
<small>LEAD HUNTER · INTELIGÊNCIA COMERCIAL</small>
</header>
<nav>
<a href="/">Início</a>
<a href="/interesse">Tenho interesse</a>
{% if admin %}
<a href="/painel">Painel</a>
<a href="/leads">Leads</a>
<a href="/radar">Radar de Intenção</a>
<a href="/parceiros">Parceiros</a>
<a href="/auditoria">Auditoria</a>
<a href="/sair">Sair</a>
{% else %}
<a href="/login">Administração</a>
{% endif %}
</nav>
<main>
{% with messages=get_flashed_messages() %}
{% for message in messages %}
<div class="flash">{{ message }}</div>
{% endfor %}
{% endwith %}
<h1>{{ title }}</h1>
{{ content|safe }}
</main>
<footer>Vértika | Inteligência & Tecnologia · Lead Hunter</footer>
</body>
</html>
"""


def page(title, content):
    return render_template_string(
        BASE, title=title, content=content,
        admin=bool(session.get("admin"))
    )


@app.route("/")
def home():
    return page("Encontre novas oportunidades", """
    <div class="card">
    <h2>Uma nova forma de organizar oportunidades.</h2>
    <p>Solicite uma avaliação inicial do seu contrato de crédito.
    Nossa equipe poderá analisar seu interesse e entrar em contato.</p>
    <a class="button" href="/interesse">Quero avaliar meu contrato</a>
    </div>
    <div class="notice">
    O envio de informações não garante redução de juros,
    aprovação de crédito ou resultado judicial.
    </div>
    """)


@app.route("/interesse", methods=["GET", "POST"])
def interesse():
    if request.method == "POST":
        nome = request.form.get("nome", "").strip()
        telefone = request.form.get("telefone", "").strip()
        email = request.form.get("email", "").strip()
        estado = request.form.get("estado", "").strip()
        modalidade = request.form.get("modalidade", "").strip()
        interesse = request.form.get("interesse", "").strip()

        contato = request.form.get("consentimento_contato") == "on"
        compartilhamento = (
            request.form.get("consentimento_compartilhamento") == "on"
        )

        if not all([nome, telefone, modalidade, interesse]):
            flash("Preencha os campos obrigatórios.")
            return redirect(url_for("interesse"))

        if not contato:
            flash("É necessário autorizar o contato para enviar.")
            return redirect(url_for("interesse"))

        if modalidade not in MODALIDADES or interesse not in INTERESSES:
            flash("Opção inválida.")
            return redirect(url_for("interesse"))

        with db() as con:
            con.execute("""
                INSERT INTO leads (
                    nome,telefone,email,estado,modalidade,interesse,
                    origem,status,consentimento_contato,
                    consentimento_compartilhamento,criado_em
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, (
                nome, telefone, email, estado, modalidade, interesse,
                "Formulário público", "Novo", 1,
                int(compartilhamento),
                datetime.now().isoformat(timespec="seconds")
            ))

        log_evento("Novo lead", modalidade + " / " + interesse)

        return page("Solicitação recebida", """
        <div class="card">
        <h2>Obrigado pelo interesse!</h2>
        <p>Suas informações foram registradas para análise.
        Nossa equipe poderá entrar em contato.</p>
        <a href="/" class="button">Voltar ao início</a>
        </div>
        """)

    modalidades = "".join(
        f'<option>{x}</option>' for x in MODALIDADES
    )
    interesses = "".join(
        f'<option>{x}</option>' for x in INTERESSES
    )

    return page("Formulário de interesse", f"""
    <div class="card">
    <div class="notice">
    Informe seus dados para solicitar contato sobre a modalidade
    de crédito selecionada. Consulte o aviso de privacidade antes
    de enviar.
    </div>
    <form method="post">
    <label>Nome completo *</label>
    <input name="nome" maxlength="150" required>

    <label>Telefone com DDD *</label>
    <input name="telefone" maxlength="30" required>

    <label>E-mail</label>
    <input name="email" type="email" maxlength="150">

    <label>Estado</label>
    <input name="estado" maxlength="60">

    <label>Modalidade *</label>
    <select name="modalidade" required>
    <option value="">Selecione</option>{modalidades}
    </select>

    <label>O que deseja avaliar? *</label>
    <select name="interesse" required>
    <option value="">Selecione</option>{interesses}
    </select>

    <div class="check">
    <input type="checkbox" name="consentimento_contato" required>
    <label>Solicito contato da Vértika para tratar do interesse
    informado e declaro que li o aviso de privacidade.</label>
    </div>

    <div class="check">
    <input type="checkbox" name="consentimento_compartilhamento">
    <label>Autorizo separadamente o compartilhamento dos meus dados
    com empresas parceiras identificadas no aviso de privacidade,
    para a finalidade informada.</label>
    </div>

    <button type="submit">Enviar solicitação</button>
    </form>
    </div>
    """)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        usuario = request.form.get("usuario", "")
        senha = request.form.get("senha", "")

        if not ADMIN_PASSWORD:
            flash("Configure ADMIN_PASSWORD no ambiente antes do acesso.")
        elif usuario == ADMIN_USER and check_password_hash(
            generate_password_hash(ADMIN_PASSWORD), senha
        ):
            session.clear()
            session["admin"] = True
            session.permanent = True
            return redirect(url_for("painel"))
        else:
            flash("Usuário ou senha inválidos.")

    return page("Acesso administrativo", """
    <div class="card">
    <form method="post">
    <label>Usuário</label>
    <input name="usuario" required>
    <label>Senha</label>
    <input name="senha" type="password" required>
    <button>Entrar</button>
    </form>
    </div>
    """)


@app.route("/sair")
def sair():
    session.clear()
    return redirect(url_for("home"))


@app.route("/painel")
@admin_required
def painel():
    with db() as con:
        total = con.execute("SELECT COUNT(*) n FROM leads").fetchone()["n"]
        novos = con.execute(
            "SELECT COUNT(*) n FROM leads WHERE status='Novo'"
        ).fetchone()["n"]
        autorizados = con.execute(
            "SELECT COUNT(*) n FROM leads WHERE consentimento_compartilhamento=1"
        ).fetchone()["n"]
        modalidades = con.execute("""
            SELECT modalidade, COUNT(*) quantidade
            FROM leads GROUP BY modalidade ORDER BY quantidade DESC
        """).fetchall()

    barras = ""
    maior = max([x["quantidade"] for x in modalidades], default=1)
    for item in modalidades:
        pct = int(item["quantidade"] * 100 / maior)
        barras += f"""
        <p>{item['modalidade']} — {item['quantidade']}</p>
        <div style="height:9px;background:#29435e;border-radius:9px">
        <div style="height:9px;width:{pct}%;background:#42b8df;
        border-radius:9px"></div></div>
        """

    content = f"""
    <div class="grid">
      <div class="card"><div class="metric">Total de leads</div>
      <div class="number">{total}</div></div>
      <div class="card"><div class="metric">Novos</div>
      <div class="number">{novos}</div></div>
      <div class="card"><div class="metric">Com autorização de compartilhamento</div>
      <div class="number">{autorizados}</div></div>
    </div>
    <div class="card"><h2>Leads por modalidade</h2>{barras}</div>
    <div class="card">
    <a class="button" href="/leads">Gerenciar leads</a>
    <a class="button secondary" href="/exportar">Exportar CSV</a>
    <a class="button secondary" href="/radar">Abrir Radar</a>
    </div>
    """
    return page("Painel executivo", content)


@app.route("/leads")
@admin_required
def leads():
    with db() as con:
        rows = con.execute(
            "SELECT * FROM leads ORDER BY id DESC LIMIT 500"
        ).fetchall()

    linhas = ""
    for r in rows:
        linhas += f"""
        <tr>
        <td>{r['id']}</td>
        <td>{r['nome']}</td>
        <td>{r['telefone']}</td>
        <td>{r['modalidade']}</td>
        <td>{r['interesse']}</td>
        <td>{r['status']}</td>
        <td>{'Sim' if r['consentimento_compartilhamento'] else 'Não'}</td>
        <td>{r['criado_em']}</td>
        <td><a href="/status/{r['id']}/Qualificado">Qualificar</a></td>
        </tr>
        """

    return page("Base de leads", f"""
    <div class="card">
    <a class="button" href="/exportar">Exportar CSV</a>
    </div>
    <div class="card tablewrap">
    <table>
    <tr><th>ID</th><th>Nome</th><th>Telefone</th>
    <th>Modalidade</th><th>Interesse</th><th>Status</th>
    <th>Compartilhamento</th><th>Cadastro</th><th>Ação</th></tr>
    {linhas}
    </table></div>
    """)


@app.route("/status/<int:lead_id>/<status>")
@admin_required
def alterar_status(lead_id, status):
    permitidos = ["Novo", "Qualificado", "Em atendimento",
                  "Concluído", "Não contatar"]

    if status not in permitidos:
        return "Status inválido", 400

    with db() as con:
        con.execute("UPDATE leads SET status=? WHERE id=?",
                    (status, lead_id))

    log_evento("Status alterado", f"Lead {lead_id}: {status}")
    flash("Status atualizado.")
    return redirect(url_for("leads"))


@app.route("/exportar")
@admin_required
def exportar():
    with db() as con:
        rows = con.execute("""
            SELECT id,nome,telefone,email,estado,modalidade,interesse,
            origem,status,consentimento_contato,
            consentimento_compartilhamento,criado_em
            FROM leads
            ORDER BY id DESC
        """).fetchall()

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(rows[0].keys() if rows else [
        "id","nome","telefone","email","estado","modalidade",
        "interesse","origem","status","consentimento_contato",
        "consentimento_compartilhamento","criado_em"
    ])

    for row in rows:
        writer.writerow(list(row))

    return Response(
        "\ufeff" + output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition":
                 "attachment; filename=vertika_leads.csv"}
    )


@app.route("/radar")
@admin_required
def radar():
    with db() as con:
        rows = con.execute(
            "SELECT * FROM radar ORDER BY id DESC LIMIT 200"
        ).fetchall()

    linhas = ""
    for r in rows:
        linhas += f"""
        <tr><td>{r['termo']}</td><td>{r['categoria']}</td>
        <td>{r['sinal']}</td><td>{r['fonte'] or ''}</td>
        <td>{r['observacao'] or ''}</td><td>{r['criado_em']}</td></tr>
        """

    return page("Radar de Intenção", f"""
    <div class="notice">
    O Radar registra sinais e pesquisas de intenção informados
    pela equipe. Nesta versão, não existe coleta automática de
    pesquisas do Google nem medição de volume de busca em tempo real.
    </div>
    <div class="card">
    <h2>Registrar sinal de mercado</h2>
    <form method="post" action="/radar/adicionar">
    <label>Termo pesquisado ou oportunidade</label>
    <input name="termo" required maxlength="200">
    <label>Categoria</label>
    <select name="categoria">
    <option>Veículos</option><option>Imobiliário</option>
    <option>Empréstimo pessoal</option><option>Consignado</option>
    <option>Empresarial</option><option>Geral</option>
    </select>
    <label>Sinal observado</label>
    <select name="sinal">
    <option>Interesse crescente</option>
    <option>Interesse estável</option>
    <option>Interesse pontual</option>
    <option>Oportunidade a investigar</option>
    </select>
    <label>Fonte da informação</label>
    <input name="fonte" placeholder="Ex.: pesquisa pública, campanha">
    <label>Observação</label>
    <textarea name="observacao"></textarea>
    <button>Registrar no Radar</button>
    </form>
    </div>
    <div class="card tablewrap"><h2>Histórico de sinais</h2>
    <table><tr><th>Termo</th><th>Categoria</th><th>Sinal</th>
    <th>Fonte</th><th>Observação</th><th>Data</th></tr>
    {linhas}</table></div>
    """)


@app.route("/radar/adicionar", methods=["POST"])
@admin_required
def radar_adicionar():
    termo = request.form.get("termo", "").strip()
    categoria = request.form.get("categoria", "Geral")
    sinal = request.form.get("sinal", "Oportunidade a investigar")
    fonte = request.form.get("fonte", "").strip()
    observacao = request.form.get("observacao", "").strip()

    if not termo:
        flash("Informe um termo.")
        return redirect(url_for("radar"))

    with db() as con:
        con.execute("""
            INSERT INTO radar(termo,categoria,sinal,fonte,observacao,criado_em)
            VALUES(?,?,?,?,?,?)
        """, (termo, categoria, sinal, fonte, observacao,
              datetime.now().isoformat(timespec="seconds")))

    log_evento("Radar atualizado", termo)
    flash("Sinal registrado.")
    return redirect(url_for("radar"))


@app.route("/parceiros", methods=["GET", "POST"])
@admin_required
def parceiros():
    if request.method == "POST":
        empresa = request.form.get("empresa", "").strip()
        email = request.form.get("email", "").strip()
        if empresa:
            with db() as con:
                con.execute("""
                    INSERT INTO parceiros(empresa,email,criado_em)
                    VALUES(?,?,?)
                """, (empresa, email,
                      datetime.now().isoformat(timespec="seconds")))
            flash("Parceiro cadastrado.")

    with db() as con:
        rows = con.execute(
            "SELECT * FROM parceiros ORDER BY id DESC"
        ).fetchall()

    lista = "".join(
        f"<tr><td>{r['empresa']}</td><td>{r['email'] or ''}</td>"
        f"<td>{'Ativo' if r['ativo'] else 'Inativo'}</td></tr>"
        for r in rows
    )

    return page("Empresas parceiras", f"""
    <div class="card">
    <form method="post">
    <label>Nome da empresa</label><input name="empresa" required>
    <label>E-mail</label><input name="email" type="email">
    <button>Cadastrar parceiro</button>
    </form>
    </div>
    <div class="card tablewrap"><table>
    <tr><th>Empresa</th><th>E-mail</th><th>Status</th></tr>
    {lista}</table></div>
    <div class="notice">O cadastro não libera acesso aos dados dos leads.
    O compartilhamento ainda depende de autorização válida e de
    implementação de controle individual de destinatários.</div>
    """)


@app.route("/auditoria")
@admin_required
def auditoria():
    with db() as con:
        rows = con.execute(
            "SELECT * FROM auditoria ORDER BY id DESC LIMIT 300"
        ).fetchall()

    lista = "".join(
        f"<tr><td>{r['evento']}</td><td>{r['detalhes']}</td>"
        f"<td>{r['criado_em']}</td></tr>"
        for r in rows
    )

    return page("Auditoria", f"""
    <div class="card tablewrap"><table>
    <tr><th>Evento</th><th>Detalhes</th><th>Data</th></tr>
    {lista}</table></div>
    """)


@app.get("/health")
def health():
    return jsonify({"status": "ok", "application": APP_NAME})


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0",
            port=int(os.getenv("PORT", "10000")))
