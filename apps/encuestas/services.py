"""Enlaces de encuesta, recepción de respuestas y su aplicación revisada a la ficha."""

import datetime as dt
import hashlib
import re
import secrets
from dataclasses import dataclass, field
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.auditoria import services as bitacora
from apps.core import services as core_services
from apps.core.models import Cargo, OcupacionCargo, Persona
from apps.eventos import services as eventos
from apps.institutos import services as institutos
from apps.institutos.models import Instituto, Precision
from apps.seguridad import services as seguridad

from .models import EnlaceEncuesta, RespuestaEncuesta, SolicitudRegistro

_TOKEN_VALIDO = re.compile(r"[A-Za-z0-9_-]{32,64}")


class EnvioRechazado(Exception):
    """El enlace no admite (o todavía no admite) otra respuesta."""


def huella(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def enlace_por_token(token: str) -> EnlaceEncuesta | None:
    if not token or not _TOKEN_VALIDO.fullmatch(token):
        return None
    return EnlaceEncuesta.objects.select_related("instituto").filter(huella=huella(token)).first()


@transaction.atomic
def generar_enlace(*, instituto: Instituto, dias: int, actor=None, ip=None):
    """Crea un enlace nuevo y revoca los anteriores del instituto.

    Devuelve (enlace, token). El token solo existe en esta respuesta: no se guarda.
    """
    if not 1 <= dias <= 90:
        raise ValidationError("La vigencia debe estar entre 1 y 90 días.")
    ahora = timezone.now()
    revocados = EnlaceEncuesta.objects.filter(
        instituto=instituto, revocado_en__isnull=True, vence_en__gt=ahora
    ).update(revocado_en=ahora)
    token = secrets.token_urlsafe(32)
    enlace = EnlaceEncuesta.objects.create(
        tipo=EnlaceEncuesta.Tipo.INSTITUTO,
        instituto=instituto,
        max_envios=settings.ENCUESTA_MAX_ENVIOS,
        huella=huella(token),
        vence_en=ahora + dt.timedelta(days=dias),
        creado_por=actor if getattr(actor, "is_authenticated", False) else None,
    )
    bitacora.registrar(
        accion="encuesta_enlace_generado",
        actor=actor,
        objeto=instituto,
        despues={"enlace": enlace.pk, "vence_en": enlace.vence_en, "revocados": revocados},
        ip=ip,
    )
    return enlace, token


@transaction.atomic
def generar_enlace_compartido(
    *, tipo: str, nombre: str, dias: int, max_envios: int, actor=None, ip=None
):
    """Enlace único para todo el personal (carga de institutos o registro).

    Devuelve (enlace, token); el token no se guarda.
    """
    if tipo not in (EnlaceEncuesta.Tipo.CARGA, EnlaceEncuesta.Tipo.REGISTRO):
        raise ValidationError("Tipo de enlace no válido.")
    if not 1 <= dias <= 90 or not 1 <= max_envios <= 1000:
        raise ValidationError("Vigencia de 1 a 90 días y de 1 a 1000 envíos.")
    token = secrets.token_urlsafe(32)
    enlace = EnlaceEncuesta.objects.create(
        tipo=tipo,
        nombre=(nombre or "").strip()[:120],
        max_envios=max_envios,
        huella=huella(token),
        vence_en=timezone.now() + dt.timedelta(days=dias),
        creado_por=actor if getattr(actor, "is_authenticated", False) else None,
    )
    bitacora.registrar(
        accion="encuesta_enlace_generado",
        actor=actor,
        objeto=enlace,
        despues={"tipo": tipo, "vence_en": enlace.vence_en, "max_envios": max_envios},
        ip=ip,
    )
    return enlace, token


def _bloquear_enlace(token: str, tipos) -> EnlaceEncuesta:
    if not _TOKEN_VALIDO.fullmatch(token or ""):
        raise EnvioRechazado("Enlace no válido.")
    enlace = (
        EnlaceEncuesta.objects.select_for_update(of=("self",))
        .select_related("instituto")
        .filter(huella=huella(token), tipo__in=tipos)
        .first()
    )
    if enlace is None or not enlace.vigente:
        raise EnvioRechazado("El enlace venció, fue reemplazado o ya no admite respuestas.")
    return enlace


def _controlar_ritmo(enlace: EnlaceEncuesta, ip: str | None, ahora) -> None:
    """Enlace de un instituto: espera entre envíos. Compartido: tope por IP cada 10 min."""
    if not enlace.compartido:
        espera = settings.ENCUESTA_ESPERA_SEGUNDOS
        if enlace.ultimo_envio_en and (ahora - enlace.ultimo_envio_en).total_seconds() < espera:
            raise EnvioRechazado("Ya recibimos un envío hace un momento. Espere un minuto.")
        return
    if ip is None:
        return
    desde = ahora - dt.timedelta(minutes=10)
    recientes = (
        RespuestaEncuesta.objects.filter(enlace=enlace, ip=ip, creado_en__gte=desde).count()
        + SolicitudRegistro.objects.filter(enlace=enlace, ip=ip, creado_en__gte=desde).count()
    )
    if recientes >= settings.ENCUESTA_MAX_POR_IP:
        raise EnvioRechazado(
            "Demasiados envíos seguidos desde esta conexión. Intente en 10 minutos."
        )


def _contar_envio(enlace: EnlaceEncuesta, ahora) -> None:
    enlace.envios += 1
    enlace.ultimo_envio_en = ahora
    enlace.save(update_fields=["envios", "ultimo_envio_en", "actualizado_en"])


@transaction.atomic
def revocar_enlace(*, enlace: EnlaceEncuesta, actor=None, ip=None) -> None:
    enlace = EnlaceEncuesta.objects.select_for_update().get(pk=enlace.pk)
    if enlace.revocado_en is not None:
        return
    enlace.revocado_en = timezone.now()
    enlace.save(update_fields=["revocado_en", "actualizado_en"])
    bitacora.registrar(
        accion="encuesta_enlace_revocado",
        actor=actor,
        objeto=enlace.instituto,
        despues={"enlace": enlace.pk},
        ip=ip,
    )


@transaction.atomic
def registrar_respuesta(
    *,
    token: str,
    datos: dict,
    contacto: dict,
    instituto: Instituto | None = None,
    lat: Decimal | None = None,
    lon: Decimal | None = None,
    metodo: str = "",
    precision_m: int | None = None,
    ip: str | None = None,
) -> RespuestaEncuesta:
    enlace = _bloquear_enlace(token, [EnlaceEncuesta.Tipo.INSTITUTO, EnlaceEncuesta.Tipo.CARGA])
    if enlace.compartido:
        if instituto is None:
            raise EnvioRechazado("Elija el instituto.")
    else:
        instituto = enlace.instituto
    ahora = timezone.now()
    _controlar_ritmo(enlace, ip, ahora)
    respuesta = RespuestaEncuesta.objects.create(
        enlace=enlace,
        instituto=instituto,
        datos=datos,
        contacto=contacto,
        lat=lat,
        lon=lon,
        metodo_ubicacion=metodo[:20],
        precision_m=precision_m,
        ip=ip,
    )
    _contar_envio(enlace, ahora)
    bitacora.registrar(
        accion="encuesta_respondida",
        objeto=instituto,
        despues={"respuesta": respuesta.pk, "envio": enlace.envios},
        ip=ip,
    )
    eventos.publicar(
        tipo="encuestas.respondida",
        agregado="instituto",
        agregado_id=instituto.pk,
        payload={"respuesta": respuesta.pk},
    )
    return respuesta


def precision_sugerida(respuesta: RespuestaEncuesta) -> str:
    """GPS en el sitio solo si lo declaró y el celular informó buena exactitud."""
    if respuesta.metodo_ubicacion == "gps" and (respuesta.precision_m or 10**6) <= 50:
        return Precision.GPS_SITIO
    if respuesta.metodo_ubicacion in ("gps", "mapa"):
        return Precision.VERIFICADA_MAPA
    return Precision.PLANILLA


def _lineas(texto: str) -> list[str]:
    return [linea.strip(" -•\t") for linea in (texto or "").splitlines() if linea.strip(" -•\t")]


@transaction.atomic
def aplicar_respuesta(
    *, respuesta: RespuestaEncuesta, partes: set[str], precision: str = "", nota="", actor, ip=None
) -> dict:
    """Aplica a la ficha solo las partes elegidas por quien revisa. Devuelve lo cambiado."""
    respuesta = RespuestaEncuesta.objects.select_for_update().get(pk=respuesta.pk)
    if respuesta.estado != RespuestaEncuesta.Estado.PENDIENTE:
        raise ValidationError("Esta respuesta ya fue revisada.")
    instituto, datos = respuesta.instituto, respuesta.datos
    fuente = f"Encuesta #{respuesta.pk}"
    resultado: dict = {}
    if "ubicacion" in partes:
        if respuesta.lat is None:
            raise ValidationError("La respuesta no trae ubicación.")
        institutos.registrar_ubicacion(
            instituto=instituto,
            lat=respuesta.lat,
            lon=respuesta.lon,
            precision=precision or precision_sugerida(respuesta),
            fuente=fuente,
            actor=actor,
            ip=ip,
        )
        resultado["ubicacion"] = True
    if "generales" in partes:
        cambios = {c: datos.get(c, "") for c in ("direccion", "municipio", "provincia")}
        if datos.get("dependencia") in Instituto.Dependencia.values:
            cambios["dependencia"] = datos["dependencia"]
        resultado["generales"] = institutos.actualizar_datos_generales(
            instituto=instituto, cambios=cambios, actor=actor, ip=ip, fuente=fuente
        )
    if "matricula" in partes:
        if datos.get("estudiantes") is None or not datos.get("gestion_matricula"):
            raise ValidationError("La respuesta no trae matrícula con su gestión.")
        institutos.registrar_matricula(
            instituto=instituto,
            anio=int(datos["gestion_matricula"]),
            estudiantes=int(datos["estudiantes"]),
            fuente="encuesta",
            actor=actor,
            ip=ip,
        )
        resultado["matricula"] = True
    if "derecho" in partes:
        if datos.get("derecho") in (None, "", "no_se"):
            raise ValidationError("La respuesta no indica el derecho propietario.")
        institutos.guardar_derecho_propietario(
            instituto=instituto,
            estado=datos["derecho"],
            folio_real=datos.get("folio_real", ""),
            detalle=f"Declarado en {fuente.lower()}; verificar con documento.",
            actor=actor,
            ip=ip,
            fuente=fuente,
        )
        resultado["derecho"] = True
    if "carreras" in partes:
        resultado["carreras"] = institutos.agregar_carreras(
            instituto=instituto,
            nombres=_lineas(datos.get("carreras")),
            actor=actor,
            ip=ip,
            fuente=fuente,
        )
    respuesta.estado = RespuestaEncuesta.Estado.APLICADA
    respuesta.partes_aplicadas = sorted(partes)
    respuesta.nota_revision = nota[:1000]
    respuesta.revisado_por = actor
    respuesta.revisado_en = timezone.now()
    respuesta.save()
    bitacora.registrar(
        accion="encuesta_aplicada",
        actor=actor,
        objeto=instituto,
        despues={"respuesta": respuesta.pk, "partes": sorted(partes), "nota": nota[:200]},
        ip=ip,
    )
    return resultado


@transaction.atomic
def descartar_respuesta(*, respuesta: RespuestaEncuesta, nota: str, actor, ip=None) -> None:
    respuesta = RespuestaEncuesta.objects.select_for_update().get(pk=respuesta.pk)
    if respuesta.estado != RespuestaEncuesta.Estado.PENDIENTE:
        raise ValidationError("Esta respuesta ya fue revisada.")
    respuesta.estado = RespuestaEncuesta.Estado.DESCARTADA
    respuesta.nota_revision = nota[:1000]
    respuesta.revisado_por = actor
    respuesta.revisado_en = timezone.now()
    respuesta.save()
    bitacora.registrar(
        accion="encuesta_descartada",
        actor=actor,
        objeto=respuesta.instituto,
        despues={"respuesta": respuesta.pk, "nota": nota[:200]},
        ip=ip,
    )


# --- Registro del personal ---------------------------------------------------------------


@transaction.atomic
def registrar_solicitud(*, token: str, datos: dict, ip: str | None = None) -> SolicitudRegistro:
    enlace = _bloquear_enlace(token, [EnlaceEncuesta.Tipo.REGISTRO])
    ahora = timezone.now()
    _controlar_ritmo(enlace, ip, ahora)
    if datos.get("rol_solicitado") not in seguridad.ROLES_SOLICITABLES:
        raise EnvioRechazado("Rol no válido.")
    solicitud = SolicitudRegistro.objects.create(enlace=enlace, ip=ip, **datos)
    _contar_envio(enlace, ahora)
    bitacora.registrar(
        accion="registro_solicitado",
        objeto=solicitud,
        despues={"solicitud": solicitud.pk, "unidad": getattr(solicitud.unidad, "sigla", "")},
        ip=ip,
    )
    eventos.publicar(
        tipo="encuestas.registro_solicitado",
        agregado="solicitud_registro",
        agregado_id=solicitud.pk,
    )
    return solicitud


@transaction.atomic
def aprobar_registro(
    *,
    solicitud: SolicitudRegistro,
    rol: str,
    tipo_ocupacion: str,
    cargo: Cargo | None = None,
    nuevo_cargo: dict | None = None,
    actor,
    ip=None,
):
    """Crea usuario, persona y ocupación del cargo. Devuelve el usuario (sin contraseña)."""
    solicitud = SolicitudRegistro.objects.select_for_update().get(pk=solicitud.pk)
    if solicitud.estado != SolicitudRegistro.Estado.PENDIENTE:
        raise ValidationError("Esta solicitud ya fue revisada.")
    if (cargo is None) == (not nuevo_cargo):
        raise ValidationError("Elija un cargo existente o cree uno nuevo (solo una opción).")
    if tipo_ocupacion not in OcupacionCargo.Tipo.values:
        raise ValidationError("Tipo de ocupación no válido.")
    if nuevo_cargo:
        cargo = core_services.crear_cargo(**nuevo_cargo, actor=actor, ip=ip)
    usuario = seguridad.crear_usuario(
        nombres=solicitud.nombres,
        apellidos=solicitud.apellidos,
        correo=solicitud.correo,
        rol=rol,
        actor=actor,
        ip=ip,
    )
    persona = Persona.objects.create(
        usuario=usuario,
        nombres=solicitud.nombres,
        apellidos=solicitud.apellidos,
        email=solicitud.correo,
    )
    core_services.asignar_cargo(
        persona=persona,
        cargo=cargo,
        tipo=tipo_ocupacion,
        desde=timezone.localdate(),
        acto_designacion="Alta para pruebas (solicitud de registro)",
        actor=actor,
        ip=ip,
    )
    solicitud.estado = SolicitudRegistro.Estado.APROBADA
    solicitud.usuario = usuario
    solicitud.revisado_por = actor
    solicitud.revisado_en = timezone.now()
    solicitud.save()
    bitacora.registrar(
        accion="registro_aprobado",
        actor=actor,
        objeto=solicitud,
        despues={"usuario": usuario.username, "cargo": cargo.codigo, "rol": rol},
        ip=ip,
    )
    return usuario


@transaction.atomic
def rechazar_registro(*, solicitud: SolicitudRegistro, nota: str, actor, ip=None) -> None:
    solicitud = SolicitudRegistro.objects.select_for_update().get(pk=solicitud.pk)
    if solicitud.estado != SolicitudRegistro.Estado.PENDIENTE:
        raise ValidationError("Esta solicitud ya fue revisada.")
    solicitud.estado = SolicitudRegistro.Estado.RECHAZADA
    solicitud.nota_revision = nota[:1000]
    solicitud.revisado_por = actor
    solicitud.revisado_en = timezone.now()
    solicitud.save()
    bitacora.registrar(
        accion="registro_rechazado",
        actor=actor,
        objeto=solicitud,
        despues={"nota": nota[:200]},
        ip=ip,
    )


# --- Importación de respuestas de Google Forms -------------------------------------------


@dataclass
class InformeImportacion:
    creadas: int = 0
    observaciones: list = field(default_factory=list)
    simulacion: bool = False

    def resumen(self) -> str:
        modo = "SIMULACIÓN (no se guardó nada)" if self.simulacion else "Importación aplicada"
        return (
            f"{modo}: {self.creadas} solicitudes nuevas, {len(self.observaciones)} observaciones."
        )


class _Revertir(Exception):
    pass


def importar_solicitudes(*, filas: list[dict], actor, ip=None, simular=False) -> InformeImportacion:
    """Crea solicitudes pendientes desde las respuestas de Google Forms (no crea usuarios)."""
    from django.contrib.auth import get_user_model
    from django.core.validators import validate_email

    from apps.core.models import Unidad

    from . import formulario_google as fg
    from .forms import ROLES

    unidades = {fg.etiqueta_unidad(u): u for u in Unidad.objects.filter(activo=True)}
    cargos = {
        fg.etiqueta_cargo(c): c for c in Cargo.objects.filter(activo=True).select_related("unidad")
    }
    roles = {texto: clave for clave, texto in ROLES}
    Usuario = get_user_model()
    informe = InformeImportacion(simulacion=simular)
    vistos: set[str] = set()
    try:
        with transaction.atomic():
            for f in filas:
                n, correo = f["fila"], f.get("correo", "").lower()
                quien = f"{f.get('nombres', '')} {f.get('apellidos', '')}".strip()[:80]
                if "consentimiento" in f and not f["consentimiento"]:
                    informe.observaciones.append((n, f"{quien}: sin autorización; se omite."))
                    continue
                try:
                    validate_email(correo)
                except ValidationError:
                    informe.observaciones.append((n, f"{quien}: correo no válido."))
                    continue
                if (
                    correo in vistos
                    or Usuario.objects.filter(email__iexact=correo).exists()
                    or SolicitudRegistro.objects.filter(
                        correo__iexact=correo,
                        estado__in=[
                            SolicitudRegistro.Estado.PENDIENTE,
                            SolicitudRegistro.Estado.APROBADA,
                        ],
                    ).exists()
                ):
                    informe.observaciones.append(
                        (n, f"{quien}: ya registrado o repetido; se omite.")
                    )
                    continue
                unidad = unidades.get(f.get("unidad", ""))
                rol = roles.get(f.get("rol", ""))
                if not f.get("nombres") or not f.get("apellidos") or unidad is None or rol is None:
                    informe.observaciones.append(
                        (n, f"{quien or 'Sin nombre'}: faltan nombres, unidad o rol válidos.")
                    )
                    continue
                cargo = cargos.get(f.get("cargo", ""))
                if cargo is not None and cargo.unidad_id != unidad.pk:
                    informe.observaciones.append(
                        (n, f"{quien}: el cargo elegido es de otra unidad; queda como texto.")
                    )
                    cargo = None
                cargo_texto = f.get("cargo_texto", "") or ("" if cargo else f.get("cargo", ""))
                if cargo_texto == fg.NO_ESTA:
                    cargo_texto = ""
                notas = [
                    f"Ocupa el cargo como: {f['tipo_ocupacion']}."
                    if f.get("tipo_ocupacion")
                    else "",
                    f"Jefe inmediato: {f['jefe']}." if f.get("jefe") else "",
                    f.get("observaciones", ""),
                ]
                solicitud = SolicitudRegistro.objects.create(
                    origen=SolicitudRegistro.Origen.GOOGLE,
                    nombres=f["nombres"][:120],
                    apellidos=f["apellidos"][:120],
                    correo=correo,
                    celular=f.get("celular", "")[:40],
                    unidad=unidad,
                    cargo_solicitado=cargo,
                    cargo_texto=cargo_texto[:150],
                    rol_solicitado=rol,
                    firma_documentos=f.get("firma", "").casefold() in ("sí", "si"),
                    observaciones="\n".join(x for x in notas if x)[:2000],
                )
                vistos.add(correo)
                informe.creadas += 1
                bitacora.registrar(
                    accion="registro_solicitado",
                    actor=actor,
                    objeto=solicitud,
                    despues={"solicitud": solicitud.pk, "origen": "google_forms", "fila": n},
                    ip=ip,
                )
            if simular:
                raise _Revertir
    except _Revertir:
        pass
    return informe
