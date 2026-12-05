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

    def test_login_has_explicit_mobile_friendly_role_choices(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        start = source.index('<fieldset class="login-role-picker"')
        end = source.index("</fieldset>", start) + len("</fieldset>")
        selector = source[start:end]
        self.assertIn('type="radio"', selector)
        self.assertIn('name="role"', selector)
        self.assertIn('required', selector)
        for value in ("MASTER", "COMPANY_ADMIN", "COLLABORATOR"):
            with self.subTest(role=value):
                self.assertIn(f'value="{value}"', selector)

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


if __name__ == "__main__":
    unittest.main()
