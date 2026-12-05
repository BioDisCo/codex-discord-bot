'use strict';
// No full TeX engine, shell escape, external packages/URLs, or filesystem input.
const {mathjax} = require('mathjax-full/js/mathjax.js');
const {TeX} = require('mathjax-full/js/input/tex.js');
const {SVG} = require('mathjax-full/js/output/svg.js');
const {liteAdaptor} = require('mathjax-full/js/adaptors/liteAdaptor.js');
const {RegisterHTMLHandler} = require('mathjax-full/js/handlers/html.js');
require('mathjax-full/js/input/tex/ams/AmsConfiguration.js');
require('mathjax-full/js/input/tex/boldsymbol/BoldsymbolConfiguration.js');
const sharp = require('sharp');
const adaptor = liteAdaptor();
RegisterHTMLHandler(adaptor);
const tex = new TeX({packages: ['base', 'ams', 'boldsymbol'], maxBuffer: 4096,
    maxMacros: 1000, formatError: (_jax, error) => { throw error; }});
const svg = new SVG({fontCache: 'none'});
const doc = mathjax.document('', {InputJax: tex, OutputJax: svg});
const MAX_ROWS = 1, MAX_WIDTH = 1360, MAX_HEIGHT = 440;
async function main() {
    const buffers = [];
    let inputLength = 0;
    for await (const chunk of process.stdin) {
        inputLength += chunk.length;
        if (inputLength > 24000) throw Error('Input too long');
        buffers.push(chunk);
    }
    const rows = JSON.parse(Buffer.concat(buffers).toString('utf8'));
    if (!Array.isArray(rows) || rows.length > MAX_ROWS) throw Error('Bad input');
    const images = [];
    let height = 8, width = 64;
    for (const [index, formula] of rows.entries()) {
        if (typeof formula !== 'string' || !formula.trim() || formula.length > 700) continue;
        try {
            // Clear previous equation labels and macro state between independent formulas.
            tex.reset();
            const node = adaptor.firstChild(doc.convert(formula, {display: true}));
            if (adaptor.kind(node) !== 'svg') continue;
            const box = adaptor.getAttribute(node, 'viewBox').split(/\s+/).map(Number);
            if (box.length !== 4 || !box.every(Number.isFinite) || box[2] <= 0 || box[3] <= 0) continue;
            const scale = Math.min(0.048, (MAX_WIDTH - 32) / box[2], 380 / box[3]);
            if (scale < 0.009) continue;  // avoid unreadably tiny images
            const w = Math.ceil(box[2] * scale), h = Math.ceil(box[3] * scale);
            const rowH = h + 16;
            if (height + rowH + 8 > MAX_HEIGHT) break;
            // The body is MathJax's generated glyph-path SVG, not raw user markup.
            images.push({index: index + 1, body: adaptor.innerHTML(node), box: box.join(' '), w, h, y: height + (rowH-h)/2, rowH});
            height += rowH;
            width = Math.max(width, w + 32);
        } catch (_) {
            // Unsupported TeX: the original response is preserved in Discord.
        }
    }
    if (!images.length) { process.exitCode = 2; return; }
    height += 8;
    const body = images.map(({index, body, box, w, h, y, rowH}) =>
        `<svg x="${(width-w)/2}" y="${y}" width="${w}" height="${h}" viewBox="${box}" overflow="hidden">${body}</svg>`
    ).join('');
    const output = `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" color="#192331"><rect width="100%" height="100%" rx="8" fill="#ffffff"/>${body}</svg>`;
    const png = await sharp(Buffer.from(output), {limitInputPixels: MAX_WIDTH*MAX_HEIGHT}).png().toBuffer();
    if (png.length > 2_500_000) throw Error('Image too large');
    process.stdout.write(png);
}
main().catch(() => { process.exitCode = 1; });
