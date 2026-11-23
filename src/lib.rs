// Copyright (c) 2026 Jan Holthuis <jan.holthuis@rub.de>
//
// This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy
// of the MPL was not distributed with this file, You can obtain one at
// http://mozilla.org/MPL/2.0/.
//
// SPDX-License-Identifier: MPL-2.0

//! Unofficial typed async client for the [Huawei Health Service Kit REST API][docs].
//!
//! The client and its models are generated at build time from `openapi.yaml` by
//! [`openapi-to-rust`](https://crates.io/crates/openapi-to-rust) (see `build.rs` and
//! `openapi-to-rust.toml`). Nothing generated is committed.
//!
//! # Example
//!
//! ```no_run
//! use huawei_health_kit::HttpClient;
//!
//! # async fn example() -> Result<(), Box<dyn std::error::Error>> {
//! // An OAuth 2.0 access token for the user's HUAWEI ID, with the scopes the calls need.
//! let client = HttpClient::new().with_api_key("<access token>");
//!
//! let collectors = client
//!     .list_data_collectors_builder()
//!     .data_type_name("com.huawei.continuous.steps.delta")
//!     .send()
//!     .await?;
//! for collector in collectors.data_collector {
//!     println!("{:?}", collector.collector_id);
//! }
//! # Ok(())
//! # }
//! ```
//!
//! [docs]: https://developer.huawei.com/consumer/en/doc/HMSCore-References/api_server-0000001050116803

include!(concat!(env!("OUT_DIR"), "/generated.rs"));

pub use generated::*;
