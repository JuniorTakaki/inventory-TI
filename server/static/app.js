// JavaScript mínimo, sem scripts inline (a Content-Security-Policy bloqueia inline).
document.addEventListener("DOMContentLoaded", () => {
  // Linha inteira da tabela clicável
  document.querySelectorAll("tr[data-href]").forEach((row) => {
    row.addEventListener("click", (event) => {
      if (event.target.closest("a")) return;
      window.location.href = row.dataset.href;
    });
  });

  // Filtro de status aplica ao trocar a opção
  document.querySelectorAll("select[data-autosubmit]").forEach((select) => {
    select.addEventListener("change", () => select.form.submit());
  });

  // Filtro da lista de softwares
  document.querySelectorAll("input[data-filter]").forEach((input) => {
    const items = document.querySelectorAll(`${input.dataset.filter} li`);
    input.addEventListener("input", () => {
      const term = input.value.trim().toLowerCase();
      items.forEach((item) => {
        item.hidden = term !== "" && !item.textContent.toLowerCase().includes(term);
      });
    });
  });
});

// Filtro do histórico por categoria
document.addEventListener("DOMContentLoaded", () => {
  const chips = document.querySelectorAll("[data-history-filter]");
  const events = document.querySelectorAll(".timeline.history li[data-category]");
  chips.forEach((chip) => {
    chip.addEventListener("click", () => {
      chips.forEach((other) => other.classList.toggle("active", other === chip));
      const category = chip.dataset.historyFilter;
      events.forEach((event) => {
        event.hidden = category !== "" && event.dataset.category !== category;
      });
    });
  });
});
