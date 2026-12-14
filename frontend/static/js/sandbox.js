(function () {
  var button = document.getElementById('run-sandbox');
  var status = document.getElementById('sandbox-run-status');
  var progress = document.getElementById('sandbox-progress');
  var errorBox = document.getElementById('sandbox-run-error');
  var timer = null;

  function setStatus(message) {
    if (status) status.textContent = message || '';
  }

  function setProgress(done, total) {
    if (!progress) return;
    if (!total) return;
    progress.hidden = false;
    progress.max = 100;
    progress.value = Math.max(0, Math.min(100, Math.round((done * 100) / total)));
  }

  function showError(message) {
    if (!errorBox) return;
    errorBox.hidden = !message;
    errorBox.textContent = message || '';
  }

  function handleAuth(response) {
    if (response.status === 401) {
      window.location.href = '/login?next=/sandbox';
      return true;
    }
    if (response.status === 403) {
      setStatus('Песочница доступна только администратору');
      if (button) button.disabled = true;
      return true;
    }
    return false;
  }

  function stopTimer() {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
  }

  async function poll() {
    stopTimer();
    try {
      var response = await fetch('/sandbox/status', {
        headers: {'Accept': 'application/json'},
        cache: 'no-store'
      });
      if (handleAuth(response)) return;
      if (!response.ok) throw new Error('HTTP ' + response.status);
      var body = await response.json();
      var state = body.state || {};
      setStatus(state.message || '');
      setProgress(state.progress_done || 0, state.progress_total || 0);
      if (state.error) showError(state.error);
      if (state.status === 'running') {
        if (button) button.disabled = true;
        timer = setTimeout(poll, 1000);
      } else if (state.status === 'done') {
        window.location.reload();
      } else if (state.status === 'error') {
        if (button) {
          button.disabled = false;
          button.textContent = 'Повторить тест';
        }
      }
    } catch (err) {
      setStatus('Не удалось получить статус: ' + err.message);
      timer = setTimeout(poll, 2000);
    }
  }

  async function startRun() {
    showError('');
    if (button) {
      button.disabled = true;
      button.textContent = 'Идёт тест…';
    }
    setStatus('Запуск песочницы…');
    try {
      var response = await fetch('/sandbox/run', {
        method: 'POST',
        headers: {'Accept': 'application/json'}
      });
      if (handleAuth(response)) return;
      if (response.status === 409) {
        poll();
        return;
      }
      if (!response.ok) {
        var body = {};
        try { body = await response.json(); } catch (e) { body = {}; }
        throw new Error(body.detail || ('HTTP ' + response.status));
      }
      await response.json();
      poll();
    } catch (err) {
      setStatus('Ошибка запуска');
      showError(err.message);
      if (button) {
        button.disabled = false;
        button.textContent = 'Запустить тест';
      }
    }
  }

  if (button) {
    button.addEventListener('click', startRun);
    if (button.disabled) poll();
  }
})();
