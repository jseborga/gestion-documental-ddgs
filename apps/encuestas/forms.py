"""Formulario público de la encuesta y formularios del panel de revisión."""

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.institutos import services as institutos_services
from apps.institutos.models import DerechoPropietario, Instituto, Precision

TEXTO_LARGO = 2000
NO_SE = ("no_se", "No sé")

METODOS = [
    ("", "—"),
    ("gps", "Usé el GPS del celular estando en el instituto"),
    ("mapa", "Marqué el punto en el mapa"),
    ("escrito", "Escribí o pegué coordenadas o un enlace de Google Maps"),
]
ESTADOS_BIEN = [("bueno", "Bueno"), ("regular", "Regular"), ("malo", "Malo"), NO_SE]
SERVICIOS = [
    ("agua", "Agua potable"),
    ("energia", "Energía eléctrica"),
    ("alcantarillado", "Alcantarillado"),
    ("internet", "Internet"),
    ("gas", "Gas domiciliario"),
]

# Campos que se guardan como dato personal (separados del resto).
CAMPOS_CONTACTO = (
    "informante_nombre",
    "informante_cargo",
    "informante_telefono",
    "informante_correo",
)


def _texto(etiqueta, largo=200, requerido=False, ayuda=""):
    return forms.CharField(label=etiqueta, max_length=largo, required=requerido, help_text=ayuda)


def _area(etiqueta, ayuda=""):
    return forms.CharField(
        label=etiqueta,
        max_length=TEXTO_LARGO,
        required=False,
        help_text=ayuda,
        widget=forms.Textarea(attrs={"rows": 3}),
    )


def _entero(etiqueta, maximo):
    return forms.IntegerField(label=etiqueta, required=False, min_value=0, max_value=maximo)


