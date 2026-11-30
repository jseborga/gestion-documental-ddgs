"""Encuesta pública (sin sesión, por enlace) y panel de enlaces y revisión (con `puede()`)."""

import csv
import io

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.institutos import selectors as institutos_selectors
from apps.seguridad.permisos import Accion, puede
from apps.seguridad.red import ip_cliente

from . import services
from .forms import AplicarForm, DescartarForm, EncuestaForm, GenerarEnlacesForm
from .models import EnlaceEncuesta, RespuestaEncuesta

# --- Encuesta pública ------------------------------------------------------------------


def _iniciales(instituto) -> dict:
    """Solo datos no personales del instituto, para que confirme o corrija."""
    iniciales = {
        "nombre_oficial": instituto.nombre,
        "direccion": instituto.direccion,
        "municipio": instituto.municipio,
        "provincia": instituto.provincia,
        "carreras": "\n".join(
            instituto.carreras.filter(vigente=True).values_list("nombre", flat=True)
        ),
    }
    if instituto.dependencia != instituto.Dependencia.SIN_DATO:
        iniciales["dependencia"] = instituto.dependencia
    if instituto.tiene_ubicacion:
        iniciales["coordenadas"] = f"{instituto.lat}, {instituto.lon}"
    return iniciales


def _publica(request, plantilla, contexto, status=200):
    respuesta = render(
        request,
        plantilla,
        {"institucion": settings.INSTITUCION_NOMBRE, **contexto},
        status=status,
    )
    respuesta["X-Robots-Tag"] = "noindex, nofollow"
    return respuesta


@never_cache
@require_http_methods(["GET", "POST"])
def responder(request, token):
    enlace = services.enlace_por_token(token)
    if enlace is None:
        raise Http404
    instituto = enlace.instituto
    if request.method == "GET" and request.GET.get("enviado") == "1":
        return _publica(request, "encuestas/gracias.html", {"instituto": instituto})
    if not enlace.vigente:
        return _publica(request, "encuestas/no_disponible.html", {"instituto": instituto}, 410)
    form = EncuestaForm(request.POST or None, initial=_iniciales(instituto))
    if request.method == "POST" and form.is_valid():
        datos, contacto = form.separar()
        try:
            services.registrar_respuesta(
                token=token,
                datos=datos,
                contacto=contacto,
                lat=form.cleaned_data["lat"],
                lon=form.cleaned_data["lon"],
                metodo=form.cleaned_data.get("metodo") or "",
                precision_m=form.cleaned_data.get("precision_m"),
                ip=ip_cliente(request),
            )
        except services.EnvioRechazado as error:
            form.add_error(None, str(error))
        else:
            return redirect(f"{request.path}?enviado=1")
    return _publica(
        request,
        "encuestas/responder.html",
        {
            "form": form,
            "instituto": instituto,
            "enlace": enlace,
            "teselas": settings.MAPA_TESELAS_URL,
            "atribucion": settings.MAPA_TESELAS_ATRIBUCION,
        },
    )


# --- Panel -----------------------------------------------------------------------------


def _editables(usuario):
    visibles = institutos_selectors.visibles_para(usuario).select_related("unidad")
    pks = [i.pk for i in visibles if puede(usuario, Accion.EDITAR, i)]
    return visibles.filter(pk__in=pks)


def _url_enlace(request, token: str) -> str:
    ruta = reverse("encuesta:responder", args=[token])
    if settings.SITIO_URL:
        return settings.SITIO_URL.rstrip("/") + ruta
    return request.build_absolute_uri(ruta)


def _celda_csv(valor) -> str:
    """Evita que Excel interprete un texto como fórmula (inyección CSV)."""
    texto = str(valor)
    return f"'{texto}" if texto[:1] in ("=", "+", "-", "@", "\t", "\r") else texto


@login_required
@require_GET
def panel(request):
    editables = _editables(request.user)
    if not editables.exists():
        raise PermissionDenied
    ahora = timezone.now()
    institutos = editables.annotate(
        pendientes=Count(
            "respuestas_encuesta",
            filter=Q(respuestas_encuesta__estado=RespuestaEncuesta.Estado.PENDIENTE),
        ),
        respuestas=Count("respuestas_encuesta"),
    ).order_by("numero", "nombre")
    vigentes = {
        e.instituto_id: e
        for e in EnlaceEncuesta.objects.filter(
            instituto__in=editables, revocado_en__isnull=True, vence_en__gt=ahora
        ).order_by("creado_en")
    }
    filas = [(inst, vigentes.get(inst.pk)) for inst in institutos]
    recientes = (
        RespuestaEncuesta.objects.filter(instituto__in=editables)
        .select_related("instituto")
        .order_by("-creado_en")[:50]
    )
    return render(
        request,
        "encuestas/panel.html",
        {
            "filas": filas,
            "recientes": recientes,
            "form": GenerarEnlacesForm(queryset=editables),
            "max_envios": settings.ENCUESTA_MAX_ENVIOS,
        },
    )


