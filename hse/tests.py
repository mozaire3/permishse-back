import json

from django.core.management import call_command
from django.test import TestCase, override_settings

from django_tenants.utils import schema_context

from hse.models import Activity, Zone

PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAh"
       "KmMIQAAAABJRU5ErkJggg==")


@override_settings(MEDIA_ROOT="/tmp/electropermit-test-media")
class PermitWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", verbosity=0)

    @property
    def zone(self):
        with schema_context("demo"):
            return Zone.objects.filter(chantier__name="Digue Est").first()

    @staticmethod
    def activity(name):
        with schema_context("demo"):
            return Activity.objects.get(name=name)

    def login(self, username):
        r = self.client.post("/api/auth/login/", {"username": username, "password": "demo12345"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200)
        return {"HTTP_AUTHORIZATION": "Bearer " + r.json()["access"]}

    def post(self, url, data, auth):
        return self.client.post(url, json.dumps(data), content_type="application/json", **auth)

    def make_permit(self, auth, activity):
        body = dict(
            activity=activity.id, site=self.zone.chantier_id, zone=self.zone.id, location="Poste HT",
            gps_lat="6.351234", gps_lng="2.432100", gps_accuracy=12, works_manager="Jean", headcount=4,
            start_at="2026-12-17T08:00:00Z", end_at="2026-12-17T17:00:00Z", materials="VAT",
            description="Remplacement", ppe=["Casque"], commitment=True, risks=activity.risk_template,
            checks=[{"label": c, "answer": "OUI"} for c in activity.checks], new_photos=[PNG],
        )
        return self.post("/api/permits/", body, auth)

    def test_full_cycle_and_rights(self):
        sup, resp = self.login("superviseur"), self.login("responsable")
        act = self.activity("Consignation électrique")
        r = self.make_permit(sup, act)
        self.assertEqual(r.status_code, 201)
        pid = r.json()["id"]
        self.assertEqual(r.json()["status"], "EN_ATTENTE")
        self.assertEqual(r.json()["risk_level"], "CRITIQUE")

        act_url = f"/api/permits/{pid}/act/"
        self.assertEqual(self.post(act_url, {"action": "validate"}, sup).status_code, 403)
        self.assertEqual(self.post(act_url, {"action": "refuse"}, resp).status_code, 400)  # motif requis
        self.assertEqual(self.post(act_url, {"action": "request_correction", "comment": "VAT ?"}, resp)
                         .json()["status"], "A_CORRIGER")
        r = self.client.patch(f"/api/permits/{pid}/", json.dumps({"description": "Corrigé"}),
                              content_type="application/json", **sup)
        self.assertEqual(r.json()["status"], "EN_ATTENTE")
        self.assertEqual(self.post(act_url, {"action": "validate"}, resp).json()["status"], "VALIDE")
        self.assertEqual(self.post(act_url, {"action": "finish"}, sup).json()["status"], "TERMINE")
        self.assertEqual(self.post(act_url, {"action": "close"}, resp).json()["status"], "CLOTURE")

    def test_information_circuit_and_isolation(self):
        sup, sup2 = self.login("superviseur"), self.login("superviseur2")
        act = self.activity("Travail à froid")
        pid = self.make_permit(sup, act).json()["id"]
        self.assertEqual(self.client.get(f"/api/permits/{pid}/", **sup).json()["status"], "TRANSMIS")
        # Un superviseur ne voit pas les permis d'un collègue
        self.assertEqual(self.client.get(f"/api/permits/{pid}/", **sup2).status_code, 404)
        self.assertEqual(self.client.get("/api/dashboard/", **sup).status_code, 403)

    def test_offline_resend_is_idempotent(self):
        sup = self.login("superviseur")
        act = self.activity("Travail à froid")
        body_uuid = "5b3c1d7e-1111-4222-8333-944455556666"
        ids = set()
        for _ in range(2):
            body = dict(activity=act.id, site=self.zone.chantier_id, zone=self.zone.id, location="A", works_manager="B", headcount=1,
                        start_at="2026-12-17T08:00:00Z", end_at="2026-12-17T09:00:00Z", materials="x",
                        description="y", commitment=True, risks=act.risk_template, client_uuid=body_uuid)
            ids.add(self.post("/api/permits/", body, sup).json()["id"])
        self.assertEqual(len(ids), 1)


    def test_edit_in_progress_requires_revalidation(self):
        sup, resp = self.login("superviseur"), self.login("responsable")
        act = self.activity("Consignation électrique")
        pid = self.make_permit(sup, act).json()["id"]
        self.post(f"/api/permits/{pid}/act/", {"action": "validate"}, resp)
        patch = lambda auth, data: self.client.patch(f"/api/permits/{pid}/", json.dumps(data),
                                                     content_type="application/json", **auth)
        r = patch(sup, {"headcount": 6})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "EN_ATTENTE")
        self.assertTrue(any(e["action"] == "MODIFIE" for e in r.json()["events"]))
        # Modification d'un permis en attente : statut conservé
        self.assertEqual(patch(sup, {"headcount": 5}).json()["status"], "EN_ATTENTE")
        # Autre superviseur interdit, permis terminé non modifiable
        self.assertIn(patch(self.login("superviseur2"), {"headcount": 1}).status_code, (403, 404))
        self.post(f"/api/permits/{pid}/act/", {"action": "validate"}, resp)
        self.post(f"/api/permits/{pid}/act/", {"action": "finish"}, sup)
        self.assertEqual(patch(sup, {"headcount": 2}).status_code, 400)


