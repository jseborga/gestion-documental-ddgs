import datetime as dt
import hashlib
from decimal import Decimal

import pytest
from django.test import Client, override_settings
from django.utils import timezone

from apps.auditoria.models import Bitacora
from apps.encuestas import services
from apps.encuestas.models import EnlaceEncuesta, RespuestaEncuesta
from apps.institutos.models import AutoridadInstituto, Carrera, Instituto, Precision

from .conftest import verificar_cliente
from .institutos_util import instituto, unidad_con_cargos, usuario_con_cargo

pytestmark = pytest.mark.django_db


@pytest.fixture
def escenario():
    unidad, cargos = unidad_con_cargos()
    otra, cargos_otra = unidad_con_cargos("OTRA")
    alfa = instituto(unidad, 1, "Instituto Alfa", provincia="Uno", municipio="A")
    peligroso = instituto(unidad, 2, '=HYPERLINK("http://x")')
    ajeno = instituto(otra, 3, "Instituto Ajeno")
    AutoridadInstituto.objects.create(instituto=alfa, nombre="Persona Secreta", telefono="70011122")
    Carrera.objects.create(instituto=alfa, nombre="Mecánica Automotriz")
    return {
        "alfa": alfa,
        "peligroso": peligroso,
        "ajeno": ajeno,
        "director": usuario_con_cargo("dir", "director", cargos["dir"]),
        "tecnico": usuario_con_cargo("tec", "tecnico", cargos["tec"]),
        "ventanilla": usuario_con_cargo("ven", "ventanilla", cargos["ven"]),
        "externo": usuario_con_cargo("ext", "tecnico", cargos_otra["tec"]),
    }


def _url(token):
    return f"/encuesta/{token}/"


def _respuesta_valida(**extra):
    datos = {
        "nombre_oficial": "Instituto Alfa",
        "direccion": "Av. Nueva 123",
        "municipio": "A",
        "provincia": "Uno",
        "ubicacion_correcta": "corregida",
        "coordenadas": "-16.495500, -68.133600",
        "metodo": "gps",
        "precision_m": "12",
        "dependencia": "fiscal",
        "carreras": "Mecánica Automotriz\nContaduría General",
        "gestion_matricula": "2026",
        "estudiantes": "350",
        "estudiantes_mujeres": "120",
        "derecho": "en_proceso_con_folio",
        "folio_real": "2.01.1.01.0012345",
        "estado_infraestructura": "regular",
        "servicios": ["agua", "energia"],
        "estado_equipamiento": "malo",
        "informante_nombre": "Informante de Prueba",
        "informante_cargo": "Rector",
        "informante_telefono": "70000000",
        "consentimiento": "on",
        "veracidad": "on",
    }
    datos.update(extra)
    return datos


# --- Enlaces ---------------------------------------------------------------------------


def test_el_token_no_se_guarda_solo_su_huella(escenario):
    enlace, token = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    assert len(token) >= 43
    assert enlace.huella == hashlib.sha256(token.encode()).hexdigest()
    assert not EnlaceEncuesta.objects.filter(huella=token).exists()
    assert Bitacora.objects.filter(accion="encuesta_enlace_generado").exists()
    registro = Bitacora.objects.get(accion="encuesta_enlace_generado")
    assert token not in str(registro.despues)


def test_un_enlace_nuevo_anula_el_anterior(escenario, client):
    _, viejo = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    _, nuevo = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    assert client.get(_url(viejo)).status_code == 410
    assert client.get(_url(nuevo)).status_code == 200


def test_vigencia_fuera_de_rango(escenario):
    with pytest.raises(Exception, match="entre 1 y 90"):
        services.generar_enlace(instituto=escenario["alfa"], dias=365)


# --- Página pública --------------------------------------------------------------------


