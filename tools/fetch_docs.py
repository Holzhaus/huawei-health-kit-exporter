#!/usr/bin/env python3
# Copyright (c) 2026 Jan Holthuis <jan.holthuis@rub.de>
#
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of
# the MPL was not distributed with this file, You can obtain one at http://mozilla.org/MPL/2.0/.
#
# SPDX-License-Identifier: MPL-2.0

"""Download Huawei developer doc pages as plain text.

The doc site (developer.huawei.com/consumer/en/doc/...) is a JS app; its content
comes from a JSON backend, which this script calls directly.

Usage:
  fetch_docs.py tree <rootDocId>          # print the catalog subtree below a page
                                          # (--catalog HMSCore-Guides for guide pages)
  fetch_docs.py page <docId> [<docId>..]  # write <docId>.txt to --out (default: docs/)
"""

import argparse
import html
import json
import pathlib
import re
import urllib.request

BASE = (
    "https://svc-drcn.developer.huawei.com/community/servlet/consumer/cn/documentPortal"
)
DEFAULT_CATALOG = "HMSCore-References"


def post(endpoint, payload):
    req = urllib.request.Request(
        f"{BASE}/{endpoint}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.load(r)
    if data.get("code") != 0:
        raise RuntimeError(f"{endpoint}: {data}")
    return data["value"]


def to_text(markup):
    t = re.sub(r"<(br|/p|/tr|/h\d|/li|/pre|/div)[^>]*>", "\n", markup)
    t = re.sub(r"</t[dh]>", " | ", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = html.unescape(t)
    t = re.sub(r"[ \t]+", " ", t)
    return re.sub(r"\n[ |]*\n+", "\n", t)


def tree(root_id, catalog):
    nodes = post(
        "getCatalogTree",
        {"objectId": root_id, "language": "en", "catalogName": catalog},
    )
    nodes = nodes["catalogTreeList"]

    def find(ns):
        for n in ns:
            if n.get("relateDocument") == root_id:
                return n
            hit = find(n.get("children") or [])
            if hit:
                return hit

    def walk(ns, depth):
        for n in ns:
            print("  " * depth + f"{n.get('nodeName')}  [{n.get('relateDocument')}]")
            walk(n.get("children") or [], depth + 1)

    root = find(nodes)
    if not root:
        raise SystemExit(f"{root_id} not found in catalog {catalog}")
    walk([root], 0)


def page(doc_ids, out):
    out.mkdir(parents=True, exist_ok=True)
    for doc_id in doc_ids:
        v = post("getDocumentById", {"objectId": doc_id, "language": "en"})
        (out / f"{doc_id}.txt").write_text(
            f"# {v['title']}\n{to_text(v['content']['content'])}"
        )
        (out / "html").mkdir(exist_ok=True)
        (out / "html" / f"{doc_id}.html").write_text(
            f"<h1>{html.escape(v['title'])}</h1>\n{v['content']['content']}"
        )
        print(f"{doc_id}: {v['title']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["tree", "page"])
    ap.add_argument("ids", nargs="+")
    ap.add_argument("--out", type=pathlib.Path, default=pathlib.Path("docs"))
    ap.add_argument("--catalog", default=DEFAULT_CATALOG)
    a = ap.parse_args()
    tree(a.ids[0], a.catalog) if a.cmd == "tree" else page(a.ids, a.out)