class EncuestaForm(forms.Form):
    # 1. Datos generales
    nombre_oficial = _texto("Nombre oficial del instituto", 250, True)
    direccion = _texto("Dirección (zona, calle, número o referencia)", 300)
    municipio = _texto("Municipio", 80)
    provincia = _texto("Provincia", 80)
    telefono_institucional = _texto("Teléfono del instituto", 40)
    correo_institucional = forms.EmailField(label="Correo del instituto", required=False)

    # 2. Ubicación
    ubicacion_correcta = forms.ChoiceField(
        label="¿La ubicación que muestra el mapa es correcta?",
        choices=[("si", "Sí, es correcta"), ("corregida", "No, la corregí abajo"), NO_SE],
        initial="no_se",
    )
    coordenadas = _texto(
        "Coordenadas o enlace de Google Maps",
        2000,
        ayuda="Ej.: -16.4955, -68.1336. Se llena solo si usa el botón GPS o toca el mapa.",
    )
    metodo = forms.ChoiceField(label="¿Cómo obtuvo la ubicación?", choices=METODOS, required=False)
    precision_m = forms.IntegerField(
        required=False, min_value=0, max_value=100000, widget=forms.HiddenInput
    )

    # 3. Situación legal y académica
    resolucion = _texto("Resolución Ministerial de creación o funcionamiento (N° y año)", 300)
    dependencia = forms.ChoiceField(
        label="Dependencia",
        choices=[*Instituto.Dependencia.choices[:-1], NO_SE],
        initial="no_se",
    )
    carreras = _area("Carreras vigentes", "Una carrera por línea.")
    gestion_matricula = forms.IntegerField(
        label="Gestión de la matrícula", min_value=2000, max_value=2100, required=False
    )
    estudiantes = _entero("Estudiantes inscritos (total)", 100000)
    estudiantes_mujeres = _entero("De ellos, mujeres", 100000)
    docentes = _entero("Docentes", 5000)
    administrativos = _entero("Personal administrativo", 5000)

    # 4. Infraestructura y derecho propietario
    derecho = forms.ChoiceField(label="Situación del derecho propietario del terreno", choices=[])
    folio_real = _texto("N° de folio real (si tiene)", 40)
    superficie_terreno_m2 = forms.DecimalField(
        label="Superficie del terreno (m²)",
        required=False,
        min_value=0,
        max_digits=12,
        decimal_places=2,
    )
    superficie_construida_m2 = forms.DecimalField(
        label="Superficie construida (m²)",
        required=False,
        min_value=0,
        max_digits=12,
        decimal_places=2,
    )
    estado_infraestructura = forms.ChoiceField(
        label="Estado general de la infraestructura", choices=ESTADOS_BIEN, initial="no_se"
    )
    servicios = forms.MultipleChoiceField(
        label="Servicios con los que cuenta",
        choices=SERVICIOS,
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    necesidades_infraestructura = _area("Principales necesidades de infraestructura")

    # 5. Equipamiento y bienes
    estado_equipamiento = forms.ChoiceField(
        label="Estado general del equipamiento", choices=ESTADOS_BIEN, initial="no_se"
    )
    activos_en_desuso = _area(
        "Equipos o bienes que no se usan", "Qué son, cuántos y por qué no se usan."
    )
    necesidades_equipamiento = _area("Equipamiento que hace falta")

    # 6. Proyectos
    proyectos_en_curso = _area("Proyectos u obras en curso", "Nombre, financiador y avance.")
    proyectos_requeridos = _area("Proyectos que el instituto necesita (en orden de prioridad)")
    observaciones = _area("Otras observaciones o correcciones")

    # 7. Quién responde (dato personal)
    informante_nombre = _texto("Su nombre completo", 150, True)
    informante_cargo = _texto("Su cargo en el instituto", 100, True)
    informante_telefono = _texto("Su teléfono de contacto", 40)
    informante_correo = forms.EmailField(label="Su correo", required=False)
    consentimiento = forms.BooleanField(
        label="Autorizo que mis datos de contacto se usen solo para verificar esta información.",
    )
    veracidad = forms.BooleanField(
        label="Declaro que la información es correcta según mi conocimiento."
    )

    SECCIONES = [
        (
            "generales",
            "1. Datos generales",
            [
                "nombre_oficial",
                "direccion",
                "municipio",
                "provincia",
                "telefono_institucional",
                "correo_institucional",
            ],
        ),
        ("ubicacion", "2. Ubicación", ["ubicacion_correcta", "coordenadas", "metodo"]),
        (
            "academico",
            "3. Situación legal y académica",
            [
                "resolucion",
                "dependencia",
                "carreras",
                "gestion_matricula",
                "estudiantes",
                "estudiantes_mujeres",
                "docentes",
                "administrativos",
            ],
        ),
        (
            "infraestructura",
            "4. Terreno e infraestructura",
            [
                "derecho",
                "folio_real",
                "superficie_terreno_m2",
                "superficie_construida_m2",
                "estado_infraestructura",
                "servicios",
                "necesidades_infraestructura",
            ],
        ),
        (
            "equipamiento",
            "5. Equipamiento y bienes",
            ["estado_equipamiento", "activos_en_desuso", "necesidades_equipamiento"],
        ),
        (
            "proyectos",
            "6. Proyectos",
            ["proyectos_en_curso", "proyectos_requeridos", "observaciones"],
        ),
        ("informante", "7. Quién responde", [*CAMPOS_CONTACTO, "consentimiento", "veracidad"]),
    ]

    def secciones(self):
        return [
            (clave, titulo, [self[c] for c in campos]) for clave, titulo, campos in self.SECCIONES
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        etiquetas = dict(DerechoPropietario.Estado.choices)
        etiquetas["a_nombre_entidad"] = f"A nombre de {settings.INSTITUCION_NOMBRE}"
        etiquetas["otro"] = "Otro (municipio, comunidad, comodato, alquiler…)"
        self.fields["derecho"].choices = [
            *((clave, etiquetas[clave]) for clave in DerechoPropietario.Estado.values[:-1]),
            NO_SE,
        ]
        self.fields["derecho"].initial = "no_se"
        self.fields["gestion_matricula"].initial = timezone.localdate().year

    def clean(self):
        datos = super().clean()
        texto = (datos.get("coordenadas") or "").strip()
        datos["lat"] = datos["lon"] = None
        if texto:
            try:
                lat, lon = institutos_services.parsear_coordenadas(texto)
                institutos_services.validar_en_zona(lat, lon)
            except ValidationError as error:
                self.add_error("coordenadas", error)
            else:
                datos["lat"], datos["lon"] = lat, lon
        if datos.get("ubicacion_correcta") == "corregida" and not texto:
            self.add_error("coordenadas", "Indique la ubicación correcta.")
        total, mujeres = datos.get("estudiantes"), datos.get("estudiantes_mujeres")
        if total is not None and mujeres is not None and mujeres > total:
            self.add_error("estudiantes_mujeres", "No puede ser mayor que el total.")
        return datos

    def separar(self) -> tuple[dict, dict]:
        """(datos sin información personal, contacto del informante), listos para JSON."""
        datos, contacto = {}, {}
        omitir = {"consentimiento", "veracidad", "coordenadas", "lat", "lon", "precision_m"}
        for campo, valor in self.cleaned_data.items():
            if campo in omitir:
                continue
            if hasattr(valor, "as_tuple"):  # Decimal
                valor = str(valor)
            (contacto if campo in CAMPOS_CONTACTO else datos)[campo] = valor
        return datos, contacto


PARTES = [
    ("ubicacion", "Ubicación"),
    ("generales", "Dirección, municipio, provincia y dependencia"),
    ("matricula", "Matrícula"),
    ("derecho", "Derecho propietario y folio real"),
    ("carreras", "Agregar carreras que falten"),
]


class GenerarEnlacesForm(forms.Form):
    institutos = forms.ModelMultipleChoiceField(queryset=Instituto.objects.none(), required=False)
    todos = forms.BooleanField(required=False)
    dias = forms.IntegerField(min_value=1, max_value=90, initial=30, label="Vigencia (días)")
    formato = forms.ChoiceField(choices=[("pantalla", "Pantalla"), ("csv", "CSV")])

    def __init__(self, *args, queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["institutos"].queryset = (
            queryset if queryset is not None else Instituto.objects.none()
        )

    def clean(self):
        datos = super().clean()
        if not datos.get("todos") and not datos.get("institutos"):
            raise ValidationError("Elija al menos un instituto o marque «todos».")
        return datos


class AplicarForm(forms.Form):
    partes = forms.MultipleChoiceField(
        choices=PARTES, widget=forms.CheckboxSelectMultiple, label="Aplicar a la ficha"
    )
    precision = forms.ChoiceField(
        label="Precisión de la ubicación",
        choices=[c for c in Precision.choices if c[0] != Precision.PENDIENTE],
        required=False,
    )
    nota = forms.CharField(label="Nota de revisión", max_length=1000, required=False)


class DescartarForm(forms.Form):
    nota = forms.CharField(label="Motivo", max_length=1000)
