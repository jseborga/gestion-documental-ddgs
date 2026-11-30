from django import forms

from .models import DerechoPropietario, Precision
from .selectors import SEMAFORO


class FiltroForm(forms.Form):
    q = forms.CharField(required=False, max_length=80, label="Buscar")
    region = forms.ChoiceField(required=False, label="Región")
    provincia = forms.ChoiceField(required=False, label="Provincia")
    estado = forms.ChoiceField(
        required=False, label="Situación", choices=[("", "Todas"), *SEMAFORO.items()]
    )
    derecho = forms.ChoiceField(
        required=False,
        label="Derecho propietario",
        choices=[("", "Todos"), *DerechoPropietario.Estado.choices],
    )
    sin_ubicacion = forms.BooleanField(required=False, label="Solo sin ubicación")

    def __init__(self, *args, regiones=(), provincias=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["region"].choices = [("", "Todas"), *((r, r) for r in regiones)]
        self.fields["provincia"].choices = [("", "Todas"), *((p, p) for p in provincias)]


class UbicacionForm(forms.Form):
    coordenadas = forms.CharField(
        label="Coordenadas o enlace de Google Maps",
        max_length=2000,
        help_text="Ej.: -16.4955, -68.1336 o el enlace completo de Google Maps.",
    )
    precision = forms.ChoiceField(
        label="Precisión",
        choices=[c for c in Precision.choices if c[0] != Precision.PENDIENTE],
        initial=Precision.VERIFICADA_MAPA,
    )
    fuente = forms.CharField(label="Fuente", max_length=200, required=False)


class ImportarForm(forms.Form):
    unidad = forms.ModelChoiceField(queryset=None, label="Unidad responsable", empty_label=None)
    datos = forms.FileField(label="Planilla de datos (.xlsx)")
    ficha = forms.FileField(label="Ficha técnica (.xlsx)")
    observaciones = forms.FileField(
        label="Observaciones revisadas a mano (.csv, opcional)", required=False
    )
    simular = forms.BooleanField(
        label="Solo simular (revisar sin guardar)", required=False, initial=True
    )

    def __init__(self, *args, **kwargs):
        from django.conf import settings

        from apps.core.models import Unidad

        super().__init__(*args, **kwargs)
        self.fields["unidad"].queryset = Unidad.objects.filter(activo=True).order_by("sigla")
        sugerida = Unidad.objects.filter(sigla="DDGS").first()
        if sugerida:
            self.fields["unidad"].initial = sugerida.pk
        self.max_bytes = settings.IMPORTACION_MAX_MB * 1024 * 1024

    def _archivo(self, campo, extension):
        archivo = self.cleaned_data.get(campo)
        if archivo is None:
            return archivo
        if not archivo.name.lower().endswith(extension):
            raise forms.ValidationError(f"Debe ser un archivo {extension}.")
        if archivo.size > self.max_bytes:
            raise forms.ValidationError("El archivo supera el tamaño máximo permitido.")
        return archivo

    def clean_datos(self):
        return self._archivo("datos", ".xlsx")

    def clean_ficha(self):
        return self._archivo("ficha", ".xlsx")

    def clean_observaciones(self):
        return self._archivo("observaciones", ".csv")


class ImportarUbicacionesForm(forms.Form):
    archivo = forms.FileField(label="Planilla de direcciones y ubicación (.xlsx)")
    simular = forms.BooleanField(
        label="Solo simular (revisar sin guardar)", required=False, initial=True
    )

    def clean_archivo(self):
        from django.conf import settings

        archivo = self.cleaned_data["archivo"]
        if not archivo.name.lower().endswith(".xlsx"):
            raise forms.ValidationError("Debe ser un archivo .xlsx.")
        if archivo.size > settings.IMPORTACION_MAX_MB * 1024 * 1024:
            raise forms.ValidationError("El archivo supera el tamaño máximo permitido.")
        return archivo
