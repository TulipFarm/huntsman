package huntsman

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"time"
)

const (
	DefaultTimeout          = 60 * time.Second
	DefaultMaxResponseBytes = 8 * 1024 * 1024
	DefaultPollInterval     = 250 * time.Millisecond
)

type Option func(*Client)

func WithToken(token string) Option {
	return func(c *Client) {
		c.token = strings.TrimSpace(token)
	}
}

func WithTimeout(timeout time.Duration) Option {
	return func(c *Client) {
		if timeout > 0 {
			c.timeout = timeout
		}
	}
}

func WithMaxResponseBytes(limit int64) Option {
	return func(c *Client) {
		if limit > 0 {
			c.maxResponseBytes = limit
		}
	}
}

func WithHTTPClient(httpClient *http.Client) Option {
	return func(c *Client) {
		if httpClient != nil {
			c.httpClient = httpClient
		}
	}
}

type Client struct {
	endpoint         string
	token            string
	timeout          time.Duration
	maxResponseBytes int64
	httpClient       *http.Client
}

func validateOrigin(raw string) (string, error) {
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil {
		return "", errors.New("endpoint must be a valid HTTP(S) origin")
	}
	if (u.Scheme != "http" && u.Scheme != "https") ||
		u.Host == "" ||
		u.User != nil ||
		u.RawQuery != "" ||
		u.Fragment != "" ||
		(u.Path != "" && u.Path != "/") {
		return "", errors.New("endpoint must be an HTTP(S) origin without credentials, query, fragment, or path")
	}
	return u.Scheme + "://" + u.Host, nil
}

func NewClient(endpoint string, opts ...Option) (*Client, error) {
	origin, err := validateOrigin(endpoint)
	if err != nil {
		return nil, err
	}
	c := &Client{
		endpoint:         origin,
		timeout:          DefaultTimeout,
		maxResponseBytes: DefaultMaxResponseBytes,
	}
	for _, opt := range opts {
		opt(c)
	}
	if c.httpClient == nil {
		c.httpClient = &http.Client{
			Timeout: c.timeout,
			CheckRedirect: func(*http.Request, []*http.Request) error {
				return errors.New("redirects are not allowed")
			},
		}
	}
	return c, nil
}

func FromEnv(opts ...Option) (*Client, error) {
	endpoint := strings.TrimSpace(os.Getenv("HUNTSMAN_ENDPOINT"))
	if endpoint == "" {
		return nil, nil
	}
	token := strings.TrimSpace(os.Getenv("HUNTSMAN_TOKEN"))
	if token == "" {
		if path := strings.TrimSpace(os.Getenv("HUNTSMAN_TOKEN_FILE")); path != "" {
			data, err := os.ReadFile(path)
			if err != nil {
				return nil, fmt.Errorf("read HUNTSMAN_TOKEN_FILE: %w", err)
			}
			token = strings.TrimSpace(string(data))
		}
	}
	allOpts := make([]Option, 0, len(opts)+1)
	if token != "" {
		allOpts = append(allOpts, WithToken(token))
	}
	allOpts = append(allOpts, opts...)
	return NewClient(endpoint, allOpts...)
}

func (c *Client) Endpoint() string {
	return c.endpoint
}

func (c *Client) Health(ctx context.Context) (HealthResult, error) {
	status, raw, err := c.doJSON(ctx, http.MethodGet, "/health", nil, false)
	if err != nil {
		return HealthResult{}, err
	}
	var out HealthResult
	if err := json.Unmarshal(raw, &out); err != nil || !out.Success {
		return HealthResult{}, &Error{
			Kind:    ErrInvalidResponse,
			Message: "unexpected health response",
			Status:  status,
			Cause:   err,
		}
	}
	return out, nil
}

func (c *Client) Scrape(ctx context.Context, req ScrapeRequest) (ScrapeResult, error) {
	status, raw, err := c.doJSON(ctx, http.MethodPost, "/v1/scrape", req, true)
	if err != nil {
		return ScrapeResult{}, err
	}
	var wire struct {
		Success bool      `json:"success"`
		ID      string    `json:"id"`
		Status  string    `json:"status"`
		Cached  bool      `json:"cached"`
		Data    *Document `json:"data"`
		Error   string    `json:"error"`
	}
	if err := json.Unmarshal(raw, &wire); err != nil {
		return ScrapeResult{}, &Error{
			Kind:    ErrInvalidResponse,
			Message: "invalid scrape JSON response",
			Status:  status,
			Cause:   err,
		}
	}
	if status == http.StatusAccepted || wire.Status == "pending" {
		if wire.ID == "" {
			return ScrapeResult{}, &Error{
				Kind:    ErrInvalidResponse,
				Message: "pending scrape response missing job id",
				Status:  status,
			}
		}
		return ScrapeResult{Status: "pending", ID: wire.ID}, nil
	}
	if !wire.Success || wire.Data == nil {
		msg := wire.Error
		if msg == "" {
			msg = "unexpected scrape response"
		}
		return ScrapeResult{}, &Error{
			Kind:    ErrInvalidResponse,
			Message: msg,
			Status:  status,
		}
	}
	return ScrapeResult{
		Status: "completed",
		ID:     wire.ID,
		Cached: wire.Cached,
		Data:   wire.Data,
	}, nil
}

