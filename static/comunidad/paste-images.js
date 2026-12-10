'use strict';
(() => {
  const form = document.getElementById('composer');
  const input = document.getElementById('postFile');
  const info = document.getElementById('fileInfo');
  if (!form || !input || !info || form.dataset.pasteImages) return;
  form.dataset.pasteImages = '1';
  const hint = document.createElement('p');
  hint.className = 'muted';
  hint.id = 'pasteImageHint';
  hint.textContent = 'También puedes copiar una imagen y pegarla aquí con Ctrl+V (Mac: ⌘V).';
  const previews = document.createElement('section');
  previews.id = 'pasteImagePreviews';
  previews.className = 'paste-image-previews';
  previews.setAttribute('aria-label', 'Archivos adjuntos a la publicación');
  previews.hidden = true;
  info.after(hint, previews);
  let urls = [];
  let sequence = 0;
  const busy = () => Boolean(form.querySelector('button[type="submit"]')?.disabled);
  const release = () => { for (const url of urls) URL.revokeObjectURL(url); urls = []; };
  const report = error => notice(error.message || 'No se pudo adjuntar la imagen.');

  function assign(files) {
    if (busy()) throw Error('Espera a que termine la publicación para cambiar los archivos.');
    validateCarouselFiles(files);
    let transfer;
    try {
      transfer = new DataTransfer();
      for (const file of files) transfer.items.add(file);
      input.files = transfer.files;
    } catch {
      throw Error('Este navegador no permite pegar archivos. Utiliza Elegir archivos.');
    }
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function render() {
    release();
    previews.replaceChildren();
    const files = [...input.files];
    previews.hidden = files.length === 0;
    files.forEach((file, index) => {
      const card = document.createElement('figure');
      card.className = 'paste-image-card';
      if (file.type.startsWith('image/')) {
        const url = URL.createObjectURL(file);
        urls.push(url);
        const image = document.createElement('img');
        image.src = url;
        image.alt = 'Vista previa de ' + file.name;
        card.append(image);
      }
      const caption = document.createElement('figcaption');
      caption.textContent = file.name;
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.textContent = 'Quitar';
      remove.setAttribute('aria-label', 'Quitar ' + file.name);
      remove.addEventListener('click', () => {
        try { assign([...input.files].filter((_, i) => i !== index)); }
        catch (error) { report(error); }
      });
      card.append(caption, remove);
      previews.append(card);
    });
  }

  form.addEventListener('paste', event => {
    const data = event.clipboardData;
    if (!data) return;
    let images = [...(data.items || [])]
      .filter(item => item.kind === 'file' && item.type.startsWith('image/'))
      .map(item => item.getAsFile()).filter(Boolean);
    if (!images.length) images = [...(data.files || [])].filter(file => file.type.startsWith('image/'));
    if (!images.length) return; // Plain text and links keep their normal paste behavior.
    event.preventDefault();
    try {
      const files = images.map(file => {
        const extension = ({ 'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp' })[file.type] || 'img';
        return new File([file], `imagen-pegada-${Date.now()}-${++sequence}.${extension}`, { type: file.type });
      });
      assign([...input.files, ...files]);
      notice(files.length === 1 ? 'Imagen pegada. Revisa la vista previa y pulsa Publicar.' : 'Imágenes pegadas. Revisa las vistas previas y pulsa Publicar.');
    } catch (error) { report(error); }
  });
  input.addEventListener('change', render);
  form.addEventListener('reset', () => queueMicrotask(render));
  window.addEventListener('pagehide', release);
  window.addEventListener('pageshow', event => { if (event.persisted) render(); });
  render();
})();
