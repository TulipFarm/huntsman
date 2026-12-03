package huntsman

import "time"

type ScrapeOptions struct {
	Formats         []string `json:"formats,omitempty"`
	WaitFor         int      `json:"waitFor,omitempty"`
	WaitSelector    string   `json:"waitSelector,omitempty"`
	Timeout         int      `json:"timeout,omitempty"`
	MaxAge          *int64   `json:"maxAge,omitempty"`
	OnlyMainContent *bool    `json:"onlyMainContent,omitempty"`
}

type ScrapeRequest struct {
	URL             string   `json:"url"`
	Formats         []string `json:"formats,omitempty"`
	WaitFor         int      `json:"waitFor,omitempty"`
	WaitSelector    string   `json:"waitSelector,omitempty"`
	Timeout         int      `json:"timeout,omitempty"`
	MaxAge          *int64   `json:"maxAge,omitempty"`
	OnlyMainContent *bool    `json:"onlyMainContent,omitempty"`
}

type Metadata struct {
	Title          string    `json:"title"`
	SourceURL      string    `json:"sourceURL"`
	StatusCode     int       `json:"statusCode"`
	FetchedAt      time.Time `json:"fetchedAt"`
	Engine         string    `json:"engine"`
	HTMLTokens     int       `json:"htmlTokens,omitempty"`
	MarkdownTokens int       `json:"markdownTokens,omitempty"`
	Description    string    `json:"description,omitempty"`
	PublishedTime  string    `json:"publishedTime,omitempty"`
	PublishedDate  string    `json:"publishedDate,omitempty"`
}

type Document struct {
	Markdown string   `json:"markdown"`
	Links    []string `json:"links"`
	Metadata Metadata `json:"metadata"`
}

type Job struct {
	ID      string    `json:"id"`
	Status  string    `json:"status"`
	Data    *Document `json:"data,omitempty"`
	Error   string    `json:"error,omitempty"`
	Cached  bool      `json:"cached"`
	CrawlID string    `json:"crawlId,omitempty"`
	Depth   int       `json:"depth,omitempty"`
}

type ScrapeResult struct {
	Status string    `json:"status"`
	ID     string    `json:"id,omitempty"`
	Cached bool      `json:"cached"`
	Data   *Document `json:"data,omitempty"`
}

type BatchRequest struct {
	URLs          []string       `json:"urls"`
	ScrapeOptions *ScrapeOptions `json:"scrapeOptions,omitempty"`
}

type BatchResult struct {
	Jobs []Job `json:"jobs"`
}

type CrawlRequest struct {
	URL           string         `json:"url"`
	Limit         int            `json:"limit,omitempty"`
	MaxDepth      int            `json:"maxDepth,omitempty"`
	ScrapeOptions *ScrapeOptions `json:"scrapeOptions,omitempty"`
}

type CrawlStartResult struct {
	ID string `json:"id"`
}

type CrawlResult struct {
	ID        string `json:"id"`
	Status    string `json:"status"`
	Total     int    `json:"total"`
	Completed int    `json:"completed"`
	Failed    int    `json:"failed"`
	Jobs      []Job  `json:"jobs"`
	Next      *int   `json:"next,omitempty"`
}

type HealthResult struct {
	Success bool `json:"success"`
}

type WaitOptions struct {
	PollInterval time.Duration
}

func Bool(v bool) *bool { return &v }

func Int64(v int64) *int64 { return &v }
