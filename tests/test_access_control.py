import os
import unittest

# The test process always uses an isolated in-memory database.
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.pop("RENDER", None)
os.environ.pop("PRODUCTION", None)
os.environ["SECRET_KEY"] = "test-only-secret-key"

import main as hunter


class AccessControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        hunter.app.config.update(
            TESTING=True,
            WTF_CSRF_ENABLED=False,
            SECRET_KEY="test-only-secret-key",
        )

    def setUp(self):
        self.ctx = hunter.app.app_context()
        self.ctx.push()
        hunter.db.drop_all()
        hunter.db.create_all()

        self.company_a = hunter.Company(
            name="Empresa A", active=True, lead_limit=100
        )
        self.company_b = hunter.Company(
            name="Empresa B", active=True, lead_limit=100
        )
        hunter.db.session.add_all([self.company_a, self.company_b])
        hunter.db.session.flush()

        self.master = self.make_user(
            "master@test.local", hunter.ROLE_MASTER, None
        )
        self.admin_a = self.make_user(
            "admin-a@test.local", hunter.ROLE_ADMIN, self.company_a.id
        )
        self.admin_b = self.make_user(
            "admin-b@test.local", hunter.ROLE_ADMIN, self.company_b.id
        )
        self.collab_a = self.make_user(
            "collab-a@test.local", hunter.ROLE_COLLABORATOR,
            self.company_a.id
        )

        self.lead_a_assigned = hunter.Lead(
            company_id=self.company_a.id,
            assigned_user_id=self.collab_a.id,
            name="Lead A atribuído",
            phone="11999990001",
            modality=hunter.MODALITIES[0],
            status="Novo",
            consent_contact=False,
            consent_share=False,
        )
        self.lead_a_unassigned = hunter.Lead(
            company_id=self.company_a.id,
            name="Lead A sem responsável",
            phone="11999990002",
            modality=hunter.MODALITIES[1],
            status="Novo",
            consent_contact=False,
            consent_share=False,
        )
        self.lead_b = hunter.Lead(
            company_id=self.company_b.id,
            name="Lead B privado",
            phone="21999990003",
            modality=hunter.MODALITIES[0],
            status="Novo",
            consent_contact=False,
            consent_share=False,
        )
        hunter.db.session.add_all([
            self.lead_a_assigned,
            self.lead_a_unassigned,
            self.lead_b,
        ])
        hunter.db.session.commit()
        self.client = hunter.app.test_client()

    def tearDown(self):
        hunter.db.session.remove()
        hunter.db.drop_all()
        self.ctx.pop()

    def make_user(self, email, role, company_id):
        user = hunter.User(
            name=email,
            email=email,
            role=role,
            company_id=company_id,
            active=True,
            must_change_password=False,
        )
        user.set_password("test-password-123")
        hunter.db.session.add(user)
        hunter.db.session.flush()
        return user

    def login_as(self, user):
        with self.client.session_transaction() as sess:
            sess["uid"] = user.id

    def test_admin_sees_only_own_company_leads(self):
        self.login_as(self.admin_a)
        response = self.client.get("/leads")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Lead A atribuído".encode("utf-8"), response.data)
        self.assertNotIn(b"Lead B privado", response.data)

    def test_collaborator_sees_only_assigned_leads(self):
        self.login_as(self.collab_a)
        response = self.client.get("/leads")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Lead A atribuído".encode("utf-8"), response.data)
        self.assertNotIn("Lead A sem responsável".encode("utf-8"), response.data)
        self.assertNotIn(b"Lead B privado", response.data)

    def test_master_can_see_all_companies_leads(self):
        self.login_as(self.master)
        response = self.client.get("/leads")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Lead A atribuído".encode("utf-8"), response.data)
        self.assertIn(b"Lead B privado", response.data)

    def test_admin_cannot_open_master_company_management(self):
        self.login_as(self.admin_a)
        response = self.client.get("/empresas")
        self.assertEqual(response.status_code, 403)

    def test_collaborator_cannot_open_master_company_management(self):
        self.login_as(self.collab_a)
        response = self.client.get("/empresas")
        self.assertEqual(response.status_code, 403)

    def test_temporary_password_forces_password_change(self):
        self.admin_a.must_change_password = True
        hunter.db.session.commit()
        self.login_as(self.admin_a)
        response = self.client.get("/leads")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/minha-senha", response.headers.get("Location", ""))

    def test_calculator_is_available_to_company_collaborator(self):
        self.login_as(self.collab_a)
        response = self.client.get("/calculadora-reducao-juros")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Calculadora de redução de juros".encode(), response.data)

    def test_unauthenticated_user_is_redirected_to_login(self):
        response = self.client.get("/leads")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers.get("Location", ""))

    def test_non_finite_money_values_are_rejected(self):
        self.assertEqual(hunter.money_value("nan"), 0.0)
        self.assertEqual(hunter.money_value("inf"), 0.0)
        self.assertEqual(hunter.money_value("-inf"), 0.0)

    def test_brazilian_currency_format_is_parsed(self):
        self.assertEqual(hunter.money_value("R$ 1.234,56"), 1234.56)


if __name__ == "__main__":
    unittest.main()
