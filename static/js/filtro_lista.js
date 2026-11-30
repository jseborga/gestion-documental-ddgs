// Filtra la lista de institutos mientras se escribe (sin tildes ni mayúsculas).
(function () {
  "use strict";
  var campo = document.getElementById("filtro-institutos");
  var lista = document.getElementById("lista-institutos");
  if (!campo || !lista) { return; }
  function normal(t) { return t.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase(); }
  campo.addEventListener("input", function () {
    var q = normal(campo.value.trim());
    lista.querySelectorAll("li").forEach(function (li) {
      li.hidden = q !== "" && normal(li.textContent).indexOf(q) === -1;
    });
  });
})();
