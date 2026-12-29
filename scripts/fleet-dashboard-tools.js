function attachFleetTools(card, server) {
  const details = document.createElement('details');
  const heading = document.createElement('summary');
  heading.textContent = 'Server tools';
  const panel = document.createElement('div');
  const status = document.createElement('p');
  status.setAttribute('role', 'status');
  details.append(heading, status, panel);
  card.append(details);
  const request = (kind, extra = {}) => call('/api/fleet-tools', {server, kind, ...extra});
  function button(label, parent, action) {
    const control = document.createElement('button');
    control.type = 'button';
    control.textContent = label;
    control.onclick = async () => {
      control.disabled = true;
      try { await action(); } catch (error) { status.textContent = error.message; }
      finally { control.disabled = false; }
    };
    parent.append(control);
  }
  async function render() {
    panel.replaceChildren();
    try {
      const data = await request('inspect');
      if (!data.backup && !data.players) panel.textContent = 'No additional tools for your role.';
      if (data.backup) {
        const label = document.createElement('label');
        const time = document.createElement('input');
        time.type = 'time';
        time.value = data.schedule?.time ?? '';
        label.append('Daily backup time (UTC) ', time);
        panel.append(label);
        const last = document.createElement('p');
        last.textContent = data.schedule?.last ? `Last scheduled backup: ${data.schedule.last.state}` : 'No recorded scheduled backup yet.';
        panel.append(last);
        const update = async value => {
          const result = await request('schedule', {time: value});
          status.textContent = result.message;
          await render();
        };
        button('Save daily backup', panel, async () => {
          if (!time.value) throw Error('Choose a UTC time first.');
          await update(time.value);
        });
        if (data.schedule) button('Remove schedule', panel, () => update(''));
      }
      if (data.players) {
        const label = document.createElement('label');
        const input = document.createElement('input');
        input.maxLength = 16;
        label.append('Minecraft player name ', input);
        panel.append(label);
        for (const [operation, text, verify] of [
          ['players', 'List online players', false], ['whitelist-list', 'List whitelist', false],
          ['allow', 'Add to whitelist', false], ['unallow', 'Remove from whitelist', true],
          ['whitelist-on', 'Enable whitelist', true], ['whitelist-off', 'Disable whitelist', true],
          ['op', 'Grant OP', true], ['deop', 'Remove OP', true], ['kick', 'Kick player', true]
        ]) button(text, panel, async () => {
          const name = input.value.trim();
          if (verify && !confirm(`${text} ${name} on ${server}?`)) return;
          const result = await request('player', {operation, name});
          status.textContent = result.message;
        });
      }
    } catch (error) { status.textContent = error.message; }
  }
  details.addEventListener('toggle', () => { if (details.open) render(); });
}