def test_pagina_publica_sin_sesion_y_sin_datos_personales(escenario, client):
    _, token = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    respuesta = client.get(_url(token))
    assert respuesta.status_code == 200
    html = respuesta.content.decode()
    assert "Instituto Alfa" in html and "Mecánica Automotriz" in html
    assert "Persona Secreta" not in html and "70011122" not in html
    assert respuesta["X-Robots-Tag"] == "noindex, nofollow"
    assert "no-store" in respuesta["Cache-Control"]


@pytest.mark.parametrize(
    "token", ["a" * 43, "corto", "x" * 100, "con%20espacio" + "a" * 40, "../" + "a" * 40]
)
def test_token_desconocido_o_malformado_da_404(escenario, client, token):
    assert client.get(_url(token)).status_code == 404


def test_enlace_vencido_o_revocado_da_410(escenario, client):
    enlace, token = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    EnlaceEncuesta.objects.filter(pk=enlace.pk).update(vence_en=timezone.now())
    assert client.get(_url(token)).status_code == 410
    enlace2, token2 = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    services.revocar_enlace(enlace=enlace2)
    assert client.get(_url(token2)).status_code == 410
    assert client.post(_url(token2), _respuesta_valida()).status_code == 410
    assert not RespuestaEncuesta.objects.exists()


def test_envio_queda_pendiente_y_no_cambia_la_ficha(escenario, client):
    _, token = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    respuesta = client.post(_url(token), _respuesta_valida())
    assert respuesta.status_code == 302 and respuesta["Location"].endswith("?enviado=1")
    assert "Gracias" in client.get(respuesta["Location"]).content.decode()
    guardada = RespuestaEncuesta.objects.get()
    assert guardada.estado == "pendiente" and guardada.ip == "127.0.0.1"
    assert guardada.lat == Decimal("-16.495500") and guardada.metodo_ubicacion == "gps"
    assert "informante_nombre" in guardada.contacto
    assert "informante_nombre" not in guardada.datos and "consentimiento" not in guardada.datos
    assert guardada.datos["servicios"] == ["agua", "energia"]
    alfa = Instituto.objects.get(pk=escenario["alfa"].pk)
    assert alfa.direccion == "" and alfa.lat is None  # nada cambia hasta revisar
    assert Bitacora.objects.filter(accion="encuesta_respondida", actor__isnull=True).exists()


def test_exige_consentimiento_y_campos_obligatorios(escenario, client):
    _, token = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    datos = _respuesta_valida()
    del datos["consentimiento"]
    datos["informante_nombre"] = ""
    respuesta = client.post(_url(token), datos)
    assert respuesta.status_code == 200 and not RespuestaEncuesta.objects.exists()


def test_coordenadas_fuera_de_zona_se_rechazan(escenario, client):
    _, token = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    respuesta = client.post(_url(token), _respuesta_valida(coordenadas="-68.1336, -16.4955"))
    assert respuesta.status_code == 200
    assert "fuera de la zona" in respuesta.content.decode()
    assert not RespuestaEncuesta.objects.exists()


def test_mujeres_no_superan_el_total(escenario, client):
    _, token = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    client.post(_url(token), _respuesta_valida(estudiantes="10", estudiantes_mujeres="11"))
    assert not RespuestaEncuesta.objects.exists()


@override_settings(ENCUESTA_MAX_ENVIOS=2, ENCUESTA_ESPERA_SEGUNDOS=60)
def test_espera_entre_envios_y_maximo(escenario, client):
    enlace, token = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    assert client.post(_url(token), _respuesta_valida()).status_code == 302
    segunda = client.post(_url(token), _respuesta_valida())
    assert segunda.status_code == 200 and "Espere" in segunda.content.decode()
    EnlaceEncuesta.objects.filter(pk=enlace.pk).update(
        ultimo_envio_en=timezone.now() - dt.timedelta(minutes=5)
    )
    assert client.post(_url(token), _respuesta_valida()).status_code == 302
    assert client.get(_url(token)).status_code == 410  # alcanzó el máximo
    assert RespuestaEncuesta.objects.count() == 2


