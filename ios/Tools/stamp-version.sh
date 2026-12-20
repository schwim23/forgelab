#!/bin/sh
# An Xcode build phase: puts the build number (how many commits) and the short commit in the Info.plist that was just
# made, before it's signed. Shared/AppVersion.swift reads them. Without git, they stay 1 and empty.
set -eu
plist="$TARGET_BUILD_DIR/$INFOPLIST_PATH"
cd "$SRCROOT"
commit=$(git rev-parse --short=7 HEAD 2>/dev/null) || exit 0
git diff --quiet HEAD -- ForgeLab ForgeLabWatch ForgeLabWidgets Shared Config project.yml || commit="$commit+"
put() { [ "$(/usr/libexec/PlistBuddy -c "Print :$1" "$plist")" = "$2" ] || /usr/libexec/PlistBuddy -c "Set :$1 $2" "$plist"; }
put ForgeCommit "$commit"
[ "$(git rev-parse --is-shallow-repository)" = true ] || put CFBundleVersion "$(git rev-list --count HEAD)"
