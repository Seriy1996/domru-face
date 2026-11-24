let lastLogsHash = "";

function handleBaseLogs(logs, force = false) {
  const list = Array.isArray(logs) ? logs : [];
  const hash = JSON.stringify(list);
  if (!force && hash === lastLogsHash) return;
  lastLogsHash = hash;

  const logBox = document.getElementById('logs');
  if (!logBox) return;
  logBox.className = 'logs-grid';

  const items = list.slice(0, 6);
  if (!items.length) {
    logBox.innerHTML = '<div class="logs-empty">Пока никого не зафиксировано</div>';
    return;
  }
  logBox.innerHTML = items.map(l => {
    const isKnown = l.name !== 'Неизвестный';
    const badgeColor = isKnown ? '#3fb950' : '#f85149';
    return `
      <div class="log-card">
        <img class="thumb-img" src="/thumb/${l.id}.jpg" alt="face">
        <div class="log-body">
          <div class="log-name" style="color:${badgeColor};">${l.name}</div>
          <div class="log-meta">${l.time} • ${(l.score * 100).toFixed(0)}%</div>
          <button class="btn-add" onclick="saveFromHistory('${l.id}')">➕ В базу</button>
        </div>
      </div>
    `;
  }).join('');
}

async function saveFromHistory(captureId) {
  const name = prompt("Введите имя для этого человека (например: vladimir):");
  if (!name || !name.trim()) return;

  const res = await fetch('/save', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: name.trim(), capture_id: captureId })
  });
  const data = await res.json();
  alert(data.message);
  if (data.ok) loadList();
}

async function loadList() {
  const box = document.getElementById('list');
  if (!box) return;
  box.className = 'logs-grid';

  try {
    const res = await fetch('/faces');
    const files = await res.json();
    if (!files.length) {
      box.innerHTML = '<div class="logs-empty">Пока нет сохранённых фото</div>';
      return;
    }
    box.innerHTML = files.map(f => {
      const base = f.replace(/\.[^.]+$/, '');
      const parts = base.split('_');
      const personName = parts.length > 1 ? parts.slice(0, -1).join('_') : base;
      return `
          <div class="log-card">
            <img class="thumb-img" src="/known/${encodeURIComponent(f)}" alt="${personName}">
            <div class="log-body">
              <div class="log-name" style="color:#3fb950;">${personName}</div>
              <div class="log-meta" title="${f}">${f}</div>
              <button class="btn-del" onclick="delFace('${f}')">🗑 Удалить</button>
            </div>
          </div>
        `;
    }).join('');
  } catch (e) {
    box.innerHTML = '<div class="logs-empty">Ошибка загрузки списка</div>';
  }
}

async function delFace(file) {
  if (!confirm('Удалить ' + file + '?')) return;
  await fetch('/delete', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ file })
  });
  loadList();
}

loadList();
