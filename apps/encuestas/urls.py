from django.urls import path, re_path

from . import views

app_name = "encuestas"

urlpatterns = [
    path("", views.panel, name="panel"),
    path("generar/", views.generar, name="generar"),
    path("enlaces/<int:pk>/revocar/", views.revocar, name="revocar"),
    path("respuestas/<int:pk>/", views.respuesta, name="respuesta"),
    path("respuestas/<int:pk>/aplicar/", views.aplicar, name="aplicar"),
    path("respuestas/<int:pk>/descartar/", views.descartar, name="descartar"),
]

# La encuesta pública vive fuera del prefijo del panel: /encuesta/<token>/ (sin sesión).
publicas = (
    [re_path(r"^(?P<token>[A-Za-z0-9_-]{32,64})/$", views.responder, name="responder")],
    "encuesta",
)
