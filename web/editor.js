// Keep an independent draft until the server accepts a new version.
window.openDeckEditor = async function (base, api, save) {
  const dialog = document.createElement('dialog');
  dialog.className = 'deck-editor';
  dialog.setAttribute('aria-label', '编辑文稿');
  dialog.innerHTML = `
    <header><strong>编辑文稿</strong><span role="status">正在打开…</span>
      <button class="btn btn-ghost" data-close-editor>取消</button>
      <button class="btn btn-primary" data-save disabled>保存并生成</button></header>
    <div class="ed-work" hidden>
      <aside><div class="ed-tools"><b>大纲</b><button class="btn btn-soft" data-add>＋ 新增页</button></div>
        <nav aria-label="幻灯片列表"></nav></aside>
      <main>
        <div class="ed-tools"><span data-page></span>
          <button class="btn btn-ghost" data-up>上移</button>
          <button class="btn btn-ghost" data-down>下移</button>
          <button class="btn btn-ghost" data-delete>删除</button>
          <button class="btn btn-soft" data-undo disabled>撤销</button></div>
        <section class="ed-paper">
          <label>页面标题<input data-title maxlength="160"></label>
          <label data-list>每行一项<textarea data-items rows="5"></textarea></label>
          <div class="ed-tools"><p data-hint></p><button class="btn btn-soft" data-rewrite>✦ 单页重新生成</button></div>
        </section>
        <label>演讲备注<textarea data-notes rows="3" maxlength="4000"></textarea></label>
      </main>
    </div>`;
  document.body.append(dialog);
  const $ = selector => dialog.querySelector(selector);
  const status = text => $('[role=status]').textContent = text;
  let dirty = false, busy = false;
  function close() {
    if (!busy && (!dirty || confirm('放弃本次未保存的编辑？'))) dialog.close();
  }
  $('[data-close-editor]').onclick = close;
  dialog.oncancel = event => { event.preventDefault(); close(); };
  dialog.onkeydown = event => event.stopPropagation();
  dialog.onclose = () => dialog.remove();
  dialog.showModal();
  try {
    const deck = await api.request('/api/artifacts/' + encodeURIComponent(base) + '/raw');
    if (!dialog.open) return;
    const names = {cover:'封面', agenda:'目录', bullets:'要点', section:'章节', closing:'结束',
      chart:'图表', table:'表格', stats:'数据', quote:'引用', two_col:'双栏'};
    let rows = deck.slides.map((s, source) => ({
      source, layout: s.layout, title: s.title || '', notes: s.notes || '',
      ...(s.layout === 'agenda' ? {items:s.items} : s.layout === 'bullets' ? {bullets:s.bullets} : {})
    }));
    const history = [];
    let index = 0, dragFrom = null;
    function clearDrag() {
      dragFrom = null;
      for (const button of $('nav').children) {
        delete button.dataset.drop;
        button.classList.remove('dragging');
      }
    }
    const key = row => row.layout === 'agenda' ? 'items' : row.layout === 'bullets' ? 'bullets' : null;
    function changed() { dirty = true; status('未保存'); }
    function snapshot() {
      history.push(structuredClone({rows, index}));
      if (history.length > 40) history.shift();
      $('[data-undo]').disabled = false;
      changed();
    }
    function show(i) {
      index = i;
      const row = rows[i], last = rows.length - 1;
      $('nav').replaceChildren(...rows.map((item, n) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.dataset.index = n;
        button.setAttribute('aria-current', String(n === index));
        button.textContent = String(n + 1).padStart(2, '0') + '　' + item.title;
        button.title = item.title;
        button.onclick = () => {
          show(n);
          $('nav [aria-current=true]').focus({preventScroll:true});
        };
        if (n > 0 && n < last) {
          button.draggable = true;
          button.ondragstart = event => {
            dragFrom = n;
            event.dataTransfer.effectAllowed = 'move';
            event.dataTransfer.setData('text/plain', String(n));
            button.classList.add('dragging');
          };
          button.ondragover = event => {
            if (dragFrom === null || dragFrom === n) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = 'move';
            button.dataset.drop = dragFrom < n ? 'after' : 'before';
          };
          button.ondragleave = () => delete button.dataset.drop;
          button.ondrop = event => {
            event.preventDefault();
            if (dragFrom === null) return;
            const from = dragFrom;
            clearDrag();
            move(n, from);
          };
          button.ondragend = clearDrag;
        }
        return button;
      }));
      const active = $('nav [aria-current=true]');
      active.scrollIntoView({block:'nearest', inline:'nearest'});
      $('[data-page]').textContent = `${i+1} / ${rows.length}  ·  ${names[row.layout] || row.layout}`;
      $('[data-title]').value = row.title;
      $('[data-notes]').value = row.notes;
      $('[data-list]').hidden = !key(row);
      $('[data-items]').value = (row[key(row)] || []).join('\n');
      $('[data-hint]').textContent = key(row) ? '每行一项，最多 8 项' : '保留原版式与内容，可修改标题和演讲备注。';
      $('[data-up]').disabled = i <= 1 || i === last;
      $('[data-down]').disabled = !i || i >= last - 1;
      $('[data-delete]').disabled = !i || i === last || rows.length <= 3;
      $('[data-add]').disabled = rows.length >= 14;
      $('[data-undo]').disabled = !history.length;
    }
    for (const name of ['title','notes','items']) {
      const input = $('[data-' + name + ']');
      input.onfocus = () => { input.dataset.fresh = '1'; };
      input.oninput = () => {
        if (input.dataset.fresh) { snapshot(); delete input.dataset.fresh; }
        changed();
        const row = rows[index];
        if (name === 'items') row[key(row)] = input.value.split('\n');
        else row[name] = input.value;
        if (name === 'title') {
          const button = $('nav [aria-current=true]');
          button.title = input.value;
          button.textContent = String(index+1).padStart(2,'0') + '　' + input.value;
        }
      };
    }
    function move(to, from = index) {
      if (to === from || Math.min(to,from) < 1 || Math.max(to,from) >= rows.length-1) return;
      snapshot();
      rows.splice(to, 0, rows.splice(from, 1)[0]);
      show(to);
      if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
        $('nav [aria-current=true]').animate([{transform:'scale(.96)'}, {transform:'scale(1)'}], 180);
      }
    }
    $('[data-up]').onclick = () => move(index-1);
    $('[data-down]').onclick = () => move(index+1);
    $('[data-add]').onclick = () => {
      snapshot();
      const at = Math.min(index+1, rows.length-1);
      rows.splice(at, 0, {source:null, layout:'bullets', title:'新增页面', notes:'', bullets:['在这里填写要点']});
      show(at);
      $('[data-title]').select();
    };
    $('[data-delete]').onclick = () => {
      snapshot();
      rows.splice(index, 1);
      show(index);
    };
    $('[data-undo]').onclick = () => {
      const prior = history.pop();
      rows = prior.rows;
      changed();
      show(prior.index);
    };
    $('[data-rewrite]').onclick = () => {
      const row = rows[index];
      const panel = document.createElement('dialog');
      panel.className = 'rewrite-panel';
      panel.setAttribute('aria-label', '单页重新生成');
      panel.innerHTML = `
        <h2>重新生成第 ${index + 1} 页</h2>
        <p>仅提交本页标题、备注及可编辑列表。保留图表、数据与版式。</p>
        <textarea maxlength="500" rows="2" placeholder="例如：压缩成三个重点，面向非专业听众" aria-label="改写要求"></textarea>
        <div class="compare"><section><b>当前内容</b><pre></pre></section>
          <section><b>候选内容</b><pre>填写要求后生成候选页</pre></section></div>
        <p role="status"></p>
        <footer><button class="btn btn-ghost" data-dismiss>取消</button>
          <button class="btn btn-soft" data-generate>生成候选</button>
          <button class="btn btn-primary" data-apply disabled>应用到本页</button></footer>`;
      dialog.append(panel);
      const find = selector => panel.querySelector(selector);
      const [before, after] = panel.querySelectorAll('pre');
      const format = value => [value.title, ...(value[key(row)] || []), value.notes].filter(Boolean).join('\n\n');
      const input = find('textarea');
      const generate = find('[data-generate]');
      const apply = find('[data-apply]');
      const info = find('[role=status]');
      let proposal;
      before.textContent = format(row);
      panel.onclose = () => panel.remove();
      panel.oncancel = event => event.stopPropagation();
      find('[data-dismiss]').onclick = () => panel.close();
      input.oninput = () => {
        apply.disabled = true;
        info.textContent = '';
        after.textContent = '填写要求后生成候选页';
      };
      generate.onclick = async () => {
        const instruction = input.value.trim();
        if (!instruction) { input.focus(); info.textContent = '请填写改写要求'; return; }
        apply.disabled = generate.disabled = input.disabled = true;
        info.textContent = '正在生成候选页…';
        after.textContent = '';
        panel.setAttribute('aria-busy', 'true');
        try {
          const result = await api.request('/api/editor/rewrite', {method:'POST', body:{slide:row, instruction}});
          if (!panel.open) return;
          proposal = result.proposal;
          after.textContent = format(proposal);
          info.textContent = result.offline ? '离线演示 · 模拟改写结果' : '仅应用后才会更新草稿';
          apply.disabled = false;
        } catch (error) { info.textContent = error.message; }
        finally {
          panel.removeAttribute('aria-busy');
          generate.disabled = input.disabled = false;
        }
      };
      apply.onclick = () => {
        snapshot();
        Object.assign(row, proposal);
        panel.close();
        show(index);
        status('已替换本页 · 可撤销');
      };
      panel.showModal();
      input.focus();
    };
    function lock(value) {
      busy = value;
      $('.ed-work').inert = value;
      $('[data-save]').disabled = value;
      dialog.setAttribute('aria-busy', String(value));
    }
    $('[data-save]').onclick = async () => {
      const slides = structuredClone(rows);
      for (const [i, row] of slides.entries()) {
        const k = key(row);
        if (k) row[k] = row[k].map(s => s.trim()).filter(Boolean);
        if (!row.title.trim() || (k && (!row[k].length || row[k].length > 8 || row[k].some(s => s.length > 300)))) {
          show(i);
          status('请填写标题及 1–8 项有效内容');
          return;
        }
      }
      lock(true);
      status('正在提交…');
      try {
        if (await save({base, slides})) dialog.close();
        else status('当前会话忙，请稍后重试');
      } catch (error) { status(error.message); }
      finally { lock(false); }
    };
    $('.ed-work').hidden = false;
    status('编辑后另存为新版本');
    lock(false);
    show(0);
  } catch (error) { status(error.message || '打开文稿失败'); }
};
