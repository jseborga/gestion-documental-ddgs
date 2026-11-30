"""Enlaces compartidos con el personal: carga de institutos y registro de usuarios."""

import pytest
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import Client, override_settings

from apps.auditoria.models import Bitacora
from apps.core.models import Cargo, OcupacionCargo
from apps.encuestas import services
from apps.encuestas.models import EnlaceEncuesta, RespuestaEncuesta, SolicitudRegistro
from apps.institutos.models import AutoridadInstituto

from .conftest import verificar_cliente
from .institutos_util import instituto, unidad_con_cargos, usuario_con_cargo

pytestmark = pytest.mark.django_db


@pytest.fixture
def base():
    unidad, cargos = unidad_con_cargos()
    otra, cargos_otra = unidad_con_cargos("OTRA")
    alfa = instituto(unidad, 1, "Instituto Alfa", provincia="Uno")
    beta = instituto(otra, 2, "Instituto Beta", provincia="Dos")
    AutoridadInstituto.objects.create(instituto=alfa, nombre="Persona Secreta", telefono="70011122")
    return {
        "unidad": unidad,
        "otra": otra,
        "cargos": cargos,
        "cargos_otra": cargos_otra,
        "alfa": alfa,
        "beta": beta,
        "tecnico": usuario_con_cargo("tec", "tecnico", cargos["tec"]),
    }


def _compartido(tipo, **extra):
    datos = {"tipo": tipo, "nombre": "Pruebas DDGS", "dias": 15, "max_envios": 50, **extra}
    return services.generar_enlace_compartido(**datos)


def _encuesta(**extra):
    datos = {
        "nombre_oficial": "Instituto Alfa",
        "ubicacion_correcta": "no_se",
        "dependencia": "fiscal",
        "derecho": "no_se",
        "estado_infraestructura": "no_se",
        "estado_equipamiento": "no_se",
        "gestion_matricula": "2026",
        "estudiantes": "120",
        "informante_nombre": "Funcionaria de Prueba",
        "informante_cargo": "Técnica",
        "consentimiento": "on",
        "veracidad": "on",
    }
    datos.update(extra)
    return datos


def _registro(base, **extra):
    datos = {
        "nombres": "María José",
        "apellidos": "Pérez Quispe",
        "correo": "mperez@ejemplo.bo",
        "celular": "70000001",
        "unidad": base["unidad"].pk,
        "cargo_solicitado": base["cargos"]["tec"].pk,
        "rol_solicitado": "tecnico",
        "consentimiento": "on",
    }
    datos.update(extra)
    return datos


def test_restriccion_instituto_segun_tipo(base):
    enlace, _ = _compartido(EnlaceEncuesta.Tipo.CARGA)
    enlace.instituto = base["alfa"]
    with pytest.raises(IntegrityError), transaction.atomic():
        enlace.save()


# --- Carga de institutos por el personal --------------------------------------------------


def test_carga_elige_instituto_y_queda_para_revision(base, client):
    _, token = _compartido(EnlaceEncuesta.Tipo.CARGA)
    url = f"/encuesta/{token}/"
    lista = client.get(url).content.decode()
    assert "Instituto Alfa" in lista and "Instituto Beta" in lista
    formulario = client.get(f"{url}?instituto={base['alfa'].pk}").content.decode()
    assert 'value="Instituto Alfa"' in formulario and "Persona Secreta" not in formulario
    respuesta = client.post(f"{url}?instituto={base['alfa'].pk}", _encuesta())
    assert respuesta.status_code == 302 and f"instituto={base['alfa'].pk}" in respuesta["Location"]
    assert "Cargar otro instituto" in client.get(respuesta["Location"]).content.decode()
    guardada = RespuestaEncuesta.objects.get()
    assert guardada.instituto == base["alfa"] and guardada.estado == "pendiente"
    # Segundo envío inmediato desde la misma conexión: permitido (no hay espera por enlace).
    assert client.post(f"{url}?instituto={base['beta'].pk}", _encuesta()).status_code == 302
    assert "1 envío(s) ya recibido(s)" in client.get(url).content.decode()


def test_carga_instituto_invalido_vuelve_a_la_lista(base, client):
    _, token = _compartido(EnlaceEncuesta.Tipo.CARGA)
    for valor in ("999999", "abc", "-1"):
        html = client.get(f"/encuesta/{token}/?instituto={valor}").content.decode()
        assert "Elija el instituto" in html
    client.post(f"/encuesta/{token}/?instituto=999999", _encuesta())
    assert not RespuestaEncuesta.objects.exists()


