function refreshChart() {
  var sel = document.getElementById('series');
  var img = document.getElementById('chart');
  var status = document.getElementById('chart-updated');
  if (!sel || !img) return;
  if (status) status.textContent = 'обновление...';
  img.onload = function () {
    if (status) status.textContent = 'обновлено ' + new Date().toLocaleTimeString();
  };
  img.onerror = function () {
    if (status) status.textContent = 'ошибка загрузки графика';
  };
  img.src = '/chart/' + encodeURIComponent(sel.value) + '.png?t=' + Date.now();
}
function applyDashboard(data) {
  var kpis = document.getElementById('kpis');
  var alerts = document.getElementById('alert-rows');
  var alertCount = document.getElementById('alert-count');
  var pagination = document.getElementById('pagination');
  if (kpis && data.kpis) kpis.innerHTML = data.kpis;
  if (alerts && data.alerts) alerts.innerHTML = data.alerts;
  if (alertCount && data.alert_count) alertCount.textContent = data.alert_count;
  if (pagination && data.pagination !== undefined) pagination.innerHTML = data.pagination;
  if (data.date_range || data.series_date_ranges) {
    var block = document.getElementById('report-block');
    var select = document.getElementById('report-series');
    var ranges = data.series_date_ranges || {};
    if (block && data.date_range) {
      block.setAttribute('data-date-min', data.date_range.date_min || '');
      block.setAttribute('data-date-max', data.date_range.date_max || '');
    }
    if (select) {
      Array.prototype.forEach.call(select.options, function (option) {
        var range = option.value === 'all' ? data.date_range : ranges[option.value];
        option.setAttribute('data-date-min', range && range.date_min ? range.date_min : '');
        option.setAttribute('data-date-max', range && range.date_max ? range.date_max : '');
      });
    }
    syncReportDateLimits();
  }
}
async function refreshDashboard(showErrors) {
  try {
    var response = await fetch('/dashboard/partials' + window.location.search, {
      headers: {'Accept': 'application/json'},
      cache: 'no-store'
    });
    if (response.status === 401) {
      window.location.href = '/login';
      return;
    }
    if (!response.ok) throw new Error('HTTP ' + response.status);
    applyDashboard(await response.json());
  } catch (err) {
    if (showErrors) {
      var result = document.getElementById('observe-result');
      if (result) result.textContent = 'Ошибка обновления: ' + err;
    }
  }
}
function alertsUrlFromForm(form) {
  var params = new URLSearchParams();
  ['status', 'alert_type', 'series'].forEach(function (name) {
    var field = form.elements[name];
    if (field && field.value && field.value !== 'all') params.set(name, field.value);
  });
  var query = params.toString();
  return withChartParam(query ? '/?' + query : '/');
}
function withChartParam(href) {
  var chartSeries = document.getElementById('series');
  if (!chartSeries || !chartSeries.value) return href;
  var url = new URL(href, window.location.origin);
  url.searchParams.set('chart_series', chartSeries.value);
  return url.pathname + url.search + url.hash;
}
function syncChartParam() {
  var chartSeries = document.getElementById('series');
  if (!chartSeries || !chartSeries.value) return;
  var url = new URL(window.location.href);
  url.searchParams.set('chart_series', chartSeries.value);
  history.replaceState({}, '', url.pathname + url.search + url.hash);
}
function partialsUrl(href) {
  var query = href.indexOf('?');
  return '/dashboard/partials' + (query >= 0 ? href.slice(query) : '');
}
function syncFiltersFromUrl() {
  var form = document.getElementById('alert-filters');
  if (!form) return;
  var params = new URLSearchParams(window.location.search);
  ['status', 'alert_type', 'series'].forEach(function (name) {
    var field = form.elements[name];
    if (field) field.value = params.get(name) || 'all';
  });
}
function syncChartFromUrl() {
  var series = new URLSearchParams(window.location.search).get('chart_series');
  var chartSeries = document.getElementById('series');
  if (!series || series === 'all' || !chartSeries) return;
  if (chartSeries.value !== series) {
    chartSeries.value = series;
    refreshChart();
  }
}
async function navigateAlerts(href, push) {
  var target = withChartParam(href);
  try {
    var response = await fetch(partialsUrl(target), {
      headers: {'Accept': 'application/json'},
      cache: 'no-store'
    });
    if (!response.ok) throw new Error('HTTP ' + response.status);
    applyDashboard(await response.json());
    if (push) history.pushState({}, '', target);
    syncFiltersFromUrl();
    syncChartFromUrl();
  } catch (err) {
    alert('Ошибка обновления: ' + err);
  }
}
function startLiveRefresh() {
  setInterval(function () {
    if (!document.hidden) refreshDashboard(false);
  }, 10000);
  setInterval(function () {
    if (!document.hidden) refreshChart();
  }, 30000);
}
function reportParams() {
  var params = new URLSearchParams();
  ['status', 'alert_type'].forEach(function (name) {
    var field = document.getElementById('filter-' + (name === 'alert_type' ? 'type' : name));
    if (field && field.value && field.value !== 'all') params.set(name, field.value);
  });
  var reportSeries = document.getElementById('report-series');
  if (reportSeries && reportSeries.value && reportSeries.value !== 'all') {
    params.set('series', reportSeries.value);
  }
  var from = document.getElementById('report-from');
  var to = document.getElementById('report-to');
  if (from && from.value) params.set('date_from', from.value);
  if (to && to.value) params.set('date_to', to.value);
  return params;
}
function syncReportLinks() {
  document.querySelectorAll('a[data-report-base]').forEach(function (link) {
    var query = reportParams().toString();
    var base = link.getAttribute('data-report-base');
    link.setAttribute('href', query ? base + '?' + query : base);
  });
}
var toastTimer;
function showToast(message, kind) {
  var toast = document.getElementById('toast');
  if (!toast) return;
  toast.textContent = message;
  toast.className = 'toast show' + (kind ? ' toast-' + kind : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(function () {
    toast.className = 'toast';
  }, 5000);
}
function reportFilename(url) {
  var path = url.split('?')[0];
  return path.substring(path.lastIndexOf('/') + 1) || 'report';
}
async function downloadReport(event) {
  event.preventDefault();
  var link = event.currentTarget;
  var url = link.getAttribute('href');
  link.setAttribute('aria-busy', 'true');
  try {
    var response = await fetch(url, {
      credentials: 'same-origin',
      cache: 'no-store'
    });
    if (!response.ok) {
      var message = 'Не удалось сформировать отчёт';
      try {
        var payload = await response.json();
        if (payload && payload.detail) message = payload.detail;
      } catch (err) {}
      showToast(message, 'error');
      return;
    }
    var blob = await response.blob();
    var disposition = response.headers.get('Content-Disposition') || '';
    var match = disposition.match(/filename="([^"]+)"/i);
    var filename = match ? match[1] : reportFilename(url);
    var objectUrl = URL.createObjectURL(blob);
    var anchor = document.createElement('a');
    anchor.href = objectUrl;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(objectUrl);
  } catch (err) {
    showToast('Ошибка при формировании отчёта', 'error');
  } finally {
    link.removeAttribute('aria-busy');
  }
}
function isoDate(value) {
  var month = String(value.getMonth() + 1).padStart(2, '0');
  var day = String(value.getDate()).padStart(2, '0');
  return value.getFullYear() + '-' + month + '-' + day;
}
function selectedReportRange() {
  var block = document.getElementById('report-block');
  var select = document.getElementById('report-series');
  var option = select && select.options[select.selectedIndex];
  var min = option && option.getAttribute('data-date-min');
  var max = option && option.getAttribute('data-date-max');
  return {
    min: min || (block && block.getAttribute('data-date-min')) || '',
    max: max || (block && block.getAttribute('data-date-max')) || ''
  };
}
function syncReportDateLimits() {
  var range = selectedReportRange();
  ['report-from', 'report-to'].forEach(function (id) {
    var field = document.getElementById(id);
    if (!field) return;
    if (range.min) field.min = range.min; else field.removeAttribute('min');
    if (range.max) field.max = range.max; else field.removeAttribute('max');
  });
}
function resetReportPeriod() {
  ['report-from', 'report-to'].forEach(function (id) {
    var field = document.getElementById(id);
    if (field) field.value = '';
  });
  syncReportDateLimits();
  syncReportLinks();
}
function setReportPreset(days) {
  var block = document.getElementById('report-block');
  var from = document.getElementById('report-from');
  var to = document.getElementById('report-to');
  if (!block || !from || !to) return;
  var max = selectedReportRange().max;
  if (!max) return;
  var end = new Date(max + 'T00:00:00');
  if (isNaN(end.getTime())) return;
  var start = new Date(end.getTime());
  start.setDate(end.getDate() - Math.max(0, days - 1));
  from.value = isoDate(start);
  to.value = isoDate(end);
  syncReportLinks();
}
document.addEventListener('DOMContentLoaded', function () {
  var sel = document.getElementById('series');
  var button = document.getElementById('refresh-chart');
  var filters = document.getElementById('alert-filters');
  if (sel) {
    sel.addEventListener('change', function () {
      refreshChart();
      syncChartParam();
    });
  }
  if (button) button.addEventListener('click', refreshChart);
  if (filters) {
    filters.addEventListener('submit', function (event) {
      event.preventDefault();
      navigateAlerts(alertsUrlFromForm(filters), true);
    });
  }
  ['report-from', 'report-to'].forEach(function (id) {
    var field = document.getElementById(id);
    if (field) field.addEventListener('change', syncReportLinks);
  });
  var reportSeries = document.getElementById('report-series');
  if (reportSeries) reportSeries.addEventListener('change', resetReportPeriod);
  syncReportDateLimits();
  document.querySelectorAll('[data-report-days]').forEach(function (button) {
    button.addEventListener('click', function () {
      setReportPreset(parseInt(button.getAttribute('data-report-days'), 10));
    });
  });
  var clearPeriod = document.querySelector('[data-report-clear]');
  if (clearPeriod) {
    clearPeriod.addEventListener('click', function () {
      var from = document.getElementById('report-from');
      var to = document.getElementById('report-to');
      if (from) from.value = '';
      if (to) to.value = '';
      syncReportLinks();
    });
  }
  syncReportLinks();
  document.querySelectorAll('a[data-report-base]').forEach(function (link) {
    link.addEventListener('click', downloadReport);
  });
  var filterReset = document.querySelector('.filter-reset');
  if (filterReset) {
    filterReset.addEventListener('click', function (event) {
      event.preventDefault();
      navigateAlerts(withChartParam(filterReset.getAttribute('href') || '/'), true);
    });
  }
  document.addEventListener('click', function (event) {
    var link = event.target && event.target.closest
      ? event.target.closest('#pagination a')
      : null;
    if (!link) return;
    event.preventDefault();
    navigateAlerts(link.getAttribute('href'), true);
  });
  window.addEventListener('popstate', function () {
    refreshDashboard(false);
    syncFiltersFromUrl();
    syncChartFromUrl();
  });
  startLiveRefresh();
});
async function createOperator(event) {
  event.preventDefault();
  var result = document.getElementById('user-result');
  var payload = {
    full_name: document.getElementById('user-full-name').value.trim(),
    login: document.getElementById('user-login').value.trim(),
    password: document.getElementById('user-password').value,
    contact: document.getElementById('user-contact').value.trim()
  };
  result.classList.remove('muted');
  if (!payload.full_name || !payload.login || !payload.password) {
    result.textContent = 'Заполните имя, логин и пароль.';
    return;
  }
  result.textContent = 'Создание оператора...';
  try {
    var response = await fetch('/users', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload)
    });
    var raw = await response.text();
    var data = null;
    try { data = JSON.parse(raw); } catch (parseErr) { data = null; }
    if (!response.ok) {
      var detail = data && data.detail
        ? (typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail))
        : raw;
      result.textContent = 'Ошибка ' + response.status + ': ' + detail;
      return;
    }
    result.textContent = 'Оператор ' + payload.login + ' создан. Обновляю страницу...';
    setTimeout(function () { window.location.reload(); }, 700);
  } catch (err) {
    result.textContent = 'Ошибка: ' + err;
  }
}
async function userRequest(url, options, okText) {
  try {
    var response = await fetch(url, options);
    if (!response.ok) {
      var raw = await response.text();
      var data = null;
      try { data = JSON.parse(raw); } catch (parseErr) { data = null; }
      var detail = data && data.detail ? data.detail : raw;
      alert('Ошибка ' + response.status + ': ' + detail);
      return;
    }
    showToast(okText, 'success');
    setTimeout(function () { window.location.reload(); }, 500);
  } catch (err) {
    alert('Ошибка: ' + err);
  }
}
async function userSetActive(id, active) {
  var action = active ? 'Активировать' : 'Деактивировать';
  if (!confirm(action + ' пользователя #' + id + '?')) return;
  await userRequest(
    '/users/' + id + '/active',
    {
      method: 'PATCH',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({is_active: active})
    },
    active ? 'Пользователь активирован' : 'Пользователь деактивирован'
  );
}
async function userDelete(id) {
  if (!confirm('Удалить пользователя #' + id + '? Действие необратимо.')) return;
  await userRequest(
    '/users/' + id,
    {method: 'DELETE'},
    'Пользователь удалён'
  );
}
async function sendPoint(event) {
  event.preventDefault();
  var result = document.getElementById('observe-result');
  var payload = {
    series: document.getElementById('observe-series').value,
    timestamp: document.getElementById('observe-ts').value,
    value: parseFloat(document.getElementById('observe-value').value)
  };
  result.textContent = 'Отправка...';
  try {
    var response = await fetch('/observe', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload)
    });
    var raw = await response.text();
    var data = null;
    try { data = JSON.parse(raw); } catch (parseErr) { data = null; }
    if (!response.ok) {
      var detail = data && data.detail ? data.detail : raw;
      result.textContent = 'Ошибка ' + response.status + ': ' + detail;
      result.classList.remove('muted');
      result.scrollIntoView({behavior: 'smooth', block: 'nearest'});
      return;
    }
    var summary = [
      'Действие: ' + data.action,
      'Причина: ' + data.reason,
      'Evidence: ' + Number(data.evidence).toFixed(3) +
        ', вероятность: ' + Number(data.probability).toFixed(3),
      data.alert_id
        ? 'Создан алерт #' + data.alert_id + ' — он появился в таблице ниже.'
        : (data.reason && data.reason.indexOf('активного эпизода') >= 0
            ? 'Новый алерт не создан: точка добавлена в активный эпизод ' +
              data.episode_key + '.'
            : 'Новый алерт не создан: ' + data.reason + '.')
    ].join('\\n');
    result.textContent = summary + '\\n\\n' + JSON.stringify(data, null, 2);
    result.classList.remove('muted');
    result.scrollIntoView({behavior: 'smooth', block: 'nearest'});
    var chartSeries = document.getElementById('series');
    if (chartSeries) chartSeries.value = payload.series;
    await refreshDashboard(false);
    refreshChart();
  } catch (err) {
    result.textContent = 'Ошибка: ' + err;
    result.classList.remove('muted');
    result.scrollIntoView({behavior: 'smooth', block: 'nearest'});
  }
}
async function alertRequest(url, payload) {
  try {
    var response = await fetch(url, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload || {})
    });
    if (!response.ok) {
      var text = await response.text();
      alert('Ошибка: ' + text);
      return;
    }
    await refreshDashboard(false);
  } catch (err) {
    alert('Ошибка: ' + err);
  }
}
function alertAck(id) {
  alertRequest('/alerts/' + id + '/ack', {});
}
function alertCheck(id, isReal) {
  var comment = prompt(isReal ? 'Комментарий к подтверждению' : 'Причина ложного срабатывания');
  if (comment === null) return;
  var diagnostics = '';
  if (isReal) {
    diagnostics = prompt('Диагностика и устранение (можно оставить пустым)') || '';
  }
  alertRequest('/alerts/' + id + '/check', {
    is_real_fault: isReal,
    comment: comment,
    diagnostics: diagnostics
  });
}
function alertClose(id) {
  var comment = prompt('Комментарий к закрытию');
  if (comment === null) return;
  alertRequest('/alerts/' + id + '/close', {comment: comment});
}
