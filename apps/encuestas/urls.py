from django.urls import path, re_path

from . import views

app_name = "encuestas"

urlpatterns = [
    path("", views.panel, name="panel"),
    path("generar/", views.generar, name="generar"),
    path("generar-compartido/", views.generar_compartido, name="generar_compartido"),
    path("registros/<int:pk>/", views.solicitud, name="solicitud"),
    path("google/script/", views.script_google, name="script_google"),
    path("google/importar/", views.importar_google, name="importar_google"),
    path("registros/<int:pk>/aprobar/", views.aprobar_solicitud, name="aprobar_solicitud"),
    path("registros/<int:pk>/rechazar/", views.rechazar_solicitud, name="rechazar_solicitud"),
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
