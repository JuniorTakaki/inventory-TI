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

// Atalhos de teclado (como no Linear): C abre um ticket novo, / foca a busca
document.addEventListener("keydown", (event) => {
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  const target = event.target;
  if (target.closest("input, textarea, select, [contenteditable]")) return;
  const key = event.key.toLowerCase();
  const link = document.querySelector(`[data-shortcut="${key}"]`);
  if (link) { event.preventDefault(); window.location.href = link.href; return; }
  const field = document.querySelector(`[data-shortcut-focus="${event.key}"]`);
  if (field) { event.preventDefault(); field.focus(); }
});

// Técnico no painel de propriedades: salva ao sair do campo, se mudou
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".properties input[name=technician]").forEach((input) => {
    const original = input.value;
    input.addEventListener("change", () => { if (input.value !== original) input.form.submit(); });
  });
});
