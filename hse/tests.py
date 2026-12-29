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

    def validate_fully(self, pid, resp):
        """Visa du responsable puis de la mission de contrôle."""
        self.post(f"/api/permits/{pid}/act/", {"action": "validate"}, resp)
        r = self.post(f"/api/permits/{pid}/act/", {"action": "validate"}, self.login("controle"))
        self.assertEqual(r.json()["status"], "VALIDE", r.content)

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
        self.assertEqual(self.post(act_url, {"action": "validate"}, resp).json()["status"], "A_CONTROLER")
        self.assertEqual(self.post(act_url, {"action": "validate"}, self.login("controle")).json()["status"], "VALIDE")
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
        self.validate_fully(pid, resp)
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
        self.validate_fully(pid, resp)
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


class ControlMissionTests(PermitWorkflowTests):
    def test_control_mission_is_final_step(self):
        sup, resp, ctrl = self.login("superviseur"), self.login("responsable"), self.login("controle")
        pid = self.make_permit(sup, self.activity("Consignation électrique")).json()["id"]
        url = f"/api/permits/{pid}/act/"
        # La mission de contrôle n'intervient pas avant le responsable
        self.assertEqual(self.post(url, {"action": "validate"}, ctrl).status_code, 400)
        r = self.post(url, {"action": "validate"}, resp).json()
        self.assertEqual(r["status"], "A_CONTROLER")
        # Le responsable ne peut pas donner le visa final
        self.assertEqual(self.post(url, {"action": "validate"}, resp).status_code, 400)
        # La mission de contrôle voit le permis, ses actions et une notification
        detail = self.client.get(f"/api/permits/{pid}/", **ctrl).json()
        self.assertEqual(set(detail["allowed_actions"]), {"validate", "request_correction", "observe", "refuse", "message"})
        notes = self.client.get("/api/notifications/", **ctrl).json()
        notes = notes["results"] if isinstance(notes, dict) else notes
        self.assertTrue(any("à contrôler" in n["title"] for n in notes))
        # Observation puis refus avec motif obligatoire
        self.assertEqual(self.post(url, {"action": "observe", "comment": "Balisage ?"}, ctrl).status_code, 200)
        self.assertEqual(self.post(url, {"action": "refuse"}, ctrl).status_code, 400)
        r = self.post(url, {"action": "request_correction", "comment": "Ajouter la VAT"}, ctrl).json()
        self.assertEqual(r["status"], "A_CORRIGER")
        # Le superviseur corrige → retour chez le responsable, puis visa final
        r = self.client.patch(f"/api/permits/{pid}/", json.dumps({"description": "VAT ajoutée"}),
                              content_type="application/json", **sup)
        self.assertEqual(r.json()["status"], "EN_ATTENTE")
        self.validate_fully(pid, resp)
        # La mission de contrôle accède au tableau de bord mais pas à l'administration
        self.assertEqual(self.client.get("/api/dashboard/", **ctrl).status_code, 200)
        self.assertEqual(self.client.post("/api/sites/", json.dumps({"name": "X"}),
                                          content_type="application/json", **ctrl).status_code, 403)

    def test_without_control_mission_manager_validation_is_final(self):
        from accounts.models import User
        User.objects.filter(username="controle").update(is_active=False)
        sup, resp = self.login("superviseur"), self.login("responsable")
        pid = self.make_permit(sup, self.activity("Consignation électrique")).json()["id"]
        r = self.post(f"/api/permits/{pid}/act/", {"action": "validate"}, resp).json()
        self.assertEqual(r["status"], "VALIDE")


