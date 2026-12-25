#!/bin/sh
# Rebuild src/droidtape/assets/launcher.jar. Needs a JDK (17+) and Android SDK build-tools.
# Usage: helper/build.sh [path to d8]
set -eu
cd "$(dirname "$0")"
d8=${1:-$(ls "${ANDROID_HOME:?set ANDROID_HOME or pass the path to d8}"/build-tools/*/d8 | sort -V | tail -1)}
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
javac --release 8 -Xlint:-options -d "$out" src/dev/droidtape/Launcher.java
"$d8" --release --min-api 24 --output ../src/droidtape/assets/launcher.jar "$out"/dev/droidtape/*.class
ls -l ../src/droidtape/assets/launcher.jar
