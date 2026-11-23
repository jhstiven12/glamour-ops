// Generates the browser and app icons of the store, the admin panel and the POS
// (one letter G, one colour per app). Usage: node generate.js [output folder]; then
// copy the files into each app and bump the ?v= in its index.html and manifest.
const fs = require('fs');
const E2E = require('path').resolve(__dirname, '../../tests/e2e-session');
const { chromium } = require(E2E + '/node_modules/playwright-core');
const OUT = process.argv[2] || require('path').join(require('os').tmpdir(), 'glamour-app-icons');

const APPS = {
  store: { stops: ['#FF7ABD', '#F0087F', '#C2109A'], glow: '#7C3AED', core: ['#E0118A', '#A80C6A'], tint: '#FFE3F1' },
  admin: { stops: ['#B49CFF', '#7C3AED', '#4533C9'], glow: '#22D3EE', core: ['#6D32E0', '#4A1FA8'], tint: '#EDE6FF' },
  pos:   { stops: ['#FFD166', '#FF7A2F', '#F23A5E'], glow: '#E11D74', core: ['#F0591F', '#C73B12'], tint: '#FFEDD9' },
};

/* One geometric G: an open ring with round ends and its crossbar, drawn as a
   single stroke so it stays even at 16 px.
   `bleed`  = full square (maskable / Apple), else a rounded tile.
   `scale`  = shrinks the letter into the maskable safe zone.
   `detail` = depth for big sizes (shadow, rim light); small ones stay crisp
              and a touch bolder.
   `mono`   = white silhouette for the notification badge. */
function svg(app, { bleed = false, scale = 1, mono = false, detail = true } = {}) {
  const { stops, glow, core, tint } = APPS[app];
  const R = 14.6;
  const top = [32.8 + R * Math.cos(Math.PI * 0.24), 32 - R * Math.sin(Math.PI * 0.24)].map((n) => n.toFixed(2));
  const letter = (paint, width) => `<path d="M${top[0]} ${top[1]}A${R} ${R} 0 1 0 ${(32.8 + R).toFixed(2)} 32.6H34.4" fill="none" stroke="${paint}" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round"/>`;
  const width = detail ? 7.6 : 8.4;
  const place = `translate(32 32) scale(${scale}) translate(-32 -32)`;
  if (mono) {
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><g transform="${place}">${letter('#fff', 8)}</g></svg>`;
  }
  const rx = bleed ? 0 : 15;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="${stops[0]}"/><stop offset=".48" stop-color="${stops[1]}"/><stop offset="1" stop-color="${stops[2]}"/>
    </linearGradient>
    <radialGradient id="glow" cx=".92" cy=".98" r=".78">
      <stop offset="0" stop-color="${glow}" stop-opacity=".62"/><stop offset="1" stop-color="${glow}" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="shine" cx=".2" cy=".08" r=".85">
      <stop offset="0" stop-color="#fff" stop-opacity=".42"/><stop offset=".6" stop-color="#fff" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="rim" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#fff" stop-opacity=".4"/><stop offset=".5" stop-color="#fff" stop-opacity=".05"/><stop offset="1" stop-color="#000" stop-opacity=".14"/>
    </linearGradient>
    <linearGradient id="ink" gradientUnits="userSpaceOnUse" x1="20" y1="14" x2="46" y2="52">
      <stop offset=".3" stop-color="#fff"/><stop offset="1" stop-color="${tint}"/>
    </linearGradient>
    ${detail ? `<filter id="lift" x="-30%" y="-30%" width="160%" height="170%"><feDropShadow dx="0" dy="1.6" stdDeviation="1.7" flood-color="${core[1]}" flood-opacity=".42"/></filter>` : ''}
    <clipPath id="tile"><rect width="64" height="64" rx="${rx}"/></clipPath>
  </defs>
  <g clip-path="url(#tile)">
    <rect width="64" height="64" fill="url(#bg)"/>
    <rect width="64" height="64" fill="url(#glow)"/>
    <rect width="64" height="64" fill="url(#shine)"/>
  </g>
  ${detail && !bleed ? `<rect x=".6" y=".6" width="62.8" height="62.8" rx="${rx - 0.6}" fill="none" stroke="url(#rim)" stroke-width=".9"/>` : ''}
  <g transform="${place}" ${detail ? 'filter="url(#lift)"' : ''}>${letter('url(#ink)', width)}</g>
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
    fs.writeFileSync(`${dir}/favicon.svg`, svg(app, { detail: false }));
    fs.writeFileSync(`${dir}/icon.svg`, svg(app));
    for (const s of [16, 32, 48]) await png(svg(app, { detail: false }), s, `${dir}/icon-${s}.png`);
    for (const s of [192, 512]) await png(svg(app), s, `${dir}/icon-${s}.png`);
    await png(svg(app, { bleed: true, scale: 0.94 }), 180, `${dir}/apple-touch-icon.png`);
    await png(svg(app, { bleed: true, scale: 0.74 }), 512, `${dir}/icon-maskable-512.png`);
    await png(svg(app, { mono: true }), 96, `${dir}/badge-96.png`);
  }
  await b.close();
})();
