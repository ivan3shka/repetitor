// Мелкие удобства кабинета. Без JS всё работает, просто на шаг длиннее.

(function () {
  "use strict";

  // Пояс при первом входе: строку <meta> рисует cabinet/base.html.
  var detect = document.querySelector('meta[name="detect-timezone"]');
  var zone = detect && Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (zone) {
    fetch(detect.content, {
      method: "POST",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
        "X-CSRFToken": detect.dataset.csrf,
      },
      body: "timezone=" + encodeURIComponent(zone),
    });
  }

  // Профиль. Города над полем: нажатие подставляет пояс в поле поиска.
  var input = document.getElementById("id_timezone");
  document.querySelectorAll("[data-timezone]").forEach(function (button) {
    button.addEventListener("click", function () {
      if (input) { input.value = button.dataset.timezone; }
    });
  });

  // Профиль. Копирование кода: clipboard есть не везде (нужен https), поэтому
  // при отказе выделяем текст — скопировать вручную всё равно можно.
  var code = document.getElementById("link-code");
  var hint = document.getElementById("link-code-hint");
  if (code) {
    code.addEventListener("click", function () {
      if (navigator.clipboard) {
        navigator.clipboard.writeText(code.dataset.code).then(function () {
          if (hint) { hint.textContent = hint.dataset.copied; }
        }, select);
      } else {
        select();
      }
    });
  }
  function select() {
    var range = document.createRange();
    range.selectNodeContents(code);
    var selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }

  // Перенос урока. Панель показывает CSS, а здесь только подписываем в ней
  // выбранное время: с выключенным JS запрос всё равно уйдёт.
  var when = document.getElementById("confirm-when");
  if (when) {
    document.querySelectorAll('input[name="slot"]').forEach(function (radio) {
      radio.addEventListener("change", function () {
        when.textContent = radio.dataset.when || "";
      });
    });
  }
})();
