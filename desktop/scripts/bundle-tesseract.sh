#!/usr/bin/env bash
set -euo pipefail

out="${1:?usage: bundle-tesseract.sh <output-dir>}"
rm -rf "$out"
mkdir -p "$out/bin" "$out/lib" "$out/tessdata"

tessdata_dir() {
  "$1" --list-langs 2>&1 | head -n 1 | sed -E 's/.*"(.*)".*/\1/'
}

bundle_linux() {
  local src
  src="$(readlink -f "$(command -v tesseract)")"
  cp "$src" "$out/lib/tesseract"
  ldd "$src" | awk '/=> \// { print $3 }' | while read -r lib; do
    case "$(basename "$lib")" in
      libc.so* | libm.so* | libpthread.so* | libdl.so* | librt.so* | ld-linux* | libresolv.so* | libutil.so*) ;;
      *) cp -L "$lib" "$out/lib/" ;;
    esac
  done
  cat > "$out/bin/tesseract" <<'EOF'
#!/bin/sh
here="$(dirname "$(readlink -f "$0")")"
LD_LIBRARY_PATH="$here/../lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" exec "$here/../lib/tesseract" "$@"
EOF
  chmod +x "$out/bin/tesseract" "$out/lib/tesseract"
  cp "$(tessdata_dir "$src")/eng.traineddata" "$out/tessdata/"
}

bundle_mac() {
  local prefix src
  prefix="$(brew --prefix)"
  src="$(realpath "$(brew --prefix tesseract)/bin/tesseract")"
  cp "$src" "$out/bin/tesseract"
  chmod u+w "$out/bin/tesseract"
  dylibbundler -of -b -cd -x "$out/bin/tesseract" -d "$out/lib" -p @executable_path/../lib/ -s "$prefix/lib"
  chmod u+w "$out"/lib/*.dylib
  codesign --force --sign - "$out"/lib/*.dylib "$out/bin/tesseract"
  if otool -L "$out/bin/tesseract" "$out"/lib/*.dylib | grep -E "$prefix|/opt/homebrew|/usr/local/(opt|Cellar)"; then
    echo "tesseract bundle still links to Homebrew paths" >&2
    exit 1
  fi
  cp "$(tessdata_dir "$src")/eng.traineddata" "$out/tessdata/"
}

bundle_windows() {
  local src="${TESSERACT_HOME:-/c/Program Files/Tesseract-OCR}"
  cp "$src/tesseract.exe" "$out/bin/"
  cp "$src"/*.dll "$out/bin/"
  cp "$src/tessdata/eng.traineddata" "$out/tessdata/"
  rmdir "$out/lib"
}

case "$(uname -s)" in
  Linux) bundle_linux ;;
  Darwin) bundle_mac ;;
  MINGW* | MSYS* | CYGWIN*) bundle_windows ;;
  *) echo "unsupported platform $(uname -s)" >&2; exit 1 ;;
esac

TESSDATA_PREFIX="$out/tessdata" "$out/bin/tesseract" --version
TESSDATA_PREFIX="$out/tessdata" "$out/bin/tesseract" --list-langs
du -sh "$out"
