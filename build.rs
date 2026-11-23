// Copyright (c) 2026 Jan Holthuis <jan.holthuis@rub.de>
//
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy
// of the MPL was not distributed with this file, You can obtain one at
// http://mozilla.org/MPL/2.0/.
//
// SPDX-License-Identifier: MPL-2.0

//! Generates the API client from `openapi.yaml` into `OUT_DIR` at build time.
//!
//! The pipeline mirrors `openapi-to-rust generate --config openapi-to-rust.toml`, except that the
//! output goes to `OUT_DIR` instead of the source tree, so generated code is never committed.

use std::error::Error;
use std::path::{Path, PathBuf};

use openapi_to_rust::{CodeGenerator, ConfigFile, SchemaAnalyzer, TypeMapper};

const CONFIG_FILE: &str = "openapi-to-rust.toml";

fn main() -> Result<(), Box<dyn Error>> {
    let manifest_dir =
        PathBuf::from(std::env::var_os("CARGO_MANIFEST_DIR").ok_or("CARGO_MANIFEST_DIR not set")?);
    let out_dir = PathBuf::from(std::env::var_os("OUT_DIR").ok_or("OUT_DIR not set")?);
    let config_path = manifest_dir.join(CONFIG_FILE);
    println!("cargo::rerun-if-changed={}", config_path.display());

    let mut config = ConfigFile::load(&config_path)?.into_generator_config();
    config.output_dir = out_dir.join("generated");

    for input in std::iter::once(&config.spec_path)
        .chain(&config.schema_extensions)
        .chain(&config.overlays)
    {
        println!("cargo::rerun-if-changed={}", input.display());
    }

    let spec_source = config.spec_path.to_string_lossy().into_owned();
    let content = std::fs::read_to_string(&config.spec_path)
        .map_err(|e| format!("failed to read {spec_source}: {e}"))?;
    let spec = openapi_to_rust::spec_source::parse_spec(&content, &spec_source)?;
    let spec = openapi_to_rust::overlay::preprocess_spec(
        spec,
        &config.schema_extensions,
        &config.overlays,
    )?;
    if let Some(warning) = openapi_to_rust::spec_source::validate_oas_document(&spec)? {
        println!("cargo::warning={warning}");
    }
    config.apply_spec_server_default(&spec);

    let mapper = TypeMapper::new(config.types.clone());
    let mut analysis = SchemaAnalyzer::with_type_mapper(spec, mapper)?.analyze()?;
    let provenance = spec_relative_name(&config.spec_path, &manifest_dir);
    let generator = CodeGenerator::new(config).with_source_provenance(provenance);
    let result = generator.generate_all(&mut analysis)?;
    generator.write_files(&result)?;

    // `#[path]` only accepts a string literal, so `src/lib.rs` cannot point it at `OUT_DIR` itself.
    // Instead, it `include!`s this shim, which mounts the generated tree with a literal path.
    // Lints are silenced for the generated tree only: its style is the generator's, and the bare
    // URLs in its docs are the OAuth scope names copied from the spec.
    let mod_rs = generator.config().output_dir.join("mod.rs");
    let mod_rs = mod_rs.to_str().ok_or("OUT_DIR is not valid UTF-8")?;
    std::fs::write(
        out_dir.join("generated.rs"),
        format!("#[allow(clippy::all, rustdoc::all)]\n#[path = {mod_rs:?}]\nmod generated;\n"),
    )?;

    Ok(())
}

/// Names the spec relative to the crate, so the generated header doesn't contain a local path.
fn spec_relative_name(spec_path: &Path, manifest_dir: &Path) -> String {
    let manifest_dir = manifest_dir
        .canonicalize()
        .unwrap_or_else(|_| manifest_dir.to_owned());
    spec_path
        .strip_prefix(&manifest_dir)
        .unwrap_or(spec_path)
        .display()
        .to_string()
}
