// Copyright (c) 2026 Jan Holthuis <jan.holthuis@rub.de>
//
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy
// of the MPL was not distributed with this file, You can obtain one at
// http://mozilla.org/MPL/2.0/.
//
// SPDX-License-Identifier: MPL-2.0

//! Generates code into `OUT_DIR` at build time, so generated code is never committed:
//!
//! - the API client, from `openapi.yaml`. This mirrors
//!   `openapi-to-rust generate --config openapi-to-rust.toml`, except for the output directory.
//! - the `data_types` constants, from `data-types.yaml`.

use std::collections::{BTreeMap, BTreeSet};
use std::error::Error;
use std::fmt::Write as _;
use std::path::{Path, PathBuf};

use openapi_to_rust::{CodeGenerator, ConfigFile, SchemaAnalyzer, TypeMapper};
use serde::Deserialize;

const CONFIG_FILE: &str = "openapi-to-rust.toml";
const DATA_TYPES_FILE: &str = "data-types.yaml";
/// The `section` of the data types in `data-types.yaml` that are health records.
const HEALTH_RECORD_SECTION: &str = "Health Record Data";

fn main() -> Result<(), Box<dyn Error>> {
    let manifest_dir =
        PathBuf::from(std::env::var_os("CARGO_MANIFEST_DIR").ok_or("CARGO_MANIFEST_DIR not set")?);
    let out_dir = PathBuf::from(std::env::var_os("OUT_DIR").ok_or("OUT_DIR not set")?);
    // Emitting any `rerun-if-changed` replaces Cargo's default of watching the whole package.
    println!("cargo::rerun-if-changed=build.rs");
    generate_client(&manifest_dir, &out_dir)?;
    generate_data_types(
        &manifest_dir.join(DATA_TYPES_FILE),
        &out_dir.join("data_types.rs"),
    )?;
    Ok(())
}

