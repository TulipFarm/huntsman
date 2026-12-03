pub mod error;
pub mod types;

use std::fmt;
use std::time::{Duration, Instant};

use reqwest::{Method, StatusCode, Url};
use serde::{Deserialize, Serialize};

pub use error::{ConfigError, ErrorKind, HuntsmanError, Result};
pub use types::{
    BatchRequest, BatchResult, CrawlRequest, CrawlResult, CrawlStartResult, Document, HealthResult,
    Job, Metadata, ScrapeOptions, ScrapeRequest, ScrapeResult, WaitOptions,
};

pub const DEFAULT_CONNECT_TIMEOUT: Duration = Duration::from_secs(10);
pub const DEFAULT_TIMEOUT: Duration = Duration::from_secs(60);
pub const DEFAULT_MAX_RESPONSE_BYTES: usize = 8 * 1024 * 1024;

#[derive(Clone)]
pub struct HuntsmanConfig {
    endpoint: Url,
    token: Option<String>,
    connect_timeout: Duration,
    timeout: Duration,
    max_response_bytes: usize,
}

impl fmt::Debug for HuntsmanConfig {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("HuntsmanConfig")
            .field("endpoint", &self.endpoint.as_str())
            .field("token", &self.token.as_ref().map(|_| "[REDACTED]"))
            .field("connect_timeout", &self.connect_timeout)
            .field("timeout", &self.timeout)
            .field("max_response_bytes", &self.max_response_bytes)
            .finish()
    }
}

impl HuntsmanConfig {
    pub fn new(endpoint: &str) -> std::result::Result<Self, ConfigError> {
        let endpoint = parse_origin(endpoint)?;
        Ok(Self {
            endpoint,
            token: None,
            connect_timeout: DEFAULT_CONNECT_TIMEOUT,
            timeout: DEFAULT_TIMEOUT,
            max_response_bytes: DEFAULT_MAX_RESPONSE_BYTES,
        })
    }

    pub fn from_env() -> std::result::Result<Option<Self>, ConfigError> {
        let raw = match std::env::var("HUNTSMAN_ENDPOINT") {
            Ok(v) if !v.trim().is_empty() => v.trim().to_string(),
            _ => return Ok(None),
        };
        let endpoint = parse_origin(&raw)?;
        let token = match std::env::var("HUNTSMAN_TOKEN") {
            Ok(v) if !v.trim().is_empty() => Some(v.trim().to_string()),
            _ => match std::env::var("HUNTSMAN_TOKEN_FILE") {
                Ok(path) if !path.trim().is_empty() => {
                    let contents = std::fs::read_to_string(path.trim())?;
                    let trimmed = contents.trim();
                    if trimmed.is_empty() {
                        None
                    } else {
                        Some(trimmed.to_string())
                    }
                }
                _ => None,
            },
        };
        Ok(Some(Self {
            endpoint,
            token,
            connect_timeout: DEFAULT_CONNECT_TIMEOUT,
            timeout: DEFAULT_TIMEOUT,
            max_response_bytes: DEFAULT_MAX_RESPONSE_BYTES,
        }))
    }

    pub fn endpoint(&self) -> &str {
        self.endpoint.as_str().trim_end_matches('/')
    }

    pub fn token(mut self, token: impl Into<String>) -> Self {
        let t = token.into();
        self.token = if t.trim().is_empty() {
            None
        } else {
            Some(t.trim().to_string())
        };
        self
    }

    pub fn connect_timeout(mut self, timeout: Duration) -> Self {
        self.connect_timeout = timeout;
        self
    }

    pub fn timeout(mut self, timeout: Duration) -> Self {
        self.timeout = timeout;
        self
    }

    pub fn max_response_bytes(mut self, limit: usize) -> Self {
        self.max_response_bytes = limit;
        self
    }
}

fn parse_origin(raw: &str) -> std::result::Result<Url, ConfigError> {
    let url = Url::parse(raw.trim()).map_err(|_| ConfigError::InvalidEndpoint)?;
    if !matches!(url.scheme(), "http" | "https")
        || url.host_str().is_none()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.query().is_some()
        || url.fragment().is_some()
        || !matches!(url.path(), "" | "/")
    {
        return Err(ConfigError::InvalidEndpoint);
    }
    Ok(url)
}

#[derive(Clone)]
pub struct HuntsmanClient {
    endpoint: String,
    token: Option<String>,
    max_response_bytes: usize,
    http: reqwest::Client,
}

