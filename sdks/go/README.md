# Huntsman Go SDK

Zero-dependency Go HTTP client SDK for [Huntsman](https://github.com/TulipFarm/huntsman).

## Install

```sh
go get github.com/tulipfarm/huntsman/sdks/go
```

## Usage

```go
client, err := huntsman.NewClient(
    "http://127.0.0.1:8080",
    huntsman.WithToken(os.Getenv("HUNTSMAN_TOKEN")),
)
if err != nil {
    log.Fatal(err)
}

res, err := client.Scrape(ctx, huntsman.ScrapeRequest{
    URL:             "https://example.com",
    OnlyMainContent: huntsman.Bool(true),
})
```
