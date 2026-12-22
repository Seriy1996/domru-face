let toastTimer = null;

export const $ = (id) => document.getElementById(id);

export const setText = (id, text) => {
    const el = $(id);
    if (el) el.innerText = text;
};

export function escHtml(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');
}

export function showToast(text, type = 'info') {
    const el = $('toast');
    if (!el) return;
    el.innerText = text;
    el.className = `toast show ${type}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('show'), 3500);
}

export async function postJson(url, data = {}) {
    const res = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
    });
    return res.json();
}

export function applyConfigFields(cfg, schema) {
    for (const [elId, key, type, defVal, labelId] of schema) {
        const el = $(elId);
        if (!el) continue;
        const val = cfg[key] ?? defVal;
        if (type === 'bool') {
            el.checked = Boolean(val);
        } else if (type === 'bool_str') {
            el.value = val ? '1' : '0';
        } else {
            el.value = val;
        }
        if (labelId) setText(labelId, val);
    }
}

export function collectConfigFields(schema) {
    const out = {};
    for (const [elId, key, type, defVal] of schema) {
        const el = $(elId);
        if (!el) continue;
        if (type === 'bool') out[key] = el.checked;
        else if (type === 'bool_str') out[key] = el.value === '1';
        else if (type === 'int') out[key] = parseInt(el.value, 10) || defVal || 0;
        else if (type === 'float') out[key] = parseFloat(el.value) || defVal || 0;
        else out[key] = type === 'raw' ? el.value : el.value.trim();
    }
    return out;
}