def test_csrf_obligatorio(escenario):
    _, token = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    cliente = Client(enforce_csrf_checks=True)
    assert cliente.post(_url(token), _respuesta_valida()).status_code == 403


def test_texto_del_informante_se_escapa(escenario, client, django_user_model):
    _, token = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    client.post(_url(token), _respuesta_valida(observaciones="<script>alert(1)</script>"))
    director = verificar_cliente(Client(), escenario["director"])
    html = director.get(f"/encuestas/respuestas/{RespuestaEncuesta.objects.get().pk}/").content
    assert b"<script>alert(1)</script>" not in html and b"&lt;script&gt;" in html


# --- Panel -----------------------------------------------------------------------------


def test_panel_requiere_sesion_y_permiso(escenario, client):
    assert client.get("/encuestas/").status_code == 302
    ventanilla = verificar_cliente(Client(), escenario["ventanilla"])
    assert ventanilla.get("/encuestas/").status_code == 403
    tecnico = verificar_cliente(Client(), escenario["tecnico"])
    html = tecnico.get("/encuestas/").content.decode()
    assert "Instituto Alfa" in html and "Instituto Ajeno" not in html


def test_no_se_generan_enlaces_de_otra_unidad(escenario):
    externo = verificar_cliente(Client(), escenario["externo"])
    externo.post(
        "/encuestas/generar/",
        {"institutos": [escenario["alfa"].pk], "dias": 30, "formato": "pantalla"},
    )
    assert not EnlaceEncuesta.objects.filter(instituto=escenario["alfa"]).exists()


def test_generar_en_pantalla_y_csv_seguro(escenario):
    tecnico = verificar_cliente(Client(), escenario["tecnico"])
    pantalla = tecnico.post(
        "/encuestas/generar/",
        {"institutos": [escenario["alfa"].pk], "dias": 15, "formato": "pantalla"},
    )
    assert pantalla.status_code == 200 and "no-store" in pantalla["Cache-Control"]
    assert "http://testserver/encuesta/" in pantalla.content.decode()
    csv = tecnico.post("/encuestas/generar/", {"todos": "on", "dias": 30, "formato": "csv"})
    texto = csv.content.decode("utf-8")
    assert csv["Content-Disposition"].startswith("attachment")
    assert texto.startswith("﻿")
    assert "'=HYPERLINK" in texto and ";=HYPERLINK" not in texto  # sin inyección de fórmulas
    assert "Instituto Ajeno" not in texto
    assert EnlaceEncuesta.objects.filter(revocado_en__isnull=True).count() == 2


@override_settings(SITIO_URL="https://gestion.ejemplo.bo/")
def test_url_publica_configurable(escenario):
    tecnico = verificar_cliente(Client(), escenario["tecnico"])
    html = tecnico.post(
        "/encuestas/generar/",
        {"institutos": [escenario["alfa"].pk], "dias": 15, "formato": "pantalla"},
    ).content.decode()
    assert "https://gestion.ejemplo.bo/encuesta/" in html


def test_revocar_solo_con_permiso(escenario):
    enlace, _ = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    externo = verificar_cliente(Client(), escenario["externo"])
    assert externo.post(f"/encuestas/enlaces/{enlace.pk}/revocar/").status_code == 403
    tecnico = verificar_cliente(Client(), escenario["tecnico"])
    tecnico.post(f"/encuestas/enlaces/{enlace.pk}/revocar/")
    assert EnlaceEncuesta.objects.get(pk=enlace.pk).revocado_en is not None


# --- Revisión --------------------------------------------------------------------------


def _respondida(escenario, client, **extra):
    _, token = services.generar_enlace(instituto=escenario["alfa"], dias=30)
    client.post(_url(token), _respuesta_valida(**extra))
    return RespuestaEncuesta.objects.latest("creado_en")


