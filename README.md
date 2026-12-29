# Cyberdeck App Store

> **[💖 Help me keep this free - Sponsor Now →](https://github.com/sponsors/venuspcs)**

Cyberdeck App Store brings apps, app updates and system updates for Cyberdeck OS into one place. It runs on Cyberdeck OS PCs and, where the edition supports it, on Cyberdeck OS Phone Edition.

Richard Colbert, a disabled Navy vet, makes Cyberdeck App Store and Cyberdeck OS, a free Linux desktop built on Debian.

## Features

- **Cyberdeck category first.** The Cyberdeck category lists every release from the signed Unified Release System feed, grouped as Software, Operating system, Mobile / web apps, Browser extensions and Bots: AIME, CyberShield, CyberNAS, CyberVault, RootVault, LinMuse.ai, Cyberdeck Password Manager, Humanity Ascends, Cyberdeck App Store, Cyberdeck OS, The Neighborhood for Android, The Neighborhood web app, Social Media Signature, X Analytics Returns and the bots.
- **Unified release feed.** The store checks the Ed25519 signature on `release-catalog.json` from the Unified Release System. It ships a signed copy and downloads the newest signed copy from the Unified Release System release on GitHub when it checks for updates. A feed that fails the signature check is ignored.
- **Every repo in one view.** Categories browse Debian (APT) packages and Flatpak apps from Flathub side by side, with a source filter and one search box across all sources.
- **Updates in one place.** App updates and system updates show together, and the Updates view lists every VeteranPrepper release with its latest version and the version on this device. Nothing installs until you choose an update button, and admin actions ask for your password only then.
- **Live update progress.** After the password is accepted, the progress panel shows live apt and Flatpak output, and a missed status check retries instead of freezing the display.
- **Background update checks.** A user timer checks for updates about 5 minutes after login and every 6 hours, and sends a notification when updates are ready. You can turn this off in the store.
- **Signed catalog.** The Cyberdeck catalog carries an Ed25519 signature, and the store checks it every time it loads. The store refuses an unsigned or changed catalog.
- **SHA-256 checks.** Every direct download passes a SHA-256 check before anything installs, and a file that fails the check never installs. Downloads come only from GitHub over HTTPS with TLS 1.2 or newer.
- **Safe unpacking.** Archives that hold links, special files or paths outside their folder never unpack.
- **Local only.** The store window is a local page served on 127.0.0.1 with a per-session token.
- **Fits each edition.** The store hides what a system cannot use, so Lite and Raspberry Pi systems see only what fits them.
- **Light and dark themes.** Follow the system, or pick Light or Dark.

## Screenshots

These screenshots show Cyberdeck App Store 1.1.0 running on Linux.

**Cyberdeck category, light mode.** The Cyberdeck category comes first and lists every VeteranPrepper release from the signed Unified Release System feed.

![Cyberdeck App Store 1.1.0 on Linux, Cyberdeck category in light mode](https://raw.githubusercontent.com/venuspcs/cyberdeck-app-store/main/screenshots/linux-cyberdeck-category-light.png)

**Cyberdeck category, dark mode.**

![Cyberdeck App Store 1.1.0 on Linux, Cyberdeck category in dark mode](https://raw.githubusercontent.com/venuspcs/cyberdeck-app-store/main/screenshots/linux-cyberdeck-category-dark.png)

**Updates, light mode.** App updates, system updates and every VeteranPrepper release show in one view.

![Cyberdeck App Store 1.1.0 on Linux, Updates view in light mode](https://raw.githubusercontent.com/venuspcs/cyberdeck-app-store/main/screenshots/linux-updates-light.png)

**Updates, dark mode.**

![Cyberdeck App Store 1.1.0 on Linux, Updates view in dark mode](https://raw.githubusercontent.com/venuspcs/cyberdeck-app-store/main/screenshots/linux-updates-dark.png)

## Install

Download the packages from the [latest release](https://github.com/venuspcs/cyberdeck-app-store/releases/latest).

### Debian package (needs an admin password)

```sh
sudo apt install ./cyberdeck-app-store_1.1.0_all.deb
```

### User install (no admin password)

```sh
tar -xzf cyberdeck-app-store-1.1.0-user.tar.gz
cd cyberdeck-app-store-1.1.0
./install-user.sh
```

To remove the user install, run `./uninstall-user.sh` from the same folder.

Open **Cyberdeck App Store** from the application menu, or run `cyberdeck-app-store`.

### Requirements

- Linux with Python 3.9 or newer and `openssl`
- `flatpak` for Flatpak apps, `pkexec` for admin actions, and Waydroid for Android APKs (optional)

## Verify your download

```sh
sha256sum -c cyberdeck-app-store-1.1.0-SHA256SUMS --ignore-missing
```

## Command line

```sh
cyberdeck-app-store --version
cyberdeck-app-store --check-catalog
cyberdeck-app-store --list
cyberdeck-app-store --check-updates
```

## Source

`cyberdeck-app-store-1.1.0-source.tar.gz` holds the full source. To run it from the source folder:

```sh
python3 -m cyberdeck_app_store --check-catalog
python3 -m cyberdeck_app_store
```

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).

## Why it's free

Cyberdeck App Store is free for everyone. Read why here: [Why It's Free!](https://www.veteranprepper.org/p/why-its-free.html)

Website: https://www.veteranprepper.org

## Screenshots (Design Playbook v1.1.0)

| Light Mode | Dark Mode |
| --- | --- |
| ![Cyberdeck App Store Light](docs/screenshots/design-playbook-gate/main-light-1280.png) | ![Cyberdeck App Store Dark](docs/screenshots/design-playbook-gate/main-dark-1280.png) |
