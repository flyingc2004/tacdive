"use strict";
const el = (id) => document.getElementById(id);
const btn = (id) => el(id);
const field = (id) => el(id);
const imgs = [el('primary'), el('secondary')];
const replay = location.protocol === 'file:' && location.hash === '#replay';
const paths = {
    pads: 'M4 4h1v1H4zM11.5 4h1v1h-1zM19 4h1v1h-1zM4 11.5h1v1H4zM11.5 11.5h1v1h-1zM19 11.5h1v1h-1zM4 19h1v1H4zM11.5 19h1v1h-1zM19 19h1v1h-1z',
    camera: 'M3 6h3l2-3h8l2 3h3a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1 M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
    chip: 'M5 5h14v14H5z M9 9h6v6H9z M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3',
    clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
    target: 'M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0M12 1v6m0 10v6M1 12h6m10 0h6M11 12h2',
    x: 'M6 6l12 12M18 6 6 18', swap: 'M3 8h17l-5-5m6 13H4l5 5',
    move: 'M5 3l15 8-7 2-2 7z', flag: 'M5 21V4c6-5 9 4 15 0v10c-6 4-9-5-15 0',
    reset: 'M3 4v6h6M3 10a9 9 0 1 1 3 9',
    history: 'M3 4v6h6M3 10a9 9 0 1 1 3 9M12 7v5l3 2',
    open: 'M6 4H3v16h3M18 4h3v16h-3M11 12H6l2-2M6 12l2 2m5-2h5l-2-2m2 2-2 2',
    close: 'M6 4H3v16h3M18 4h3v16h-3M6 12h4l-2-2m2 2-2 2m10-2h-4l2-2m-2 2 2 2',
    check: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6'
};
function svg(name) {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linejoin="round" stroke-linecap="round"><path d="' + paths[name] + '"/></svg>';
}
document.querySelectorAll('[data-icon]').forEach(n => n.innerHTML = svg(n.dataset.icon));
function fit() { document.documentElement.style.setProperty('--scale', String(Math.min(innerWidth / 1440, innerHeight / 900))); }
fit();
addEventListener('resize', fit);
let ws, controller = '', online = false, sending = false, lastPing = 0;
let current;
let sources = { head: '', wrist: '' };
let view = { primary: 'head', step: 5, angle: 5, depth: 26, panel: 'move' };
let initView = true;
let switchingSince = 0;
const opposite = (cam) => cam === 'head' ? 'wrist' : 'head';
const cameraLabel = (cam) => cam === 'head' ? 'External camera' : 'Wrist camera';
let toastTimer;
function toast(s) {
    clearTimeout(toastTimer);
    el('toast').textContent = s;
    el('toast').hidden = false;
    toastTimer = window.setTimeout(() => el('toast').hidden = true, 4300);
}
function showView() {
    if (!current)
        return;
    const first = view.primary, second = opposite(first);
    [first, second].forEach((key, i) => {
        if (!sources[key])
            imgs[i].removeAttribute('src');
        else if (imgs[i].src !== sources[key])
            imgs[i].src = sources[key];
        el(i ? 'secondaryTitle' : 'primaryTitle').textContent = cameraLabel(key);
    });
    document.querySelectorAll('.segments button').forEach(n => {
        const active = String(view[segmentKey(n.parentElement.id)]) === n.value;
        n.classList.toggle('active', active);
        n.setAttribute('aria-pressed', String(active));
    });
    target(current);
    renderPanel(current);
}
function changeView() {
    view.form = readForm();
    showView();
    if (online && ws.readyState === 1)
        ws.send(JSON.stringify(view));
}
function segmentKey(id) { return id === 'steps' ? 'step' : id === 'depths' ? 'depth' : 'angle'; }
function segment(id, values) {
    el(id).replaceChildren();
    for (const val of values) {
        const b = document.createElement('button');
        b.textContent = val + (id === 'angles' ? '°' : ' mm');
        b.value = String(val);
        b.onclick = () => { view[segmentKey(id)] = val; changeView(); };
        el(id).append(b);
    }
}
segment('steps', [2, 5, 10, 50]);
segment('angles', [5, 15]);
segment('depths', [26, 27, 28.5]);
['Roll', 'Pitch', 'Yaw'].forEach((title, i) => {
    const pair = document.createElement('div');
    pair.className = 'pair';
    for (const sign of [-1, 1]) {
        const b = document.createElement('button');
        b.setAttribute('aria-label', title + (sign < 0 ? ' minus' : ' plus'));
        b.textContent = title + (sign < 0 ? '−' : '+');
        b.onclick = () => move('rotate_ee', { axis: 'xyz'[i], angle_rad: sign * view.angle * Math.PI / 180 });
        pair.append(b);
    }
    el('rotate').append(pair);
});
document.querySelectorAll('[data-axis]').forEach(b => {
    b.onclick = () => move('move_delta', { ['d' + b.dataset.axis]: Number(b.dataset.sign) * view.step / 1000, coord: 'world' });
});
el('swap').onclick = () => { if (sources[opposite(view.primary)]) {
    view.primary = opposite(view.primary);
    changeView();
} };
el('swap').onkeydown = e => { if (e.key === 'Enter' || e.key === ' ')
    el('swap').click(); };
