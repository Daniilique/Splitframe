# Publishing Splitframe on Google Play

Everything Play Console asks for, ready to paste, plus how to remake it. The app is free to install and has no ads. It works fully for 7 days from the first connection, then needs a one-time purchase of US$4.99. Play has no trial for paid apps, so the app is listed as *Free* with an in-app purchase.

## What's where

| Play Console asks for | Here |
|---|---|
| App name (≤ 30) | [title.txt](../../fastlane/metadata/android/en-US/title.txt) |
| Short description (≤ 80) | [short_description.txt](../../fastlane/metadata/android/en-US/short_description.txt) |
| Full description (≤ 4000) | [full_description.txt](../../fastlane/metadata/android/en-US/full_description.txt) |
| Release notes (≤ 500) | [changelogs/default.txt](../../fastlane/metadata/android/en-US/changelogs/default.txt); for a later release, add `changelogs/<versionCode>.txt` |
| App icon, 512 × 512 | [images/icon.png](../../fastlane/metadata/android/en-US/images/icon.png) |
| Feature graphic, 1024 × 500 | [images/featureGraphic.png](../../fastlane/metadata/android/en-US/images/featureGraphic.png) |
| Phone screenshots (2–8) | [images/phoneScreenshots/](../../fastlane/metadata/android/en-US/images/phoneScreenshots) (9:16, 1080 × 1920) |
| 10-inch tablet screenshots | [images/tenInchScreenshots/](../../fastlane/metadata/android/en-US/images/tenInchScreenshots) (16:9, 2560 × 1440). Upload the same files as 7-inch screenshots too. |
| Privacy policy URL | `https://daniilique.github.io/privacy.html` |
| Website | `https://daniilique.github.io` |
| App bundle | The **play-bundle** artifact of the release workflow's run for the version's tag (signed with the release key) |

**Other languages.** *Grow → Store presence → Main store listing → Manage translations* takes the name, both descriptions and the release notes from the folder of the same code next to `en-US`: `uk`, `es-419`, `es-ES`, `pt-BR`, `de-DE`, `fr-FR`, `ja-JP` and `ru-RU`. Play shows the English pictures where a language has none. When the English text changes, change it in every folder.

The folder follows fastlane's layout (`fastlane supply` can upload it later), but everything can be pasted by hand.

## Before the first upload

1. **Create the developer account** at play.google.com/console (a one-time US$25 fee, and an identity check). A personal account is fine.
2. **Choose a support email.** Play shows it publicly on the store page. Use an address made for this, not a personal or work one.
3. **New personal accounts must test first.** Before the app can go to production, a closed test needs **at least 12 testers opted in for 14 days in a row**, and Google expects them to actually use it. Everyone needs a computer to connect to: best a Windows PC, as Mac and Linux support is still experimental. Recruit people who have one, and ask them to connect a few times during the two weeks.

## Create the app

*All apps → Create app*: name **Splitframe: Second Monitor**, default language English (United States), **App**, **Free** (the purchase is inside the app). Accept the declarations.

### The purchase

1. **Payments profile:** *Settings → Payments profile* asks for a legal name, an address and a bank account. Before finishing, check which of these Play shows publicly on the store page.
2. **Upload a bundle that has the purchase** (0.18.0 or later) to internal testing first; Play Console may not offer products before that.
3. **Create the product:** *Monetize → Products → One-time products*. The ID must be exactly **`full_version`** (it's in [Billing.kt](../../android/app/src/play/java/dev/splitframe/Billing.kt), and an ID can't be changed or used again). Name *Full version*, description *Keep using Splitframe after the free trial. Pay once.* Add one **Buy** purchase option at **US$4.99**, let Play work out the other countries' prices, and **activate** it.
   In the product's own translations, paste:

   | Language | Name | Description |
   |---|---|---|
   | Ukrainian | Повна версія | Користуйтеся Splitframe і після пробного періоду. Один платіж. |
   | Spanish | Versión completa | Sigue usando Splitframe después de la prueba gratuita. Un solo pago. |
   | Portuguese (Brazil) | Versão completa | Continue usando o Splitframe depois do teste grátis. Pague uma única vez. |
   | German | Vollversion | Nutze Splitframe nach der Testzeit weiter. Einmal zahlen. |
   | French | Version complète | Continuez à utiliser Splitframe après l'essai gratuit. Un seul paiement. |
   | Japanese | 完全版 | 無料体験の後もSplitframeを使い続けられます。支払いは一度だけです。 |
   | Russian | Полная версия | Пользуйтесь Splitframe и после пробного периода. Один платёж. |