impl HuntsmanClient {
    pub fn new(config: HuntsmanConfig) -> std::result::Result<Self, ConfigError> {
        let http = reqwest::Client::builder()
            .connect_timeout(config.connect_timeout)
            .timeout(config.timeout)
            .redirect(reqwest::redirect::Policy::none())
            .build()?;
        Ok(Self {
            endpoint: config.endpoint().to_string(),
            token: config.token,
            max_response_bytes: config.max_response_bytes,
            http,
        })
    }

    pub fn from_env() -> std::result::Result<Option<Self>, ConfigError> {
        match HuntsmanConfig::from_env()? {
            Some(cfg) => Ok(Some(Self::new(cfg)?)),
            None => Ok(None),
        }
    }

    pub fn endpoint(&self) -> &str {
        &self.endpoint
    }

    pub async fn health(&self) -> Result<HealthResult> {
        let (status, raw) = self
            .request_raw(Method::GET, "/health", Option::<&()>::None, false)
            .await?;
        #[derive(Deserialize)]
        struct Wire {
            success: bool,
        }
        let wire: Wire = serde_json::from_slice(&raw).map_err(|_| HuntsmanError {
            kind: ErrorKind::InvalidResponse,
            message: "unexpected health response".into(),
            status: Some(status.as_u16()),
            job_id: None,
            retry_after: None,
        })?;
        if !wire.success {
            return Err(HuntsmanError {
                kind: ErrorKind::InvalidResponse,
                message: "unexpected health response".into(),
                status: Some(status.as_u16()),
                job_id: None,
                retry_after: None,
            });
        }
        Ok(HealthResult { success: true })
    }

    pub async fn scrape(&self, req: &ScrapeRequest) -> Result<ScrapeResult> {
        let (status, raw) = self
            .request_raw(Method::POST, "/v1/scrape", Some(req), true)
            .await?;
        #[derive(Deserialize)]
        struct Wire {
            #[serde(default)]
            success: bool,
            #[serde(default)]
            id: Option<String>,
            #[serde(default)]
            status: Option<String>,
            #[serde(default)]
            cached: bool,
            #[serde(default)]
            data: Option<Document>,
            #[serde(default)]
            error: Option<String>,
        }
        let wire: Wire = serde_json::from_slice(&raw).map_err(|_| HuntsmanError {
            kind: ErrorKind::InvalidResponse,
            message: "invalid scrape JSON response".into(),
            status: Some(status.as_u16()),
            job_id: None,
            retry_after: None,
        })?;
        if status == StatusCode::ACCEPTED || wire.status.as_deref() == Some("pending") {
            let id = wire
                .id
                .filter(|s| !s.is_empty())
                .ok_or_else(|| HuntsmanError {
                    kind: ErrorKind::InvalidResponse,
                    message: "pending scrape response missing job id".into(),
                    status: Some(status.as_u16()),
                    job_id: None,
                    retry_after: None,
                })?;
            return Ok(ScrapeResult::Pending { id });
        }
        if !wire.success {
            return Err(HuntsmanError {
                kind: ErrorKind::InvalidResponse,
                message: wire
                    .error
                    .unwrap_or_else(|| "unexpected scrape response".into()),
                status: Some(status.as_u16()),
                job_id: wire.id,
                retry_after: None,
            });
        }
        let data = wire.data.ok_or_else(|| HuntsmanError {
            kind: ErrorKind::InvalidResponse,
            message: "scrape response missing data".into(),
            status: Some(status.as_u16()),
            job_id: None,
            retry_after: None,
        })?;
        Ok(ScrapeResult::Completed {
            id: wire.id.filter(|s| !s.is_empty()),
            cached: wire.cached,
            data: Box::new(data),
        })
    }

    pub async fn scrape_and_wait(
        &self,
        req: &ScrapeRequest,
        opts: WaitOptions,
    ) -> Result<ScrapeResult> {
        let res = self.scrape(req).await?;
        let ScrapeResult::Pending { id } = res else {
            return Ok(res);
        };
        let job = self.wait_for_job(&id, opts).await?;
        if job.status == "failed" || job.data.is_none() {
            return Err(HuntsmanError {
                kind: ErrorKind::ScrapeFailed,
                message: job.error.unwrap_or_else(|| "scrape failed".into()),
                status: Some(422),
                job_id: Some(job.id),
                retry_after: None,
            });
        }
        Ok(ScrapeResult::Completed {
            id: Some(job.id),
            cached: job.cached,
            data: Box::new(job.data.unwrap()),
        })
    }

