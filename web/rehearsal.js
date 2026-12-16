(() => {
  const clock = seconds => [Math.floor(seconds / 60), seconds % 60]
    .map(n => String(n).padStart(2, '0')).join(':');

  document.addEventListener('click', async event => {
    const trigger = event.target.closest('[data-rehearse]');
    if (!trigger) return;
    const dialog = document.createElement('dialog');
    dialog.className = 'rehearsal';
    dialog.setAttribute('aria-label', '演讲排练');
    dialog.innerHTML = `
      <header><strong>演讲排练</strong><form method="dialog"><button class="btn btn-ghost">关闭</button></form></header>
      <p role="status">正在读取讲稿…</p>
      <section hidden>
        <label>计划时长 <select><option>3</option><option selected>5</option><option>8</option><option>10</option><option>15</option><option>20</option></select> 分钟</label>
        <progress></progress>
        <article aria-live="polite"><small></small><h2></h2><div></div></article>
        <footer>
          <button class="btn btn-outline" data-prev>上一页</button>
          <button class="btn btn-outline" data-next>下一页</button>
          <button class="btn btn-primary" data-run>开始计时</button>
          <button class="btn btn-ghost" data-reset>重置</button>
          <button class="btn btn-ghost" data-export>下载计时讲稿</button>
        </footer>
      </section>`;
    const find = selector => dialog.querySelector(selector);
    document.body.append(dialog);
    let timer;
    dialog.onclose = () => {
      clearInterval(timer);
      dialog.remove();
    };
    dialog.showModal();
    const status = find('p');
    try {
      const response = await fetch(trigger.dataset.rehearse);
      if (!response.ok) throw Error();
      const { slides } = await response.json();
      if (!dialog.open) return;
      if (!Array.isArray(slides) || !slides.length) throw Error();
      const minutes = find('select');
      const run = find('[data-run]');
      const prev = find('[data-prev]');
      const next = find('[data-next]');
      let index = 0, elapsed = 0, started = null, plan;
      function tick() {
        const ms = elapsed + (started === null ? 0 : performance.now() - started);
        const seconds = Math.floor(ms / 1000);
        const remaining = plan[index].end - seconds;
        status.textContent = '已用 ' + clock(seconds) +
          (remaining < 0 ? ' · 超出本页计划 ' : ' · 距本页结束 ') + clock(Math.abs(remaining));
        status.classList.toggle('late', remaining < 0);
      }
      function show(page) {
        index = page;
        const slide = slides[index];
        const { start, end } = plan[index];
        find('progress').max = slides.length;
        find('progress').value = index + 1;
        find('small').textContent = `第 ${index + 1} / ${slides.length} 页 · 建议 ${clock(start)} – ${clock(end)}`;
        find('h2').textContent = slide.title;
        find('article div').textContent = slide.notes || '本页暂无备注';
        find('article').scrollTop = 0;
        prev.disabled = index === 0;
        next.disabled = index === slides.length - 1;
        tick();
      }
      function reset() {
        clearInterval(timer);
        started = null;
        elapsed = 0;
        run.textContent = '开始计时';
        plan = rehearsalPlan(slides, Number(minutes.value) * 60);
        show(0);
      }
      minutes.onchange = find('[data-reset]').onclick = reset;
      run.onclick = () => {
        if (started === null) {
          started = performance.now();
          timer = setInterval(tick, 250);
          run.textContent = '暂停';
        } else {
          elapsed += performance.now() - started;
          started = null;
          clearInterval(timer);
          run.textContent = '继续';
          tick();
        }
      };
      find('[data-export]').onclick = () => {
        const pages = slides.map((slide, i) => {
          const { start, end } = plan[i];
          return `第 ${i + 1} 页  ${clock(start)} – ${clock(end)}  ${slide.title}\n${slide.notes || '本页暂无备注'}`;
        });
        const link = document.createElement('a');
        const file = new Blob(['\uFEFF', pages.join('\n\n')], { type: 'text/plain;charset=utf-8' });
        link.href = URL.createObjectURL(file);
        link.download = `排练讲稿-${minutes.value}分钟.txt`;
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 10000);
      };
      prev.onclick = () => show(index - 1);
      next.onclick = () => show(index + 1);
      dialog.onkeydown = e => {
        e.stopPropagation();
        if (e.target !== minutes && e.key === 'ArrowLeft') prev.click();
        if (e.target !== minutes && e.key === 'ArrowRight') next.click();
      };
      reset();
      find('section').hidden = false;
    } catch {
      status.textContent = '讲稿读取失败，请关闭后重试或下载备注。';
    }
  });
})();
