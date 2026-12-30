/** Build a double-clickable offline viewer. Includes the same demo fixtures as the local CLI. */
import { readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createHash } from 'node:crypto'

const dir = resolve('../dist/web')
const get = (name) => readFileSync(resolve(dir, name), 'utf8')
const mark = 'data:image/svg+xml;base64,' + readFileSync('public/mark.svg').toString('base64')
const page = get('index.html')
const scriptPath = page.match(/<script[^>]* src="\/([^"]+)"/)?.[1]
const stylePath = page.match(/<link[^>]* href="\/(assets\/[^"]+\.css)"/)?.[1]
if (!scriptPath || !stylePath) throw Error('Unexpected Vite output')
const js = get(scriptPath)
  .replaceAll('/mark.svg', mark)
  .replace(/<\/script/gi, '<\\/script')
const css = get(stylePath)
if (/url\(\s*['"]?\/assets\//.test(css) || css.includes('</style>'))
  throw Error('Unexpected CSS dependency')
const hash = createHash('sha256').update(js).digest('base64')
const licenses = ['THIRD_PARTY_LICENSES.md', 'INTER-LICENSE.txt', '../../../LICENSE']
  .map((p, i) => (i === 2 ? readFileSync('../LICENSE', 'utf8') : get(p)))
  .join('\n\n')
  .replaceAll('&', '&amp;')
  .replaceAll('<', '&lt;')
const html = `<!doctype html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';script-src 'sha256-${hash}';style-src 'unsafe-inline';img-src data:;font-src data:;connect-src 'none';base-uri 'none';form-action 'none'">
<meta name="referrer" content="no-referrer">
<meta name="description" content="TraceDiff: compare two execution graphs, I/O and latency. Your files stay in the browser.">
<link rel="icon" type="image/svg+xml" href="${mark}">
<title>TraceDiff — Compare runs locally</title>
<style>${css}</style>
</head>
<body>
<div id="root"></div>
<noscript>Enable JavaScript to compare your traces locally. 请启用 JavaScript 在浏览器中对比运行记录。</noscript>
<template id="licenses">${licenses}</template>
<script type="module">${js}</script>
</body>
</html>`
writeFileSync('../dist/TraceDiff.html', html)
console.log('Built dist/TraceDiff.html · ' + Buffer.byteLength(html) + ' bytes · no API or CDN')