@override_settings(ENCUESTA_MAX_POR_IP=2)
def test_carga_tope_por_ip(base, client):
    _, token = _compartido(EnlaceEncuesta.Tipo.CARGA)
    url = f"/encuesta/{token}/?instituto={base['alfa'].pk}"
    assert client.post(url, _encuesta()).status_code == 302
    assert client.post(url, _encuesta()).status_code == 302
    tercera = client.post(url, _encuesta())
    assert tercera.status_code == 200 and "Demasiados envíos" in tercera.content.decode()
    assert RespuestaEncuesta.objects.count() == 2


def test_el_token_de_registro_no_sirve_para_cargar(base):
    _, token = _compartido(EnlaceEncuesta.Tipo.REGISTRO)
    with pytest.raises(services.EnvioRechazado):
        services.registrar_respuesta(token=token, datos={}, contacto={}, instituto=base["alfa"])


# --- Registro del personal ----------------------------------------------------------------


def test_registro_publico_crea_solicitud_sin_usuario(base, client):
    _, token = _compartido(EnlaceEncuesta.Tipo.REGISTRO)
    url = f"/encuesta/{token}/"
    pagina = client.get(url)
    assert (
        pagina.status_code == 200
        and "Registro para el sistema de prueba" in pagina.content.decode()
    )
    respuesta = client.post(url, _registro(base))
    assert respuesta.status_code == 302
    assert "Solicitud recibida" in client.get(respuesta["Location"]).content.decode()
    sol = SolicitudRegistro.objects.get()
    assert sol.estado == "pendiente" and sol.unidad == base["unidad"] and sol.ip == "127.0.0.1"
    assert not User.objects.filter(email="mperez@ejemplo.bo").exists()
    assert Bitacora.objects.filter(accion="registro_solicitado").exists()


def test_registro_valida_cargo_de_la_unidad_y_rol(base, client):
    _, token = _compartido(EnlaceEncuesta.Tipo.REGISTRO)
    url = f"/encuesta/{token}/"
    client.post(url, _registro(base, cargo_solicitado=base["cargos_otra"]["tec"].pk))
    client.post(url, _registro(base, rol_solicitado="administrador"))
    client.post(url, _registro(base, cargo_solicitado="", cargo_texto=""))
    assert not SolicitudRegistro.objects.exists()
    client.post(url, _registro(base, cargo_solicitado="", cargo_texto="Asistente técnico"))
    assert SolicitudRegistro.objects.get().cargo_texto == "Asistente técnico"


def test_solo_quien_gestiona_usuarios_genera_y_revisa(base, admin_client):
    tecnico = verificar_cliente(Client(), base["tecnico"])
    datos = {"tipo": "registro_personal", "dias": 10, "max_envios": 50}
    assert tecnico.post("/encuestas/generar-compartido/", datos).status_code == 403
    generado = admin_client.post("/encuestas/generar-compartido/", datos)
    assert generado.status_code == 200 and "/encuesta/" in generado.content.decode()
    assert "no-store" in generado["Cache-Control"]
    enlace = EnlaceEncuesta.objects.get(tipo="registro_personal")
    assert tecnico.post(f"/encuestas/enlaces/{enlace.pk}/revocar/").status_code == 403
    sol = SolicitudRegistro.objects.create(
        enlace=enlace, nombres="A", apellidos="B", correo="a@b.bo", rol_solicitado="tecnico"
    )
    assert tecnico.get(f"/encuestas/registros/{sol.pk}/").status_code == 403
    assert admin_client.get(f"/encuestas/registros/{sol.pk}/").status_code == 200


def _solicitud(base, **extra):
    enlace, _ = _compartido(EnlaceEncuesta.Tipo.REGISTRO)
    datos = {
        "nombres": "María José",
        "apellidos": "Pérez Quispe",
        "correo": "mperez@ejemplo.bo",
        "unidad": base["unidad"],
        "rol_solicitado": "tecnico",
        **extra,
    }
    return SolicitudRegistro.objects.create(enlace=enlace, **datos)


