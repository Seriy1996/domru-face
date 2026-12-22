import { $, postJson, showToast } from './utils.js';

let latestFaceLogs = [];
let lastLogsHash = '';

export const setLatestFaceLogs = (logs) => { latestFaceLogs = Array.isArray(logs) ? logs : []; };
export const getLatestFaceLogs = () => latestFaceLogs;

export function handleBaseLogs(logs, force = false) {
    const list = Array.isArray(logs) ? logs : [];
    const hash = JSON.stringify(list);
    if (!force && hash === lastLogsHash) return;
    lastLogsHash = hash;

    const logBox = $('logs');
    if (!logBox) return;
    logBox.className = 'logs-grid';
    const items = list.slice(0, 6);
    if (!items.length) {
        logBox.innerHTML = '<div class="logs-empty">Пока никто не зафиксирован</div>';
        return;
    }
    logBox.innerHTML = items.map((l) => {
        const col = l.name !== 'Неизвестный' ? '#3fb950' : '#f85149';
        return `<div class="log-card"><img class="thumb-img" src="/thumb/${l.id}.jpg" alt="face"><div class="log-body"><div class="log-name" style="color:${col};">${l.name}</div><div class="log-meta">${l.time} • ${(l.score * 100).toFixed(0)}%</div><button class="btn-add" onclick="saveFromHistory('${l.id}')">➕ В базу</button></div></div>`;
    }).join('');
}

export async function saveFromHistory(captureId) {
    const name = prompt('Введите имя для этого человека (например: vladimir):');
    if (!name || !name.trim()) return;
    const data = await postJson('/save', { name: name.trim(), capture_id: captureId });
    showToast(data.ok ? `✅ ${data.message}` : `❌ ${data.message}`, data.ok ? 'ok' : 'err');
    if (data.ok) loadList();
}

export async function loadList() {
    const box = $('list');
    if (!box) return;
    box.className = 'logs-grid';
    try {
        const files = await (await fetch('/faces')).json();
        if (!files.length) {
            box.innerHTML = '<div class="logs-empty">Пока нет сохранённых фото</div>';
            return;
        }
        box.innerHTML = files.map((f) => {
            const base = f.replace(/\.[^.]+$/, '');
            const parts = base.split('_');
            const personName = parts.length > 1 ? parts.slice(0, -1).join('_') : base;
            return `<div class="log-card"><img class="thumb-img" src="/known/${encodeURIComponent(f)}" alt="${personName}"><div class="log-body"><div class="log-name" style="color:#3fb950;">${personName}</div><div class="log-meta" title="${f}">${f}</div><button class="btn-del" onclick="delFace('${f}')">🗑 Удалить</button></div></div>`;
        }).join('');
    } catch {
        box.innerHTML = '<div class="logs-empty">Ошибка загрузки списка</div>';
    }
}

export async function delFace(file) {
    if (!confirm(`Удалить ${file}?`)) return;
    await postJson('/delete', { file });
    loadList();
}
