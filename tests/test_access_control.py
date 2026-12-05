import hashlib
import hmac
import json
import io
import os
import re
import unittest
from datetime import timedelta
from unittest.mock import patch
from openpyxl import load_workbook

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

    def csrf_from(self, response):
        match = re.search(
            rb'name="_csrf_token" value="([^"]+)"',
            response.data
        )
        self.assertIsNotNone(match, "Token CSRF não encontrado no formulário")
        return match.group(1).decode("utf-8")

    def set_csrf(self):
        token = "isolated-test-csrf-token"
        with self.client.session_transaction() as sess:
            sess["_csrf_token"] = token
        return token

    def create_source(self, name, token, active=True):
        source = hunter.LeadSource(
            name=name,
            token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
            active=active,
        )
        hunter.db.session.add(source)
        hunter.db.session.commit()
        return source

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

    def test_navigation_links_are_real_for_every_profile(self):
        for user in (self.master, self.admin_a, self.collab_a):
            self.login_as(user)
            response = self.client.get("/painel")
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(b'href="#"', response.data)
            for _label, endpoint in hunter.navigation_items(user):
                self.assertIn(endpoint, hunter.app.view_functions)

    def test_master_can_open_google_places_capture_console(self):
        self.login_as(self.master)
        response = self.client.get("/captacao-inteligente")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Google Places".encode("utf-8"), response.data)


    def test_automatic_capture_separates_finance_and_other_niches(self):
        self.login_as(self.master)
        page = self.client.get("/master/captacao-automatica")
        token = self.csrf_from(page)
        response = self.client.post(
            "/master/captacao-automatica",
            data={
                "_csrf_token": token,
                "category": "Financiamento de veículos",
                "city": "São Paulo",
                "state": "SP",
                "target_count": "20",
            },
        )
        self.assertEqual(response.status_code, 302)
        finance_campaign = hunter.Campaign.query.filter_by(
            segment="Financiamento de veículos"
        ).one()
        self.assertEqual(finance_campaign.offer, "Juros e financiamentos")
        self.assertEqual(finance_campaign.status, "Ativa")
        self.assertIn("Formulário público com consentimento", finance_campaign.target_profile)

        page = self.client.get("/master/captacao-automatica")
        token = self.csrf_from(page)
        response = self.client.post(
            "/master/captacao-automatica",
            data={
                "_csrf_token": token,
                "category": "Varejo",
                "city": "São Paulo",
                "state": "SP",
                "target_count": "20",
            },
        )
        self.assertEqual(response.status_code, 302)
        retail_campaign = hunter.Campaign.query.filter_by(segment="Varejo").one()
        self.assertEqual(retail_campaign.offer, "Prospecção empresarial")
        self.assertIn("Google Places API", retail_campaign.target_profile)
        detail_page = self.client.get(
            "/master/captacao-automatica?campaign_id={}".format(retail_campaign.id)
        )
        self.assertIn("Abrir formulário público multissetorial", detail_page.get_data(as_text=True))
        public_page = self.client.get("/campanha/{}/interesse".format(retail_campaign.id))
        self.assertEqual(public_page.status_code, 200)
        self.assertIn("Produto, serviço ou necessidade de interesse", public_page.get_data(as_text=True))

    def test_admin_cannot_open_google_places_capture_console(self):
        self.login_as(self.admin_a)
        response = self.client.get("/captacao-inteligente")
        self.assertEqual(response.status_code, 403)

    def test_collaborator_cannot_open_google_places_capture_console(self):
        self.login_as(self.collab_a)
        response = self.client.get("/captacao-inteligente")
        self.assertEqual(response.status_code, 403)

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

    def test_inactive_company_blocks_existing_user_session(self):
        self.company_a.active = False
        hunter.db.session.commit()
        self.login_as(self.admin_a)
        response = self.client.get("/leads")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers.get("Location", ""))
        with self.client.session_transaction() as sess:
            self.assertNotIn("uid", sess)

    def test_login_uses_compact_profile_dropdown(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn('<select id="login-role" name="role" required>', page)
        self.assertIn('<option value="MASTER"', page)
        self.assertIn('<option value="COMPANY_ADMIN"', page)
        self.assertIn('<option value="COLLABORATOR"', page)
        self.assertNotIn('type="radio" name="role"', page)

    def test_login_rejects_missing_role(self):
        page = self.client.get("/login")
        token = self.csrf_from(page)
        response = self.client.post("/login", data={
            "_csrf_token": token,
            "email": "master@test.local",
            "password": "test-password-123",
        })
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as sess:
            self.assertNotIn("uid", sess)

    def test_login_rejects_mismatched_role(self):
        page = self.client.get("/login")
        token = self.csrf_from(page)
        response = self.client.post("/login", data={
            "_csrf_token": token,
            "email": "admin-a@test.local",
            "password": "test-password-123",
            "role": hunter.ROLE_MASTER,
        })
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as sess:
            self.assertNotIn("uid", sess)

    def test_login_accepts_matching_role(self):
        page = self.client.get("/login")
        token = self.csrf_from(page)
        response = self.client.post("/login", data={
            "_csrf_token": token,
            "email": "admin-a@test.local",
            "password": "test-password-123",
            "role": hunter.ROLE_ADMIN,
        })
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as sess:
            self.assertEqual(sess.get("uid"), self.admin_a.id)

    def test_inactive_company_blocks_new_login(self):
        self.company_a.active = False
        hunter.db.session.commit()
        page = self.client.get("/login")
        token = self.csrf_from(page)
        response = self.client.post(
            "/login",
            data={
                "_csrf_token": token,
                "email": "admin-a@test.local",
                "password": "test-password-123",
                "role": hunter.ROLE_ADMIN,
            },
        )
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as sess:
            self.assertNotIn("uid", sess)

    def test_calculator_is_available_to_company_collaborator(self):
        self.login_as(self.collab_a)
        response = self.client.get("/calculadora-reducao-juros")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Calculadora de redução de juros".encode(), response.data)




    def test_multisector_business_form_requires_contact_consent_and_records_segment(self):
        page = self.client.get("/")
        token = self.csrf_from(page)
        before_count = hunter.Lead.query.count()
        data = {
            "_csrf_token": token,
            "name": "Marina Contato",
            "business_name": "Loja Exemplo",
            "phone": "11987654321",
            "email": "marina@loja-exemplo.test",
            "segment": "Comércio e varejo",
            "city": "São Paulo",
            "state": "SP",
            "need": "Procura automação comercial",
            "consent_share": "yes",
        }
        response = self.client.post("/captura-empresarial", data=data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(hunter.Lead.query.count(), before_count)

        data["consent_contact"] = "yes"
        response = self.client.post("/captura-empresarial", data=data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(hunter.Lead.query.count(), before_count + 1)
        lead = hunter.Lead.query.filter_by(phone="11987654321").one()
        self.assertIsNone(lead.company_id)
        self.assertEqual(lead.source, "Formulário de prospecção empresarial")
        self.assertEqual(lead.modality, "Comércio e varejo")
        self.assertTrue(lead.consent_contact)
        self.assertTrue(lead.consent_share)
        self.assertIn("compartilhamento", lead.consent_text.lower())

    def test_master_can_distribute_global_lead_to_one_company(self):
        self.login_as(self.master)
        token = self.set_csrf()
        response = self.client.post(
            f"/leads/{self.lead_a_unassigned.id}/distribuir",
            data={"company_id": str(self.company_b.id), "_csrf_token": token},
        )
        self.assertEqual(response.status_code, 302)
        hunter.db.session.refresh(self.lead_a_unassigned)
        self.assertEqual(self.lead_a_unassigned.company_id, self.company_b.id)
        self.assertIsNone(self.lead_a_unassigned.assigned_user_id)

    def test_collaborator_can_claim_only_unassigned_leads_in_own_company(self):
        self.login_as(self.collab_a)
        token = self.set_csrf()
        response = self.client.post(
            f"/leads/{self.lead_a_unassigned.id}/assumir",
            data={"_csrf_token": token},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 302)
        hunter.db.session.refresh(self.lead_a_unassigned)
        self.assertEqual(self.lead_a_unassigned.assigned_user_id, self.collab_a.id)

        response = self.client.post(
            f"/leads/{self.lead_b.id}/assumir",
            data={"_csrf_token": token},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 302)
        hunter.db.session.refresh(self.lead_b)
        self.assertIsNone(self.lead_b.assigned_user_id)

    def test_admin_team_presence_is_limited_to_own_company(self):
        collaborator_b = self.make_user(
            "collab-b@test.local", hunter.ROLE_COLLABORATOR, self.company_b.id
        )
        hunter.db.session.commit()
        self.login_as(self.admin_a)
        response = self.client.get("/api/equipe/presenca")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        ids = {person["id"] for person in data["team"]}
        self.assertIn(self.collab_a.id, ids)
        self.assertNotIn(collaborator_b.id, ids)

    def test_collaborator_cannot_access_company_billing_or_team_attendance(self):
        self.login_as(self.collab_a)
        self.assertIn(self.client.get("/empresa/cobrancas").status_code, (302, 403))
        self.assertIn(self.client.get("/equipe/ponto").status_code, (302, 403))

    def test_admin_can_view_only_own_company_customer_charges(self):
        self.login_as(self.admin_a)
        response = self.client.get("/empresa/cobrancas")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Cobranças dos clientes da empresa", response.get_data(as_text=True))
        self.assertNotIn("Lead B privado", response.get_data(as_text=True))

    def test_company_admin_cannot_create_platform_subscription_invoice(self):
        self.login_as(self.admin_a)
        response = self.client.get("/financeiro/nova")
        self.assertEqual(response.status_code, 403)


    def test_master_can_change_user_role_and_company_assignment(self):
        self.login_as(self.master)
        token = self.set_csrf()
        response = self.client.post(
            f"/usuarios/{self.collab_a.id}/editar",
            data={
                "_csrf_token": token,
                "name": "Colaborador transferido",
                "email": "collab-transfer@test.local",
                "role": hunter.ROLE_ADMIN,
                "company_id": str(self.company_b.id),
            },
        )
        self.assertEqual(response.status_code, 302)
        hunter.db.session.refresh(self.collab_a)
        self.assertEqual(self.collab_a.role, hunter.ROLE_ADMIN)
        self.assertEqual(self.collab_a.company_id, self.company_b.id)

    def test_admin_can_reset_only_own_collaborator_password(self):
        self.login_as(self.admin_a)
        token = self.set_csrf()
        response = self.client.post(
            f"/usuarios/{self.collab_a.id}/senha",
            data={"_csrf_token": token, "password": "temporary-pass-456"},
        )
        self.assertEqual(response.status_code, 302)
        hunter.db.session.refresh(self.collab_a)
        self.assertTrue(self.collab_a.must_change_password)
        self.assertTrue(self.collab_a.verify_password("temporary-pass-456"))

        response = self.client.get(f"/usuarios/{self.admin_b.id}/editar")
        self.assertEqual(response.status_code, 403)



    def test_company_admin_can_set_fixed_one_hour_lunch_window(self):
        self.login_as(self.admin_a)
        page = self.client.get("/equipe/ponto")
        token = self.csrf_from(page)
        response = self.client.post(
            "/equipe/ponto",
            data={
                "_csrf_token": token,
                "lunch_mode": "fixed",
                "fixed_lunch_start": "12:00",
                "fixed_lunch_end": "13:00",
            },
        )
        self.assertEqual(response.status_code, 302)
        policy = hunter.TEAM_MODELS["CompanyTeamPolicy"].query.filter_by(
            company_id=self.company_a.id
        ).one()
        self.assertEqual(policy.lunch_mode, "fixed")
        self.assertEqual(policy.lunch_minutes, 60)
        self.assertEqual(policy.fixed_lunch_start, "12:00")
        self.assertEqual(policy.fixed_lunch_end, "13:00")

    def test_lunch_return_requires_full_sixty_minutes(self):
        self.login_as(self.collab_a)
        now = hunter.utc_now()
        Punch = hunter.TEAM_MODELS["AttendancePunch"]
        hunter.db.session.add_all([
            Punch(company_id=self.company_a.id, user_id=self.collab_a.id,
                  punch_type="ENTRADA", punched_at=now - timedelta(hours=3)),
            Punch(company_id=self.company_a.id, user_id=self.collab_a.id,
                  punch_type="INICIO_ALMOCO", punched_at=now - timedelta(minutes=30)),
        ])
        hunter.db.session.commit()
        token = self.set_csrf()
        response = self.client.post(
            "/ponto",
            data={"_csrf_token": token, "punch_type": "RETORNO_ALMOCO"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Punch.query.filter_by(user_id=self.collab_a.id).count(), 2)

        lunch = Punch.query.filter_by(user_id=self.collab_a.id, punch_type="INICIO_ALMOCO").one()
        lunch.punched_at = now - timedelta(minutes=61)
        hunter.db.session.commit()
        response = self.client.post(
            "/ponto",
            data={"_csrf_token": token, "punch_type": "RETORNO_ALMOCO"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Punch.query.filter_by(user_id=self.collab_a.id).count(), 3)

    def test_collaborator_time_clock_enforces_entry_before_lunch(self):
        self.login_as(self.collab_a)
        token = self.set_csrf()
        response = self.client.post("/ponto", data={"punch_type": "INICIO_ALMOCO", "_csrf_token": token})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(hunter.db.session.query(hunter.TEAM_MODELS["AttendancePunch"]).count(), 0)

        response = self.client.post("/ponto", data={"punch_type": "ENTRADA", "_csrf_token": token})
        self.assertEqual(response.status_code, 302)
        punches = hunter.TEAM_MODELS["AttendancePunch"].query.filter_by(
            user_id=self.collab_a.id
        ).all()
        self.assertEqual([item.punch_type for item in punches], ["ENTRADA"])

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

    def test_contract_form_creates_a_real_contract(self):
        self.login_as(self.master)
        page = self.client.get("/contratos/novo")
        self.assertEqual(page.status_code, 200)
        token = self.csrf_from(page)
        response = self.client.post(
            "/contratos/novo",
            data={
                "_csrf_token": token,
                "company_id": str(self.company_a.id),
                "title": "Contrato de teste",
                "client_document": "12345678901",
                "provider_document": "12345678000195",
                "status": "Ativo",
                "amount": "123,45",
                "start_date": "2026-01-01",
                "end_date": "2027-01-01",
                "notes": "Teste isolado",
            },
        )
        self.assertEqual(response.status_code, 200)
        contract = hunter.Contract.query.one()
        self.assertEqual(contract.company_id, self.company_a.id)
        self.assertEqual(contract.title, "Contrato de teste")
        self.assertEqual(contract.amount, 123.45)

    def test_contract_form_rejects_forged_status(self):
        self.login_as(self.master)
        page = self.client.get("/contratos/novo")
        token = self.csrf_from(page)
        response = self.client.post(
            "/contratos/novo",
            data={
                "_csrf_token": token,
                "company_id": str(self.company_a.id),
                "title": "Contrato inválido",
                "status": "APROVADO_POR_FORA",
                "amount": "100,00",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(hunter.Contract.query.count(), 0)

    def test_invoice_payment_button_records_payment(self):
        self.login_as(self.admin_a)
        invoice = hunter.Invoice(
            company_id=self.company_a.id,
            description="Cobrança de teste",
            amount=250.00,
            due_date=hunter.utc_now().date(),
            status="Aberta",
        )
        hunter.db.session.add(invoice)
        hunter.db.session.commit()
        page = self.client.get("/financeiro")
        self.assertEqual(page.status_code, 200)
        token = self.csrf_from(page)
        response = self.client.post(
            f"/financeiro/{invoice.id}/pago",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 302)
        hunter.db.session.refresh(invoice)
        self.assertEqual(invoice.status, "Pago")
        self.assertIsNotNone(invoice.paid_at)

    def test_admin_cannot_mark_another_company_invoice_paid(self):
        self.login_as(self.admin_a)
        invoice = hunter.Invoice(
            company_id=self.company_b.id,
            description="Fatura privada",
            amount=300.00,
            due_date=hunter.utc_now().date(),
            status="Aberta",
        )
        hunter.db.session.add(invoice)
        hunter.db.session.commit()
        token = self.set_csrf()
        response = self.client.post(
            f"/financeiro/{invoice.id}/pago",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 403)
        hunter.db.session.refresh(invoice)
        self.assertEqual(invoice.status, "Aberta")

    def test_collaborator_cannot_open_another_company_lead_directly(self):
        self.login_as(self.collab_a)
        response = self.client.get(f"/lead/{self.lead_b.id}")
        self.assertEqual(response.status_code, 403)

    def test_excel_export_is_real_and_respects_company_scope(self):
        self.login_as(self.admin_a)
        response = self.client.get("/leads/exportar.xlsx")
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "spreadsheetml.sheet",
            response.headers.get("Content-Type", "")
        )
        workbook = load_workbook(io.BytesIO(response.data), read_only=True)
        sheet = workbook["Oportunidades"]
        rows = list(sheet.values)
        self.assertEqual(rows[0][0], "Nome")
        exported_names = [row[0] for row in rows[1:]]
        self.assertIn("Lead A atribuído", exported_names)
        self.assertIn("Lead A sem responsável", exported_names)
        self.assertNotIn("Lead B privado", exported_names)
        workbook.close()

    def test_csv_import_button_creates_lead_without_inventing_consent(self):
        self.login_as(self.admin_a)
        page = self.client.get("/leads/importar")
        token = self.csrf_from(page)
        csv_data = (
            "nome,telefone,modalidade,email,cidade,estado\n"
            "Lead CSV,11988887777,"
            + hunter.MODALITIES[0]
            + ",csv@test.local,Sao Paulo,SP\n"
        )
        response = self.client.post(
            "/leads/importar",
            data={
                "_csrf_token": token,
                "file": (io.BytesIO(csv_data.encode("utf-8")), "leads.csv"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 302)
        lead = hunter.Lead.query.filter_by(phone="11988887777").one()
        self.assertEqual(lead.company_id, self.company_a.id)
        self.assertFalse(lead.consent_contact)
        self.assertFalse(lead.consent_share)

    def test_csv_export_respects_company_scope(self):
        self.login_as(self.admin_a)
        response = self.client.get("/leads/exportar")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Lead A atribuído", response.get_data(as_text=True))
        self.assertNotIn("Lead B privado", response.get_data(as_text=True))

    def test_lead_update_form_saves_status_and_contact_history(self):
        self.login_as(self.admin_a)
        page = self.client.get(f"/lead/{self.lead_a_assigned.id}")
        token = self.csrf_from(page)
        response = self.client.post(
            f"/lead/{self.lead_a_assigned.id}",
            data={
                "_csrf_token": token,
                "status": "Em contato",
                "notes": "Primeiro atendimento realizado",
                "channel": "WhatsApp",
                "result": "Atendeu",
                "contact_notes": "Solicitou retorno",
                "next_followup": "2026-12-10T10:00",
                "assigned_user_id": str(self.collab_a.id),
            },
        )
        self.assertEqual(response.status_code, 302)
        hunter.db.session.refresh(self.lead_a_assigned)
        self.assertEqual(self.lead_a_assigned.status, "Em contato")
        self.assertEqual(self.lead_a_assigned.notes, "Primeiro atendimento realizado")
        self.assertEqual(
            hunter.ContactLog.query.filter_by(
                lead_id=self.lead_a_assigned.id
            ).count(),
            1,
        )

    def test_admin_create_user_button_creates_collaborator(self):
        self.login_as(self.admin_a)
        page = self.client.get("/usuarios/novo")
        token = self.csrf_from(page)
        response = self.client.post(
            "/usuarios/novo",
            data={
                "_csrf_token": token,
                "name": "Colaborador Novo",
                "email": "novo-colaborador@test.local",
                "password": "senha-inicial-123",
            },
        )
        self.assertEqual(response.status_code, 302)
        user = hunter.User.query.filter_by(
            email="novo-colaborador@test.local"
        ).one()
        self.assertEqual(user.company_id, self.company_a.id)
        self.assertEqual(user.role, hunter.ROLE_COLLABORATOR)
        self.assertTrue(user.must_change_password)

    def test_master_create_company_button_creates_company(self):
        self.login_as(self.master)
        page = self.client.get("/empresas/nova")
        token = self.csrf_from(page)
        response = self.client.post(
            "/empresas/nova",
            data={
                "_csrf_token": token,
                "name": "Empresa Nova",
                "document": "00000000000191",
                "monthly_fee": "500,00",
                "lead_limit": "50",
            },
        )
        self.assertEqual(response.status_code, 302)
        company = hunter.Company.query.filter_by(name="Empresa Nova").one()
        self.assertEqual(company.monthly_fee, 500.0)
        self.assertEqual(company.lead_limit, 50)

    def test_master_can_edit_company_lead_limit(self):
        self.login_as(self.master)
        page = self.client.get(f"/empresa/{self.company_a.id}")
        token = self.csrf_from(page)
        response = self.client.post(
            f"/empresa/{self.company_a.id}",
            data={
                "_csrf_token": token,
                "name": "Empresa A Atualizada",
                "email": "empresa-a@test.local",
                "phone": "11999990000",
                "plan_name": "Profissional",
                "monthly_fee": "750,00",
                "lead_limit": "25",
                "active": "yes",
            },
        )
        self.assertEqual(response.status_code, 302)
        hunter.db.session.refresh(self.company_a)
        self.assertEqual(self.company_a.name, "Empresa A Atualizada")
        self.assertEqual(self.company_a.monthly_fee, 750.0)
        self.assertEqual(self.company_a.lead_limit, 25)

    def test_master_cannot_save_negative_company_lead_limit(self):
        self.login_as(self.master)
        page = self.client.get(f"/empresa/{self.company_a.id}")
        token = self.csrf_from(page)
        response = self.client.post(
            f"/empresa/{self.company_a.id}",
            data={
                "_csrf_token": token,
                "name": "Empresa A",
                "monthly_fee": "500,00",
                "lead_limit": "-1",
                "active": "yes",
            },
        )
        self.assertEqual(response.status_code, 302)
        hunter.db.session.refresh(self.company_a)
        self.assertEqual(self.company_a.lead_limit, 100)

    def test_invoice_creation_button_saves_charge(self):
        self.login_as(self.master)
        page = self.client.get("/financeiro/nova")
        token = self.csrf_from(page)
        response = self.client.post(
            "/financeiro/nova",
            data={
                "_csrf_token": token,
                "company_id": str(self.company_a.id),
                "description": "Mensalidade de teste",
                "amount": "199,90",
                "due_date": "2026-12-20",
            },
        )
        self.assertEqual(response.status_code, 302)
        invoice = hunter.Invoice.query.one()
        self.assertEqual(invoice.company_id, self.company_a.id)
        self.assertEqual(invoice.amount, 199.90)

    def test_master_create_routing_rule_button_saves_rule(self):
        self.login_as(self.master)
        page = self.client.get("/distribuicao")
        token = self.csrf_from(page)
        response = self.client.post(
            "/distribuicao",
            data={
                "_csrf_token": token,
                "name": "Regra de veículos",
                "company_id": str(self.company_a.id),
                "modality": hunter.MODALITIES[0],
                "state": "SP",
                "priority": "1",
            },
        )
        self.assertEqual(response.status_code, 302)
        rule = hunter.RoutingRule.query.one()
        self.assertEqual(rule.company_id, self.company_a.id)
        self.assertEqual(rule.priority, 1)

    def test_admin_cannot_assign_lead_to_other_company_collaborator(self):
        collaborator_b = self.make_user(
            "collab-b@test.local", hunter.ROLE_COLLABORATOR,
            self.company_b.id
        )
        hunter.db.session.commit()
        self.login_as(self.admin_a)
        page = self.client.get(f"/lead/{self.lead_a_assigned.id}")
        self.assertEqual(page.status_code, 200)
        token = self.csrf_from(page)
        response = self.client.post(
            f"/lead/{self.lead_a_assigned.id}",
            data={
                "_csrf_token": token,
                "status": "Novo",
                "notes": "Tentativa inválida",
                "assigned_user_id": str(collaborator_b.id),
            },
        )
        self.assertEqual(response.status_code, 400)
        hunter.db.session.refresh(self.lead_a_assigned)
        self.assertEqual(self.lead_a_assigned.assigned_user_id, self.collab_a.id)

    def test_distribution_button_shares_only_with_both_consents(self):
        authorized = hunter.Lead(
            company_id=None,
            name="Lead autorizado",
            phone="31999990004",
            modality=hunter.MODALITIES[0],
            status="Novo",
            consent_contact=True,
            consent_share=True,
        )
        contact_only = hunter.Lead(
            company_id=None,
            name="Lead sem compartilhamento",
            phone="31999990005",
            modality=hunter.MODALITIES[0],
            status="Novo",
            consent_contact=True,
            consent_share=False,
        )
        rule = hunter.RoutingRule(
            name="Veículos SP",
            modality=hunter.MODALITIES[0],
            company_id=self.company_a.id,
            priority=1,
            active=True,
        )
        hunter.db.session.add_all([authorized, contact_only, rule])
        hunter.db.session.commit()
        self.login_as(self.master)
        page = self.client.get("/distribuicao")
        self.assertEqual(page.status_code, 200)
        token = self.csrf_from(page)
        response = self.client.post(
            "/distribuicao/executar",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 302)
        hunter.db.session.refresh(authorized)
        hunter.db.session.refresh(contact_only)
        self.assertEqual(authorized.company_id, self.company_a.id)
        self.assertIsNone(contact_only.company_id)
        self.assertEqual(hunter.RoutingLog.query.count(), 1)

    def test_public_capture_keeps_partner_sharing_optional(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        token = self.csrf_from(page)
        response = self.client.post(
            "/captura",
            data={
                "_csrf_token": token,
                "name": "Pessoa de teste",
                "phone": "(11) 99999-0000",
                "email": "pessoa@test.local",
                "modality": hunter.MODALITIES[0],
                "consent_contact": "yes",
            },
        )
        self.assertEqual(response.status_code, 302)
        lead = hunter.Lead.query.filter_by(
            phone="11999990000"
        ).one()
        self.assertTrue(lead.consent_contact)
        self.assertFalse(lead.consent_share)
        self.assertIsNone(lead.company_id)

    def test_authenticated_lead_webhook_creates_and_deduplicates(self):
        source = self.create_source("Campanha autorizada", "test-integration-token")
        headers = {"Authorization": "Bearer test-integration-token"}
        payload = {
            "name": "Lead de integração",
            "phone": "11977776666",
            "email": "integracao@test.local",
            "modality": hunter.MODALITIES[0],
            "state": "SP",
            "city": "São Paulo",
            "source": "Campanha autorizada",
            "consent_contact": True,
            "consent_share": False,
            "consent_text": "Autorizo contato sobre minha solicitação.",
        }
        response = self.client.post(
            "/api/v1/leads",
            json=payload,
            headers=headers,
        )
        self.assertEqual(response.status_code, 201)
        body = response.get_json()
        self.assertEqual(body["status"], "created")
        self.assertFalse(body["distributed"])
        lead = hunter.Lead.query.filter_by(phone="11977776666").one()
        self.assertTrue(lead.consent_contact)
        self.assertFalse(lead.consent_share)
        self.assertIsNone(lead.company_id)
        hunter.db.session.refresh(source)
        self.assertIsNotNone(source.last_received_at)

        duplicate = self.client.post(
            "/api/v1/leads",
            json=payload,
            headers=headers,
        )
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.get_json()["status"], "duplicate")
        self.assertEqual(
            hunter.Lead.query.filter_by(phone="11977776666").count(),
            1,
        )

    def test_webhook_deduplicates_without_exposing_other_tenant_record(self):
        self.create_source("Fonte de campanha", "dedupe-token")
        response = self.client.post(
            "/api/v1/leads",
            json={
                "name": "Pessoa duplicada",
                "phone": self.lead_b.phone,
                "modality": hunter.MODALITIES[0],
                "consent_contact": True,
                "consent_share": False,
                "consent_text": "Autorizo contato.",
            },
            headers={"Authorization": "Bearer dedupe-token"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["status"], "duplicate")
        self.assertNotIn("lead_id", response.get_json())
        self.assertEqual(
            hunter.Lead.query.filter_by(phone=self.lead_b.phone).count(),
            1,
        )

    def test_lead_webhook_rejects_missing_consent_or_bad_token(self):
        self.create_source("Integração teste", "test-integration-token")
        payload = {
            "name": "Lead sem autorização",
            "phone": "11966665555",
            "modality": hunter.MODALITIES[0],
            "source": "Integração teste",
            "consent_contact": True,
            "consent_text": "Autorizo contato.",
        }
        unauthorized = self.client.post(
            "/api/v1/leads",
            json=payload,
            headers={"Authorization": "Bearer token-errado"},
        )
        self.assertEqual(unauthorized.status_code, 401)

        missing_share = self.client.post(
            "/api/v1/leads",
            json=payload,
            headers={"Authorization": "Bearer test-integration-token"},
        )
        self.assertEqual(missing_share.status_code, 400)
        self.assertEqual(
            hunter.Lead.query.filter_by(phone="11966665555").count(),
            0,
        )

    def test_master_can_create_integration_and_receive_one_time_token(self):
        self.login_as(self.master)
        page = self.client.get("/integracoes")
        token = self.csrf_from(page)
        response = self.client.post(
            "/integracoes",
            data={
                "_csrf_token": token,
                "name": "Parceiro de campanhas",
            },
        )
        self.assertEqual(response.status_code, 200)
        match = re.search(
            rb'<pre id="new-source-token"[^>]*>([^<]+)</pre>',
            response.data,
        )
        self.assertIsNotNone(match)
        raw_token = match.group(1).decode("utf-8")
        source = hunter.LeadSource.query.one()
        self.assertEqual(source.name, "Parceiro de campanhas")
        self.assertEqual(
            source.token_hash,
            hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
        )
        self.assertIn(b"no-store", response.headers.get("Cache-Control", "").encode())

    def test_master_can_activate_and_deactivate_integration(self):
        source = self.create_source("Fonte alternável", "toggle-token")
        self.login_as(self.master)
        page = self.client.get("/integracoes")
        token = self.csrf_from(page)
        response = self.client.post(
            f"/integracoes/{source.id}/alternar",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 302)
        hunter.db.session.refresh(source)
        self.assertFalse(source.active)
        rejected = self.client.post(
            "/api/v1/leads",
            json={
                "name": "Lead de fonte desligada",
                "phone": "11933332222",
                "modality": hunter.MODALITIES[0],
                "consent_contact": True,
                "consent_share": False,
                "consent_text": "Autorizo contato.",
            },
            headers={"Authorization": "Bearer toggle-token"},
        )
        self.assertEqual(rejected.status_code, 401)

        page = self.client.get("/integracoes")
        token = self.csrf_from(page)
        response = self.client.post(
            f"/integracoes/{source.id}/alternar",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 302)
        hunter.db.session.refresh(source)
        self.assertTrue(source.active)

    def test_admin_cannot_manage_global_integrations(self):
        self.login_as(self.admin_a)
        response = self.client.get("/integracoes")
        self.assertEqual(response.status_code, 403)

    def test_disabled_integration_token_is_rejected(self):
        self.create_source("Fonte desativada", "disabled-token", active=False)
        response = self.client.post(
            "/api/v1/leads",
            json={
                "name": "Lead não recebido",
                "phone": "11955554444",
                "modality": hunter.MODALITIES[0],
                "consent_contact": True,
                "consent_share": False,
                "consent_text": "Autorizo contato.",
            },
            headers={"Authorization": "Bearer disabled-token"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            hunter.Lead.query.filter_by(phone="11955554444").count(),
            0,
        )

    def test_webhook_requires_separate_sharing_consent_text(self):
        self.create_source("Parceiro LGPD", "lgpd-token")
        headers = {"Authorization": "Bearer lgpd-token"}
        payload = {
            "name": "Lead com compartilhamento",
            "phone": "11944443333",
            "modality": hunter.MODALITIES[0],
            "source": "Ignorada pelo servidor",
            "consent_contact": True,
            "consent_share": True,
            "consent_text": "Autorizo contato sobre meu pedido.",
        }
        invalid = self.client.post(
            "/api/v1/leads",
            json=payload,
            headers=headers,
        )
        self.assertEqual(invalid.status_code, 400)

        payload["consent_share_text"] = (
            "Autorizo compartilhar meus dados com parceiros para esta análise."
        )
        valid = self.client.post(
            "/api/v1/leads",
            json=payload,
            headers=headers,
        )
        self.assertEqual(valid.status_code, 201)
        lead = hunter.Lead.query.filter_by(phone="11944443333").one()
        self.assertTrue(lead.consent_share)
        self.assertIn("Autorizo contato", lead.consent_text)
        self.assertIn("Autorizo compartilhar", lead.consent_text)
        self.assertEqual(lead.source, "Parceiro LGPD")

    def test_webhook_auto_distributes_only_after_both_consents(self):
        self.create_source("Parceiro com distribuição", "auto-route-token")
        rule = hunter.RoutingRule(
            name="Veículos para Empresa A",
            modality=hunter.MODALITIES[0],
            company_id=self.company_a.id,
            active=True,
            priority=1,
        )
        hunter.db.session.add(rule)
        hunter.db.session.commit()
        response = self.client.post(
            "/api/v1/leads",
            json={
                "name": "Lead para distribuição automática",
                "phone": "11922221111",
                "modality": hunter.MODALITIES[0],
                "consent_contact": True,
                "consent_share": True,
                "consent_text": "Autorizo contato.",
                "consent_share_text": "Autorizo compartilhar com parceiro.",
            },
            headers={"Authorization": "Bearer auto-route-token"},
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.get_json()["distributed"])
        lead = hunter.Lead.query.filter_by(phone="11922221111").one()
        self.assertEqual(lead.company_id, self.company_a.id)
        self.assertEqual(hunter.RoutingLog.query.count(), 1)

    def test_auto_distribution_respects_company_lead_limit(self):
        self.create_source("Fonte limitada", "limit-token")
        self.company_b.lead_limit = 1
        hunter.db.session.add(hunter.RoutingLog(
            lead_id=self.lead_b.id,
            company_id=self.company_b.id,
            reason="Lead distribuído anteriormente neste mês",
            created_at=hunter.utc_now(),
        ))
        rule = hunter.RoutingRule(
            name="Destino lotado",
            modality=hunter.MODALITIES[0],
            company_id=self.company_b.id,
            active=True,
            priority=1,
        )
        hunter.db.session.add(rule)
        hunter.db.session.commit()
        response = self.client.post(
            "/api/v1/leads",
            json={
                "name": "Lead sem vaga",
                "phone": "11900001111",
                "modality": hunter.MODALITIES[0],
                "consent_contact": True,
                "consent_share": True,
                "consent_text": "Autorizo contato.",
                "consent_share_text": "Autorizo compartilhar com parceiro.",
            },
            headers={"Authorization": "Bearer limit-token"},
        )
        self.assertEqual(response.status_code, 201)
        self.assertFalse(response.get_json()["distributed"])
        lead = hunter.Lead.query.filter_by(phone="11900001111").one()
        self.assertIsNone(lead.company_id)

    def test_zero_company_lead_limit_means_unlimited(self):
        self.create_source("Fonte sem limite", "unlimited-token")
        self.company_a.lead_limit = 0
        rule = hunter.RoutingRule(
            name="Destino sem limite",
            modality=hunter.MODALITIES[0],
            company_id=self.company_a.id,
            active=True,
            priority=1,
        )
        hunter.db.session.add(rule)
        hunter.db.session.commit()
        response = self.client.post(
            "/api/v1/leads",
            json={
                "name": "Lead sem limite",
                "phone": "11899990000",
                "modality": hunter.MODALITIES[0],
                "consent_contact": True,
                "consent_share": True,
                "consent_text": "Autorizo contato.",
                "consent_share_text": "Autorizo compartilhar com parceiro.",
            },
            headers={"Authorization": "Bearer unlimited-token"},
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.get_json()["distributed"])
        lead = hunter.Lead.query.filter_by(phone="11899990000").one()
        self.assertEqual(lead.company_id, self.company_a.id)

    def test_public_form_auto_distributes_when_share_is_authorized(self):
        rule = hunter.RoutingRule(
            name="Consignado para Empresa A",
            modality=hunter.MODALITIES[3],
            company_id=self.company_a.id,
            active=True,
            priority=1,
        )
        hunter.db.session.add(rule)
        hunter.db.session.commit()
        page = self.client.get("/")
        token = self.csrf_from(page)
        response = self.client.post(
            "/captura",
            data={
                "_csrf_token": token,
                "name": "Pessoa autorizou parceiro",
                "phone": "11911112222",
                "modality": hunter.MODALITIES[3],
                "consent_contact": "yes",
                "consent_share": "yes",
            },
        )
        self.assertEqual(response.status_code, 302)
        lead = hunter.Lead.query.filter_by(phone="11911112222").one()
        self.assertEqual(lead.company_id, self.company_a.id)
        self.assertTrue(lead.consent_share)
        self.assertEqual(hunter.RoutingLog.query.count(), 1)



    def test_login_handles_database_query_failure_without_creating_session(self):
        with self.client.session_transaction() as sess:
            sess.clear()
        token = self.set_csrf()
        with patch.object(hunter, "current_user", return_value=None):
            with patch.object(
                type(hunter.User.query),
                "filter_by",
                side_effect=hunter.SQLAlchemyError("database unavailable"),
            ):
                response = self.client.post(
                    "/login",
                    data={
                        "_csrf_token": token,
                        "email": "master@test.local",
                        "password": "test-password-123",
                        "role": hunter.ROLE_MASTER,
                    },
                )

        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])
        with self.client.session_transaction() as sess:
            self.assertNotIn("uid", sess)


    def test_public_form_deduplicates_without_changing_existing_consent(self):
        page = self.client.get("/")
        token = self.csrf_from(page)
        response = self.client.post(
            "/captura",
            data={
                "_csrf_token": token,
                "name": "Tentativa de duplicação",
                "phone": "11999990001",
                "modality": hunter.MODALITIES[0],
                "consent_contact": "yes",
                "consent_share": "yes",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            hunter.Lead.query.filter_by(phone="11999990001").count(),
            1,
        )
        original = hunter.Lead.query.filter_by(phone="11999990001").one()
        self.assertEqual(original.company_id, self.company_a.id)
        self.assertFalse(original.consent_share)


    def test_master_can_block_and_reactivate_collaborator(self):
        self.login_as(self.master)
        page = self.client.get("/usuarios")
        token = self.csrf_from(page)
        response = self.client.post(
            f"/usuarios/{self.collab_a.id}/alternar",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            hunter.db.session.get(hunter.User, self.collab_a.id).active
        )

        self.login_as(self.master)
        page = self.client.get("/usuarios")
        token = self.csrf_from(page)
        response = self.client.post(
            f"/usuarios/{self.collab_a.id}/alternar",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            hunter.db.session.get(hunter.User, self.collab_a.id).active
        )

    def test_admin_can_manage_only_own_company_collaborators(self):
        self.collab_b = self.make_user(
            "collab-b@test.local", hunter.ROLE_COLLABORATOR,
            self.company_b.id
        )
        hunter.db.session.commit()
        self.login_as(self.admin_a)
        page = self.client.get("/usuarios")
        token = self.csrf_from(page)
        response = self.client.post(
            f"/usuarios/{self.collab_a.id}/alternar",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            hunter.db.session.get(hunter.User, self.collab_a.id).active
        )

        self.login_as(self.admin_a)
        page = self.client.get("/usuarios")
        token = self.csrf_from(page)
        response = self.client.post(
            f"/usuarios/{self.collab_b.id}/alternar",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(
            hunter.db.session.get(hunter.User, self.collab_b.id).active
        )

    def test_user_cannot_block_own_account(self):
        self.login_as(self.admin_a)
        page = self.client.get("/usuarios")
        token = self.csrf_from(page)
        response = self.client.post(
            f"/usuarios/{self.admin_a.id}/alternar",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(
            hunter.db.session.get(hunter.User, self.admin_a.id).active
        )


    def test_master_can_activate_and_deactivate_routing_rule(self):
        rule = hunter.RoutingRule(
            name="Regra controlada",
            company_id=self.company_a.id,
            modality=hunter.MODALITIES[0],
            active=True,
            priority=1,
        )
        hunter.db.session.add(rule)
        hunter.db.session.commit()

        self.login_as(self.master)
        page = self.client.get("/distribuicao")
        token = self.csrf_from(page)
        response = self.client.post(
            f"/distribuicao/regras/{rule.id}/alternar",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            hunter.db.session.get(hunter.RoutingRule, rule.id).active
        )

        page = self.client.get("/distribuicao")
        token = self.csrf_from(page)
        response = self.client.post(
            f"/distribuicao/regras/{rule.id}/alternar",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            hunter.db.session.get(hunter.RoutingRule, rule.id).active
        )

    def test_non_master_cannot_toggle_routing_rule(self):
        rule = hunter.RoutingRule(
            name="Regra protegida",
            company_id=self.company_a.id,
            modality=hunter.MODALITIES[0],
            active=True,
            priority=1,
        )
        hunter.db.session.add(rule)
        hunter.db.session.commit()

        self.login_as(self.admin_a)
        token = self.set_csrf()
        response = self.client.post(
            f"/distribuicao/regras/{rule.id}/alternar",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(
            hunter.db.session.get(hunter.RoutingRule, rule.id).active
        )

    def test_help_center_has_searchable_role_aware_guides(self):
        self.login_as(self.master)
        response = self.client.get("/ajuda?q=campanha")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Como funciona uma campanha".encode("utf-8"), response.data)
        self.assertIn("Integrações".encode("utf-8"), response.data)

    def test_help_center_has_central_support_and_local_assistant(self):
        self.login_as(self.master)
        response = self.client.get("/ajuda")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"vertikainteligenciaetecnologia@gmail.com", response.data)
        self.assertIn(b"(11) 94894-4355", response.data)
        self.assertIn(b"Assistente da Central de Ajuda", response.data)
        self.assertIn(b"hunterAssistantForm", response.data)
        self.assertIn(b"calculadora de redu", response.data.lower())

    def test_company_user_does_not_see_master_help_articles(self):
        self.login_as(self.admin_a)
        response = self.client.get("/ajuda")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Como gerenciar empresas e integrações".encode("utf-8"), response.data)

    def test_master_can_create_and_pause_multisector_campaign(self):
        self.login_as(self.master)
        page = self.client.get("/campanhas")
        self.assertEqual(page.status_code, 200)
        token = self.csrf_from(page)
        response = self.client.post("/campanhas", data={
            "_csrf_token": token,
            "name": "Clínicas — agendamento",
            "segment": "Saúde",
            "offer": "Sistema de agendamento",
            "region": "São Paulo",
            "target_profile": "Clínicas que declararam precisar organizar agendamentos",
            "qualification_questions": "Qual sistema utiliza?",
        })
        self.assertEqual(response.status_code, 302)
        campaign = hunter.Campaign.query.one()
        self.assertEqual(campaign.segment, "Saúde")
        self.assertEqual(campaign.status, "Ativa")
        token = self.set_csrf()
        response = self.client.post(
            f"/campanhas/{campaign.id}/alternar",
            data={"_csrf_token": token},
        )
        self.assertEqual(response.status_code, 302)
        hunter.db.session.refresh(campaign)
        self.assertEqual(campaign.status, "Pausada")

    def test_public_campaign_form_records_opt_in_and_campaign_origin(self):
        campaign = hunter.Campaign(
            name="Lojas — gestão", segment="Varejo",
            offer="Sistema de gestão", status="Ativa",
        )
        hunter.db.session.add(campaign)
        hunter.db.session.commit()
        page = self.client.get(f"/campanha/{campaign.id}/interesse")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("Modalidade *", page.get_data(as_text=True))
        token = self.csrf_from(page)
        response = self.client.post(
            f"/campanha/{campaign.id}/interesse",
            data={
                "_csrf_token": token,
                "name": "Interessado de Teste",
                "phone": "11966665555",
                "city": "São Paulo",
                "need": "Preciso organizar estoque",
                "consent_contact": "yes",
            },
        )
        self.assertEqual(response.status_code, 302)
        lead = hunter.Lead.query.filter_by(phone="11966665555").one()
        self.assertEqual(lead.campaign_id, campaign.id)
        self.assertEqual(lead.vertical, "Varejo")
        self.assertTrue(lead.consent_contact)
        self.assertFalse(lead.consent_share)



    def test_legacy_finance_campaign_migration_corrects_only_finance_labels(self):
        finance = hunter.Campaign(
            name="Captação automática — Redução de juros",
            segment="Redução de juros",
            offer="Prospecção empresarial",
            description="Funil independente criado pela Captação Automática do Master.",
            target_profile=json.dumps({"region": "São Paulo", "source": "Google Places API"}),
            status="Ativa",
        )
        retail = hunter.Campaign(
            name="Captação automática — Salão de beleza",
            segment="Salão de beleza",
            offer="Prospecção empresarial",
            description="Prospecção multissetorial",
            target_profile=json.dumps({"region": "São Paulo"}),
            status="Ativa",
        )
        hunter.db.session.add_all([finance, retail])
        hunter.db.session.commit()
        changed = hunter.migrate_legacy_finance_campaign_labels()
        self.assertEqual(changed, 1)
        self.assertEqual(finance.offer, "Juros e financiamentos")
        profile = json.loads(finance.target_profile)
        self.assertEqual(profile["region"], "São Paulo")
        self.assertEqual(profile["source"], "Formulário público com consentimento")
        self.assertTrue(profile["requires_opt_in"])
        self.assertEqual(retail.offer, "Prospecção empresarial")

    def test_finance_campaign_uses_dedicated_financing_fields(self):
        campaign = hunter.Campaign(
            name="Revisão de financiamento", segment="Redução de juros",
            offer="Juros e financiamentos", status="Ativa",
        )
        hunter.db.session.add(campaign)
        hunter.db.session.commit()
        page = self.client.get("/campanha/{}/interesse".format(campaign.id))
        body = page.get_data(as_text=True)
        self.assertIn("Modalidade *", body)
        self.assertIn("Banco ou financeira", body)
        token = self.csrf_from(page)
        response = self.client.post(
            "/campanha/{}/interesse".format(campaign.id),
            data={
                "_csrf_token": token,
                "name": "Cliente Financiamento",
                "phone": "11955554444",
                "finance_modality": "Veículo",
                "financial_institution": "Banco Exemplo",
                "contract_type": "Financiamento",
                "installment_value": "850,00",
                "outstanding_balance": "25000,00",
                "need": "Quero revisar os juros",
                "consent_contact": "yes",
            },
        )
        self.assertEqual(response.status_code, 302)
        lead = hunter.Lead.query.filter_by(phone="11955554444").one()
        self.assertEqual(lead.modality, "Veículo")
        self.assertEqual(lead.vertical, "Redução de juros")
        qualification = json.loads(lead.qualification_data)
        self.assertEqual(qualification["instituicao_financeira"], "Banco Exemplo")
        self.assertEqual(qualification["valor_parcela"], "850,00")

    def test_company_admin_can_create_campaign_for_own_company(self):
        self.login_as(self.admin_a)
        page = self.client.get("/campanhas")
        self.assertEqual(page.status_code, 200)
        token = self.csrf_from(page)
        response = self.client.post("/campanhas", data={
            "_csrf_token": token,
            "name": "Empresa A — captação",
            "segment": "Serviços",
            "offer": "Atendimento automatizado",
        })
        self.assertEqual(response.status_code, 302)
        campaign = hunter.Campaign.query.one()
        self.assertEqual(campaign.company_id, self.company_a.id)

    def test_collaborator_cannot_manage_campaigns(self):
        self.login_as(self.collab_a)
        response = self.client.get("/campanhas")
        self.assertEqual(response.status_code, 403)

    def test_webhook_accepts_multisector_campaign_and_is_idempotent(self):
        campaign = hunter.Campaign(
            name="Clínicas", segment="Saúde",
            offer="Agendamento online", status="Ativa",
        )
        hunter.db.session.add(campaign)
        hunter.db.session.flush()
        token = "test-source-token"
        source = self.create_source("Formulário parceiro", token)
        source.campaign_id = campaign.id
        source.provider = "Parceiro autorizado"
        hunter.db.session.commit()
        payload = {
            "external_lead_id": "partner-001",
            "name": "Lead de Teste",
            "phone": "11977776666",
            "category": "Agendamento online",
            "vertical": "Saúde",
            "qualification_answers": {"necessidade": "Agenda digital"},
            "consent_contact": True,
            "consent_share": False,
            "consent_text": "Autorizo contato para responder a esta solicitação.",
        }
        headers = {"Authorization": f"Bearer {token}"}
        response = self.client.post("/api/v1/leads", json=payload, headers=headers)
        self.assertEqual(response.status_code, 201)
        lead = hunter.Lead.query.filter_by(phone="11977776666").one()
        self.assertEqual(lead.campaign_id, campaign.id)
        self.assertEqual(lead.vertical, "Saúde")
        self.assertEqual(lead.source_id, source.id)
        self.assertGreater(lead.quality_score, 0)
        duplicate = self.client.post("/api/v1/leads", json=payload, headers=headers)
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(hunter.Lead.query.filter_by(phone="11977776666").count(), 1)


    def test_company_login_page_displays_vertika_and_tenant_brand(self):
        response = self.client.get(f"/login?empresa={self.company_a.id}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("VÉRTIKA".encode("utf-8"), response.data)
        self.assertIn("Empresa A".encode("utf-8"), response.data)
        self.login_as(self.admin_a)
        portal = self.client.get("/painel")
        self.assertIn("Empresa A".encode("utf-8"), portal.data)

    def test_company_admin_can_use_cnpj_lookup_and_invalid_input_is_rejected(self):
        self.login_as(self.admin_a)
        response = self.client.get("/api/cnpj/11111111111111")
        self.assertEqual(response.status_code, 400)

    def test_master_cnpj_lookup_rejects_invalid_checksum_without_external_call(self):
        self.login_as(self.master)
        response = self.client.get("/api/cnpj/11111111111111")
        self.assertEqual(response.status_code, 400)
        self.assertIn("CNPJ inválido", response.get_json()["error"])

    def test_contract_model_creates_secure_share_link_and_two_party_signatures(self):
        self.login_as(self.master)
        page = self.client.get("/contratos/novo")
        self.assertEqual(page.status_code, 200)
        self.assertIn("CONFIDENCIALIDADE".encode("utf-8"), page.data)
        token = self.csrf_from(page)
        response = self.client.post("/contratos/novo", data={
            "_csrf_token": token,
                "company_id": str(self.company_a.id),
            "template_type": "technology_services",
            "title": "Prestação de serviços — teste",
            "client_name": "Cliente Exemplo Ltda.",
            "client_document": "12345678000199",
            "provider_document": "12345678000195",
            "client_email": "cliente@example.test",
            "provider_name": "Vértika Inteligência & Tecnologia",
            "amount": "0",
            "contract_body": "Contrato de teste com cláusulas e objeto definidos.",
        })
        self.assertEqual(response.status_code, 200)
        contract = hunter.Contract.query.one()
        self.assertEqual(contract.company_id, self.company_a.id)
        self.assertEqual(contract.status, "Link gerado")
        self.assertEqual(contract.client_name, "Cliente Exemplo Ltda.")
        self.assertTrue(contract.signature_token_hash)
        self.assertIsNotNone(contract.signature_expires_at)

        match = re.search(
            rb'id="signature-link" readonly value="([^"]+)"',
            response.data
        )
        self.assertIsNotNone(match)
        public_url = match.group(1).decode("utf-8")
        token_value = public_url.rsplit("/", 1)[-1]

        public_page = self.client.get(f"/assinar/{token_value}")
        self.assertEqual(public_page.status_code, 200)
        public_csrf = self.csrf_from(public_page)
        signed = self.client.post(
            f"/assinar/{token_value}",
            data={
                "_csrf_token": public_csrf,
                "signer_name": "Representante Cliente",
                "accept": "yes",
            },
        )
        self.assertEqual(signed.status_code, 200)
        hunter.db.session.refresh(contract)
        self.assertIsNotNone(contract.client_signed_at)
        self.assertTrue(contract.client_signature_hash)

        self.login_as(self.master)
        internal_page = self.client.get(f"/contratos/{contract.id}")
        internal_csrf = self.csrf_from(internal_page)
        internal_signed = self.client.post(
            f"/contratos/{contract.id}/assinar-interno",
            data={
                "_csrf_token": internal_csrf,
                "signer_name": "Representante Vértika",
                "accept": "yes",
            },
        )
        self.assertEqual(internal_signed.status_code, 302)
        hunter.db.session.refresh(contract)
        self.assertEqual(contract.status, "Assinado")
        self.assertIsNotNone(contract.provider_signed_at)
        self.assertTrue(contract.provider_signature_hash)

    def test_admin_cannot_view_another_tenant_contract(self):
        other = hunter.Contract(
            company_id=self.company_b.id,
            title="Contrato privado",
            client_name="Empresa B",
            status="Enviado",
            contract_body="Conteúdo privado",
        )
        hunter.db.session.add(other)
        hunter.db.session.commit()
        self.login_as(self.admin_a)
        response = self.client.get(f"/contratos/{other.id}")
        self.assertEqual(response.status_code, 404)


    def test_alphanumeric_cnpj_checksum_is_supported(self):
        self.assertTrue(hunter.valid_cnpj("12.ABC.345/01DE-35"))
        self.assertTrue(hunter.valid_cnpj("00.000.000/0001-91"))
        self.assertFalse(hunter.valid_cnpj("12.ABC.345/01DE-34"))


    def test_alphanumeric_cnpj_lookup_uses_authorized_public_source(self):
        self.login_as(self.admin_a)
        payload = {
            "razao_social": "Empresa Alfanumérica Ltda.",
            "nome_fantasia": "Empresa Alfa",
            "descricao_situacao_cadastral": "ATIVA",
            "logradouro": "Rua Teste",
            "numero": "100",
            "municipio": "São Paulo",
            "uf": "SP",
            "cnae_fiscal_descricao": "Serviços de tecnologia",
        }
        with patch(
            "main.urllib.request.urlopen",
            return_value=io.BytesIO(__import__("json").dumps(payload).encode("utf-8")),
        ):
            response = self.client.get("/api/cnpj/12ABC34501DE35")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["name"], "Empresa Alfanumérica Ltda.")
        self.assertEqual(response.get_json()["cnpj"], "12ABC34501DE35")


    def test_master_company_creation_rejects_invalid_cnpj(self):
        self.login_as(self.master)
        page = self.client.get("/empresas/nova")
        token = self.csrf_from(page)
        response = self.client.post("/empresas/nova", data={
            "_csrf_token": token,
            "name": "Empresa com CNPJ inválido",
            "document": "11111111111111",
            "monthly_fee": "0",
            "lead_limit": "10",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            hunter.Company.query.filter_by(name="Empresa com CNPJ inválido").count(),
            0,
        )


    def test_branded_login_link_rejects_user_from_another_tenant(self):
        page = self.client.get(f"/login?empresa={self.company_b.id}")
        token = self.csrf_from(page)
        response = self.client.post(
            f"/login?empresa={self.company_b.id}",
            data={
                "_csrf_token": token,
                "email": "admin-a@test.local",
                "password": "test-password-123",
                "role": hunter.ROLE_ADMIN,
            },
        )
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as sess:
            self.assertNotIn("uid", sess)


    def test_contract_cannot_be_sent_without_identification_of_both_parties(self):
        self.login_as(self.master)
        page = self.client.get("/contratos/novo")
        token = self.csrf_from(page)
        response = self.client.post("/contratos/novo", data={
            "_csrf_token": token,
                "company_id": str(self.company_a.id),
            "template_type": "technology_services",
            "title": "Contrato sem identificação",
            "client_name": "Cliente sem documento",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(hunter.Contract.query.count(), 0)


    def test_admin_can_view_public_pricing_plans(self):
        self.login_as(self.admin_a)
        response = self.client.get("/planos")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Básico".encode("utf-8"), response.data)
        self.assertIn("Intermediário".encode("utf-8"), response.data)
        self.assertIn("Avançado".encode("utf-8"), response.data)
        self.assertIn(b"R$ 197,00", response.data)

    def test_master_can_edit_plan_price_and_limits(self):
        self.login_as(self.master)
        self.client.get("/planos")
        page = self.client.get("/admin/planos")
        token = self.csrf_from(page)
        plan = hunter.PricingPlan.query.filter_by(code="basico").one()
        response = self.client.post("/admin/planos", data={
            "_csrf_token": token,
            "plan_id": str(plan.id),
            "name": "Básico",
            "description": "Plano editado",
            "monthly_price": "219,00",
            "included_leads": "25",
            "extra_lead_price": "13,00",
            "max_users": "3",
            "max_campaigns": "2",
            "features": "Captação de leads\\nRelatórios",
            "active": "yes",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(plan.monthly_price, 219.0)
        self.assertEqual(plan.included_leads, 25)
        self.assertEqual(plan.max_users, 3)

    def test_company_admin_cannot_edit_public_pricing_catalog(self):
        self.login_as(self.admin_a)
        response = self.client.get("/admin/planos")
        self.assertEqual(response.status_code, 403)

    def test_upgrade_checkout_creates_pending_order_without_claiming_payment(self):
        self.company_a.document = "00000000000191"
        self.company_a.email = "financeiro@empresa-a.test"
        hunter.db.session.commit()
        self.login_as(self.admin_a)
        page = self.client.get("/planos")
        token = self.csrf_from(page)
        plan = hunter.PricingPlan.query.filter_by(code="intermediario").one()
        with patch("main.asaas_request", return_value={"id": "link_test_123", "url": "https://asaas.com/paymentLink/test123"}) as mocked:
            response = self.client.post(f"/planos/{plan.id}/checkout", data={"_csrf_token": token, "payment_method": "PIX"})
        self.assertEqual(response.status_code, 302)
        order = hunter.SubscriptionOrder.query.one()
        self.assertEqual(order.status, "PENDING")
        self.assertEqual(order.checkout_id, "link_test_123")
        self.assertEqual(order.checkout_url, "https://asaas.com/paymentLink/test123")
        self.assertEqual(order.payment_method, "PIX")
        self.assertEqual(mocked.call_args.args[0], "/paymentLinks")
        self.assertEqual(self.company_a.plan_name, "Inicial")


    def test_debit_option_is_visible_but_not_sent_to_asaas(self):
        self.company_a.document = "00000000000191"
        self.company_a.email = "financeiro@empresa-a.test"
        hunter.db.session.commit()
        self.login_as(self.admin_a)
        page = self.client.get("/planos")
        self.assertIn("Cartão de débito (integração pendente)", page.get_data(as_text=True))
        token = self.csrf_from(page)
        plan = hunter.PricingPlan.query.filter_by(code="intermediario").one()
        with patch("main.asaas_request") as mocked:
            response = self.client.post(
                f"/planos/{plan.id}/checkout",
                data={"_csrf_token": token, "payment_method": "DEBIT_CARD"},
            )
        self.assertEqual(response.status_code, 302)
        mocked.assert_not_called()
        self.assertEqual(hunter.SubscriptionOrder.query.count(), 0)

    def test_asaas_webhook_activates_plan_only_after_verified_paid_event(self):
        self.company_a.document = "00000000000191"
        self.company_a.email = "financeiro@empresa-a.test"
        hunter.db.session.commit()
        self.login_as(self.admin_a)
        page = self.client.get("/planos")
        token = self.csrf_from(page)
        plan = hunter.PricingPlan.query.filter_by(code="avancado").one()
        with patch("main.asaas_request", return_value={"id": "link_paid_123", "url": "https://asaas.com/paymentLink/paid123"}) as mocked:
            self.client.post(f"/planos/{plan.id}/checkout", data={"_csrf_token": token, "payment_method": "BOLETO"})
        self.assertEqual(mocked.call_args.args[1]["dueDateLimitDays"], 10)
        order = hunter.SubscriptionOrder.query.one()
        previous_token = os.environ.get("ASAAS_WEBHOOK_TOKEN")
        os.environ["ASAAS_WEBHOOK_TOKEN"] = "webhook-test-secret"
        try:
            payload = {
                "id": "evt_test_001",
                "event": "PAYMENT_CONFIRMED",
                "payment": {
                    "id": "pay_test_001",
                    "paymentLink": order.checkout_id
                }
            }
            response = self.client.post(
                "/webhooks/asaas",
                json=payload,
                headers={"asaas-access-token": "webhook-test-secret"}
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(order.status, "PAID")
            self.assertEqual(self.company_a.plan_name, "Avançado")
            self.assertEqual(self.company_a.monthly_fee, 797.0)
            duplicate = self.client.post(
                "/webhooks/asaas",
                json=payload,
                headers={"asaas-access-token": "webhook-test-secret"}
            )
            self.assertTrue(duplicate.get_json()["duplicate"])
        finally:
            if previous_token is None:
                os.environ.pop("ASAAS_WEBHOOK_TOKEN", None)
            else:
                os.environ["ASAAS_WEBHOOK_TOKEN"] = previous_token

    def test_asaas_webhook_rejects_missing_or_invalid_secret(self):
        response = self.client.post(
            "/webhooks/asaas",
            json={"id": "evt-no-secret", "event": "CHECKOUT_PAID"},
            headers={"asaas-access-token": "wrong"}
        )
        self.assertEqual(response.status_code, 401)


    def test_basic_plan_enforces_company_user_limit(self):
        self.company_a.plan_name = "Básico"
        hunter.db.session.commit()
        self.login_as(self.admin_a)
        self.client.get("/planos")
        page = self.client.get("/usuarios/novo")
        token = self.csrf_from(page)
        response = self.client.post("/usuarios/novo", data={
            "_csrf_token": token,
            "name": "Pessoa extra",
            "email": "extra-a@test.local",
            "password": "test-password-123",
        })
        self.assertEqual(response.status_code, 302)
        self.assertIsNone(hunter.User.query.filter_by(email="extra-a@test.local").first())

    def test_basic_plan_enforces_active_campaign_limit(self):
        self.login_as(self.admin_a)
        self.client.get("/planos")
        self.company_a.plan_name = "Básico"
        hunter.db.session.add(hunter.Campaign(
            company_id=self.company_a.id,
            name="Campanha existente",
            segment="Serviços locais",
            offer="Diagnóstico",
            status="Ativa",
            created_by=self.admin_a.id,
        ))
        hunter.db.session.commit()
        self.login_as(self.admin_a)
        page = self.client.get("/campanhas")
        token = self.csrf_from(page)
        response = self.client.post("/campanhas", data={
            "_csrf_token": token,
            "name": "Campanha extra",
            "segment": "Serviços locais",
            "offer": "Agendamento",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            hunter.Campaign.query.filter_by(company_id=self.company_a.id).count(),
            1
        )

    def test_monthly_lead_distribution_quota_resets_by_month(self):
        self.company_a.plan_name = "Básico"
        self.company_a.lead_limit = 1
        last_month = (hunter.utc_now().replace(day=1) - hunter.timedelta(days=1))
        self.lead_a_assigned.created_at = last_month
        self.lead_a_unassigned.created_at = last_month
        hunter.db.session.add(hunter.RoutingRule(
            name="Regra geral",
            company_id=self.company_a.id,
            active=True,
            priority=1,
        ))
        first = hunter.Lead(
            name="Lead consentido 1", phone="11911110001",
            modality=hunter.MODALITIES[0], status="Novo",
            consent_contact=True, consent_share=True,
            created_at=hunter.utc_now()
        )
        second = hunter.Lead(
            name="Lead consentido 2", phone="11911110002",
            modality=hunter.MODALITIES[0], status="Novo",
            consent_contact=True, consent_share=True,
            created_at=hunter.utc_now()
        )
        hunter.db.session.add_all([first, second])
        hunter.db.session.commit()
        self.assertTrue(hunter.distribute_one_lead(first))
        self.assertFalse(hunter.distribute_one_lead(second))
        self.assertEqual(first.company_id, self.company_a.id)
        self.assertIsNone(second.company_id)

    def test_contract_form_prefills_provider_identity_from_environment(self):
        self.login_as(self.master)
        old_cnpj = os.environ.get("VERTIKA_CNPJ")
        old_address = os.environ.get("VERTIKA_ADDRESS")
        os.environ["VERTIKA_CNPJ"] = "12ABC34501DE35"
        os.environ["VERTIKA_ADDRESS"] = "Rua da Empresa, 100"
        try:
            response = self.client.get("/contratos/novo")
            self.assertEqual(response.status_code, 200)
            self.assertIn(b'value="12ABC34501DE35"', response.data)
            self.assertIn(b'value="Rua da Empresa, 100"', response.data)
        finally:
            if old_cnpj is None:
                os.environ.pop("VERTIKA_CNPJ", None)
            else:
                os.environ["VERTIKA_CNPJ"] = old_cnpj
            if old_address is None:
                os.environ.pop("VERTIKA_ADDRESS", None)
            else:
                os.environ["VERTIKA_ADDRESS"] = old_address


    def test_master_can_save_company_profile_and_help_center_uses_normalized_contact(self):
        self.login_as(self.master)
        page = self.client.get("/master/dados-vertika")
        self.assertEqual(page.status_code, 200)
        token = self.csrf_from(page)
        response = self.client.post("/master/dados-vertika", data={
            "_csrf_token": token,
            "brand_name": "Vértika Inteligência & Tecnologia",
            "legal_name": "Razão Social de Teste LTDA",
            "registered_trade_name": "Vértika",
            "cnpj": "51.124.566/0001-66",
            "responsible_name": "Responsável de Teste",
            "address": "Rua de Teste, 100, São Paulo/SP",
            "phone": "+55 (11) 94894-4355",
            "email": "suporte@vertika.test",
        })
        self.assertEqual(response.status_code, 302)
        with hunter.db.engine.connect() as connection:
            cnpj = connection.exec_driver_sql(
                "SELECT setting_value FROM master_company_profile WHERE setting_key = 'cnpj'"
            ).scalar_one()
        self.assertEqual(cnpj, "51.124.566/0001-66")
        help_page = self.client.get("/ajuda")
        self.assertEqual(help_page.status_code, 200)
        self.assertIn(b"suporte@vertika.test", help_page.data)
        self.assertIn(b"wa.me/5511948944355", help_page.data)

    def test_company_admin_cannot_edit_master_company_profile(self):
        self.login_as(self.admin_a)
        response = self.client.get("/master/dados-vertika")
        self.assertEqual(response.status_code, 403)

    def test_meta_webhook_preserves_campaign_profile_and_routes_only_with_share_consent(self):
        campaign = hunter.Campaign(
            company_id=None,
            name="Meta Lead Ads — teste",
            segment="Redução de juros",
            offer="Atendimento de interesse declarado",
            description="Campanha de teste isolado",
            target_profile=json.dumps({
                "kind": "VH_INTENT_CAPTURE",
                "provider": "Meta Lead Ads",
                "target_count": 50,
                "captured_count": 0,
            }),
            qualification_questions="{}",
            status="Ativa",
            created_by=self.master.id,
        )
        rule = hunter.RoutingRule(
            name="Rota teste",
            company_id=self.company_a.id,
            active=True,
            priority=1,
        )
        hunter.db.session.add_all([campaign, rule])
        hunter.db.session.commit()
        self.login_as(self.master)
        page = self.client.get(
            f"/master/captacao-intencao/{campaign.id}/configurar-meta"
        )
        self.assertEqual(page.status_code, 200)
        token = self.csrf_from(page)
        saved = self.client.post(
            f"/master/captacao-intencao/{campaign.id}/configurar-meta",
            data={
                "_csrf_token": token,
                "form_id": "form-test-01",
                "consent_field": "allow_contact",
                "consent_text": "Autorizo contato da empresa sobre minha solicitação.",
                "share_field": "allow_share",
                "share_consent_text": "Autorizo separadamente o compartilhamento dos meus dados com a empresa parceira para esta solicitação.",
            },
        )
        self.assertEqual(saved.status_code, 302)
        remote_lead = {
            "id": "meta-lead-test-01",
            "form_id": "form-test-01",
            "created_time": "2026-12-05T10:00:00+0000",
            "field_data": [
                {"name": "full_name", "values": ["Pessoa Teste"]},
                {"name": "phone_number", "values": ["11999998888"]},
                {"name": "allow_contact", "values": ["yes"]},
                {"name": "allow_share", "values": ["yes"]},
            ],
        }

        class FakeResponse:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return json.dumps(remote_lead).encode("utf-8")

        old_secret = os.environ.get("META_APP_SECRET")
        old_token = os.environ.get("META_PAGE_ACCESS_TOKEN")
        os.environ["META_APP_SECRET"] = "meta-test-secret"
        os.environ["META_PAGE_ACCESS_TOKEN"] = "meta-test-page-token"
        raw = json.dumps({
            "object": "page",
            "entry": [{
                "id": "page-test-01",
                "changes": [{
                    "field": "leadgen",
                    "value": {"leadgen_id": "meta-lead-test-01"},
                }],
            }],
        }).encode("utf-8")
        signature = "sha256=" + hmac.new(
            b"meta-test-secret", raw, hashlib.sha256
        ).hexdigest()
        try:
            rejected = self.client.post(
                "/webhooks/meta/leadgen",
                data=raw,
                content_type="application/json",
                headers={"X-Hub-Signature-256": "sha256=invalid"},
            )
            self.assertEqual(rejected.status_code, 401)
            with patch("meta_lead_ads.urllib.request.urlopen", return_value=FakeResponse()):
                response = self.client.post(
                    "/webhooks/meta/leadgen",
                    data=raw,
                    content_type="application/json",
                    headers={"X-Hub-Signature-256": signature},
                )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json()["results"], ["created"])
            hunter.db.session.refresh(campaign)
            stored_profile = json.loads(campaign.target_profile)
            stored_config = json.loads(campaign.qualification_questions)
            self.assertEqual(stored_profile["kind"], "VH_INTENT_CAPTURE")
            self.assertEqual(stored_profile["provider"], "Meta Lead Ads")
            self.assertEqual(stored_profile["captured_count"], 1)
            self.assertEqual(stored_config["meta_form_id"], "form-test-01")
            imported = hunter.Lead.query.filter_by(
                external_lead_id="meta-lead-test-01"
            ).one()
            self.assertTrue(imported.consent_contact)
            self.assertTrue(imported.consent_share)
            self.assertIn("Autorizo separadamente o compartilhamento", imported.consent_text)
            self.assertEqual(imported.company_id, self.company_a.id)
        finally:
            if old_secret is None:
                os.environ.pop("META_APP_SECRET", None)
            else:
                os.environ["META_APP_SECRET"] = old_secret
            if old_token is None:
                os.environ.pop("META_PAGE_ACCESS_TOKEN", None)
            else:
                os.environ["META_PAGE_ACCESS_TOKEN"] = old_token

    def test_webhook_source_cannot_redirect_lead_to_another_campaign(self):
        assigned = hunter.Campaign(
            company_id=None,
            name="Campanha vinculada",
            segment="Financeiro",
            offer="Análise",
            status="Ativa",
            created_by=self.master.id,
        )
        other = hunter.Campaign(
            company_id=None,
            name="Outra campanha",
            segment="Tecnologia",
            offer="Automação",
            status="Ativa",
            created_by=self.master.id,
        )
        hunter.db.session.add_all([assigned, other])
        hunter.db.session.commit()
        source = self.create_source("Fonte vinculada", "bound-source-token")
        source.campaign_id = assigned.id
        hunter.db.session.commit()

        response = self.client.post(
            "/api/v1/leads",
            json={
                "name": "Tentativa de redirecionamento",
                "phone": "11988887777",
                "campaign_id": other.id,
                "consent_contact": True,
                "consent_share": False,
                "consent_text": "Autorizo contato.",
            },
            headers={"Authorization": "Bearer bound-source-token"},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            hunter.Lead.query.filter_by(phone="11988887777").count(),
            0,
        )


    def test_company_admin_cannot_create_contracts_and_only_sees_sent_ones(self):
        draft = hunter.Contract(
            company_id=self.company_a.id,
            title="Rascunho interno Vértika",
            status="Rascunho",
        )
        sent = hunter.Contract(
            company_id=self.company_a.id,
            title="Contrato encaminhado",
            status="Enviado",
            sent_at=hunter.utc_now(),
        )
        hunter.db.session.add_all([draft, sent])
        hunter.db.session.commit()
        self.login_as(self.admin_a)
        self.assertEqual(self.client.get("/contratos/novo").status_code, 403)
        response = self.client.get("/contratos")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Contrato encaminhado".encode("utf-8"), response.data)
        self.assertNotIn("Rascunho interno Vértika".encode("utf-8"), response.data)


    def test_collaborator_can_set_personal_monthly_conversion_goal(self):
        self.login_as(self.collab_a)
        page = self.client.get("/painel")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Minha meta do mês".encode("utf-8"), page.data)
        token = self.csrf_from(page)
        response = self.client.post(
            "/minha-meta",
            data={"_csrf_token": token, "monthly_goal": "12"},
        )
        self.assertEqual(response.status_code, 302)
        saved = hunter.AuditLog.query.filter_by(
            user_id=self.collab_a.id,
            action="META_COMERCIAL",
        ).one()
        self.assertIn('"target": 12', saved.details)
        refreshed = self.client.get("/painel")
        self.assertIn(b'value="12"', refreshed.data)


if __name__ == "__main__":
    unittest.main()
