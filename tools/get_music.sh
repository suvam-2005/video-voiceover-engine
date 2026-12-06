#!/usr/bin/env bash
# Download the music library (57 MP3s + library.json, ~400 MB) from the GitHub Release
# "music-library-v1" and unzip it into music_library/. Run from anywhere:
#     bash tools/get_music.sh
# Windows: run it in Git Bash, or use the PowerShell lines in the README ("Music library").
# Needs curl, and unzip or Python. Existing files with the same names are replaced.
set -euo pipefail

URL="${MUSIC_URL:-https://github.com/suvam-2005/video-voiceover-engine/releases/download/music-library-v1/music_library_v1.zip}"
SHA256="97a9ab3134473d08931ceab9f5bd2e72d0ea36d084ebd6f4dd28f7680c4eaa8e"

root="$(cd "$(dirname "$0")/.." && pwd)"
dest="$root/music_library"
zip="$(mktemp "${TMPDIR:-/tmp}/music_library_v1.XXXXXX.zip")"
trap 'rm -f "$zip"' EXIT

echo "Downloading the music library (~400 MB)..."
curl -fL --retry 3 --progress-bar -o "$zip" "$URL"

if [ -z "${MUSIC_URL:-}" ]; then
  if command -v sha256sum >/dev/null 2>&1; then got="$(sha256sum "$zip" | cut -d' ' -f1)"
  else got="$(shasum -a 256 "$zip" | cut -d' ' -f1)"; fi
  if [ "$got" != "$SHA256" ]; then
    echo "The download is damaged (checksum doesn't match). Run the script again." >&2
    exit 1
  fi
fi

mkdir -p "$dest"
echo "Unzipping into $dest ..."
if command -v unzip >/dev/null 2>&1; then
  unzip -q -o "$zip" -d "$dest"
else
  py=""
  for c in python3 python py; do  # on Windows "python3" can be a Microsoft Store placeholder: test it runs
    if command -v "$c" >/dev/null 2>&1 && "$c" -c "import zipfile" >/dev/null 2>&1; then py="$c"; break; fi
  done
  if [ -z "$py" ]; then echo "Install unzip or Python, then run this again." >&2; exit 1; fi
  "$py" -m zipfile -e "$zip" "$dest"
fi

count="$(ls "$dest"/*.mp3 2>/dev/null | wc -l | tr -d ' ')"
echo "Done: $count MP3 files in music_library/. New jobs use them straight away."