func (c *Client) ScrapeAndWait(ctx context.Context, req ScrapeRequest, opts *WaitOptions) (ScrapeResult, error) {
	res, err := c.Scrape(ctx, req)
	if err != nil || res.Status == "completed" {
		return res, err
	}
	job, err := c.WaitForJob(ctx, res.ID, opts)
	if err != nil {
		return ScrapeResult{}, err
	}
	if job.Status == "failed" || job.Data == nil {
		msg := job.Error
		if msg == "" {
			msg = "scrape failed"
		}
		return ScrapeResult{}, &Error{
			Kind:    ErrScrapeFailed,
			Message: msg,
			Status:  http.StatusUnprocessableEntity,
			JobID:   job.ID,
		}
	}
	return ScrapeResult{
		Status: "completed",
		ID:     job.ID,
		Cached: job.Cached,
		Data:   job.Data,
	}, nil
}

func (c *Client) Batch(ctx context.Context, req BatchRequest) (BatchResult, error) {
	status, raw, err := c.doJSON(ctx, http.MethodPost, "/v1/batch", req, true)
	if err != nil {
		return BatchResult{}, err
	}
	var wire struct {
		Success bool  `json:"success"`
		Jobs    []Job `json:"jobs"`
	}
	if err := json.Unmarshal(raw, &wire); err != nil || !wire.Success {
		return BatchResult{}, &Error{
			Kind:    ErrInvalidResponse,
			Message: "unexpected batch response",
			Status:  status,
			Cause:   err,
		}
	}
	return BatchResult{Jobs: wire.Jobs}, nil
}

func (c *Client) GetJob(ctx context.Context, id string) (Job, error) {
	status, raw, err := c.doJSON(ctx, http.MethodGet, "/v1/jobs/"+url.PathEscape(id), nil, true)
	if err != nil {
		return Job{}, err
	}
	var job Job
	if err := json.Unmarshal(raw, &job); err != nil || job.ID == "" {
		return Job{}, &Error{
			Kind:    ErrInvalidResponse,
			Message: "unexpected job response",
			Status:  status,
			Cause:   err,
		}
	}
	return job, nil
}

func (c *Client) WaitForJob(ctx context.Context, id string, opts *WaitOptions) (Job, error) {
	interval := DefaultPollInterval
	if opts != nil && opts.PollInterval > 0 {
		interval = opts.PollInterval
	}
	for {
		job, err := c.GetJob(ctx, id)
		if err != nil {
			return Job{}, err
		}
		if job.Status == "completed" || job.Status == "failed" {
			return job, nil
		}
		timer := time.NewTimer(interval)
		select {
		case <-ctx.Done():
			timer.Stop()
			return Job{}, &Error{Kind: ErrTimeout, Message: ctx.Err().Error(), Cause: ctx.Err()}
		case <-timer.C:
		}
	}
}

func (c *Client) Crawl(ctx context.Context, req CrawlRequest) (CrawlStartResult, error) {
	status, raw, err := c.doJSON(ctx, http.MethodPost, "/v1/crawl", req, true)
	if err != nil {
		return CrawlStartResult{}, err
	}
	var wire struct {
		Success bool   `json:"success"`
		ID      string `json:"id"`
	}
	if err := json.Unmarshal(raw, &wire); err != nil || !wire.Success || wire.ID == "" {
		return CrawlStartResult{}, &Error{
			Kind:    ErrInvalidResponse,
			Message: "unexpected crawl response",
			Status:  status,
			Cause:   err,
		}
	}
	return CrawlStartResult{ID: wire.ID}, nil
}

func (c *Client) GetCrawl(ctx context.Context, id string, offset int) (CrawlResult, error) {
	path := "/v1/crawl/" + url.PathEscape(id)
	if offset > 0 {
		path += "?offset=" + strconv.Itoa(offset)
	}
	status, raw, err := c.doJSON(ctx, http.MethodGet, path, nil, true)
	if err != nil {
		return CrawlResult{}, err
	}
	var out CrawlResult
	if err := json.Unmarshal(raw, &out); err != nil || out.ID == "" {
		return CrawlResult{}, &Error{
			Kind:    ErrInvalidResponse,
			Message: "unexpected crawl status response",
			Status:  status,
			Cause:   err,
		}
	}
	return out, nil
}

