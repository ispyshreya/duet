// Applies the saved theme before first paint so there is no flash. Kept as a file (not inline) so the
// page's Content-Security-Policy can forbid inline scripts.
try {
  var t = localStorage.getItem('duet.theme') || 'system'
  var dark = t === 'dark' || (t === 'system' && matchMedia('(prefers-color-scheme: dark)').matches)
  document.documentElement.classList.toggle('dark', dark)
} catch (e) {}
