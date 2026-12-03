use std::time::Duration;

use thiserror::Error;

#[derive(Debug, Error)]
pub enum ConfigError {
    #[error("endpoint must be an HTTP(S) origin without credentials, query, fragment, or path")]
    InvalidEndpoint,
    #[error("failed to read token file: {0}")]
    TokenFile(#[from] std::io::Error),
    #[error("failed to build HTTP client: {0}")]
    HttpClient(#[from] reqwest::Error),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ErrorKind {
    InvalidRequest,
    Unauthorized,
    NotFound,
    ScrapeFailed,
    RateLimited,
    ServerError,
    ResponseTooLarge,
    Timeout,
    Unreachable,
    InvalidResponse,
}

#[derive(Debug, Error)]
#[error("huntsman {kind:?}: {message}")]
pub struct HuntsmanError {
    pub kind: ErrorKind,
    pub message: String,
    pub status: Option<u16>,
    pub job_id: Option<String>,
    pub retry_after: Option<Duration>,
}

impl HuntsmanError {
    pub fn new(kind: ErrorKind, message: impl Into<String>) -> Self {
        Self {
            kind,
            message: message.into(),
            status: None,
            job_id: None,
            retry_after: None,
        }
    }

    pub fn retryable(&self) -> bool {
        matches!(
            self.kind,
            ErrorKind::RateLimited
                | ErrorKind::Timeout
                | ErrorKind::Unreachable
                | ErrorKind::ServerError
        )
    }
}

pub type Result<T> = std::result::Result<T, HuntsmanError>;
