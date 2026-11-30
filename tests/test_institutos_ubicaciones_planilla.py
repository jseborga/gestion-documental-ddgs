"""Importación de coordenadas desde la planilla de direcciones (datos sintéticos)."""

from decimal import Decimal

import openpyxl
import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import Client

from apps.auditoria.models import Bitacora
from apps.institutos import importador, services
from apps.institutos.models import Instituto, Precision

from .conftest import verificar_cliente
from .institutos_util import instituto, unidad_con_cargos, usuario_con_cargo

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "valor, esperado, decimales",
    [
        (-16475475, Decimal("-16.475475"), 6),
        (-165025, Decimal("-16.5025"), 4),
        (-681330, Decimal("-68.1330"), 3),
        (-175500, Decimal("-17.5500"), 2),
        (-6913189, Decimal("-69.13189"), 5),
        (-685881726, Decimal("-68.5881726"), 7),
        (-16.4955, Decimal("-16.4955"), 4),
        ("-16,4955", Decimal("-16.4955"), 4),
        (-165025.0, Decimal("-16.5025"), 4),
    ],
)
def test_coordenada_planilla(valor, esperado, decimales):
    assert importador.coordenada_planilla(valor) == (esperado, decimales)


@pytest.mark.parametrize("valor", [None, "", "  "])
def test_coordenada_vacia(valor):
    assert importador.coordenada_planilla(valor) is None


def test_coordenada_no_reconocida():
    with pytest.raises(ValueError):
        importador.coordenada_planilla("16°29'S")


def _planilla(ruta, filas):
    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.append(["DIRECCIONES Y UBICACIÓN (sintético)"])
    hoja.append(
        [
            "N",
            "UNIDAD ORGANIZACIONAL",
            "DIRECCION (UBICACIÓN)",
            "PROVINCIA",
            "DATOS GEOREFERENCIALES",
            None,
            "ESTADO DEL BIEN",
        ]
    )
    hoja.append([None, None, None, None, "LATITUD", "LONGITUD", None])
    for fila in filas:
        hoja.append(fila)
    libro.save(ruta)
    return ruta


@pytest.fixture
def base(tmp_path):
    unidad, cargos = unidad_con_cargos()
    alfa = instituto(unidad, 1, "Instituto Tecnológico Álfa")
    beta = instituto(unidad, 2, "Instituto Beta")
    gamma = instituto(unidad, 3, "Instituto Gamma")
    services.registrar_ubicacion(
        instituto=gamma, lat=Decimal("-16.5"), lon=Decimal("-68.1"), precision=Precision.GPS_SITIO
    )
    ruta = _planilla(
        tmp_path / "ubicaciones.xlsx",
        [
            [
                1,
                "Oficina central (no es instituto)",
                "Calle 1",
                "MURILLO",
                -165025,
                -681330,
                "Regular",
            ],
            [
                2,
                "INSTITUTO TECNOLOGICO  ALFA\n",
                "Av. 2",
                "MURILLO",
                -16475475,
                -68151511,
                "Por verificar",
            ],
            [3, "Instituto Beta", "", "AROMA", -175500, -679500, ""],
            [4, "Instituto Gamma", "", "MURILLO", -16400000, -68200000, ""],
            [5, "Instituto Delta", "", "MURILLO", None, -68200000, ""],
            [6, "Instituto Beta", "", "X", -165025, -16475475, ""],
        ],
    )
    return {"alfa": alfa, "beta": beta, "gamma": gamma, "ruta": ruta, "cargos": cargos}


def test_lectura_detecta_columnas_y_filas(base):
    lectura = importador.leer_ubicaciones(base["ruta"])
    assert [f.nombre for f in lectura.filas][:2] == [
        "Oficina central (no es instituto)",
        "INSTITUTO TECNOLOGICO ALFA",
    ]
    assert any("sin coordenadas" in texto for _, texto in lectura.observaciones)
    assert len(lectura.huella) == 64


