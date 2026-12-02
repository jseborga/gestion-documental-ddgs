"""Formulario de registro en Google Forms: script generado e importación de respuestas."""

import csv
import io
import json
import re
import shutil
import subprocess  # nosec B404 - solo para validar la sintaxis del script con node

import pytest
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from apps.core.models import Unidad
from apps.encuestas import formulario_google as fg
from apps.encuestas import services
from apps.encuestas.forms import ROLES
from apps.encuestas.models import SolicitudRegistro

from .conftest import verificar_cliente
from .institutos_util import unidad_con_cargos, usuario_con_cargo

pytestmark = pytest.mark.django_db
ROL_TECNICO = dict(ROLES)["tecnico"]


@pytest.fixture
def base():
    unidad, cargos = unidad_con_cargos()
    otra, cargos_otra = unidad_con_cargos("OTRA")
    return {"unidad": unidad, "otra": otra, "cargos": cargos, "cargos_otra": cargos_otra}


def _csv(filas, titulos=None):
    titulos = titulos or ["Marca temporal", *fg.TITULOS.values()]
    salida = io.StringIO()
    escritor = csv.writer(salida)
    escritor.writerow(titulos)
    for fila in filas:
        escritor.writerow(["2026/12/02 10:00:00", *[fila.get(c, "") for c in fg.TITULOS]])
    return salida.getvalue().encode("utf-8")


def _fila(base, **extra):
    return {
        "nombres": "Luis",
        "apellidos": "Mamani",
        "correo": "LMAMANI@ejemplo.bo",
        "unidad": fg.etiqueta_unidad(base["unidad"]),
        "cargo": fg.etiqueta_cargo(base["cargos"]["tec"]),
        "tipo_ocupacion": "Interino",
        "jefe": "Director(a)",
        "rol": ROL_TECNICO,
        "firma": "Sí",
        "consentimiento": fg.CONSENTIMIENTO,
        **extra,
    }


def test_script_escapa_textos_y_es_javascript_valido(base, tmp_path):
    Unidad.objects.filter(pk=base["otra"].pk).update(nombre='Unidad "rara" </script>\\n')
    contenido = fg.script(
        unidades=Unidad.objects.order_by("sigla"),
        cargos=[base["cargos"]["tec"]],
        institucion="Entidad 'de' prueba",
    )
    datos = json.loads(re.search(r"var DATOS = (\{.*?\n\});", contenido, re.S).group(1))
    assert 'OTRA – Unidad "rara" </script>\\n' in datos["unidades"]
    assert datos["cargos"][-1] == fg.NO_ESTA
    assert datos["t"] == fg.TITULOS
    node = shutil.which("node")
    if node:
        archivo = tmp_path / "f.js"
        archivo.write_text(contenido, encoding="utf-8")
        # Ruta absoluta y argumentos fijos generados por la prueba.
        resultado = subprocess.run(  # noqa: S603  # nosec B603
            [node, "--check", str(archivo)], capture_output=True, text=True, check=False
        )
        assert resultado.returncode == 0, resultado.stderr


def test_descarga_del_script_solo_con_permiso(base, admin_client):
    tecnico = verificar_cliente(
        Client(), usuario_con_cargo("tec", "tecnico", base["cargos"]["tec"])
    )
    assert tecnico.get("/encuestas/google/script/").status_code == 403
    respuesta = admin_client.get("/encuestas/google/script/")
    assert respuesta.status_code == 200 and respuesta["Content-Disposition"].startswith(
        "attachment"
    )
    assert fg.etiqueta_unidad(base["unidad"]) in respuesta.content.decode()


def test_leer_csv_valida_formato():
    with pytest.raises(ValidationError, match="faltan"):
        fg.leer_csv(b"a,b,c\n1,2,3\n")
    with pytest.raises(ValidationError, match="UTF-8"):
        fg.leer_csv("Nombres;Apellidos\nÑandú;Pérez".encode("latin-1"))
    with pytest.raises(ValidationError, match="vacío"):
        fg.leer_csv(b"")


