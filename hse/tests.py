import json

from django.core.management import call_command
from django.test import TestCase, override_settings

from hse.models import Activity

PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAh"
       "KmMIQAAAABJRU5ErkJggg==")


@override_settings(MEDIA_ROOT="/tmp/electropermit-test-media")
class PermitWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", verbosity=0)

    def login(self, username):
        r = self.client.post("/api/auth/login/", {"username": username, "password": "demo12345"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200)
        return {"HTTP_AUTHORIZATION": "Bearer " + r.json()["access"]}

    def post(self, url, data, auth):
        return self.client.post(url, json.dumps(data), content_type="application/json", **auth)

    def make_permit(self, auth, activity):
        body = dict(
            activity=activity.id, site=1, location="Poste HT", works_manager="Jean", headcount=4,
            start_at="2026-12-17T08:00:00Z", end_at="2026-12-17T17:00:00Z", materials="VAT",
            description="Remplacement", ppe=["Casque"], commitment=True, risks=activity.risk_template,
            checks=[{"label": c, "answer": "OUI"} for c in activity.checks], new_photos=[PNG],
        )
        return self.post("/api/permits/", body, auth)

    def test_full_cycle_and_rights(self):
        sup, resp = self.login("superviseur"), self.login("responsable")
        act = Activity.objects.get(name="Consignation électrique")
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
        act = Activity.objects.get(name="Travail à froid")
        pid = self.make_permit(sup, act).json()["id"]
        self.assertEqual(self.client.get(f"/api/permits/{pid}/", **sup).json()["status"], "TRANSMIS")
        # Un superviseur ne voit pas les permis d'un collègue
        self.assertEqual(self.client.get(f"/api/permits/{pid}/", **sup2).status_code, 404)
        self.assertEqual(self.client.get("/api/dashboard/", **sup).status_code, 403)

    def test_offline_resend_is_idempotent(self):
        sup = self.login("superviseur")
        act = Activity.objects.get(name="Travail à froid")
        body_uuid = "5b3c1d7e-1111-4222-8333-944455556666"
        ids = set()
        for _ in range(2):
            body = dict(activity=act.id, site=1, location="A", works_manager="B", headcount=1,
                        start_at="2026-12-17T08:00:00Z", end_at="2026-12-17T09:00:00Z", materials="x",
                        description="y", commitment=True, risks=act.risk_template, client_uuid=body_uuid)
            ids.add(self.post("/api/permits/", body, sup).json()["id"])
        self.assertEqual(len(ids), 1)


    def test_edit_in_progress_requires_revalidation(self):
        sup, resp = self.login("superviseur"), self.login("responsable")
        act = Activity.objects.get(name="Consignation électrique")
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
        pid = self.make_permit(sup, Activity.objects.get(name="Espace confiné")).json()["id"]
        r = self.client.get(f"/api/permits/{pid}/pdf/", **sup)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        # Un autre superviseur ne peut pas télécharger la fiche
        self.assertEqual(self.client.get(f"/api/permits/{pid}/pdf/", **self.login("superviseur2")).status_code, 404)
