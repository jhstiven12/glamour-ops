// Can the password manager (Google, Apple, the browser's own) save and
// fill in the Authentik login? The "save password" prompt does not show up
// in an automated browser, so what those managers need is checked
// instead: e-mail and password in the same <form>, outside shadow DOM and with
// their autocomplete; and that the e-mail stays remembered when coming back after logging out.
//
// Usage (native stack up: admin :3001, Authentik :9000):
//   node credentials.js
// Credentials: auth-poc/.poc-secrets.env (not printed).
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright-core');

const secrets = Object.fromEntries(fs.readFileSync(path.resolve(__dirname, '../../../auth-poc/.poc-secrets.env'), 'utf8')
  .split('\n').filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1).trim()]));
const ADMIN = 'http://localhost:3001';
const AUTHENTIK = 'http://localhost:9000';
const USERNAME = secrets.ADMIN_EMAIL || secrets.ADMIN_USERNAME;
const PASSWORD = secrets.ADMIN_PASSWORD;

async function goToLogin(p) {
  // After logging out you are already on /admin/login: requesting it again aborts.
  if (new URL(p.url()).pathname !== '/admin/login') await p.goto(`${ADMIN}/admin/login`, { waitUntil: 'domcontentloaded' });
  await p.getByRole('button', { name: /iniciar|continuar|entrar|authentik/i }).first().click();
  await p.waitForURL((u) => u.origin === AUTHENTIK, { timeout: 30000 });
  await p.locator('form.pf-c-form input[name="uidField"], form.pf-c-form input[name="password"]').first().waitFor({ timeout: 30000 });
}

// What a password manager sees: the real DOM, without going into shadow roots.
// It is read through CDP because in compatibility mode Authentik loads ShadyDOM, which
// patches document.querySelector and hides exactly the fields that matter.
// It counts the field the person types in (uidField), not the hidden auxiliary
// form that Authentik leaves for the managers.
async function visibleForm(p) {
  const cdp = await p.context().newCDPSession(p);
  const { root } = await cdp.send('DOM.getDocument', { depth: -1, pierce: false });
  let username = null;
  let password = null;
  const walk = (node, form) => {
    const attrs = Object.fromEntries((node.attributes || []).reduce((acc, v, i, a) => (i % 2 ? acc : [...acc, [v, a[i + 1]]]), []));
    const inForm = node.nodeName === 'FORM' ? node.nodeId : form;
    if (node.nodeName === 'INPUT' && attrs.name === 'uidField') username = { form: inForm };
    if (node.nodeName === 'INPUT' && attrs.type === 'password' && attrs.name === 'password') password = { form: inForm, autocomplete: attrs.autocomplete || null };
    (node.children || []).forEach((h) => walk(h, inForm));
  };
  walk(root, null);
  await cdp.detach();
  return {
    username: !!username,
    password: !!password,
    passwordAutocomplete: password?.autocomplete || null,
    sameForm: !!(username && password && username.form && username.form === password.form),
  };
}

async function login(p, { remember }) {
  const uid = p.locator('form.pf-c-form input[name="uidField"]');
  if (await uid.isVisible().catch(() => false)) await uid.fill(USERNAME);
  if (remember) {
    const checkbox = p.locator('form.pf-c-form').getByLabel(/recordar|remember/i).first();
    if (await checkbox.count()) await checkbox.check().catch(() => checkbox.click());
  }
  const password = p.locator('form.pf-c-form input[name="password"]');
  if (!(await password.isVisible().catch(() => false))) {
    await p.locator('form.pf-c-form button[type="submit"]').first().click();
    await password.waitFor({ state: 'visible', timeout: 30000 });
  }
  await password.fill(PASSWORD);
  await password.press('Enter');
  await p.waitForURL((u) => u.origin === ADMIN && !/callback|login/.test(u.pathname), { timeout: 60000 });
  const save = p.getByRole('button', { name: 'Solo esta vez' });
  if (await save.waitFor({ timeout: 8000 }).then(() => true).catch(() => false)) await save.click();
}

const SCENARIOS = {
  // E-mail and password in a single <form> that the manager can read.
  async formulario_para_el_gestor(nav) {
    const ctx = await nav.newContext();
    const p = await ctx.newPage();
    await goToLogin(p);
    const f = await visibleForm(p);
    await ctx.close();
    const actual = `username=${f.username} password=${f.password} sameForm=${f.sameForm} autocomplete=${f.passwordAutocomplete}`;
    return { expected: 'username=true password=true sameForm=true autocomplete=current-password', actual };
  },

  // After logging in with "remember me" and logging out, the login already brings the e-mail.
  async recuerda_el_correo(nav) {
    const ctx = await nav.newContext();
    const p = await ctx.newPage();
    await goToLogin(p);
    await login(p, { remember: true });
    await p.getByRole('button', { name: 'Menú de usuario' }).click();
    await p.getByText('Cerrar sesión', { exact: true }).last().click();
    await p.waitForURL((u) => u.origin === ADMIN && u.pathname === '/admin/login', { timeout: 60000 });
    await goToLogin(p);
    // Through the Playwright locator: ShadyDOM hides the field from document.querySelector.
    const value = await p.locator('form.pf-c-form input[name="uidField"]').inputValue({ timeout: 5000 }).catch(() => '');
    const remembered = value === USERNAME || await p.getByText(USERNAME).first().isVisible().catch(() => false);
    await ctx.close();
    return { expected: 'e-mail remembered', actual: remembered ? 'e-mail remembered' : 'asks for the e-mail again' };
  },
};

(async () => {
  const chosen = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(SCENARIOS);
  const nav = await chromium.launch({ executablePath: '/usr/sbin/google-chrome', headless: true, args: ['--no-sandbox'] });
  let reds = 0;
  for (const name of chosen) {
    const start = Date.now();
    try {
      const r = await SCENARIOS[name](nav);
      const ok = r.actual === r.expected;
      if (!ok) reds++;
      console.log(`${ok ? 'GREEN' : 'RED  '} ${name.padEnd(28)} expected=${r.expected} actual=${r.actual} ${((Date.now() - start) / 1000).toFixed(1)}s`);
    } catch (e) {
      reds++;
      console.log(`ERROR ${name.padEnd(28)} ${e.message.split('\n')[0]}`);
    }
  }
  await nav.close();
  process.exit(reds ? 1 : 0);
})();
