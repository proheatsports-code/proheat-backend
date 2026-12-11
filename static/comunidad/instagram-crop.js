'use strict';
(() => {
  // Clip the iframe viewport; do not inspect or extract content from Instagram.
  function scan() {
    for (const section of document.querySelectorAll('.connect-external.instagram')) {
      if (section.querySelector('.ig-crop-window')) continue;
      const frame = section.querySelector('iframe');
      if (!frame) continue;
      const viewport = document.createElement('div');
      viewport.className = 'ig-crop-window';
      frame.before(viewport); viewport.append(frame);
      const tools = document.createElement('div');
      tools.className = 'ig-crop-tools';
      const toggle = document.createElement('button');
      toggle.type = 'button'; toggle.textContent = 'Ver completo';
      toggle.setAttribute('aria-label', 'Ver publicación completa de Instagram');
      toggle.setAttribute('aria-pressed', 'false');
      const settings = document.createElement('details');
      const summary = document.createElement('summary');
      summary.textContent = 'Ajustar recorte'; settings.append(summary);
      function range(text, min, max, value, apply) {
        const label = document.createElement('label');
        const caption = document.createElement('span'); caption.textContent = text;
        const input = document.createElement('input');
        input.type = 'range'; input.min = min; input.max = max; input.value = value;
        input.setAttribute('aria-label', text);
        label.append(caption, input); settings.append(label);
        input.addEventListener('input', () => apply(Number(input.value)));
        return input;
      }
      const top = range('Recortar arriba', 0, 220, 84, n => viewport.style.setProperty('--ig-top', n+'px'));
      const height = range('Altura de la imagen', 55, 185, 125, n => viewport.style.setProperty('--ig-aspect', '100 / '+n));
      const reset = document.createElement('button');
      reset.type='button';reset.textContent='Restablecer recorte';
      reset.addEventListener('click', () => { top.value='84';height.value='125';viewport.style.removeProperty('--ig-top');viewport.style.removeProperty('--ig-aspect'); });
      settings.append(reset);
      toggle.addEventListener('click', () => {
        const full = section.classList.toggle('ig-show-full');
        toggle.textContent = full ? 'Recortar bordes' : 'Ver completo';
        toggle.setAttribute('aria-label', full ? 'Recortar bordes de Instagram' : 'Ver publicación completa de Instagram');
        toggle.setAttribute('aria-pressed', String(full));
        settings.hidden = full;
      });
      tools.append(toggle, settings); viewport.after(tools);
    }
  }
  let queued = false;
  new MutationObserver(() => {
    if (queued) return; queued = true;
    queueMicrotask(() => { queued = false; scan(); });
  }).observe(document.body, {childList:true, subtree:true});
  scan();
})();
