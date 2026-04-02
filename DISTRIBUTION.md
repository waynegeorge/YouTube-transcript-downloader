# Distribution Setup

Manual steps required to complete cross-platform distribution.

---

## 1. Create macOS Icon

Convert `icon.ico` to `icon.icns` for the macOS app bundle.

**On your Mac:**

```bash
# Create an iconset directory with required sizes
mkdir icon.iconset
sips -z 16 16     icon.png --out icon.iconset/icon_16x16.png
sips -z 32 32     icon.png --out icon.iconset/icon_16x16@2x.png
sips -z 32 32     icon.png --out icon.iconset/icon_32x32.png
sips -z 64 64     icon.png --out icon.iconset/icon_32x32@2x.png
sips -z 128 128   icon.png --out icon.iconset/icon_128x128.png
sips -z 256 256   icon.png --out icon.iconset/icon_128x128@2x.png
sips -z 256 256   icon.png --out icon.iconset/icon_256x256.png
sips -z 512 512   icon.png --out icon.iconset/icon_256x256@2x.png
sips -z 512 512   icon.png --out icon.iconset/icon_512x512.png
sips -z 1024 1024 icon.png --out icon.iconset/icon_512x512@2x.png
iconutil -c icns icon.iconset -o icon.icns
rm -rf icon.iconset
```

If you only have `icon.ico`, convert it to a high-resolution PNG first (e.g. with an online converter or ImageMagick: `magick icon.ico icon.png`), then run the commands above.

Place `icon.icns` in the project root alongside `icon.ico`.

---

## 2. Update Bundle Identifiers and Publisher Info

### macOS spec file

In `YouTube Transcript Downloader.macos.spec`, replace the placeholder bundle identifier:

```python
bundle_identifier='com.yourdomain.yt-transcript-dl',
```

Use your reverse-domain format (e.g. `com.waynegeorge.yt-transcript-dl`).

### Inno Setup installer

In `installer.iss`, update the publisher name:

```ini
AppPublisher=Your Name
```

---

## 3. Windows Code Signing Certificate

### Option A: SignPath.io (free for open source)

1. Go to [signpath.io](https://signpath.io) and apply for the open source programme
2. Link your public GitHub repository
3. SignPath signs your builds via CI — no local certificate needed
4. Follow their GitHub Actions integration guide to replace the `signtool` steps in `release.yml`

### Option B: EV Certificate (instant SmartScreen trust)

1. Purchase from [SSL.com](https://www.ssl.com/certificates/ev-code-signing/) (~$350/yr) or [Sectigo](https://sectigo.com/ssl-certificates-tls/code-signing) (~$400/yr)
2. Complete business verification (1-2 weeks)
3. You will receive a hardware token (USB) or cloud-based signing key
4. Export the certificate as a `.pfx` file
5. Base64-encode it: `certutil -encode cert.pfx cert.b64` (Windows) or `base64 -i cert.pfx -o cert.b64` (macOS)
6. Add GitHub secrets:
   - `WINDOWS_CERT_BASE64` — contents of `cert.b64`
   - `WINDOWS_CERT_PASSWORD` — the password you set when exporting the `.pfx`

### Option C: OV Certificate (cheaper, slower SmartScreen trust)

Same process as Option B but from providers like Certum (~$60-80/yr for individuals). SmartScreen warnings will appear initially and decrease over thousands of downloads.

---

## 4. Apple Developer Programme (macOS signing + notarisation)

1. Join at [developer.apple.com/programs](https://developer.apple.com/programs/) ($99/yr)
2. In **Certificates, Identifiers & Profiles**, create a **Developer ID Application** certificate
3. Download and install it in your Mac's Keychain
4. Find your signing identity name:
   ```bash
   security find-identity -v -p codesigning
   ```
   It will look like: `Developer ID Application: Your Name (TEAM_ID)`
5. Export the certificate + private key as a `.p12` file from Keychain Access
6. Base64-encode it: `base64 -i cert.p12 -o cert.b64`
7. Create an app-specific password at [appleid.apple.com](https://appleid.apple.com) (under Sign-In and Security > App-Specific Passwords)
8. Add GitHub secrets:
   - `MACOS_CERT_BASE64` — contents of `cert.b64`
   - `MACOS_CERT_PASSWORD` — the password you set when exporting the `.p12`
   - `MACOS_SIGNING_IDENTITY` — the full identity string from step 4
   - `APPLE_ID` — your Apple ID email
   - `APPLE_APP_PASSWORD` — the app-specific password from step 7
   - `APPLE_TEAM_ID` — your 10-character Team ID (visible in the developer portal)

---

## 5. Test Locally Before CI

### Windows

```powershell
# Build the executable
pyinstaller "YouTube Transcript Downloader.spec"

# Build the installer (requires Inno Setup installed)
iscc installer.iss

# Sign manually (if you have a certificate)
signtool sign /f cert.pfx /p PASSWORD /tr http://timestamp.sectigo.com /td sha256 /fd sha256 "dist\YouTube Transcript Downloader.exe"
```

### macOS

```bash
# Build the app bundle
pyinstaller "YouTube Transcript Downloader.macos.spec"

# Sign
codesign --deep --force --options runtime \
  --entitlements entitlements.plist \
  --sign "Developer ID Application: Your Name (TEAM_ID)" \
  "dist/YouTube Transcript Downloader.app"

# Notarise
ditto -c -k --keepParent "dist/YouTube Transcript Downloader.app" dist/app.zip
xcrun notarytool submit dist/app.zip \
  --apple-id "you@example.com" \
  --password "app-specific-password" \
  --team-id "TEAM_ID" \
  --wait

# Staple the ticket
xcrun stapler staple "dist/YouTube Transcript Downloader.app"

# Create DMG
brew install create-dmg
create-dmg \
  --volname "YouTube Transcript Downloader" \
  --window-pos 200 120 --window-size 600 400 \
  --icon-size 100 \
  --icon "YouTube Transcript Downloader.app" 150 190 \
  --app-drop-link 450 190 \
  "dist/YouTubeTranscriptDownloader.dmg" \
  "dist/YouTube Transcript Downloader.app"
```

---

## 6. First Release

Once secrets are configured:

```bash
git tag v0.1.0
git push origin v0.1.0
```

GitHub Actions will build, sign, and publish all artefacts to a GitHub Release automatically.
