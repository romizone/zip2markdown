#!/bin/bash
# Build a self-contained Zip2Markdown.app (no Python needed on the target Mac).
#
#   scripts/build_app.sh            -> dist/Zip2Markdown.app        (Apple Silicon, macOS 26+)
#   scripts/build_app.sh --install  -> also copies it to /Applications
#   scripts/build_app.sh --intel    -> dist/intel/Zip2Markdown.app  (Intel, macOS 13+)
#
# The Intel build is cross-built on Apple Silicon: Swift with --arch x86_64, the Python
# engine frozen by an x86_64 Python under Rosetta, with the pins of
# engine/requirements-intel.txt (scripts/lock_intel.sh). Vision OCR does not run under
# Rosetta, so OCR of the Intel build can only be checked on an Intel Mac.
set -euo pipefail

INSTALL=0 INTEL=0
for a in "$@"; do
  case "$a" in
    --install) INSTALL=1 ;;
    --intel) INTEL=1 ;;
    *) echo "Opsi tidak dikenal: $a" >&2; exit 2 ;;
  esac
done
if (( INSTALL && INTEL )); then
  echo "--install memasang ke Mac ini; build Intel dipasang dari DMG-nya di Mac Intel." >&2; exit 2
fi

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP_NAME="Zip2Markdown"
if (( INTEL )); then
  DIST="$ROOT/dist/intel"
  WORK="${TMPDIR:-/tmp}/zip2md-build-intel"
  SWIFT_ARCH=(--arch x86_64)
  VENV="$ROOT/engine/.venv-intel"
  RUN=(arch -x86_64)            # x86_64 Python runs under Rosetta
  # onnxruntime 1.23.2, the last with x86_64 wheels, is built for 13.4 (its wheel says 13.0)
  MIN_OS="13.4"
else
  DIST="$ROOT/dist"
  WORK="${TMPDIR:-/tmp}/zip2md-build"   # keep build junk out of iCloud-synced folders
  SWIFT_ARCH=()
  VENV="$ROOT/engine/.venv"
  RUN=()
  MIN_OS="26.0"
fi
# Assemble & sign outside ~/Documents: iCloud adds extended attributes that
# codesign rejects ("resource fork, Finder information, or similar detritus").
APP="$WORK/$APP_NAME.app"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/engine/src/zip2md/__init__.py")"

echo "==> 1/5 Swift: app + ocr-helper (release${SWIFT_ARCH[*]:+, ${SWIFT_ARCH[*]}})"
(cd "$ROOT/app" && swift build -c release ${SWIFT_ARCH[@]+"${SWIFT_ARCH[@]}"})
BIN="$(cd "$ROOT/app" && swift build -c release ${SWIFT_ARCH[@]+"${SWIFT_ARCH[@]}"} --show-bin-path)"

echo "==> 2/5 Python engine: sync deps"
if (( INTEL )); then
  arch -x86_64 /usr/bin/true 2>/dev/null || { echo "Build Intel butuh Rosetta: softwareupdate --install-rosetta" >&2; exit 1; }
  [[ -x "$VENV/bin/python" ]] || uv venv --quiet --python cpython-3.12-macos-x86_64-none "$VENV"
  # wheels for macOS 13, not for the macOS this build runs on (numpy has a 14.0-only one)
  MACOSX_DEPLOYMENT_TARGET=13.0 uv pip sync --quiet --python "$VENV/bin/python" \
    --python-platform x86_64-apple-darwin "$ROOT/engine/requirements-intel.txt"
else
  (cd "$ROOT/engine" && uv sync --quiet)
fi

