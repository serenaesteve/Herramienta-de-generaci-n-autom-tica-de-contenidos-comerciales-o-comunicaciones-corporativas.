// auto-close flash messages
document.querySelectorAll('.flash').forEach(f => {
  setTimeout(() => f.style.opacity = '0', 3000);
  setTimeout(() => f.remove(), 3400);
});
