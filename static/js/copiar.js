// Copia al portapapeles el texto del elemento indicado en data-objetivo.
(function () {
  "use strict";
  document.querySelectorAll("button.copiar").forEach(function (boton) {
    boton.addEventListener("click", function () {
      var origen = document.getElementById(boton.dataset.objetivo);
      if (!origen || !navigator.clipboard) { return; }
      navigator.clipboard.writeText(origen.textContent.trim()).then(function () {
        boton.textContent = "Copiado";
      });
    });
  });
})();
