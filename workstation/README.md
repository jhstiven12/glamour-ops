# Workstation installer

Prepares a Fedora Workstation PC for a branch employee who is an operator in
the admin panel and a cashier in the POS, and who does not use Linux.

It leaves a standard (non-administrator) account with a GNOME desktop, a
macOS-like look (blurred floating dock, translucent top bar, window buttons on
the left, WhiteSur icons, Inter typeface) and these shortcuts: files, GLAMOUR
POS, GLAMOUR Admin, WhatsApp, Instagram, TikTok, ChatGPT, YouTube, music
(YouTube Music), Google Chrome, OnlyOffice and the print agent.

## Build

```bash
VERSION=1.0.0 workstation/build.sh
```

Leaves `workstation/dist/glamour-workstation-<version>.sh`, a single file that
carries everything, including the print agent installer taken from
`../print-agent/dist`.

## Install

Copy the `.sh` file to the PC and run it from a terminal:

```bash
sudo bash glamour-workstation-1.1.0.sh
```

It opens a menu in the terminal:

| Option | What it does |
|---|---|
| Instalar todo | asks for the person, the account, the password and the two addresses, then installs everything |
| Cambiar las direcciones | points the POS and admin shortcuts somewhere else |
| Reparar los accesos y la barra | puts the shortcuts, dock and wallpaper back for an account |
| Impresoras | installs the print agent, or adds the label printer queue |
| Comprobar | checks every piece and lists what failed |
| Desinstalar | removes the account (after confirming) and what was installed for it |

Every option also has a flag for unattended use;
`bash glamour-workstation-1.1.0.sh --help` lists them. Step output goes to
`/var/log/glamour-workstation.log`.

## What it does not do

- It does not create the application accounts. The operator is created in
  Admin → Usuarios and the cashier in POS → Cajeros.
- It does not lock the PC down as a kiosk.

## Notes

- Each app window uses its own Chrome profile under
  `~/.local/share/glamour-workstation/`. The HTTP cache goes to the session's
  memory folder (`/run/user/<uid>/glamour-workstation-cache`) and disappears on
  logout; cookies stay, so the person remains signed in.
- Ads: Chrome only takes forced extensions from a system policy, so the
  installer writes `/etc/opt/chrome/policies/managed/glamour-workstation.json`
  with uBlock Origin Lite. It reaches every account on the PC; `--no-ad-blocker`
  skips it.
- The dock matches a running window to its shortcut through the window name
  Chrome derives from the address. Changing an address must go through the
  installer so the shortcut is regenerated.
- An account that this installer did not create is never modified unless
  `--existing-user` is passed.
- Icons are the WhiteSur theme (macOS style, GPL-3.0), pinned to one commit in
  `build.sh` and installed in `/usr/share/icons/WhiteSur`; only the account
  set up by the installer uses it.
- Run from an account without administrator rights, the installer asks through
  polkit for the password of someone who is an administrator.
