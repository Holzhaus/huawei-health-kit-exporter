# Huawei Health Kit REST API – OpenAPI spec

Unofficial OpenAPI 3.1 description of the [Huawei Health Service Kit REST API](https://developer.huawei.com/consumer/en/doc/HMSCore-References/api_server-0000001050116803),
generated from the developer documentation: `openapi.yaml`.

The repository is also a Rust crate, `huawei-health-kit`, with a typed async client for the API.

## Rust client

The client is generated from `openapi.yaml` by [openapi-to-rust](https://crates.io/crates/openapi-to-rust)
during the build (`build.rs`), into Cargo's `OUT_DIR`. Generated code is not committed, so a change
to the spec shows up in the client on the next `cargo build`. Generator settings are in
`openapi-to-rust.toml`.

```rust
use huawei_health_kit::HttpClient;

let client = HttpClient::new().with_api_key(access_token); // sent as `Authorization: Bearer ...`
let collectors = client
    .list_data_collectors_builder()
    .data_type_name("com.huawei.continuous.steps.delta")
    .send()
    .await?;
```

Every operation is a method on `HttpClient`, named after its `operationId` in snake case. Operations
with more than three optional values also get a `*_builder()` variant with named setters.

To read the generated source, run `cargo doc --open`, or look in
`target/debug/build/huawei-health-kit-*/out/generated/`.

## Regenerating

```sh
tools/rebuild.sh
```

This fetches the live docs into `docs/` and rebuilds `openapi.yaml`. `docs/` is a throwaway cache that
is recreated on every run and is not committed. The script runs these steps:

1. `fetch_docs.py tree` saves the catalog (the page list and sections) as `docs/catalog.txt`.
2. `fetch_docs.py page` downloads every REST page to `docs/html/` (plus `.txt` copies for reading).
3. `parse_docs.py` parses the HTML into `docs/parsed/*.json`.
4. `build_spec.py` writes `openapi.yaml` and prints warnings for anything it had to guess.
5. `check_examples.py` validates every documented example against its schema, in strict mode
   (undocumented fields count as errors).

Needs Python 3 with `pyyaml` and `jsonschema`.

Because every run reads the live docs, a diff in `openapi.yaml` can come from Huawei changing their docs
or from a generator change. Rebuild before you change the generator, so the two show up as separate diffs.

### When the docs change

`build_spec.py` fails, without writing anything, when a hand fix in `tools/overrides.yaml` no longer
matches what the docs generate:

- **An override targets a path, schema or property that is no longer generated**, for example
  because it was renamed upstream. Fix the override, or delete it if it is no longer needed.
- **`$add: true` is on something the docs now cover.** The override was a workaround for a doc gap
  that has been fixed. Review it, then drop it or remove the marker.
- **An `operationIds` / `extraParameters` entry points at a page or operation that is gone.**
- **A `$ref` does not resolve.**

New endpoint pages don't fail the build. They get a generated operationId and a `WARN` line;
add a proper name to `operationIds`.

## How the spec is built

- **Data Model page** → `components.schemas` (one schema per table).
- **Endpoint pages** → operations: method and path from "API Prototype", parameters from the
  route/query/header tables, bodies from the body tables, examples from the example blocks.
- Body tables that are a subset of a data model become a `$ref` to that model.
- Where the docs contradict themselves, the documented **example wins**, and the schema notes it:
  - Tables say `{"workout": Workout}`, but the examples show a bare `Workout`. The generator unwraps these.
  - A table describes one object, but the example is a list of them. The generator turns it into an array.
  - `"null"` strings in examples are treated as JSON `null`.
- `tools/overrides.yaml` holds everything done by hand: info/servers/security, operationIds,
  extra parameters, and schema fixes. A fix that adds something the docs lack is marked `$add: true`.
- Every contradiction found in the docs and every judgment call is a comment in `openapi.yaml`,
  directly above the line it concerns. The comments start with `CONTRADICTION:` or `DECISION:`
  (`grep -n '# CONTRADICTION' openapi.yaml`). Decisions that apply everywhere are in the file
  header (`tools/spec_header.txt`). The generator writes its own notes; for hand fixes, add a
  `$comment:` key next to the fix in `overrides.yaml`.
- "Subscribing to Event Notifications" is a call Huawei makes to *your* server, so it is a
  `webhooks` entry, not a path.
