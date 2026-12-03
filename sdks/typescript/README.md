# `@tulipfarm/huntsman-sdk`

Zero-dependency TypeScript HTTP client SDK for [Huntsman](https://github.com/TulipFarm/huntsman) (Node >= 20).

## Install

```sh
pnpm add @tulipfarm/huntsman-sdk
```

## Usage

```ts
import { HuntsmanClient } from "@tulipfarm/huntsman-sdk";

const client = new HuntsmanClient({
  endpoint: "http://127.0.0.1:8080",
  token: process.env.HUNTSMAN_TOKEN,
});

const result = await client.scrape({
  url: "https://example.com",
  onlyMainContent: true,
});

if (result.status === "completed") {
  console.log(result.data.markdown);
}
```

Or configure from environment variables (`HUNTSMAN_ENDPOINT`, `HUNTSMAN_TOKEN` / `HUNTSMAN_TOKEN_FILE`):

```ts
const client = HuntsmanClient.fromEnv();
```