class PermitMessageTests(PermitWorkflowTests):
    def test_reply_to_observation(self):
        sup, resp = self.login("superviseur"), self.login("responsable")
        pid = self.make_permit(sup, self.activity("Consignation électrique")).json()["id"]
        url = f"/api/permits/{pid}/act/"
        p = self.post(url, {"action": "observe", "comment": "Le balisage est-il en place ?"}, resp).json()
        obs = [e for e in p["events"] if e["action"] == "OBSERVATION"][-1]
        self.assertIn("message", self.client.get(f"/api/permits/{pid}/", **sup).json()["allowed_actions"])
        # Message vide refusé ; réponse du superviseur sans changer le statut
        self.assertEqual(self.post(url, {"action": "message", "comment": " "}, sup).status_code, 400)
        r = self.post(url, {"action": "message", "comment": "Oui, depuis 7 h.", "reply_to": obs["id"]}, sup).json()
        self.assertEqual(r["status"], "EN_ATTENTE")
        reply = r["events"][-1]
        self.assertEqual(reply["action"], "MESSAGE")
        self.assertEqual(reply["reply_to"], obs["id"])
        self.assertEqual(reply["reply_to_excerpt"]["comment"], "Le balisage est-il en place ?")
        notes = self.client.get("/api/notifications/", **resp).json()
        notes = notes["results"] if isinstance(notes, dict) else notes
        self.assertTrue(any("message de" in n["title"] for n in notes))
        # Un autre superviseur ne peut pas écrire sur ce permis
        self.assertEqual(self.post(url, {"action": "message", "comment": "x"}, self.login("superviseur2")).status_code, 404)


@override_settings(MEDIA_ROOT="/tmp/electropermit-test-media")
class ProcedureTests(PermitWorkflowTests):
    def patch_multipart(self, url, data, auth):
        from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
        return self.client.patch(url, encode_multipart(BOUNDARY, data), content_type=MULTIPART_CONTENT, **auth)

    def test_procedure_circuit(self):
        import base64
        from django.core.files.uploadedfile import SimpleUploadedFile
        resp, ctrl, sup = self.login("responsable"), self.login("controle"), self.login("superviseur")
        png = SimpleUploadedFile("balisage.png", base64.b64decode(PNG.split(",")[1]), content_type="image/png")
        video = SimpleUploadedFile("levage.mp4", b"\x00\x00\x00\x18ftypmp42", content_type="video/mp4")
        r = self.client.post("/api/procedures/", {"title": "Levage du transformateur", "body": "1. Baliser\n2. Lever",
                                                  "files": [png, video]}, **resp)
        self.assertEqual(r.status_code, 201, r.content)
        proc = r.json()
        self.assertEqual(proc["status"], "EN_ATTENTE")
        self.assertEqual(sorted(a["kind"] for a in proc["attachments"]), ["PHOTO", "VIDEO"])
        pid, url = proc["id"], f"/api/procedures/{proc['id']}/act/"

        # Le superviseur n'y a pas accès ; la mission de contrôle ne rédige pas
        self.assertEqual(self.client.get("/api/procedures/", **sup).status_code, 403)
        self.assertEqual(self.client.post("/api/procedures/", {"title": "x", "body": "y"}, **ctrl).status_code, 403)
        # Le responsable ne valide pas sa propre procédure
        self.assertEqual(self.post(url, {"action": "validate"}, resp).status_code, 403)
        # Fichier non accepté
        bad = SimpleUploadedFile("notes.exe", b"MZ", content_type="application/octet-stream")
        self.assertEqual(self.patch_multipart(f"/api/procedures/{pid}/", {"files": [bad]}, resp).status_code, 400)

        # Échange puis demande de correction
        self.assertEqual(self.post(url, {"action": "message", "comment": "Quelle grue ?"}, ctrl).status_code, 200)
        r = self.post(url, {"action": "request_correction", "comment": "Préciser la grue"}, ctrl).json()
        self.assertEqual(r["status"], "A_CORRIGER")
        self.assertIn("edit", self.client.get(f"/api/procedures/{pid}/", **resp).json()["allowed_actions"])
        r = self.patch_multipart(f"/api/procedures/{pid}/", {"body": "Grue 50 t",
                                 "remove_files": [proc["attachments"][1]["id"]]}, resp)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["status"], "EN_ATTENTE")
        self.assertEqual(len(r.json()["attachments"]), 1)
        # Validation finale, plus modifiable ensuite
        self.assertEqual(self.post(url, {"action": "validate"}, ctrl).json()["status"], "VALIDEE")
        self.assertEqual(self.patch_multipart(f"/api/procedures/{pid}/", {"body": "x"}, resp).status_code, 400)
        notes = self.client.get("/api/notifications/", **resp).json()
        notes = notes["results"] if isinstance(notes, dict) else notes
        self.assertTrue(any("validée" in n["title"] for n in notes))


