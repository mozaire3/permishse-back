from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views
from .fieldwork import AwarenessViewSet, InspectionViewSet
from .procedures import ProcedureViewSet

router = DefaultRouter()
router.register("sites", views.SiteViewSet)
router.register("zones", views.ZoneViewSet)
router.register("procedures", ProcedureViewSet, basename="procedure")
router.register("inspections", InspectionViewSet, basename="inspection")
router.register("sensibilisations", AwarenessViewSet, basename="sensibilisation")
router.register("companies", views.CompanyViewSet)
router.register("activities", views.ActivityViewSet)
router.register("permits", views.PermitViewSet, basename="permit")
router.register("journal", views.JournalViewSet, basename="journal")
router.register("notifications", views.NotificationViewSet, basename="notification")

urlpatterns = [
    path("reference/", views.reference),
    path("document-settings/", views.document_settings),
    path("permit-templates/", views.permit_templates),
    path("dashboard/", views.dashboard),
    path("", include(router.urls)),
]
