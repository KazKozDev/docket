#!/usr/bin/env bash
# Prints "true" when a change needs the full CI, "false" when it touches only
# documents. Usage: needs_full_ci.sh <base> <head>. Anything unclear is "true".
set -u
only_documents='^(README\.md|CHANGELOG\.md|CONTRIBUTING\.md|\.gitignore|examples/README\.md|docs/.+\.(md|gif|png|svg))$'
# --no-renames: a file moved into docs/ also counts as gone from where it was.
files=$(git -c core.quotePath=false diff --no-renames --name-only "$1" "$2" --) || { echo true; exit 0; }
if [ -z "$files" ] || grep -qvE "$only_documents" <<<"$files"; then echo true; else echo false; fi
