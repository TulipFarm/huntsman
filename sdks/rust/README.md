# `huntsman-rs`

Async Rust HTTP client SDK for [Huntsman](https://github.com/TulipFarm/huntsman).

## Install

```toml
[dependencies]
huntsman-rs = "0.1"
```

## Usage

```rust
use huntsman_rs::{HuntsmanClient, HuntsmanConfig, ScrapeRequest, ScrapeResult};

let config = HuntsmanConfig::new("http://127.0.0.1:8080")?
    .token(std::env::var("HUNTSMAN_TOKEN").unwrap_or_default());
let client = HuntsmanClient::new(config)?;

if let ScrapeResult::Completed { data, .. } = client.scrape(&ScrapeRequest::new("https://example.com")).await? {
    println!("{}", data.markdown);
}
```
