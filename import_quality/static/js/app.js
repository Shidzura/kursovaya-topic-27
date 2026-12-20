/* Небольшие улучшения интерфейса: подтверждения, имя файла, drag&drop, автоскрытие сообщений. */
(function () {
  "use strict";

  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm(form.dataset.confirm)) {
        event.preventDefault();
      }
    });
  });

  var fileInput = document.getElementById("file");
  var fileLabel = document.getElementById("file-label");
  var drop = document.querySelector(".file-drop");

  function showName(input) {
    if (!fileLabel || !input || !input.files || !input.files.length) return;
    fileLabel.textContent = input.files[0].name + " (" + Math.max(1, Math.round(input.files[0].size / 1024)) + " КБ)";
  }

  if (fileInput) {
    fileInput.addEventListener("change", function () { showName(fileInput); });
  }
  if (drop && fileInput) {
    ["dragenter", "dragover"].forEach(function (name) {
      drop.addEventListener(name, function (e) { e.preventDefault(); drop.classList.add("dragover"); });
    });
    ["dragleave", "drop"].forEach(function (name) {
      drop.addEventListener(name, function (e) { e.preventDefault(); drop.classList.remove("dragover"); });
    });
    drop.addEventListener("drop", function (e) {
      if (e.dataTransfer && e.dataTransfer.files.length) {
        fileInput.files = e.dataTransfer.files;
        showName(fileInput);
      }
    });
  }

  window.setTimeout(function () {
    document.querySelectorAll(".flash").forEach(function (el) {
      el.style.transition = "opacity .5s";
      el.style.opacity = "0";
      window.setTimeout(function () { el.remove(); }, 550);
    });
  }, 7000);
})();
