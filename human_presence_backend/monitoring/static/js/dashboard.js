(function () {
  let activityChart = null;
  let statsCache = null;
  let currentPeriod = 'daily';
  let currentPage = 1;

  function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text == null ? '' : String(text);
    return div.innerHTML;
  }

  function updateDashboardUI(data) {
    const dev = data.primary_device;
    const isDetected = dev ? dev.presence_status === 'DETECTED' : false;
    const isOnline = dev ? dev.is_online : false;

    // Summary Cards
    const sumPresence = document.getElementById('summaryPresence');
    const sumPresenceSub = document.getElementById('summaryPresenceSub');
    if (dev) {
      sumPresence.textContent = isDetected ? 'DETECTED' : 'CLEAR';
      sumPresence.style.color = isDetected ? '#dc2626' : '#16a34a';
      sumPresenceSub.textContent = isDetected ? 'Human in monitored area' : 'Area is vacant';
    }

    const sumConn = document.getElementById('summaryConnection');
    const sumConnSub = document.getElementById('summaryConnectionSub');
    sumConn.textContent = isOnline ? 'ONLINE' : 'OFFLINE';
    sumConn.style.color = isOnline ? '#16a34a' : '#64748b';
    sumConnSub.textContent = dev ? `Last seen: ${dev.last_seen_display}` : 'No device registered';

    document.getElementById('summaryTodayCount').textContent = data.today_detection_count ?? 0;
    document.getElementById('summaryTodayClear').textContent =
      `${data.today_clearance_count ?? 0} clearances today`;

    const lastDet = data.last_detected_event;
    document.getElementById('summaryLastDetected').textContent = lastDet ? lastDet.time_display : '--';
    document.getElementById('summaryLastDetectedDate').textContent = lastDet
      ? lastDet.date_display
      : 'No detections recorded';

    // Live Monitoring Panel
    const panel = document.getElementById('liveMonitorPanel');
    const dot = document.getElementById('liveStatusDot');
    const headline = document.getElementById('liveStatusHeadline');
    const tsEl = document.getElementById('liveStatusTimestamp');

    panel.classList.remove('state-detected', 'state-clear');
    dot.classList.remove('dot-detected', 'dot-clear', 'dot-offline');

    if (!dev) {
      dot.classList.add('dot-offline');
      headline.textContent = 'NO DEVICE REGISTERED';
      tsEl.textContent = 'Register an ESP32 device in the Devices page.';
    } else if (isDetected) {
      panel.classList.add('state-detected');
      dot.classList.add('dot-detected');
      headline.textContent = 'HUMAN DETECTED';
      tsEl.textContent = lastDet
        ? `Detected at ${lastDet.date_display} ${lastDet.time_display}`
        : 'Active presence detected';
    } else {
      panel.classList.add('state-clear');
      dot.classList.add('dot-clear');
      headline.textContent = 'NO HUMAN PRESENT';
      const lastClr = data.last_cleared_event;
      tsEl.textContent = lastClr
        ? `Last cleared at ${lastClr.date_display} ${lastClr.time_display}`
        : 'Monitoring area is clear';
    }

    // Device Information Card
    if (dev) {
      document.getElementById('devInfoName').textContent = dev.device_name;
      document.getElementById('devInfoId').textContent = dev.device_id;
      document.getElementById('devInfoHeartbeat').textContent = dev.last_seen_display;
      document.getElementById('devInfoRssi').textContent =
        dev.wifi_rssi !== null && dev.wifi_rssi !== undefined ? `${dev.wifi_rssi} dBm` : 'N/A';
      document.getElementById('devInfoPresence').textContent = isDetected ? 'DETECTED' : 'CLEAR';

      const devBadge = document.getElementById('devInfoBadge');
      if (isOnline) {
        devBadge.className = 'badge-status badge-online';
        devBadge.textContent = 'Online';
      } else {
        devBadge.className = 'badge-status badge-offline';
        devBadge.textContent = 'Offline';
      }
    }
  }

  async function fetchDashboard() {
    try {
      const res = await fetch('/api/dashboard/', { credentials: 'same-origin' });
      if (!res.ok) return;
      const data = await res.json();
      updateDashboardUI(data);
    } catch (_) {}
  }

  function renderChart(period) {
    if (!statsCache || !statsCache[period]) return;
    const ctx = document.getElementById('presenceActivityChart');
    if (!ctx) return;

    const section = statsCache[period];
    const chartData = {
      labels: section.labels,
      datasets: [
        {
          label: 'Detections',
          data: section.detections,
          backgroundColor: '#dc2626',
          borderRadius: 4,
          barPercentage: 0.65,
        },
        {
          label: 'Clearances',
          data: section.clearances,
          backgroundColor: '#16a34a',
          borderRadius: 4,
          barPercentage: 0.65,
        },
      ],
    };

    if (activityChart) {
      activityChart.data = chartData;
      activityChart.update();
      return;
    }

    activityChart = new Chart(ctx, {
      type: 'bar',
      data: chartData,
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: {
            position: 'top',
            align: 'end',
            labels: { boxWidth: 12, usePointStyle: true },
          },
        },
        scales: {
          x: { grid: { display: false } },
          y: {
            beginAtZero: true,
            ticks: { precision: 0 },
            grid: { color: '#f1f5f9' },
          },
        },
      },
    });
  }

  async function fetchStatistics() {
    try {
      const res = await fetch('/api/statistics/', { credentials: 'same-origin' });
      if (!res.ok) return;
      statsCache = await res.json();
      renderChart(currentPeriod);
    } catch (_) {}
  }

  async function fetchRecentEvents() {
    const q = document.getElementById('dashSearchInput')?.value.trim() || '';
    const dateVal = document.getElementById('dashDateInput')?.value || '';
    const params = new URLSearchParams({ page: String(currentPage), page_size: '8' });
    if (q) params.set('q', q);
    if (dateVal) {
      params.set('start_date', dateVal);
      params.set('end_date', dateVal);
    }

    const exportBtn = document.getElementById('dashExportExcelBtn');
    if (exportBtn) {
      const exportParams = new URLSearchParams(params);
      exportParams.set('format', 'excel');
      exportBtn.href = `/api/events/?${exportParams.toString()}`;
    }

    try {
      const res = await fetch(`/api/events/?${params.toString()}`, { credentials: 'same-origin' });
      if (!res.ok) return;
      const data = await res.json();
      const tbody = document.getElementById('recentEventsBody');
      if (!data.results || data.results.length === 0) {
        tbody.innerHTML =
          '<tr><td colspan="6" class="text-center text-secondary py-4">No matching events found.</td></tr>';
      } else {
        tbody.innerHTML = data.results
          .map((ev) => {
            const isDet = ev.event_type === 'DETECTED';
            const badge = isDet
              ? '<span class="badge-status badge-detected">DETECTED</span>'
              : '<span class="badge-status badge-clear">CLEAR</span>';
            const statusText = ev.presence_status ? 'Human Present' : 'Vacant';
            return `
              <tr>
                <td class="font-monospace small">${escapeHtml(ev.event_id)}</td>
                <td>${badge}</td>
                <td>${statusText}</td>
                <td>${escapeHtml(ev.date_display)}</td>
                <td>${escapeHtml(ev.time_display)}</td>
                <td>${escapeHtml(ev.device_name)}</td>
              </tr>
            `;
          })
          .join('');
      }

      document.getElementById('dashPaginationInfo').textContent =
        `Page ${data.page} of ${data.num_pages || 1} (${data.count} total)`;
      document.getElementById('dashPrevBtn').disabled = !data.has_previous;
      document.getElementById('dashNextBtn').disabled = !data.has_next;
    } catch (_) {}
  }

  // Period toggle buttons
  document.querySelectorAll('[data-chart-period]').forEach((btn) => {
    btn.addEventListener('click', function () {
      document.querySelectorAll('[data-chart-period]').forEach((b) => b.classList.remove('active'));
      this.classList.add('active');
      currentPeriod = this.dataset.chartPeriod;
      renderChart(currentPeriod);
    });
  });

  // Search, date filter, and pagination
  document.getElementById('dashSearchInput')?.addEventListener('input', function () {
    currentPage = 1;
    fetchRecentEvents();
  });
  document.getElementById('dashDateInput')?.addEventListener('change', function () {
    currentPage = 1;
    fetchRecentEvents();
  });
  document.getElementById('dashPrevBtn')?.addEventListener('click', function () {
    if (currentPage > 1) {
      currentPage -= 1;
      fetchRecentEvents();
    }
  });
  document.getElementById('dashNextBtn')?.addEventListener('click', function () {
    currentPage += 1;
    fetchRecentEvents();
  });

  // Initial load + periodic auto-refresh
  fetchDashboard();
  fetchStatistics();
  fetchRecentEvents();

  setInterval(fetchDashboard, 3000);
  setInterval(fetchRecentEvents, 5000);
  setInterval(fetchStatistics, 30000);
})();