class PermitTemplateTests(PermitWorkflowTests):
    """Modèles de permis (docs/*.pdf), analyse de risques, en-tête et logos."""

    def hot_permit(self, auth, **over):
        act = self.activity("Travaux de soudage (point chaud)")
        body = dict(
            activity=act.id, site=self.zone.chantier_id, zone=self.zone.id, location="Atelier", works_manager="Jean",
            headcount=2, start_at="2026-12-17T08:00:00Z", end_at="2026-12-17T17:00:00Z", materials="Poste",
            description="Soudure", ppe=["Casque", "Gants de soudage"], commitment=True,
            risks=[{"danger": "Incendie", "risque": "Brûlures", "g": 3, "p": 2, "mesures": "Extincteur", "codes": ["T", "E"]}],
            checks=[{"n": i, "phase": "avant", "label": f"Mesure {i}", "answer": "FAIT"} for i in range(1, 20)],
            form_data={"work_types": ["Soudage"], "dangers": ["Incendie / explosion"], "epc": ["Extincteur portatif"],
                       "executants": [{"name": "Ali", "company": "Sotrabe"}], "atmosphere": []},
            analysis={"decision": "AUTORISE", "conditions": "", "team": [{"name": "Ali", "function": "Soudeur"}]},
        )
        body.update(over)
        return self.post("/api/permits/", body, auth)

    def test_templates_endpoint(self):
        r = self.client.get("/api/permit-templates/", **self.login("controle"))
        self.assertEqual(r.status_code, 200)
        t = r.json()["templates"]
        self.assertEqual(set(t), {"GENERAL", "CHAUD", "HAUTEUR", "CONFINE", "LEVAGE"})
        self.assertEqual(sum(len(ph["items"]) for ph in t["CHAUD"]["phases"]), 19)
        self.assertEqual(sum(len(ph["items"]) for ph in t["HAUTEUR"]["phases"]), 37)
        self.assertEqual(sum(len(ph["items"]) for ph in t["CONFINE"]["phases"]), 21)
        self.assertEqual(sum(len(ph["items"]) for ph in t["LEVAGE"]["phases"]), 28)
        self.assertEqual([lv["label"] for lv in r.json()["risk_levels"]], ["Faible", "Modéré", "Élevé", "Grave"])
        self.assertEqual(self.activity("Espace confiné").permit_kind, "CONFINE")

    def test_hot_work_permit(self):
        sup = self.login("superviseur")
        r = self.hot_permit(sup)
        self.assertEqual(r.status_code, 201, r.content)
        d = r.json()
        self.assertEqual(d["permit_kind"], "CHAUD")
        self.assertEqual(d["analysis_number"], d["number"].replace("PT-", "AR-"))
        self.assertEqual(d["risks"][0]["codes"], ["T", "E"])
        self.assertEqual(d["form_data"]["work_types"], ["Soudage"])
        self.assertEqual(d["signatures"]["demande"]["name"], d["supervisor_name"])
        self.assertIsNone(d["signatures"]["approbation"])
        # Validité de 24 h au plus
        self.assertEqual(self.hot_permit(sup, end_at="2026-12-18T09:00:00Z").status_code, 400)
        # Codes de mesures inconnus
        bad = [{"danger": "x", "risque": "y", "g": 1, "p": 1, "mesures": "", "codes": ["Z"]}]
        self.assertEqual(self.hot_permit(sup, risks=bad).status_code, 400)

    def test_grave_risk_cannot_be_authorised(self):
        sup = self.login("superviseur")
        grave = [{"danger": "Explosion", "risque": "Mort", "g": 4, "p": 3, "mesures": "", "codes": []}]
        self.assertEqual(self.hot_permit(sup, risks=grave).status_code, 400)
        r = self.hot_permit(sup, risks=grave, analysis={"decision": "SOUS_CONDITIONS", "team": []})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["risk_level"], "CRITIQUE")

    def test_required_measure_and_atmosphere_alerts(self):
        sup = self.login("superviseur")
        checks = [{"n": 1, "phase": "avant", "label": "Quart d'heure", "answer": "REQUIS"}]
        atmos = [{"at": "2026-12-17T08:00", "o2": "20.9", "lie": "0", "h2s": "0", "co": "20", "name": "A"},
                 {"at": "2026-12-17T09:00", "o2": "20.9", "lie": "0", "h2s": "6", "co": "21", "name": "A"}]
        r = self.hot_permit(sup, checks=checks, form_data={"atmosphere": atmos})
        self.assertEqual(r.status_code, 201, r.content)
        d = r.json()
        self.assertEqual(d["failed_checks"], ["Quart d'heure"])
        self.assertEqual(sorted(d["alerts"]["gas"]), ["co", "h2s"])
        self.assertEqual(d["gas"]["co"], "21")  # dernière mesure reprise comme mesure principale
        ok = self.hot_permit(sup, form_data={"atmosphere": atmos[:1]}).json()
        self.assertEqual(ok["alerts"]["gas"], [])  # CO ≤ 20 : dans le seuil

    def test_signatures_follow_workflow_and_closure(self):
        sup, resp = self.login("superviseur"), self.login("responsable")
        pid = self.hot_permit(sup).json()["id"]
        self.validate_fully(pid, resp)
        d = self.client.get(f"/api/permits/{pid}/", **sup).json()
        self.assertTrue(d["signatures"]["approbation"] and d["signatures"]["visa"])
        r = self.post(f"/api/permits/{pid}/act/", {"action": "finish",
                                                   "closure": {"checks": ["Personnel sorti de la zone"], "status": "TERMINES"}}, sup)
        self.assertEqual(r.json()["status"], "TERMINE")
        self.assertEqual(r.json()["form_data"]["closure"]["status"], "TERMINES")
        self.assertIsNotNone(r.json()["signatures"]["fin"])
        # Une modification remet les visas à zéro
        pid2 = self.hot_permit(sup).json()["id"]
        self.validate_fully(pid2, resp)
        r = self.client.patch(f"/api/permits/{pid2}/", json.dumps({"description": "Modifié"}),
                              content_type="application/json", **sup)
        self.assertIsNone(r.json()["signatures"]["approbation"])
        self.assertIsNone(r.json()["signatures"]["visa"])

    def test_header_settings_and_logos(self):
        from django.test.client import MULTIPART_CONTENT, encode_multipart, BOUNDARY
        from django.core.files.uploadedfile import SimpleUploadedFile
        import base64
        sup, resp = self.login("superviseur"), self.login("responsable")
        png = base64.b64decode(PNG.split(",")[1])

        def patch(url, data, auth):
            return self.client.patch(url, encode_multipart(BOUNDARY, data), content_type=MULTIPART_CONTENT, **auth)

        self.assertEqual(self.client.patch("/api/document-settings/", json.dumps({"revision": "02"}),
                                           content_type="application/json", **sup).status_code, 403)
        r = patch("/api/document-settings/", {"logo": SimpleUploadedFile("hse.png", png, "image/png"),
                                              "emergency_phone": "+229 01 00 00 00",
                                              "doc_codes": json.dumps({"CHAUD": "PF-02"})}, resp)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["logo"])
        self.assertEqual(r.json()["doc_codes"]["CHAUD"], "PF-02")
        self.assertEqual(r.json()["display_name"], "Entreprise de démonstration")

        companies = self.client.get("/api/companies/", **resp).json()
        cid = companies[0]["id"]
        r = patch(f"/api/companies/{cid}/", {"logo": SimpleUploadedFile("c.png", png, "image/png")}, resp)
        self.assertEqual(r.status_code, 200, r.content)
        pid = self.hot_permit(sup, company=cid).json()["id"]
        d = self.client.get(f"/api/permits/{pid}/", **sup).json()
        self.assertTrue(d["company_logo"].endswith(".png"))
        pdf = self.client.get(f"/api/permits/{pid}/pdf/", **sup)
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        r = self.client.patch(f"/api/companies/{cid}/", json.dumps({"remove_logo": True}),
                              content_type="application/json", **resp)
        self.assertIsNone(r.json()["logo"])


