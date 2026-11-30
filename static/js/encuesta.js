// Encuesta pública: botón de GPS y mapa para marcar la ubicación (sin dependencias externas).
(function () {
  "use strict";
  var campo = document.getElementById("id_coordenadas");
  var metodo = document.getElementById("id_metodo");
  var exactitud = document.getElementById("id_precision_m");
  var correcta = document.getElementById("id_ubicacion_correcta");
  var estado = document.getElementById("estado-gps");
  var boton = document.getElementById("boton-gps");
  if (!campo) { return; }
  var marcador = null;
  var mapa = null;

  function marcar(lat, lon, como, metros) {
    campo.value = lat.toFixed(6) + ", " + lon.toFixed(6);
    if (metodo) { metodo.value = como; }
    if (exactitud) { exactitud.value = metros ? String(Math.round(metros)) : ""; }
    if (correcta && correcta.value !== "si") { correcta.value = "corregida"; }
    if (mapa) {
      if (marcador) { marcador.setLatLng([lat, lon]); } else { marcador = L.marker([lat, lon]).addTo(mapa); }
      mapa.setView([lat, lon], Math.max(mapa.getZoom(), 16));
    }
  }

  var contenedor = document.getElementById("mapa-encuesta");
  if (contenedor && typeof L !== "undefined" && contenedor.dataset.teselas) {
    var lat = parseFloat(contenedor.dataset.lat);
    var lon = parseFloat(contenedor.dataset.lon);
    var tiene = !isNaN(lat) && !isNaN(lon);
    mapa = L.map(contenedor).setView(tiene ? [lat, lon] : [-16.5, -68.15], tiene ? 15 : 7);
    L.tileLayer(contenedor.dataset.teselas, {
      maxZoom: 19, attribution: contenedor.dataset.atribucion || ""
    }).addTo(mapa);
    if (tiene) { marcador = L.marker([lat, lon]).addTo(mapa); }
    mapa.on("click", function (evento) {
      marcar(evento.latlng.lat, evento.latlng.lng, "mapa", null);
      if (correcta) { correcta.value = "corregida"; }
    });
  }

  if (boton && navigator.geolocation && window.isSecureContext) {
    boton.hidden = false;
    boton.addEventListener("click", function () {
      estado.textContent = "Buscando su ubicación… acepte el permiso si el navegador lo pide.";
      navigator.geolocation.getCurrentPosition(
        function (pos) {
          var metros = pos.coords.accuracy;
          marcar(pos.coords.latitude, pos.coords.longitude, "gps", metros);
          if (correcta) { correcta.value = "corregida"; }
          estado.textContent = "Ubicación tomada (exactitud aproximada: " + Math.round(metros) +
            " m)." + (metros > 100 ? " Es poco exacta: si puede, salga al aire libre y repita." : "");
        },
        function () {
          estado.textContent = "No se pudo obtener la ubicación. Puede tocar el mapa o pegar un enlace de Google Maps.";
        },
        { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 }
      );
    });
  }

  if (campo && metodo) {
    campo.addEventListener("input", function () { metodo.value = "escrito"; if (exactitud) { exactitud.value = ""; } });
  }
})();