@override_settings(MEDIA_ROOT="/tmp/electropermit-test-media")
class PermitPdfTests(PermitWorkflowTests):
    def test_pdf_download(self):
        sup = self.login("superviseur")
        pid = self.make_permit(sup, self.activity("Espace confiné")).json()["id"]
        r = self.client.get(f"/api/permits/{pid}/pdf/", **sup)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        # Un autre superviseur ne peut pas télécharger la fiche
        self.assertEqual(self.client.get(f"/api/permits/{pid}/pdf/", **self.login("superviseur2")).status_code, 404)


class MultiTenantTests(PermitWorkflowTests):
    def test_signup_creates_isolated_company(self):
        sup = self.login("superviseur")
        self.make_permit(sup, self.activity("Travail à froid"))

        r = self.client.post("/api/auth/signup/", json.dumps({
            "organization": "Sogea Bénin", "first_name": "Ana", "last_name": "Dossou",
            "email": "Ana@Sogea.bj", "password": "motdepasse123"}), content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["user"]["organization_name"], "Sogea Bénin")
        self.assertTrue(r.json()["user"]["is_responsable"])
        other = {"HTTP_AUTHORIZATION": "Bearer " + r.json()["access"]}

        # Nouvelle entreprise : activités types chargées, aucun permis ni compte d'une autre entreprise
        self.assertGreater(len(self.client.get("/api/activities/", **other).json()), 0)
        self.assertEqual(self.client.get("/api/permits/", **other).json()["count"], 0)
        users = [u["username"] for u in self.client.get("/api/auth/users/", **other).json()]
        self.assertEqual(users, ["ana@sogea.bj"])
        # Et la démo ne voit pas le nouveau compte
        demo_users = [u["username"] for u in self.client.get("/api/auth/users/", **self.login("responsable")).json()]
        self.assertNotIn("ana@sogea.bj", demo_users)
        # Connexion avec l'e-mail, adresse déjà prise refusée
        self.login_as("ana@sogea.bj", "motdepasse123")
        r = self.client.post("/api/auth/signup/", json.dumps({
            "organization": "X", "first_name": "A", "last_name": "B", "email": "ana@sogea.bj",
            "password": "motdepasse123"}), content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def login_as(self, username, password):
        r = self.client.post("/api/auth/login/", {"username": username, "password": password},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)


class ZoneTests(PermitWorkflowTests):
    def test_zone_required_and_must_match_chantier(self):
        sup = self.login("superviseur")
        act = self.activity("Travail à froid")
        with schema_context("demo"):
            other = Zone.objects.exclude(chantier_id=self.zone.chantier_id).first()
        base = dict(activity=act.id, site=self.zone.chantier_id, location="A", works_manager="B", headcount=1,
                    start_at="2026-12-17T08:00:00Z", end_at="2026-12-17T09:00:00Z", materials="x",
                    description="y", commitment=True, risks=act.risk_template)
        r = self.post("/api/permits/", base, sup)
        self.assertEqual(r.status_code, 400)
        self.assertIn("zone", r.json())
        r = self.post("/api/permits/", {**base, "zone": other.id}, sup)
        self.assertEqual(r.status_code, 400)
        r = self.post("/api/permits/", {**base, "zone": self.zone.id, "gps_lat": "6.35", "gps_lng": "2.43"}, sup)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["zone_name"], self.zone.name)
        self.assertEqual(r.json()["gps_lat"], "6.350000")
        sites = self.client.get("/api/sites/", **sup).json()
        self.assertTrue(any(z["name"] == self.zone.name for s in sites for z in s["zones"]))
