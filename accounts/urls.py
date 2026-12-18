from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView

from .views import LoginView, UserViewSet, me, signup

router = DefaultRouter()
router.register("users", UserViewSet)

urlpatterns = [
    path("login/", LoginView.as_view()),
    path("signup/", signup),
    path("refresh/", TokenRefreshView.as_view()),
    path("me/", me),
    path("", include(router.urls)),
]
