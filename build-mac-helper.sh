#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p bin
tmp=$(mktemp -d bin/.build.XXXXXX)
trap 'rm -f "$tmp/rex-ai-openai"; rmdir "$tmp"' EXIT
swiftc -O native/OpenAIKey.swift -o "$tmp/rex-ai-openai"
codesign --force --sign - --options runtime --identifier io.rex-ai-commands.openai "$tmp/rex-ai-openai"
codesign --verify --strict "$tmp/rex-ai-openai"
mv "$tmp/rex-ai-openai" bin/rex-ai-openai
