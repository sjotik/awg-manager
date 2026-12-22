// Небольшой разбор Markdown для страницы документации (без пакета): заголовки, абзацы, списки, цитаты,
// таблицы, код, картинки, ссылки, **жирный**, `код`. Источник — свои файлы docs/*.md, но HTML всё равно экранируется.
const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

export function slug(s) {
  return s.toLowerCase().replace(/<[^>]+>/g, '').replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-|-$/g, '')
}

function inline(s, img) {
  return esc(s)
    .replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (_, alt, src) => `<img src="${esc(img(src))}" alt="${alt}" loading="lazy" />`)
    .replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, txt, url) =>
      /^https?:\/\//.test(url) ? `<a href="${url}" target="_blank" rel="noopener noreferrer">${txt}</a>` : `<a href="${url}">${txt}</a>`)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
}

const ITEM = /^\s*([-*]|\d+\.)\s+/
const indent = (s) => s.match(/^\s*/)[0].length

// список с вложенными: пункт глубже первого — внутрь предыдущего; строка без маркера — продолжение пункта
function list(block, img) {
  const base = indent(block[0])
  const ordered = /^\s*\d+\./.test(block[0])
  const items = []
  for (let k = 0; k < block.length; k++) {
    const ln = block[k]
    if (ITEM.test(ln) && indent(ln) <= base) { items.push({ text: ln.replace(ITEM, ''), sub: [] }); continue }
    const cur = items[items.length - 1]
    if (ITEM.test(ln)) cur.sub.push(ln)
    else if (cur.sub.length) cur.sub.push(ln)
    else cur.text += ' ' + ln.trim()
  }
  const tag = ordered ? 'ol' : 'ul'
  return `<${tag}>${items.map((x) => `<li>${inline(x.text, img)}${x.sub.length ? list(x.sub, img) : ''}</li>`).join('')}</${tag}>`
}

// → { html, toc: [{ id, text, level }] }
export function render(src, img = (s) => s) {
  const lines = src.replace(/\r/g, '').split('\n')
  const out = []
  const toc = []
  let i = 0
  const para = []
  const flush = () => { if (para.length) { out.push(`<p>${inline(para.join(' '), img)}</p>`); para.length = 0 } }
  while (i < lines.length) {
    const l = lines[i]
    let m
    if (!l.trim()) { flush(); i++; continue }
    if (l.startsWith('```')) {
      flush(); const buf = []; i++
      while (i < lines.length && !lines[i].startsWith('```')) buf.push(lines[i++])
      out.push(`<pre><code>${esc(buf.join('\n'))}</code></pre>`); i++; continue
    }
    if ((m = l.match(/^(#{1,4})\s+(.*)$/))) {
      flush(); const lv = m[1].length; const text = m[2].trim(); const id = slug(text)
      if (lv >= 2 && lv <= 3) toc.push({ id, text, level: lv })
      out.push(`<h${lv} id="doc-${id}">${inline(text, img)}</h${lv}>`); i++; continue
    }
    if (/^>\s?/.test(l)) {
      flush(); const buf = []
      while (i < lines.length && /^>\s?/.test(lines[i])) buf.push(lines[i++].replace(/^>\s?/, ''))
      out.push(`<blockquote>${inline(buf.join(' '), img)}</blockquote>`); continue
    }
    if (ITEM.test(l)) {
      flush(); const block = []
      while (i < lines.length && (ITEM.test(lines[i]) || (/^\s{2,}\S/.test(lines[i]) && block.length))) block.push(lines[i++])
      out.push(list(block, img)); continue
    }
    if (l.trim().startsWith('|') && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
      flush(); const row = (s) => s.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim())
      const head = row(l); i += 2; const body = []
      while (i < lines.length && lines[i].trim().startsWith('|')) body.push(row(lines[i++]))
      out.push(`<div class="table-wrap"><table class="t"><thead><tr>${head.map((h) => `<th>${inline(h, img)}</th>`).join('')}</tr></thead><tbody>${
        body.map((r) => `<tr>${r.map((c) => `<td>${inline(c, img)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`)
      continue
    }
    para.push(l.trim()); i++
  }
  flush()
  return { html: out.join('\n'), toc }
}