func (c *Client) WaitForCrawl(ctx context.Context, id string, opts *WaitOptions) (CrawlResult, error) {
	interval := DefaultPollInterval
	if opts != nil && opts.PollInterval > 0 {
		interval = opts.PollInterval
	}
	for {
		page, err := c.GetCrawl(ctx, id, 0)
		if err != nil {
			return CrawlResult{}, err
		}
		if page.Status == "completed" || page.Status == "failed" {
			jobs := append([]Job(nil), page.Jobs...)
			next := page.Next
			for next != nil {
				more, err := c.GetCrawl(ctx, id, *next)
				if err != nil {
					return CrawlResult{}, err
				}
				jobs = append(jobs, more.Jobs...)
				next = more.Next
			}
			page.Jobs = jobs
			page.Next = nil
			return page, nil
		}
		timer := time.NewTimer(interval)
		select {
		case <-ctx.Done():
			timer.Stop()
			return CrawlResult{}, &Error{Kind: ErrTimeout, Message: ctx.Err().Error(), Cause: ctx.Err()}
		case <-timer.C:
		}
	}
}

func statusToKind(status int) ErrorKind {
	switch status {
	case http.StatusBadRequest:
		return ErrInvalidRequest
	case http.StatusUnauthorized:
		return ErrUnauthorized
	case http.StatusNotFound:
		return ErrNotFound
	case http.StatusUnprocessableEntity:
		return ErrScrapeFailed
	case http.StatusTooManyRequests:
		return ErrRateLimited
	default:
		if status >= 500 {
			return ErrServerError
		}
		return ErrInvalidRequest
	}
}

func parseRetryAfter(raw string) time.Duration {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return 0
	}
	if secs, err := strconv.Atoi(raw); err == nil && secs >= 0 {
		return time.Duration(secs) * time.Second
	}
	if t, err := http.ParseTime(raw); err == nil {
		if d := time.Until(t); d > 0 {
			return d
		}
	}
	return 0
}

func (c *Client) doJSON(ctx context.Context, method, path string, payload any, authenticate bool) (int, []byte, error) {
	var body io.Reader
	if payload != nil {
		buf, err := json.Marshal(payload)
		if err != nil {
			return 0, nil, &Error{Kind: ErrInvalidRequest, Message: err.Error(), Cause: err}
		}
		body = bytes.NewReader(buf)
	}
	req, err := http.NewRequestWithContext(ctx, method, c.endpoint+path, body)
	if err != nil {
		return 0, nil, &Error{Kind: ErrInvalidRequest, Message: err.Error(), Cause: err}
	}
	req.Header.Set("Accept", "application/json")
	if payload != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if authenticate && c.token != "" {
		req.Header.Set("Authorization", "Bearer "+c.token)
	}
	resp, err := c.httpClient.Do(req)
	if err != nil {
		kind := ErrUnreachable
		if errors.Is(err, context.DeadlineExceeded) || errors.Is(err, context.Canceled) {
			kind = ErrTimeout
		} else {
			var netErr interface{ Timeout() bool }
			if errors.As(err, &netErr) && netErr.Timeout() {
				kind = ErrTimeout
			}
		}
		return 0, nil, &Error{Kind: kind, Message: err.Error(), Cause: err}
	}
	defer resp.Body.Close()

	if resp.ContentLength > c.maxResponseBytes {
		return resp.StatusCode, nil, &Error{
			Kind:    ErrResponseTooLarge,
			Message: fmt.Sprintf("response exceeded %d bytes", c.maxResponseBytes),
			Status:  resp.StatusCode,
		}
	}
	limited := io.LimitReader(resp.Body, c.maxResponseBytes+1)
	raw, err := io.ReadAll(limited)
	if err != nil {
		return resp.StatusCode, nil, &Error{Kind: ErrUnreachable, Message: err.Error(), Status: resp.StatusCode, Cause: err}
	}
	if int64(len(raw)) > c.maxResponseBytes {
		return resp.StatusCode, nil, &Error{
			Kind:    ErrResponseTooLarge,
			Message: fmt.Sprintf("response exceeded %d bytes", c.maxResponseBytes),
			Status:  resp.StatusCode,
		}
	}

	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		var errBody struct {
			ID    string `json:"id"`
			Error string `json:"error"`
		}
		_ = json.Unmarshal(raw, &errBody)
		msg := errBody.Error
		if msg == "" {
			msg = fmt.Sprintf("HTTP %d", resp.StatusCode)
		}
		return resp.StatusCode, nil, &Error{
			Kind:       statusToKind(resp.StatusCode),
			Message:    msg,
			Status:     resp.StatusCode,
			JobID:      errBody.ID,
			RetryAfter: parseRetryAfter(resp.Header.Get("Retry-After")),
		}
	}
	return resp.StatusCode, raw, nil
}