const mm = (m) => (m * 1000).toFixed(1);
const xyz = (p) => p.map((m, i) => 'XYZ'[i] + ' ' + mm(m)).join('   ') + ' mm';
function target(s) {
    const pick = s.preview, cam = s.frame.cameras[view.primary];
    if (s.task === 'blind_pick_balls') {
        el('targetLabel').textContent = 'Gripper center';
        el('targetInfo').textContent = xyz(s.frame.centre);
        el('reticle').hidden = el('clear').hidden = true;
        return;
    }
    const cursor = el('reticle');
    cursor.hidden = !(pick && pick.camera === view.primary);
    if (pick && cam) {
        cursor.style.left = (pick.x + .5) * 100 / cam.width + '%';
        cursor.style.top = (pick.y + .5) * 100 / cam.height + '%';
    }
    el('targetLabel').textContent = pick?.surface ? 'Surface Z ' + mm(pick.surface[2]) + ' mm  ·  Hover +' + mm(pick.centre[2] - pick.surface[2]) + ' mm' :
        pick ? 'Hover target · gripper center' : 'Select a target';
    el('targetInfo').classList.toggle('selected', !!pick);
    el('targetInfo').textContent = pick ? xyz(pick.centre) : cam?.selectable ?
        'Click the camera view to preview a hover point.' : s.status === 'READY' ? 'Depth unavailable for this view.' : 'Target selection paused during motion.';
    el('clear').hidden = !pick;
}
function titleFor(item) {
    const p = item.params;
    if (item.action.endsWith('_gripper') && p.position !== undefined)
        return 'Set opening · ' + percent(p.position) + '%';
    switch (item.action) {
        case 'move_delta': return p.drx || p.dry || p.drz ? 'Move · ' + (p.coord === 'ee' ? 'tool' : 'world') + ' rotation' :
            'Move ' + ['x', 'y', 'z'].filter(a => p['d' + a]).map(a => a.toUpperCase() + ' ' + (p['d' + a] > 0 ? '+' : '') + Number(mm(p['d' + a]))).join(' ') + ' mm';
        case 'rotate_ee': return ['Roll', 'Pitch', 'Yaw']['xyz'.indexOf(p.axis)] + ' ' + Math.round(p.angle_rad * 180 / Math.PI) + '°';
        case 'rotate_gripper': return 'Turn ' + Number((p.angle_rad * 180 / Math.PI).toFixed(2)) + '°';
        case 'move_to_point': return 'Move above point';
        case 'open_gripper': return 'Open gripper';
        case 'close_gripper': return p.force_threshold ? 'Close · ' + p.force_threshold + ' mm' : 'Close gripper';
        case 'goto_pose': return p.reference === 'centre' ? 'Move · gripper center' : 'Move · flange';
        case 'reconcile': return 'Verify position';
        default: return item.action;
    }
}
function outcome(item) {
    if (item.status !== 'COMPLETED')
        return item.grip !== undefined && item.action.endsWith('_gripper') ? 'Failed · ' + percent(item.grip) + '%' : 'Failed';
    if (item.action === 'move_delta' && item.centre_delta_m && item.params.coord !== 'ee') {
        const axes = ['dx', 'dy', 'dz'].map((key, i) => item.params[key] ? i : -1).filter(i => i >= 0);
        if (axes.length === 1) {
            const actual = item.centre_delta_m[axes[0]] * 1000;
            return 'Actual ' + (actual > 0 ? '+' : '') + actual.toFixed(1) + ' mm';
        }
    }
    if (item.action === 'close_gripper' || item.action === 'open_gripper') {
        return item.grip === undefined ? 'Actuated' : 'Opening ' + percent(item.grip) + '%';
    }
    return 'Completed';
}
function historyRows(s) {
    const log = el('log');
    log.replaceChildren();
    const append = (name, stat, detail, style) => {
        const node = document.createElement('div');
        node.className = 'entry ' + style;
        const icon = document.createElement('i');
        icon.innerHTML = svg(style === 'pending' ? 'clock' : style === 'failed' ? 'x' : 'check');
        node.append(icon, document.createTextNode(name));
        for (const label of [stat, detail]) {
            const tag = document.createElement('span');
            tag.textContent = label;
            node.append(tag);
        }
        log.append(node);
    };
    if (s.pending)
        append(titleFor(s.pending), 'Running', '…', 'pending');
    for (const item of s.history.slice(0, 3 - (s.pending ? 1 : 0))) {
        const ok = item.status === 'COMPLETED';
        append(titleFor(item), outcome(item), (item.duration_s ?? 0).toFixed(2) + ' s', ok ? '' : 'failed');
    }
    if (log.childElementCount < 3) {
        if (s.frame.tactile)
            append('Scene initialized', 'Ready', '', '');
        else
            append('Scene initialized', 'Seed', String(s.seed), '');
    }
    el('count').textContent = s.command_count + (s.command_count === 1 ? ' action' : ' actions');
}
function lock() {
    const s = current;
    const connected = (replay || online) && !!s?.connected;
    const ready = connected && !sending && s?.status === 'READY';
    for (const b of document.querySelectorAll('#controls button,#clear,#go'))
        b.disabled = !ready;
    for (const input of document.querySelectorAll('#controls input,#controls select'))
        input.disabled = !ready;
    const allow = ready && !!s?.geometry_available;
    field('object').disabled = btn('readObject').disabled = !allow;
    btn('readGrasp').disabled = !allow || !(s?.grasps ?? ['block']).includes(field('object').value.trim());
    btn('reset').disabled = !(connected && !sending && (ready || s?.status === 'FINISHED'));
    for (const id of ['task', 'seed', 'mode', 'load'])
        btn(id).disabled = btn('reset').disabled;
    btn('go').disabled = !ready || !s?.preview;
    btn('recover').hidden = s?.status !== 'UNKNOWN';
    btn('recover').disabled = !connected || sending;
    btn('finish').hidden = !btn('recover').hidden;
    el('field').classList.toggle('stale', !ready);
    el('connection').classList.toggle('good', connected);
    el('connection').querySelector('b').textContent = connected ? 'Connected' : 'Offline';
    el('offline').hidden = connected;
    el('phase').dataset.state = connected ? s.status : 'OFFLINE';
    el('phase').textContent = connected ? s.status : 'Offline';
}
function renderTouch(s, connected) {
    const enabled = s.tactile_mode === 'raw' || s.tactile_mode === 'features';
    const extra = s.tactile_mode === 'features';
    const pads = enabled && connected && s.status !== 'RESETTING' ? s.frame.tactile : undefined;
    el('touch').hidden = !enabled;
    el('features').hidden = !extra;
    el('touch').parentElement.classList.toggle('sensing', enabled);
    el('touchStamp').textContent = pads ? 'GelSight  ·  STEP ' + s.frame.step : 'No current sample';
    for (const [index, side] of ['left', 'right'].entries()) {
        const pad = pads?.[side], image = el(side + 'Pad');
        const url = pad?.png_bytes ? sources[side] : undefined;
        if (!url)
            image.removeAttribute('src');
        else if (image.src !== url)
            image.src = url;
        const depth = pad?.depth_mm;
        el(side + 'Depth').textContent = depth == null ? '—' : depth.toFixed(3) + ' mm';
        for (const row of document.querySelectorAll('#features [data-value]')) {
            const name = row.dataset.value;
            const value = extra ? pad?.[name] : undefined;
            const sign = name.startsWith('marker_shear_') && typeof value === 'number' && value > 0 ? '+' : '';
            row.cells[index + 1].textContent = value == null ? '—' : typeof value === 'boolean' ?
                (value ? 'Yes' : 'No') : sign + value.toFixed(4);
        }
    }
}
function sessionControls(s) {
    const task = s.task ?? 'weight_classify', tasks = s.tasks ?? { weight_classify: 'Weight' };
    el('task').replaceChildren(...Object.entries(tasks).map(([k, v]) => new Option(v, k)));
    field('task').value = task;
    field('mode').value = s.tactile_mode ?? 'off';
    field('seed').value = String(s.seed);
    el('activeTask').textContent = (tasks[task] ?? task) + ' · Seed ' + s.seed + ' · ' + field('mode').value;
    const req = s.request, seq = req?.force_time_sequence;
    el('goal').textContent = seq ? seq.map((v, i) => v + (i % 2 ? ' s' : ' N')).join(' / ') + '  (±' + req.tolerance_N + ' N)' :
        s.goal ?? 'Light: blue  /  Heavy: yellow';
    const names = s.objects ?? ['block', 'blue_plate', 'yellow_plate'];
    el('objects').replaceChildren(...names.map(n => new Option(n, n)));
    field('object').value = names[0] ?? '';
    el('turnTab').hidden = task !== 'bulb_tightening';
    const blind = task === 'blind_pick_balls';
    el('blindView').hidden = !blind;
    el('go').hidden = blind;
    el('field').classList.toggle('blind', blind);
    el('field').title = blind ? '' : 'Click a surface to preview a hover target';
    el('swap').hidden = !s.frame.cameras.wrist;
    el('swap').closest('.visual').classList.toggle('single', el('swap').hidden);
    el('bounds').replaceChildren();
    if (blind && req) {
        for (const [label, values] of [['Box center · XY', req.box_center_m], ['Box size', req.box_size_m],
            ['Rim height', [req.rim_z_m]], ['Bowl center · XY', req.bowl_center_m]]) {
            if (!values || values.some(n => n == null))
                continue;
            const dt = document.createElement('dt'), dd = document.createElement('dd');
            dt.textContent = label;
            dd.textContent = values.map(v => Number(mm(v))).join(' / ') + ' mm';
            el('bounds').append(dt, dd);
        }
    }
}
function paint(s, frames) {
    const previous = current;
    if (s.status === 'SWITCHING')
        switchingSince || (switchingSince = Date.now());
    else if (s.episode_id !== previous?.episode_id)
        switchingSince = 0;
    if (previous && (!s.connected || s.episode_id !== previous.episode_id || s.frame.seq !== previous.frame.seq ||
        s.status !== previous.status))
        confirmDialog.close();
    if (initView || replay || s.episode_id !== previous?.episode_id) {
        // Old recordings and sessions used separate jog and delta panels.
        const panel = s.view.panel === 'pose' || s.view.panel === 'grip' || (s.task === 'bulb_tightening' && s.view.panel === 'turn') ? s.view.panel : 'move';
        view = { ...s.view, panel, depth: s.view.depth ?? 26 };
        initView = false;
        if (!s.frame.cameras[view.primary])
            view.primary = 'head';
        restoreForm(s);
        sessionControls(s);
        if (s.view.form?.object !== undefined)
            field('object').value = String(s.view.form.object);
    }
    current = s;
    sources = s.task === 'blind_pick_balls' ? { ...frames, head: '', wrist: '' } : frames;
    renderTouch(s, s.connected);
    el('gpu').textContent = 'GPU ' + (s.gpu ?? '—');
    el('step').textContent = String(s.frame.step);
    const t = Math.round(s.sim_time_s * 10);
    el('clock').textContent = String(Math.floor(t / 600)).padStart(2, '0') + ':' + String(Math.floor(t / 10) % 60).padStart(2, '0') + '.' + t % 10;
    s.frame.centre.forEach((p, i) => el('m' + 'xyz'[i]).innerHTML = mm(p) + '<small>mm</small>');
    el('grip').innerHTML = percent(s.frame.grip) + '<small>%</small>';
    if (s.note && s.note !== previous?.note)
        toast(s.note);
    showView();
    historyRows(s);
    lock();
}
let key = '';
async function post(path, data) {
    const s = current;
    if (!s || sending || !online || !controller || !s.connected)
        return;
    sending = true;
    lock();
    try {
        const body = { episode_id: s.episode_id, frame_seq: s.frame.seq, ...data };
        const r = await fetch('/api/v1/' + path, { method: 'POST', headers: { 'Content-Type': 'application/json',
                'Authorization': 'Bearer ' + key, 'X-Controller': controller }, body: JSON.stringify(body) });
        if (!r.ok) {
            const msg = (await r.json()).detail;
            toast(typeof msg === 'string' ? msg : 'Invalid request');
        }
        else if (path === 'object_pose' || path === 'grasp_pose' || path === 'plan') {
            const result = await r.json();
            if (current?.episode_id === s.episode_id && current.frame.seq === s.frame.seq && current.status === 'READY' && online) {
                if (path === 'plan')
                    confirmPlan(result, s);
                else if (path === 'grasp_pose') {
                    field('reference').value = 'flange';
                    fillPose(result.position, result.quaternion_wxyz);
                    changeView();
                }
            }
        }
        else if (path === 'switch' && (await r.json()).status === 'SWITCHING') {
            switchingSince || (switchingSince = Date.now());
            return;
        }
        else if (path !== 'preview' && current === s) {
            // Keep input locked until the authoritative server state changes.
            return;
        }
    }
    catch {
        toast('Connection lost. Checking state…');
        ws.close();
        return;
    }
    sending = false;
    lock();
}
function move(action, params = {}) {
    if (current?.status === 'READY')
        void post('actions', { action, params, command_id: crypto.randomUUID() });
}
el('field').onclick = e => {
    if (current?.status !== 'READY')
        return;
    const v = current.frame.cameras[view.primary];
    if (!v?.selectable)
        return;
    const box = imgs[0].getBoundingClientRect(), scale = Math.min(box.width / v.width, box.height / v.height);
    const x = Math.floor((e.clientX - box.left - (box.width - v.width * scale) / 2) / scale);
    const y = Math.floor((e.clientY - box.top - (box.height - v.height * scale) / 2) / scale);
    if (x >= 0 && y >= 0 && x < v.width && y < v.height)
        void post('preview', { camera: view.primary, x, y });
};
btn('clear').onclick = () => void post('preview', { clear: true });
btn('go').onclick = () => move('move_to_point', { preview_id: current?.preview?.id });
btn('open').onclick = () => move('open_gripper');
btn('close').onclick = () => move('close_gripper', { force_threshold: view.depth, use_adaptive_grasp: true });
btn('recover').onclick = () => void post('reconcile', { command_id: crypto.randomUUID() });
const confirmDialog = el('confirm');
// Numeric tools and quick actions share the browser lock and frame checks.
const panels = document.querySelectorAll('[data-panel]');
const fields = document.querySelectorAll('.numeric input,.numeric select');
const clampGrip = (v) => Math.min(1, Math.max(0, v));
const percent = (v) => Number((clampGrip(v) * 100).toFixed(1));
const quatText = (q) => q.map(n => Number(n.toFixed(5))).join('  ');
function fillPose(p, q) {
    ['px', 'py', 'pz'].forEach((id, i) => field(id).value = String(Number((p[i] * 1000).toFixed(3))));
    ['qw', 'qx', 'qy', 'qz'].forEach((id, i) => field(id).value = String(Number(q[i].toFixed(7))));
}
function loadPose(f) {
    const p = field('reference').value === 'centre' ? f.centre : f.position;
    if (p && f.quaternion_wxyz)
        fillPose(p, f.quaternion_wxyz);
}
function readForm() {
    const values = {};
    for (const input of fields) {
        if (input.type !== 'number')
            values[input.id] = input.value;
        else if (input.value !== '')
            values[input.id] = Number(input.value);
    }
    return values;
}
function restoreForm(s) {
    for (const input of fields) {
        if (input instanceof HTMLInputElement)
            input.value = input.defaultValue;
        else
            input.selectedIndex = 0;
    }
    loadPose(s.frame);
    field('opening').value = String(percent(s.frame.grip));
    field('threshold').value = String(view.depth);
    for (const input of fields) {
        if (view.form?.[input.id] !== undefined)
            input.value = String(view.form[input.id]);
    }
}
function renderPanel(s) {
    for (const tab of panels) {
        const name = tab.dataset.panel, selected = name === view.panel;
        tab.setAttribute('aria-pressed', String(selected));
        el(name + 'Panel').hidden = !selected;
    }
    el('assistance').hidden = !s.geometry_used;
    el('geometryMode').textContent = s.geometry_available ? 'Simulator assistance' : 'Queries off';
    const g = s.geometry, info = el('sceneData'), f = s.frame;
    info.classList.toggle('hint', !g);
    if (g) {
        const target = g.kind === 'grasp' ? 'Flange' : 'Origin';
        const bottom = g.centre ? 'Center  ' + xyz(g.centre) : g.bbox_extent ? 'Size    ' + xyz(g.bbox_extent) : 'Size unavailable';
        info.textContent = target + '  ' + xyz(g.position) + '\nWXYZ    ' + quatText(g.quaternion_wxyz) + '\n' + bottom;
        el('geometryMode').textContent = g.object_name + ' · ' + g.kind;
    }
    else
        info.textContent = s.geometry_available ?
            (s.objects ?? ['block', 'blue_plate', 'yellow_plate']).join('  /  ') : 'Scene queries unavailable';
    if (f.position && f.quaternion_wxyz) {
        el('eeData').textContent = 'Flange  ' + xyz(f.position) + '\nWXYZ    ' + quatText(f.quaternion_wxyz);
    }
    el('actualGrip').textContent = 'Measured ' + percent(f.grip) + '%';
    const d = s.history.find(r => r.centre_delta_m && ['move_delta', 'rotate_ee', 'goto_pose', 'move_to_point'].includes(r.action));
    el('measuredDelta').textContent = d?.centre_delta_m ? xyz(d.centre_delta_m) : 'Waiting for a move';
}
panels.forEach(tab => tab.onclick = () => {
    view.panel = tab.dataset.panel;
    changeView();
    lock();
});
for (const input of fields)
    input.onchange = () => changeView();
