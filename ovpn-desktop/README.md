# OVPN Desktop

**A native graphical OpenVPN client for Debian and Ubuntu.**

Import `.ovpn` profiles, connect and disconnect with one click, watch traffic and logs live, and answer password, token and challenge prompts, all from a GTK 3 desktop app that never runs as root.

[فارسی](README.fa.md) · English

![OVPN Desktop while connected](docs/images/en/03-connected.png)

> The profile names in the screenshots ("Office VPN", "Home server") are test profiles.

OVPN Desktop talks to OpenVPN through its [management interface](https://openvpn.net/community-resources/management-interface/). It was written against the OpenVPN 2.7.10 sources (`doc/management-notes.txt`, `doc/gui-notes.txt`) and tested with a real 2.7.10 build and with Ubuntu's OpenVPN 2.6.19.

*This is an independent project, not an official OpenVPN product. "OpenVPN" is a trademark of its owners.*

---

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Install](#install)
- [Quick start](#quick-start)
- [The main window](#the-main-window)
- [Importing a profile (and why it asks questions)](#importing-a-profile-and-why-it-asks-questions)
- [Signing in](#signing-in)
- [Preferences](#preferences)
- [Tray icon and command line](#tray-icon-and-command-line)
- [Security model](#security-model)
- [Troubleshooting](#troubleshooting)
- [Where things are stored](#where-things-are-stored)
- [Limitations of version 1](#limitations-of-version-1)
- [Development](#development)
- [License](#license)

---

## Features

| Area | What you get |
|---|---|
| Profiles | Import `.ovpn` files by button, drag & drop or command line. Certificates and keys they reference are copied into a private per-profile directory. |
| Connecting | One-click connect/disconnect. Reconnection after a drop is done by OpenVPN itself. |
| Live view | Connection phase, tunnel address, connection time, bytes in/out and a live traffic graph. |
| Log | Live OpenVPN log with warning/error highlighting; copy or save it for bug reports. |
| Sign-in | Username/password, private-key password, one-time codes (static and dynamic challenge), text challenges, web sign-in links, proxy credentials. |
| Saved passwords | Stored only in the desktop keyring (libsecret). The app writes nothing to disk. |
| Desktop integration | Tray indicator, notifications, start at login, connect on start. |
| DNS | OpenVPN 2.7's own DNS handling, or a bundled systemd-resolved script for 2.5/2.6 that also prevents DNS leaks on full-tunnel VPNs. |
| Languages | English and Persian (with right-to-left layout). |

## Requirements

- Debian 12 / Ubuntu 22.04 or newer (Python 3.10+). **Tested on Ubuntu 24.04.**
- `openvpn` 2.5 or newer (tested with 2.6.19 and 2.7.10).
- A desktop session with a **polkit agent** (GNOME and KDE have one). Connecting requires administrator authentication.
- Recommended: `gir1.2-ayatanaappindicator3-0.1` (tray icon) and `gir1.2-secret-1` plus a keyring such as gnome-keyring (saved passwords). The app works without them.

All other dependencies are pulled in by the package.

## Install

### From the `.deb` package

Download `ovpn-desktop_<version>_all.deb` (from this repository's *Releases* page, or build it yourself, see below) and install it:

```bash
sudo apt install ./ovpn-desktop_1.0.0_all.deb
```

Then start **OVPN Desktop** from the application menu (category *Network*), or run `ovpn-desktop`.

### Build the package yourself

```bash
git clone <this repository>
cd ovpn-desktop
sudo apt install dpkg-dev gettext        # build tools
make deb                                 # -> build/ovpn-desktop_1.0.0_all.deb
```

### Uninstall

```bash
sudo apt remove ovpn-desktop
# optional: delete your profiles and settings as well
rm -rf ~/.local/share/ovpn-desktop ~/.config/ovpn-desktop
```

Saved passwords can be removed with the *Forget saved password* button or with the *Passwords and Keys* (Seahorse) app.

## Quick start

1. Start the app. With no profiles you see the welcome screen:

   ![Empty state](docs/images/en/01-empty.png)

2. Click **Import profile…** (or the **+** button), pick your `.ovpn` file, or drag the file onto the window.
3. Review the import dialog and click **Import** (see [below](#importing-a-profile-and-why-it-asks-questions)).
4. Turn on the switch next to the profile, or press **Connect**:

   ![Disconnected state](docs/images/en/02-disconnected.png)

5. Enter your administrator password when asked (polkit), then your VPN credentials if the server wants them.
6. When the status turns to **Connected**, you are done. Use **Disconnect** or the switch to leave.

## The main window

**Profile list (sidebar).** Each row shows the name, server, a coloured status dot (grey = disconnected, green = connected, amber = working, red = error) and a switch that toggles the connection. Right-click a profile for rename, edit, forget password and delete.

**Status card.** Large status text with a colour, plus the **Connect / Disconnect** button. While connecting it names the phase ("Contacting server", "Authenticating", "Receiving settings", "Setting up the tunnel"). If the link drops it shows "Connection lost, reconnecting…" while OpenVPN retries.

**Activity tab.** Connected-for, downloaded, uploaded and your VPN address, plus a live graph of download (blue) and upload (orange) speed over roughly the last three minutes. The scale adjusts automatically.

![Activity tab](docs/images/en/03-connected.png)

**Log tab.** The live OpenVPN log. Lines containing "error" are red and "warning" amber. **Copy** puts the whole log on the clipboard and **Save…** writes it to a file.

![Log tab](docs/images/en/04-log.png)

**Profile tab.** Name, servers, device type, sign-in method and storage location, with buttons to **Rename**, **Edit configuration…** (a plain text editor that only saves valid, allowed configurations; disabled while connected), **Forget saved password** and **Delete profile**.

![Profile tab](docs/images/en/05-profile.png)

**Main menu (☰).** Preferences, About and Quit. *Quit* disconnects active VPNs; closing the window does not.

## Importing a profile (and why it asks questions)

An `.ovpn` file can run programs: options such as `up` and `down` execute a command **as administrator**, and `plugin` loads native code. Before importing, OVPN Desktop analyses the file and tells you what it will do:

![Import review](docs/images/en/06-import-review.png)

- **Name and server** of the profile; you can rename it.
- **Missing files.** If the profile references `ca.crt`, `client.key`, etc. that are not next to it, they are listed and not imported. Put them next to the `.ovpn` and import again.
- **Options switched off.** Options that conflict with how this app works (`management*`, `log`, `daemon`, `writepid`, `status`, …) are commented out in the stored copy, not deleted.
- **A red warning if the profile runs commands.** Every command is listed and **Import stays disabled until you tick** *"I trust this profile and allow it to run these commands"*. Only do so for profiles from someone you trust, such as your employer or VPN provider.

A profile without such options imports without any warning.

### Approval is tied to the exact commands

Your approval is bound to a fingerprint of those commands. If the configuration is later edited (by you or by anything else running as your user) and the commands change, you are asked again at connect time:

![Approve commands](docs/images/en/08-approve-commands.png)

### Files that are rejected

- Files larger than 1 MB.
- **Server** configurations (`server`, `tls-server`, …); this is a client.
- Lines longer than 200 characters, or malformed quoting/escapes. OpenVPN splits overlong lines into pieces, which could hide a directive from any scanner, so they are refused. Wrap long base64 data, for example with `fold -w 64`.

## Signing in

When the server asks for something, a dialog appears:

![Credentials dialog](docs/images/en/07-credentials.png)

| Prompt | Notes |
|---|---|
| Username and password | Profiles with `auth-user-pass`. |
| Private key password | When the client key is encrypted. |
| One-time code (static challenge) | An extra field with the text the server provides. |
| Dynamic challenge | A second question after the first login. |
| Web sign-in | The link (`http`/`https` only) opens in your browser; the connection continues once you finish there. |
| Proxy | HTTP or SOCKS proxy credentials. |

> **What has been tested against a real server:** wrong password, error message, retry with the right password, connect. One-time codes, dynamic challenges and web sign-in are covered by unit tests of the protocol parser but were not exercised against a server that offers them.

If the credentials are rejected you see *"The server rejected the credentials. Please try again."* and the dialog reopens; any saved password is cleared so a wrong one is not retried forever.

Tick **Remember in the system keyring** to skip the prompt next time. One-time codes are never saved. Without a keyring the option is not offered.

## Preferences

Main menu ☰ → *Preferences*:

| Option | Effect |
|---|---|
| Start when I log in | Creates an autostart entry (`ovpn-desktop --minimized`). |
| Start minimised to the tray | Starts without a window (only when a tray is available). |
| Keep running in the tray when the window is closed | ✕ only hides the window. |
| Desktop notifications | Connected, connection lost, failed. |
| DNS handling | **Automatic** (default): OpenVPN 2.7 handles DNS itself, older versions use the bundled systemd-resolved script. **Always use systemd-resolved**, or **Leave DNS alone**. |
| Connect automatically on start | Connects one chosen profile when the app starts. |

On a full-tunnel VPN (`redirect-gateway`) the bundled script routes all DNS queries through the tunnel to avoid DNS leaks. It is not used if the profile has its own `up`/`down` scripts.

## Tray icon and command line

**Tray.** With `gir1.2-ayatanaappindicator3-0.1` installed you get a shield icon: outline = disconnected, tick = connected, half-filled = working. Its menu shows the status, one checkable entry per profile, *Open window* and *Quit*. On GNOME the AppIndicator extension must be enabled (it is by default on Ubuntu).

**Closing the window never drops a live VPN.** The app keeps running in the background; start `ovpn-desktop` again (or use the menu entry) to bring the window back. Only *Quit* disconnects.

**Command line.**

```bash
ovpn-desktop                            # open the window
ovpn-desktop --minimized                # start in the tray
ovpn-desktop --connect "Office VPN"     # connect a profile by name (or id)
ovpn-desktop --import my.ovpn           # import a file
ovpn-desktop --version
```

The app is single-instance: running it again forwards the options to the running copy.

## Security model

1. **The GUI never runs as root.** Only the OpenVPN process does, started with `pkexec` through a small helper, `/usr/lib/ovpn-desktop/ovpn-desktop-helper`. The polkit policy is `auth_admin_keep`: you authenticate and it is remembered for a few minutes.
2. **The helper trusts nothing it is given.**
   - The calling user comes from `PKEXEC_UID`, not from arguments.
   - The profile directory and the management socket must belong to that user and must not be writable by others.
   - The profile is **copied into a root-owned directory first**, so it cannot be changed after it has been checked. Symlinks are ignored and sizes are bounded.
   - The configuration is scanned again with the same parser the GUI uses. Options that execute code are **refused** unless they match the commands you approved.
   - Options that would take over the app's own channel or write files as root are always refused.
   - Only an `openvpn` executable that is root-owned and not writable by others is run.
3. **The control channel is private.** OpenVPN connects to the GUI over a unix socket in `XDG_RUNTIME_DIR` (`--management-client`). No TCP port is opened, and if the GUI exits or crashes, OpenVPN shuts itself down.
4. **Passwords** live only in the system keyring. A password containing newlines cannot inject extra management commands (such values are sent base64-encoded).
5. **Sign-in URLs** come from the server; only `http` and `https` are ever opened.

The configuration scanner is a port of OpenVPN's own `parse_line()` so that it cannot be bypassed by tokenizing differently (quotes only at token start, comment characters, `--` prefixes, inline `<tag>` blocks that end at a line *starting with* `</tag>`, and `setenv opt` re-injection). Edge cases were checked against the real OpenVPN 2.7.10 binary.

To report a vulnerability, please contact the maintainers privately instead of opening a public issue.

## Troubleshooting

Open the **Log** tab first; most problems are explained there.

| Symptom | Cause / fix |
|---|---|
| Stuck on "Waiting for authorisation…" | No password prompt appeared. Make sure a polkit agent is running (minimal desktops need one, e.g. `policykit-1-gnome` or `lxpolkit`). |
| `authorisation was cancelled` | The password prompt was closed or the password was wrong. Connect again. |
| `no trusted openvpn binary was found` | `openvpn` is not installed or not root-owned: `sudo apt install openvpn`. |
| `the profile runs commands that have not been approved` | Connect again to get the approval dialog. |
| "This profile cannot be used" | The configuration has a disallowed option or a syntax error; the message names the line. Fix it with *Edit configuration…*. |
| "Authentication failed" | Wrong username or password; the dialog reappears. |
| Connected but sites do not load | Usually DNS. Try *Always use systemd-resolved* and look for `dns`/`route` lines in the log. |
| No tray icon | `sudo apt install gir1.2-ayatanaappindicator3-0.1`; on GNOME enable the AppIndicator extension. |
| Passwords are not saved | The keyring (gnome-keyring/KWallet) is not running or is locked. |
| Missing icons | `sudo apt install librsvg2-common`. |

Run `ovpn-desktop` from a terminal to see the app's own messages.

## Where things are stored

| Path | Content |
|---|---|
| `~/.local/share/ovpn-desktop/profiles/<id>/` | `config.ovpn`, `meta.json` and copied certificates/keys (mode 0600) |
| `~/.config/ovpn-desktop/settings.json` | Preferences |
| `~/.config/autostart/ovpn-desktop.desktop` | Autostart entry (if enabled) |
| `$XDG_RUNTIME_DIR/ovpn-desktop/` | Temporary control sockets, removed on disconnect |
| `/run/ovpn-desktop/` | Root-owned snapshot of the profile while connected, removed afterwards |
| `/usr/lib/ovpn-desktop/` | The root helper and the DNS script |

## Limitations of version 1

- No kill switch or firewall rules.
- One tunnel at a time; connecting another profile disconnects the current one.
- No PKCS#11 certificate selection (`NEED-OK` and `NEED-STR` requests are handled).
- Profiles that rely on custom scripts run them only after your explicit approval.
- GTK 3 only (no GTK 4 / libadwaita); Linux only. Tested on Ubuntu 24.04 only; other Debian/Ubuntu releases are expected to work based on the package dependencies.

## Development

### Layout

```
src/ovpn_desktop/
  protocol.py     management-interface protocol (sans-IO, unit-testable)
  configscan.py   security scanner, a port of OpenVPN's config tokenizer (stdlib only)
  profile.py      profile storage, import, settings
  session.py      one connection: private socket, helper process, GLib events
  controller.py   glue between sessions, dialogs, keyring and notifications
  secrets_store.py  libsecret wrapper
  ui/             window, dialogs, traffic graph, tray
helper/           ovpn-desktop-helper (runs as root via pkexec), ovpn-desktop-dns
data/             desktop entry, polkit policy, icons
packaging/        build-deb.sh
po/               translations (fa.po)
tests/
```

### Run from a checkout

```bash
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 \
                 gir1.2-secret-1 openvpn librsvg2-common
./ovpn-desktop
```

Connecting needs the privileged helper. Either install the package, or point the app at the checkout's helper and an elevation command of your choice:

```bash
OVPN_DESKTOP_HELPER=$PWD/helper/ovpn-desktop-helper OVPN_DESKTOP_ELEVATE="sudo" ./ovpn-desktop
```

### Tests

| Test | Needs | What it covers |
|---|---|---|
| `python3 -m unittest tests.test_core` | nothing | protocol parser and config scanner (36 tests) |
| `sudo python3 -m unittest tests.test_helper` | root, `openvpn` (`OPENVPN_BIN=/usr/sbin/openvpn`) | everything the root helper must refuse (9 tests) |
| `tests/integration_real_openvpn.py` | root, an OpenVPN server on `127.0.0.1:11940` | a real connection through helper and session |
| `tests/integration_auth.py` | root, a server on `:11941` with `auth-user-pass-verify` | wrong, then right, password |
| `tests/gui_screenshots.py`, `tests/gui_dialog_shots.py` | Xvfb | drives the real UI and regenerates the screenshots in `docs/images` |

The integration tests expect a throw-away PKI in `$PKI` (default `/tmp/pki`: `ca.crt`, `client.crt`, `client.key`, `tc.key`). GitHub Actions runs the unit and helper tests and builds the package (`.github/workflows/ci.yml`).

### Translating

`po/ovpn-desktop.pot` is the template. Copy it to `po/<lang>.po`, translate, and add the `msgfmt` call to `packaging/build-deb.sh`. For right-to-left languages add the language code to `RTL_LANGS` in `src/ovpn_desktop/i18n.py`.

### How it talks to OpenVPN

The GUI listens on a unix socket and the helper starts OpenVPN with `--management <socket> unix --management-client --management-hold --management-query-passwords --auth-retry interact`. On `>HOLD` the app sends `version 6`, `state on`, `bytecount 2`, `log on all` and `hold release`, then reacts to `>STATE`, `>BYTECOUNT`, `>LOG`, `>PASSWORD`, `>INFOMSG`, `>NEED-OK` and `>NEED-STR`. Stopping sends `signal SIGTERM`; if OpenVPN does not exit, the socket is closed, which OpenVPN treats as a request to terminate.

## License

GPL-2.0-or-later. See [LICENSE](LICENSE).
