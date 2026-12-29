(() => {
  'use strict';
  const get = id => document.getElementById(id);
  const dom = (tag, text = '', cls = '') => { const n = document.createElement(tag); n.textContent = text; n.className = cls; return n; };
  const shell = dom('div', '', 'fleet-shell'), rail = dom('aside', '', 'fleet-rail'), main = dom('main', '', 'fleet-main');
  const brand = dom('p', '', 'fleet-brand'); brand.append(dom('span', 'M'), 'MC Fleet');
  const nav = dom('nav', '', 'fleet-nav'); nav.setAttribute('aria-label', 'Dashboard sections');
  rail.append(brand, dom('div', 'Workspace', 'fleet-caption'), nav);
  const hero = dom('header', '', 'fleet-hero'), title = dom('h1', 'Server overview'), subtitle = dom('p', 'Manage your Minecraft servers from one workspace.');
  hero.append(dom('div', 'Minecraft control panel', 'fleet-eyebrow'), title, subtitle);
  const actions = dom('div', '', 'fleet-actions'); actions.append(get('refresh'), get('logout'));
  const overview = dom('div'), addons = dom('div'); overview.append(get('servers'));
  const login = get('login'); login.querySelector('button').classList.add('fleet-primary');
  document.querySelector('body > h1')?.remove();
  main.append(hero, login, actions, get('message'), overview, addons); shell.append(rail, main); document.body.prepend(shell);
  let page = 'overview', revision = 0, selected = '';
  const tabs = {overview: 'Overview', mods: 'Mods', plugins: 'Plugins'};
  const buttons = {};
  function button(text, parent, action, primary = false) {
    const b = dom('button', text, primary ? 'fleet-primary' : ''); b.type = 'button';
    b.addEventListener('click', action); parent.append(b); return b;
  }
  for (const [view, label] of Object.entries(tabs)) buttons[view] = button(label, nav, () => select(view));
  function select(view) {
    page = view; revision++; addons.replaceChildren();
    for (const [key, value] of Object.entries(buttons)) value.setAttribute('aria-pressed', String(key === view));
    title.textContent = view === 'overview' ? 'Server overview' : tabs[view];
    subtitle.textContent = view === 'overview' ? 'Manage your Minecraft servers from one workspace.' : 'Choose a server. Stop it before changing add-ons.';
    overview.hidden = view !== 'overview'; addons.hidden = view === 'overview';
    if (view !== 'overview' && login.hidden) initialize(view, revision);
  }
  new MutationObserver(() => { if (!login.hidden) select('overview'); else if (page !== 'overview') select(page); }).observe(login, {attributes: true, attributeFilter: ['hidden']});
  for (const view of ['mods', 'plugins']) buttons[view].addEventListener('click', () => { if (!login.hidden) get('user').focus(); });
  select('overview');
  async function api(body) { return call('/api/addons', body); }
  async function initialize(kind, starting) {
    const board = dom('section'), controls = dom('div', '', 'fleet-fields'), status = dom('p', '', 'fleet-addon-status'), list = dom('div');
    status.setAttribute('role', 'status'); const pick = dom('select'), pickLabel = dom('label', 'Server'); pickLabel.append(pick); controls.append(pickLabel);
    board.append(controls, status, list); addons.replaceChildren(board);
    let turn = 0;
    try {
      const fleet = await call('/api/servers'); if (starting !== revision) return;
      for (const s of fleet.servers) { const o = dom('option', s.name); o.value = s.name; pick.append(o); }
      if (!pick.options.length) { status.textContent = 'No configured servers.'; return; }
      if (fleet.servers.some(s => s.name === selected)) pick.value = selected;
      pick.addEventListener('change', () => render()); button('Refresh list', controls, () => render()); await render();
    } catch (e) { status.textContent = e.message; }
    async function render(message = '') {
      const stamp = ++turn, server = pick.value; selected = server; list.replaceChildren(); status.textContent = message || 'Loading add-ons…';
      const body = (action, extra = {}) => ({server, kind, action, ...extra});
      try {
        const data = await api(body('list')); if (starting !== revision || stamp !== turn) return;
        status.textContent = message || `Loader: ${data.loader}`;
        const fields = dom('div', '', 'fleet-fields'), label = dom('label', 'Local JAR (up to 24 MiB)'), upload = dom('input');
        upload.type = 'file'; upload.accept = '.jar'; label.append(upload); fields.append(label); list.append(fields);
        function job(text, parent, task, primary = false) {
          const b = button(text, parent, async () => {
            b.disabled = true;
            try { const result = await task(); if (result && starting === revision && stamp === turn) await render(result.message); }
            catch (e) { if (starting === revision && stamp === turn) status.textContent = e.message; }
            finally { b.disabled = false; }
          }, primary);
        }
        job('Upload JAR', fields, async () => {
          const file = upload.files[0]; if (!file || file.size > 24 * 1024 * 1024) throw Error('Choose a JAR no larger than 24 MiB.');
          if (!/^[A-Za-z0-9][A-Za-z0-9._+()-]{0,160}\.jar$/.test(file.name)) throw Error('Rename the file using only basic ASCII characters.');
          if (!confirm(`Upload ${file.name} to ${server}? Only install trusted files.`)) return;
          const r = await fetch('/api/addons/upload', {method:'POST', body:file, headers:{'Content-Type':'application/octet-stream','X-Fleet-Server':server,'X-Addon-Kind':kind,'X-Addon-Name':file.name}});
          const d = await r.json(); if (r.status === 401) signedOut(); if (!r.ok) throw Error(d.error || 'Upload failed'); return d;
        }, true);
        if (kind === 'mods') {
          const remote = dom('div', '', 'fleet-fields'), pLabel = dom('label', 'Modrinth project ID or slug'), versionLabel = dom('label', 'Minecraft version');
          const project = dom('input'), version = dom('input'); project.maxLength = 101; version.maxLength = 40; pLabel.append(project); versionLabel.append(version); remote.append(pLabel, versionLabel); list.append(remote);
          job('Install from Modrinth', remote, async () => {
            const name = project.value.trim(), value = version.value.trim(); if (!name || !value) throw Error('Enter the project and your server’s Minecraft version.');
            if (!confirm(`Install ${name} on ${server}?`)) return;
            return api(body('modrinth', {name, version:value}));
          });
        }
        if (!data.items.length) list.append(dom('p', 'No add-ons found.'));
        for (const item of data.items) {
          const row = dom('div', '', 'fleet-row'), info = dom('div'), controls = dom('div', '', 'fleet-actions');
          info.append(dom('strong', item.name), dom('small', `${item.enabled ? 'Enabled' : 'Disabled'} · ${(item.size / 1024).toFixed(1)} KiB`)); row.append(info, controls); list.append(row);
          job(item.enabled ? 'Disable' : 'Enable', controls, () => api(body(item.enabled ? 'disable' : 'enable', {name:item.name})));
          job('Remove', controls, () => confirm(`Delete ${item.name} from ${server}?`) ? api(body('remove', {name:item.name})) : undefined);
        }
      } catch (e) { if (starting === revision && stamp === turn) status.textContent = e.message; }
    }
  }
})();
