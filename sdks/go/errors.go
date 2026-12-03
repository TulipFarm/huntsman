package huntsman

import (
	"fmt"
	"time"
)

type ErrorKind string

const (
	ErrInvalidRequest   ErrorKind = "invalid_request"
	ErrUnauthorized     ErrorKind = "unauthorized"
	ErrNotFound         ErrorKind = "not_found"
	ErrScrapeFailed     ErrorKind = "scrape_failed"
	ErrRateLimited      ErrorKind = "rate_limited"
	ErrServerError      ErrorKind = "server_error"
	ErrResponseTooLarge ErrorKind = "response_too_large"
	ErrTimeout          ErrorKind = "timeout"
	ErrUnreachable      ErrorKind = "unreachable"
	ErrInvalidResponse  ErrorKind = "invalid_response"
)

type Error struct {
	Kind       ErrorKind
	Message    string
	Status     int
	JobID      string
	RetryAfter time.Duration
	Cause      error
}

func (e *Error) Error() string {
	if e.Status > 0 {
		return fmt.Sprintf("huntsman %s (HTTP %d): %s", e.Kind, e.Status, e.Message)
	}
	return fmt.Sprintf("huntsman %s: %s", e.Kind, e.Message)
}

func (e *Error) Unwrap() error {
	return e.Cause
}

func (e *Error) Retryable() bool {
	switch e.Kind {
	case ErrRateLimited, ErrTimeout, ErrUnreachable, ErrServerError:
		return true
	default:
		return false
	}
}
