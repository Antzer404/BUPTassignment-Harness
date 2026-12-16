// Skill packs are data only. Reuse the selected skill as a template for new designs.
window.bindLibrary = ({api, current, refresh, choose}) => {
  const $ = id => document.getElementById(id);
  const info = text => $('libraryStatus').textContent = text;
  const read = () => api.request('/api/skills/' + encodeURIComponent(current()));
  async function install(pack) {
    const added = await api.request('/api/skills', {method:'POST',body:pack});
    await refresh();
    choose(added.id);
    info('已安装并选用「' + added.name + '」');
  }
  $('exportPack').onclick = async () => {
    try {
      const pack = await read();
      const a = document.createElement('a');
      a.download = pack.id + '.json';
      a.href = URL.createObjectURL(new Blob([JSON.stringify(pack,null,2)], {type:'application/json'}));
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    } catch (error) { info(error.message); }
  };
  $('importPack').onchange = async event => {
    const file = event.target.files[0];
    if (!file) return;
    event.target.value = '';
    try {
      if (file.size > 65536) throw Error('技能文件最大 64 KB');
      const pack = JSON.parse(await file.text());
      if (!confirm(`安装「${pack.name || '未命名'}」？技能指南将参与生成，请只导入可信的 JSON 文件。`)) return;
      await install(pack);
    } catch (error) { info(error.message); }
  };
  $('removePack').onclick = async () => {
    const id = current();
    if (!id.startsWith('user-') || !confirm('移除此个人技能？已导出的成品不会删除。')) return;
    try {
      await api.request('/api/skills/' + encodeURIComponent(id), {method:'DELETE'});
      await refresh();
      info('已移除，恢复自动匹配。');
    } catch (error) { info(error.message); }
  };
  $('newPack').onsubmit = async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    const submit = form.querySelector('[type=submit]');
    submit.disabled = true;
    try {
      const pack = await read();
      const guide = values.get('guide').trim();
      const colors = pack.theme.colors;
      colors.primary = values.get('primary');
      colors.accent = values.get('accent');
      colors.chart[0] = colors.primary;
      colors.chart[1] = colors.accent;
      pack.theme.motif = values.get('motif');
      await install({...pack, name:values.get('name').trim(), content_guide:guide, description:guide.slice(0,80),
        tags:[], example_prompt:'', default_slide_count:Number(values.get('pages'))});
      form.reset();
      form.closest('details').open = false;
    } catch (error) { info(error.message); }
    finally { submit.disabled = false; }
  };
};