@never_cache
@login_required
@require_POST
def generar(request):
    editables = _editables(request.user)
    form = GenerarEnlacesForm(request.POST, queryset=editables)
    if not form.is_valid():
        messages.error(request, " ".join(form.non_field_errors()) or "Revise los datos.")
        return redirect("encuestas:panel")
    elegidos = editables if form.cleaned_data["todos"] else form.cleaned_data["institutos"]
    generados = []
    for instituto in elegidos.order_by("numero", "nombre"):
        enlace, token = services.generar_enlace(
            instituto=instituto,
            dias=form.cleaned_data["dias"],
            actor=request.user,
            ip=ip_cliente(request),
        )
        generados.append((instituto, enlace, _url_enlace(request, token)))
    if form.cleaned_data["formato"] == "csv":
        salida = io.StringIO()
        escritor = csv.writer(salida, delimiter=";")
        escritor.writerow(["N°", "Instituto", "Provincia", "Municipio", "Enlace", "Vence"])
        for inst, enlace, url in generados:
            escritor.writerow(
                [
                    inst.numero or "",
                    _celda_csv(inst.nombre),
                    _celda_csv(inst.provincia),
                    _celda_csv(inst.municipio),
                    url,
                    timezone.localtime(enlace.vence_en).strftime("%d/%m/%Y"),
                ]
            )
        respuesta = HttpResponse("﻿" + salida.getvalue(), content_type="text/csv; charset=utf-8")
        respuesta["Content-Disposition"] = 'attachment; filename="enlaces-encuesta.csv"'
        return respuesta
    return render(request, "encuestas/enlaces_generados.html", {"generados": generados})


@login_required
@require_POST
def revocar(request, pk):
    enlace = get_object_or_404(EnlaceEncuesta.objects.select_related("instituto"), pk=pk)
    if not puede(request.user, Accion.EDITAR, enlace.instituto):
        raise PermissionDenied
    services.revocar_enlace(enlace=enlace, actor=request.user, ip=ip_cliente(request))
    messages.success(request, f"Enlace de «{enlace.instituto}» revocado.")
    return redirect("encuestas:panel")


def _respuesta_visible(request, pk):
    respuesta = get_object_or_404(
        RespuestaEncuesta.objects.select_related("instituto__unidad", "revisado_por"), pk=pk
    )
    if not puede(request.user, Accion.VER, respuesta.instituto):
        raise PermissionDenied
    return respuesta


@login_required
@require_GET
def respuesta(request, pk):
    resp = _respuesta_visible(request, pk)
    puede_editar = puede(request.user, Accion.EDITAR, resp.instituto)
    inst = resp.instituto
    derecho = getattr(inst, "derecho_propietario", None)
    matricula = inst.matriculas.first()
    comparacion = [
        ("Nombre", inst.nombre, resp.datos.get("nombre_oficial")),
        ("Dirección", inst.direccion, resp.datos.get("direccion")),
        ("Municipio", inst.municipio, resp.datos.get("municipio")),
        ("Provincia", inst.provincia, resp.datos.get("provincia")),
        ("Dependencia", inst.get_dependencia_display(), resp.datos.get("dependencia")),
        (
            "Ubicación",
            f"{inst.lat}, {inst.lon} ({inst.get_precision_display()})"
            if inst.tiene_ubicacion
            else "",
            f"{resp.lat}, {resp.lon}" if resp.lat is not None else "",
        ),
        (
            "Matrícula",
            f"{matricula.estudiantes} ({matricula.anio})" if matricula else "",
            f"{resp.datos.get('estudiantes')} ({resp.datos.get('gestion_matricula')})"
            if resp.datos.get("estudiantes") is not None
            else "",
        ),
        (
            "Derecho propietario",
            f"{derecho.get_estado_display()} {derecho.folio_real}".strip() if derecho else "",
            f"{resp.datos.get('derecho')} {resp.datos.get('folio_real', '')}".strip(),
        ),
    ]
    pendiente = resp.estado == RespuestaEncuesta.Estado.PENDIENTE
    return render(
        request,
        "encuestas/respuesta.html",
        {
            "resp": resp,
            "inst": inst,
            "comparacion": comparacion,
            "carreras_actuales": list(
                inst.carreras.filter(vigente=True).values_list("nombre", flat=True)
            ),
            "puede_editar": puede_editar,
            # Dato personal: solo para quien opera la unidad.
            "contacto": resp.contacto if puede_editar else None,
            "form_aplicar": AplicarForm(initial={"precision": services.precision_sugerida(resp)})
            if puede_editar and pendiente
            else None,
            "form_descartar": DescartarForm() if puede_editar and pendiente else None,
        },
    )


def _respuesta_editable(request, pk):
    resp = _respuesta_visible(request, pk)
    if not puede(request.user, Accion.EDITAR, resp.instituto):
        raise PermissionDenied
    return resp


@login_required
@require_POST
def aplicar(request, pk):
    resp = _respuesta_editable(request, pk)
    form = AplicarForm(request.POST)
    if form.is_valid():
        try:
            services.aplicar_respuesta(
                respuesta=resp,
                partes=set(form.cleaned_data["partes"]),
                precision=form.cleaned_data["precision"],
                nota=form.cleaned_data["nota"],
                actor=request.user,
                ip=ip_cliente(request),
            )
            messages.success(request, "Respuesta aplicada a la ficha.")
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
    else:
        messages.error(request, "Elija al menos una parte para aplicar.")
    return redirect("encuestas:respuesta", pk=resp.pk)


@login_required
@require_POST
def descartar(request, pk):
    resp = _respuesta_editable(request, pk)
    form = DescartarForm(request.POST)
    if form.is_valid():
        try:
            services.descartar_respuesta(
                respuesta=resp,
                nota=form.cleaned_data["nota"],
                actor=request.user,
                ip=ip_cliente(request),
            )
            messages.success(request, "Respuesta descartada.")
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
    else:
        messages.error(request, "Indique el motivo.")
    return redirect("encuestas:respuesta", pk=resp.pk)