def test_aplicar_partes_elegidas(escenario, client):
    resp = _respondida(escenario, client)
    tecnico = verificar_cliente(Client(), escenario["tecnico"])
    tecnico.post(
        f"/encuestas/respuestas/{resp.pk}/aplicar/",
        {
            "partes": ["ubicacion", "generales", "matricula", "derecho", "carreras"],
            "precision": "",
            "nota": "Verificado por teléfono",
        },
    )
    alfa = Instituto.objects.get(pk=escenario["alfa"].pk)
    assert alfa.lat == Decimal("-16.495500") and alfa.precision == Precision.GPS_SITIO
    assert alfa.direccion == "Av. Nueva 123" and alfa.dependencia == "fiscal"
    assert alfa.matriculas.get(fuente="encuesta").estudiantes == 350
    assert alfa.derecho_propietario.estado == "en_proceso_con_folio"
    assert alfa.derecho_propietario.folio_real == "2.01.1.01.0012345"
    assert set(alfa.carreras.values_list("nombre", flat=True)) == {
        "Mecánica Automotriz",
        "Contaduría General",
    }
    resp.refresh_from_db()
    assert resp.estado == "aplicada" and resp.revisado_por == escenario["tecnico"]
    for accion in (
        "encuesta_aplicada",
        "ubicacion_registrada",
        "matricula_registrada",
        "derecho_propietario_actualizado",
        "carreras_agregadas",
        "datos_generales_actualizados",
    ):
        assert Bitacora.objects.filter(accion=accion).exists(), accion
    # Una respuesta revisada no se vuelve a aplicar.
    with pytest.raises(Exception, match="ya fue revisada"):
        services.aplicar_respuesta(respuesta=resp, partes={"matricula"}, actor=escenario["tecnico"])


def test_precision_gps_poco_exacta_no_es_gps_en_sitio(escenario, client):
    resp = _respondida(escenario, client, precision_m="800")
    assert services.precision_sugerida(resp) == Precision.VERIFICADA_MAPA
    resp2 = _respondida(escenario, client, metodo="escrito", precision_m="")
    assert services.precision_sugerida(resp2) == Precision.PLANILLA


def test_quien_solo_ve_no_ve_el_contacto_ni_aplica(escenario, client):
    resp = _respondida(escenario, client)
    ventanilla = verificar_cliente(Client(), escenario["ventanilla"])
    pagina = ventanilla.get(f"/encuestas/respuestas/{resp.pk}/")
    if pagina.status_code == 200:
        assert "Informante de Prueba" not in pagina.content.decode()
    else:
        assert pagina.status_code == 403
    assert (
        ventanilla.post(
            f"/encuestas/respuestas/{resp.pk}/aplicar/", {"partes": ["matricula"]}
        ).status_code
        == 403
    )
    externo = verificar_cliente(Client(), escenario["externo"])
    assert externo.get(f"/encuestas/respuestas/{resp.pk}/").status_code == 403
    tecnico = verificar_cliente(Client(), escenario["tecnico"])
    assert (
        "Informante de Prueba" in tecnico.get(f"/encuestas/respuestas/{resp.pk}/").content.decode()
    )


def test_descartar(escenario, client):
    resp = _respondida(escenario, client)
    tecnico = verificar_cliente(Client(), escenario["tecnico"])
    tecnico.post(f"/encuestas/respuestas/{resp.pk}/descartar/", {"nota": "Duplicada"})
    resp.refresh_from_db()
    assert resp.estado == "descartada" and resp.nota_revision == "Duplicada"
    assert Bitacora.objects.filter(accion="encuesta_descartada").exists()


def test_aplicar_sin_dato_falla_sin_cambios(escenario, client):
    resp = _respondida(escenario, client, coordenadas="", metodo="", ubicacion_correcta="no_se")
    with pytest.raises(Exception, match="no trae ubicación"):
        services.aplicar_respuesta(
            respuesta=resp, partes={"generales", "ubicacion"}, actor=escenario["tecnico"]
        )
    assert Instituto.objects.get(pk=escenario["alfa"].pk).direccion == ""  # todo o nada
    resp.refresh_from_db()
    assert resp.estado == "pendiente"
