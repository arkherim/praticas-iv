
    const $ = (selector) => document.querySelector(selector);
    const monthNames = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez'];
    const pageSize = 10;
    const pages = { home: 1, costs: 1, production: 1 };
    let properties = [];
    let currentUser = null;
    let adminUsers = [];
    let adminProperties = [];
    let selectedProperty = null;
    let monthlyData = [];
    let pendingUploadId = null;

    async function authRequest(endpoint, body) {
      const response = await fetch(endpoint, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin', body: JSON.stringify(body)
      });
      const result = response.status === 204 ? {} : await response.json();
      if (!response.ok) throw new Error(result.detail || 'Nao foi possivel autenticar.');
      return result;
    }

    function showAuthForm(register) {
      $('#login-form').classList.toggle('hidden', register);
      $('#register-form').classList.toggle('hidden', !register);
      $('#auth-switch').classList.toggle('hidden', register);
      $('#auth-title').textContent = register ? 'Crie sua conta' : 'Bem-vindo ao LACTOVISÃO';
      $('#login-message').textContent = '';
    }

    async function startDashboard() {
      currentUser = await api('/api/auth/me');
      $('#account-name').textContent = currentUser.name;
      $('#account-email').textContent = currentUser.email;
      $('#admin-identity').textContent = `Conectado como ${currentUser.name} · ${currentUser.email}`;
      $('#account-button').textContent = (currentUser.name.trim().match(/[\p{L}\p{N}]/u)?.[0] || 'U').toLocaleUpperCase('pt-BR');
      $('#account-button').setAttribute('aria-label', `Minha conta: ${currentUser.name}`);
      $('#auth-gate').classList.add('hidden');
      $('#app').classList.add('hidden');
      $('#property-gate').classList.add('hidden');
      await loadProperties(true);
      if (location.pathname === '/admin') {
        $('#property-gate').classList.add('hidden');
        $('#app').classList.remove('hidden');
        showView('admin');
        await loadAdminPage();
      }
    }

    $('#show-register').addEventListener('click', () => showAuthForm(true));
    $('#show-login').addEventListener('click', () => showAuthForm(false));
    $('#login-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const values = Object.fromEntries(new FormData(event.currentTarget));
      try {
        await authRequest('/api/auth/login', values);
        await startDashboard();
      } catch (error) { setMessage($('#login-message'), error.message, true); }
    });
    $('#register-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const values = Object.fromEntries(new FormData(event.currentTarget));
      try {
        await authRequest('/api/auth/register', values);
        await startDashboard();
      } catch (error) { setMessage($('#login-message'), error.message, true); }
    });

    function currency(value) {
      if (value == null) return '—';
      return Number(value).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
    }

    function number(value, digits = 0) {
      if (value == null) return '—';
      return Number(value).toLocaleString('pt-BR', {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits
      });
    }

    const chartColors = ['#2f6b3f', '#2563eb', '#e08a24'];
    const svgNode = (name, attrs = {}, parent) => {
      const node = document.createElementNS('http://www.w3.org/2000/svg', name);
      for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
      if (parent) parent.append(node);
      return node;
    };

    function chartFrame(target, label, width = 480, height = 220) {
      const host = $(target);
      host.replaceChildren();
      const svg = svgNode('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': label });
      host.append(svg);
      return { svg, width, height, left: 48, right: width - 14, top: 12, bottom: height - 32 };
    }

    function chartAxes(frame, values, labels, format = (value) => number(value)) {
      const { svg, left, right, top, bottom } = frame;
      const max = Math.max(...values.filter(Number.isFinite), 0);
      const min = Math.min(...values.filter(Number.isFinite), 0);
      const range = max - min || 1;
      for (let i = 0; i <= 4; i++) {
        const y = top + (bottom - top) * i / 4;
        svgNode('line', { x1: left, x2: right, y1: y, y2: y, stroke: 'var(--border)', 'stroke-width': 1 }, svg);
        const text = svgNode('text', { x: left - 7, y: y + 4, 'text-anchor': 'end' }, svg);
        text.textContent = format(max - range * i / 4);
      }
      const indices = [...new Set([0, Math.floor((labels.length - 1) / 2), labels.length - 1])];
      for (const index of indices) {
        if (index < 0) continue;
        const x = labels.length < 2 ? (left + right) / 2 : left + (right - left) * index / (labels.length - 1);
        const text = svgNode('text', { x, y: bottom + 20, 'text-anchor': 'middle' }, svg);
        text.textContent = labels[index];
      }
      return { min, max, range };
    }

    function renderLineChart(target, series, labels, format) {
      const card = $(target).closest('.chart-card');
      const validIndices = labels.map((_, index) => index).filter((index) =>
        series.some((item) => Number.isFinite(item.values[index]))
      );
      if (!validIndices.length) {
        card?.classList.add('hidden');
        $(target).textContent = 'Sem dados suficientes para exibir este grafico.';
        return;
      }
      card?.classList.remove('hidden');
      const firstIndex = validIndices[0];
      const lastIndex = validIndices[validIndices.length - 1];
      const visibleLabels = labels.slice(firstIndex, lastIndex + 1);
      const visibleSeries = series.map((item) => ({
        ...item,
        values: item.values.slice(firstIndex, lastIndex + 1)
      }));
      const frame = chartFrame(target, 'Serie temporal mensal');
      const all = visibleSeries.flatMap((item) => item.values.filter(Number.isFinite));
      const scale = chartAxes(frame, all, visibleLabels, format);
      const xAt = (i) => visibleLabels.length < 2 ? (frame.left + frame.right) / 2 : frame.left + (frame.right - frame.left) * i / (visibleLabels.length - 1);
      const yAt = (v) => frame.bottom - (v - scale.min) / scale.range * (frame.bottom - frame.top);
      visibleSeries.forEach((item, seriesIndex) => {
        let segment = [];
        const drawSegment = () => {
          if (segment.length > 1) svgNode('polyline', { points: segment.join(' '), fill: 'none', stroke: item.color || chartColors[seriesIndex % chartColors.length], 'stroke-width': 2.5, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }, frame.svg);
          segment = [];
        };
        item.values.forEach((value, i) => {
          if (!Number.isFinite(value)) {
            drawSegment();
            return;
          }
          segment.push(`${xAt(i)},${yAt(value)}`);
          svgNode('circle', { cx: xAt(i), cy: yAt(value), r: 3.5, fill: item.color || chartColors[seriesIndex % chartColors.length] }, frame.svg);
        });
        drawSegment();
      });
      return series;
    }

    function renderAnalytics(records, cepeaSc = []) {
      const monthly = records.map((record) => ({ ...record, label: periodLabel(record.year, record.month) }));
      const complete = monthly.filter((record) =>
        record.has_production || record.has_prediction || record.has_price
        || record.has_cost || record.has_cost_prediction
      );
      const labels = complete.map((record) => record.label);
      const volumeSeries = [
        {
          name: 'Oficial',
          values: complete.map((record) => record.has_production ? record.volume_litros : null)
        },
        {
          name: 'Previsao',
          values: complete.map((record) => record.has_prediction ? record.volume_litros : null)
        }
      ];
      renderLineChart('#chart-volume', volumeSeries, labels, (v) => number(v, 0));
      const volumeLegend = $('#chart-volume-legend');
      volumeLegend.replaceChildren();
      volumeSeries.forEach((item, i) => {
        const entry = document.createElement('span'); entry.className = 'legend-item';
        const dot = document.createElement('i'); dot.className = 'legend-dot'; dot.style.background = chartColors[i];
        entry.append(dot, document.createTextNode(item.name)); volumeLegend.append(entry);
      });
      const priceSeries = [
        { name: 'Propriedade', values: complete.map((r) => r.preco_litro_propriedade) },
        { name: 'CEPEA Brasil', values: complete.map((r) => r.preco_cepea_brasil) },
        { name: 'CEPEA estado', values: complete.map((r) => r.preco_cepea_estado) }
      ];
      renderLineChart('#chart-prices', priceSeries, labels, (v) => `R$ ${number(v, 2)}`);
      const legend = $('#chart-prices-legend');
      legend.replaceChildren();
      priceSeries.forEach((item, i) => {
        const entry = document.createElement('span'); entry.className = 'legend-item';
        const dot = document.createElement('i'); dot.className = 'legend-dot'; dot.style.background = chartColors[i];
        entry.append(dot, document.createTextNode(item.name)); legend.append(entry);
      });

      const cepeaByMonth = new Map(cepeaSc.map((record) => [
        `${record.year}-${String(record.month).padStart(2, '0')}`,
        record
      ]));
      const scSeries = [
        {
          name: 'Oficial',
          values: complete.map((record) => {
            const cepea = cepeaByMonth.get(`${record.year}-${String(record.month).padStart(2, '0')}`);
            return cepea && !cepea.prediction ? cepea.price : null;
          })
        },
        {
          name: 'Previsao',
          values: complete.map((record) => {
            const cepea = cepeaByMonth.get(`${record.year}-${String(record.month).padStart(2, '0')}`);
            return cepea?.prediction ? cepea.price : null;
          })
        }
      ];
      renderLineChart('#chart-cepea-sc', scSeries, labels, (v) => `R$ ${number(v, 2)}`);
      const scLegend = $('#chart-cepea-sc-legend');
      scLegend.replaceChildren();
      scSeries.forEach((item, i) => {
        const entry = document.createElement('span'); entry.className = 'legend-item';
        const dot = document.createElement('i'); dot.className = 'legend-dot'; dot.style.background = chartColors[i];
        entry.append(dot, document.createTextNode(item.name)); scLegend.append(entry);
      });

      const costSeries = [
        {
          name: 'Oficial',
          values: complete.map((record) => record.has_cost ? record.custo_total : null)
        },
        {
          name: 'Previsao',
          values: complete.map((record) => record.has_cost_prediction ? record.custo_total : null)
        }
      ];
      renderLineChart('#chart-cost-total', costSeries, labels, (v) => currency(v));
      const costLegend = $('#chart-cost-total-legend');
      costLegend.replaceChildren();
      costSeries.forEach((item, i) => {
        const entry = document.createElement('span'); entry.className = 'legend-item';
        const dot = document.createElement('i'); dot.className = 'legend-dot'; dot.style.background = chartColors[i];
        entry.append(dot, document.createTextNode(item.name)); costLegend.append(entry);
      });

      const lastPaidPrice = monthly.slice().reverse().find((record) =>
        record.has_price && Number.isFinite(record.preco_litro_propriedade)
      )?.preco_litro_propriedade;
      const historicalMargin = complete.map((record) => {
        if (!record.has_cost || !record.has_price || !Number.isFinite(record.valor_total_pago)) return null;
        const totalCosts = record.custo_total ?? costValues(record).reduce((sum, value) => sum + (value || 0), 0);
        return record.valor_total_pago - totalCosts;
      });
      const estimatedMargin = complete.map((record) => (
        record.has_prediction && record.has_cost_prediction && Number.isFinite(lastPaidPrice)
          ? record.volume_litros * lastPaidPrice - record.custo_total
          : null
      ));
      const lastHistoricalMargin = historicalMargin.reduce(
        (last, value, index) => value != null ? index : last,
        -1
      );
      if (estimatedMargin.some(Number.isFinite) && lastHistoricalMargin >= 0) {
        estimatedMargin[lastHistoricalMargin] = historicalMargin[lastHistoricalMargin];
      }
      const marginSeries = [
        { name: 'Historico oficial', values: historicalMargin },
        { name: 'Estimativa', values: estimatedMargin, color: chartColors[1] }
      ];
      renderLineChart('#chart-margin', marginSeries, labels, (v) => currency(v));
      const marginLegend = $('#chart-margin-legend');
      marginLegend.replaceChildren();
      marginSeries.forEach((item, i) => {
        const entry = document.createElement('span'); entry.className = 'legend-item';
        const dot = document.createElement('i'); dot.className = 'legend-dot';
        dot.style.background = item.color || chartColors[i];
        entry.append(dot, document.createTextNode(item.name)); marginLegend.append(entry);
      });

      const scatter = chartFrame('#chart-scatter', 'Vacas em lactacao versus litros produzidos');
      const points = monthly.filter((r) => r.has_production && Number.isFinite(r.lactating_cows) && Number.isFinite(r.volume_litros));
      const scatterCard = $('#chart-scatter').closest('.chart-card');
      if (!points.length) { scatterCard.classList.add('hidden'); scatter.svg.remove(); }
      else {
        scatterCard.classList.remove('hidden');
        const minX = Math.min(...points.map((r) => r.lactating_cows));
        const maxX = Math.max(...points.map((r) => r.lactating_cows));
        const minY = Math.min(...points.map((r) => r.volume_litros));
        const maxY = Math.max(...points.map((r) => r.volume_litros));
        const rangeX = maxX - minX || 1;
        const rangeY = maxY - minY || 1;
        const maxPaid = Math.max(...points.map((r) => r.valor_total_pago || 0), 1);
        [0, .25, .5, .75, 1].forEach((fraction) => {
          const x = scatter.left + (scatter.right - scatter.left) * fraction;
          const y = scatter.bottom - (scatter.bottom - scatter.top) * fraction;
          svgNode('line', { x1: scatter.left, x2: scatter.right, y1: y, y2: y, stroke: 'var(--border)' }, scatter.svg);
          const xt = svgNode('text', { x, y: scatter.bottom + 20, 'text-anchor': 'middle' }, scatter.svg); xt.textContent = number(minX + rangeX * fraction);
          const yt = svgNode('text', { x: scatter.left - 7, y: y + 4, 'text-anchor': 'end' }, scatter.svg); yt.textContent = number(minY + rangeY * (1 - fraction));
        });
        points.forEach((r) => svgNode('circle', { cx: scatter.left + (r.lactating_cows - minX) / rangeX * (scatter.right - scatter.left), cy: scatter.bottom - (r.volume_litros - minY) / rangeY * (scatter.bottom - scatter.top), r: 5 + Math.sqrt((r.valor_total_pago || 0) / maxPaid) * 10, fill: chartColors[0], 'fill-opacity': .65, stroke: '#fff', 'stroke-width': 1.5 }, scatter.svg));
      }

      const variables = [
        { key: 'lactating_cows', label: 'Vacas' }, { key: 'volume_litros', label: 'Litros' },
        { key: 'preco_litro_propriedade', label: 'Preco/L' }, { key: 'valor_total_pago', label: 'Pagamento' },
        { key: 'preco_cepea_estado', label: 'CEPEA estado' }
      ];
      const activeVariables = variables.filter((variable) => {
        const values = monthly
          .filter((record) => variable.key !== 'volume_litros' || record.has_production)
          .map((record) => record[variable.key])
          .filter(Number.isFinite);
        return values.length >= 2 && values.some((value) => value !== values[0]);
      });
      const corrHost = $('#chart-correlation'); corrHost.replaceChildren();
      const corrCard = corrHost.closest('.chart-card');
      if (activeVariables.length < 2) {
        corrCard.classList.add('hidden');
        return;
      }
      corrCard.classList.remove('hidden');
      const size = 50, pad = 100, corrSvg = svgNode('svg', { viewBox: `0 0 ${pad + size * activeVariables.length} ${pad + size * activeVariables.length}`, role: 'img', 'aria-label': 'Matriz de correlacao das variaveis com dados disponiveis' }); corrHost.append(corrSvg);
      const correlation = (a, b) => {
        const usesProduction = a === 'volume_litros' || b === 'volume_litros';
        const pairs = monthly
          .filter((record) => !usesProduction || record.has_production)
          .map((r) => [r[a], r[b]])
          .filter(([x, y]) => Number.isFinite(x) && Number.isFinite(y));
        if (pairs.length < 2) return null;
        const mx = pairs.reduce((s, p) => s + p[0], 0) / pairs.length, my = pairs.reduce((s, p) => s + p[1], 0) / pairs.length;
        const cov = pairs.reduce((s, p) => s + (p[0] - mx) * (p[1] - my), 0);
        const dx = Math.sqrt(pairs.reduce((s, p) => s + (p[0] - mx) ** 2, 0)), dy = Math.sqrt(pairs.reduce((s, p) => s + (p[1] - my) ** 2, 0));
        return dx && dy ? cov / dx / dy : null;
      };
      activeVariables.forEach((variable, i) => {
        const label = svgNode('text', { x: pad - 8, y: pad + i * size + size / 2 + 4, 'text-anchor': 'end' }, corrSvg); label.textContent = variable.label;
        activeVariables.forEach((other, j) => {
          const value = correlation(variable.key, other.key);
          const color = value == null ? '#dfe3d9' : value >= 0 ? `rgba(47,107,63,${.15 + Math.abs(value) * .85})` : `rgba(179,64,47,${.15 + Math.abs(value) * .85})`;
          svgNode('rect', { x: pad + j * size, y: pad + i * size, width: size - 2, height: size - 2, rx: 4, fill: color }, corrSvg);
          const text = svgNode('text', { x: pad + j * size + size / 2, y: pad + i * size + size / 2 + 4, 'text-anchor': 'middle', fill: value != null && Math.abs(value) > .58 ? '#fff' : 'var(--text)' }, corrSvg); text.textContent = value == null ? '—' : value.toFixed(2);
        });
      });
      activeVariables.forEach((variable, j) => { const text = svgNode('text', { x: pad + j * size + size / 2, y: pad - 8, 'text-anchor': 'middle' }, corrSvg); text.textContent = variable.label === 'CEPEA estado' ? 'CEPEA' : variable.label; });
    }

    function periodLabel(year, month) {
      return `${monthNames[month - 1]}/${year}`;
    }

    function setMessage(element, message, isError = false) {
      element.textContent = message;
      element.classList.toggle('error', isError);
    }

    function apiError(body, status) {
      const detail = body && typeof body === 'object' ? body.detail : null;
      const validationMessage = Array.isArray(detail)
        ? detail.map((item) => {
          const location = Array.isArray(item.loc) ? item.loc.slice(1).join('.') : '';
          return `${location ? `${location}: ` : ''}${item.msg || 'valor invalido'}`;
        }).join(' ')
        : null;
      const error = new Error(
        typeof detail === 'string'
          ? detail
          : detail && typeof detail.message === 'string'
            ? detail.message
            : (validationMessage || `Falha na requisicao (${status}).`)
      );
      if (detail && typeof detail === 'object') error.uploadId = detail.upload_id;
      error.status = status;
      return error;
    }

    async function api(url, options = {}) {
      const headers = { ...options.headers };
      if (!(options.body instanceof FormData) && !headers['Content-Type']) {
        headers['Content-Type'] = 'application/json';
      }
      const response = await fetch(url, {
        ...options,
        headers
      });
      const contentType = response.headers.get('content-type') || '';
      const body = contentType.includes('application/json')
        ? await response.json()
        : await response.text();
      if (!response.ok) throw apiError(body, response.status);
      return body;
    }

    function uploadRequest(url, formData) {
      return new Promise((resolve, reject) => {
        const request = new XMLHttpRequest();
        request.open('POST', url);
        request.upload.addEventListener('progress', (event) => {
          if (!event.lengthComputable) return;
          const transferPercent = Math.round((event.loaded / event.total) * 25);
          const transferPercentText = Math.round((event.loaded / event.total) * 100);
          setUploadProgress(transferPercent, `Enviando arquivos (${transferPercentText}%).`);
        });
        request.addEventListener('load', () => {
          let body;
          try {
            body = JSON.parse(request.responseText);
          } catch {
            body = request.responseText;
          }
          if (request.status >= 200 && request.status < 300) {
            resolve(body);
          } else {
            reject(apiError(body, request.status));
          }
        });
        request.addEventListener('error', () => {
          reject(new Error('Falha de conexao ao enviar os arquivos.'));
        });
        request.send(formData);
      });
    }

    function setUploadProgress(value, message) {
      const progress = $('#upload-progress');
      const nextValue = Math.max(progress.value, Math.min(100, Math.round(value)));
      progress.value = nextValue;
      $('#upload-progress-label').textContent = `${nextValue}% - ${message}`;
    }

    function appendUploadLog(message) {
      const item = document.createElement('li');
      const time = new Date().toLocaleTimeString('pt-BR');
      item.textContent = `${time} - ${message}`;
      $('#upload-logs').append(item);
      $('#upload-logs').scrollTop = $('#upload-logs').scrollHeight;
    }

    function resetUploadProgress(message) {
      $('#upload-progress-panel').classList.remove('hidden');
      $('#upload-logs').replaceChildren();
      $('#upload-progress').value = 0;
      $('#upload-progress-label').textContent = '0%';
      if (message) appendUploadLog(message);
    }

    function clearUploadState() {
      $('#upload-form').reset();
      $('#upload-progress-panel').classList.add('hidden');
      $('#upload-logs').replaceChildren();
      $('#upload-progress').value = 0;
      $('#upload-progress-label').textContent = '0%';
      $('#upload-retry').classList.add('hidden');
      $('#upload-retry').disabled = false;
      pendingUploadId = null;
    }

    async function monitorUpload(uploadId) {
      let logCount = 0;
      while (true) {
        const job = await api(
          `/api/properties/${selectedProperty.id}/uploads/${uploadId}`
        );
        for (const message of job.logs.slice(logCount)) appendUploadLog(message);
        logCount = job.logs.length;
        setUploadProgress(job.progress, job.message);
        if (job.status === 'succeeded') return job;
        if (job.status === 'failed') {
          const error = new Error(job.message);
          error.uploadId = uploadId;
          throw error;
        }
        await new Promise((resolve) => setTimeout(resolve, 500));
      }
    }

    function setupDateSelectors() {
      const currentYear = new Date().getFullYear();
      const currentMonth = new Date().getMonth() + 1;
      for (const prefix of ['cost', 'production']) {
        const year = $(`#${prefix}-year`);
        for (let value = 2000; value <= 2100; value += 1) {
          const isCurrentYear = value === currentYear;
          year.add(new Option(String(value), String(value), isCurrentYear, isCurrentYear));
        }

        const month = $(`#${prefix}-month`);
        monthNames.forEach((name, index) => {
          const isCurrentMonth = index + 1 === currentMonth;
          month.add(new Option(name, String(index + 1), isCurrentMonth, isCurrentMonth));
        });
      }
    }

    function pageRows(kind, records, containerId) {
      const pageCount = Math.max(1, Math.ceil(records.length / pageSize));
      pages[kind] = Math.min(pages[kind], pageCount);
      const container = $(`#${containerId}`);
      container.replaceChildren();
      container.classList.toggle('hidden', records.length <= pageSize);
      if (records.length <= pageSize) return records;

      const previous = document.createElement('button');
      previous.type = 'button';
      previous.className = 'btn secondary';
      previous.textContent = 'Anterior';
      previous.disabled = pages[kind] === 1;
      previous.dataset.pageTarget = kind;
      previous.dataset.pageDelta = '-1';

      const label = document.createElement('span');
      label.textContent = `Pagina ${pages[kind]} de ${pageCount}`;

      const next = document.createElement('button');
      next.type = 'button';
      next.className = 'btn secondary';
      next.textContent = 'Proxima';
      next.disabled = pages[kind] === pageCount;
      next.dataset.pageTarget = kind;
      next.dataset.pageDelta = '1';

      container.append(previous, label, next);
      const start = (pages[kind] - 1) * pageSize;
      return records.slice(start, start + pageSize);
    }

    function changePage(kind, delta) {
      pages[kind] += delta;
      if (kind === 'home') renderHome();
      if (kind === 'costs') renderCosts();
      if (kind === 'production') renderProduction();
    }

    async function loadProperties(autoEnter = false) {
      try {
        properties = await api('/api/properties');
        const switcher = $('#property-switcher');
        switcher.replaceChildren();
        properties.forEach((property) => switcher.add(new Option(`${property.city} - ${property.state}`, property.id)));
        switcher.value = selectedProperty?.id || properties[0]?.id || '';
        switcher.disabled = properties.length === 0;
        const loginSelect = $('#login-property-select');
        loginSelect.replaceChildren(new Option('Selecione uma propriedade', ''));
        properties.forEach((property) => loginSelect.add(new Option(`${property.city} - ${property.state}`, property.id)));
        const rememberedId = localStorage.getItem('lactovisao_property_id');
        loginSelect.value = properties.some((item) => item.id === rememberedId) ? rememberedId : '';
        $('#login-property-continue').disabled = !loginSelect.value;
        renderAccountProperties();
        if (autoEnter && properties.length === 1) {
          await enterDashboard(properties[0]);
        } else if (autoEnter && properties.length > 1) {
          $('#property-gate').classList.remove('hidden');
        } else if (autoEnter) {
          $('#app').classList.remove('hidden');
          showView('account');
          setMessage($('#account-properties-message'), 'Nenhuma propriedade vinculada. O vínculo deve ser feito na administração.');
        }
      } catch (error) {
        $('#app').classList.remove('hidden');
        showView('account');
        setMessage($('#account-properties-message'), error.message, true);
      }
    }

    function renderAccountProperties() {
      const container = $('#account-properties');
      container.replaceChildren();
      if (!properties.length) {
        container.textContent = 'Nenhuma propriedade vinculada.';
        return;
      }
      for (const property of properties) {
        const item = document.createElement('div'); item.className = 'account-property';
        const details = document.createElement('div');
        const name = document.createElement('strong'); name.textContent = `${property.city} - ${property.state}`;
        const address = document.createElement('p'); address.textContent = property.address;
        details.append(name, address);
        const button = document.createElement('button'); button.type = 'button'; button.className = 'btn secondary';
        button.textContent = property.id === selectedProperty?.id ? 'Em uso' : 'Abrir';
        button.disabled = property.id === selectedProperty?.id;
        button.addEventListener('click', () => enterDashboard(property));
        item.append(details, button); container.append(item);
      }
    }

    function renderAdminUserChecks(container, selected = []) {
      container.replaceChildren();
      if (!$('#admin-property-select').value) { container.textContent = 'Selecione uma propriedade primeiro.'; return; }
      if (!adminUsers.length) { container.textContent = 'Nenhum usuario cadastrado.'; return; }
      for (const user of adminUsers) {
        const label = document.createElement('label'); label.className = 'admin-user-option';
        const input = document.createElement('input'); input.type = 'checkbox'; input.value = user.id; input.checked = selected.includes(user.id);
        input.addEventListener('change', updateAdminUserSummary);
        const text = document.createElement('span'); text.textContent = `${user.name} (${user.email})`;
        label.append(input, text); container.append(label);
      }
      updateAdminUserSummary();
    }

    function checkedAdminUserIds(container) {
      return Array.from(container.querySelectorAll('input:checked'), (input) => input.value);
    }

    async function loadAdminPage() {
      try {
        [adminUsers, adminProperties] = await Promise.all([
          api('/api/admin/users'), api('/api/admin/properties')
        ]);
        const select = $('#admin-property-select');
        const previousId = select.value;
        select.replaceChildren(new Option('Selecione uma propriedade', ''));
        adminProperties.forEach((property) => select.add(new Option(`${property.city} - ${property.state} · ${property.address}`, property.id)));
        select.value = adminProperties.some((property) => property.id === previousId) ? previousId : '';
        renderSelectedAdminPropertyUsers();
      } catch (error) { setMessage($('#admin-message'), error.message, true); }
    }

    function updateAdminUserSummary() {
      const count = checkedAdminUserIds($('#admin-user-options')).length;
      $('#admin-user-summary').textContent = count ? `${count} usuario(s) selecionado(s)` : 'Selecione os usuarios';
    }

    function renderSelectedAdminPropertyUsers() {
      const property = adminProperties.find((item) => item.id === $('#admin-property-select').value);
      $('#admin-user-dropdown').classList.toggle('disabled', !property);
      $('#admin-user-dropdown').open = false;
      $('#save-property-users').disabled = !property;
      renderAdminUserChecks($('#admin-user-options'), property?.user_ids || []);
      if (!property) $('#admin-user-summary').textContent = 'Selecione uma propriedade primeiro';
    }

    async function enterDashboard(propertyOverride = null) {
      const property = propertyOverride;
      if (!property) return;
      selectedProperty = property;
      localStorage.setItem('lactovisao_property_id', property.id);
      $('#property-switcher').value = property.id;
      $('#property-gate').classList.add('hidden');
      renderAccountProperties();
      showView('home');
      monthlyData = [];
      pages.home = 1;
      pages.costs = 1;
      pages.production = 1;
      $('#home-content').classList.add('hidden');
      $('#home-empty').classList.add('hidden');
      $('#home-rows').replaceChildren();
      $('#cost-form').reset();
      $('#production-form').reset();
      $('#cost-message').textContent = '';
      $('#production-message').textContent = '';
      $('#app').classList.remove('hidden');
      $('#property-heading').textContent = `${property.city} - ${property.state}`;
      $('#property-id').textContent = `ID da propriedade: ${property.id}`;
      await refreshDashboard();
    }

    function showView(viewId) {
      document.querySelectorAll('.view').forEach((view) => view.classList.toggle('active', view.id === viewId));
      document.querySelectorAll('nav [data-view]').forEach((button) => {
        button.classList.toggle('active', button.dataset.view === viewId);
      });
    }

    function addCell(row, value) {
      const cell = row.insertCell();
      cell.textContent = value == null ? '—' : String(value);
      return cell;
    }

    function makeEditButton(label, year, month, kind) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn secondary';
      button.textContent = 'Editar';
      button.dataset.editYear = year;
      button.dataset.editMonth = month;
      button.dataset.editKind = kind;
      button.setAttribute('aria-label', `${button.textContent} ${label}`);
      return button;
    }

    function costValues(record) {
      return [
        record.custo_racao,
        record.custo_veterinario,
        record.custo_outros_insumos,
        record.custo_energia,
        record.custo_mao_de_obra
      ];
    }

    function renderCosts() {
      const body = $('#cost-rows');
      body.replaceChildren();
      const records = monthlyData
        .filter((record) => record.has_cost || record.has_cost_prediction)
        .slice()
        .reverse();
      const visibleRecords = pageRows('costs', records, 'cost-pagination');
      if (!records.length) {
        const row = body.insertRow();
        const cell = row.insertCell();
        cell.colSpan = 8;
        cell.textContent = 'Nenhum custo cadastrado.';
        return;
      }
      for (const record of visibleRecords) {
        const row = body.insertRow();
        addCell(row, periodLabel(record.year, record.month));
        for (const value of costValues(record)) addCell(row, currency(value));
        addCell(row, record.has_cost_prediction
          ? `${currency(record.custo_total)} (previsao)`
          : currency(record.custo_total));
        const action = row.insertCell();
        if (record.has_cost) {
          action.append(makeEditButton(periodLabel(record.year, record.month), record.year, record.month, 'cost'));
        }
      }
    }

    function renderProduction() {
      const body = $('#production-rows');
      body.replaceChildren();
      const records = monthlyData.filter((record) => record.has_production || record.has_prediction).slice().reverse();
      const visibleRecords = pageRows('production', records, 'production-pagination');
      if (!records.length) {
        const row = body.insertRow();
        const cell = row.insertCell();
        cell.colSpan = 6;
        cell.textContent = 'Nenhuma producao cadastrada.';
        return;
      }
      for (const record of visibleRecords) {
        const row = body.insertRow();
        addCell(row, periodLabel(record.year, record.month));
        addCell(row, number(record.lactating_cows));
        addCell(row, record.has_prediction
          ? `${number(record.volume_litros, 2)} L (previsao)`
          : `${number(record.volume_litros, 2)} L`);
        addCell(row, currency(record.preco_litro_propriedade));
        addCell(row, currency(record.valor_total_pago));
        const action = row.insertCell();
        if (record.has_production) {
          action.append(makeEditButton(periodLabel(record.year, record.month), record.year, record.month, 'production'));
        }
      }
    }

    function renderHome() {
      const empty = monthlyData.length === 0;
      $('#home-empty').classList.toggle('hidden', !empty);
      $('#home-content').classList.toggle('hidden', empty);
      $('#home-loading').classList.add('hidden');
      if (empty) return;

      const body = $('#home-rows');
      body.replaceChildren();
      const visibleRecords = pageRows('home', monthlyData.slice().reverse(), 'home-pagination');
      for (const record of visibleRecords) {
        const row = body.insertRow();
        addCell(row, periodLabel(record.year, record.month));
        addCell(row, record.has_production
          ? `${number(record.volume_litros, 2)} L`
          : record.has_prediction ? `${number(record.volume_litros, 2)} L (prevista)` : '—');
        addCell(row, currency(record.valor_total_pago));
        const totalCosts = costValues(record).reduce((sum, value) => sum + (value || 0), 0);
        addCell(row, record.has_cost
          ? currency(record.custo_total ?? totalCosts)
          : record.has_cost_prediction ? `${currency(record.custo_total)} (previstos)` : '—');
        const rowMargin = record.has_cost && record.valor_total_pago != null
          ? record.valor_total_pago - totalCosts
          : null;
        addCell(row, rowMargin == null ? '—' : currency(rowMargin));
      }
    }

    async function refreshDashboard() {
      $('#home-loading').classList.remove('hidden');
      $('#home-message').textContent = '';
      try {
        const result = await api(`/api/properties/${selectedProperty.id}/dashboard`);
        monthlyData = result.months;
        renderHome();
        renderAnalytics(monthlyData, result.cepea_sc);
        renderCosts();
        renderProduction();
      } catch (error) {
        $('#home-loading').classList.add('hidden');
        setMessage($('#home-message'), error.message, true);
      }
    }

    function readCostForm() {
      const form = $('#cost-form');
      const values = Object.fromEntries(new FormData(form));
      const year = Number(values.year);
      const month = Number(values.month);
      if (!year || !month) throw new Error('Informe o mes e o ano.');
      const body = {
        feed: values.feed === '' ? null : Number(values.feed),
        veterinarian: values.veterinarian === '' ? null : Number(values.veterinarian),
        other_inputs: values.other_inputs === '' ? null : Number(values.other_inputs),
        energy: values.energy === '' ? null : Number(values.energy),
        labor: values.labor === '' ? null : Number(values.labor)
      };
      if (Object.values(body).every((value) => value === null)) {
        throw new Error('Informe pelo menos uma categoria de custo.');
      }
      return { year, month, body };
    }

    async function saveCosts(event) {
      event.preventDefault();
      const message = $('#cost-message');
      try {
        const { year, month, body } = readCostForm();
        await api(`/api/properties/${selectedProperty.id}/costs/${year}/${month}`, {
          method: 'PUT',
          body: JSON.stringify(body)
        });
        setMessage(message, 'Custos salvos.');
        $('#cost-form').reset();
        await refreshDashboard();
      } catch (error) {
        setMessage(message, error.message, true);
      }
    }

    async function saveProduction(event) {
      event.preventDefault();
      const message = $('#production-message');
      const values = Object.fromEntries(new FormData(event.currentTarget));
      try {
        const year = Number(values.year);
        const month = Number(values.month);
        if (!year || !month) throw new Error('Informe o mes e o ano.');
        const body = {
          lactating_cows: Number(values.lactating_cows),
          liters: Number(values.liters),
          unit_price: Number(values.unit_price),
          total_paid: Number(values.total_paid)
        };
        await api(`/api/properties/${selectedProperty.id}/production/${year}/${month}`, {
          method: 'PUT',
          body: JSON.stringify(body)
        });
        setMessage(message, 'Producao salva.');
        $('#production-form').reset();
        await refreshDashboard();
      } catch (error) {
        setMessage(message, error.message, true);
      }
    }

    async function uploadFiles(event) {
      event.preventDefault();
      const files = Array.from($('#upload-files').files || []);
      if (!files.length) {
        setMessage($('#upload-message'), 'Selecione ao menos um arquivo.', true);
        return;
      }

      const formData = new FormData();
      files.forEach((file) => formData.append('files', file, file.name));
      const submit = $('#upload-submit');
      submit.disabled = true;
      resetUploadProgress('Validando os arquivos selecionados.');
      setMessage($('#upload-message'), 'Enviando arquivos...');
      try {
        const accepted = await uploadRequest(
          `/api/properties/${selectedProperty.id}/uploads`,
          formData
        );
        pendingUploadId = accepted.upload_id;
        setUploadProgress(25, 'Arquivos enviados; importacao iniciada.');
        const result = await monitorUpload(pendingUploadId);
        clearUploadState();
        setMessage($('#upload-message'), result.message);
        await refreshDashboard();
      } catch (error) {
        pendingUploadId = error.uploadId || pendingUploadId;
        $('#upload-retry').classList.toggle('hidden', !pendingUploadId);
        appendUploadLog(`Falha: ${error.message}`);
        setMessage($('#upload-message'), error.message, true);
      } finally {
        submit.disabled = false;
      }
    }

    async function retryUpload() {
      if (!pendingUploadId) return;
      const retry = $('#upload-retry');
      retry.disabled = true;
      const uploadId = pendingUploadId;
      resetUploadProgress('Preparando nova tentativa de importacao.');
      setUploadProgress(25, 'Reenvio recebido pelo servidor.');
      setMessage($('#upload-message'), 'Tentando importar os arquivos preservados...');
      try {
        const statusUrl = `/api/properties/${selectedProperty.id}/uploads/${uploadId}`;
        let currentJob = null;
        try {
          currentJob = await api(statusUrl);
        } catch (error) {
          if (error.status !== 404) throw error;
        }
        let result;
        if (currentJob?.status === 'queued' || currentJob?.status === 'running') {
          result = await monitorUpload(uploadId);
        } else if (currentJob?.status === 'succeeded') {
          result = currentJob;
        } else {
          await api(
            `/api/properties/${selectedProperty.id}/uploads/${uploadId}/process`,
            { method: 'POST' }
          );
          result = await monitorUpload(uploadId);
        }
        clearUploadState();
        setMessage($('#upload-message'), result.message);
        await refreshDashboard();
      } catch (error) {
        pendingUploadId = error.uploadId || pendingUploadId;
        appendUploadLog(`Falha: ${error.message}`);
        setMessage($('#upload-message'), error.message, true);
      } finally {
        retry.disabled = false;
      }
    }

    async function editRecord(kind, year, month) {
      const record = monthlyData.find((item) => item.year === year && item.month === month);
      if (!record) return;
      if (kind === 'cost') {
        $('#cost-form').elements.year.value = String(year);
        $('#cost-form').elements.month.value = String(month);
        const fields = ['feed', 'veterinarian', 'other_inputs', 'energy', 'labor'];
        costValues(record).forEach((value, index) => {
          $('#cost-form').elements[fields[index]].value = value ?? '';
        });
        showView('costs');
      } else {
        $('#production-form').elements.year.value = String(year);
        $('#production-form').elements.month.value = String(month);
        $('#production-form').elements.lactating_cows.value = record.lactating_cows ?? '';
        $('#production-form').elements.liters.value = record.volume_litros ?? '';
        $('#production-form').elements.unit_price.value = record.preco_litro_propriedade ?? '';
        $('#production-form').elements.total_paid.value = record.valor_total_pago ?? '';
        showView('production');
      }
    }

    $('#change-password-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const currentPassword = form.elements.current_password.value;
      const newPassword = form.elements.new_password.value;
      if (newPassword !== $('#confirm-password').value) {
        setMessage($('#password-message'), 'A confirmacao da nova senha nao confere.', true);
        return;
      }
      try {
        const result = await authRequest('/api/auth/change-password', {
          current_password: currentPassword, new_password: newPassword
        });
        form.reset();
        setMessage($('#password-message'), result.message);
      } catch (error) { setMessage($('#password-message'), error.message, true); }
    });
    $('#logout-button').addEventListener('click', async () => {
      try { await authRequest('/api/auth/logout', {}); } catch (_) { /* limpa a interface mesmo se a sessao expirou */ }
      currentUser = null; selectedProperty = null; properties = []; monthlyData = [];
      $('#app').classList.add('hidden');
      $('#auth-gate').classList.remove('hidden');
      showAuthForm(false);
    });
    $('#account-button').addEventListener('click', () => showView('account'));
    $('#login-property-select').addEventListener('change', (event) => {
      $('#login-property-continue').disabled = !event.currentTarget.value;
    });
    $('#login-property-continue').addEventListener('click', () => {
      const property = properties.find((item) => item.id === $('#login-property-select').value);
      if (property) enterDashboard(property);
    });
    $('#property-switcher').addEventListener('change', (event) => {
      const property = properties.find((item) => item.id === event.currentTarget.value);
      if (property) enterDashboard(property);
    });
    document.querySelectorAll('nav [data-view]').forEach((button) => {
      button.addEventListener('click', () => showView(button.dataset.view));
    });
    document.querySelectorAll('[data-open-view]').forEach((button) => {
      button.addEventListener('click', () => {
        showView(button.dataset.openView);
        if (button.dataset.openView === 'admin') loadAdminPage();
      });
    });
    $('#admin-property-select').addEventListener('change', renderSelectedAdminPropertyUsers);
    $('#save-property-users').addEventListener('click', async () => {
      const propertyId = $('#admin-property-select').value;
      if (!propertyId) return;
      const button = $('#save-property-users'); button.disabled = true;
      try {
        await api(`/api/admin/properties/${propertyId}/users`, {
          method: 'PUT', body: JSON.stringify({ user_ids: checkedAdminUserIds($('#admin-user-options')) })
        });
        setMessage($('#admin-message'), 'Vinculos atualizados.');
        await loadAdminPage();
      } catch (error) { setMessage($('#admin-message'), error.message, true); }
      finally { button.disabled = !$('#admin-property-select').value; }
    });
    $('#create-property-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const values = Object.fromEntries(new FormData(form));
      try {
        const result = await api('/api/admin/properties', {
          method: 'POST', body: JSON.stringify({
            address: values.address, city: values.city, state: values.state,
            cows: Number(values.cows), user_ids: []
          })
        });
        form.reset(); $('#property-cows').value = '0';
        setMessage($('#create-message'), result.message);
        await loadAdminPage();
        $('#admin-property-select').value = result.id;
        renderSelectedAdminPropertyUsers();
        await loadProperties(false);
      } catch (error) { setMessage($('#create-message'), error.message, true); }
    });
    $('#cost-form').addEventListener('submit', saveCosts);
    $('#production-form').addEventListener('submit', saveProduction);
    $('#upload-form').addEventListener('submit', uploadFiles);
    $('#upload-retry').addEventListener('click', retryUpload);
    document.addEventListener('click', (event) => {
      const pageButton = event.target.closest('[data-page-target]');
      if (pageButton) {
        changePage(pageButton.dataset.pageTarget, Number(pageButton.dataset.pageDelta));
        return;
      }
      const button = event.target.closest('[data-edit-kind]');
      if (button) {
        editRecord(button.dataset.editKind, Number(button.dataset.editYear), Number(button.dataset.editMonth));
      }
    });

    setupDateSelectors();
    $('#app').classList.add('hidden');
    fetch('/api/auth/me', { credentials: 'same-origin' })
      .then((response) => { if (response.ok) return startDashboard(); })
      .catch(() => {});
  