field('object').oninput = () => lock();
field('reference').onchange = () => {
    const s = current;
    loadPose(s.geometry?.kind === 'grasp' ? s.geometry : s.frame);
    changeView();
};
btn('readEE').onclick = () => { loadPose(current.frame); changeView(); };
btn('readObject').onclick = () => void post('object_pose', { object_name: field('object').value.trim() });
btn('readGrasp').onclick = () => void post('grasp_pose', { object_name: field('object').value.trim() });
btn('zeroDelta').onclick = () => { for (const id of ['dx', 'dy', 'dz', 'drx', 'dry', 'drz'])
    field(id).value = '0'; changeView(); };
btn('useGrip').onclick = () => { field('opening').value = String(percent(current.frame.grip)); changeView(); };
for (const [id, amount] of [['less', -2], ['more', 2]]) {
    btn(id).onclick = () => {
        const input = field('opening');
        input.value = String(percent((Number(input.value) + amount) / 100));
        changeView();
    };
}
function readNumber(id) {
    const value = field(id).value;
    if (!value.trim() || !Number.isFinite(Number(value)))
        throw Error('Enter a value for ' + id);
    return Number(value);
}
function review(id) {
    const s = current;
    if (!s || s.status !== 'READY')
        return;
    try {
        let action, params;
        if (id === 'reviewPose') {
            action = 'goto_pose';
            params = { position: ['px', 'py', 'pz'].map(k => readNumber(k) / 1000),
                quaternion_wxyz: ['qw', 'qx', 'qy', 'qz'].map(readNumber),
                z_approach: readNumber('approach') / 1000, reference: field('reference').value };
        }
        else if (id === 'reviewTurn') {
            action = 'rotate_gripper';
            params = { angle_rad: readNumber('turn') * Math.PI / 180, steps: readNumber('turnSteps') };
            if (field('feed').validity.badInput)
                throw Error('Invalid feed');
            if (field('feed').value !== '')
                params.feed_lead_m = readNumber('feed') / 1000;
        }
        else if (id === 'reviewDelta') {
            action = 'move_delta';
            params = { dx: readNumber('dx') / 1000, dy: readNumber('dy') / 1000, dz: readNumber('dz') / 1000, coord: field('coord').value };
            for (const k of ['drx', 'dry', 'drz']) {
                const v = readNumber(k);
                if (v)
                    params[k] = v;
            }
        }
        else if (id === 'reviewGrip') {
            const position = readNumber('opening') / 100;
            if (Math.abs(position - clampGrip(s.frame.grip)) < .0005)
                throw Error('Already at this opening');
            action = position > clampGrip(s.frame.grip) ? 'open_gripper' : 'close_gripper';
            params = action === 'open_gripper' ? { position } : { position, use_adaptive_grasp: false };
        }
        else {
            action = 'close_gripper';
            params = { force_threshold: readNumber('threshold'), use_adaptive_grasp: true };
        }
        void post('plan', { action, params });
    }
    catch (e) {
        toast(e.message);
    }
}
document.querySelectorAll('.review').forEach(b => b.onclick = () => review(b.id));
function confirmPlan(plan, s) {
    const p = plan.params, lines = [];
    if (plan.frame_seq !== s.frame.seq)
        return;
    if (plan.action === 'move_delta') {
        lines.push((p.coord === 'world' ? 'World' : 'Tool') + ' shift   ' + xyz([p.dx, p.dy, p.dz]));
        if (p.drx || p.dry || p.drz) {
            lines.push('Rotation XYZ   ' + [p.drx || 0, p.dry || 0, p.drz || 0].join('  ') + ' rad');
            if (p.coord === 'world')
                lines.push('World rotation moves the flange around the origin.');
        }
        if (plan.flange && plan.centre)
            lines.push('Flange   ' + xyz(plan.flange), 'Center   ' + xyz(plan.centre));
    }
    else if (plan.action === 'rotate_gripper') {
        lines.push(titleFor(plan), 'Steps  ' + p.steps, p.feed_lead_m === undefined ? 'Rotation only' :
            'Feed   ' + Number((1000 * p.feed_lead_m).toFixed(6)) + ' mm/rev');
    }
    else if (plan.flange && plan.centre) {
        lines.push('Flange   ' + xyz(plan.flange), 'Center   ' + xyz(plan.centre), 'WXYZ     ' + quatText(p.quaternion_wxyz), 'Approach ' + mm(p.z_approach) + ' mm');
    }
    else if (p.position !== undefined) {
        lines.push('Measured opening   ' + percent(s.frame.grip) + '%', 'Target opening     ' + percent(p.position) + '%');
    }
    else
        lines.push('Adaptive close · gel depth ' + p.force_threshold + ' mm');
    el('confirmTitle').textContent = 'Review command';
    el('description').textContent = 'Check the target and clearance before executing.';
    el('planDetails').hidden = false;
    el('planDetails').textContent = lines.join('\n');
    btn('yes').textContent = 'Execute';
    btn('yes').onclick = () => {
        confirmDialog.close();
        if (s.episode_id === current?.episode_id && s.frame.seq === current.frame.seq && current.status === 'READY') {
            move(plan.action, p);
        }
        else
            toast('Frame changed. Review again.');
    };
    confirmDialog.showModal();
}
function confirmCommand(reset) {
    el('planDetails').hidden = true;
    const id = current?.episode_id;
    el('confirmTitle').textContent = reset ? 'Reset this episode?' : 'Finish this task?';
    el('description').textContent = reset ? 'Your recording will be saved. A new episode will start with the same seed.' : 'Motion will stop accepting commands. The host will score the final pose and save the videos.';
    btn('yes').textContent = reset ? 'Reset' : 'Finish task';
    btn('yes').onclick = () => {
        confirmDialog.close();
        if (id === current?.episode_id)
            void post(reset ? 'reset' : 'finish', { command_id: crypto.randomUUID(), ...(reset ? { seed: current?.seed } : {}) });
    };
    confirmDialog.showModal();
}
btn('cancel').onclick = () => confirmDialog.close();
btn('reset').onclick = () => confirmCommand(true);
btn('finish').onclick = () => confirmCommand(false);
btn('load').onclick = () => {
    const s = current, task = field('task').value, tactile_mode = field('mode').value;
    const seed = Number(field('seed').value);
    if (!s || !field('seed').value || !Number.isInteger(seed) || seed < 0 || seed >= 2 ** 32) {
        toast('Enter a seed from 0 to 4294967295');
        return;
    }
    el('confirmTitle').textContent = 'Load a new episode?';
    el('description').textContent = 'The current recording will be saved. Unfinished episodes are not scored.';
    el('planDetails').hidden = false;
    el('planDetails').textContent = (s.tasks?.[task] ?? task) + ' · Seed ' + seed + ' · ' + tactile_mode;
    btn('yes').textContent = 'Load';
    btn('yes').onclick = () => {
        confirmDialog.close();
        if (s.episode_id === current?.episode_id && s.frame.seq === current.frame.seq)
            void post('switch', { task, tactile_mode, seed, command_id: crypto.randomUUID() });
    };
    confirmDialog.showModal();
};
function readPacket(buf) {
    const dv = new DataView(buf), cut = 8 + dv.getUint32(0), split = cut + dv.getUint32(4);
    const state = JSON.parse(new TextDecoder().decode(buf.slice(8, cut)));
    // Preserve the original two JPEGs. Lossless fingertip PNGs follow the wrist.
    const pads = state.frame.tactile;
    const right = buf.byteLength - (pads?.right.png_bytes ?? 0);
    const left = right - (pads?.left.png_bytes ?? 0);
    const src = (start, end, type = 'image/jpeg') => end > start ?
        URL.createObjectURL(new Blob([buf.slice(start, end)], { type })) : '';
    return [state, { head: src(cut, split), wrist: src(split, left),
            left: src(left, right, 'image/png'), right: src(right, buf.byteLength, 'image/png') }];
}
function connect() {
    if (!key) {
        el('offline').textContent = 'Open the session link from the server';
        lock();
        return;
    }
    ws = new WebSocket('ws://' + location.host + '/api/v1/stream');
    ws.binaryType = 'arraybuffer';
    ws.onopen = () => { ws.send(key); lastPing = Date.now(); };
    ws.onmessage = e => {
        lastPing = Date.now();
        if (typeof e.data === 'string') {
            const msg = JSON.parse(e.data);
            if (msg.controller) {
                controller = msg.controller;
                initView = true;
            }
            return;
        }
        const prev = sources;
        online = true;
        sending = false;
        paint(...readPacket(e.data));
        for (const u of Object.values(prev))
            if (u)
                URL.revokeObjectURL(u);
    };
    ws.onclose = e => {
        online = false;
        controller = '';
        lock();
        confirmDialog.close();
        if (current)
            renderTouch(current, false);
        el('offline').textContent = e.code === 4401 ? 'Session expired. Open the new server link.' :
            e.code === 4409 ? 'Another window has control. Retrying…' :
                switchingSince ? (Date.now() - switchingSince > 960000 ? 'Startup delayed or failed. Check server logs.' : 'Loading simulation…') : 'Reconnecting…';
        if (e.code !== 4401)
            setTimeout(connect, 1500);
    };
}
if (!replay) {
    const countInteraction = () => {
        if (current && online && ws.readyState === 1)
            ws.send(JSON.stringify({ interaction: true, episode_id: current.episode_id }));
    };
    document.addEventListener('click', e => {
        if (e.target.closest('button:enabled,#swap') ||
            (e.target.closest('#field') && current?.frame.cameras[view.primary]?.selectable))
            countInteraction();
    }, true);
    document.addEventListener('change', countInteraction, true);
    key = location.hash.slice(1) || sessionStorage.getItem('capxKey') || '';
    if (key)
        sessionStorage.setItem('capxKey', key);
    history.replaceState(null, '', location.pathname);
    connect();
    setInterval(() => { if (ws?.readyState === 1 && Date.now() - lastPing > 6000) {
        online = false;
        lock();
        ws.close();
    } }, 1000);
}
