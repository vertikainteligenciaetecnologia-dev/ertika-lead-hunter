import ast
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class ReviewStaticChecks(unittest.TestCase):
    def test_all_python_files_parse(self):
        files = list(ROOT.rglob("*.py"))
        self.assertTrue(files, "Nenhum arquivo Python encontrado.")
        for path in files:
            if any(part in {".git", ".venv", "venv", "__pycache__"} for part in path.parts):
                continue
            with self.subTest(path=str(path.relative_to(ROOT))):
                ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    def test_login_has_compact_profile_dropdown(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        start = source.index('<select id="login-role" name="role"')
        end = source.index("</select>", start) + len("</select>")
        selector = source[start:end]
        self.assertIn('required', selector)
        self.assertNotIn('type="radio"', selector)
        for value in ("MASTER", "COMPANY_ADMIN", "COLLABORATOR"):
            with self.subTest(role=value):
                self.assertIn(f'value="{value}"', selector)

    def test_login_explains_each_tenant_boundary(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn("Gerencia todas as empresas e equipes da Vértika.", source)
        self.assertIn("Acessa somente a própria empresa e seus colaboradores.", source)
        self.assertIn("Acessa somente os leads atribuídos ou autorizados para você.", source)

    def test_server_rejects_missing_or_mismatched_role(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn(
            'selected_role not in (ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR)',
            source,
        )
        self.assertIn('or selected_role != user.role', source)

    def test_webhook_cannot_override_a_source_campaign(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn(
            "if source.campaign_id and campaign_id != source.campaign_id:",
            source,
        )
        self.assertIn(
            'Esta integração está vinculada a outra campanha.',
            source,
        )

    def test_campaign_profile_supports_long_json_configuration(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        migration = (
            ROOT / "migrations" / "20261204_multisector_campaigns.sql"
        ).read_text(encoding="utf-8")
        self.assertIn("target_profile = db.Column(db.Text)", source)
        self.assertIn("ALTER COLUMN target_profile TYPE TEXT", migration)

    def test_campaign_foreign_key_migration_is_idempotent_and_validated(self):
        migration = (
            ROOT / "migrations" / "20261205_campaign_foreign_keys.sql"
        ).read_text(encoding="utf-8")
        for constraint in (
            "fk_leads_campaign_id_campaigns",
            "fk_leads_source_id_lead_sources",
            "fk_lead_sources_campaign_id_campaigns",
        ):
            with self.subTest(constraint=constraint):
                self.assertIn(constraint, migration)
        self.assertIn("IF NOT EXISTS", migration)
        self.assertIn("VALIDATE CONSTRAINT", migration)
        self.assertIn("ix_campaigns_company_id", migration)
        self.assertIn("ix_lead_sources_campaign_id", migration)

    def test_activation_checklist_documents_migration_order(self):
        checklist = (
            ROOT / "docs" / "production-activation-checklist.md"
        ).read_text(encoding="utf-8")
        files = (
            "20261204_create_lead_sources.sql",
            "20261204_multisector_campaigns.sql",
            "20261204_cnpj_branding_contract_signatures.sql",
            "20261205_master_company_profile.sql",
            "20261205_pricing_and_asaas_billing.sql",
            "20261205_campaign_foreign_keys.sql",
        )
        positions = [checklist.index(name) for name in files]
        self.assertEqual(positions, sorted(positions))


    def test_meta_webhook_returns_retryable_status_on_ingestion_errors(self):
        source = (ROOT / "meta_lead_ads.py").read_text(encoding="utf-8")
        self.assertIn("had_errors = False", source)
        self.assertIn("had_errors = True", source)
        self.assertIn("503 if had_errors else 200", source)

    def test_meta_sharing_consent_requires_and_records_its_own_text(self):
        source = (ROOT / "meta_lead_ads.py").read_text(encoding="utf-8")
        self.assertIn('config.get("meta_share_consent_text")', source)
        self.assertIn('request.form.get("share_consent_text")', source)
        self.assertIn('"\\\\nCompartilhamento: "', source)


    def test_tenant_plan_page_excludes_collaborators(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('@roles_required(ROLE_MASTER, ROLE_ADMIN)\ndef pricing_plans()', source)
        self.assertIn('("Planos da plataforma", "pricing_plans")', source)
        self.assertNotIn('("Planos e upgrade", "pricing_plans")', source)

    def test_company_admin_contracts_are_read_only_and_only_sent_contracts(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('query = query.filter(Contract.sent_at.isnot(None))', source)
        self.assertIn('if actor.role == ROLE_ADMIN and not contract.sent_at:', source)
        self.assertIn('if actor.role != ROLE_MASTER:', source)
        self.assertIn('abort(403)', source)
        self.assertIn('app.view_functions["create_contract"] = roles_required(ROLE_MASTER)(create_contract_v2)', source)
        self.assertIn('@roles_required(ROLE_MASTER)', source)
        self.assertIn('def renew_contract_link', source)

    def test_basic_calculator_is_available_to_all_roles(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('@app.route("/calculadora")', source)
        self.assertIn('@roles_required(ROLE_MASTER, ROLE_ADMIN, ROLE_COLLABORATOR)', source)
        self.assertIn('def basic_calculator()', source)
        for operation in ('calcOp(\'+\')', 'calcOp(\'-\')', 'calcOp(\'*\')', 'calcOp(\'/\')', 'calcPercent()'):
            self.assertIn(operation, source)

    def test_password_visibility_and_browser_navigation_are_available(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('function togglePassword(id, button)', source)
        self.assertIn('history.back()', source)
        self.assertIn('history.forward()', source)
        self.assertIn('id="old-password"', source)
        self.assertIn('id="new-password"', source)
        self.assertIn('id="confirm-password"', source)

    def test_team_operations_are_registered_and_company_scoped(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        module = (ROOT / "team_operations.py").read_text(encoding="utf-8")
        self.assertIn("register_team_operations(", source)
        for route in (
            '"/leads/disponiveis"', '"/ponto"', '"/equipe/ponto"',
            '"/api/equipe/presenca"', '"/empresa/cobrancas"',
            '"/equipe/vendas"',
        ):
            with self.subTest(route=route):
                self.assertIn(route, module)
        self.assertIn("assigned_user_id=None", module)
        self.assertIn("target.company_id != actor.company_id", module)

    def test_plan_checkout_offers_requested_payment_methods(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        for method in ("PIX", "CREDIT_CARD", "DEBIT_CARD", "BOLETO"):
            with self.subTest(method=method):
                self.assertIn('value="{}"'.format(method), source)
        self.assertIn('result = asaas_request("/paymentLinks", payload)', source)
        self.assertIn('event_type in ("CHECKOUT_PAID", "PAYMENT_CONFIRMED", "PAYMENT_RECEIVED")', source)

    def test_company_admin_cannot_create_platform_invoice(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('@roles_required(ROLE_MASTER)\ndef create_invoice():', source)

    def test_saas_contract_template_and_business_capture_are_separate(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        operations = (ROOT / "team_operations.py").read_text(encoding="utf-8")
        self.assertIn('"lead_hunter_saas"', source)
        self.assertIn("LICENÇA DE USO DE SOFTWARE COMO SERVIÇO", source)
        self.assertIn('"/captura-empresarial"', operations)
        self.assertIn("Formulário de prospecção empresarial — outros nichos", operations)
        self.assertIn("Formulário exclusivo — juros e financiamentos", source)

    def test_password_visibility_is_available_in_all_user_password_forms(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        for field_id in ("login-password", "new-password", "confirm-new-password", "initial-password"):
            with self.subTest(field=field_id):
                self.assertIn(field_id, source)
        self.assertIn("togglePassword", source)


if __name__ == "__main__":
    unittest.main()
