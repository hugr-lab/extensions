{
  const cat = JSON.parse(document.getElementById('catalog').textContent);
  const $ = id => document.getElementById(id);
  const form = $('builder');
  const LATEST = 'the latest version';

  const setup = channel => `SET allow_extension_repositories = 'allowed';
CREATE EXTENSION REPOSITORY ${cat.names[channel]}
  WITH PREFIX 'https://${cat.hosts[channel]}/${channel}';`;

  const sql = (name, source, version) => {
    const repo = cat.names[source] ?? source;
    const load = source === 'community' ? '' : ` FROM ${repo}`;
    const pin = version ? ` VERSION '${version}'` : '';
    return [...cat.extensions[name].requires, name]
      .map(n => `INSTALL ${n} FROM ${repo}${n === name ? pin : ''};\nLOAD ${n}${load};`).join('\n');
  };

  let wanted = form ? $('b-ch').value : ''; // the repository last chosen by hand

  const update = changed => {
    const name = $('b-ext') ? $('b-ext').value : form.dataset.ext;
    const ext = cat.extensions[name];
    const source = $('b-ch');
    const notes = [];
    if (changed === 'b-ch') wanted = source.value;
    if (changed === 'b-ext') {
      source.value = ext.sources[wanted] ? wanted : Object.keys(ext.sources)[0];
      if (source.value !== wanted) {
        notes.push(`${name} is not in ${cat.names[wanted] ?? wanted} yet, so this is ${source.selectedOptions[0].text}.`);
      }
    }
    for (const o of source.options) o.disabled = !ext.sources[o.value];
    if (changed !== 'b-ver') {
      $('b-ver').replaceChildren(...ext.sources[source.value].map(v => new Option(v || LATEST, v)));
    }
    const version = $('b-ver').value;
    if (ext.requires.length) notes.push(`${name} needs ${ext.requires.join(' and ')}, so that is loaded first.`);
    if (version.includes('-')) {
      notes.push(`${version} is a release candidate. UPDATE EXTENSIONS ${ext.released
        ? 'replaces it with the last release' : 'stops with an error while it is installed'}.`);
    }
    $('b-note').textContent = notes.join(' ');
    const own = source.value in cat.names;
    $('b-first').hidden = !own;
    if (own) {
      $('b-repo').textContent = cat.names[source.value];
      $('b-setup').textContent = setup(source.value);
    }
    for (const select of form.querySelectorAll('select')) {
      select.previousElementSibling.textContent = select.selectedOptions[0].text;
    }
    $('b-sql').textContent = sql(name, source.value, version);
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