def test_importar_empareja_sin_tildes_y_respeta_verificadas(base):
    lectura = importador.leer_ubicaciones(base["ruta"])
    lectura.filas = [f for f in lectura.filas if f.fila != 9]  # sin la fila de Beta invertida
    informe = services.importar_ubicaciones(lectura=lectura)
    alfa, beta, gamma = (Instituto.objects.get(pk=base[k].pk) for k in ("alfa", "beta", "gamma"))
    assert (alfa.lat, alfa.lon, alfa.precision) == (
        Decimal("-16.475475"),
        Decimal("-68.151511"),
        Precision.PLANILLA,
    )
    assert beta.precision == Precision.APROXIMADA  # solo 2 decimales
    assert gamma.precision == Precision.GPS_SITIO and gamma.lat == Decimal("-16.5")
    assert informe.registradas == 2 and informe.aproximadas == 1
    assert informe.conservadas_verificadas == 1
    textos = " ".join(t for _, t in informe.observaciones)
    assert "no coincide con ningún instituto" in textos
    assert Bitacora.objects.filter(accion="ubicaciones_importadas").exists()
    # Repetir no duplica.
    segundo = services.importar_ubicaciones(lectura=lectura)
    assert segundo.registradas == 0 and segundo.sin_cambio == 2


def test_importar_fuera_de_zona_queda_como_observacion(base):
    informe = services.importar_ubicaciones(lectura=importador.leer_ubicaciones(base["ruta"]))
    assert any("fuera de la zona" in t for _, t in informe.observaciones)


def test_simulacion_no_guarda(base):
    informe = services.importar_ubicaciones(
        lectura=importador.leer_ubicaciones(base["ruta"]), simular=True
    )
    assert informe.simulacion and informe.registradas == 2
    assert Instituto.objects.get(pk=base["alfa"].pk).lat is None
    assert not Bitacora.objects.filter(accion="ubicaciones_importadas").exists()


def test_planilla_sin_encabezados(tmp_path):
    ruta = tmp_path / "mala.xlsx"
    libro = openpyxl.Workbook()
    libro.active.append(["A", "B", "C"])
    libro.save(ruta)
    with pytest.raises(importador.ArchivoNoValido, match="LATITUD"):
        importador.leer_ubicaciones(ruta)


def test_comando(base, capsys):
    call_command("importar_ubicaciones", "--archivo", str(base["ruta"]), "--simular")
    assert "SIMULACIÓN" in capsys.readouterr().out


def test_web_solo_administrador(base, admin_client):
    tecnico = verificar_cliente(
        Client(), usuario_con_cargo("tec", "tecnico", base["cargos"]["tec"])
    )
    with base["ruta"].open("rb") as archivo:
        assert (
            tecnico.post(
                "/institutos/importar/ubicaciones/", {"archivo": archivo, "simular": "on"}
            ).status_code
            == 403
        )
    with base["ruta"].open("rb") as archivo:
        respuesta = admin_client.post(
            "/institutos/importar/ubicaciones/", {"archivo": archivo, "simular": "on"}
        )
    assert respuesta.status_code == 200 and "SIMULACIÓN" in respuesta.content.decode()
    with base["ruta"].open("rb") as archivo:
        admin_client.post("/institutos/importar/ubicaciones/", {"archivo": archivo})
    assert Instituto.objects.get(pk=base["alfa"].pk).precision == Precision.PLANILLA


def test_web_rechaza_no_xlsx(base, admin_client, tmp_path):
    falso = tmp_path / "x.xlsx"
    falso.write_bytes(b"no es zip")
    with falso.open("rb") as archivo:
        respuesta = admin_client.post("/institutos/importar/ubicaciones/", {"archivo": archivo})
    assert "no es un libro de Excel" in respuesta.content.decode()


def test_actualizar_datos_generales_solo_campos_permitidos(base):
    with pytest.raises(ValidationError):
        services.actualizar_datos_generales(instituto=base["alfa"], cambios={"nombre": "Otro"})
    with pytest.raises(ValidationError):
        services.actualizar_datos_generales(
            instituto=base["alfa"], cambios={"dependencia": "inventada"}
        )
    assert services.actualizar_datos_generales(
        instituto=base["alfa"], cambios={"direccion": "  ", "municipio": "Nuevo"}
    ) == ["municipio"]