    pub async fn batch(&self, req: &BatchRequest) -> Result<BatchResult> {
        let (status, raw) = self
            .request_raw(Method::POST, "/v1/batch", Some(req), true)
            .await?;
        #[derive(Deserialize)]
        struct Wire {
            #[serde(default)]
            success: bool,
            #[serde(default)]
            jobs: Vec<Job>,
        }
        let wire: Wire = serde_json::from_slice(&raw).map_err(|_| HuntsmanError {
            kind: ErrorKind::InvalidResponse,
            message: "unexpected batch response".into(),
            status: Some(status.as_u16()),
            job_id: None,
            retry_after: None,
        })?;
        if !wire.success {
            return Err(HuntsmanError {
                kind: ErrorKind::InvalidResponse,
                message: "unexpected batch response".into(),
                status: Some(status.as_u16()),
                job_id: None,
                retry_after: None,
            });
        }
        Ok(BatchResult { jobs: wire.jobs })
    }

    pub async fn get_job(&self, id: &str) -> Result<Job> {
        let path = format!("/v1/jobs/{id}");
        let (status, raw) = self
            .request_raw(Method::GET, &path, Option::<&()>::None, true)
            .await?;
        serde_json::from_slice(&raw).map_err(|_| HuntsmanError {
            kind: ErrorKind::InvalidResponse,
            message: "unexpected job response".into(),
            status: Some(status.as_u16()),
            job_id: None,
            retry_after: None,
        })
    }

    pub async fn wait_for_job(&self, id: &str, opts: WaitOptions) -> Result<Job> {
        let deadline = Instant::now() + opts.timeout;
        loop {
            let job = self.get_job(id).await?;
            if job.status == "completed" || job.status == "failed" {
                return Ok(job);
            }
            let now = Instant::now();
            if now >= deadline {
                return Err(HuntsmanError::new(
                    ErrorKind::Timeout,
                    "timed out waiting for job",
                ));
            }
            tokio::time::sleep(opts.poll_interval.min(deadline - now)).await;
        }
    }

    pub async fn crawl(&self, req: &CrawlRequest) -> Result<CrawlStartResult> {
        let (status, raw) = self
            .request_raw(Method::POST, "/v1/crawl", Some(req), true)
            .await?;
        #[derive(Deserialize)]
        struct Wire {
            #[serde(default)]
            success: bool,
            #[serde(default)]
            id: String,
        }
        let wire: Wire = serde_json::from_slice(&raw).map_err(|_| HuntsmanError {
            kind: ErrorKind::InvalidResponse,
            message: "unexpected crawl response".into(),
            status: Some(status.as_u16()),
            job_id: None,
            retry_after: None,
        })?;
        if !wire.success || wire.id.is_empty() {
            return Err(HuntsmanError {
                kind: ErrorKind::InvalidResponse,
                message: "unexpected crawl response".into(),
                status: Some(status.as_u16()),
                job_id: None,
                retry_after: None,
            });
        }
        Ok(CrawlStartResult { id: wire.id })
    }

    pub async fn get_crawl(&self, id: &str, offset: u32) -> Result<CrawlResult> {
        let path = if offset > 0 {
            format!("/v1/crawl/{id}?offset={offset}")
        } else {
            format!("/v1/crawl/{id}")
        };
        let (status, raw) = self
            .request_raw(Method::GET, &path, Option::<&()>::None, true)
            .await?;
        serde_json::from_slice(&raw).map_err(|_| HuntsmanError {
            kind: ErrorKind::InvalidResponse,
            message: "unexpected crawl status response".into(),
            status: Some(status.as_u16()),
            job_id: None,
            retry_after: None,
        })
    }

