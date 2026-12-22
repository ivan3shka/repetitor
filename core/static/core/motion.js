// До первой отрисовки: если движение разрешено, заголовок ждёт появления.
if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
  document.documentElement.classList.add("motion");
}
