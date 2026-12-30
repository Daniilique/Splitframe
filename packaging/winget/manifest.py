"""Writes the winget manifests for a Splitframe release, ready to submit to microsoft/winget-pkgs.

    python packaging/winget/manifest.py 0.6.0 path/to/Splitframe-Setup-0.6.0.exe [--out DIR] [--date 2026-12-24]

The setup file must be the one on the release page: its SHA-256 goes into the manifest, and winget
refuses a download that doesn't match. The manifests go to DIR/manifests/d/Daniilique/Splitframe/<version>,
the layout winget-pkgs uses. To check them on Windows: winget validate <that folder>.
To try the install from them: winget install --manifest <that folder>.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import os
import sys

IDENTIFIER = "Daniilique.Splitframe"
REPO = "https://github.com/Daniilique/Splitframe"
MANIFEST_VERSION = "1.28.0"
# The setup's AppId (host/installer/Splitframe.iss); Inno Setup registers it with an "_is1" suffix.
PRODUCT_CODE = "{8549BD37-F81B-4064-9087-632BC82DD19B}_is1"

HEADER = "# yaml-language-server: $schema=https://aka.ms/winget-manifest.{kind}.{version}.schema.json\n\n"


def manifests(version: str, sha256: str, date: str) -> dict[str, str]:
    url = f"{REPO}/releases/download/v{version}/Splitframe-Setup-{version}.exe"
    common = f"PackageIdentifier: {IDENTIFIER}\nPackageVersion: {version}\n"
    tail = f"ManifestVersion: {MANIFEST_VERSION}\n"
    return {
        f"{IDENTIFIER}.yaml": HEADER.format(kind="version", version=MANIFEST_VERSION) + common
        + "DefaultLocale: en-US\nManifestType: version\n" + tail,
        f"{IDENTIFIER}.installer.yaml": HEADER.format(kind="installer", version=MANIFEST_VERSION) + common
        + f"""MinimumOSVersion: 10.0.17763.0
InstallerType: inno
Scope: machine
InstallModes:
- interactive
- silent
- silentWithProgress
UpgradeBehavior: install
ElevationRequirement: elevatesSelf
ProductCode: '{PRODUCT_CODE}'
ReleaseDate: {date}
Installers:
- Architecture: x64
  InstallerUrl: {url}
  InstallerSha256: {sha256.upper()}
  AppsAndFeaturesEntries:  # what Windows lists under installed apps (the setup's AppPublisher is "Splitframe")
  - DisplayName: Splitframe
    Publisher: Splitframe
    ProductCode: '{PRODUCT_CODE}'
ManifestType: installer
""" + tail,
        f"{IDENTIFIER}.locale.en-US.yaml": HEADER.format(kind="defaultLocale", version=MANIFEST_VERSION) + common
        + f"""PackageLocale: en-US
Publisher: Daniilique
PublisherUrl: https://github.com/Daniilique
PublisherSupportUrl: {REPO}/issues
PrivacyUrl: https://daniilique.github.io/privacy.html
PackageName: Splitframe
PackageUrl: {REPO}
License: MIT
LicenseUrl: {REPO}/blob/main/LICENSE
ShortDescription: Use an Android tablet as a second monitor for a Windows PC, over Wi-Fi or USB.
Description: |-
  Splitframe adds a virtual monitor to Windows and streams it to an Android tablet, with touch, pen,
  keyboard and sound. The connection is encrypted, and a tablet pairs with the PC once.
  The setup includes everything it needs; the tablet gets the app from the PC.
Moniker: splitframe
Tags:
- android
- second-monitor
- second-screen
- tablet
- virtual-display
- screen-extender
ReleaseNotesUrl: {REPO}/releases/tag/v{version}
ManifestType: defaultLocale
""" + tail,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("version", help="e.g. 0.6.0 (no v)")
    ap.add_argument("setup", help="the release's Splitframe-Setup-<version>.exe")
    ap.add_argument("--out", default=".", help="where to put the manifests/ folder")
    ap.add_argument("--date", default=datetime.date.today().isoformat(), help="release date, YYYY-MM-DD")
    args = ap.parse_args()
    if args.version.startswith("v"):
        sys.exit("Give the version without the v, e.g. 0.6.0")
    if os.path.basename(args.setup) != f"Splitframe-Setup-{args.version}.exe":
        sys.exit(f"Expected Splitframe-Setup-{args.version}.exe, got {os.path.basename(args.setup)}")
    with open(args.setup, "rb") as f:
        sha256 = hashlib.sha256(f.read()).hexdigest()
    folder = os.path.join(args.out, "manifests", "d", "Daniilique", "Splitframe", args.version)
    os.makedirs(folder, exist_ok=True)
    for name, text in manifests(args.version, sha256, args.date).items():
        with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print(os.path.join(folder, name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