def test_importar_crea_pendientes_y_omite_repetidos(base, admin_client):
    User.objects.create_user("existente", email="ya@ejemplo.bo")
    contenido = _csv(
        [
            _fila(base),
            _fila(base, nombres="Otro", correo="lmamani@ejemplo.bo"),  # repetido en el archivo
            _fila(base, correo="ya@ejemplo.bo"),  # ya tiene usuario
            _fila(base, correo="no-es-correo"),
            _fila(base, correo="x@ejemplo.bo", unidad="Unidad inventada"),
            _fila(
                base,
                correo="y@ejemplo.bo",
                cargo=fg.etiqueta_cargo(base["cargos_otra"]["tec"]),
            ),
            _fila(base, correo="z@ejemplo.bo", cargo=fg.NO_ESTA, cargo_texto="Chofer", firma="No"),
            _fila(base, correo="sin@ejemplo.bo", consentimiento=""),  # sin autorización
        ]
    )
    simulacion = admin_client.post(
        "/encuestas/google/importar/",
        {"archivo": SimpleUploadedFile("r.csv", contenido), "simular": "on"},
        follow=True,
    )
    assert "SIMULACIÓN" in simulacion.content.decode()
    assert not SolicitudRegistro.objects.exists()

    admin_client.post(
        "/encuestas/google/importar/", {"archivo": SimpleUploadedFile("r.csv", contenido)}
    )
    creadas = SolicitudRegistro.objects.order_by("correo")
    assert [s.correo for s in creadas] == ["lmamani@ejemplo.bo", "y@ejemplo.bo", "z@ejemplo.bo"]
    assert not SolicitudRegistro.objects.filter(correo="sin@ejemplo.bo").exists()
    luis = creadas[0]
    assert luis.origen == "google_forms" and luis.enlace is None and luis.estado == "pendiente"
    assert luis.cargo_solicitado == base["cargos"]["tec"] and luis.firma_documentos
    assert "Interino" in luis.observaciones and "Director(a)" in luis.observaciones
    assert creadas[1].cargo_solicitado is None  # cargo de otra unidad: queda como texto
    chofer = creadas[2]
    assert chofer.cargo_texto == "Chofer" and not chofer.firma_documentos

    # Importar de nuevo no duplica.
    informe = services.importar_solicitudes(filas=fg.leer_csv(contenido), actor=None)
    assert informe.creadas == 0


def test_importar_solo_quien_gestiona_usuarios(base):
    tecnico = verificar_cliente(
        Client(), usuario_con_cargo("tec", "tecnico", base["cargos"]["tec"])
    )
    respuesta = tecnico.post(
        "/encuestas/google/importar/",
        {"archivo": SimpleUploadedFile("r.csv", _csv([_fila(base)]))},
    )
    assert respuesta.status_code == 403 and not SolicitudRegistro.objects.exists()


def test_importar_rechaza_otro_archivo(base, admin_client):
    respuesta = admin_client.post(
        "/encuestas/google/importar/",
        {"archivo": SimpleUploadedFile("r.xlsx", b"PK...")},
        follow=True,
    )
    assert "Suba el archivo .csv" in respuesta.content.decode()


def test_solicitud_de_google_se_aprueba_igual(base):
    admin = User.objects.create_superuser("raiz", password="Clave-de-prueba-larga-2026")
    services.importar_solicitudes(filas=fg.leer_csv(_csv([_fila(base)])), actor=admin)
    sol = SolicitudRegistro.objects.get()
    usuario = services.aprobar_registro(
        solicitud=sol,
        rol="tecnico",
        tipo_ocupacion="interino",
        cargo=base["cargos"]["tec"],
        actor=admin,
    )
    assert usuario.email == "lmamani@ejemplo.bo"