class SignatureTests(PermitTemplateTests):
    """Signatures tracées : formulaire (demande, acceptation, équipe) et circuit (approbation, visa, fin, clôture)."""

    def test_drawn_signatures(self):
        sup, resp, ctrl = self.login("superviseur"), self.login("responsable"), self.login("controle")
        sigs = [{"slot": "demande", "name": "Koffi Agbo", "image": PNG},
                {"slot": "executant-k1", "name": "Ali Bello", "company": "Sotrabe", "image": PNG},
                {"slot": "team-t1", "name": "Ali Bello", "role": "Soudeur", "image": PNG}]
        fd = {"executants": [{"key": "k1", "name": "Ali Bello"}], "atmosphere": []}
        an = {"decision": "AUTORISE", "team": [{"key": "t1", "name": "Ali Bello", "function": "Soudeur"}]}
        r = self.hot_permit(sup, new_signatures=sigs, form_data=fd, analysis=an)
        self.assertEqual(r.status_code, 201, r.content)
        d = r.json()
        self.assertEqual(set(d["sign_offs"]), {"demande", "executant-k1", "team-t1"})
        self.assertTrue(d["signatures"]["demande"]["image"].endswith(".png"))
        pid = d["id"]
        # Emplacement inconnu ou image invalide refusés
        bad = self.hot_permit(sup, new_signatures=[{"slot": "visa", "name": "X", "image": PNG}])
        self.assertEqual(bad.status_code, 400)
        bad = self.hot_permit(sup, new_signatures=[{"slot": "demande", "name": "X", "image": "data:image/png;base64,AAAA"}])
        self.assertEqual(bad.status_code, 400)
        # Approbation puis visa signés
        self.post(f"/api/permits/{pid}/act/", {"action": "validate", "signature": PNG}, resp)
        r = self.post(f"/api/permits/{pid}/act/", {"action": "validate", "signature": PNG}, ctrl)
        d = r.json()
        self.assertEqual(d["status"], "VALIDE")
        self.assertTrue(d["signatures"]["approbation"]["image"] and d["signatures"]["visa"]["image"])
        self.assertEqual(d["sign_offs"]["visa"]["name"], d["signatures"]["visa"]["name"])
        pdf = self.client.get(f"/api/permits/{pid}/pdf/", **sup)
        self.assertEqual(pdf.status_code, 200)
        # Exécutant retiré : sa signature disparaît ; modification : visas annulés
        r = self.client.patch(f"/api/permits/{pid}/", json.dumps({"form_data": {"executants": [], "atmosphere": []}}),
                              content_type="application/json", **sup)
        self.assertEqual(set(r.json()["sign_offs"]), {"demande", "team-t1"})


