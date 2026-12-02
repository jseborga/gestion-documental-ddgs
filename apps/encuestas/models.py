"""Encuesta por enlace para que cada instituto confirme o corrija sus datos.

El enlace lleva un token aleatorio que no se guarda: en la base solo queda su huella
SHA-256, de modo que una copia de la base no permite responder en nombre de nadie.
Las respuestas no cambian la ficha: quedan pendientes hasta que alguien de la unidad
las revise y aplique (servicio `aplicar_respuesta`).
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import Cargo, ModeloBase, Unidad
from apps.institutos.models import Instituto


class EnlaceEncuesta(ModeloBase):
    class Tipo(models.TextChoices):
        INSTITUTO = "instituto", "Un instituto responde sus datos"
        CARGA = "carga_institutos", "El personal carga datos de institutos"
        REGISTRO = "registro_personal", "Registro del personal para el sistema"

    tipo = models.CharField(max_length=20, choices=Tipo.choices, default=Tipo.INSTITUTO)
    nombre = models.CharField(max_length=120, blank=True, help_text="Para reconocer el enlace.")
    instituto = models.ForeignKey(
        Instituto,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="enlaces_encuesta",
    )
    max_envios = models.PositiveIntegerField(default=10)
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
        constraints = [
            # Solo el enlace de un instituto apunta a un instituto.
            models.CheckConstraint(
                condition=(models.Q(tipo="instituto") & models.Q(instituto__isnull=False))
                | (~models.Q(tipo="instituto") & models.Q(instituto__isnull=True)),
                name="enlace_instituto_segun_tipo",
            )
        ]

    def __str__(self) -> str:
        destino = self.instituto or self.nombre or self.get_tipo_display()
        return f"Enlace de {destino} (vence {self.vence_en:%d/%m/%Y})"

    @property
    def compartido(self) -> bool:
        return self.tipo != self.Tipo.INSTITUTO

    @property
    def vigente(self) -> bool:
        return (
            self.revocado_en is None
            and self.vence_en > timezone.now()
            and self.envios < self.max_envios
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


class SolicitudRegistro(models.Model):
    """Pedido de un funcionario para tener usuario en el sistema. No crea nada solo."""

    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente"
        APROBADA = "aprobada", "Aprobada"
        RECHAZADA = "rechazada", "Rechazada"

    class Origen(models.TextChoices):
        ENLACE = "enlace", "Formulario del sistema"
        GOOGLE = "google_forms", "Google Forms (importado)"

    origen = models.CharField(max_length=20, choices=Origen.choices, default=Origen.ENLACE)
    enlace = models.ForeignKey(
        EnlaceEncuesta,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="solicitudes_registro",
    )
    nombres = models.CharField(max_length=120)
    apellidos = models.CharField(max_length=120)
    correo = models.EmailField()
    celular = models.CharField(max_length=40, blank=True)
    unidad = models.ForeignKey(Unidad, null=True, blank=True, on_delete=models.PROTECT)
    cargo_solicitado = models.ForeignKey(
        Cargo, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cargo_texto = models.CharField(max_length=150, blank=True)
    rol_solicitado = models.CharField(max_length=20)
    firma_documentos = models.BooleanField(default=False)
    observaciones = models.TextField(blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDIENTE)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    nota_revision = models.TextField(blank=True)
    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    revisado_en = models.DateTimeField(null=True, blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "solicitud de registro"
        verbose_name_plural = "solicitudes de registro"
        ordering = ["-creado_en"]

    def __str__(self) -> str:
        return f"{self.nombres} {self.apellidos} ({self.get_estado_display()})"