echo "==> 3/5 Python engine: freeze with PyInstaller"
rm -rf "$WORK" && mkdir -p "$WORK"
PYTHONPATH="$ROOT/engine/src" ${RUN[@]+"${RUN[@]}"} "$VENV/bin/pyinstaller" \
  --noconfirm --clean --log-level WARN \
  --onedir --console --name zip2md \
  --paths "$ROOT/engine/src" \
  --distpath "$WORK/dist" --workpath "$WORK/build" --specpath "$WORK" \
  --collect-all magika \
  --collect-all markitdown \
  --collect-all pymupdf4llm \
  --collect-all pymupdf \
  --collect-data charset_normalizer \
  --copy-metadata markitdown \
  --hidden-import zip2md.cli \
  "$ROOT/engine/pyinstaller_entry.py"

echo "==> 4/5 Assemble $APP_NAME.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN/Zip2MarkdownApp" "$APP/Contents/MacOS/$APP_NAME"
cp "$BIN/ocr-helper" "$APP/Contents/MacOS/ocr-helper"
cp -R "$WORK/dist/zip2md" "$APP/Contents/Resources/engine"

${RUN[@]+"${RUN[@]}"} "$VENV/bin/python" "$ROOT/scripts/make_icon.py" "$WORK/AppIcon.iconset"
iconutil -c icns "$WORK/AppIcon.iconset" -o "$APP/Contents/Resources/AppIcon.icns"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$APP_NAME</string>
  <key>CFBundleDisplayName</key><string>$APP_NAME</string>
  <key>CFBundleIdentifier</key><string>local.zip2markdown</string>
  <key>CFBundleExecutable</key><string>$APP_NAME</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>$MIN_OS</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>CFBundleDocumentTypes</key>
  <array>
    <dict>
      <key>CFBundleTypeName</key><string>Dokumen</string>
      <key>CFBundleTypeRole</key><string>Viewer</string>
      <key>LSHandlerRank</key><string>Alternate</string>
      <key>LSItemContentTypes</key>
      <array>
        <string>public.zip-archive</string>
        <string>public.folder</string>
        <string>com.adobe.pdf</string>
        <string>public.image</string>
        <string>public.content</string>
        <string>public.data</string>
      </array>
    </dict>
  </array>
</dict>
</plist>
PLIST

if (( INTEL )); then
  echo "    memeriksa: semua binari x86_64 dan jalan di macOS $MIN_OS"
  bad=0
  while IFS= read -r -d '' f; do
    case "$(head -c4 "$f" | xxd -p)" in cffaedfe|cafebabe) ;; *) continue ;; esac
    lipo -archs "$f" 2>/dev/null | grep -qw x86_64 || { echo "    bukan x86_64: ${f#"$APP"/}"; bad=1; }
    v="$(vtool -arch x86_64 -show-build "$f" 2>/dev/null | awk '$1 == "minos" { print $2; exit }')"
    if [[ -n "$v" && "$(printf '%s\n%s\n' "$v" "$MIN_OS" | sort -V | tail -1)" != "$MIN_OS" ]]; then
      echo "    butuh macOS $v: ${f#"$APP"/}"; bad=1
    fi
  done < <(find "$APP" -type f -print0)
  (( bad == 0 )) || { echo "Build Intel tidak akan jalan di macOS $MIN_OS — lihat daftar di atas." >&2; exit 1; }
fi

echo "==> 5/5 Ad-hoc code signing"
xattr -cr "$APP"
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP" && echo "    signature OK"

mkdir -p "$DIST"
rm -rf "$DIST/$APP_NAME.app"
ditto --noextattr --noqtn "$APP" "$DIST/$APP_NAME.app"
du -sh "$DIST/$APP_NAME.app" | awk '{print "    size: "$1}'
echo "Built: $DIST/$APP_NAME.app"

if (( INSTALL )); then
  rm -rf "/Applications/$APP_NAME.app"
  ditto --noextattr --noqtn "$APP" "/Applications/$APP_NAME.app"
  # Finder info picked up on the way would make the signature fail strict verification
  xattr -cr "/Applications/$APP_NAME.app"
  codesign --verify --deep --strict "/Applications/$APP_NAME.app"
  echo "Installed: /Applications/$APP_NAME.app"
fi