4. **License testers:** add your own Google account under *Settings → License testing*. It can then buy without being charged. Closed testers who aren't license testers pay real money after 7 days, so add their accounts too.
5. **Try it before anyone else does:** the price shows, a purchase unlocks the app, *I've already bought it* finds it again after reinstalling, and a refund locks it again.

A trial starts over when the app is reinstalled. Preventing that would need an account or a server.

### Play App Signing: use the existing release key

Play should sign with the same key as the GitHub releases (certificate SHA-256 in [android/release-cert.sha256](../../android/release-cert.sha256)). Then the Play app and the GitHub/PC copy update each other, and nobody has to uninstall to switch.

Before the first release, under *Test and release → App integrity → Play app signing*, choose **Use a different key → Export and upload a key from Java keystore**, then:

1. Download **pepk.jar** and the **encryption public key** that the page offers.
2. Run the command the page shows, filled in like this (in the folder with `pepk.jar`):
   ```
   java -jar pepk.jar --keystore="$HOME/UltraDisplay-signing-key/ultradisplay-release.jks" --alias=release-key --output=splitframe-key.zip --include-cert --rsa-aes-encryption --encryption-key-path=encryption_public_key.pem
   ```
   It asks for the keystore password and then the key password (the same one, in the key folder). Type it yourself; don't paste it into a chat or a file.
3. Upload `splitframe-key.zip`, then delete it.

Don't register a separate upload key. The release workflow signs the bundle with the release key, and Play accepts that as the upload key too.

**Back up the key folder** (an encrypted backup somewhere other than this Mac) before going further. If it's lost, the GitHub copy can't be updated any more, and Play's copy can be updated only after you go through Play's upload key reset.

## App content (Policy → App content)

