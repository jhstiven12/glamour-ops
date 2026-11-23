// Generates the browser and app icons of the store, the admin panel and the POS
// (one orchid, one colour per app). Usage: node generate.js [output folder]; then
// copy the files into each app and bump the ?v= in its index.html and manifest.
const fs = require('fs');
const E2E = require('path').resolve(__dirname, '../../tests/e2e-session');
const { chromium } = require(E2E + '/node_modules/playwright-core');
const OUT = process.argv[2] || require('path').join(require('os').tmpdir(), 'glamour-app-icons');

const APPS = {
  store: { stops: ['#FF6FB5', '#F0087F', '#B5179E'], core: '#C40A77' },
  admin: { stops: ['#A78BFA', '#7C3AED', '#4338CA'], core: '#5B21B6' },
  pos:   { stops: ['#FFC53D', '#FF7A2F', '#F0325C'], core: '#E8501F' },
};

/* One orchid, drawn for 16 px: five petals cut apart by thin gaps and a lip in
   the app colour. `bleed` = full square (maskable / Apple), else rounded tile.
   `scale` shrinks the flower into the maskable safe zone. */
function svg(app, { bleed = false, scale = 1, mono = false } = {}) {
  const { stops, core } = APPS[app];
  const petal = (rot, rx, ry, cy) => `<ellipse cx="32" cy="${cy}" rx="${rx}" ry="${ry}" transform="rotate(${rot} 32 33.5)"/>`;
  const petals = [petal(146, 5.9, 10.6, 20.2), petal(-146, 5.9, 10.6, 20.2), petal(0, 6.6, 11.4, 19.4), petal(70, 9, 11.6, 19.6), petal(-70, 9, 11.6, 19.6)].join('');
  const flower = `<g transform="translate(32 32) scale(${scale}) translate(-32 -32.6)">
    <g mask="url(#cut)"><rect width="64" height="64" fill="#fff"/></g>
    ${mono ? '' : `<circle cx="32" cy="33.4" r="4.4" fill="${core}"/><ellipse cx="32" cy="39.6" rx="5.3" ry="3.9" fill="${core}"/><circle cx="32" cy="33.2" r="1.7" fill="#fff" fill-opacity=".92"/>`}
  </g>`;
  const mask = `<mask id="cut" maskUnits="userSpaceOnUse" x="0" y="0" width="64" height="64">
      <g fill="#fff" stroke="#000" stroke-width="1.7">${petals}</g>${mono ? '<circle cx="32" cy="33.4" r="4.4" fill="#000"/><ellipse cx="32" cy="39.6" rx="5.3" ry="3.9" fill="#000"/><circle cx="32" cy="33.2" r="1.6" fill="#fff"/>' : ''}
    </mask>`;
  if (mono) return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><defs>${mask}</defs>${flower}</svg>`;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="${stops[0]}"/><stop offset=".5" stop-color="${stops[1]}"/><stop offset="1" stop-color="${stops[2]}"/>
    </linearGradient>
    <radialGradient id="shine" cx=".22" cy=".12" r=".9">
      <stop offset="0" stop-color="#fff" stop-opacity=".34"/><stop offset=".55" stop-color="#fff" stop-opacity="0"/>
    </radialGradient>
    ${mask}
  </defs>
  <rect width="64" height="64" rx="${bleed ? 0 : 15}" fill="url(#bg)"/>
  <rect width="64" height="64" rx="${bleed ? 0 : 15}" fill="url(#shine)"/>
  ${flower}
</svg>
`;
}

(async () => {
  const b = await chromium.launch({ executablePath: '/usr/sbin/google-chrome', headless: true });
  const png = async (markup, size, file) => {
    const p = await b.newPage({ viewport: { width: size, height: size }, deviceScaleFactor: 1 });
    await p.setContent(`<style>html,body{margin:0;background:transparent}svg{display:block;width:${size}px;height:${size}px}</style>${markup}`);
    await p.screenshot({ path: file, omitBackground: true });
    await p.close();
  };
  for (const app of Object.keys(APPS)) {
    const dir = `${OUT}/${app}`; fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(`${dir}/favicon.svg`, svg(app));
    for (const s of [16, 32, 48, 192, 512]) await png(svg(app), s, `${dir}/icon-${s}.png`);
    await png(svg(app, { bleed: true, scale: 0.94 }), 180, `${dir}/apple-touch-icon.png`);
    await png(svg(app, { bleed: true, scale: 0.74 }), 512, `${dir}/icon-maskable-512.png`);
    await png(svg(app, { mono: true }), 96, `${dir}/badge-96.png`);
  }
  await b.close();
})();
