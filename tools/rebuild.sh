#!/usr/bin/env bash
# Copyright (c) 2026 Jan Holthuis <jan.holthuis@rub.de>
#
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of
# the MPL was not distributed with this file, You can obtain one at http://mozilla.org/MPL/2.0/.
#
# SPDX-License-Identifier: MPL-2.0

# Rebuild openapi.yaml from the live Huawei docs:
# fetch catalog + pages -> parse -> build -> check examples.
# docs/ is a throwaway cache (not committed); it is recreated on every run.
set -euo pipefail
cd "$(dirname "$0")/.."

ROOT_PAGE=api_server-0000001050116803

rm -rf docs
mkdir -p docs
echo "fetching catalog..." >&2
python3 tools/fetch_docs.py tree "$ROOT_PAGE" > docs/catalog.txt
pages=$(grep -o '\[[^]]*\]' docs/catalog.txt | tr -d '[]' | grep -v "^$ROOT_PAGE\$")
echo "fetching $(wc -w <<< "$pages") pages..." >&2
python3 tools/fetch_docs.py page $pages > /dev/null
python3 tools/parse_docs.py >&2
python3 tools/build_spec.py
python3 tools/check_examples.py
