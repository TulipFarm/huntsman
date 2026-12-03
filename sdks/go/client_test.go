package huntsman

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

var sampleDoc = Document{
	Markdown: "# Example\n\nHello world",
	Links:    []string{"https://example.com/about"},
	Metadata: Metadata{
		Title:      "Example",
		SourceURL:  "https://example.com/",
		StatusCode: 200,
		FetchedAt:  time.Date(2026, 10, 27, 6, 10, 48, 0, time.UTC),
		Engine:     "lightpanda",
	},
}

func TestValidateOrigin(t *testing.T) {
	bad := []string{
		"not-a-url",
		"ftp://example.com",
		"https://user:pass@example.com",
		"https://example.com/api",
		"https://example.com?a=1",
	}
	for _, raw := range bad {
		if _, err := NewClient(raw); err == nil {
			t.Fatalf("expected error for %q", raw)
		}
	}
	c, err := NewClient("https://huntsman.example.com/")
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if c.Endpoint() != "https://huntsman.example.com" {
		t.Fatalf("got %q", c.Endpoint())
	}
}

func TestFromEnv(t *testing.T) {
	t.Setenv("HUNTSMAN_ENDPOINT", "")
	t.Setenv("HUNTSMAN_TOKEN", "")
	t.Setenv("HUNTSMAN_TOKEN_FILE", "")
	c, err := FromEnv()
	if err != nil || c != nil {
		t.Fatalf("expected nil client, got %v, %v", c, err)
	}
	tokenFile := filepath.Join(t.TempDir(), "token")
	if err := os.WriteFile(tokenFile, []byte("file-token\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("HUNTSMAN_ENDPOINT", "https://huntsman.example.com")
	t.Setenv("HUNTSMAN_TOKEN_FILE", tokenFile)
	c, err = FromEnv()
	if err != nil || c == nil {
		t.Fatalf("expected client, got %v, %v", c, err)
	}
	if c.token != "file-token" {
		t.Fatalf("got token %q", c.token)
	}
}

func TestEndpointsAndPolling(t *testing.T) {
	jobPolls := 0
	crawlPolls := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch {
		case r.Method == http.MethodGet && r.URL.Path == "/health":
			if r.Header.Get("Authorization") != "" {
				t.Errorf("health should not send Authorization header")
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"success": true})
		case r.Method == http.MethodPost && r.URL.Path == "/v1/scrape":
			if r.Header.Get("Authorization") != "Bearer tok-1" {
				w.WriteHeader(http.StatusUnauthorized)
				_ = json.NewEncoder(w).Encode(map[string]any{"success": false, "error": "unauthorized"})
				return
			}
			var req ScrapeRequest
			if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
				t.Fatal(err)
			}
			switch {
			case strings.HasSuffix(req.URL, "/slow"):
				w.WriteHeader(http.StatusAccepted)
				_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "id": "slow-1", "status": "pending"})
			case strings.HasSuffix(req.URL, "/fail"):
				w.WriteHeader(http.StatusUnprocessableEntity)
				_ = json.NewEncoder(w).Encode(map[string]any{"success": false, "id": "fail-1", "error": "blocked"})
			default:
				_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "cached": true, "data": sampleDoc})
			}
		case r.Method == http.MethodGet && r.URL.Path == "/v1/jobs/slow-1":
			jobPolls++
			if jobPolls == 1 {
				_ = json.NewEncoder(w).Encode(Job{ID: "slow-1", Status: "running"})
				return
			}
			_ = json.NewEncoder(w).Encode(Job{ID: "slow-1", Status: "completed", Data: &sampleDoc})
		case r.Method == http.MethodPost && r.URL.Path == "/v1/batch":
			w.WriteHeader(http.StatusAccepted)
			_ = json.NewEncoder(w).Encode(map[string]any{
				"success": true,
				"jobs":    []Job{{ID: "b-1", Status: "pending"}, {ID: "b-2", Status: "pending"}},
			})
		case r.Method == http.MethodPost && r.URL.Path == "/v1/crawl":
			w.WriteHeader(http.StatusAccepted)
			_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "id": "c-1"})
		case r.Method == http.MethodGet && r.URL.Path == "/v1/crawl/c-1":
			if r.URL.Query().Get("offset") == "1" {
				_ = json.NewEncoder(w).Encode(CrawlResult{
					ID: "c-1", Status: "completed", Total: 2, Completed: 2,
					Jobs: []Job{{ID: "cj-2", Status: "completed", Data: &sampleDoc}},
				})
				return
			}
			crawlPolls++
			if crawlPolls == 1 {
				_ = json.NewEncoder(w).Encode(CrawlResult{ID: "c-1", Status: "running", Total: 2})
				return
			}
			next := 1
			_ = json.NewEncoder(w).Encode(CrawlResult{
				ID: "c-1", Status: "completed", Total: 2, Completed: 2,
				Jobs: []Job{{ID: "cj-1", Status: "completed", Data: &sampleDoc}},
				Next: &next,
			})
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer srv.Close()

	c, err := NewClient(srv.URL, WithToken("tok-1"))
	if err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()

	h, err := c.Health(ctx)
	if err != nil || !h.Success {
		t.Fatalf("health failed: %v, %v", h, err)
	}

	res, err := c.Scrape(ctx, ScrapeRequest{URL: "https://example.com", OnlyMainContent: Bool(true), MaxAge: Int64(0)})
	if err != nil || res.Status != "completed" || !res.Cached || res.Data == nil {
		t.Fatalf("unexpected scrape result: %+v, %v", res, err)
	}

	waited, err := c.ScrapeAndWait(ctx, ScrapeRequest{URL: "https://example.com/slow"}, &WaitOptions{PollInterval: 5 * time.Millisecond})
	if err != nil || waited.Status != "completed" || waited.ID != "slow-1" {
		t.Fatalf("unexpected waited result: %+v, %v", waited, err)
	}

	_, err = c.Scrape(ctx, ScrapeRequest{URL: "https://example.com/fail"})
	var hErr *Error
	if !errors.As(err, &hErr) || hErr.Kind != ErrScrapeFailed || hErr.JobID != "fail-1" || hErr.Retryable() {
		t.Fatalf("unexpected error: %v", err)
	}

	batch, err := c.Batch(ctx, BatchRequest{URLs: []string{"https://example.com/a", "https://example.com/b"}})
	if err != nil || len(batch.Jobs) != 2 {
		t.Fatalf("unexpected batch: %+v, %v", batch, err)
	}

	started, err := c.Crawl(ctx, CrawlRequest{URL: "https://example.com", Limit: 10, MaxDepth: 1})
	if err != nil || started.ID != "c-1" {
		t.Fatalf("unexpected crawl start: %+v, %v", started, err)
	}
	crawled, err := c.WaitForCrawl(ctx, "c-1", &WaitOptions{PollInterval: 5 * time.Millisecond})
	if err != nil || len(crawled.Jobs) != 2 || crawled.Next != nil {
		t.Fatalf("unexpected crawl result: %+v, %v", crawled, err)
	}
}

