import { $ } from './utils.js';

export function renderRangeField({ id, valId, label, hint = '', min, max, step, val, unit = '', onInput = '' }) {
    const handler = onInput || `document.getElementById('${valId}').innerText=this.value`;
    const valHtml = unit ? `<b><span id="${valId}">${val}</span>${unit}</b>` : `<b id="${valId}">${val}</b>`;
    const hintHtml = hint ? `<div class="field-hint">${hint}</div>` : '';
    return `
        <div class="field">
            <div class="field-row"><span>${label}:</span>${valHtml}</div>
            ${hintHtml}
            <input id="${id}" type="range" min="${min}" max="${max}" step="${step}" value="${val}" oninput="${handler}">
        </div>`;
}

export function renderInputField({ id, label, type = 'text', placeholder = '', autocomplete = '', testKind = '', testTitle = '' }) {
    const ph = placeholder ? ` placeholder="${placeholder}"` : '';
    const ac = autocomplete ? ` autocomplete="${autocomplete}"` : '';
    const inp = `<input id="${id}" type="${type}"${ph}${ac}>`;
    const control = testKind
        ? `<div class="select-row">${inp}<button type="button" class="btn-icon" onclick="testMqtt('${testKind}')" title="${testTitle}">▶️</button></div>`
        : inp;
    return `<div class="field"><span>${label}:</span>${control}</div>`;
}

const AI_RANGES = [
    { id: 'cfg-analysis-size', valId: 'v-analysis-size', label: 'Разрешение кадра для анализа', hint: 'Меньше (320–416 px) — быстрее работа и ниже нагрев CPU; максимум ограничен разрешением видео.', min: 240, max: 640, step: 1, val: 528, unit: ' px', onInput: 'onAnalysisSizeInput(this.value)' },
    { id: 'cfg-minface', valId: 'v-minface', label: 'Дистанция срабатывания (размер лица)', hint: 'Чем больше значение, тем ближе человек должен подойти к камере. Игнорирует прохожих вдалеке.', min: 30, max: 140, step: 5, val: 60, unit: ' px' },
    { id: 'cfg-sharp', valId: 'v-sharp', label: 'Защита от смазывания в движении', hint: 'Отсеивает размытые кадры, когда человек быстро идёт, чтобы не тратить CPU (0 — отключено).', min: 0, max: 100, step: 5, val: 35 },
    { id: 'cfg-det', valId: 'v-det', label: 'Чувствительность поиска лица', hint: 'Ниже — лучше находит лица в сумерках и в капюшоне; выше — меньше ложных реакций на тени и фон.', min: 0.30, max: 0.85, step: 0.01, val: '0.50' },
    { id: 'cfg-sim', valId: 'v-sim', label: 'Строгость узнавания «своих»', hint: 'Выше — строже проверка (безопаснее); ниже — быстрее узнаёт в очках, шапке или при смене освещения.', min: 0.25, max: 0.75, step: 0.01, val: '0.40' },
    { id: 'cfg-idle-fps', valId: 'v-idle-fps', label: 'Частота проверки в простое', hint: 'Экономит процессор и снижает нагрев приставки, пока перед дверью никого нет.', min: 1, max: 15, step: 1, val: 1, unit: ' кадр/с', onInput: "syncFpsSliders('idle')" },
    { id: 'cfg-fps', valId: 'v-fps', label: 'Частота проверки при человеке', hint: 'Ускоряет подтверждение личности при появлении человека; максимум ограничен частотой видео.', min: 1, max: 15, step: 1, val: 4, unit: ' кадр/с', onInput: "syncFpsSliders('active')" },
];

const MQTT_INPUTS = [
    { id: 'cfg-mqtt-host', label: 'MQTT Сервер', placeholder: 'mqtt.dealgate.ru' },
    { id: 'cfg-mqtt-port', label: 'Порт', type: 'number', placeholder: '1883' },
    { id: 'cfg-mqtt-user', label: 'Логин (Username из профиля Dealgate)', autocomplete: 'off' },
    { id: 'cfg-mqtt-pass', label: 'Пароль (Password из профиля Dealgate)', type: 'password', autocomplete: 'new-password' },
    { id: 'cfg-mqtt-cid', label: 'MQTT Client ID', placeholder: 'intercom-domru' },
    { id: 'cfg-mqtt-power', label: 'Топик кнопки открытия (Питание / Тумблер)', placeholder: 'intercom-domru/power', testKind: 'power', testTitle: 'Проверить кнопку' },
    { id: 'cfg-mqtt-open', label: 'Топик датчика открытия (Сенсор — лицо узнано)', placeholder: 'intercom-domru/open', testKind: 'open', testTitle: 'Проверить датчик открытия' },
    { id: 'cfg-mqtt-motion', label: 'Топик датчика движения (Сенсор — звонок)', placeholder: 'intercom-domru/motion', testKind: 'motion', testTitle: 'Проверить датчик движения' },
];

export function initSettingsUI() {
    const autoSlot = $('auto-fields');
    if (autoSlot) {
        autoSlot.outerHTML = renderRangeField({
            id: 'cfg-cd', valId: 'v-cd', label: 'Пауза между автооткрытиями (сек)', min: 5, max: 60, step: 5, val: 15,
        }).replace('<div class="field">', '<div id="auto-fields" class="field" style="display:none;">');
    }

    const cropSlot = $('crop-field-slot');
    if (cropSlot) {
        cropSlot.outerHTML = renderRangeField({
            id: 'cfg-crop', valId: 'v-crop', label: 'Сдвиг обрезки кадра вправо (%)', min: 0, max: 100, step: 2, val: 0,
        });
    }

    const aiSlot = $('ai-fields');
    if (aiSlot) aiSlot.innerHTML = AI_RANGES.map(renderRangeField).join('');

    const mqttSlot = $('mqtt-fields');
    if (mqttSlot) mqttSlot.innerHTML = MQTT_INPUTS.map(renderInputField).join('');
}
