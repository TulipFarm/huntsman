use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;

use huntsman_rs::{
    BatchRequest, CrawlRequest, ErrorKind, HuntsmanClient, HuntsmanConfig, ScrapeRequest,
    ScrapeResult, WaitOptions,
};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;

const SAMPLE_DOC: &str = r##"{"markdown":"# Example","links":["https://example.com/about"],"metadata":{"title":"Example","sourceURL":"https://example.com/","statusCode":200,"fetchedAt":"2026-10-27T06:10:48Z","engine":"lightpanda"}}"##;

async fn start_mock_server() -> String {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let job_polls = Arc::new(AtomicUsize::new(0));
    let crawl_polls = Arc::new(AtomicUsize::new(0));

    tokio::spawn(async move {
        loop {
            let Ok((mut socket, _)) = listener.accept().await else {
                break;
            };
            let job_polls = Arc::clone(&job_polls);
            let crawl_polls = Arc::clone(&crawl_polls);
            tokio::spawn(async move {
                let mut buf = vec![0u8; 8192];
                let n = socket.read(&mut buf).await.unwrap_or(0);
                let req = String::from_utf8_lossy(&buf[..n]);
                let first_line = req.lines().next().unwrap_or("");
                let mut parts = first_line.split_whitespace();
                let method = parts.next().unwrap_or("");
                let path = parts.next().unwrap_or("");
                let has_auth = req
                    .lines()
                    .any(|l| l.eq_ignore_ascii_case("authorization: bearer tok-1"));

                let (status, extra_headers, body) = match (method, path) {
                    ("GET", "/health") => ("200 OK", "", r#"{"success":true}"#.to_string()),
                    ("POST", "/v1/scrape") if !has_auth => (
                        "401 Unauthorized",
                        "",
                        r#"{"success":false,"error":"unauthorized"}"#.to_string(),
                    ),
                    ("POST", "/v1/scrape") if req.contains("/slow") => (
                        "202 Accepted",
                        "",
                        r#"{"success":true,"id":"slow-1","status":"pending"}"#.to_string(),
                    ),
                    ("POST", "/v1/scrape") if req.contains("/fail") => (
                        "422 Unprocessable Entity",
                        "",
                        r#"{"success":false,"id":"fail-1","error":"blocked"}"#.to_string(),
                    ),
                    ("POST", "/v1/scrape") if req.contains("/full") => (
                        "429 Too Many Requests",
                        "Retry-After: 2\r\n",
                        r#"{"success":false,"error":"queue is full"}"#.to_string(),
                    ),
                    ("POST", "/v1/scrape") => (
                        "200 OK",
                        "",
                        format!(r#"{{"success":true,"cached":true,"data":{SAMPLE_DOC}}}"#),
                    ),
                    ("GET", "/v1/jobs/slow-1") => {
                        if job_polls.fetch_add(1, Ordering::SeqCst) == 0 {
                            ("200 OK", "", r#"{"id":"slow-1","status":"running","cached":false}"#.to_string())
                        } else {
                            (
                                "200 OK",
                                "",
                                format!(r#"{{"id":"slow-1","status":"completed","cached":false,"data":{SAMPLE_DOC}}}"#),
                            )
                        }
                    }
                    ("GET", "/v1/jobs/huge") => (
                        "200 OK",
                        "",
                        format!(r#"{{"id":"huge","status":"completed","data":{{"markdown":"{}"}}}}"#, "x".repeat(2048)),
                    ),
                    ("GET", "/v1/jobs/redir") => ("302 Found", "Location: /health\r\n", String::new()),
                    ("POST", "/v1/batch") => (
                        "202 Accepted",
                        "",
                        r#"{"success":true,"jobs":[{"id":"b-1","status":"pending","cached":false},{"id":"b-2","status":"pending","cached":false}]}"#.to_string(),
                    ),
                    ("POST", "/v1/crawl") => ("202 Accepted", "", r#"{"success":true,"id":"c-1"}"#.to_string()),
                    ("GET", "/v1/crawl/c-1") => {
                        if crawl_polls.fetch_add(1, Ordering::SeqCst) == 0 {
                            ("200 OK", "", r#"{"id":"c-1","status":"running","total":2,"completed":0,"failed":0,"jobs":[]}"#.to_string())
                        } else {
                            (
                                "200 OK",
                                "",
                                format!(r#"{{"id":"c-1","status":"completed","total":2,"completed":2,"failed":0,"jobs":[{{"id":"cj-1","status":"completed","cached":false,"data":{SAMPLE_DOC}}}],"next":1}}"#),
                            )
                        }
                    }
                    ("GET", "/v1/crawl/c-1?offset=1") => (
                        "200 OK",
                        "",
                        format!(r#"{{"id":"c-1","status":"completed","total":2,"completed":2,"failed":0,"jobs":[{{"id":"cj-2","status":"completed","cached":false,"data":{SAMPLE_DOC}}}]}}"#),
                    ),
                    _ => ("404 Not Found", "", r#"{"success":false,"error":"not found"}"#.to_string()),
                };

                let response = format!(
                    "HTTP/1.1 {status}\r\nContent-Type: application/json\r\n{extra_headers}Content-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()
                );
                let _ = socket.write_all(response.as_bytes()).await;
            });
        }
    });

    format!("http://{addr}")
}

#[test]
fn validates_origin() {
    for bad in [
        "not-a-url",
        "ftp://example.com",
        "https://user:pass@example.com",
        "https://example.com/api",
        "https://example.com?a=1",
    ] {
        assert!(
            HuntsmanConfig::new(bad).is_err(),
            "expected error for {bad}"
        );
    }
    let cfg = HuntsmanConfig::new("https://huntsman.example.com/").unwrap();
    assert_eq!(cfg.endpoint(), "https://huntsman.example.com");
}

#[tokio::test]
async fn endpoints_polling_and_errors() {
    let endpoint = start_mock_server().await;
    let cfg = HuntsmanConfig::new(&endpoint)
        .unwrap()
        .token("tok-1")
        .max_response_bytes(1024);
    let client = HuntsmanClient::new(cfg).unwrap();

    assert!(client.health().await.unwrap().success);

    let res = client
        .scrape(&ScrapeRequest::new("https://example.com"))
        .await
        .unwrap();
    match res {
        ScrapeResult::Completed { cached, data, .. } => {
            assert!(cached);
            assert_eq!(data.metadata.title, "Example");
        }
        ScrapeResult::Pending { .. } => panic!("expected completed"),
    }

    let waited = client
        .scrape_and_wait(
            &ScrapeRequest::new("https://example.com/slow"),
            WaitOptions {
                poll_interval: Duration::from_millis(10),
                timeout: Duration::from_secs(5),
            },
        )
        .await
        .unwrap();
    assert!(matches!(waited, ScrapeResult::Completed { id: Some(ref id), .. } if id == "slow-1"));

    let err = client
        .scrape(&ScrapeRequest::new("https://example.com/fail"))
        .await
        .unwrap_err();
    assert_eq!(err.kind, ErrorKind::ScrapeFailed);
    assert_eq!(err.job_id.as_deref(), Some("fail-1"));
    assert!(!err.retryable());

    let err = client
        .scrape(&ScrapeRequest::new("https://example.com/full"))
        .await
        .unwrap_err();
    assert_eq!(err.kind, ErrorKind::RateLimited);
    assert_eq!(err.retry_after, Some(Duration::from_secs(2)));
    assert!(err.retryable());

    let err = client.get_job("huge").await.unwrap_err();
    assert_eq!(err.kind, ErrorKind::ResponseTooLarge);

    let err = client.get_job("redir").await.unwrap_err();
    assert_eq!(err.kind, ErrorKind::Unreachable);

    let batch = client
        .batch(&BatchRequest {
            urls: vec![
                "https://example.com/a".into(),
                "https://example.com/b".into(),
            ],
            scrape_options: None,
        })
        .await
        .unwrap();
    assert_eq!(batch.jobs.len(), 2);

    let started = client
        .crawl(&CrawlRequest::new("https://example.com"))
        .await
        .unwrap();
    assert_eq!(started.id, "c-1");
    let crawled = client
        .wait_for_crawl(
            "c-1",
            WaitOptions {
                poll_interval: Duration::from_millis(10),
                timeout: Duration::from_secs(5),
            },
        )
        .await
        .unwrap();
    assert_eq!(crawled.status, "completed");
    assert_eq!(crawled.jobs.len(), 2);
    assert!(crawled.next.is_none());
}
