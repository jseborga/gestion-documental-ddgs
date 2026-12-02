"""Formulario de registro del personal en Google Forms: script generador e importación.

El sistema genera un Google Apps Script con las unidades y cargos de la base; quien lo
ejecuta en su cuenta de Google obtiene el formulario y su hoja de respuestas. Las respuestas
se descargan como CSV y se importan como solicitudes de registro pendientes de aprobación.
Los títulos de las preguntas son el contrato entre ambos lados: no cambiarlos en Google.
"""

import csv
import io
import json

from django.core.exceptions import ValidationError

from .forms import ROLES

TITULOS = {
    "nombres": "Nombres",
    "apellidos": "Apellidos",
    "correo": "Correo electrónico",
    "celular": "Celular",
    "unidad": "Unidad donde trabaja",
    "cargo": "Su cargo (si está en la lista)",
    "cargo_texto": "Si su cargo no está en la lista, escríbalo",
    "tipo_ocupacion": "¿Cómo ocupa el cargo?",
    "jefe": "Cargo de su jefe inmediato",
    "rol": "¿Qué hará en el sistema?",
    "firma": "¿Firma documentos (notas, informes)?",
    "observaciones": "Observaciones",
    "consentimiento": "Autorización",
}
NO_ESTA = "Mi cargo no está en la lista"
OCUPACIONES = ["Titular", "Interino", "Suplente", "No sé"]
CONSENTIMIENTO = "Autorizo el uso de estos datos para crear mi usuario en el sistema de pruebas."
MAX_FILAS = 500
MAX_BYTES = 2 * 1024 * 1024


def etiqueta_unidad(unidad) -> str:
    return f"{unidad.sigla} – {unidad.nombre}"


def etiqueta_cargo(cargo) -> str:
    return f"{cargo.nombre} ({cargo.unidad.sigla})"


def script(*, unidades, cargos, institucion: str) -> str:
    """Google Apps Script que crea el formulario. Todo texto va como literal JSON."""
    j = json.dumps  # cadenas JS seguras (comillas, saltos y caracteres especiales escapados)
    datos = {
        "titulo": f"Registro de personal y cargos – {institucion}",
        "descripcion": (
            "Con estos datos se crea su usuario para probar los flujos del sistema de gestión "
            "documental (recepción, derivación, respuesta y firma). Un administrador revisa "
            "cada registro y le enviará un enlace para definir su contraseña. Sus datos se "
            "usan solo para crear su cuenta y no se publican. No escriba contraseñas aquí."
        ),
        "t": TITULOS,
        "unidades": [etiqueta_unidad(u) for u in unidades],
        "cargos": [etiqueta_cargo(c) for c in cargos] + [NO_ESTA],
        "ocupaciones": OCUPACIONES,
        "roles": [texto for _, texto in ROLES],
        "consentimiento": CONSENTIMIENTO,
    }
    return f"""/**
 * Crea el formulario «Registro de personal y cargos» en su cuenta de Google.
 * Generado por el sistema de gestión documental. Uso:
 *   1. Abra https://script.google.com y cree un proyecto nuevo.
 *   2. Borre el contenido, pegue este archivo completo y guarde.
 *   3. Ejecute la función crearFormulario y autorice el acceso cuando Google lo pida.
 *   4. Abra «Registro de ejecución»: ahí están el enlace para compartir y el de edición.
 * No cambie los títulos de las preguntas: el sistema los usa para importar las respuestas.
 */
var DATOS = {j(datos, ensure_ascii=False, indent=2)};

function crearFormulario() {{
  var t = DATOS.t;
  var form = FormApp.create(DATOS.titulo);
  form.setDescription(DATOS.descripcion);
  form.setCollectEmail(false);
  form.setProgressBar(false);
  form.setConfirmationMessage(
    "¡Registro recibido! Un administrador lo revisará y le enviará su enlace de activación."
  );

  form.addSectionHeaderItem().setTitle("Sus datos");
  form.addTextItem().setTitle(t.nombres).setRequired(true);
  form.addTextItem().setTitle(t.apellidos).setRequired(true);
  form.addTextItem().setTitle(t.correo).setRequired(true)
      .setHelpText("Preferiblemente el institucional.")
      .setValidation(FormApp.createTextValidation().requireTextIsEmail().build());
  form.addTextItem().setTitle(t.celular)
      .setValidation(FormApp.createTextValidation().requireTextMatchesPattern("[0-9 +]{{7,15}}")
        .setHelpText("Solo números.").build());

  form.addSectionHeaderItem().setTitle("Su puesto");
  form.addListItem().setTitle(t.unidad).setChoiceValues(DATOS.unidades).setRequired(true);
  form.addListItem().setTitle(t.cargo).setChoiceValues(DATOS.cargos).setRequired(true);
  form.addTextItem().setTitle(t.cargo_texto).setHelpText("Tal como figura en su memorándum.");
  form.addMultipleChoiceItem().setTitle(t.tipo_ocupacion).setChoiceValues(DATOS.ocupaciones).setRequired(true);
  form.addTextItem().setTitle(t.jefe).setHelpText("Ayuda a armar los flujos de derivación.");
  form.addMultipleChoiceItem().setTitle(t.rol).setChoiceValues(DATOS.roles).setRequired(true);
  form.addMultipleChoiceItem().setTitle(t.firma).setChoiceValues(["Sí", "No"]).setRequired(true);
  form.addParagraphTextItem().setTitle(t.observaciones);

  form.addCheckboxItem().setTitle(t.consentimiento).setChoiceValues([DATOS.consentimiento])
      .setRequired(true);

  var hoja = SpreadsheetApp.create(DATOS.titulo + " (respuestas)");
  form.setDestination(FormApp.DestinationType.SPREADSHEET, hoja.getId());

  Logger.log("Enlace para compartir: " + form.shortenFormUrl(form.getPublishedUrl()));
  Logger.log("Editar el formulario: " + form.getEditUrl());
  Logger.log("Hoja de respuestas: " + hoja.getUrl());
}}
"""


def _clave_titulo(texto: str) -> str:
    return " ".join((texto or "").split()).casefold()


def leer_csv(contenido: bytes) -> list[dict]:
    """Lee el CSV descargado de la hoja de respuestas. Devuelve filas con claves internas."""
    if len(contenido) > MAX_BYTES:
        raise ValidationError("El archivo supera 2 MB.")
    try:
        texto = contenido.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValidationError(
            "El archivo debe ser CSV en UTF-8 (descárguelo de Google)."
        ) from error
    lector = csv.reader(io.StringIO(texto))
    try:
        encabezado = next(lector)
    except StopIteration as error:
        raise ValidationError("El archivo está vacío.") from error
    por_titulo = {_clave_titulo(t): clave for clave, t in TITULOS.items()}
    columnas = {
        i: por_titulo[_clave_titulo(t)]
        for i, t in enumerate(encabezado)
        if _clave_titulo(t) in por_titulo
    }
    faltan = {"nombres", "apellidos", "correo", "unidad", "rol"} - set(columnas.values())
    if faltan:
        raise ValidationError(
            "No es la hoja de respuestas del formulario generado por el sistema; faltan: "
            + ", ".join(TITULOS[c] for c in sorted(faltan))
        )
    filas = []
    for numero, fila in enumerate(lector, start=2):
        if numero - 1 > MAX_FILAS:
            raise ValidationError(f"Más de {MAX_FILAS} respuestas; divida el archivo.")
        if not any(c.strip() for c in fila):
            continue
        filas.append(
            {
                "fila": numero,
                **{clave: fila[i].strip() for i, clave in columnas.items() if i < len(fila)},
            }
        )
    return filas
