{
  const cat = JSON.parse(document.getElementById('catalog').textContent);
  const $ = id => document.getElementById(id);
  const form = $('builder');

  const setup = channel => `SET allow_extension_repositories = 'allowed';
CREATE EXTENSION REPOSITORY ${cat.names[channel]}
  WITH PREFIX 'https://${cat.hosts[channel]}/${channel}';`;

  const sql = (name, channel, version) => {
    const repo = cat.names[channel];
    const pin = version ? ` VERSION '${version}'` : '';
    return [...cat.extensions[name].requires, name]
      .map(n => `INSTALL ${n} FROM ${repo}${n === name ? pin : ''};\nLOAD ${n} FROM ${repo};`).join('\n');
  };

  const update = changed => {
    const name = $('b-ext') ? $('b-ext').value : form.dataset.ext;
    const ext = cat.extensions[name];
    const channel = $('b-ch');
    for (const o of channel.options) o.disabled = !ext[o.value].length;
    let note = '';
    if (!ext[channel.value].length) {
      channel.value = channel.value === 'stable' ? 'nightly' : 'stable';
      note = `${name} has no ${channel.value === 'stable' ? 'nightly build' : 'release'} yet, so this is the ${channel.value} one.`;
    }
    if (changed !== 'b-ver') {
      $('b-ver').replaceChildren(new Option('the latest version', ''), ...ext[channel.value].map(v => new Option(v, v)));
    }
    if (ext.requires.length) note += `${note ? ' ' : ''}${name} needs ${ext.requires.join(' and ')}, so that is loaded first.`;
    $('b-note').textContent = note;
    $('b-setup').textContent = setup(channel.value);
    $('b-sql').textContent = sql(name, channel.value, $('b-ver').value);
  };

  if (form) {
    form.addEventListener('submit', e => e.preventDefault());
    form.addEventListener('change', e => update(e.target.id));
    update('');
  }

  for (const button of document.querySelectorAll('.copy')) {
    button.addEventListener('click', async () => {
      const pre = button.previousElementSibling;
      try {
        await navigator.clipboard.writeText(pre.textContent);
        button.textContent = 'Copied';
      } catch {
        getSelection().selectAllChildren(pre);
        button.textContent = 'Selected';
      }
      setTimeout(() => { button.textContent = 'Copy'; }, 1600);
    });
  }
}
