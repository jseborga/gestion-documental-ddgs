"""Registra coordenadas desde la planilla de direcciones y ubicación. Primero con --simular."""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.institutos import importador, services


class Command(BaseCommand):
    help = "Importa coordenadas (planilla 'Direcciones y ubicación') emparejando por nombre."

    def add_arguments(self, parser):
        parser.add_argument("--archivo", type=Path, required=True, help="Planilla (.xlsx)")
        parser.add_argument("--simular", action="store_true", help="Leer y validar sin guardar")

    def handle(self, *args, **o):
        try:
            lectura = importador.leer_ubicaciones(o["archivo"])
        except importador.ArchivoNoValido as error:
            raise CommandError(str(error)) from error
        informe = services.importar_ubicaciones(lectura=lectura, simular=o["simular"])
        self.stdout.write(self.style.SUCCESS(informe.resumen()))
        for fila, texto in informe.observaciones:
            self.stdout.write(f"  [fila {fila}] {texto}")
