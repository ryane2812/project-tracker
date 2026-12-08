'use strict';
document.getElementById('signin').addEventListener('submit', async (e) => {
  e.preventDefault();
  const problem = document.getElementById('problem');
  problem.textContent = '';
  try {
    const res = await fetch('/ui/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'tracker' },
      body: JSON.stringify({ password: document.getElementById('password').value }),
    });
    if (res.ok) { location.reload(); return; }
    problem.textContent = (await res.json()).message || 'Could not sign in';
  } catch (_) { problem.textContent = 'Tasker cannot be reached'; }
});
