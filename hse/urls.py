from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("sites", views.SiteViewSet)
router.register("zones", views.ZoneViewSet)
router.register("companies", views.CompanyViewSet)
router.register("activities", views.ActivityViewSet)
router.register("permits", views.PermitViewSet, basename="permit")
router.register("journal", views.JournalViewSet, basename="journal")
router.register("notifications", views.NotificationViewSet, basename="notification")

urlpatterns = [
    path("reference/", views.reference),
    path("dashboard/", views.dashboard),
    path("", include(router.urls)),
]
