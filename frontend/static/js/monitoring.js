function monitorToast(message, kind) {
  var toast = document.getElementById('toast');
  if (!toast) return;
  toast.textContent = message;
  toast.className = 'toast show' + (kind ? ' toast-' + kind : '');
  clearTimeout(window.__monitorToast);
  window.__monitorToast = setTimeout(function () { toast.className = 'toast'; }, 3500);
}

function applyMonitoring(data) {
  var targets = {
    'tiles': data.tiles,
    'series-rows': data.series_rows,
    'versions': data.versions,
    'events': data.events,
    'stream-controls': data.stream_controls,
    'overall-status': data.status_pill,
    'scope-text': data.scope_text
  };
  Object.keys(targets).forEach(function (id) {
    var el = document.getElementById(id);
    if (el && targets[id] !== undefined) el.innerHTML = targets[id];
  });
  var updated = document.getElementById('monitor-updated');
  if (updated) updated.textContent = 'обновлено ' + new Date().toLocaleTimeString();
}

async function refreshMonitoring() {
  try {
    var response = await fetch('/monitoring/partials', {headers: {'Accept': 'application/json'}, cache: 'no-store'});
    if (response.status === 401) { window.location.href = '/login?next=/monitoring'; return; }
    if (!response.ok) throw new Error('HTTP ' + response.status);
    applyMonitoring(await response.json());
  } catch (err) {
    var updated = document.getElementById('monitor-updated');
    if (updated) updated.textContent = 'ошибка обновления: ' + err.message;
  }
}

function refreshMonitorChart() {
  var img = document.getElementById('monitor-chart');
  if (img) img.src = '/monitoring/chart.png?t=' + Date.now();
}

async function postAction(url, okMessage) {
  var response = await fetch(url, {method: 'POST', headers: {'Accept': 'application/json'}});
  var body = {};
  try { body = await response.json(); } catch (e) { body = {}; }
  if (!response.ok) {
    monitorToast(body.detail || ('Ошибка: HTTP ' + response.status), 'error');
    return;
  }
  monitorToast(okMessage(body), 'success');
  refreshMonitoring();
}

document.addEventListener('click', function (event) {
  var activate = event.target.closest('[data-activate]');
  if (activate) {
    var version = activate.getAttribute('data-activate');
    // Two-step confirmation without a blocking browser dialog.
    if (activate.getAttribute('data-armed') !== '1') {
      activate.setAttribute('data-armed', '1');
      activate.textContent = 'Подтвердить откат';
      setTimeout(function () {
        activate.removeAttribute('data-armed');
        activate.textContent = 'Сделать активной';
      }, 4000);
      return;
    }
    activate.disabled = true;
    postAction('/versions/' + encodeURIComponent(version) + '/activate', function (body) {
      return 'Активна ' + body.active + ' (' + body.series.length + ' детекторов)';
    });
    return;
  }
  var streamBtn = event.target.closest('[data-stream]');
  if (streamBtn) {
    var action = streamBtn.getAttribute('data-stream');
    streamBtn.disabled = true;
    postAction('/stream/' + action, function (body) {
      return body.paused ? 'Поток на паузе' : 'Поток продолжен';
    });
  }
});

document.addEventListener('DOMContentLoaded', function () {
  var updated = document.getElementById('monitor-updated');
  if (updated) updated.textContent = 'обновлено ' + new Date().toLocaleTimeString();
  setInterval(refreshMonitoring, 5000);
  setInterval(refreshMonitorChart, 15000);
});
