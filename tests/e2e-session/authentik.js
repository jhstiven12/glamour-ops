// Fill in the Authentik login form, already on its page.
//
// Since 2026-10-27 the e-mail and the password go on the same screen (the
// identification has password_stage) so that password managers save them
// together; before they were two steps. This works for both cases and
// for when "remember me" already brings the e-mail filled in. It targets the
// real form (form.pf-c-form): Authentik leaves another, hidden one, for the managers.
async function completeLogin(page, username, password) {
  const email = page.locator('form.pf-c-form input[name="uidField"]');
  const passwordField = page.locator('form.pf-c-form input[name="password"]');
  await email.or(passwordField).first().waitFor({ state: 'visible', timeout: 30000 });
  if (await email.isVisible().catch(() => false)) await email.fill(username);
  if (!(await passwordField.isVisible().catch(() => false))) {
    await page.locator('form.pf-c-form button[type="submit"]').first().click();
    await passwordField.waitFor({ state: 'visible', timeout: 30000 });
  }
  await passwordField.fill(password);
  await passwordField.press('Enter');
}

module.exports = { completeLogin };