    pub async fn wait_for_crawl(&self, id: &str, opts: WaitOptions) -> Result<CrawlResult> {
        let deadline = Instant::now() + opts.timeout;
        loop {
            let mut page = self.get_crawl(id, 0).await?;
            if page.status == "completed" || page.status == "failed" {
                let mut jobs = page.jobs;
                let mut next = page.next;
                while let Some(offset) = next {
                    if Instant::now() >= deadline {
                        return Err(HuntsmanError::new(
                            ErrorKind::Timeout,
                            "timed out fetching crawl pages",
                        ));
                    }
                    let more = self.get_crawl(id, offset).await?;
                    jobs.extend(more.jobs);
                    next = more.next;
                }
                page.jobs = jobs;
                page.next = None;
                return Ok(page);
            }
            let now = Instant::now();
            if now >= deadline {
                return Err(HuntsmanError::new(
                    ErrorKind::Timeout,
                    "timed out waiting for crawl",
                ));
            }
            tokio::time::sleep(opts.poll_interval.min(deadline - now)).await;
        }
    }

    async fn request_raw<B: Serialize>(
        &self,
        method: Method,
        path: &str,
        body: Option<&B>,
        authenticate: bool,
    ) -> Result<(StatusCode, Vec<u8>)> {
        let url = format!("{}{}", self.endpoint, path);
        let mut builder = self
            .http
            .request(method, &url)
            .header("Accept", "application/json");
        if authenticate && let Some(token) = &self.token {
            builder = builder.bearer_auth(token);
        }
        if let Some(payload) = body {
            builder = builder.json(payload);
        }
        let mut resp = builder.send().await.map_err(|err| {
            let kind = if err.is_timeout() {
                ErrorKind::Timeout
            } else {
                ErrorKind::Unreachable
            };
            HuntsmanError::new(kind, err.to_string())
        })?;

        let status = resp.status();
        if status.is_redirection() {
            return Err(HuntsmanError {
                kind: ErrorKind::Unreachable,
                message: format!("redirects are not allowed (HTTP {})", status.as_u16()),
                status: Some(status.as_u16()),
                job_id: None,
                retry_after: None,
            });
        }
        if let Some(len) = resp.content_length()
            && len > self.max_response_bytes as u64
        {
            return Err(HuntsmanError {
                kind: ErrorKind::ResponseTooLarge,
                message: format!("response exceeded {} bytes", self.max_response_bytes),
                status: Some(status.as_u16()),
                job_id: None,
                retry_after: None,
            });
        }

        let retry_after = resp
            .headers()
            .get("retry-after")
            .and_then(|v| v.to_str().ok())
            .and_then(|s| s.trim().parse::<u64>().ok())
            .map(Duration::from_secs);

        let mut buf = Vec::new();
        while let Some(chunk) = resp.chunk().await.map_err(|err| {
            let kind = if err.is_timeout() {
                ErrorKind::Timeout
            } else {
                ErrorKind::Unreachable
            };
            HuntsmanError::new(kind, err.to_string())
        })? {
            if buf.len() + chunk.len() > self.max_response_bytes {
                return Err(HuntsmanError {
                    kind: ErrorKind::ResponseTooLarge,
                    message: format!("response exceeded {} bytes", self.max_response_bytes),
                    status: Some(status.as_u16()),
                    job_id: None,
                    retry_after: None,
                });
            }
            buf.extend_from_slice(&chunk);
        }

        if !status.is_success() {
            #[derive(Deserialize)]
            struct ErrWire {
                #[serde(default)]
                id: Option<String>,
                #[serde(default)]
                error: Option<String>,
            }
            let wire = serde_json::from_slice::<ErrWire>(&buf).ok();
            let message = wire
                .as_ref()
                .and_then(|w| w.error.clone())
                .filter(|s| !s.is_empty())
                .unwrap_or_else(|| format!("HTTP {}", status.as_u16()));
            let job_id = wire.and_then(|w| w.id).filter(|s| !s.is_empty());
            return Err(HuntsmanError {
                kind: status_to_kind(status),
                message,
                status: Some(status.as_u16()),
                job_id,
                retry_after,
            });
        }

        Ok((status, buf))
    }
}

fn status_to_kind(status: StatusCode) -> ErrorKind {
    match status {
        StatusCode::BAD_REQUEST => ErrorKind::InvalidRequest,
        StatusCode::UNAUTHORIZED => ErrorKind::Unauthorized,
        StatusCode::NOT_FOUND => ErrorKind::NotFound,
        StatusCode::UNPROCESSABLE_ENTITY => ErrorKind::ScrapeFailed,
        StatusCode::TOO_MANY_REQUESTS => ErrorKind::RateLimited,
        s if s.is_server_error() => ErrorKind::ServerError,
        _ => ErrorKind::InvalidRequest,
    }
}
