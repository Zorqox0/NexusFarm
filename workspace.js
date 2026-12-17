const en = document.documentElement.lang === 'en',
  t = (fr, us) => (en ? us : fr);
const events = [],
  perf = new Map(),
  failures = new Map();
let group = '',
  dragged = '',
  lastRepair = 0,
  repairCount = 0;
function download(name, data) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }),
  );
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
}
const tiers = [
  ['smart', t('Intelligent', 'Smart')],
  ['ultra', 'Ultra Eco · 360 px / 5 fps'],
  ['eco', 'Eco · 480 px / 15 fps'],
  ['balanced', t('Équilibré', 'Balanced') + ' · 720 px / 30 fps'],
  ['pro', 'Performance · 1080 px / 60 fps'],
];
function applyWorkspace() {
  const root = document.documentElement;
  root.dataset.theme = config.theme;
  root.style.setProperty('--mint', config.accent);
  root.classList.toggle('still', !config.motion);
  root.classList.toggle('collapsed', !config.sidebar);
  $('lang').value = config.language;
  $('side').setAttribute('aria-pressed', String(config.sidebar));
  $('tier').value = config.tier;
  if (!Object.hasOwn(config.groups, group)) group = '';
  $('collection').replaceChildren(
    new Option(t('Tous les groupes', 'All groups'), ''),
    ...Object.keys(config.groups).map((k) => new Option(k, k)),
  );
  $('collection').value = group;
}
function setupWorkspace() {
  const hdr = document.querySelector('header');
  hdr.insertAdjacentHTML(
    'beforeend',
    '<select id="lang" aria-label="Language"><option value="auto">Auto</option><option value="fr">FR</option><option value="en">EN</option></select>',
  );
  $('lang').onchange = async () => {
    if (await persist({ language: $('lang').value })) location.reload();
  };
  const bar = document.createElement('div');
  bar.className = 'toolstrip';
  bar.innerHTML =
    '<select id="collection" aria-label="Groups"></select><button id="manage">' +
    t('Groupes', 'Groups') +
    '</button><select id="tier" aria-label="Video">' +
    tiers
      .map(([k, v]) => '<option value="' + k + '">' + v + '</option>')
      .join('') +
    '</select><button id="bench">' +
    icon('pulse') +
    ' Benchmark</button><button id="inbox">' +
    t('Activité', 'Activity') +
    '</button><button id="look">' +
    t('Apparence', 'Appearance') +
    '</button><button id="expand">' +
    icon('open') +
    t('Plein écran', 'Full screen') +
    '</button><button id="side">' +
    t('Panneau', 'Panel') +
    '</button>';
  document.querySelector('.layout').before(bar);
  $('side').onclick = () => persist({ sidebar: !config.sidebar });
  $('tier').onchange = () => persist({ tier: $('tier').value });
  $('collection').onchange = () => {
    group = $('collection').value;
    render();
  };
  $('manage').onclick = groupsDialog;
  $('look').onclick = appearance;
  $('bench').onclick = benchmark;
  $('expand').onclick = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch (e) {
      log(e.message);
    }
  };
  $('inbox').onclick = () => {
    modal(
      t('Centre de notifications', 'Notifications'),
      '<button id="saveLog">' +
        t('Exporter le journal', 'Export log') +
        '</button><p>' +
        t(
          'Les messages peuvent inclure des chemins locaux.',
          'Messages may include local paths.',
        ) +
        '</p><div id="archive"></div>',
    );
    $('archive').textContent =
      events.join('\n\n') || t('Aucun événement', 'No events');
    $('saveLog').onclick = () => download('NexusFarm-log.json', events);
  };
}
function appearance() {
  modal(
    t('Personnalisation', 'Personalization'),
    selectField(
      'theme',
      t('Thème', 'Theme'),
      [
        ['dark', t('Sombre', 'Dark')],
        ['light', t('Clair', 'Light')],
        ['amoled', 'AMOLED'],
      ],
      config.theme,
    ) +
      selectField(
        'accent',
        t('Accent', 'Accent'),
        [
          ['#66efcb', 'Mint'],
          ['#78b7ff', 'Azure'],
          ['#c4a4ff', 'Violet'],
          ['#ffbd77', 'Amber'],
        ],
        config.accent,
      ) +
      selectField(
        'zoom',
        'Zoom',
        [
          ['small', 'S'],
          ['normal', 'M'],
          ['large', 'L'],
        ],
        config.size,
      ) +
      '<label class="tick"><input id="motion" type="checkbox" ' +
      (config.motion ? 'checked' : '') +
      '>Animations</label><label class="tick"><input id="repairAuto" type="checkbox" ' +
      (config.autoRepair ? 'checked' : '') +
      '>' +
      t('Reconnexion ADB automatique', 'Automatic ADB reconnect') +
      '</label><button class="primary wide" id="appearanceSave">' +
      t('Enregistrer', 'Save') +
      '</button><hr><button id="backup">' +
      t('Exporter mes réglages', 'Export settings') +
      '</button> <button id="restore">' +
      t('Restaurer', 'Restore') +
      '</button><input id="restoreFile" type="file" accept=".json" hidden>',
  );
  $('appearanceSave').onclick = async () => {
    if (
      await persist({
        theme: $('theme').value,
        accent: $('accent').value,
        size: $('zoom').value,
        motion: $('motion').checked,
        autoRepair: $('repairAuto').checked,
      })
    )
      $('modal').close();
  };
  $('backup').onclick = () =>
    download('NexusFarm-settings.json', { version: 6, settings: config });
  $('restore').onclick = () => $('restoreFile').click();
  $('restoreFile').onchange = async (e) => {
    try {
      const file = e.target.files[0];
      if (!file || file.size > 30000) throw Error('JSON ≤ 30 KB');
      const data = JSON.parse(await file.text());
      if (data.version !== 6 || !data.settings)
        throw Error('Nexus Farm 0.6 JSON');
      if (
        confirm(
          t('Remplacer les réglages actuels ?', 'Replace current settings?'),
        ) &&
        (await persist(data.settings))
      )
        location.reload();
    } catch (e) {
      alert(e.message);
    }
  };
}
function connectCard(c) {
  const el = c.el;
  el.draggable = true;
  el.ondragstart = (e) => {
    dragged = c.name;
    e.dataTransfer.setData('text/plain', c.name);
  };
  el.ondragend = () => (dragged = '');
  el.ondragover = (e) => {
    e.preventDefault();
    el.classList.add('landing');
  };
  el.ondragleave = () => el.classList.remove('landing');
  el.ondrop = async (e) => {
    e.preventDefault();
    el.classList.remove('landing');
    const f = e.dataTransfer.files[0];
    if (f && c.row.id) {
      if (
        confirm(
          t('Copier dans Téléchargements sur ', 'Copy to Downloads on ') +
            c.name +
            ' ?',
        )
      )
        try {
          log((await api('push', c.row, f)).path);
        } catch (x) {
          log(x.message);
        }
      return;
    }
    if (!dragged || c.name === dragged) return;
    let names = matches().map((r) => r.name);
    const idx = names.indexOf(c.name);
    names = names.filter((x) => x !== dragged);
    names.splice(idx, 0, dragged);
    await persist({ order: [...new Set([...names, ...config.order])] });
  };
}
function deviceTools() {
  const r = current();
  modal(
    display(r),
    '<p>' +
      t('Rotation de l’écran', 'Screen rotation') +
      '</p><div class="actions">' +
      ['free', '0', '1', '2', '3']
        .map(
          (x, i) =>
            '<button data-rot="' +
            x +
            '">' +
            (i ? 90 * (i - 1) + '°' : 'Auto') +
            '</button>',
        )
        .join('') +
      '</div><p>' +
      t(
        'Glisse un fichier sur une fiche pour le copier dans Téléchargements.',
        'Drop a file on a card to copy it to Downloads.',
      ) +
      '</p><textarea id="pasteBox" maxlength="256" placeholder="ASCII · 256 max"></textarea><div class="actions"><button id="readClip">' +
      t('Lire le presse-papiers', 'Read clipboard') +
      '</button><button id="pasteSend">' +
      t('Envoyer au champ actif', 'Send to active field') +
      '</button></div><button class="danger wide" id="restartPhone">' +
      t('Redémarrer Android', 'Restart Android') +
      '</button>',
  );
  const act = async (op, data) => {
    try {
      await api(op, { ...r, ...data });
      $('modal').close();
      log(r.name + ' · OK');
      refresh(true);
    } catch (e) {
      alert(e.message);
    }
  };
  document
    .querySelectorAll('[data-rot]')
    .forEach(
      (x) => (x.onclick = () => act('rotate', { rotation: x.dataset.rot })),
    );
  $('readClip').onclick = async () => {
    try {
      $('pasteBox').value = await navigator.clipboard.readText();
    } catch (e) {
      alert(e.message);
    }
  };
  $('pasteSend').onclick = () => act('paste', { text: $('pasteBox').value });
  $('restartPhone').onclick = () => {
    if (confirm(t('Redémarrer ', 'Restart ') + r.name + ' ?'))
      act('reboot', { confirm: true });
  };
}
function groupsDialog() {
  const roster = rows.slice();
  modal(
    t('Gestion des groupes', 'Manage groups'),
    '<input id="groupName" maxlength="36" placeholder="' +
      t('Nom du groupe', 'Group name') +
      '"><div class="devices">' +
      roster
        .map(
          (r, i) =>
            '<label class="tick"><input type="checkbox" value="' +
            i +
            '" ' +
            ((
              group
                ? config.groups[group].includes(r.name)
                : r.name === selected
            )
              ? 'checked'
              : '') +
            '>' +
            esc(display(r)) +
            ' · ' +
            label(r) +
            '</label>',
        )
        .join('') +
      '</div><div class="actions"><button id="groupSave">' +
      t('Enregistrer', 'Save') +
      '</button><button id="groupDelete">' +
      t('Supprimer le groupe', 'Delete group') +
      '</button></div><hr><div class="actions"><button id="batchStart" class="primary">' +
      t('Démarrage progressif', 'Staggered start') +
      '</button><button id="batchStop">' +
      t('Arrêter', 'Stop') +
      '</button><button id="batchApk">' +
      t('Installer APK', 'Install APK') +
      '</button></div><input hidden type="file" id="package" accept=".apk"><pre id="batchResult"></pre>',
  );
  $('groupName').value = group;
  const choices = () =>
    Array.from(
      document.querySelectorAll('.devices input:checked'),
      (x) => roster[+x.value],
    );
  $('groupSave').onclick = async () => {
    const name = $('groupName').value.trim();
    if (!name || !choices().length)
      return alert(t('Nom et sélection requis', 'Name and selection required'));
    if (
      await persist({
        groups: { ...config.groups, [name]: choices().map((x) => x.name) },
      })
    ) {
      group = name;
      applyWorkspace();
      render();
      $('modal').close();
    }
  };
  $('groupDelete').disabled = !group;
  $('groupDelete').onclick = async () => {
    let groups = { ...config.groups };
    delete groups[group];
    if (await persist({ groups })) $('modal').close();
  };
  const out = $('batchResult');
  async function batch(op, file) {
    const chosen = choices().filter((x) =>
      op === 'start' ? !x.id && !x.boot : x.id,
    );
    if (
      !chosen.length ||
      !confirm(
        (file?.name || op) +
          ' · ' +
          chosen.map((x) => x.name).join(', ') +
          ' ?',
      )
    )
      return;
    const controls = [
      ...document.querySelectorAll('#modal input,#modal .actions button'),
    ];
    controls.forEach((b) => (b.disabled = true));
    out.textContent = '';
    try {
      for (const r of chosen) {
        if (!out.isConnected || !$('modal').open) break;
        try {
          if (
            op === 'start' &&
            (!stats.total ||
              stats.total - stats.ram < allocation(r).ram / 1024 + 1.5)
          )
            throw Error(
              t(
                'Marge mémoire insuffisante ou inconnue',
                'Insufficient or unknown RAM headroom',
              ),
            );
          await api(op, { ...r, ...allocation(r) }, file);
          out.textContent += r.name + ' · OK\n';
          if (op === 'start') {
            for (let i = 0; i < 45; i++) {
              await sleep(2000);
              if (!out.isConnected || !$('modal').open) return;
              await refresh(true);
              if (rows.some((x) => x.name === r.name && x.id)) break;
            }
            if (!rows.some((x) => x.name === r.name && x.id))
              throw Error(t('Démarrage à vérifier', 'Check startup'));
          }
        } catch (e) {
          out.textContent += r.name + ' · ' + e.message + '\n';
          log(e.message);
          if (op === 'start') break;
        }
      }
    } finally {
      controls.forEach((x) => (x.disabled = false));
      refresh(true);
    }
  }
  $('batchStart').onclick = () => batch('start');
  $('batchStop').onclick = () => batch('stop');
  $('batchApk').onclick = () => $('package').click();
  $('package').onchange = (e) => {
    let f = e.target.files[0];
    if (f && /\.apk$/i.test(f.name) && f.size <= 512 * 1024 ** 2)
      batch('apk', f);
  };
}
function health() {
  const offline = issues.some((x) => x.state === 'offline');
  if (!offline) repairCount = 0;
  if (
    config.autoRepair &&
    offline &&
    !repairing &&
    Date.now() - lastRepair > 30000 &&
    repairCount < 2
  ) {
    lastRepair = Date.now();
    repairCount++;
    reconnect();
  }
  for (const r of rows) {
    if (r.state === 'waiting' && !failures.has(r.name)) {
      log(display(r) + ' · ' + t('Démarrage bloqué ?', 'Startup stalled?'));
      failures.set(r.name, true);
    }
    if (r.id) failures.delete(r.name);
  }
  if (samples.length > 12) {
    const recent = samples.slice(-12).map((x) => x.mem);
    if (
      recent.every((v, i) => v != null && (!i || v >= recent[i - 1])) &&
      recent[11] - recent[0] > 80 &&
      !failures.has('mem')
    ) {
      log(
        t(
          'Hausse continue de mémoire du serveur à vérifier',
          'Check sustained server memory growth',
        ),
      );
      failures.set('mem', true);
    }
  }
}
function benchmark() {
  modal(
    'Benchmark',
    '<div id="pidBody"><div class="charts">' +
      ['CPU', 'RAM', 'GPU']
        .map(
          (id) =>
            '<div><small>' +
            id +
            '</small><b id="val' +
            id +
            '">—</b><svg class="spark" id="bench' +
            id +
            '" viewBox="0 0 104 32"></svg></div>',
        )
        .join('') +
      '</div><p id="capacity"></p><p id="suggest"></p><div id="measure"></div><p>' +
      t(
        'GPU maximal des processus suivis. Délai du serveur au rendu, hors encodage Android. Les tirets indiquent les mesures indisponibles.',
        'Peak GPU across monitored processes. Server-to-render delay excludes Android encoding. Dashes indicate missing data.',
      ) +
      '</p><button class="wide" id="recordBench">' +
      t('Mesurer pendant 15 s', 'Measure for 15 s') +
      '</button><div id="benchResults"></div></div>',
  );
  const el = $('pidBody'),
    run = $('recordBench'),
    history = [[], [], []],
    valid = () => el.isConnected && $('modal').open;
  let recording = null;
  const avg = (a) => {
    const b = a.filter(Number.isFinite);
    return b.length
      ? Math.round((b.reduce((x, y) => x + y, 0) / b.length) * 10) / 10
      : '—';
  };
  run.onclick = () => {
    recording = { at: Date.now(), tier: config.tier, values: [] };
    run.disabled = true;
  };
  async function tick() {
    if (!valid()) return;
    if (!document.hidden)
      try {
        const [data, system] = await Promise.all([
          api('processes'),
          api('list'),
        ]);
        if (!valid()) return;
        const s = system.stats,
          free = s.total - s.ram,
          gpus = data.rows.map((x) => x.gpu).filter(Number.isFinite);
        const values = [
          s.cpu,
          s.total ? (100 * s.ram) / s.total : null,
          gpus.length ? Math.max(...gpus) : null,
        ];
        ['CPU', 'RAM', 'GPU'].forEach((id, i) => {
          const v = values[i];
          put($('val' + id), v == null ? '—' : Math.round(v) + ' %');
          graph('bench' + id, history[i], v);
        });
        put(
          $('capacity'),
          t(
            'Estimation RAM seule · appareils supplémentaires ',
            'RAM-only estimate · extra devices ',
          ) +
            (Number.isFinite(free)
              ? Math.max(
                  0,
                  Math.floor(
                    (free - 3.5) /
                      ((current() ? allocation(current()).ram : 2048) / 1024 +
                        0.6),
                  ),
                )
              : '—'),
        );
        put(
          $('suggest'),
          free < 3.5 || s.cpu >= 85
            ? t(
                'Profil recommandé · Ultra Eco',
                'Suggested profile · Ultra Eco',
              )
            : t('Profil recommandé · Intelligent', 'Suggested profile · Smart'),
        );
        const phone = order
          .filter((c) => c.stream)
          .sort(
            (a, b) => Number(b.name === selected) - Number(a.name === selected),
          )
          .map((c) => ({ name: c.name, ...perf.get(c.name) }));
        $('measure').innerHTML = phone
          .map(
            (r) =>
              '<p>' +
              esc(r.name) +
              ' · ' +
              data.rows
                .filter((x) => x.avd === r.name)
                .map(
                  (x) =>
                    'PID ' +
                    x.pid +
                    ' · ' +
                    (x.cpu ?? '—') +
                    '% CPU · ' +
                    (x.ram ?? '—') +
                    ' MB · ' +
                    (x.gpu ?? '—') +
                    '% GPU · ',
                )
                .join('') +
              (r.fps ?? '—') +
              ' fps · ' +
              (r.delay ?? '—') +
              ' ms</p>',
          )
          .join('');
        if (recording) {
          recording.values.push([
            ...values,
            ...[phone[0]?.fps, phone[0]?.delay],
          ]);
          let seconds = Math.ceil((15000 - Date.now() + recording.at) / 1000);
          run.textContent = Math.max(0, seconds) + ' s';
          if (seconds <= 0) {
            let a = [0, 1, 2, 3, 4].map((i) =>
              avg(recording.values.map((v) => v[i])),
            );
            benchRuns.unshift(
              recording.tier +
                ' · CPU ' +
                a[0] +
                '% · RAM ' +
                a[1] +
                '% · GPU ' +
                a[2] +
                '% · ' +
                a[3] +
                ' fps · ' +
                a[4] +
                ' ms',
            );
            recording = null;
            run.disabled = false;
            run.textContent = t('Nouvel essai', 'Run again');
          }
        }
        $('benchResults').innerHTML = benchRuns
          .slice(0, 6)
          .map((x) => '<p>' + esc(x) + '</p>')
          .join('');
      } catch (e) {
        if (valid()) put($('suggest'), e.message);
      }
    if (valid()) setTimeout(tick, 2000);
  }
  tick();
}
const benchRuns = [];