class FieldSheetTests(PermitWorkflowTests):
    """Fiches d'inspection et de sensibilisation."""

    def base(self, **over):
        d = dict(site=self.zone.chantier_id, zone=self.zone.id, date="2026-12-29", start_time="08:00",
                 end_time="08:30", location="Parc engins", gps_lat="6.351234", gps_lng="2.432100", gps_accuracy=10,
                 signature=PNG)
        d.update(over)
        return d

    def test_inspection_rights_and_pdf(self):
        sup, sup2, resp = self.login("superviseur"), self.login("superviseur2"), self.login("responsable")
        body = self.base(items=[
            {"equipment": "Grue mobile", "reference": "GM-12", "result": "CONFORME", "photo": PNG},
            {"equipment": "Groupe électrogène", "reference": "GE-3", "result": "NON_CONFORME", "observations": "Fuite"},
        ])
        self.assertEqual(self.post("/api/inspections/", {**body, "signature": ""}, sup).status_code, 400)
        r = self.post("/api/inspections/", body, sup)
        self.assertEqual(r.status_code, 201, r.content)
        d = r.json()
        self.assertTrue(d["number"].startswith("INS-"))
        self.assertEqual((d["items_count"], d["non_conformities"]), (2, 1))
        self.assertTrue(d["items"][0]["photo"] and d["signature_url"])
        iid = d["id"]
        # Le superviseur 2 ne voit pas la fiche ; le responsable la voit
        self.assertEqual(self.client.get(f"/api/inspections/{iid}/", **sup2).status_code, 404)
        self.assertEqual(self.client.get(f"/api/inspections/{iid}/", **resp).status_code, 200)
        # Modification : la photo de la ligne 1 est conservée (URL renvoyée telle quelle)
        items = d["items"]
        items[1]["result"] = "CONFORME"
        r = self.client.patch(f"/api/inspections/{iid}/", json.dumps({"items": items}),
                              content_type="application/json", **sup)
        self.assertEqual(r.json()["non_conformities"], 0)
        self.assertTrue(r.json()["items"][0]["photo"])
        pdf = self.client.get(f"/api/inspections/{iid}/pdf/", **sup)
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        # Visa du responsable : plus de modification ensuite
        self.assertEqual(self.post(f"/api/inspections/{iid}/review/", {}, sup).status_code, 403)
        self.assertEqual(self.post(f"/api/inspections/{iid}/review/", {"comment": "OK"}, resp).json()["status"], "VISEE")
        r = self.client.patch(f"/api/inspections/{iid}/", json.dumps({"location": "x"}),
                              content_type="application/json", **sup)
        self.assertEqual(r.status_code, 400)

    def test_awareness_session(self):
        sup, resp = self.login("superviseur"), self.login("responsable")
        body = self.base(kind="PRESTART", theme="Travail en hauteur et port du harnais",
                         risks=[{"danger": "Chute", "risque": "Blessure", "mesures": "Harnais"}],
                         people=[{"role": "PARTICIPANT", "name": "Ali", "function": "Soudeur", "signature": PNG}])
        self.assertEqual(self.post("/api/sensibilisations/", body, sup).status_code, 400)  # animateur requis
        body["people"].append({"role": "ANIMATEUR", "name": "Koffi Agbo", "signature": PNG})
        r = self.post("/api/sensibilisations/", body, sup)
        self.assertEqual(r.status_code, 201, r.content)
        d = r.json()
        self.assertTrue(d["number"].startswith("SEN-"))
        self.assertEqual(d["participants_count"], 1)
        self.assertEqual(d["kind_label"], "Pré-start meeting")
        self.assertEqual(len(self.client.get("/api/sensibilisations/", **resp).json()["results"]
                             if isinstance(self.client.get("/api/sensibilisations/", **resp).json(), dict)
                             else self.client.get("/api/sensibilisations/", **resp).json()), 1)
        pdf = self.client.get(f"/api/sensibilisations/{d['id']}/pdf/", **resp)
        self.assertTrue(pdf.content.startswith(b"%PDF"))
