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
//! use huawei_health_kit::{HttpClient, data_types};
//!
//! # async fn example() -> Result<(), Box<dyn std::error::Error>> {
//! // An OAuth 2.0 access token for the user's HUAWEI ID, with the scopes the calls need.
//! let client = HttpClient::new().with_api_key("<access token>");
//!
//! let collectors = client
//!     .list_data_collectors_builder()
//!     .data_type_name(data_types::CONTINUOUS_STEPS_DELTA)
//!     .send()
//!     .await?;
//! for collector in collectors.data_collector {
//!     println!("{:?}", collector.collector_id);
//! }
//! # Ok(())
//! # }
//! ```
//!
//! Data type names, such as `com.huawei.continuous.steps.delta` above, are available as constants
//! in [`data_types`], which also documents the OAuth scopes each one needs.
//!
//! # Downloading health records
//!
//! Health records are session-like data with a start and end time, such as ECG measurements. Each
//! record holds its measured fields in [`HealthRecord::value`] and may carry detail data (for
//! example the ECG waveform) in [`HealthRecord::sub_data`].
//!
//! There are two ways to query them:
//!
//! - [`HttpClient::get_health_records_by_data_type`] returns all of one data type's records, from
//!   every data collector the token can see.
//! - [`HttpClient::get_health_records_by_timespan`] returns the records of one data collector, and
//!   pages through them with a cursor.
//!
//! In both, times are **nanoseconds** since the Unix epoch, and one query may span **at most 31
//! days**. The OAuth scope each call needs is listed in its documentation.
//!
//! ## By data type
//!
//! Download the last week's ECG records, with their waveform details, and print each record's
//! fields:
//!
//! ```no_run
//! use std::time::{Duration, SystemTime, UNIX_EPOCH};
//!
//! use huawei_health_kit::{HttpClient, SamplePointValue, data_types};
//!
//! /// Converts a point in time to the API's timestamp format: nanoseconds since the Unix epoch.
//! fn to_nanos(time: SystemTime) -> i64 {
//!     let nanos = time.duration_since(UNIX_EPOCH).unwrap().as_nanos();
//!     i64::try_from(nanos).unwrap()
//! }
//!
//! /// Returns whichever typed value a field carries.
//! fn field_value(value: &SamplePointValue) -> String {
//!     if let Some(v) = value.integer_value {
//!         v.to_string()
//!     } else if let Some(v) = value.long_value {
//!         v.to_string()
//!     } else if let Some(v) = value.float_value {
//!         v.to_string()
//!     } else if let Some(v) = &value.string_value {
//!         v.clone()
//!     } else {
//!         format!("{:?}", value.map_value)
//!     }
//! }
//!
//! # async fn example() -> Result<(), Box<dyn std::error::Error>> {
//! let client = HttpClient::new().with_api_key("<access token>");
//!
//! let now = SystemTime::now();
//! let start_time = to_nanos(now - Duration::from_secs(7 * 24 * 60 * 60));
//! let end_time = to_nanos(now);
//!
//! let response = client
//!     .get_health_records_by_data_type_builder(
//!         start_time,
//!         end_time,
//!         data_types::CONTINUOUS_ECG_RECORD,
//!     )
//!     // Also return the detail data linked to each record.
//!     .sub_data_type(vec![data_types::CONTINUOUS_ECG_DETAIL.to_owned()])
//!     .send()
//!     .await?;
//!
//! for record in &response.health_records {
//!     println!("{} ({} to {})", record.data_type_name, record.start_time, record.end_time);
//!     for value in &record.value {
//!         println!("  {} = {}", value.field_name, field_value(value));
//!     }
//!     // Detail data, keyed by its data type name.
//!     let sub_data = record.sub_data.iter().flat_map(|s| &s.additional_properties);
//!     for (data_type, sample_set) in sub_data {
//!         println!("  {data_type}: {} sample points", sample_set.sample_points.len());
//!     }
//! }
//! # Ok(())
//! # }
//! ```
//!
//! ## By data collector, with pagination
//!
//! Find the data collectors for a data type, then download each one's records page by page. A
//! response carries a `cursor` while there are more records; pass it to the next request.
//!
//! ```no_run
//! # use std::time::{Duration, SystemTime, UNIX_EPOCH};
//! use huawei_health_kit::{HealthRecord, HttpClient, data_types};
//!
//! # fn to_nanos(time: SystemTime) -> i64 {
//! #     i64::try_from(time.duration_since(UNIX_EPOCH).unwrap().as_nanos()).unwrap()
//! # }
//! # async fn example() -> Result<(), Box<dyn std::error::Error>> {
//! # let client = HttpClient::new().with_api_key("<access token>");
//! # let now = SystemTime::now();
//! # let start_time = to_nanos(now - Duration::from_secs(7 * 24 * 60 * 60));
//! # let end_time = to_nanos(now);
//! let collectors = client
//!     .list_data_collectors_builder()
//!     .data_type_name(data_types::CONTINUOUS_ECG_RECORD)
//!     .send()
//!     .await?;
//!
//! let mut records: Vec<HealthRecord> = Vec::new();
//! let collector_ids = collectors.data_collector.iter().filter_map(|c| c.collector_id.as_deref());
//! for collector_id in collector_ids {
//!     let mut cursor: Option<String> = None;
//!     loop {
//!         let mut request = client
//!             .get_health_records_by_timespan_builder(collector_id, start_time, end_time)
//!             .limit(2000);
//!         if let Some(cursor) = cursor.take() {
//!             request = request.cursor(cursor);
//!         }
//!         let page = request.send().await?;
//!         records.extend(page.health_records);
//!         match page.cursor {
//!             Some(next) if !next.is_empty() => cursor = Some(next),
//!             _ => break,
//!         }
//!     }
//! }
//! println!("downloaded {} records", records.len());
//! # Ok(())
//! # }
//! ```
//!
//! ## Periods longer than 31 days
//!
//! Split the period into windows of at most 31 days and query each one. A record that starts in
//! one window and ends in the next may be returned twice; [`HealthRecord::id`] identifies it.
//!
//! ```no_run
//! use std::collections::BTreeMap;
//! use std::time::{Duration, SystemTime, UNIX_EPOCH};
//!
//! use huawei_health_kit::{ApiOpError, HealthRecord, HttpClient, data_types};
//!
//! # fn to_nanos(time: SystemTime) -> i64 {
//! #     i64::try_from(time.duration_since(UNIX_EPOCH).unwrap().as_nanos()).unwrap()
//! # }
//! const MAX_WINDOW: Duration = Duration::from_secs(31 * 24 * 60 * 60);
//!
//! # async fn example() -> Result<(), Box<dyn std::error::Error>> {
//! let client = HttpClient::new().with_api_key("<access token>");
//!
//! let end = SystemTime::now();
//! let mut window_start = end - Duration::from_secs(365 * 24 * 60 * 60);
//! let mut records: BTreeMap<String, HealthRecord> = BTreeMap::new();
//!
//! while window_start < end {
//!     let window_end = (window_start + MAX_WINDOW).min(end);
//!     let result = client
//!         .get_health_records_by_data_type_builder(
//!             to_nanos(window_start),
//!             to_nanos(window_end),
//!             data_types::CONTINUOUS_ECG_RECORD,
//!         )
//!         .send()
//!         .await;
//!     let response = match result {
//!         Ok(response) => response,
//!         // The server answered with an error status; the raw body is kept for diagnosis.
//!         Err(ApiOpError::Api(error)) => {
//!             return Err(format!("HTTP {}: {}", error.status, error.body).into());
//!         }
//!         Err(error) => return Err(error.into()),
//!     };
//!     for record in response.health_records {
//!         let key = record.id.clone().unwrap_or_else(|| {
//!             format!("{}:{}:{}", record.data_type_name, record.start_time, record.end_time)
//!         });
//!         records.insert(key, record);
//!     }
//!     window_start = window_end;
//! }
//! println!("downloaded {} records", records.len());
//! # Ok(())
//! # }
//! ```
//!
//! [docs]: https://developer.huawei.com/consumer/en/doc/HMSCore-References/api_server-0000001050116803

include!(concat!(env!("OUT_DIR"), "/generated.rs"));

pub use generated::*;

/// Health Kit data type names, for the `dataTypeName` and `dataType` values of the API.
///
/// Each constant holds one name, e.g. [`CONTINUOUS_STEPS_DELTA`][steps] is
/// `"com.huawei.continuous.steps.delta"`. A constant is named after its data type without the
/// `com.huawei.` prefix, and documents the doc page that describes the data type's fields and
/// the OAuth scopes it needs. [`ALL`](data_types::ALL) lists every name,
/// [`HEALTH_RECORDS`](data_types::HEALTH_RECORDS) the health record ones, and
/// [`READ_SCOPES`](data_types::READ_SCOPES) the scopes needed to read all of them.
///
/// The names are generated at build time from `data-types.yaml`, which `tools/rebuild.sh`
/// extracts from the [Data Types][docs] section of the Huawei developer guide.
///
/// [steps]: data_types::CONTINUOUS_STEPS_DELTA
/// [docs]: https://developer.huawei.com/consumer/en/doc/HMSCore-Guides/restful-data-type-0000001131423768
pub mod data_types {
    include!(concat!(env!("OUT_DIR"), "/data_types.rs"));
}
