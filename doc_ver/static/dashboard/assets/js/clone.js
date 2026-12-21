document.querySelectorAll('[data-copy-clone]').forEach(button => {
  button.addEventListener('click', async () => {
    const control = button.closest('.clone-controls');
    const input = control.querySelector('input');
    const status = control.querySelector('[data-copy-status]');
    try {
      await navigator.clipboard.writeText(input.value);
      status.textContent = 'Repository URL copied.';
    } catch (_) {
      input.focus();
      input.select();
      status.textContent = 'Select and copy the repository URL.';
    }
  });
});