def test_aprobar_crea_usuario_persona_y_cargo_y_activa(base, admin_client):
    sol = _solicitud(base)
    pagina = admin_client.post(
        f"/encuestas/registros/{sol.pk}/aprobar/",
        {
            "rol": "tecnico",
            "tipo_ocupacion": "titular",
            "nuevo_cargo_nombre": "Técnico de pruebas",
            "nuevo_cargo_unidad": base["unidad"].pk,
        },
    )
    html = pagina.content.decode()
    assert pagina.status_code == 200 and "no-store" in pagina["Cache-Control"]
    usuario = User.objects.get(email="mperez@ejemplo.bo")
    assert usuario.username == "maria.perez" and not usuario.has_usable_password()
    assert usuario.groups.filter(name="tecnico").exists() and not usuario.is_staff
    cargo = Cargo.objects.get(nombre="Técnico de pruebas")
    assert cargo.codigo.startswith("DDGS-C")
    assert OcupacionCargo.objects.filter(persona__usuario=usuario, cargo=cargo).exists()
    sol.refresh_from_db()
    assert sol.estado == "aprobada" and sol.usuario == usuario
    for accion in ("usuario_creado", "cargo_creado", "ocupacion_asignada", "registro_aprobado"):
        assert Bitacora.objects.filter(accion=accion).exists(), accion

    ruta = html[html.index("/seguridad/activar/") :].split("<")[0].strip()
    anonimo = Client()
    assert anonimo.get(ruta).status_code == 200
    clave = "Una-clave-larga-de-prueba-2026"
    respuesta = anonimo.post(ruta, {"new_password1": clave, "new_password2": clave})
    assert respuesta.status_code == 302
    usuario.refresh_from_db()
    assert usuario.check_password(clave)
    assert Bitacora.objects.filter(accion="cuenta_activada").exists()
    # Un solo uso.
    assert anonimo.get(ruta).status_code == 400


def test_activacion_no_sirve_para_cuentas_con_clave(base):
    from apps.seguridad.services import ruta_activacion

    ruta = ruta_activacion(base["tecnico"])  # ya tiene contraseña
    assert Client().get(ruta).status_code == 400
    assert Client().get("/seguridad/activar/xx/yy/").status_code == 400


def test_aprobar_con_cargo_existente_ocupado_exige_otra_opcion(base, admin_client):
    sol = _solicitud(base)
    admin_client.post(
        f"/encuestas/registros/{sol.pk}/aprobar/",
        {"rol": "tecnico", "tipo_ocupacion": "titular", "cargo": base["cargos"]["tec"].pk},
    )
    # El cargo ya tiene titular: nada se crea (todo o nada).
    assert not User.objects.filter(email="mperez@ejemplo.bo").exists()
    sol.refresh_from_db()
    assert sol.estado == "pendiente"
    admin_client.post(
        f"/encuestas/registros/{sol.pk}/aprobar/",
        {"rol": "tecnico", "tipo_ocupacion": "interino", "cargo": base["cargos"]["tec"].pk},
    )
    assert User.objects.filter(email="mperez@ejemplo.bo").exists()


def test_no_se_aprueban_roles_privilegiados_ni_correos_repetidos(base):
    admin = User.objects.create_superuser("raiz", password="Clave-de-prueba-larga-2026")
    sol = _solicitud(base)
    with pytest.raises(Exception, match="Rol no permitido"):
        services.aprobar_registro(
            solicitud=sol,
            rol="administrador",
            tipo_ocupacion="interino",
            cargo=base["cargos"]["tec"],
            actor=admin,
        )
    User.objects.create_user("otro", email="MPEREZ@ejemplo.bo")
    with pytest.raises(Exception, match="Ya existe un usuario"):
        services.aprobar_registro(
            solicitud=sol,
            rol="tecnico",
            tipo_ocupacion="interino",
            cargo=base["cargos"]["tec"],
            actor=admin,
        )
    assert not Cargo.objects.filter(nombre__startswith="Técnico de").exists()


def test_nombres_de_usuario_unicos(base):
    from apps.seguridad.services import crear_usuario

    admin = User.objects.create_superuser("raiz", password="Clave-de-prueba-larga-2026")
    u1 = crear_usuario(
        nombres="Ñandú", apellidos="Íñiguez", correo="a@x.bo", rol="consulta", actor=admin
    )
    u2 = crear_usuario(
        nombres="Ñandu", apellidos="Iñiguez", correo="b@x.bo", rol="consulta", actor=admin
    )
    assert (u1.username, u2.username) == ("nandu.iniguez", "nandu.iniguez2")


def test_rechazar(base, admin_client):
    sol = _solicitud(base)
    admin_client.post(f"/encuestas/registros/{sol.pk}/rechazar/", {"nota": "No es del personal"})
    sol.refresh_from_db()
    assert sol.estado == "rechazada" and not User.objects.filter(email=sol.correo).exists()


def test_panel_para_administrador_sin_institutos(admin_client):
    pagina = admin_client.get("/encuestas/")
    assert pagina.status_code == 200
    assert "Enlaces para el personal" in pagina.content.decode()
