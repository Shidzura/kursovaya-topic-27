/* Диаграммы отчёта о качестве данных (Chart.js, данные из JSON-блока страницы). */
(function () {
  "use strict";

  var node = document.getElementById("report-data");
  if (!node || typeof Chart === "undefined") return;

  var report = JSON.parse(node.textContent);
  var s = report.session;

  var statusCanvas = document.getElementById("statusChart");
  if (statusCanvas) {
    new Chart(statusCanvas, {
      type: "doughnut",
      data: {
        labels: ["Корректные", "С предупреждениями", "Ошибки", "Дубликаты"],
        datasets: [{
          data: [s.valid_rows, s.warning_rows, s.error_rows, s.duplicate_rows],
          backgroundColor: ["#16a34a", "#f59e0b", "#dc2626", "#7c3aed"],
          borderWidth: 2,
          borderColor: "#ffffff"
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: "62%",
        plugins: {
          legend: { position: "bottom", labels: { boxWidth: 12, padding: 14, font: { size: 12 } } },
          tooltip: {
            callbacks: {
              label: function (ctx) {
                var total = ctx.dataset.data.reduce(function (a, b) { return a + b; }, 0) || 1;
                var pct = Math.round(ctx.parsed * 1000 / total) / 10;
                return " " + ctx.label + ": " + ctx.parsed + " (" + pct + "%)";
              }
            }
          }
        }
      }
    });
  }

  var issuesCanvas = document.getElementById("issuesChart");
  if (issuesCanvas) {
    var issues = report.issues || [];
    if (!issues.length) {
      issuesCanvas.style.display = "none";
      var empty = document.getElementById("issuesEmpty");
      if (empty) empty.hidden = false;
    } else {
      var top = issues.slice(0, 8);
      new Chart(issuesCanvas, {
        type: "bar",
        data: {
          labels: top.map(function (i) { return i.code; }),
          datasets: [{
            label: "Количество строк",
            data: top.map(function (i) { return i.count; }),
            backgroundColor: top.map(function (i) {
              if (i.severity === "error") return "#dc2626";
              if (i.severity === "duplicate") return "#7c3aed";
              return "#f59e0b";
            }),
            borderRadius: 6,
            maxBarThickness: 34
          }]
        },
        options: {
          indexAxis: "y",
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { display: false },
            tooltip: {
              callbacks: {
                title: function (ctx) {
                  var item = top[ctx[0].dataIndex];
                  return item.code + " · " + item.field;
                },
                label: function (ctx) {
                  return " " + top[ctx.dataIndex].message + " — " + ctx.parsed.x;
                }
              }
            }
          },
          scales: {
            x: { beginAtZero: true, ticks: { precision: 0 }, grid: { color: "#eef2f7" } },
            y: { grid: { display: false }, ticks: { font: { size: 11 } } }
          }
        }
      });
    }
  }
})();
