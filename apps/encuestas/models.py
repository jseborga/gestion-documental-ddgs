"""Encuesta por enlace para que cada instituto confirme o corrija sus datos.

El enlace lleva un token aleatorio que no se guarda: en la base solo queda su huella
SHA-256, de modo que una copia de la base no permite responder en nombre de nadie.
Las respuestas no cambian la ficha: quedan pendientes hasta que alguien de la unidad
las revise y aplique (servicio `aplicar_respuesta`).
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import ModeloBase
from apps.institutos.models import Instituto


class EnlaceEncuesta(ModeloBase):
    instituto = models.ForeignKey(
        Instituto, on_delete=models.PROTECT, related_name="enlaces_encuesta"
    )
    huella = models.CharField(max_length=64, unique=True, help_text="SHA-256 del token.")
    vence_en = models.DateTimeField()
    revocado_en = models.DateTimeField(null=True, blank=True)
    envios = models.PositiveIntegerField(default=0)
    ultimo_envio_en = models.DateTimeField(null=True, blank=True)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        verbose_name = "enlace de encuesta"
        verbose_name_plural = "enlaces de encuesta"
        ordering = ["-creado_en"]

    def __str__(self) -> str:
        return f"Enlace de {self.instituto} (vence {self.vence_en:%d/%m/%Y})"

    @property
    def vigente(self) -> bool:
        return (
            self.revocado_en is None
            and self.vence_en > timezone.now()
            and self.envios < settings.ENCUESTA_MAX_ENVIOS
        )


class RespuestaEncuesta(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente de revisión"
        APLICADA = "aplicada", "Revisada y aplicada"
        DESCARTADA = "descartada", "Descartada"

    enlace = models.ForeignKey(EnlaceEncuesta, on_delete=models.PROTECT, related_name="respuestas")
    instituto = models.ForeignKey(
        Instituto, on_delete=models.PROTECT, related_name="respuestas_encuesta"
    )
    datos = models.JSONField(help_text="Respuestas sin datos personales.")
    contacto = models.JSONField(
        default=dict, blank=True, help_text="Dato personal del informante: solo para verificar."
    )
    lat = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    lon = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    metodo_ubicacion = models.CharField(max_length=20, blank=True)
    precision_m = models.PositiveIntegerField(null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDIENTE)
    partes_aplicadas = models.JSONField(default=list, blank=True)
    nota_revision = models.TextField(blank=True)
    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    revisado_en = models.DateTimeField(null=True, blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "respuesta de encuesta"
        verbose_name_plural = "respuestas de encuesta"
        ordering = ["-creado_en"]

    def __str__(self) -> str:
        return f"Respuesta #{self.pk} de {self.instituto}"
