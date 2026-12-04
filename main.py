    )
    response.headers["Cache-Control"] = "no-store"

    return response


# ------------------------------------------------------------
# EXECUÇÃO LOCAL
# Em produção, utilizar Gunicorn.
# ------------------------------------------------------------

# Inicializa e atualiza o banco também quando o Gunicorn importa o app.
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

# ------------------------------------------------------------
# MÓDULO DE CAPTAÇÃO INTELIGENTE (Google Places)
# Ativado sem alterar tabelas ou registros existentes.
# ------------------------------------------------------------
from lead_intelligence import register_capture_module

register_capture_module(
    app, db, User, Lead, ROLE_MASTER, login_required, roles_required,
    current_user, page, csrf_field, clean_text, normalize_phone,
    normalize_email, utc_now, audit, flash, redirect, url_for, request,
    html, logger
)
