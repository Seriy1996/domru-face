window.latestFaceLogs = [];

function switchTab(tabName) {
    document.querySelectorAll('.tab-pane').forEach(el => el.classList.remove('active'));
    document.querySelectorAll('.tab-btn').forEach(el => el.classList.remove('active'));

    const pane = document.getElementById('tab-' + tabName);
    const btn = document.getElementById('btn-tab-' + tabName);
    if (pane) pane.classList.add('active');
    if (btn) btn.classList.add('active');

    if (tabName === 'base') {
        if (typeof handleBaseLogs === 'function') {
            handleBaseLogs(window.latestFaceLogs, true);
        }
        if (typeof loadList === 'function') {
            loadList();
        }
    }
}

function connectWS() {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${location.host}/ws`);
    ws.binaryType = 'blob';

    ws.onmessage = (ev) => {
        if (typeof ev.data === 'string') {
            try {
                const d = JSON.parse(ev.data);
                if (typeof handleCameraStatus === 'function') handleCameraStatus(d);
                if (Array.isArray(d.logs)) {
                    window.latestFaceLogs = d.logs;
                    if (typeof handleBaseLogs === 'function') handleBaseLogs(d.logs, false);
                }
            } catch (e) { }
        } else if (typeof renderFrameBlob === 'function') {
            renderFrameBlob(ev.data);
        }
    };

    ws.onclose = () => {
        setTimeout(connectWS, 1500);
    };

    ws.onerror = () => {
        ws.close();
    };
}

connectWS();