func TestSizeLimitRedirectsAndRateLimit(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v1/jobs/huge":
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write([]byte(`{"id":"huge","status":"completed","data":{"markdown":"` + strings.Repeat("x", 2048) + `"}}`))
		case "/v1/jobs/redir":
			http.Redirect(w, r, "/health", http.StatusFound)
		default:
			w.Header().Set("Content-Type", "application/json")
			w.Header().Set("Retry-After", "2")
			w.WriteHeader(http.StatusTooManyRequests)
			_, _ = w.Write([]byte(`{"success":false,"error":"queue is full"}`))
		}
	}))
	defer srv.Close()

	c, err := NewClient(srv.URL, WithMaxResponseBytes(512))
	if err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()

	var hErr *Error
	_, err = c.GetJob(ctx, "huge")
	if !errors.As(err, &hErr) || hErr.Kind != ErrResponseTooLarge {
		t.Fatalf("expected ErrResponseTooLarge, got %v", err)
	}

	_, err = c.GetJob(ctx, "redir")
	if !errors.As(err, &hErr) || hErr.Kind != ErrUnreachable {
		t.Fatalf("expected ErrUnreachable on redirect, got %v", err)
	}

	_, err = c.Scrape(ctx, ScrapeRequest{URL: "https://example.com"})
	if !errors.As(err, &hErr) || hErr.Kind != ErrRateLimited || hErr.RetryAfter != 2*time.Second || !hErr.Retryable() {
		t.Fatalf("expected ErrRateLimited with 2s retry-after, got %v", err)
	}
}