| Form | Answer |
|---|---|
| Privacy policy | The URL above |
| Ads | **No, my app does not contain ads** |
| App access | **All or some functionality is restricted**; add the instructions below |
| Content rating | Questionnaire category **All other app types** (utility). Answer **No** to everything: no violence, sex, language, drugs, gambling or user-generated content, and no sharing with other users (the app talks only to the user's own PC). Expect *Everyone* / PEGI 3. |
| Target audience | **18 and over** only. It's a tool for PC owners; choosing under-13 ages would bring in the Families policy for no reason. Answer that the app doesn't appeal to children. |
| News app | No |
| Data safety | See below |
| Government app | No |
| Financial features | None |
| Health | None |
| Advertising ID | **No** (its manifest has no `AD_ID` permission; its only library is Google Play Billing) |

### Data safety

- *Does your app collect or share any of the required user data types?* **No.**

  Why that's right: everything the app sends goes over TLS to the user's own PC running the user's own copy of Splitframe. Nothing reaches the developer or any third party, and the developer can't read any of it. Play doesn't count data as collected when it's end-to-end encrypted so that only the sender and the recipient can read it ([Play's Data safety help](https://support.google.com/googleplay/android-developer/answer/10787469)).
- **The purchase:** Google Play collects the payment details itself, and the app never gets them. The app reads from Play whether it's bought and keeps that on the tablet. The payment library's own usage logs are turned off in [the play build's manifest](../../android/app/src/play/AndroidManifest.xml). Check Google's current help on purchases before answering, in case it wants *Purchase history* declared.
- No accounts, so no account deletion URL.

If a reviewer disagrees, the fallback answers: *collected* (not shared), **App activity → Other user-generated content** (copied text) and **App info and performance → Other** (screen size, model), **processed ephemerally**, **encrypted in transit**, required for **App functionality**, users can't request deletion because nothing is stored by the developer.

### App access instructions (for the reviewers)

Paste into *App access → Add instructions*. Name: *Connecting to a computer*. Record a short screen video of the app streaming (phone camera on a tablet next to a PC is fine), upload it to YouTube as **unlisted**, and put its link in the last line:

```
Splitframe is a second-monitor app: it shows a computer's extra screen on the Android device. It needs the free Splitframe program running on the computer. Windows 10 or 11 is the best choice for a review; Mac and Linux versions exist too, but are experimental. There is no login and no account. The app works fully for 7 days from the first connection, so no purchase is needed for a review.

The app's "Get Splitframe for your computer" and "Send the link to my computer" buttons lead to https://daniilique.github.io , our own page for downloading that computer program. Nothing is sold there, and it does not install anything on the Android device. The program is not signed with a paid certificate, so Windows may say "Windows protected your PC": click More info, then Run anyway.

To test:
1. On a Windows 10/11 PC, open https://daniilique.github.io and click Download for Windows, then run the file. It adds a virtual monitor and an icon next to the clock.
2. Put the Android device on the same Wi-Fi network as the PC and open Splitframe. The PC appears in the list; tap its red Connect button.
3. The PC's status page asks to allow the new device, and both screens show the same 6-digit code. Click Allow on the PC. The device then shows the PC's second screen; touch works as a mouse, and the device's keyboard types on the PC.
(USB also works: connect a cable with USB debugging on, and tap "USB cable".)

Without a PC, the app shows its connect and settings screens only.
A video of the app working: <unlisted YouTube link>
```

## Store listing (Grow users → Store presence → Main store listing)

Paste the texts and upload the images from the table at the top. Also:

- **App category:** Productivity. **Tags:** pick the closest offered, e.g. *Productivity*, *Remote desktop*.
- **Contact details:** the support email, and the website.
- **Store settings:** contains ads **No**; in-app purchases **Yes**.

Don't mention other apps or brands in the listing (Play's metadata policy). The systems the program runs on (Windows, Mac, Linux) are needed to say what works, so they may stay.

## Releasing

1. **Internal testing** (instant, up to 100 testers by email): *Test and release → Testing → Internal testing → Create new release*, upload the `.aab`, paste the release notes, roll out. Install it yourself from the opt-in link and check that it connects.
2. **Closed testing:** create a track (e.g. *Testers*), add the 12+ testers' Google accounts (an email list or a Google Group), upload the same bundle, roll out, and send them the opt-in link. Start the 14 days as early as possible.
3. **Production access:** after 14 days with 12+ opted-in testers, *Dashboard → Apply for production* asks a few questions about the test (how you recruited testers, what feedback you got, what you changed). Answer honestly; approval usually takes a few days.
4. **Production:** create a release from the bundle you tested. It must have the trial and the purchase (0.18.0 or later), or people who got the app free would lose it later. The first review can take several days.

**Version codes** come from the tag (`v1.2.3` → 10203), so a new Play release always needs a new tagged version. Play rejects a version code it has seen before, in any track.

The Play build differs from the GitHub one in two ways. It doesn't offer updates from the PC and has no permission to install apps, because Play updates it. And it has the trial and the purchase; the GitHub app is free.

## The day the app is live

Until then, the computer and the GitHub releases hand out the free app, because there's no other way to get it. Once anyone can install the app from Google Play, stop that:

1. **Check the page first:** https://play.google.com/store/apps/details?id=dev.splitframe opens in a private browser window.
2. **Turn the switch:** in [release.yml](../../.github/workflows/release.yml), change `'github'` to `'play'` in the `ANDROID_APP` line at the top. The next releases then have no APK, and the setups come without the app: the QR code and the computer's page lead to Google Play, and nothing is installed over USB. To try it before, run the **Release** workflow by hand with *play*: it publishes nothing.
3. **Update the README:** getting the app (*On the tablet*, *Upgrade*), the question about the Play Store, the *Building and releasing* section, and the changelog. Say there that the app from GitHub gets no more updates.
4. **Update the website:** in `privacy.html`, take out the direct version where it no longer applies, and change the date. On the download page, add a link to the app on Google Play.
5. **Stop keeping APKs:** remove the *Upload APKs* step from [android.yml](../../.github/workflows/android.yml). Anyone signed in to GitHub can download them.
6. **Publish a new version**, and check its QR code with a tablet.

People who have the app from GitHub keep it, without updates. To change to the one from Google Play they uninstall it first. The older releases keep their APKs unless they're deleted, and the source stays public under the MIT License.

## Remaking the images

The art, except the feature graphic, is HTML rendered by Chrome. From the repository's root:

```sh
chrome="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
shot() { "$chrome" --headless=new --disable-gpu --hide-scrollbars --allow-file-access-from-files --screenshot="$1" --window-size="$2" "file://$PWD/$3"; }
shot packaging/play/art/desktop.png 2560,1600 packaging/play/art/desktop.html
shot fastlane/metadata/android/en-US/images/icon.png 512,512 packaging/play/art/icon.html
```

- [desktop.html](art/desktop.html) is the made-up PC desktop seen in the screenshots. It uses no real apps or brands.
- [desktop2.html](art/desktop2.html) is a second one, made into `desktop2.png` the same way.
- The screenshots are the plain ones in [art/screens/](art/screens) put on the empty tablets and phones in [art/backgrounds/](art/backgrounds), which were made with an AI image generator. After changing any of them, run `python packaging/play/art/screenshots.py` (needs Pillow).
- [icon.html](art/icon.html) renders [docs/images/logo.svg](../../docs/images/logo.svg).
- [feature.webp](art/feature.webp) is the original of the feature graphic, made with an AI image generator. It's wider than Play's 1024 × 500, so it's trimmed at the edges and its plain background is stretched at the top:

```sh
ffmpeg -i packaging/play/art/feature.webp -filter_complex "[0]format=gbrp,crop=1448:634:12:2,split=2[a][b];[a]crop=1448:54:0:0,scale=1448:127:flags=bicubic[t];[b]crop=1448:580:0:54[m];[t][m]vstack=2,scale=1024:500:flags=lanczos,format=rgb24" -frames:v 1 fastlane/metadata/android/en-US/images/featureGraphic.png
```

### Screenshots

The host has two hidden options for this: `--test-image FILE` streams a still image instead of the screen, and `--pc-name NAME` replaces the computer's name, so no real desktop or machine name shows. Any OS with FFmpeg works:

```sh
cd host
python3 splitframe_host.py --test-image ../packaging/play/art/desktop.png --pc-name DESKTOP-STUDIO \
  --no-adb --no-audio --encoder libx264 --fps 30 --apk /nonexistent
```

For a phone, render `desktop.html` at the phone's own size (2400,1080) and stream that instead. An emulator reaches the host at `10.0.2.2`. Clean the status bar with demo mode:

```sh
adb shell settings put global sysui_demo_allowed 1
demo() { adb shell am broadcast -a com.android.systemui.demo -e command "$@"; }
demo enter
demo clock -e hhmm 1000
demo network -e wifi show -e level 4 -e mobile hide
demo battery -e level 100 -e plugged false
demo notifications -e visible false
adb exec-out screencap -p > shot.png
```

Save the plain screenshots in `packaging/play/art/screens` and run `screenshots.py` (above). Play's rules for screenshots: PNG or JPEG **without transparency** (`ffmpeg -i in.png -pix_fmt rgb24 out.png` removes it), each side 320–3840 px, and the long side at most twice the short one. A plain phone screenshot (20:9) is too long for that; on a background it fits.