fn generate_client(manifest_dir: &Path, out_dir: &Path) -> Result<(), Box<dyn Error>> {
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
    let provenance = spec_relative_name(&config.spec_path, manifest_dir);
    let generator = CodeGenerator::new(config).with_source_provenance(provenance);
    let result = generator.generate_all(&mut analysis)?;
    generator.write_files(&result)?;

    // `#[path]` only accepts a string literal, so `src/lib.rs` cannot point it at `OUT_DIR`
    // itself. Instead, it `include!`s this shim, which mounts the generated tree with a literal
    // path. Lints are silenced for the generated tree only: its style is the generator's, and the
    // bare URLs in its docs are the OAuth scope names copied from the spec.
    let mod_rs = generator.config().output_dir.join("mod.rs");
    let mod_rs = mod_rs.to_str().ok_or("OUT_DIR is not valid UTF-8")?;
    std::fs::write(
        out_dir.join("generated.rs"),
        format!("#[allow(clippy::all, rustdoc::all)]\n#[path = {mod_rs:?}]\nmod generated;\n"),
    )?;

    Ok(())
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct DataTypesFile {
    data_types: Vec<DataType>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct DataType {
    name: String,
    label: String,
    page: String,
    section: Option<String>,
    docs: String,
    #[serde(default)]
    scopes: Scopes,
}

#[derive(Default, Deserialize)]
#[serde(deny_unknown_fields)]
struct Scopes {
    #[serde(default)]
    read: Vec<String>,
    #[serde(default)]
    write: Vec<String>,
}

/// Writes one `&str` constant per data type, plus `ALL`, `HEALTH_RECORDS` and `READ_SCOPES`, for `src/lib.rs` to `include!`.
fn generate_data_types(input: &Path, output: &Path) -> Result<(), Box<dyn Error>> {
    println!("cargo::rerun-if-changed={}", input.display());
    let content = std::fs::read_to_string(input)
        .map_err(|e| format!("failed to read {}: {e}", input.display()))?;
    let file: DataTypesFile = serde_yaml::from_str(&content)
        .map_err(|e| format!("failed to parse {}: {e}", input.display()))?;

    let mut names = BTreeMap::new();
    let mut code = String::new();
    for data_type in &file.data_types {
        let ident = constant_name(&data_type.name)?;
        if let Some(other) = names.insert(ident.clone(), &data_type.name) {
            return Err(format!("{other} and {} both map to {ident}", data_type.name).into());
        }
        for line in data_type_docs(data_type) {
            writeln!(code, "#[doc = {line:?}]")?;
        }
        writeln!(code, "pub const {ident}: &str = {:?};\n", data_type.name)?;
    }
    writeln!(
        code,
        "/// Every data type name above, in the order of the Huawei docs."
    )?;
    writeln!(code, "pub const ALL: &[&str] = &[")?;
    for data_type in &file.data_types {
        writeln!(code, "    {},", constant_name(&data_type.name)?)?;
    }
    writeln!(code, "];\n")?;

    writeln!(
        code,
        "/// The health record data types above (documented under *{HEALTH_RECORD_SECTION}*), \
         which are read with the health record APIs, not of as sampling data."
    )?;
    writeln!(code, "pub const HEALTH_RECORDS: &[&str] = &[")?;
    for data_type in &file.data_types {
        if data_type.section.as_deref() == Some(HEALTH_RECORD_SECTION) {
            writeln!(code, "    {},", constant_name(&data_type.name)?)?;
        }
    }
    writeln!(code, "];\n")?;

    let read_scopes: BTreeSet<_> = file
        .data_types
        .iter()
        .flat_map(|d| &d.scopes.read)
        .collect();
    writeln!(
        code,
        "/// Every OAuth scope that the data types above list for reading, sorted and deduplicated."
    )?;
    writeln!(code, "pub const READ_SCOPES: &[&str] = &[")?;
    for scope in read_scopes {
        writeln!(code, "    {scope:?},")?;
    }
    writeln!(code, "];")?;
    std::fs::write(output, code)?;
    Ok(())
}

/// `com.huawei.health.record.lowSpo2Alert` -> `HEALTH_RECORD_LOW_SPO2_ALERT`.
fn constant_name(name: &str) -> Result<String, String> {
    let rest = name
        .strip_prefix("com.huawei.")
        .ok_or_else(|| format!("data type {name} does not start with com.huawei."))?;
    let mut ident = String::new();
    let mut previous = '_';
    for c in rest.chars() {
        match c {
            'a'..='z' | '0'..='9' => ident.push(c.to_ascii_uppercase()),
            'A'..='Z' => {
                if previous.is_ascii_lowercase() || previous.is_ascii_digit() {
                    ident.push('_');
                }
                ident.push(c);
            }
            '.' | '_' => ident.push('_'),
            _ => return Err(format!("data type {name} contains {c:?}")),
        }
        previous = c;
    }
    if ident.starts_with(|c: char| c.is_ascii_digit()) {
        ident.insert(0, '_');
    }
    Ok(ident)
}

fn data_type_docs(data_type: &DataType) -> Vec<String> {
    let mut label = data_type.label.clone();
    // Lower-case the label's first letter, unless it starts an acronym ("SpO2", "ECG").
    if !label.chars().nth(1).is_some_and(|c| c.is_ascii_uppercase()) {
        label = label[..1].to_lowercase() + &label[1..];
    }
    let mut docs = vec![
        format!(" `{}`: {}, {label}.", data_type.name, data_type.page),
        String::new(),
    ];
    if let Some(section) = &data_type.section {
        docs.push(format!(
            " Documented under *{section}* in [the Huawei docs]({}).",
            data_type.docs
        ));
    } else {
        docs.push(format!(
            " Documented in [the Huawei docs]({}).",
            data_type.docs
        ));
    }
    for (access, scopes) in [
        ("Read", &data_type.scopes.read),
        ("Write", &data_type.scopes.write),
    ] {
        if !scopes.is_empty() {
            let scopes: Vec<_> = scopes.iter().map(|s| format!("`{s}`")).collect();
            docs.push(String::new());
            docs.push(format!(" {access} scope: {}", scopes.join(", ")));
        }
    }
    docs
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
