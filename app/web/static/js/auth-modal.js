import { $, postJson, showToast } from './utils.js';

let authPhone = '';
let authContracts = [];
let onAuthSuccessCallback = null;

export const setOnAuthSuccess = (cb) => { onAuthSuccessCallback = cb; };

function formatRuPhone(rawVal) {
    let d = rawVal.replace(/\D/g, '');
    if (!d) return '';
    if (d.startsWith('8')) d = '7' + d.slice(1);
    if (!d.startsWith('7')) d = '7' + d;
    d = d.slice(0, 11);
    let res = '+7';
    if (d.length > 1) res += ' (' + d.slice(1, 4);
    if (d.length >= 4) res += ') ';
    if (d.length > 4) res += d.slice(4, 7);
    if (d.length > 7) res += '-' + d.slice(7, 9);
    if (d.length > 9) res += '-' + d.slice(9, 11);
    return res;
}

export function initAuthPhoneInput() {
    const inp = $('auth-phone');
    if (!inp) return;
    inp.addEventListener('input', (e) => {
        if (e.inputType === 'deleteContentBackward' && inp.value.replace(/\D/g, '').length <= 1) {
            inp.value = '';
            return;
        }
        inp.value = formatRuPhone(inp.value);
    });
    inp.addEventListener('focus', () => { if (!inp.value) inp.value = '+7 ('; });
    inp.addEventListener('blur', () => { if (inp.value === '+7 (' || inp.value === '+7') inp.value = ''; });
}

function showAuthStep(n) {
    document.querySelectorAll('.auth-step').forEach((el) => el.classList.remove('active'));
    $(`auth-step-${n}`)?.classList.add('active');
}

function setAuthMsg(text, ok = true) {
    const m = $('auth-msg');
    if (!m) return;
    m.style.color = ok ? '#3fb950' : '#f85149';
    m.innerText = text;
}

export function openAuthModal() {
    setAuthMsg('');
    showAuthStep(1);
    $('auth-modal')?.classList.add('open');
}

export const closeAuthModal = () => $('auth-modal')?.classList.remove('open');

export async function sendAuthPhone() {
    const digits = ($('auth-phone')?.value || '').replace(/\D/g, '');
    if (digits.length !== 11) return setAuthMsg('Введите полный номер телефона (+7 ...)', false);
    authPhone = digits;
    setAuthMsg('Поиск договоров...');
    const data = await postJson('/api/auth/contracts', { phone: authPhone });
    if (!data.ok) return setAuthMsg(data.message, false);
    authContracts = data.contracts;
    $('auth-contracts').innerHTML = authContracts
        .map((c, i) => `<option value="${i}">${c.address || ('Договор ' + c.accountId)}</option>`)
        .join('');
    setAuthMsg('');
    showAuthStep(2);
}

export async function requestAuthSms() {
    const idx = parseInt($('auth-contracts').value, 10);
    setAuthMsg('Отправка SMS...');
    const data = await postJson('/api/auth/sms', { phone: authPhone, contract: authContracts.at(idx) });
    if (!data.ok) return setAuthMsg(data.message, false);
    setAuthMsg('Код отправлен в SMS!');
    showAuthStep(3);
}

export async function verifyAuthSms() {
    const idx = parseInt($('auth-contracts').value, 10);
    const code = $('auth-sms-code').value.trim();
    if (!code) return setAuthMsg('Введите код из SMS', false);
    setAuthMsg('Проверка кода...');
    const data = await postJson('/api/auth/verify', { phone: authPhone, contract: authContracts.at(idx), code });
    if (!data.ok) return setAuthMsg(data.message, false);
    closeAuthModal();
    showToast('✅ Авторизация выполнена! Загружаем камеры...', 'ok');
    if (onAuthSuccessCallback) await onAuthSuccessCallback();
}
